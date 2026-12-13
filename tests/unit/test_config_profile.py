"""Testy konfiguračního profilu a inventáře (DEV-011). Všechna data jsou syntetická."""

import copy
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "config"))

import validate_config as vc  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "config-profile"
NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
H1 = "$.sentinel_preflight.hosts.lab-host-01"

# Očekávaný důvod odmítnutí každé nevalidní fixture: test neprojde,
# kdyby fixture selhala z jiného důvodu, než pro který byla vytvořena.
EXPECTED_INVALID = {
    "duplicate-host-id.yml": "$.sentinel_preflight.hosts.lab-host-02.sentinel_host_id: duplicitní host_id",
    "host-id-ip.yml": f"{H1}.sentinel_host_id: chybí nebo nemá tvar host_id",
    "host-id-missing.yml": f"{H1}.sentinel_host_id: chybí nebo nemá tvar host_id",
    "secret-var.yml": "$.sentinel_preflight.vars.ansible_password: název proměnné ukazuje na tajemství",
    "vault-tag.yml": "$: nepovolený YAML tag",
    "duplicate-yaml-key.yml": "$: duplicitní klíč v YAML",
    "root-user.yml": f"{H1}.ansible_user: root není povolen",
    "preflight-become.yml": f"{H1}.ansible_become: preflight se nesmí spouštět s become",
    "profile-r2.yml": f"{H1}.sentinel_profile.risk_policy.max_autonomous_class: porušeno pravidlo 'enum'",
    "profile-delegated-mutations.yml": f"{H1}.sentinel_profile.risk_policy.delegated_mutations: porušeno pravidlo 'const'",
    "profile-unknown-key.yml": f"{H1}.sentinel_profile: porušeno pravidlo 'additionalProperties'",
    "profile-timeout-too-long.yml": f"{H1}.sentinel_profile.collector.timeout_seconds: musí být kratší",
    "profile-overrides-host-id.yml": f"{H1}.sentinel_profile: sentinel_profile nesmí přepisovat",
    "exception-expired.yml": f"{H1}.sentinel_profile.exceptions[0].expires_at: výjimka vypršela",
    "exception-without-owner.yml": f"{H1}.sentinel_profile.exceptions[0]: porušeno pravidlo 'required'",
    "preflight-user-root-profile.yml": f"{H1}.sentinel_profile.access.preflight_user: porušeno pravidlo 'not'",
}


def inv(host_vars=None, group_vars=None):
    host = {"ansible_host": "192.0.2.10", "sentinel_host_id": "lab-host-01"}
    host.update(host_vars or {})
    group = {"hosts": {"lab-host-01": host}}
    if group_vars:
        group["vars"] = group_vars
    return {"sentinel_preflight": group}


class DefaultsTest(unittest.TestCase):
    def test_defaults_are_safe_and_valid(self):
        d = vc.load_defaults()
        self.assertEqual(d["risk_policy"], {"max_autonomous_class": "R0", "delegated_mutations": False})
        self.assertEqual(d["environment"], "lab")
        self.assertEqual(d["exceptions"], [])
        self.assertNotEqual(d["access"]["preflight_user"], "root")
        self.assertEqual(vc.validate_profile(vc.build_profile("lab-host-01", None, d), NOW), [])

    def test_defaults_contain_no_host_identity(self):
        self.assertNotIn("host_id", vc.load_defaults())


class FixtureTest(unittest.TestCase):
    def test_valid_fixtures_pass(self):
        files = sorted((FIX / "valid").glob("*.yml"))
        self.assertGreaterEqual(len(files), 1)
        for f in files:
            with self.subTest(f=f.name):
                errors, profiles = vc.validate_inventory_file(f, now=NOW)
                self.assertEqual(errors, [])
                self.assertTrue(profiles)

    def test_example_inventory_passes(self):
        errors, profiles = vc.validate_inventory_file(ROOT / "ansible" / "inventories" / "example-preflight.yml", now=NOW)
        self.assertEqual(errors, [])
        self.assertEqual(set(profiles), {"lab-host-01"})

    def test_invalid_fixtures_fail_for_expected_reason(self):
        files = {f.name for f in (FIX / "invalid").glob("*.yml")}
        self.assertEqual(files, set(EXPECTED_INVALID))
        for name, expected in EXPECTED_INVALID.items():
            with self.subTest(f=name):
                errors, profiles = vc.validate_inventory_file(FIX / "invalid" / name, now=NOW)
                self.assertEqual(profiles, {})
                self.assertTrue(any(e.startswith(expected) for e in errors), errors)

    def test_errors_do_not_echo_secret_values(self):
        errors, _ = vc.validate_inventory_file(FIX / "invalid" / "secret-var.yml", now=NOW)
        self.assertFalse(any("syntetické" in e for e in errors))


class MergeTest(unittest.TestCase):
    def test_override_merges_deeply_and_keeps_safe_defaults(self):
        errors, profiles = vc.validate_inventory_file(FIX / "valid" / "lab-two-hosts.yml", now=NOW)
        self.assertEqual(errors, [])
        p1, p2 = profiles["lab-host-01"], profiles["lab-host-02"]
        self.assertEqual(p1["risk_policy"]["max_autonomous_class"], "R0")
        self.assertEqual(p2["risk_policy"], {"max_autonomous_class": "R1", "delegated_mutations": False})
        self.assertEqual(p2["collector"]["interval_seconds"], 600)
        self.assertEqual(p2["reports"], {"retention_days": 90, "max_report_bytes": 1048576})
        self.assertEqual(p2["host_id"], "lab-host-02")

    def test_merge_does_not_mutate_defaults(self):
        d = vc.load_defaults()
        before = copy.deepcopy(d)
        vc.build_profile("lab-host-01", {"collector": {"interval_seconds": 900}}, d)
        self.assertEqual(d, before)

    def test_profile_must_be_mapping(self):
        errors, _ = vc.validate_inventory(inv({"sentinel_profile": ["R3"]}), now=NOW)
        self.assertTrue(any("sentinel_profile musí být mapování" in e for e in errors), errors)


class RuleTest(unittest.TestCase):
    def errors(self, host_vars=None, group_vars=None):
        return vc.validate_inventory(inv(host_vars, group_vars), now=NOW)[0]

    def test_minimal_host_passes(self):
        self.assertEqual(self.errors(), [])

    def test_host_id_must_not_equal_ansible_host(self):
        errs = self.errors({"ansible_host": "lab-host-01"})
        self.assertTrue(any("nesmí být shodný s ansible_host" in e for e in errs), errs)

    def test_ipv6_host_id_rejected(self):
        self.assertTrue(self.errors({"sentinel_host_id": "2001:db8::1"}))

    def test_secret_like_names_rejected_key_file_allowed(self):
        for name in ("ansible_ssh_pass", "ansible_become_password", "telegram_token", "api_key", "vault_secret"):
            with self.subTest(name=name):
                self.assertTrue(self.errors({name: "x"}))
        self.assertEqual(self.errors({"ansible_ssh_private_key_file": "~/.ssh/lab"}), [])

    def test_become_allowed_outside_preflight_group(self):
        inventory = {"sentinel_roles": {"hosts": {"lab-host-01": {"sentinel_host_id": "lab-host-01",
                                                                   "ansible_become": True}}}}
        self.assertEqual(vc.validate_inventory(inventory, now=NOW)[0], [])

    def test_become_false_allowed_in_preflight(self):
        self.assertEqual(self.errors({"ansible_become": False}), [])

    def test_ansible_user_must_match_preflight_user(self):
        errs = self.errors({"ansible_user": "admin"})
        self.assertTrue(any("neodpovídá access.preflight_user" in e for e in errs), errs)

    def test_valid_exception_accepted_and_far_expiry_rejected(self):
        exc = {"id": "ssh-any", "scope": "ssh", "owner": "owner", "reason": "Syntetický důvod.",
               "expires_at": "2027-03-01T00:00:00Z"}
        self.assertEqual(self.errors({"sentinel_profile": {"exceptions": [exc]}}), [])
        far = dict(exc, expires_at="2028-12-31T00:00:00Z")
        errs = self.errors({"sentinel_profile": {"exceptions": [far]}})
        self.assertTrue(any("expirace dále než" in e for e in errs), errs)

    def test_duplicate_exception_ids_rejected(self):
        exc = {"id": "ssh-any", "scope": "ssh", "owner": "owner", "reason": "Syntetický důvod.",
               "expires_at": "2027-03-01T00:00:00Z"}
        errs = self.errors({"sentinel_profile": {"exceptions": [exc, exc]}})
        self.assertTrue(any("duplicitní ID výjimky" in e for e in errs), errs)

    def test_max_age_shorter_than_interval_rejected(self):
        errs = self.errors({"sentinel_profile": {"collector": {"max_age_seconds": 120}}})
        self.assertTrue(any("max_age_seconds" in e for e in errs), errs)

    def test_conflicting_host_id_across_groups_rejected(self):
        inventory = {
            "a": {"hosts": {"h": {"sentinel_host_id": "lab-host-01"}}},
            "b": {"hosts": {"h": {"sentinel_host_id": "lab-host-02"}}},
        }
        errs = vc.validate_inventory(inventory, now=NOW)[0]
        self.assertTrue(any("rozdílnou hodnotou" in e for e in errs), errs)

    def test_group_vars_inherited_by_children(self):
        inventory = {"all": {"vars": {"ansible_user": "root"},
                             "children": {"sentinel_preflight": {"hosts": {"h": {"sentinel_host_id": "lab-host-01"}}}}}}
        errs = vc.validate_inventory(inventory, now=NOW)[0]
        self.assertTrue(any("ansible_user: root není povolen" in e for e in errs), errs)

    def test_unknown_group_key_and_empty_inventory_rejected(self):
        self.assertTrue(vc.validate_inventory({"g": {"hostz": {}}}, now=NOW)[0])
        self.assertTrue(vc.validate_inventory({}, now=NOW)[0])
        self.assertTrue(vc.validate_inventory(["not", "a", "mapping"], now=NOW)[0])


class CliTest(unittest.TestCase):
    def run_cli(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = vc.main(["validate_config.py", *args])
        return code, buf.getvalue()

    def test_exit_codes(self):
        self.assertEqual(self.run_cli(str(FIX / "valid" / "lab-two-hosts.yml"))[0], 0)
        self.assertEqual(self.run_cli(str(FIX / "invalid" / "profile-r2.yml"))[0], 1)
        self.assertEqual(self.run_cli()[0], 2)

    def test_print_emits_profiles_without_addresses(self):
        code, out = self.run_cli(str(FIX / "valid" / "lab-two-hosts.yml"), "--print")
        self.assertEqual(code, 0)
        self.assertEqual(set(json.loads(out)), {"lab-host-01", "lab-host-02"})
        self.assertNotIn("192.0.2.", out)


if __name__ == "__main__":
    unittest.main()
