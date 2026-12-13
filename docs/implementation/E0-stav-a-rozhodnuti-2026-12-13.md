# E0 – ověření stavu a rozhodovací dávka (13. 12. 2026)

Připravil vývojový agent (Claude Code) v rámci převzetí projektu. Dokument nic neschvaluje; rozhodnutí D1–D7 patří vlastníkovi. Neobsahuje adresy, přihlašovací údaje ani výstupy z reálného hostu.

## 1. Ověřený výchozí stav

| Oblast | Zjištění | Zdroj / důkaz |
|---|---|---|
| `main` | `406865fc18ee…` = merge PR #1, strom odpovídá `7828ad02…`; 33 souborů | `git log`, `gh api …/branches/main` |
| Viditelnost | **public**, GitHub Free (dle vlastníka) | `gh api repos/SpikeMT10/sentinel` |
| Ochrana `main` | **žádná** – 0 rulesetů, branch protection 404, `rules/branches/main` = `[]` | GitHub API |
| Workflow / vydání / tagy | 0 / 0 / 0 | GitHub API |
| Bezpečnostní funkce | secret scanning, push protection, Dependabot: **vypnuto**; private vulnerability reporting: **vypnuto** | GitHub API |
| Metody merge | merge, squash i rebase povoleny; auto-merge vypnut | GitHub API |
| Issues | #2 DEV-001, #5 DEV-004, #6 DEV-005, #7 DEV-006 a #8–#22 otevřené; #3 DEV-002 a #4 DEV-003 uzavřené | GitHub API |
| Laboratoř ochrany | workflow `sentinel-lab-gate` (`permissions: {}`, `exit 0`) ověřen klonem; ruleset 28199289 a výsledky testů jen z podkladů vlastníka (API rulesetu vyžaduje zápisový přístup) | klon `sentinel-main-protection-lab` @ `f64acc6` |
| Testovací VPS | **nově neověřeno** – tato cloudová relace nemá přístup k Macu ani SSH klíč; platí poslední doložený stav z 27. 11. 2026 (Debian 13 amd64, 1 vCPU, 967 MiB RAM, 20 GB disk, jen TCP 22, UFW, Fail2ban, konzole ověřena) | podklady vlastníka |
| Živé stránky projektu | nedostupné (vyžadují přihlášení, mimo síťovou politiku relace) | – |

### Rozpory k rozhodnutí vlastníka

1. **MASTER §10/§12 požaduje privátní repo; repo je veřejné.** Řeší návrh [ADR-0001](../adr/0001-verejny-repozitar-github-free.md) (D1).
2. Uzavřený DEV-002 (#3) má akceptaci „Repo privátní“, která už neplatí. Navrhuji ponechat uzavřený s komentářem odkazujícím na ADR-0001 (po D1).
3. Snímky `roadmap.md` a `backlog-E0-E1.md` v repu jsou z 26. 11. (repo „privátní“, PR #1 „draft“, „žádný VPS“). Živá Roadmap podle zadání obsahuje novější důkazy a návrh revize, který jsem nemohl přečíst. Po schválení revize je třeba snímky synchronizovat.
4. Backlog uvádí u DEV-009 jedinou závislost DEV-003 (splněno), AGENTS.md však řadí DEV-009/010 až po E0 (D7).

## 2. Co tato dávka připravuje (větev `claude/epic-dijkstra-4hzxwo`)

- [ADR-0001](../adr/0001-verejny-repozitar-github-free.md) – schvalitelná změna MASTER 1.0 → 1.1 pro veřejný repozitář.
- [ADR-0002](../adr/0002-ochrana-main-a-revize.md) + [`main-protection-A.json`](../../.github/rulesets/main-protection-A.json) / [`-B.json`](../../.github/rulesets/main-protection-B.json) – konkrétní ruleset, oddělení vynucených a organizačních pravidel, testy L1–L6.
- [ADR-0003](../adr/0003-ci-e0.md) + [`ci.yml`](../../.github/workflows/ci.yml), [`repo_guard.py`](../../tools/ci/repo_guard.py), [testy](../../tests/unit/test_repo_guard.py) – skutečné CI fáze 1 a plán dalších fází.
- Lokální výsledek 13. 12. 2026 (Python 3.13): `repo_guard` 0 nálezů; `unittest` 10/10 OK. Výsledek běhu v GitHub Actions bude doložen odkazem v PR.

## 3. DEV-006 – testovací VPS

| Akceptace DEV-006 | Stav | Důkaz / poznámka |
|---|---|---|
| Podporovaná verze a architektura | splněno | Debian 13 (aktuální stable) amd64, 27. 11. 2026 |
| Konzole | splněno | přihlášení přes zotavovací konzoli po restartu potvrzeno vlastníkem |
| Žádné produkční aplikace | splněno ke 27. 11. | jediný naslouchající port TCP 22; Cyberdyne se nepoužívá |
| Schválený rozpočet | **unknown** | VPS existuje; schválení nákladů není v repu doloženo (D6) |
| Snapshot / obnova | **částečně** | obnova syntetického souboru přes SSH ověřena; snapshot nedostupný (0 GiB volných v LVM, v panelu bez ovládání); úplná obnova hostu neprovedena |
| Síťová izolace | **bez akceptace** | žádné trasy do privátních rozsahů, VPN ani privátní síť dle vlastníka; úplná izolace neprokázána |

Riziko kapacity: 967 MiB RAM a 1 vCPU stačí pro E1 (Ansible cíl, Collector). Pro E2 (Trivy DB, CrowdSec) a E3 (Rootless Docker + agent) budou pravděpodobně nedostatečné – měřit v E1, rozhodnout před E2.

Úplná obnova (AT-06) **nikdy přepsáním běžícího VPS**. Možnosti izolovaného cíle:
- **O1 (doporučeno):** realistický model obnovy dle MASTER §11 – „čistý host“: dočasný druhý VPS (nákup → souhlas vlastníka), reinstalace z image poskytovatele, Ansible, obnova dat z Restic, měřené RTO. Patří do E2 (AT-06), ne E0.
- O2: lokální VM na Macu – vlastník instalaci UTM zatím neschválil.
- O3: kontejner v izolovaném CI/cloud prostředí – vhodný pro vývoj a testy DEV-010 a obnovu dat, **nenahrazuje** obnovu celého hostu.

## 4. Rozhodovací dávka pro vlastníka

| ID | Rozhodnutí | Návrh |
|---|---|---|
| D1 | Schválit ADR-0001 (MASTER 1.1 – veřejný repozitář na Free) | Schválit |
| D2 | Aktivovat ruleset A na `main` | Schválit; vlastník importuje `main-protection-A.json` (Settings → Rules → Rulesets → New → Import), nebo mi výslovně povolí to provést přes API |
| D3 | Nastavení repa: secret scanning + push protection, private vulnerability reporting, Actions jen čtecí token, schvalování běhů externích přispěvatelů, vypnout rebase merge | Schválit |
| D4 | Sloučit PR této dávky po zelené `sentinel-ci` (konkrétní commit uvedu v PR) | Po revizi |
| D5 | Jmenovat nezávislého odborného revizora (člověk, právo Write) pro ruleset B | Nutné před DEV-012; do té doby E1 jen DEV-009–011 |
| D6 | DEV-006: potvrdit rozpočet VPS; přijmout akceptaci „konzole + reinstalace z image + ověřená obnova dat“ pro E0 a úplnou obnovu hostu přesunout do AT-06/E2 (O1) | Schválit |
| D7 | Povolit zahájení DEV-009 (schéma reportu, jen kód a testy v repu) a vývoj DEV-010 proti lokálnímu kontejneru před formálním uzavřením E0; běh preflightu na VPS až po samostatném souhlasu | Schválit |

Testy laboratoře L2/L3/L5/L6 (ADR-0002) může provést vlastník, nebo mi povolí zápis do `sentinel-main-protection-lab` a dočasné nastavení jeho rulesetu na 0 schválení.

Inventura VPS pouze pro čtení: pro opakování je potřeba buď připojit složku projektu na Macu přes Remote Control (aplikace Claude → Nastavení → Claude Code → Remote Control), nebo aby vlastník spustil `Kontrola Sentinel.command` sám. Do repa ani chatu se ukládá jen sanitizovaný výstup bez adres a identifikátorů.

## 5. Co zbývá do uzavření E0

DEV-001: ochrana `main` aktivní a ověřená (D1–D2, L2–L6); revizor (D5). DEV-004: ruleset, testy, revizor. DEV-005: fáze 1 sloučena a zelená, fáze 2–3 s DEV-009/010. DEV-006: D6 a opakovaná inventura. Žádný úkol ani etapa nejsou tímto dokumentem uzavřeny.

## 6. Rozhodnutí vlastníka a ověření – 13. 12. 2026

Vlastník schválil D1–D7. Stav ověřený přes GitHub API po provedení D2/D3 vlastníkem:

| Položka | Ověřený stav |
|---|---|
| Ruleset `main-protection` (ID 29422890) | `active`, cíl `~DEFAULT_BRANCH`, **bez výjimek** (`bypass_actors: []`) |
| Pravidla na `main` | zákaz smazání, zákaz non-fast-forward, PR povinný (0 schválení, zrušení starých schválení, vyřešené konverzace, merge/squash), povinná kontrola `sentinel-ci` (GitHub Actions), strict. GitHub navíc doplnil `require_extra_approval_for_unattributed_changes: true` |
| `main` | `protected: true` |
| Secret scanning / push protection | zapnuto / zapnuto |
| Private vulnerability reporting | zapnuto |
| Rebase merge | vypnuto |
| Nastavení Actions (čtecí token, zákaz vytváření PR, schvalování externích běhů) | **unknown** – API cesta není z prostředí agenta dostupná; potvrzeno vlastníkem, neověřeno nezávisle |
| PR #23 | sloučen do `main` jako `68297b6` (schválený head `2ef8ef6`) přes PR se zelenou `sentinel-ci`; `sentinel-ci` na `main` po sloučení: success |

Neověřeno agentem: praktické odmítnutí přímého zápisu/force-push do `sentinel` (test odmítlo prostředí agenta jako destruktivní; v laboratoři doložil vlastník). Testy L2/L3/L5/L6 v laboratoři zůstávají otevřené.

Stav bran: ochrana `main` je technicky aktivní. **E0 zůstává otevřená**: chybí jmenovaný revizor (D5, DEV-004), testy L2–L6, akceptace DEV-005 fází 2–3 (PR #24/#25) a opakovaná inventura VPS (DEV-006).

## 7. DEV-006 – opakovaná inventura VPS (13. 12. 2026)

S výslovným souhlasem vlastníka spuštěn na Macu vlastníka skript kontroly pouze pro čtení (stejný jako 27. 11. 2026). Agent se k hostu nepřihlásil sám: přihlášení klíčem nebylo k dispozici, heslo zadal vlastník ve vlastním Terminálu. Otisk host key odpovídal (`StrictHostKeyChecking=yes`). Na hostu nebylo nic změněno. Níže jen sanitizovaný souhrn bez adres, názvů rozhraní a identifikátorů.

| Položka | 27. 11. 2026 | 13. 12. 2026 (18:42 UTC) |
|---|---|---|
| OS / architektura | Debian 13 (trixie) amd64 | beze změny |
| vCPU / RAM celkem / RAM dostupná | 1 / 967 MiB / 753 MiB | 1 / 967 MiB / 697 MiB |
| Kořenový disk celkem / volný | 20 GB / 17 GB | beze změny |
| Běžící služby | 12 (cron, dbus, fail2ban, getty ×2, qemu-guest-agent, ssh, systemd-journald/logind/timesyncd/udevd, user@0) | beze změny (stejný seznam) |
| Síťová rozhraní | loopback + 1 veřejné | beze změny |
| Trasy do kontrolovaných privátních rozsahů (IPv4/IPv6) | 0 / 0 | 0 / 0 |
| Naslouchající porty | jen TCP 22, všechna rozhraní, IPv4 i IPv6 | beze změny |
| Firewall | UFW active; INPUT/FORWARD DROP, OUTPUT ACCEPT (v4 i v6); jediná výjimka tcp/22 z libovolného zdroje | beze změny |
| LVM volné místo pro snapshot | 0 GiB | 0 GiB |
| Nástroje záloh | tar ano; rsync, restic, borg ne | beze změny |

Výsledek: drift od 27. 11. 2026 nezjištěn (rozdíl jen v dostupné RAM, běžné kolísání). Opakovaná inventura DEV-006 je tímto doložena.

Zjištění pro další etapy (nic se tímto PR nemění):

- SSH přijímá přihlášení heslem (`publickey,password`) a je dostupné z libovolného zdroje. Přechod na výhradně klíčové přihlášení a případné omezení zdroje patří do DEV-013 (návrh změn, konflikty, rollback, ověřená konzole) – předpoklad pro autonomní běh bez interaktivního hesla.
- Snapshot zůstává nedostupný (0 GiB v LVM); platí akceptace dle D6 a úplná obnova hostu v AT-06/E2 (O1).

Zbývá do uzavření DEV-006: nic technického nad rámec D6 (rozpočet potvrzen vlastníkem v D6).

**Rozhodnutí vlastníka 13. 12. 2026:** DEV-006 přijat. Síťová izolace testovací VPS je přijata v současném stavu: veřejný host bez privátní sítě a VPN, bez tras do privátních rozsahů, jediná naslouchající služba TCP 22 za UFW (deny incoming) a Fail2ban, žádné produkční aplikace. Omezení přístupu k SSH řeší DEV-013. Pro DEV-006 tak platí: rozpočet (D6), podporovaná verze/architektura, konzole, obnova dat ověřena (úplná obnova hostu v AT-06/E2 dle D6), žádné produkční aplikace, izolace přijata vlastníkem. Issue #7 se uzavírá po sloučení tohoto záznamu. Zbývá do uzavření E0: revizor (D5, DEV-004), testy L2–L6, formální akceptace DEV-005 fází 2–3.

## 8. Rozhodnutí D10 a stav bran E0 (13. 12. 2026)

Vlastník nemá druhého člověka pro revizi (D5 nelze splnit). Vlastník schválil **D10 – [ADR-0004](../adr/0004-revize-bez-druheho-cloveka.md)**: v E1–E3 na testovacím hostu nahrazují nezávislou revizi kompenzační opatření K1–K7; nezávislá odborná lidská revize je povinná na bráně G1 (před E4, před produkčním hostem, před vydáním) a zpětně pokryje citlivý kód z E1–E3. Zamítnuto: druhý GitHub účet vlastníka jako „revizor“.

| Brána / úkol | Stav | Důkaz |
|---|---|---|
| DEV-001 – vlastník, repo, tarif, přístupy, ochrana větve | splněno | ADR-0001 (D1), ruleset 29422890 aktivní, L2–L6 (PR #29) |
| DEV-004 – Git workflow a revize | splněno ve znění ADR-0004 | ruleset A + povinná `sentinel-ci`; revize citlivých změn K1–K7; revizor a testy L1/L4 na bráně G1 |
| DEV-005 – CI | uzavřeno (#6) | ADR-0003, PR #28 |
| DEV-006 – testovací VPS | uzavřeno (#7) | §7, PR #27/#30 |
| DEV-007 – testovací scénáře a fixtures | **otevřeno** | backlog E0; řešit souběžně s DEV-012/013 (scénáře pro čistý a použitý host) |
| DEV-008 – release a konfigurační kontrakt | **otevřeno (P1)** | nutné před DEV-021 (první laboratorní tag) |

Brány E0 z AGENTS.md (technicky vynucená ochrana `main`, CI, izolované testovací prostředí, pravidlo revize) jsou tímto doložené. Úkoly DEV-007 a DEV-008 zůstávají otevřené a neblokují start DEV-012; DEV-012 a DEV-013 jsou první **[citlivé]** změny a řídí se ADR-0004.

