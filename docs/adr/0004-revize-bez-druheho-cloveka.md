# ADR-0004 – Revize bezpečnostně citlivého kódu bez druhého člověka (E1–E3)

- Datum: 13. 12. 2026
- Stav: **schváleno vlastníkem 13. 12. 2026 (D10)** – mění normativní text MASTER 1.0 §10 a ADR-0002 (zapracováno)
- Dotčený modul SENT: SENT-008 Vývoj a CI; MASTER 1.0 §10, §12, §13; R1 F12
- Úkol DEV: DEV-004 (#5), DEV-001 (#2); dopad na DEV-012 až DEV-021
- Odpovědný vlastník: SpikeMT10

## Kontext a požadavek

MASTER 1.0 §10 požaduje „skutečnou odbornou lidskou revizi bezpečnostně citlivého kódu“ a uvádí, že AI oponentura nezávislou odbornou kontrolu nenahrazuje. ADR-0002 z toho vyvodil, že E1 nepokročí za DEV-011, dokud nebude jmenován revizor (D5), a DEV-004 i E0 zůstávají otevřené.

Vlastník 13. 12. 2026 uvedl, že **druhého člověka nemá**. Projekt by tak stál před prvním krokem, který mění testovací host (DEV-012 účet `sentinel`, DEV-013 bezpečnostní baseline). GitHub navíc nedovolí autorovi schválit vlastní PR a PR agenta vznikají pod identitou vlastníka, takže ruleset s povinným schválením (varianta B) nelze bez druhé osoby použít.

Rozhodující fakt: E1–E3 běží **výhradně na testovací VPS** bez produkčních dat a aplikací, s ověřenou konzolí a možností reinstalace z image poskytovatele (DEV-006, D6). Škoda z přehlédnuté chyby je v této fázi omezená na reinstalovatelný testovací host.

## Posuzované varianty

| Varianta | Splňuje MASTER §10 | Náklady | Hlavní riziko |
|---|---|---|---|
| 1 – placený externí revizor na jednotlivé PR | ano, beze změny | průběžné | hledání a dostupnost revizora zdržuje každý krok |
| 2 – **odložená nezávislá revize s kompenzačními opatřeními (doporučeno)** | ne – vyžaduje tuto změnu MASTER | jednorázový audit před E4 | chybu v E1–E3 může přehlédnout jediný člověk; dopad omezen na testovací host |
| 3 – dobrovolník z komunity | ano, pokud se najde | 0 | nespolehlivá dostupnost; lze souběžně s 2 |
| 4 – druhý GitHub účet vlastníka jako „revizor“ | **ne** – předstíraná nezávislost | 0 | obchází smysl kontroly, rozpor s M-07 a AGENTS.md – **zamítnuto** |

## Rozhodnutí a důvody (navrhované)

Varianta 2, souběžně se snahou o variantu 3. Nezávislá lidská revize se **neruší, ale přesouvá na bránu před prvním skutečným rizikem mimo testovací host**. Do té doby ji nahrazují kompenzační opatření K1–K7.

### Co je bezpečnostně citlivá změna

Změna je citlivá, pokud splní aspoň jedno:

- běží s `become`/root nebo mění host (účty, skupiny, SSH, firewall, síť, balíčky, služby, systemd, cgroups, Docker),
- týká se Executoru, Approval Gateway, Lockdownu, Update Manageru, Watchdogu nebo záloh,
- mění rizikovou politiku, schéma profilu (`risk_policy`) nebo pravidla validace konfigurace,
- mění CI workflow, `repo_guard`, rulesety, připnuté závislosti nebo nastavení repozitáře.

PR s citlivou změnou nese v názvu nebo popisu označení **[citlivé]**. V nejasném případě je změna citlivá.

### Kompenzační opatření (platí pro citlivé změny v E1–E3)

| ID | Opatření | Vynucení |
|---|---|---|
| K1 | Vlastník provede revizi podle [checklistu](../process/checklist-bezpecnostni-revize.md) a výsledek (zaškrtnutý checklist, odkaz na konkrétní commit) zapíše do PR před sloučením. | organizační |
| K2 | Nezávislá AI revize v **oddělené relaci**, která nepsala kód a nemá kontext autora; nálezy a jejich vypořádání se zapíší do PR. Je to doplněk, **nenahrazuje** lidskou revizi (MASTER §10 platí). | organizační |
| K3 | Nejprve jen testovací VPS: inventář projde `validate_config.py` (DEV-011), před aplikací běh v check módu s diffem, po aplikaci druhý běh bez změn (`changed=0`), před změnou SSH/firewallu ověřená konzole a druhé funkční přihlášení, popsaný a vyzkoušený rollback. | částečně technicky (CI, validátor), zbytek organizačně |
| K4 | Čekací lhůta: citlivý PR se slučuje nejdříve **24 h** po posledním pushi, aby revize proběhla s odstupem. | organizační |
| K5 | Rozsah: inventář obsahuje jen hosty s `environment: lab`; žádný produkční host ani skutečná data, dokud není splněna brána G1. | organizační; technické vynucení v CI lze doplnit v DEV-018 |
| K6 | Povinná CI (`sentinel-ci`) a ochrana `main` dle ADR-0002, varianta A, zůstávají beze změny; obejití není možné ani pro vlastníka (ověřeno L2–L6). | technicky (ruleset) |
| K7 | Obnova: před první změnou hostu ověřit, že reinstalace z image poskytovatele je dostupná, a zapsat postup; testovací host se při pochybnosti reinstaluje, neopravuje se „na místě“. | organizační |

### Brána G1 – nezávislá lidská revize (nepřekročitelná)

Nezávislá odborná lidská revize (externí revizor s právem *Write* a ruleset B, nebo jednorázový placený audit) je **povinná před**:

1. zahájením E4 (jakákoli delegovaná mutace R2),
2. nasazením Sentinelu na jakýkoli host s `environment: production` nebo se skutečnými daty,
3. vydáním produkčního releasu (E5 – beze změny MASTER).

Revize u G1 pokrývá i **všechen citlivý kód sloučený podle tohoto ADR** (zpětně), nejen nové změny. Testy L1 a L4 z ADR-0002 se provedou při zavedení revizora.

### Navržené změny normativního textu

| Místo | Stávající text | Navržený text |
|---|---|---|
| MASTER §10, odst. 3 | „… skutečná odborná lidská revize bezpečnostně citlivého kódu …“ | „… skutečná odborná lidská revize bezpečnostně citlivého kódu; v etapách E1–E3 na testovacím hostu ji podle ADR-0004 nahrazují kompenzační opatření K1–K7 a nezávislá revize je povinná na bráně G1 (před E4, před produkčním hostem a před vydáním) …“ |
| ADR-0002, Rozhodnutí bod 2 | „Dokud revizor není, E1 nepokročí za DEV-011.“ | „Do jmenování revizora platí ADR-0004; přepnutí na ruleset B a CODEOWNERS nejpozději na bráně G1.“ |
| DEV-004 akceptace | „identifikovaný reviewer pro citlivé změny“ | „revize citlivých změn podle ADR-0004 (E1–E3), identifikovaný nezávislý reviewer nejpozději na bráně G1“ |
| AGENTS.md, Postup práce bod 5 | „Bezpečnostně citlivý kód navíc vyžaduje nezávislou odbornou lidskou revizi.“ | „Bezpečnostně citlivý kód navíc vyžaduje revizi podle ADR-0004 (E1–E3: K1–K7; od brány G1 nezávislou odbornou lidskou revizi). Agent nesmí sám provádět revizi K2 vlastního kódu.“ |
| CONTRIBUTING.md bod 5 | „Citlivý kód vyžaduje nezávislou odbornou lidskou revizi; AI review ji nenahrazuje.“ | „Citlivý kód vyžaduje revizi podle ADR-0004; AI review nezávislou lidskou revizi nenahrazuje a ta je povinná na bráně G1.“ |

Texty AGENTS.md, CONTRIBUTING.md, ADR-0002 a snímku MASTER se upraví **samostatným PR až po schválení tohoto ADR** (D10). Ostatní normativní pravidla (M-01 až M-12) a model oprávnění R0–R3 se nemění.

## Bezpečnost, rizika a důsledky

- **Jediný pár očí.** Chyba v hardeningu nebo nebezpečný kód napsaný agentem může projít. Mitigace: K2, K3 (testy idempotence a rollbacku na reálném hostu), K4; dopad omezen na reinstalovatelný testovací host (K5, K7).
- **Agent jako autor i „oponent“.** K2 musí běžet v oddělené relaci bez kontextu autora; nálezy hodnotí vlastník, nikoli agent, který kód napsal.
- **Organizační opatření nejsou vynucená.** Technicky vynucené zůstávají jen CI a ochrana `main` (K6). Dodržování K1–K5 a K7 je odpovědnost vlastníka a dokládá se v PR.
- **Odklad nákladu.** Audit na bráně G1 bude větší, protože pokryje kód E1–E3 najednou. Je to vědomý kompromis.
- **Zpětná platnost:** ADR nemění nic na již sloučeném kódu; DEV-009–011 nejsou citlivé (ADR-0002).

## Akceptační testy a návratový postup

Akceptace: (1) vlastník schválí D10; (2) navazující PR upraví AGENTS.md, CONTRIBUTING.md, ADR-0002 a snímek MASTER; (3) první citlivý PR (DEV-012) obsahuje vyplněný checklist K1, záznam K2 a doklad K3 a sloučí se až po K4.

Návrat: jakmile je k dispozici nezávislý revizor, přepnout na ruleset B + CODEOWNERS (ADR-0002) a tento ADR označit jako nahrazený; pravidla K1–K7 lze ponechat jako doplněk.

## Schválení a související odkazy

- Rozhodnutí D10 – schváleno vlastníkem 13. 12. 2026 („schvaluji D10“); návrh v PR #32, zapracování normativních textů v navazujícím PR.
- [MASTER 1.0](../architecture/MASTER-1.0.md) §10, §12, §13; [ADR-0002](0002-ochrana-main-a-revize.md); [ADR-0003](0003-ci-e0.md); [checklist bezpečnostní revize](../process/checklist-bezpecnostni-revize.md).
