#!/usr/bin/env bash
# DEV-012 – integrační test role sentinel_account v izolovaném kontejneru Debian 13.
#
#   tests/integration/account_container.sh WHEEL_DIR [IMAGE]
#
# Kontejner běží bez sítě, repozitář je připojen jen pro čtení. Role se spouští
# jako root uvnitř dočasného kontejneru (ansible_connection: local); nic se
# nepřipojuje k žádnému serveru. Ověřuje AT-02 (účet bez sudo/skupin/přihlášení),
# idempotenci (AT-01), nedotčený admin účet a SSH a odmítnutí konfliktů
# včetně regresí revize K2 (duplicitní záznamy, sudoers, domovský adresář,
# id v rozsahu subuid, chybějící prostředí).
#
# Co test NEOVĚŘUJE (kontejner je bez sítě a image neobsahuje sudo ani sshd):
# cestu become přes sudo, kontrolu `sudo -l` ani efektivní konfiguraci sshd.
# To pokrývá zkouška na testovacím hostu (ADR-0004 K3).
set -euo pipefail

WHEELS=$(cd "${1:?WHEEL_DIR}" && pwd)
IMAGE=${2:-python:3.13-trixie}
REPO=$(cd "$(dirname "$0")/../.." && pwd)
NAME=sentinel-account-it-$$
PASS=0
FAIL=0
LOG=$(mktemp -d)

ok()   { echo "PASS: $*"; PASS=$((PASS + 1)); }
bad()  { echo "FAIL: $*"; FAIL=$((FAIL + 1)); }
in_c() { docker exec "$NAME" "$@"; }
play() { docker exec -w /src/ansible "$NAME" /opt/ans/bin/ansible-playbook -i /tmp/inventory.yml playbooks/sentinel-account.yml "$@"; }
cleanup() { docker rm -f "$NAME" >/dev/null 2>&1 || true; rm -rf "$LOG"; }
trap cleanup EXIT

docker run -d --name "$NAME" --network none \
  -v "$REPO:/src:ro" -v "$WHEELS:/wheels:ro" "$IMAGE" sleep infinity >/dev/null
echo "Image: $(docker image inspect "$IMAGE" --format '{{index .RepoDigests 0}}')"

# --- příprava: admin se sudo, SSH konfigurace, inventář -----------------------
in_c sh -ec '
  python3 -m venv /opt/ans
  /opt/ans/bin/pip install -q --no-index --find-links /wheels --require-hashes --no-deps --only-binary=:all: \
    -r /src/requirements-ansible.txt -r /src/requirements-ci.txt 2>&1 | grep -v notice || true
  /opt/ans/bin/pip check
  getent group sudo >/dev/null || groupadd -r sudo
  getent group docker >/dev/null || groupadd -r docker
  useradd -m -s /bin/bash -G sudo admin
  mkdir -p /etc/ssh/sshd_config.d
  printf "Include /etc/ssh/sshd_config.d/*.conf\nPermitRootLogin no\n" > /etc/ssh/sshd_config
  printf "PasswordAuthentication no\n" > /etc/ssh/sshd_config.d/10-lab.conf
  cat > /tmp/inventory.yml <<EOF
sentinel_hosts:
  hosts:
    lab-container-01:
      ansible_connection: local
      ansible_python_interpreter: /usr/local/bin/python3
      ansible_become: false
      ansible_user: admin
      sentinel_host_id: lab-container-01
      sentinel_profile:
        environment: lab
EOF
  sed "/sentinel_profile:/,/environment: lab/d" /tmp/inventory.yml > /tmp/inventory-noenv.yml
'
echo "useradd subuid po vytvoření admin: $(in_c sh -c 'cat /etc/subuid 2>/dev/null | wc -l') řádek(ů)"

if in_c /opt/ans/bin/python -I /src/tools/config/validate_config.py /tmp/inventory.yml > "$LOG/validate.log" 2>&1; then
  ok "inventář testu prošel validate_config.py (DEV-011)"
else
  bad "inventář testu neprošel validací"; cat "$LOG/validate.log"
fi

echo "sudo v image: $(in_c sh -c 'command -v sudo || echo není'); /etc/sudoers: $(in_c sh -c 'test -e /etc/sudoers && echo existuje || echo neexistuje')"
snapshot() {
  in_c sh -c 'getent passwd admin root; id admin; grep -E "^(admin|root):" /etc/subuid /etc/subgid 2>/dev/null;
              sha256sum /etc/ssh/sshd_config /etc/ssh/sshd_config.d/*; true'
}
BEFORE=$(snapshot)

# --- 1. check mód nic nemění -----------------------------------------------------
if play --check --diff > "$LOG/check.log" 2>&1; then
  ok "běh v check módu doběhl"
else
  bad "check mód selhal"; tail -30 "$LOG/check.log"
fi
in_c sh -c '! getent passwd sentinel' >/dev/null && ok "check mód účet nevytvořil" || bad "check mód vytvořil účet"

# --- 2. první běh ------------------------------------------------------------------
if play > "$LOG/run1.log" 2>&1; then
  ok "první běh doběhl"
  grep -E "^lab-container-01 +:" "$LOG/run1.log" || true
else
  bad "první běh selhal"; tail -40 "$LOG/run1.log"
fi

# --- 3. vlastnosti účtu (AT-02) -------------------------------------------------
in_c /opt/ans/bin/python -B -c "
import os, pwd, grp, stat
u = pwd.getpwnam('sentinel')
assert u.pw_uid >= 1000, u
assert grp.getgrgid(u.pw_gid).gr_name == 'sentinel'
extra = sorted(g.gr_name for g in grp.getgrall() if 'sentinel' in g.gr_mem)
assert extra == [], extra
assert u.pw_shell == '/usr/sbin/nologin', u.pw_shell
shadow = dict(l.split(':')[:2] for l in open('/etc/shadow').read().split() if l)
assert shadow['sentinel'].startswith('!'), 'heslo není uzamčeno'
st = os.stat('/home/sentinel')
assert st.st_uid == u.pw_uid and stat.S_IMODE(st.st_mode) == 0o700, oct(st.st_mode)
assert not os.path.exists('/home/sentinel/.ssh'), 'vznikl .ssh'
def ranges(path):
    return [l.split(':') for l in open(path).read().split() if l]
for path in ('/etc/subuid', '/etc/subgid'):
    rows = ranges(path)
    mine = [r for r in rows if r[0] in ('sentinel', str(u.pw_uid))]
    assert len(mine) == 1 and int(mine[0][2]) >= 65536, (path, mine)
    s, c = int(mine[0][1]), int(mine[0][2])
    for r in rows:
        if r is mine[0]: continue
        rs, rc = int(r[1]), int(r[2])
        assert not (s < rs + rc and rs < s + c), ('překryv', path, r[0])
print('sentinel uid', u.pw_uid, 'subuid', mine)
" && ok "účet: uid>=1000, jen vlastní skupina, nologin, uzamčené heslo, home 0700, unikátní subuid/subgid" \
  || bad "vlastnosti účtu"

in_c sh -c '! id -nG sentinel | grep -qwE "sudo|docker|adm|root"' && ok "účet není ve skupinách sudo/docker/adm/root" || bad "účet je v privilegované skupině"
WRITABLE=$(in_c runuser -u sentinel -- find / -xdev \( -path /proc -o -path /sys -o -path /dev -o -path /home/sentinel \
  -o -path /tmp -o -path /var/tmp -o -path /dev/shm -o -path /run/lock -o -path /var/lock \) -prune -o -writable -print 2>/dev/null || true)
# Pozitivní kontrola (revize K2, NS4): stejný find pod stejným účtem musí najít vlastní home,
# jinak by prázdný výsledek nic nedokazoval (selhání runuser nebo find).
CONTROL=$(in_c runuser -u sentinel -- find / -xdev \( -path /proc -o -path /sys -o -path /dev \) -prune \
  -o -path /home/sentinel -writable -print 2>/dev/null || true)
if [ "$CONTROL" != "/home/sentinel" ]; then
  bad "kontrola zápisu nefunguje (pozitivní kontrola nenašla /home/sentinel)"
elif [ -z "$WRITABLE" ] && ! in_c runuser -u sentinel -- test -r /etc/shadow; then
  ok "účet sentinel nezapíše nikam mimo svůj home a sdílené tmp adresáře a nepřečte /etc/shadow"
else
  bad "účet sentinel má zápis mimo home nebo čte shadow"; echo "$WRITABLE" | head -20
fi

# --- 4. idempotence (AT-01) ------------------------------------------------------
if play > "$LOG/run2.log" 2>&1 && grep -qE "lab-container-01 +: ok=[0-9]+ +changed=0 " "$LOG/run2.log"; then
  ok "druhý běh bez změn (changed=0)"
else
  bad "druhý běh hlásí změnu nebo selhal"; grep -E "changed:|FAILED|lab-container-01 +:" "$LOG/run2.log" | tail -20
fi

# --- 5. admin, root a SSH nedotčeny ---------------------------------------------
AFTER=$(snapshot)
[ "$BEFORE" = "$AFTER" ] && ok "admin, root a konfigurace SSH beze změny" || { bad "změna admin/SSH"; diff <(echo "$BEFORE") <(echo "$AFTER") || true; }

# --- 6. negativní: existující nevyhovující účet se nepřepíše --------------------
in_c sh -c 'useradd -m -s /bin/bash -G sudo sentinel2'
B2=$(in_c sh -c 'getent passwd sentinel2; id sentinel2; grep -h "^sentinel2:" /etc/subuid /etc/subgid 2>/dev/null; true')
if play -e sentinel_account_name=sentinel2 > "$LOG/neg-conflict.log" 2>&1; then
  bad "konfliktní účet nebyl odmítnut"
else
  grep -q "nic neměním" "$LOG/neg-conflict.log" && ok "konfliktní účet (sudo, bash) odmítnut" || { bad "konflikt selhal z jiného důvodu"; tail -15 "$LOG/neg-conflict.log"; }
fi
A2=$(in_c sh -c 'getent passwd sentinel2; id sentinel2; grep -h "^sentinel2:" /etc/subuid /etc/subgid 2>/dev/null; true')
[ "$B2" = "$A2" ] && ok "konfliktní účet zůstal beze změny" || bad "konfliktní účet byl změněn"

# --- 7. negativní: chráněné účty --------------------------------------------------
for acct in root admin; do
  if play -e sentinel_account_name=$acct > "$LOG/neg-$acct.log" 2>&1; then
    bad "role přijala chráněný účet $acct"
  else
    grep -q "chráněné jméno účtu" "$LOG/neg-$acct.log" && ok "chráněný účet $acct odmítnut" || { bad "$acct selhal z jiného důvodu"; tail -10 "$LOG/neg-$acct.log"; }
  fi
done

# --- 8. negativní: host mimo prostředí lab ----------------------------------------
if docker exec -w /src/ansible "$NAME" /opt/ans/bin/ansible-playbook -i /tmp/inventory-noenv.yml \
     playbooks/sentinel-account.yml -e sentinel_account_name=sentinel9 > "$LOG/neg-noenv.log" 2>&1; then
  bad "host bez výslovného environment: lab nebyl odmítnut"
else
  grep -q "mimo prostředí lab" "$LOG/neg-noenv.log" && in_c sh -c '! getent passwd sentinel9' \
    && ok "host bez výslovného prostředí odmítnut (N2)" || { bad "chybějící prostředí selhalo jinak"; tail -10 "$LOG/neg-noenv.log"; }
fi
if play -e '{"sentinel_profile": {"environment": "production"}}' > "$LOG/neg-prod.log" 2>&1; then
  bad "host s environment=production nebyl odmítnut"
else
  grep -q "mimo prostředí lab" "$LOG/neg-prod.log" && ok "host mimo lab odmítnut (K5)" || { bad "production selhal z jiného důvodu"; tail -10 "$LOG/neg-prod.log"; }
fi

# --- 9. negativní: překryv subuid se nepřepíše ------------------------------------
in_c sh -ec '
  useradd -m -s /usr/sbin/nologin -U sentinel3
  sed -i "/^sentinel3:/d" /etc/subuid /etc/subgid 2>/dev/null || true
  ADMIN=$(grep "^admin:" /etc/subuid | cut -d: -f2)
  echo "sentinel3:$((ADMIN + 10)):65536" >> /etc/subuid
  echo "sentinel3:$((ADMIN + 10)):65536" >> /etc/subgid
  usermod -L sentinel3
'
S3=$(in_c sha256sum /etc/subuid /etc/subgid)
if play -e sentinel_account_name=sentinel3 > "$LOG/neg-overlap.log" 2>&1; then
  bad "překryv subuid nebyl odmítnut"
else
  grep -q "překrývá" "$LOG/neg-overlap.log" && ok "překryv subuid/subgid odmítnut" || { bad "překryv selhal z jiného důvodu"; tail -15 "$LOG/neg-overlap.log"; }
fi
[ "$S3" = "$(in_c sha256sum /etc/subuid /etc/subgid)" ] && ok "subuid/subgid po odmítnutí beze změny" || bad "subuid/subgid změněny"

# --- 10. chybějící subuid doplní role sama ------------------------------------------
in_c sh -ec 'useradd -m -s /usr/sbin/nologin -U sentinel4; sed -i "/^sentinel4:/d" /etc/subuid /etc/subgid 2>/dev/null || true; usermod -L sentinel4'
if play -e sentinel_account_name=sentinel4 > "$LOG/subid.log" 2>&1 && in_c /opt/ans/bin/python -B -c "
import pwd, grp
for path, ids in (('/etc/subuid', [u.pw_uid for u in pwd.getpwall()]), ('/etc/subgid', [g.gr_gid for g in grp.getgrall()])):
    rows = [l.split(':') for l in open(path).read().split() if l]
    mine = [r for r in rows if r[0] == 'sentinel4']
    assert len(mine) == 1 and int(mine[0][2]) >= 65536, (path, mine)
    s, c = int(mine[0][1]), int(mine[0][2])
    assert not any(s < int(r[1]) + int(r[2]) and int(r[1]) < s + c for r in rows if r is not mine[0]), path
    assert not any(s <= i < s + c for i in ids), (path, 'zasahuje do skutečných id')
"; then
  ok "chybějící subuid/subgid doplněny unikátním rozsahem (velikost, bez překryvu, mimo skutečná id)"
else
  bad "doplnění subuid/subgid"; tail -20 "$LOG/subid.log"
fi
if play -e sentinel_account_name=sentinel4 > "$LOG/subid2.log" 2>&1 && grep -qE "lab-container-01 +: ok=[0-9]+ +changed=0 " "$LOG/subid2.log"; then
  ok "druhý běh po doplnění subuid/subgid bez změn (changed=0)"
else
  bad "druhý běh po doplnění subuid hlásí změnu"; grep -E "changed:|FAILED|lab-container-01 +:" "$LOG/subid2.log" | tail -10
fi

# --- 11. regrese revize K2: odmítnout a nic nezměnit ---------------------------------
# reject JMÉNO POPIS OČEKÁVANÝ_TEXT – role musí selhat s textem a soubory účtů zůstat beze změny
state() {
  in_c sh -c 'sha256sum /etc/passwd /etc/group /etc/shadow /etc/subuid /etc/subgid; stat -c "%n %U %a" /etc /home/* 2>/dev/null; true'
}
reject() {
  local before
  before=$(state)
  if play -e "sentinel_account_name=$1" > "$LOG/k2-$1.log" 2>&1; then
    bad "$2: nebylo odmítnuto"
  elif ! grep -q "$3" "$LOG/k2-$1.log"; then
    bad "$2: selhalo z jiného důvodu"; tail -12 "$LOG/k2-$1.log"
  elif [ "$before" = "$(state)" ]; then
    ok "$2: odmítnuto, nic nezměněno"
  else
    bad "$2: odmítnuto, ale soubory se změnily"
  fi
}
compliant() {  # vyhovující účet bez subuid; role by ho jinak přijala
  in_c sh -ec "useradd -m -s /usr/sbin/nologin -U $1; usermod -L $1; chmod 0700 /home/$1
               sed -i '/^$1:/d' /etc/subuid /etc/subgid 2>/dev/null || true"
}

compliant sentinel5
in_c sh -ec 'GID=$(getent group docker | cut -d: -f3); echo "docker:x:$GID:sentinel5" >> /etc/group'
reject sentinel5 "V1 duplicitní záznam skupiny docker se členem účtu" "nelze bezpečně posoudit"
in_c sh -ec 'tac /etc/group | awk "/^docker:/ && !d {d=1; next} {print}" | tac > /tmp/g && cat /tmp/g > /etc/group'

compliant sentinel6
in_c sh -ec 'U=$(id -u sentinel6); echo "toor6:x:$U:$U::/root:/bin/bash" >> /etc/passwd; echo "toor6:*:20000:0:99999:7:::" >> /etc/shadow'
reject sentinel6 "V1 jiný účet se stejným uid" "uid účtu sdílí"

compliant sentinel7
in_c sh -ec 'mkdir -p /etc/sudoers.d; echo "sentinel7 ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/90-sentinel7; chmod 0440 /etc/sudoers.d/90-sentinel7'
reject sentinel7 "V2 pravidlo v sudoers.d" "sudoers"
in_c rm -f /etc/sudoers.d/90-sentinel7

compliant sentinel12
in_c sh -ec 'printf "deploy,ALL ALL=(ALL) NOPASSWD:ALL\n" > /etc/sudoers.d/90-ns1; chmod 0440 /etc/sudoers.d/90-ns1'
reject sentinel12 "NS1 ALL v seznamu uživatelů pravidla" "všechny uživatele"
in_c rm -f /etc/sudoers.d/90-ns1

in_c ln -s /etc /home/sentinel8
reject sentinel8 "S1 domovský adresář je symlink na /etc" "symbolický odkaz"
in_c sh -c 'test "$(stat -c %U /etc)" = root' && ok "S1 /etc po odmítnutí stále vlastní root" || bad "S1 /etc změnil vlastníka"

in_c sh -ec 'mkdir -p /home/sentinel10/.ssh; echo "ssh-ed25519 AAAAsynteticky test" > /home/sentinel10/.ssh/authorized_keys'
reject sentinel10 "S1 osiřelý domovský adresář s .ssh" "nepřebírám"

START=$(in_c /opt/ans/bin/python -B -c "
import sys; sys.path.insert(0, '/src/ansible/playbooks/module_utils')
import sentinel_account_core as ac
d = ac.parse_login_defs(open('/etc/login.defs').read())
print(ac.predict_useradd_range(ac.parse_subid(open('/etc/subuid').read()), d['SUB_UID_MIN'], d['SUB_UID_MAX'], d['SUB_UID_COUNT']))")
in_c useradd -M -N -u $((START + 5)) -s /usr/sbin/nologin bob11
reject sentinel11 "S2 rozsah, který přidělí useradd, zasahuje do uid existujícího účtu" "useradd"
in_c sh -c '! getent passwd sentinel11' && ok "S2 účet nebyl vytvořen" || bad "S2 účet vznikl"

echo "Výsledek: $PASS PASS, $FAIL FAIL"
[ "$FAIL" -eq 0 ]
