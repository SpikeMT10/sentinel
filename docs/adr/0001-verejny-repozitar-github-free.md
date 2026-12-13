# ADR-0001 – Veřejný repozitář na GitHub Free (návrh změny MASTER 1.0)

- Datum: 13. 12. 2026
- Stav: **schváleno vlastníkem 13. 12. 2026 (D1)** – mění normativní text MASTER 1.0 (viz doplněk ve snímku MASTER)
- Dotčený modul SENT: SENT-008 Vývoj a CI; MASTER 1.0 §10, §12 (E0), §14; R1 F12
- Úkol DEV: DEV-001 (#2), DEV-004 (#5)
- Odpovědný vlastník: SpikeMT10

## Kontext a požadavek

MASTER 1.0 požaduje „Privátní GitHub, chráněná hlavní větev či ekvivalentní vynucený proces“ (§10) a pro E0 „Privátní repo“ (§12). Vlastník zvolil GitHub Free a repozitář `SpikeMT10/sentinel` zveřejnil. Ověřeno přes GitHub API 13. 12. 2026: `visibility=public`, `main` bez ochrany, 0 rulesetů, 0 workflow, 0 vydání.

Na GitHub Free jsou rulesety a ochrana větví vynucovány **pouze ve veřejných repozitářích**; pro privátní repozitář by bylo nutné placené předplatné (např. GitHub Pro). Pro zachování GitHub Free je tedy veřejný repozitář jediná varianta, ve které lze technicky vynutit ochranu `main`. To je věcný důvod změny, nikoli jen pohodlí.

## Posuzované varianty

| Varianta | Technická ochrana `main` | Náklady | Důvěrnost kódu a návrhů |
|---|---|---|---|
| A – veřejné repo, GitHub Free (**doporučeno, odpovídá stávajícímu stavu**) | Ano (ruleset, ověřeno v laboratoři) | 0 | Žádná – vše v repu je veřejné |
| B – privátní repo, placený tarif | Ano | Placené – mimo zadání (zachovat Free) | Ano |
| C – privátní repo, Free, jen organizační pravidlo | Ne | 0 | Ano – ale nesplňuje E0 bránu (organizační pravidlo nenahrazuje vynucení) |

## Rozhodnutí a důvody (navrhované)

Varianta A. Bezpečnost Sentinelu nesmí stát na utajení návrhu ani kódu (Kerckhoffsův princip); veškerá tajemství, inventáře a provozní data jsou už podle MASTER mimo Git. Veřejné repo navíc zdarma zpřístupňuje GitHub secret scanning a push protection.

### Navržené změny normativního textu MASTER 1.0 → 1.1

| Místo | Stávající text | Navržený text |
|---|---|---|
| §10, odst. 3, první věta | „Privátní GitHub, chráněná hlavní větev či ekvivalentní vynucený proces, …“ | „GitHub repozitář (veřejný na GitHub Free dle ADR-0001, nebo privátní s tarifem umožňujícím vynucení) s technicky vynucenou ochranou hlavní větve, …“ |
| §10, odst. 3 | „Prověřit tarif privátního repo a dostupnost reviewerů;“ | „Ověřit vynutitelnost ochrany pro zvolenou viditelnost a tarif a dostupnost reviewerů;“ |
| §12, řádek E0, výstup | „Privátní repo, role, CI, …“ | „Repozitář s vynucenou ochranou `main` (ADR-0001), role, CI, …“ |
| §14, odst. 2 | „určit vlastníka privátního repozitáře“ | „určit vlastníka repozitáře a jeho viditelnost (ADR-0001)“ |
| nový odstavec v §10 | — | „Ve veřejném repozitáři platí navíc: žádné skutečné adresy, názvy hostů, inventáře, reporty z reálných hostů, výpisy konfigurace, zálohy ani identifikátory účtů poskytovatelů; zapnutý secret scanning a push protection; nález zranitelnosti se hlásí soukromě (private vulnerability reporting), nikoli v issue. Důkazy z laboratoře se do repa ukládají pouze sanitizované.“ |

Ostatní normativní pravidla (M-01 až M-12) se nemění. Rozsah oprávnění Sentinelu se nemění.

## Bezpečnost, rizika a důsledky

- **Únik provozních informací.** Issues, PR, logy CI a historie commitů jsou veřejné a trvalé. Mitigace: pravidlo výše, `tools/ci/repo_guard.py` v CI, GitHub secret scanning + push protection, kontrola před každým commitem. Zjištěno 13. 12. 2026: v historii commitů je veřejně viditelný e-mail autora; vlastník zváží nastavení `noreply` adresy pro další commity (historii neměnit).
- **Veřejné issues/PR od cizích osob** jsou nedůvěryhodný vstup (AGENTS.md); workflow nesmí používat `pull_request_target` ani tajemství (vynucuje `repo_guard`). Doporučeno nastavit „Require approval for all outside collaborators“ pro běh Actions z forků.
- **Licence:** veřejné repo bez licence znamená „všechna práva vyhrazena“; README dosud uvádí „Soukromý projekt“. Zvolení licence je samostatné rozhodnutí vlastníka, tento ADR ho nevyžaduje.
- Snímky MASTER/R1/Roadmap v repu odkazují na neveřejné stránky projektového prostoru; samy o sobě neobsahují tajemství.

## Akceptační testy a návratový postup

Akceptace: (1) MASTER 1.1 schválen a snímek v `docs/architecture/` aktualizován; (2) ruleset dle ADR-0002 aktivní a ověřený; (3) secret scanning a push protection zapnuté; (4) `repo_guard` v CI zelený.

Návrat: přepnutí na privátní repozitář je možné kdykoli (Settings → Danger Zone), ale na GitHub Free tím **přestane platit ochrana `main`** a E0 brána se znovu otevře. Již zveřejněný obsah nelze „odzveřejnit“ – proto platí pravidlo o obsahu výše.

## Schválení a související odkazy

- Schváleno vlastníkem 13. 12. 2026 (rozhodnutí D1 v [E0 rozhodovací dávce](../implementation/E0-stav-a-rozhodnuti-2026-12-13.md)).
- [MASTER 1.0](../architecture/MASTER-1.0.md), [R1 F12](../architecture/review-R1.md), [ADR-0002](0002-ochrana-main-a-revize.md), [ADR-0003](0003-ci-e0.md).
- [GitHub Docs – About rulesets](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/about-rulesets) (dostupnost dle tarifu a viditelnosti).
