# ADR-0002 – Ochrana `main`, PR workflow a nezávislá revize

- Datum: 13. 12. 2026
- Stav: **schváleno 13. 12. 2026 (D2, D3, D5)**; ruleset A aktivní od 13. 12. 2026 (ID 29422890), varianta B čeká na jmenování revizora – do té doby revize citlivých změn podle ADR-0004 (D10)
- Dotčený modul SENT: SENT-008; MASTER 1.0 §10, M-10, M-11; R1 F12
- Úkol DEV: DEV-004 (#5), DEV-001 (#2)
- Odpovědný vlastník: SpikeMT10

## Kontext

Ověřeno přes GitHub API 13. 12. 2026: `main` (`406865f`) je **bez ochrany**, repozitář nemá žádný ruleset ani klasickou branch protection. Merge commit, squash i rebase jsou povoleny, auto-merge vypnutý, secret scanning a push protection **vypnuté**, private vulnerability reporting **vypnutý**.

Důkaz z laboratoře `SpikeMT10/sentinel-main-protection-lab` (dodaný vlastníkem, ruleset 28199289 bez výjimek): přímý zápis i force-push do `main` GitHub odmítl; PR se zeleným CI zůstal bez schválení blokovaný. Workflow laboratoře (`sentinel-lab-gate`, `permissions: {}`) jsem ověřil klonem; ruleset samotný přes API číst nemohu (vyžaduje zápisový přístup, o který jsem nežádal). **Neověřeno:** (L1) odblokování po schválení druhým člověkem, (L2) samostatný účinek neúspěšného CI, (L3) samostatný účinek chybějícího CI, (L4) zneplatnění schválení po novém pushi.

### Zásadní omezení: jeden člověk

Vlastník je jediný člověk s přístupem. GitHub nedovolí autorovi PR schválit vlastní PR. PR připravené vývojovým agentem vznikají pod identitou vlastníka. Proto:

- s povinným schválením (≥ 1) a bez výjimek **nelze nic sloučit**, dokud neexistuje druhý člověk s právem zápisu;
- bez povinného schválení GitHub technicky **nevynutí** nezávislou revizi ani to, že agent nesloučí PR se zeleným CI. Zákaz sloučení agentem je pak organizační pravidlo (AGENTS.md) a omezení prostředí agenta, nikoli vynucení GitHubem.

## Varianty

| | A – „E0 hned“ (**doporučeno nyní**) | B – „s revizorem“ (cílový stav před citlivým kódem) |
|---|---|---|
| Soubor | [`.github/rulesets/main-protection-A.json`](../../.github/rulesets/main-protection-A.json) | [`.github/rulesets/main-protection-B.json`](../../.github/rulesets/main-protection-B.json) |
| Výjimky (bypass) | žádné, ani vlastník | žádné |
| Zákaz smazání a force-push | ano | ano |
| Změna `main` jen přes PR | ano | ano |
| Povinná kontrola `sentinel-ci` (GitHub Actions), větev aktuální vůči `main` | ano | ano |
| Vyřešené konverzace | ano | ano |
| Povinná schválení | 0 | 1, poslední push musí schválit jiná osoba, staré schválení zaniká, CODEOWNERS pro citlivé cesty |
| Předpoklad | workflow `sentinel-ci` (DEV-005); běží už v PR, který ho přidává | jmenovaný revizor s právem zápisu, soubor `CODEOWNERS` |

## Technicky vynucené vs. organizační pravidla

| Pravidlo | A | B | Kdo/co to vynucuje |
|---|---|---|---|
| Žádný přímý zápis, force-push ani smazání `main` | ✔ | ✔ | GitHub ruleset |
| Každá změna `main` prošla CI (`repo_guard`, unit testy) | ✔ | ✔ | GitHub ruleset + Actions |
| Workflow bez tajemství, s `permissions`, akce připnuté SHA, bez `pull_request_target` | ✔ | ✔ | `repo_guard` v povinném CI |
| Detekce tajemství při pushi | ✔* | ✔* | GitHub push protection (*po zapnutí, D3) |
| Nezávislé schválení druhou osobou | ✘ organizačně | ✔ | A: vlastník; B: ruleset |
| Agent nesloučí PR, neschvaluje, nemění ochranu | organizačně | ✔ (nemá schválení) | AGENTS.md; v B navíc GitHub |
| Odborná lidská revize bezpečnostně citlivého kódu | organizačně | částečně ✔ (CODEOWNERS vynutí *schválení* revizora, ne jeho odbornost) | vlastník určuje revizora |
| Vydání, podpis, nasazení jen se souhlasem | organizačně | organizačně | žádný release/deploy workflow neexistuje; `repo_guard` blokuje použití `secrets.*` |
| Malé PR s ID DEV-xxx, testy, rollback v popisu | organizačně | organizačně | CONTRIBUTING.md |

## Rozhodnutí (navrhované)

1. **Nyní:** aktivovat ruleset A a teprve potom sloučit PR s CI (DEV-005). Workflow se spouští událostí `pull_request` ze souborů v PR, takže povinná kontrola `sentinel-ci` proběhne už v tomto PR a `main` nebude ani chvíli bez ochrany. Kdyby kontrola nenaběhla, platí návratový postup níže.
2. **Před prvním bezpečnostně citlivým kódem** (DEV-012 a dál; DEV-009/010 citlivé nejsou – nepracují s oprávněními ani nemění host): určit revizora, přidat ho jako spolupracovníka s rolí *Write* a přepnout na ruleset B + `CODEOWNERS`. Do jmenování revizora platí [ADR-0004](0004-revize-bez-druheho-cloveka.md) (D10); přepnutí na ruleset B a CODEOWNERS nejpozději na bráně G1.
3. Nastavení repozitáře: zapnout secret scanning a push protection, private vulnerability reporting, Actions „Require approval for all outside collaborators“, `Workflow permissions = Read repository contents`, zakázat Actions vytvářet/schvalovat PR; vypnout rebase merge (ponechat merge a squash, shodně s rulesetem).

E0 brána „technicky vynutitelná ochrana“ je splněna variantou A po ověření L2–L3 níže. DEV-004 akceptace „identifikovaný reviewer pro citlivé změny“ však vyžaduje jméno revizora – bez něj DEV-004 ani E0 neuzavírám.

## Ověření (akceptační testy DEV-004)

V laboratoři s rulesetem nastaveným jako A (0 schválení):
- L2: PR s CI `exit 1` → merge zablokován.
- L3: PR, ve kterém povinná kontrola neproběhne (workflow s filtrem cest) → merge zablokován („Expected – waiting“).
- L5: vlastník bez výjimky nemůže použít „Bypass rules“ (volba nesmí být nabídnuta).
- L6: PR se zeleným CI → merge povolen (pozitivní test).

V laboratoři jako B (až bude druhý člověk): L1 odblokování po jeho schválení, L4 nový push zneplatní schválení.

V `sentinel` po aktivaci: přímý `git push` do `main` odmítnut; PR bez zelené `sentinel-ci` nelze sloučit; výstup `gh api repos/SpikeMT10/sentinel/rules/branches/main` uložen jako důkaz v DEV-004.

### Výsledky L2–L6 (13. 12. 2026)

Provedl vývojový agent přes `gh` se souhlasem vlastníka v `SpikeMT10/sentinel-main-protection-lab`. Ruleset laboratoře 28199289 byl na dobu testu (19:09–19:10 UTC) přepnut na variantu A (0 schválení, bez výjimek, povinná kontrola `sentinel-lab-gate`, strict, merge/squash) a poté vrácen do původního stavu (1 schválení, CODEOWNERS, schválení posledního pushe). Záloha původní konfigurace byla pořízena přes API před změnou.

| Test | PR v laboratoři | Očekávání | Výsledek |
|---|---|---|---|
| L2 – neúspěšná povinná kontrola | #2 (`sentinel-lab-gate` = FAILURE) | merge odmítnut | **splněno** – `mergeStateStatus: BLOCKED`; `gh pr merge` odmítnut („base branch policy prohibits the merge“) |
| L3 – povinná kontrola neproběhla | #3 (běží jen `sentinel-lab-alternate`) | merge odmítnut | **splněno** – `BLOCKED`; merge odmítnut; s `--admin`: „Required status check \"sentinel-lab-gate\" is expected“ |
| L5 – vlastník bez výjimky | #2 a #3 | „Bypass rules“ nedostupné | **splněno** – ruleset `bypass_actors: []`, `current_user_can_bypass: never`; `gh pr merge --admin` odmítnut na obou PR („Repository rule violations found“) |
| L6 – zelená kontrola (pozitivní) | #1 (`sentinel-lab-gate` = SUCCESS) | merge povolen | **splněno** – `CLEAN`, sloučeno bez `--admin` jako `67a5f7d` |

`main` laboratoře se během L2/L3/L5 nezměnil (`f64acc6`); jediná změna je syntetický soubor z L6. L1 a L4 vyžadují druhého člověka a zůstávají otevřené do jmenování revizora (D5, varianta B).

Tím je ověřena E0 brána „technicky vynutitelná ochrana“ pro variantu A. DEV-004 zůstává otevřený kvůli jmenování revizora.

## Návratový postup

Ruleset lze přepnout na `disabled` (Settings → Rules → Rulesets) nebo smazat. Pokud by `main` zůstal zablokovaný (např. chybějící kontrola), vlastník dočasně přepne enforcement na *Evaluate*/*Disabled*, opraví CI přes PR a ruleset znovu aktivuje; každou takovou výjimku zapsat do DEV-004.

## Schválení a odkazy

- Schváleno: D2 v [E0 rozhodovací dávce](../implementation/E0-stav-a-rozhodnuti-2026-12-13.md).
- [ADR-0001](0001-verejny-repozitar-github-free.md), [ADR-0003](0003-ci-e0.md), [GitHub Docs – Available rules for rulesets](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets).
