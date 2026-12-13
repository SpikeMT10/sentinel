#!/usr/bin/env bash
# DEV-012 – integrační test role sentinel_account v izolovaném kontejneru Debian 13.
#
#   tests/integration/account_container.sh WHEEL_DIR [IMAGE]
#
# Kontejner běží bez sítě, repozitář je připojen jen pro čtení. Role se spouští
# jako root uvnitř dočasného kontejneru (ansible_connection: local); nic se
# nepřipojuje k žádnému serveru. Ověřuje AT-02 (účet bez sudo/skupin/přihlášení),
# idempotenci (AT-01), nedotčený admin účet a SSH a odmítnutí konfliktů.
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
EOF
'
echo "useradd subuid po vytvoření admin: $(in_c sh -c 'cat /etc/subuid 2>/dev/null | wc -l') řádek(ů)"

if in_c /opt/ans/bin/python -I /src/tools/config/validate_config.py /tmp/inventory.yml > "$LOG/validate.log" 2>&1; then
  ok "inventář testu prošel validate_config.py (DEV-011)"
else
  bad "inventář testu neprošel validací"; cat "$LOG/validate.log"
fi

snapshot() {
  in_c sh -c 'getent passwd admin root; id admin; grep -E "^(admin|root):" /etc/subuid /etc/subgid 2>/dev/null;
              sha256sum /etc/ssh/sshd_config /etc/ssh/sshd_config.d/* /etc/sudoers 2>/dev/null; ls -la /etc/sudoers.d 2>/dev/null; true'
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
if in_c runuser -u sentinel -- sh -c 'test -w /etc || test -w /etc/passwd || test -r /etc/shadow || test -w /root' 2>/dev/null; then
  bad "účet sentinel může zapisovat do /etc nebo číst shadow/root"
else
  ok "účet sentinel nezapíše do /etc, /root ani nepřečte /etc/shadow"
fi

# --- 4. idempotence (AT-01) ------------------------------------------------------
if play > "$LOG/run2.log" 2>&1 && grep -qE "lab-container-01 +: ok=[0-9]+ +changed=0 " "$LOG/run2.log"; then
  ok "druhý běh bez změn (changed=0)"
else
  bad "druhý běh hlásí změnu nebo selhal"; grep -E "changed:|FAILED|lab-container-01 +:" "$LOG/run2.log" | tail -20
fi

# --- 5. admin, root a SSH nedotčeny ---------------------------------------------
AFTER=$(snapshot)
[ "$BEFORE" = "$AFTER" ] && ok "admin, root, SSH a sudoers beze změny" || { bad "změna admin/SSH"; diff <(echo "$BEFORE") <(echo "$AFTER") || true; }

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
if play -e sentinel_account_name=sentinel4 > "$LOG/subid.log" 2>&1 \
   && [ "$(in_c grep -c '^sentinel4:' /etc/subuid)" = "1" ] && [ "$(in_c grep -c '^sentinel4:' /etc/subgid)" = "1" ]; then
  ok "chybějící subuid/subgid doplněny unikátním rozsahem"
else
  bad "doplnění subuid/subgid"; tail -20 "$LOG/subid.log"
fi

echo "Výsledek: $PASS PASS, $FAIL FAIL"
[ "$FAIL" -eq 0 ]
