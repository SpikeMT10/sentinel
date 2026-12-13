"""Testy datového kontraktu reportů v1 (DEV-009). Všechna data jsou syntetická."""

import copy
import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "schema"))

import validate_report as vr  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "report-contract"

# Očekávaný důvod odmítnutí každé nevalidní fixture: test tak neprojde,
# kdyby fixture selhala z jiného důvodu, než pro který byla vytvořena.
EXPECTED_INVALID = {
    "check-result-bad-status.json": "$.status: porušeno pravidlo 'enum'",
    "check-result-non-utc-time.json": "$.observed_at: porušeno pravidlo 'pattern'",
    "check-result-ok-without-success.json": "$.last_success_at:",
    "inventory-unknown-with-value.json": "$.facts.firewall.value: porušeno pravidlo 'type'",
    "inventory-console-not-owner.json": "$.facts.console.source: porušeno pravidlo 'const'",
    "inventory-not-read-only.json": "$.collector.mode: porušeno pravidlo 'const'",
    "inventory-missing-ssh.json": "$.facts: porušeno pravidlo 'required'",
}


def load(name):
    return json.loads((FIX / "valid" / name).read_text(encoding="utf-8"))


class FixtureTest(unittest.TestCase):
    def test_valid_fixtures_pass(self):
        files = sorted((FIX / "valid").glob("*.json"))
        self.assertGreaterEqual(len(files), 3)
        for f in files:
            with self.subTest(f=f.name):
                self.assertEqual(vr.validate_bytes(f.read_bytes()), [])

    def test_invalid_fixtures_fail_for_expected_reason(self):
        files = {f.name for f in (FIX / "invalid").glob("*.json")}
        self.assertEqual(files, set(EXPECTED_INVALID))
        for name, expected in EXPECTED_INVALID.items():
            with self.subTest(f=name):
                errors = vr.validate_bytes((FIX / "invalid" / name).read_bytes())
                self.assertTrue(any(e.startswith(expected) for e in errors), errors)

    def test_cli_exit_codes(self):
        self.assertEqual(vr.main(["x", str(FIX / "valid" / "check-result-ok.json")]), 0)
        self.assertEqual(vr.main(["x", str(FIX / "invalid" / "inventory-missing-ssh.json")]), 1)
        self.assertEqual(vr.main(["x"]), 2)


class ContractRulesTest(unittest.TestCase):
    def setUp(self):
        self.ok = load("check-result-ok.json")
        self.inv = load("host-inventory-lab.json")

    def assertRejected(self, doc, prefix):
        errors = vr.validate_document(doc)
        self.assertTrue(any(e.startswith(prefix) for e in errors), errors)

    def test_unknown_document_type_rejected(self):
        for value in (None, "sentinel.check-result.v2", "other"):
            doc = copy.deepcopy(self.ok)
            doc["schema"] = value
            self.assertEqual(vr.validate_document(doc), ["$.schema: neznámý nebo chybějící typ dokumentu"])
        self.assertEqual(vr.validate_document([]), ["$: dokument musí být objekt"])

    def test_unexpected_field_rejected(self):
        doc = copy.deepcopy(self.ok)
        doc["password"] = "synthetic"
        self.assertRejected(doc, "$: porušeno pravidlo 'additionalProperties'")

    def test_required_fields(self):
        for field in ("host_id", "observed_at", "status", "last_success_at", "max_age_seconds", "evidence"):
            with self.subTest(field=field):
                doc = copy.deepcopy(self.ok)
                del doc[field]
                self.assertRejected(doc, "$: porušeno pravidlo 'required'")

    def test_unknown_requires_reason(self):
        doc = copy.deepcopy(self.ok)
        doc["status"] = "unknown"
        self.assertRejected(doc, "$: porušeno pravidlo 'required'")

    def test_host_id_rejects_ip_and_uppercase(self):
        for value in ("192.0.2.10", "Lab-Host", "-lab", "a"):
            with self.subTest(value=value):
                doc = copy.deepcopy(self.ok)
                doc["host_id"] = value
                self.assertRejected(doc, "$.host_id: porušeno pravidlo 'pattern'")

    def test_evidence_limits(self):
        doc = copy.deepcopy(self.ok)
        doc["evidence"] = []
        self.assertRejected(doc, "$.evidence: porušeno pravidlo 'minItems'")
        doc = copy.deepcopy(self.ok)
        doc["evidence"][0]["excerpt"] = "x" * 1025
        self.assertRejected(doc, "$.evidence[0].excerpt: porušeno pravidlo 'maxLength'")

    def test_time_order(self):
        doc = copy.deepcopy(self.ok)
        doc["received_at"] = "2026-12-13T09:59:59Z"
        self.assertEqual(vr.validate_document(doc), ["$.received_at: dřívější než observed_at",
                                                     "$.evidence[0].observed_at: pozdější než received_at"])
        doc = copy.deepcopy(self.ok)
        doc["last_success_at"] = "2026-12-13T10:00:01Z"
        self.assertEqual(vr.validate_document(doc), ["$.last_success_at: pozdější než observed_at"])
        inv = copy.deepcopy(self.inv)
        inv["facts"]["os"]["observed_at"] = "2026-12-13T10:00:01Z"
        self.assertEqual(vr.validate_document(inv), ["$.facts.os.observed_at: pozdější než generated_at"])

    def test_additional_fact_must_follow_fact_shape(self):
        inv = copy.deepcopy(self.inv)
        inv["facts"]["cpu"] = {"value": 1}
        self.assertRejected(inv, "$.facts.cpu: porušeno pravidlo 'required'")

    def test_known_fact_requires_value(self):
        inv = copy.deepcopy(self.inv)
        inv["facts"]["os"]["value"] = None
        self.assertRejected(inv, "$.facts.os.value: porušeno pravidlo 'not'")

    def test_size_and_depth_limits(self):
        self.assertEqual(vr.validate_bytes(b" " * (vr.MAX_BYTES + 1)), [f"$: dokument přesahuje {vr.MAX_BYTES} bajtů"])
        self.assertEqual(vr.validate_bytes(b"{bad"), ["$: neplatný JSON (JSONDecodeError)"])
        deep = copy.deepcopy(self.ok)
        nested = {}
        deep["actual"] = nested
        for _ in range(vr.MAX_DEPTH):
            nested["n"] = {}
            nested = nested["n"]
        self.assertEqual(vr.validate_document(deep), [f"$: vnoření přesahuje {vr.MAX_DEPTH} úrovní"])

    def test_errors_do_not_echo_values(self):
        doc = copy.deepcopy(self.ok)
        doc["check_id"] = "SYNTHETIC-SECRET-VALUE"
        errors = vr.validate_document(doc)
        self.assertTrue(errors)
        self.assertFalse(any("SYNTHETIC-SECRET-VALUE" in e for e in errors))


class EffectiveStatusTest(unittest.TestCase):
    def setUp(self):
        self.ok = load("check-result-ok.json")  # observed 10:00:00Z, max_age 900 s

    def at(self, hhmmss):
        return datetime.strptime(f"2026-12-13T{hhmmss}+0000", "%Y-%m-%dT%H:%M:%S%z")

    def test_fresh_result_keeps_status(self):
        self.assertEqual(vr.effective_status(self.ok, self.at("10:15:00")), "ok")

    def test_stale_result_is_unknown_never_ok(self):
        self.assertEqual(vr.effective_status(self.ok, self.at("10:15:01")), "unknown")

    def test_future_result_is_unknown(self):
        self.assertEqual(vr.effective_status(self.ok, self.at("09:59:59")), "unknown")

    def test_default_now_is_utc(self):
        self.assertEqual(vr.effective_status(self.ok), "unknown")  # fixture je z minulosti
        self.assertIsNotNone(datetime.now(timezone.utc).tzinfo)


class SchemaFilesTest(unittest.TestCase):
    def test_schemas_are_valid_and_ids_unique(self):
        ids = []
        for path in sorted((ROOT / "schemas" / "v1").glob("*.schema.json")):
            doc = json.loads(path.read_text(encoding="utf-8"))
            vr.Draft202012Validator.check_schema(doc)
            ids.append(doc["$id"])
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), 4)  # common, check-result, host-inventory, host-profile (DEV-011)


if __name__ == "__main__":
    unittest.main()
