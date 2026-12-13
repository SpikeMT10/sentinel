#!/usr/bin/env python3
"""Validace inventáře a konfiguračního profilu hostů Sentinel (DEV-011).

    python3 tools/config/validate_config.py INVENTÁŘ.yml [--print]

Vstupem je Ansible inventář ve formátu YAML. Pro každý host:
  * `sentinel_host_id` je povinný, má tvar `host_id` ze schématu common v1,
    není to adresa z `ansible_host` a je v celém inventáři unikátní;
  * výsledný profil = bezpečné výchozí hodnoty
    (`config/defaults/host-profile.defaults.json`) + přepisy z proměnné
    `sentinel_profile`; musí odpovídat `sentinel.host-profile.v1`
    a sémantickým pravidlům níže;
  * hosté skupiny `sentinel_preflight` nesmí mít `ansible_become`
    a žádný host nesmí mít `ansible_user: root`.

V inventáři nikde nesmí být proměnná, jejíž název ukazuje na tajemství
(heslo, token, klíč, vault), ani YAML tag `!vault` a podobné: tajemství do Gitu
nepatří ani šifrovaná. Duplicitní klíče v YAML jsou chyba (jinak by se tiše
přepsaly).

Chybová hlášení uvádějí cestu, nikdy hodnotu. `--print` vypíše výsledné
profily jako JSON (neobsahují tajemství ani adresy).
"""

from __future__ import annotations

import copy
import ipaddress
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "schema"))

import validate_report as vr  # noqa: E402  (sdílený registr schémat v1)

DEFAULTS_PATH = ROOT / "config" / "defaults" / "host-profile.defaults.json"
PROFILE_SCHEMA_ID = "urn:sentinel:schema:host-profile:v1"
HOST_ID_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,61}[a-z0-9])$")
MAX_INVENTORY_BYTES = 256 * 1024
MAX_EXCEPTION_DAYS = 365
PREFLIGHT_GROUP = "sentinel_preflight"
GROUP_KEYS = {"hosts", "vars", "children"}

# Názvy proměnných, které by nesly tajemství. Cesta ke klíči (…_key_file) je povolena,
# protože ukazuje mimo repozitář a sama tajemstvím není.
SECRET_VAR_RE = re.compile(
    r"(pass(word|wd)?|secret|token|api_?key|private_key(?!_file)|vault|credential)",
    re.IGNORECASE,
)


class ConfigError(Exception):
    pass


class _StrictLoader(yaml.SafeLoader):
    """SafeLoader, který odmítne duplicitní klíče (jinak by se tiše přepsaly)."""


def _construct_mapping(loader, node, deep=False):
    keys = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in keys:
            raise ConfigError(f"duplicitní klíč v YAML (řádek {key_node.start_mark.line + 1})")
        keys.add(key)
    return yaml.SafeLoader.construct_mapping(loader, node, deep=deep)


_StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


def load_inventory_text(text: str):
    try:
        return yaml.load(text, Loader=_StrictLoader)  # noqa: S506 – SafeLoader podtřída
    except yaml.constructor.ConstructorError as exc:
        line = exc.problem_mark.line + 1 if exc.problem_mark else "?"
        raise ConfigError(f"nepovolený YAML tag nebo konstrukce (řádek {line}); tajemství ani !vault do inventáře nepatří")
    except yaml.YAMLError as exc:
        raise ConfigError(f"neplatný YAML ({type(exc).__name__})")


def load_defaults(path: Path = DEFAULTS_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def deep_merge(base: dict, override: dict) -> dict:
    """Slovníky se slučují rekurzivně, ostatní hodnoty (včetně seznamů) přepis nahradí."""
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _secret_var_errors(where: str, variables: dict) -> list[str]:
    return [f"{where}.{name}: název proměnné ukazuje na tajemství – tajemství do inventáře v Gitu nepatří"
            for name in sorted(map(str, variables)) if SECRET_VAR_RE.search(name)]


def collect_hosts(inventory) -> tuple[dict, list[str]]:
    """Projde skupiny (hosts/vars/children) a vrátí {host: {"vars": …, "groups": {…}}}.

    Proměnné se dědí z rodičovské skupiny do potomků, proměnné hostu mají přednost.
    Host ve více skupinách: proměnné se slučují; rozpor v Sentinel proměnných je chyba.
    """
    errors: list[str] = []
    hosts: dict[str, dict] = {}
    if not isinstance(inventory, dict) or not inventory:
        return {}, ["$: inventář musí být neprázdné mapování skupin"]

    def walk(name: str, group, inherited: dict, path: str, stack: tuple):
        if name in stack:
            errors.append(f"{path}: cyklus ve skupinách")
            return
        if group is None:
            group = {}
        if not isinstance(group, dict):
            errors.append(f"{path}: skupina musí být mapování")
            return
        for key in sorted(set(map(str, group)) - GROUP_KEYS):
            errors.append(f"{path}.{key}: neznámý klíč skupiny")
        group_vars = group.get("vars") or {}
        if not isinstance(group_vars, dict):
            errors.append(f"{path}.vars: musí být mapování")
            group_vars = {}
        errors.extend(_secret_var_errors(f"{path}.vars", group_vars))
        merged = {**inherited, **group_vars}
        group_hosts = group.get("hosts") or {}
        if not isinstance(group_hosts, dict):
            errors.append(f"{path}.hosts: musí být mapování")
            group_hosts = {}
        for host, host_vars in group_hosts.items():
            host = str(host)
            host_vars = host_vars or {}
            hpath = f"{path}.hosts.{host}"
            if not isinstance(host_vars, dict):
                errors.append(f"{hpath}: proměnné hostu musí být mapování")
                continue
            errors.extend(_secret_var_errors(hpath, host_vars))
            entry = hosts.setdefault(host, {"vars": {}, "groups": set(), "path": hpath})
            for key in ("sentinel_host_id", "sentinel_profile"):
                if key in host_vars and key in entry["vars"] and entry["vars"][key] != host_vars[key]:
                    errors.append(f"{hpath}.{key}: host je ve více skupinách s rozdílnou hodnotou")
            entry["vars"] = {**entry["vars"], **merged, **host_vars}
            entry["groups"].update(stack + (name,))
        children = group.get("children") or {}
        if not isinstance(children, dict):
            errors.append(f"{path}.children: musí být mapování")
            return
        for child, child_group in children.items():
            walk(str(child), child_group, merged, f"{path}.children.{child}", stack + (name,))

    for name, group in inventory.items():
        walk(str(name), group, {}, f"$.{name}", ())
    return hosts, errors


def build_profile(host_id: str, override, defaults: dict) -> dict:
    if override is None:
        override = {}
    if not isinstance(override, dict):
        raise ConfigError("sentinel_profile musí být mapování")
    if "host_id" in override or "schema" in override:
        raise ConfigError("sentinel_profile nesmí přepisovat schema ani host_id")
    profile = deep_merge(defaults, override)
    profile["host_id"] = host_id
    return profile


def validate_profile(profile: dict, now: datetime | None = None) -> list[str]:
    """Vrátí chyby výsledného profilu (schéma + sémantika); prázdný seznam = validní."""
    validator = Draft202012Validator(vr.REGISTRY.contents(PROFILE_SCHEMA_ID), registry=vr.REGISTRY)
    errors = sorted(f"{vr._path(e.absolute_path)}: porušeno pravidlo '{e.validator}'"
                    for e in validator.iter_errors(profile))
    if errors:
        return errors
    now = now or datetime.now(timezone.utc)
    col = profile["collector"]
    if col["timeout_seconds"] >= col["interval_seconds"]:
        errors.append("$.collector.timeout_seconds: musí být kratší než interval_seconds")
    if col["max_age_seconds"] < col["interval_seconds"]:
        errors.append("$.collector.max_age_seconds: nesmí být kratší než interval_seconds (výsledek by byl vždy zastaralý)")
    seen = set()
    for i, exc in enumerate(profile["exceptions"]):
        if exc["id"] in seen:
            errors.append(f"$.exceptions[{i}].id: duplicitní ID výjimky")
        seen.add(exc["id"])
        expires = vr.parse_ts(exc["expires_at"])
        if expires <= now:
            errors.append(f"$.exceptions[{i}].expires_at: výjimka vypršela")
        elif expires > now + timedelta(days=MAX_EXCEPTION_DAYS):
            errors.append(f"$.exceptions[{i}].expires_at: expirace dále než {MAX_EXCEPTION_DAYS} dní")
    return errors


def _is_ip(value) -> bool:
    try:
        ipaddress.ip_address(str(value))
        return True
    except ValueError:
        return False


def validate_inventory(inventory, defaults: dict | None = None, now: datetime | None = None):
    """Vrátí (chyby, {host_id: profil}). Při jakékoli chybě se profily nemají použít."""
    defaults = load_defaults() if defaults is None else defaults
    hosts, errors = collect_hosts(inventory)
    if not hosts and not errors:
        errors.append("$: inventář neobsahuje žádný host")
    profiles: dict[str, dict] = {}
    owners: dict[str, str] = {}
    for host in sorted(hosts):
        entry = hosts[host]
        hvars, path = entry["vars"], entry["path"]
        host_id = hvars.get("sentinel_host_id")
        if not isinstance(host_id, str) or not HOST_ID_RE.match(host_id) or _is_ip(host_id):
            errors.append(f"{path}.sentinel_host_id: chybí nebo nemá tvar host_id (ne IP adresa)")
            continue
        if host_id == str(hvars.get("ansible_host", "")):
            errors.append(f"{path}.sentinel_host_id: nesmí být shodný s ansible_host")
        if host_id in owners:
            errors.append(f"{path}.sentinel_host_id: duplicitní host_id (už má host {owners[host_id]})")
            continue
        owners[host_id] = host
        if str(hvars.get("ansible_user", "")) == "root":
            errors.append(f"{path}.ansible_user: root není povolen")
        if PREFLIGHT_GROUP in entry["groups"] and hvars.get("ansible_become") not in (None, False, "false", "no"):
            errors.append(f"{path}.ansible_become: preflight se nesmí spouštět s become")
        try:
            profile = build_profile(host_id, hvars.get("sentinel_profile"), defaults)
        except ConfigError as exc:
            errors.append(f"{path}.sentinel_profile: {exc}")
            continue
        perr = validate_profile(profile, now)
        errors.extend(f"{path}.sentinel_profile{e[1:]}" for e in perr)
        if not perr:
            preflight_user = profile["access"]["preflight_user"]
            if PREFLIGHT_GROUP in entry["groups"] and hvars.get("ansible_user", preflight_user) != preflight_user:
                errors.append(f"{path}.ansible_user: neodpovídá access.preflight_user profilu")
            profiles[host_id] = profile
    return errors, (profiles if not errors else {})


def validate_inventory_file(path: Path, now: datetime | None = None):
    data = path.read_bytes()
    if len(data) > MAX_INVENTORY_BYTES:
        return [f"$: inventář přesahuje {MAX_INVENTORY_BYTES} bajtů"], {}
    try:
        inventory = load_inventory_text(data.decode("utf-8"))
    except UnicodeDecodeError:
        return ["$: inventář není UTF-8"], {}
    except ConfigError as exc:
        return [f"$: {exc}"], {}
    return validate_inventory(inventory, now=now)


def main(argv: list[str]) -> int:
    args = [a for a in argv[1:] if a != "--print"]
    if len(args) != 1:
        print("použití: validate_config.py INVENTÁŘ.yml [--print]", file=sys.stderr)
        return 2
    errors, profiles = validate_inventory_file(Path(args[0]))
    if errors:
        print(f"{args[0]}: NEVALIDNÍ")
        for err in errors:
            print(f"  {err}")
        return 1
    if "--print" in argv:
        print(json.dumps(profiles, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(f"{args[0]}: OK ({len(profiles)} host(ů))")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
