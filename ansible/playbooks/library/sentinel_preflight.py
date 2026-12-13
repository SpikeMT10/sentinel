#!/usr/bin/python
# -*- coding: utf-8 -*-
"""Ansible modul: Sentinel read-only preflight (DEV-010). Logika je v module_utils."""

from __future__ import annotations

import re

DOCUMENTATION = r"""
module: sentinel_preflight
short_description: Neprivilegovaná inventura hostu Sentinel pouze pro čtení
description:
  - Vrací dokument sentinel.host-inventory.v1. Nic na hostu nemění; odmítne běh pod root.
options:
  host_id:
    description: Stabilní identifikátor hostu přidělený vlastníkem.
    required: true
    type: str
  console_confirmation:
    description: Potvrzení nezávislé konzole vlastníkem (confirmed, date v UTC, ref).
    required: false
    type: dict
"""

from ansible.module_utils.basic import AnsibleModule
from ansible.module_utils.sentinel_preflight_core import Collector, PreflightRefused

HOST_ID = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,61}[a-z0-9])$")
UTC_TS = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?Z$")


def main():
    module = AnsibleModule(
        argument_spec={"host_id": {"type": "str", "required": True},
                       "console_confirmation": {"type": "dict", "required": False, "default": None}},
        supports_check_mode=True,
    )
    host_id = module.params["host_id"]
    if not HOST_ID.match(host_id):
        module.fail_json(msg="host_id neodpovídá formátu (malá písmena, číslice, pomlčky; ne IP adresa)")
    confirmation = module.params["console_confirmation"]
    if confirmation and not UTC_TS.match(str(confirmation.get("date", ""))):
        module.fail_json(msg="console_confirmation.date musí být UTC čas ve tvaru RFC 3339 se Z")
    try:
        report = Collector().collect(host_id, confirmation)
    except PreflightRefused as exc:
        module.fail_json(msg=str(exc))
    module.exit_json(changed=False, report=report)


if __name__ == "__main__":
    main()
