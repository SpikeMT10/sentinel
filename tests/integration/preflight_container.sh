#!/usr/bin/env bash
# DEV-010 – integrační test read-only preflightu v izolovaném kontejneru Debian 13.
#
#   tests/integration/preflight_container.sh WHEEL_DIR [IMAGE]
#
# WHEEL_DIR: wheels pro cp313 stažené s ověřením hashů, např.
#   python3.13 -m pip download --require-hashes --no-deps --only-binary=:all: \
#     -d WHEEL_DIR -r requirements-ansible.txt -r requirements-ci.txt
# Kontejner běží bez sítě (--network none), repozitář je připojen jen pro čtení.
# Test nic nemění mimo dočasný kontejner a nepřipojuje se k žádnému serveru.
set -euo pipefail

WHEELS=$(cd "${1:?WHEEL_DIR}" && pwd)
IMAGE=${2:-python:3.13-trixie}
REPO=$(cd "$(dirname "$0")/../.." && pwd)
NAME=sentinel-preflight-it-$$
PASS=0
FAIL=0

ok()   { echo "PASS: $*"; PASS=$((PASS + 1)); }
bad()  { echo "FAIL: $*"; FAIL=$((FAIL + 1)); }
in_c() { docker exec "$NAME" "$@"; }
as_pf() { docker exec -u preflight -w /src/ansible -e SENTINEL_REPORT_DIR=/tmp/out -e HOME=/home/preflight "$NAME" "$@"; }
cleanup() { docker rm -f "$NAME" >/dev/null 2>&1 || true; }
trap cleanup EXIT

docker run -d --name "$NAME" --network none \
  -v "$REPO:/src:ro" -v "$WHEELS:/wheels:ro" "$IMAGE" sleep infinity >/dev/null
echo "Image: $(docker image inspect "$IMAGE" --format '{{index .RepoDigests 0}}')"

# --- příprava (root, před značkou času) -------------------------------------
in_c sh -ec '
  python3 -m venv /opt/ans
  /opt/ans/bin/pip install -q --no-index --find-links /wheels --require-hashes --no-deps --only-binary=:all: \
    -r /src/requirements-ansible.txt -r /src/requirements-ci.txt 2>&1 | grep -v notice || true
  /opt/ans/bin/pip check
  useradd -m -s /bin/bash preflight
  mkdir -p /etc/ssh/sshd_config.d /etc/ufw /etc/default
  printf "Include /etc/ssh/sshd_config.d/*.conf\nPort 22\nPermitRootLogin yes\n" > /etc/ssh/sshd_config
  printf "PermitRootLogin no\nPasswordAuthentication no\n" > /etc/ssh/sshd_config.d/10-lab.conf
  printf "ENABLED=yes\n" > /etc/ufw/ufw.conf
  printf "IPV6=yes\nDEFAULT_INPUT_POLICY=\"DROP\"\n" > /etc/default/ufw
  cat > /tmp/inventory.yml <<EOF
sentinel_preflight:
  hosts:
    lab-container-01:
      ansible_connection: local
      ansible_python_interpreter: /usr/local/bin/python3
      sentinel_host_id: lab-container-01
EOF
  chmod 0644 /tmp/inventory.yml
  touch /tmp/sentinel-marker
'
sleep 1.1

# --- 1. pozitivní běh pod neprivilegovaným účtem ------------------------------
if as_pf /opt/ans/bin/ansible-playbook -i /tmp/inventory.yml playbooks/preflight.yml > /tmp/sentinel-it-run.log 2>&1; then
  ok "preflight pod účtem preflight doběhl"
  grep -E "^lab-container-01 +:" /tmp/sentinel-it-run.log || true
  grep -qE "changed=0 " /tmp/sentinel-it-run.log && ok "Ansible hlásí changed=0" || bad "Ansible hlásí změnu"
else
  bad "preflight selhal"; tail -30 /tmp/sentinel-it-run.log
fi

# --- 2. žádná změna mimo dočasné adresáře (hned po běhu, před kroky testu pod root) -------------------------------------
CHANGED=$(in_c sh -c 'find / -xdev -newer /tmp/sentinel-marker \
  -not -path "/tmp" -not -path "/tmp/*" -not -path "/proc/*" -not -path "/sys/*" -not -path "/dev/*" -not -path "/run/*" \
  -not -path "/home/preflight/.ansible" -not -path "/home/preflight/.ansible/*" -not -path "/home/preflight" \
  -not -path "/src/*" -not -path "/wheels/*" 2>/dev/null' || true)
if [ -z "$CHANGED" ]; then
  ok "žádný soubor mimo /tmp a ~/.ansible nebyl změněn"
else
  bad "změněné soubory:"; echo "$CHANGED"
fi

REPORT=/tmp/out/lab-container-01-host-inventory.json
if in_c /opt/ans/bin/python -B -I /src/tools/schema/validate_report.py "$REPORT"; then
  ok "report odpovídá sentinel.host-inventory.v1"
else
  bad "report neodpovídá schématu"
fi
in_c /opt/ans/bin/python -B -c "
import json,sys
r=json.load(open('$REPORT')); f=r['facts']
print('stavy faktů:', {k: v['status'] for k, v in sorted(f.items())})
assert r['collector']['mode']=='read-only'
assert f['os']['value']['id']=='debian' and f['os']['value']['version_id']=='13', f['os']
assert f['ssh']['value']['configured']['permitrootlogin']=='no'
assert f['preflight_identity']['value']['uid']!=0
assert f['console']['status']=='unknown'
for k,v in f.items():
    assert v['status']=='known' or (v['value'] is None and v['reason']), k
" && ok "obsah reportu (OS, SSH first-match, neprivilegovaná identita, explicitní unknown)" || bad "obsah reportu"
[ "$(in_c stat -c %a "$REPORT")" = "600" ] && ok "report má práva 0600" || bad "práva reportu"

# --- 3. negativní: root je odmítnut --------------------------------------------
if docker exec -w /src/ansible -e SENTINEL_REPORT_DIR=/tmp/out-root "$NAME" \
     /opt/ans/bin/ansible-playbook -i /tmp/inventory.yml playbooks/preflight.yml > /tmp/sentinel-it-root.log 2>&1; then
  bad "běh pod root nebyl odmítnut"
else
  grep -q "uid 0" /tmp/sentinel-it-root.log && ok "běh pod root odmítnut modulem" || { bad "root selhal z jiného důvodu"; tail -15 /tmp/sentinel-it-root.log; }
fi
in_c test ! -e /tmp/out-root/lab-container-01-host-inventory.json && ok "pod root nevznikl report" || bad "pod root vznikl report"

# --- 4. negativní: become zakázán ---------------------------------------------
if as_pf /opt/ans/bin/ansible-playbook -i /tmp/inventory.yml -e ansible_become=true playbooks/preflight.yml > /tmp/sentinel-it-become.log 2>&1; then
  bad "běh s ansible_become=true nebyl odmítnut"
else
  grep -q "become/sudo" /tmp/sentinel-it-become.log && ok "běh s become odmítnut" || { bad "become selhal z jiného důvodu"; tail -15 /tmp/sentinel-it-become.log; }
fi

# --- 5. negativní: neplatné host_id --------------------------------------------
if as_pf /opt/ans/bin/ansible-playbook -i /tmp/inventory.yml -e sentinel_host_id=192.0.2.10 playbooks/preflight.yml > /tmp/sentinel-it-hostid.log 2>&1; then
  bad "IP adresa jako host_id nebyla odmítnuta"
else
  grep -q "host_id neodpovídá" /tmp/sentinel-it-hostid.log && ok "IP adresa jako host_id odmítnuta" || { bad "host_id selhal z jiného důvodu"; tail -15 /tmp/sentinel-it-hostid.log; }
fi

echo "Výsledek: $PASS PASS, $FAIL FAIL"
[ "$FAIL" -eq 0 ]
