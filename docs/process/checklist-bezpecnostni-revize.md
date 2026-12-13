# Checklist bezpečnostní revize (ADR-0004, opatření K1)

Pro každý PR označený **[citlivé]** v etapách E1–E3. Vlastník zkopíruje checklist do komentáře PR, vyplní ho a uvede revidovaný commit. Položka, kterou nelze ověřit, se neodškrtává – zapíše se proč.

```markdown
### Revize K1 – commit `<SHA>`

**Rozsah a oprávnění**
- [ ] Rozumím, co změna dělá na hostu, a odpovídá to úkolu DEV-xxx (nic navíc).
- [ ] Používá `become`/root jen tam, kde je to nezbytné, a nikde neposkytuje obecný shell ani libovolný příkaz.
- [ ] Účet `sentinel` ani jiná služba nezískává sudo, skupinu `docker`, přístup k Docker socketu, cizím klíčům nebo privilegované konfiguraci (M-02).
- [ ] Nic, co root spouští nebo čte jako konfiguraci, není zapisovatelné neprivilegovaným účtem (MASTER §3).

**Přístup a síť**
- [ ] Změna SSH/firewallu/sítě: ověřená konzole a druhé funkční přihlášení před aplikací (MASTER §4).
- [ ] Nepřepisuje plošně existující firewall ani služby; zachovává výjimky z inventáře.
- [ ] Neotevírá nový port a nemění IPv4/IPv6 politiku bez výslovného požadavku úkolu.

**Tajemství a data**
- [ ] V diffu, testech, logech CI ani popisu PR nejsou tajemství, skutečné adresy, názvy hostů ani výstupy z reálného hostu.
- [ ] Nové závislosti jsou připnuté verzí a hashem a jsou zdůvodněné; žádné stahované instalační skripty.

**Testy a obnova (K3, K7)**
- [ ] Inventář prošel `tools/config/validate_config.py`; cílový host má `environment: lab`.
- [ ] Běh v check módu s diffem odpovídá očekávání.
- [ ] Druhý běh bez změn (`changed=0`) – doloženo výstupem.
- [ ] Rollback je popsaný a vyzkoušený, nebo je doloženo, proč není proveditelný, a že je k dispozici reinstalace.
- [ ] `sentinel-ci` je zelená na revidovaném commitu.

**Nezávislá AI revize (K2)**
- [ ] Proběhla v oddělené relaci bez kontextu autora; nálezy jsou v PR a každý je vypořádán (opraveno / přijato s důvodem).

**Sloučení (K4)**
- [ ] Od posledního pushe uplynulo alespoň 24 h.
- [ ] Revidovaný commit je shodný s head PR v okamžiku sloučení.

Výsledek: schváleno / vráceno k opravě – podpis vlastníka a datum (UTC).
```
