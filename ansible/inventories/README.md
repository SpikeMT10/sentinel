# Inventáře

Budoucí veřejně neškodné šablony se syntetickými hosty patří sem. Skutečný inventář mimo Git, např. v ignorovaném `local/` nebo v samostatném zabezpečeném úložišti. Nikdy neukládat SSH klíče, skutečné přihlašovací údaje ani vault heslo.

Každý inventář před použitím zkontroluj: `python3 tools/config/validate_config.py <inventář>` (DEV-011, pravidla v [config/README.md](../../config/README.md)). Volitelná proměnná hostu `sentinel_profile` přepisuje bezpečné výchozí hodnoty profilu.
