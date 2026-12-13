# Konfigurace

Pouze šablony a syntetické příklady, žádné produkční hodnoty. Schválená lokální politika je mimo kontrolu agenta. Skutečná konfigurace, identita hostu a tajemství se spravují odděleně (`config/local/` a `ansible/inventories/local/` jsou v `.gitignore`).

## Konfigurační profil hostu (DEV-011)

Výsledný profil hostu `sentinel.host-profile.v1` ([schéma](../schemas/v1/host-profile.schema.json)) vzniká takto:

1. **Bezpečné výchozí hodnoty** – [`defaults/host-profile.defaults.json`](defaults/host-profile.defaults.json): prostředí `lab`, nejvyšší autonomní třída `R0`, žádné delegované mutace, žádné výjimky, Collector každých 300 s s timeoutem 60 s a maximálním stářím 900 s, retence reportů 30 dní.
2. **Přepisy z inventáře** – proměnná hostu `sentinel_profile` (rekurzivní sloučení slovníků, seznamy se nahrazují). `schema` ani `host_id` přepsat nelze.
3. **Identita** – `host_id` = proměnná `sentinel_host_id` (stabilní ID od vlastníka, ne IP adresa ani `ansible_host`, unikátní v celém inventáři).

Co v1 nedovolí (konfigurace se odmítne):

- třídu `R2`/`R3` nebo `delegated_mutations: true` – MVP jen R0/R1 (MASTER §6, AGENTS.md); povolení vyšší autonomie = nová verze schématu a samostatné schválení vlastníka (M-12),
- neznámé klíče, `root` jako uživatele preflightu či `ansible_user`, `ansible_become` ve skupině `sentinel_preflight`,
- timeout Collectoru ≥ interval, maximální stáří < interval,
- výjimku bez rozsahu, vlastníka, důvodu nebo expirace, prošlou výjimku a expiraci dál než 365 dní (MASTER §4),
- proměnnou s názvem ukazujícím na tajemství (heslo, token, klíč, vault), YAML tag `!vault` a duplicitní klíče YAML. Cesta k SSH klíči (`ansible_ssh_private_key_file`) povolena je – ukazuje mimo repozitář.

Kontrola (vyžaduje `requirements-ci.txt` a `requirements-ansible.txt`):

```
python3 tools/config/validate_config.py ansible/inventories/local/inventar.yml
python3 tools/config/validate_config.py ansible/inventories/local/inventar.yml --print   # výsledné profily jako JSON
```

Chyby uvádějí cestu v inventáři, nikdy hodnotu. Nenulový návratový kód = konfigurace se nesmí použít. Syntetické fixtures: `tests/fixtures/config-profile/{valid,invalid}/`.
