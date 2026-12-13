# Datové kontrakty

DEV-009 – verze 1 (návrh v PR, `schemas/v1/`, JSON Schema 2020-12):

| Typ (`schema`) | Soubor | Účel |
|---|---|---|
| `sentinel.check-result.v1` | [`check-result.schema.json`](v1/check-result.schema.json) | Výsledek jedné deterministické kontroly (MASTER 1.0 §8) |
| `sentinel.host-inventory.v1` | [`host-inventory.schema.json`](v1/host-inventory.schema.json) | Inventura hostu z read-only preflightu (DEV-010) |
| `sentinel.host-profile.v1` | [`host-profile.schema.json`](v1/host-profile.schema.json) | Konfigurační profil hostu – výchozí hodnoty + přepisy z inventáře (DEV-011); validace `tools/config/validate_config.py`, viz [config/README.md](../config/README.md) |
| – | [`common.schema.json`](v1/common.schema.json) | Společné definice: UTC čas, host ID, důkaz, fakt |

Pravidla kontraktu:

- **Verze:** typ dokumentu nese verzi v poli `schema`. Neznámý typ nebo verze = odmítnutí. Nekompatibilní změna = nový `v2`, existující `v1` se nemění.
- **Čas:** pouze UTC ve tvaru RFC 3339 se sufixem `Z`. `received_at ≥ observed_at`, `last_success_at ≤ observed_at`, fakty inventury nejsou novější než `generated_at`.
- **Stav:** `ok | degraded | failed | unknown | not_applicable`. Kromě `ok` musí být uveden `reason`. Stav `ok` vyžaduje `last_success_at`.
- **Stáří:** `max_age_seconds` (60 s – 31 dní). Po překročení stáří, nebo když je čas v budoucnosti, se výsledek zobrazuje jako `unknown`, nikdy jako úspěch (`effective_status()`).
- **Explicitní unknown:** fakt `known` musí mít hodnotu. Fakt `unknown`/`not_applicable` má `value: null` a `reason`. Neznámý stav se nikdy neodvozuje z chybějícího pole.
- **Původ a důkaz:** `source` = `command | file | api | derived | owner_confirmation`, `ref` = co bylo čteno. Nezávislou konzoli lze vést jako `known` jen s `owner_confirmation`.
- **Host ID:** stabilní identifikátor od vlastníka (`lab-host-01`), nikoli IP adresa ani hostname poskytovatele.
- **Sanitizace a limity:** žádná neznámá pole (`additionalProperties: false`), výňatek důkazu max. 1024 znaků, dokument max. 1 MiB, vnoření max. 16 úrovní. Chyby validace neopakují hodnoty z dokumentu. Hesla, klíče ani raw logy do reportu nepatří.

Validace: `python3 tools/schema/validate_report.py SOUBOR.json ...` (vyžaduje `requirements-ci.txt`). Syntetické fixtures: `tests/fixtures/report-contract/{valid,invalid}/`. Úložiště, retence a transport reportů nejsou součástí v1 (DEV-015/016).
