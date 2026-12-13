#!/usr/bin/python
# -*- coding: utf-8 -*-
"""Ansible modul: posouzení služebního účtu Sentinel (DEV-012). Jen čte; logika v module_utils."""

from __future__ import annotations

import re

DOCUMENTATION = r"""
module: sentinel_account_check
short_description: Posouzení účtu sentinel, jeho sudo oprávnění a subuid/subgid pouze pro čtení
description:
  - Čte soubory účtů, sudoers, doas.conf, login.defs a stav domovského adresáře a vrací stav účtu a problémy.
  - Je-li nainstalováno sudo, ověří navíc `sudo -n -l -U <účet>`, že účet nemá žádné sudo oprávnění.
  - Nic nemění. Při problému nebo nejistotě selže (fail-closed); role tak konflikt odmítne místo přepsání.
options:
  name: {description: Jméno účtu., required: true, type: str}
  home: {description: Očekávaný domovský adresář., required: true, type: str}
  shell: {description: Očekávaný shell bez přihlášení., required: false, type: str, default: /usr/sbin/nologin}
  phase: {description: pre (před změnou) nebo post (ověření výsledku)., required: true, type: str, choices: [pre, post]}
  subid_count: {description: Minimální velikost rozsahu subuid/subgid., required: false, type: int, default: 65536}
"""

from ansible.module_utils.basic import AnsibleModule
from ansible.module_utils.sentinel_account_core import ParseError, assess, read_files

NAME = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
SUDO_PATHS = ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]


def sudo_check(module, name):
    """Druhá, nezávislá kontrola přes sudo samotné (pokud je nainstalováno)."""
    sudo = module.get_bin_path("sudo", required=False, opt_dirs=SUDO_PATHS)
    if sudo is None:
        return []
    rc, out, err = module.run_command([sudo, "-n", "-l", "-U", name], environ_update={"LC_ALL": "C"})
    text = f"{out}\n{err}"
    if "is not allowed to run sudo" in text:
        return []
    return ["sudo -l hlásí oprávnění účtu nebo nejednoznačný výsledek"]


def main():
    module = AnsibleModule(
        argument_spec={"name": {"type": "str", "required": True},
                       "home": {"type": "str", "required": True},
                       "shell": {"type": "str", "required": False, "default": "/usr/sbin/nologin"},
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
        result = assess(p["name"], p["home"], read_files(home=p["home"]), p["phase"], p["subid_count"], p["shell"])
    except (ParseError, UnicodeDecodeError, OSError, ValueError) as exc:
        module.fail_json(msg=f"soubory účtů nelze bezpečně posoudit, nic neměním: {type(exc).__name__}: {exc}")
    if result["exists"]:
        result["problems"].extend(sudo_check(module, p["name"]))
    if result["problems"]:
        module.fail_json(msg="Účet nevyhovuje, nic neměním: " + "; ".join(result["problems"]), account=result)
    module.exit_json(changed=False, account=result)


if __name__ == "__main__":
    main()
