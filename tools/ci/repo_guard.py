#!/usr/bin/env python3
"""Sentinel repo guard (DEV-005).

Deterministická kontrola repozitáře bez externích závislostí (pouze standardní
knihovna Pythonu). Spouští se v CI i lokálně:

    python3 tools/ci/repo_guard.py [kořen-repozitáře]

Kontroly:
  * zakázané názvy souborů (klíče, .env, vault hesla) – shodné s .gitignore,
  * vzory tajemství (privátní klíče, GitHub/AWS/Telegram tokeny),
  * GitHub Actions workflow: explicitní `permissions`, akce připnuté na plný
    commit SHA, zákaz `pull_request_target` a použití `secrets.*`,
  * všechny soubory *.json musí být platný JSON.

Skript nic nemění a nevyužívá síť. Nenulový návratový kód = nalezený problém.
Nálezy tajemství nevypisují hodnotu, jen soubor, řádek a typ.
"""

from __future__ import annotations

import fnmatch
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

MAX_TEXT_BYTES = 2 * 1024 * 1024

FORBIDDEN_NAME_PATTERNS = (
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "id_rsa*",
    "id_ed25519*",
    "id_ecdsa*",
    ".env",
    ".env.*",
    ".vault-pass",
    ".vault-password",
    "vault-password*",
)
ALLOWED_NAMES = {".env.example"}

SECRET_PATTERNS = (
    ("private-key", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----")),
    ("github-token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}\b")),
    ("github-fine-grained-token", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}\b")),
    ("aws-access-key-id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("telegram-bot-token", re.compile(r"\b[0-9]{8,10}:AA[A-Za-z0-9_-]{33}\b")),
    ("ansible-vault-blob", re.compile(r"^\$ANSIBLE_VAULT;", re.MULTILINE)),
)

SHA_PIN = re.compile(r"^[^@\s]+@[0-9a-f]{40}$")
USES_LINE = re.compile(r"^\s*(?:-\s*)?uses:\s*['\"]?([^'\"\s#]+)")
SECRETS_REF = re.compile(r"\$\{\{[^}]*\bsecrets\.")


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule: str
    detail: str

    def __str__(self) -> str:
        loc = f"{self.path}:{self.line}" if self.line else self.path
        return f"{loc}: [{self.rule}] {self.detail}"


def list_files(root: Path) -> list[Path]:
    """Soubory sledované Gitem; mimo Git repozitář všechny soubory kromě .git."""
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            check=True,
            capture_output=True,
        ).stdout
        names = [n for n in out.decode("utf-8", "surrogateescape").split("\0") if n]
        return sorted({root / n for n in names if (root / n).is_file()})
    except (OSError, subprocess.CalledProcessError):
        return sorted(p for p in root.rglob("*") if p.is_file() and ".git" not in p.relative_to(root).parts)


def read_text(path: Path) -> str | None:
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if len(data) > MAX_TEXT_BYTES or b"\0" in data[:8192]:
        return None
    return data.decode("utf-8", "replace")


def check_names(rel: str, name: str) -> list[Finding]:
    if name in ALLOWED_NAMES:
        return []
    for pattern in FORBIDDEN_NAME_PATTERNS:
        if fnmatch.fnmatch(name, pattern):
            return [Finding(rel, 0, "forbidden-file", f"název odpovídá zakázanému vzoru {pattern}")]
    return []


def check_secrets(rel: str, text: str) -> list[Finding]:
    findings = []
    for rule, pattern in SECRET_PATTERNS:
        for match in pattern.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            findings.append(Finding(rel, line, "secret", f"možné tajemství typu {rule} (hodnota nevypsána)"))
    return findings


def check_workflow(rel: str, text: str) -> list[Finding]:
    findings = []
    lines = text.splitlines()
    if not any(re.match(r"^permissions:", ln) for ln in lines):
        findings.append(Finding(rel, 0, "workflow-permissions", "chybí explicitní top-level 'permissions:'"))
    for no, ln in enumerate(lines, 1):
        stripped = ln.split("#", 1)[0]
        if re.search(r"\bpull_request_target\b", stripped):
            findings.append(Finding(rel, no, "workflow-trigger", "pull_request_target je zakázán"))
        if SECRETS_REF.search(stripped):
            findings.append(Finding(rel, no, "workflow-secrets", "workflow nesmí používat secrets.*"))
        m = USES_LINE.match(stripped)
        if m:
            ref = m.group(1)
            if ref.startswith("./"):
                continue
            if ref.startswith("docker://"):
                if "@sha256:" not in ref:
                    findings.append(Finding(rel, no, "workflow-pin", f"docker akce bez digestu: {ref}"))
                continue
            if not SHA_PIN.match(ref):
                findings.append(Finding(rel, no, "workflow-pin", f"akce není připnuta na plný commit SHA: {ref}"))
    return findings


def check_json(rel: str, text: str) -> list[Finding]:
    try:
        json.loads(text)
    except json.JSONDecodeError as exc:
        return [Finding(rel, exc.lineno, "invalid-json", exc.msg)]
    return []


def scan(root: Path) -> list[Finding]:
    root = root.resolve()
    findings: list[Finding] = []
    for path in list_files(root):
        rel = path.relative_to(root).as_posix()
        findings += check_names(rel, path.name)
        text = read_text(path)
        if text is None:
            continue
        findings += check_secrets(rel, text)
        if rel.startswith(".github/workflows/") and path.suffix in (".yml", ".yaml"):
            findings += check_workflow(rel, text)
        if path.suffix == ".json":
            findings += check_json(rel, text)
    return findings


def main(argv: list[str]) -> int:
    root = Path(argv[1]) if len(argv) > 1 else Path.cwd()
    findings = scan(root)
    for f in findings:
        print(f)
    print(f"repo_guard: {len(findings)} nález(ů)", file=sys.stderr)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
