"""Pozitivní a negativní testy pro tools/ci/repo_guard.py (DEV-005).

Vzory tajemství se skládají za běhu, aby samotný testovací soubor neobsahoval
nic, co vypadá jako skutečné tajemství. Všechna data jsou syntetická.
"""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ci"))

import repo_guard  # noqa: E402

PINNED = "actions/checkout@" + "0" * 40


class RepoGuardTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, rel, content):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")

    def rules(self):
        return sorted({f.rule for f in repo_guard.scan(self.root)})

    def good_workflow(self, extra=""):
        return (
            "name: ci\non:\n  pull_request:\npermissions:\n  contents: read\n"
            "jobs:\n  a:\n    runs-on: ubuntu-24.04\n    steps:\n"
            f"      - uses: {PINNED}\n{extra}"
        )

    # --- pozitivní -----------------------------------------------------------
    def test_clean_repository_passes(self):
        self.write("README.md", "# Sentinel\n")
        self.write(".env.example", "SENTINEL_PROFILE=lab\n")
        self.write("schemas/x.json", '{"a": 1}\n')
        self.write(".github/workflows/ci.yml", self.good_workflow())
        self.assertEqual(repo_guard.scan(self.root), [])
        self.assertEqual(repo_guard.main(["x", str(self.root)]), 0)

    def test_local_action_and_docker_digest_allowed(self):
        wf = self.good_workflow("      - uses: ./local-action\n      - uses: docker://alpine@sha256:" + "a" * 64 + "\n")
        self.write(".github/workflows/ci.yml", wf)
        self.assertEqual(self.rules(), [])

    def test_real_repository_is_clean(self):
        self.assertEqual([str(f) for f in repo_guard.scan(ROOT)], [])

    # --- negativní -----------------------------------------------------------
    def test_forbidden_file_names(self):
        for name in ("deploy.pem", "id_ed25519", ".env", ".env.prod", "vault-password.txt"):
            with self.subTest(name=name):
                self._tmp.cleanup()
                self._tmp = tempfile.TemporaryDirectory()
                self.root = Path(self._tmp.name)
                self.write(name, "synthetic\n")
                self.assertEqual(self.rules(), ["forbidden-file"])

    def test_secret_patterns_detected_without_printing_value(self):
        samples = {
            "private-key": "-----BEGIN " + "OPENSSH PRIVATE KEY-----",
            "github-token": "ghp" + "_" + "A" * 36,
            "github-fine-grained-token": "github" + "_pat_" + "B" * 40,
            "aws-access-key-id": "AK" + "IA" + "C" * 16,
            "telegram-bot-token": "123456789:" + "AA" + "d" * 33,
            "ansible-vault-blob": "$ANSIBLE" + "_VAULT;1.1;AES256",
        }
        for rule, value in samples.items():
            with self.subTest(rule=rule):
                self.write("notes.txt", f"x\n{value}\n")
                findings = repo_guard.scan(self.root)
                self.assertEqual([f.rule for f in findings], ["secret"])
                self.assertIn(rule, findings[0].detail)
                self.assertEqual(findings[0].line, 2)
                self.assertNotIn(value, str(findings[0]))

    def test_workflow_without_permissions(self):
        self.write(".github/workflows/ci.yml", self.good_workflow().replace("permissions:\n  contents: read\n", ""))
        self.assertEqual(self.rules(), ["workflow-permissions"])

    def test_workflow_unpinned_action(self):
        self.write(".github/workflows/ci.yml", self.good_workflow("      - uses: actions/setup-python@v5\n"))
        self.assertEqual(self.rules(), ["workflow-pin"])

    def test_workflow_docker_without_digest(self):
        self.write(".github/workflows/ci.yml", self.good_workflow("      - uses: docker://alpine:3\n"))
        self.assertEqual(self.rules(), ["workflow-pin"])

    def test_workflow_pull_request_target_and_secrets(self):
        wf = self.good_workflow("      - run: echo ${{ secrets.X }}\n").replace("pull_request:", "pull_request_target:")
        self.write(".github/workflows/ci.yml", wf)
        self.assertEqual(self.rules(), ["workflow-secrets", "workflow-trigger"])

    def test_invalid_json(self):
        self.write("schemas/bad.json", '{"a": }\n')
        self.assertEqual(self.rules(), ["invalid-json"])
        self.assertEqual(repo_guard.main(["x", str(self.root)]), 1)


if __name__ == "__main__":
    unittest.main()
