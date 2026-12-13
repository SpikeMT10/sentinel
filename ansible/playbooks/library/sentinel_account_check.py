#!/usr/bin/python
# -*- coding: utf-8 -*-
"""Ansible modul: posouzení služebního účtu Sentinel (DEV-012). Jen čte; logika v module_utils."""

from __future__ import annotations

import re

DOCUMENTATION = r"""
module: sentinel_account_check
short_description: Posouzení účtu sentinel a jeho subuid/subgid pouze pro čtení
description:
  - Čte /etc/passwd, /etc/group, /etc/shadow, /etc/subuid a /etc/subgid a vrací stav účtu a problémy.
  - Nic nemění. Při problému selže (fail-closed); role tak konflikt odmítne místo přepsání.
options:
  name: {description: Jméno účtu., required: true, type: str}
  home: {description: Očekávaný domovský adresář., required: true, type: str}
  phase: {description: pre (před změnou) nebo post (ověření výsledku)., required: true, type: str, choices: [pre, post]}
  subid_count: {description: Minimální velikost rozsahu subuid/subgid., required: false, type: int, default: 65536}
"""

from ansible.module_utils.basic import AnsibleModule
from ansible.module_utils.sentinel_account_core import ParseError, assess, read_files

NAME = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")


def main():
    module = AnsibleModule(
        argument_spec={"name": {"type": "str", "required": True},
                       "home": {"type": "str", "required": True},
                       "phase": {"type": "str", "required": True, "choices": ["pre", "post"]},
                       "subid_count": {"type": "int", "required": False, "default": 65536}},
        supports_check_mode=True,
    )
    p = module.params
    if not NAME.match(p["name"]) or p["name"] == "root":
        module.fail_json(msg="neplatné jméno účtu")
    if not 65536 <= p["subid_count"] <= 1048576:
        module.fail_json(msg="subid_count mimo povolený rozsah 65536–1048576")
    try:
        result = assess(p["name"], p["home"], read_files(), p["phase"], p["subid_count"])
    except (ParseError, UnicodeDecodeError, OSError) as exc:
        module.fail_json(msg=f"soubory účtů nelze bezpečně přečíst: {type(exc).__name__}: {exc}")
    if result["problems"]:
        module.fail_json(msg="Účet nevyhovuje, nic neměním: " + "; ".join(result["problems"]), account=result)
    module.exit_json(changed=False, account=result)


if __name__ == "__main__":
    main()
