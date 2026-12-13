# Ansible

## DEV-010 – read-only preflight

Neprivilegovaná inventura hostu do dokumentu `sentinel.host-inventory.v1` ([schéma](../schemas/README.md)).

| Soubor | Účel |
|---|---|
| `playbooks/preflight.yml` | Play `sentinel_preflight`: `become: false`, bez gather_facts, report uložen jen na řídicím počítači (`0600`) |
| `playbooks/library/sentinel_preflight.py` | Tenký Ansible modul, vždy `changed=false`, validuje `host_id` a potvrzení konzole |
| `playbooks/module_utils/sentinel_preflight_core.py` | Logika sběru, jen standardní knihovna Pythonu |
| `inventories/example-preflight.yml` | Syntetický příklad (RFC 5737). Skutečný inventář patří do ignorovaného `inventories/local/` nebo mimo Git |
| `ansible.cfg` | Bez Galaxy kolekcí, `host_key_checking = True` |

### Co preflight zjišťuje

`os`, `accounts` (uid 0, účty s login shellem, členové `sudo`/`docker`, existence účtu `sentinel`), `ssh` (konfigurace ze souborů včetně `Include` a pravidla prvního výskytu, **ne** efektivní `sshd -T`), `cgroups` (verze, kontrolery, delegace uživateli), `firewall` (vždy `unknown`, aktivní pravidla vyžadují root), `firewall_config` (UFW konfigurace a výchozí politiky), `network_ipv4/ipv6` (adresy, výchozí trasa, trasy do privátních rozsahů, link-local), `listening_ports` (`ss -ltnu`, bez procesů), `docker` (binárka a root socket – pouze `stat`, socket se neotevírá), `disks`, `memory_cpu`, `preflight_identity`, `console` (`known` jen s potvrzením vlastníka v inventáři).

### Bezpečnostní hranice (vynuceno kódem a testy)

- Odmítne běh pod uid 0 a s `become`; play má `become: false`.
- Spouští jen allowlist `ip -j … show` a `ss -H -lntu`, bez shellu, s timeoutem 10 s a `LC_ALL=C`. Čte jen uvedené soubory, max. 256 KiB na soubor.
- Na hostu nic nemění. Jediný zápis jsou dočasné soubory Ansible v `~/.ansible/tmp` vzdáleného účtu, které Ansible po běhu maže.
- Co nelze zjistit, je `unknown` s důvodem. Chyba nikdy není `ok`.

### Testy

- Unit: `tests/unit/test_preflight_core.py` (syntetický kořen, podvržené příkazy, neměnnost souborů, allowlist, unknown, validace schématem).
- Integrace: `tests/integration/preflight_container.sh` – kontejner Debian 13 **bez sítě**, repo jen pro čtení. Pozitivní běh, `changed=0`, žádný změněný soubor mimo `/tmp` a `~/.ansible`, validní report, negativní testy root, become a host_id = IP. Spouští se i v CI.
- Kontejner nemá `ip`, `ss` ani `sshd`, takže síťové fakty jsou tam `unknown`. Jejich parsování pokrývají unit testy; na skutečném hostu se ověří až při laboratorním běhu.

### Závislosti

`requirements-ansible.txt`: `ansible-core` 2.21.7 a jeho závislosti, připnuté hashi. Řada 2.22 vyžaduje na řídicím počítači Python ≥ 3.13, ale runner `ubuntu-24.04` má 3.12. Na cílovém hostu je potřeba `python3`.

### Laboratorní běh na testovacím VPS – jen se samostatným souhlasem vlastníka

Návrh postupu z Macu vlastníka (nic se nespouští automaticky):

1. Ověřit otisk SSH klíče serveru proti konzoli poskytovatele, pokud se od posledního přihlášení změnil.
2. Inventář `ansible/inventories/local/lab.yml` (ignorovaný): existující administrátorský účet, `sentinel_host_id`, potvrzení konzole (`DEV-006`, datum).
3. `ansible-playbook -i ansible/inventories/local/lab.yml ansible/playbooks/preflight.yml --check --diff` a poté stejný příkaz bez `--check`. Výsledek je `changed=0` v obou případech.
4. `python3 tools/schema/validate_report.py reports/preflight/*.json`. Do repa ani issue se report neukládá, jen sanitizované shrnutí.

Návrat: není co vracet. Na hostu nevznikají trvalé soubory, dočasný `~/.ansible/tmp` lze případně smazat.

Role pro změny hostu (DEV-012 a další) zde zatím nejsou.

## DEV-012 [citlivé] – služební účet `sentinel`

| Soubor | Účel |
|---|---|
| `playbooks/sentinel-account.yml` | Play pro skupinu `sentinel_hosts`, `become: true`, jen hosty s `environment: lab` (ADR-0004 K5) |
| `roles/sentinel_account/` | Skupina a účet `sentinel`: uid ≥ 1000, žádné doplňkové skupiny (ani `sudo`, `docker`, `adm`), shell `/usr/sbin/nologin`, uzamčené heslo, home `0700`, právě jeden rozsah subuid/subgid (≥ 65536) bez překryvu |
| `playbooks/library/sentinel_account_check.py` + `module_utils/sentinel_account_core.py` | Posouzení účtu pouze pro čtení před změnou (konflikt = chyba) a po ní (ověření) |

Role **nemění** administrátorský účet, root, SSH, sudoers, firewall ani služby a **nepřepisuje** existující nevyhovující účet nebo rozsah subuid/subgid – skončí chybou „nic neměním“. Účty `root` a `ansible_user` jsou chráněné.

Postup na testovacím hostu (ADR-0004 K3):

```
python3 tools/config/validate_config.py <inventář>
cd ansible
ansible-playbook -i <inventář> playbooks/sentinel-account.yml --check --diff
ansible-playbook -i <inventář> playbooks/sentinel-account.yml          # první běh
ansible-playbook -i <inventář> playbooks/sentinel-account.yml          # druhý běh: changed=0
```

Omezení:
- **Podmínka S3 (revize K2):** účet se zatím může přihlásit SSH klíčem, pokud si ho do `~/.ssh` zapíše (shell `nologin` brání jen interaktivní relaci, ne tunelu `ssh -N`). Role proto odmítne home s `.ssh`, ale to platí jen v okamžiku běhu. **Pod účtem `sentinel` nesmí běžet žádná zátěž (agent, rootless Docker, DEV-014), dokud není sloučené DEV-013**, které SSH přihlášení účtu zakáže a na testovací VPS doloží, že `ssh -N sentinel@…` selže.
- Check mód (`--check`) u nového účtu nezobrazí přidělení subuid/subgid. Rozsah přidělí `useradd` podle `/etc/login.defs`; role ho předem spočítá a ověří, že nezasahuje do existujících uid/gid.
- Integrační test běží v kontejneru bez `sudo`, takže cestu `become` a kontrolu `sudo -l` ověřuje až běh na testovacím hostu (K3).

Rollback (jen pokud účet vytvořila tato role a nic dalšího ho nepoužívá): `userdel -r sentinel`, případně ruční odstranění řádku `sentinel:` z `/etc/subuid` a `/etc/subgid`. Na testovacím hostu je alternativou reinstalace (K7).

## Lint (D8)

`ansible-lint` (profil `production`, offline) se spouští z tohoto adresáře: `ansible-lint --project-dir . -c .ansible-lint`. `yamllint -s .` z kořene repozitáře.
