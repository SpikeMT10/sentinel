# Changelog

## Unreleased – E0 bootstrap

- Import schválené architektury MASTER 1.0, revize R1, roadmapy a E0/E1 backlogu.
- Základní struktura monorepa, pravidla pro vývojové agenty a bezpečnost.
- Připravené adresáře pro budoucí implementaci.
- E0 (návrh, DEV-004/005/006): ADR-0001 veřejný repozitář, ADR-0002 ochrana `main` a rulesety, ADR-0003 CI; workflow `sentinel-ci` s `repo_guard` a unit testy; stav E0 a rozhodovací dávka 13. 12. 2026.
- DEV-009 (návrh): datový kontrakt v1 – `sentinel.check-result.v1`, `sentinel.host-inventory.v1`, validátor, syntetické fixtures, CI fáze 2 s připnutým `jsonschema`.
- DEV-010 (návrh): read-only Ansible preflight (neprivilegovaný, allowlist příkazů, explicitní unknown), integrační test v kontejneru Debian 13 bez sítě, CI fáze 3 s připnutým `ansible-core` 2.21.7.
- DEV-006: opakovaná inventura testovací VPS pouze pro čtení 13. 12. 2026 – bez driftu od 27. 11. 2026 (sanitizovaný souhrn v dokumentu stavu E0, §7).
- DEV-011 (návrh): konfigurační profil `sentinel.host-profile.v1` s bezpečnými výchozími hodnotami (R0, bez delegovaných mutací), validátor inventáře `tools/config/validate_config.py` (unikátní host ID, zákaz tajemství a `!vault`, výjimky s expirací), syntetické fixtures a krok CI.
- DEV-012 (návrh, [citlivé]): role `sentinel_account` – služební účet bez sudo/doplňkových skupin/přihlášení s unikátním subuid/subgid, konflikt = chyba bez přepsání; modul `sentinel_account_check` (jen čtení); integrační test v kontejneru Debian 13. D8: `ansible-lint` (profil production) a `yamllint` v CI, `requirements-lint.txt` připnutý hashem.

Toto není vydání softwaru ani produkční instalace. První plánovaný laboratorní tag je 0.0.x.
