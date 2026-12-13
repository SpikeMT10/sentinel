#!/usr/bin/env python3
"""Validace reportů Sentinel proti verzovaným schématům v1 (DEV-009).

    python3 tools/schema/validate_report.py SOUBOR.json [...]

Typ dokumentu určuje pole `schema` (např. `sentinel.check-result.v1`).
Neznámý typ, nevalidní JSON, překročený limit nebo porušení pravidel = chyba.
Chybová hlášení uvádějí cestu v dokumentu, nikoli hodnoty (mohou být citlivé).

Kromě JSON Schema kontroluje pravidla, která schéma vyjádřit neumí:
  * received_at >= observed_at, last_success_at <= observed_at,
  * časy faktů inventury <= generated_at,
  * velikost dokumentu a hloubka vnoření.

`effective_status()` převádí zastaralý výsledek na `unknown` (MASTER 1.0 §8:
zastaralý výstup se nezobrazuje jako úspěch).
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

SCHEMA_DIR = Path(__file__).resolve().parents[2] / "schemas" / "v1"
MAX_BYTES = 1024 * 1024
MAX_DEPTH = 16
DOC_TYPES = {
    "sentinel.check-result.v1": "urn:sentinel:schema:check-result:v1",
    "sentinel.host-inventory.v1": "urn:sentinel:schema:host-inventory:v1",
}


def _load_registry(schema_dir: Path = SCHEMA_DIR) -> Registry:
    resources = []
    for path in sorted(schema_dir.glob("*.schema.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(doc)
        resources.append((doc["$id"], Resource.from_contents(doc)))
    return Registry().with_resources(resources)


REGISTRY = _load_registry()


def parse_ts(value: str) -> datetime:
    return datetime.strptime(value.replace("Z", "+0000"), "%Y-%m-%dT%H:%M:%S%z" if "." not in value
                             else "%Y-%m-%dT%H:%M:%S.%f%z")


def _depth(obj, level: int = 1) -> int:
    if isinstance(obj, dict):
        return max([level] + [_depth(v, level + 1) for v in obj.values()])
    if isinstance(obj, list):
        return max([level] + [_depth(v, level + 1) for v in obj])
    return level


def _path(parts) -> str:
    return "$" + "".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in parts)


def _semantic(doc: dict) -> list[str]:
    errors = []
    kind = doc.get("schema")
    if kind == "sentinel.check-result.v1":
        observed = parse_ts(doc["observed_at"])
        if parse_ts(doc["received_at"]) < observed:
            errors.append("$.received_at: dřívější než observed_at")
        if doc.get("last_success_at") and parse_ts(doc["last_success_at"]) > observed:
            errors.append("$.last_success_at: pozdější než observed_at")
        for i, ev in enumerate(doc.get("evidence", [])):
            if parse_ts(ev["observed_at"]) > parse_ts(doc["received_at"]):
                errors.append(f"$.evidence[{i}].observed_at: pozdější než received_at")
    elif kind == "sentinel.host-inventory.v1":
        generated = parse_ts(doc["generated_at"])
        for name, fact in sorted(doc.get("facts", {}).items()):
            if parse_ts(fact["observed_at"]) > generated:
                errors.append(f"$.facts.{name}.observed_at: pozdější než generated_at")
    return errors


def validate_document(doc) -> list[str]:
    """Vrátí seznam chyb; prázdný seznam = validní dokument."""
    if not isinstance(doc, dict):
        return ["$: dokument musí být objekt"]
    if _depth(doc) > MAX_DEPTH:
        return [f"$: vnoření přesahuje {MAX_DEPTH} úrovní"]
    schema_id = DOC_TYPES.get(doc.get("schema"))
    if schema_id is None:
        return ["$.schema: neznámý nebo chybějící typ dokumentu"]
    validator = Draft202012Validator(REGISTRY.contents(schema_id), registry=REGISTRY)
    errors = sorted(f"{_path(e.absolute_path)}: porušeno pravidlo '{e.validator}'"
                    for e in validator.iter_errors(doc))
    if errors:
        return errors
    return _semantic(doc)


def validate_bytes(data: bytes) -> list[str]:
    if len(data) > MAX_BYTES:
        return [f"$: dokument přesahuje {MAX_BYTES} bajtů"]
    try:
        doc = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return [f"$: neplatný JSON ({type(exc).__name__})"]
    return validate_document(doc)


def effective_status(result: dict, now: datetime | None = None) -> str:
    """Stav k zobrazení: zastaralý nebo budoucí výsledek je vždy `unknown`."""
    now = now or datetime.now(timezone.utc)
    age = (now - parse_ts(result["observed_at"])).total_seconds()
    if age < 0 or age > result["max_age_seconds"]:
        return "unknown"
    return result["status"]


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("použití: validate_report.py SOUBOR.json [...]", file=sys.stderr)
        return 2
    failed = 0
    for name in argv[1:]:
        errors = validate_bytes(Path(name).read_bytes())
        print(f"{name}: {'OK' if not errors else 'NEVALIDNÍ'}")
        for err in errors:
            print(f"  {err}")
        failed += bool(errors)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
