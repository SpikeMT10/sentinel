# CI – E0

`ci.yml` (DEV-005, fáze 1) spouští na PR a pushi do `main` kontrolu `sentinel-ci`: `tools/ci/repo_guard.py` (tajemství, zakázané soubory, pravidla workflow, JSON) a unit testy. Bez tajemství, pouze `contents: read`, akce připnuté na plný commit SHA, žádný deployment ani vydání.

Plán dalších fází, nové závislosti a jejich schvalování: [ADR-0003](../../docs/adr/0003-ci-e0.md). Ochrana `main`: [ADR-0002](../../docs/adr/0002-ochrana-main-a-revize.md); návrhy rulesetů jsou v [`../rulesets/`](../rulesets/) – GitHub je sám nenačítá, aktivuje je vlastník.

Pravidla pro každý nový workflow (vynucuje `repo_guard`): top-level `permissions`, akce `owner/repo@<40 hex SHA>`, docker akce s `@sha256:` digestem, zákaz `pull_request_target` a `secrets.*`.
