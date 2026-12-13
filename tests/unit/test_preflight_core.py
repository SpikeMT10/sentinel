"""Unit testy jádra read-only preflightu (DEV-010).

Používají syntetický kořenový adresář a podvržené výstupy allowlistovaných
příkazů; nic se nespouští na skutečném hostu. Všechna data jsou syntetická.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ansible" / "playbooks" / "module_utils"))
sys.path.insert(0, str(ROOT / "tools" / "schema"))

import sentinel_preflight_core as core  # noqa: E402

try:
    import validate_report as vr  # noqa: E402
except ImportError:  # jsonschema není nainstalován
    vr = None

CLOCK = "2026-12-13T10:00:00.000000Z"

CMD_OUT = {
    "ip4_addr": json.dumps([
        {"ifname": "lo", "addr_info": [{"local": "127.0.0.1", "prefixlen": 8, "scope": "host"}]},
        {"ifname": "eth0", "addr_info": [{"local": "192.0.2.10", "prefixlen": 24, "scope": "global"}]}]),
    "ip6_addr": json.dumps([
        {"ifname": "eth0", "addr_info": [{"local": "2001:db8::10", "prefixlen": 64, "scope": "global"}]}]),
    "ip4_route": json.dumps([{"dst": "default", "gateway": "192.0.2.1"}, {"dst": "192.0.2.0/24"},
                             {"dst": "10.20.0.0/16"}, {"dst": "169.254.169.254"}]),
    "ip6_route": json.dumps([{"dst": "2001:db8::/64"}]),
    "listening": "tcp LISTEN 0 128 0.0.0.0:22 0.0.0.0:*\ntcp LISTEN 0 128 [::]:22 [::]:*\n"
                 "udp UNCONN 0 0 127.0.0.1:323 0.0.0.0:*\n",
}


def fake_runner(outputs):
    calls = []

    def run(name):
        calls.append(name)
        value = outputs[name]
        if isinstance(value, Exception):
            raise value
        return value
    run.calls = calls
    return run


class PreflightCoreTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        files = {
            "etc/os-release": 'PRETTY_NAME="Debian GNU/Linux 13 (trixie)"\nID=debian\nVERSION_ID="13"\nVERSION_CODENAME=trixie\n',
            "etc/passwd": "root:x:0:0:root:/root:/bin/bash\ndaemon:x:1:1::/usr/sbin:/usr/sbin/nologin\n"
                          "admin:x:1000:1000::/home/admin:/bin/bash\npreflight:x:1001:1001::/home/preflight:/bin/bash\n",
            "etc/group": "sudo:x:27:admin\ndocker:x:998:\n",
            "etc/ssh/sshd_config": "Include /etc/ssh/sshd_config.d/*.conf\nPort 22\nPermitRootLogin yes\n"
                                   "PasswordAuthentication yes\nMatch User admin\n  PasswordAuthentication no\n",
            "etc/ssh/sshd_config.d/10-hardening.conf": "PermitRootLogin no\n# komentář\nPasswordAuthentication no\n",
            "sys/fs/cgroup/cgroup.controllers": "cpu memory pids io\n",
            "etc/ufw/ufw.conf": "ENABLED=yes\n",
            "etc/default/ufw": 'IPV6=yes\nDEFAULT_INPUT_POLICY="DROP"\n',
            "proc/meminfo": "MemTotal:  990208 kB\nSwapTotal: 0 kB\n",
            "proc/mounts": f"overlay / overlay rw 0 0\nproc /proc proc rw 0 0\n",
            "usr/sbin/ufw": "",
        }
        for rel, content in files.items():
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
        self.runner = fake_runner(dict(CMD_OUT))

    def tearDown(self):
        self._tmp.cleanup()

    def collector(self, uid=1001, runner=None):
        return core.Collector(root=str(self.root), runner=runner or self.runner, clock=lambda: CLOCK, uid=uid)

    def report(self, **kw):
        return self.collector(**kw).collect("lab-host-01", {"confirmed": True, "date": "2026-12-01T12:00:00Z",
                                                            "ref": "DEV-006"})

    # --- bezpečnostní hranice --------------------------------------------------
    def test_refuses_root(self):
        with self.assertRaises(core.PreflightRefused):
            self.collector(uid=0).collect("lab-host-01")
        self.assertEqual(self.runner.calls, [])  # před odmítnutím se nic nespustí

    def test_only_allowlisted_commands_reachable(self):
        c = self.collector()
        with self.assertRaises(core.PreflightRefused):
            c.cmd("rm")
        self.report()
        self.assertTrue(set(self.runner.calls) <= set(core.ALLOWED_COMMANDS))

    def test_allowlist_contains_no_mutating_or_shell_commands(self):
        forbidden = {"sh", "bash", "sudo", "su", "apt", "apt-get", "dpkg", "systemctl", "ufw", "nft", "iptables",
                     "docker", "rm", "mv", "cp", "tee", "useradd", "usermod", "chmod", "chown", "kill"}
        for name, argv in core.ALLOWED_COMMANDS.items():
            with self.subTest(name=name):
                self.assertNotIn(argv[0], forbidden)
                self.assertNotIn("add", argv)
                self.assertNotIn("del", argv)
                self.assertNotIn("flush", argv)

    def test_real_runner_rejects_missing_binary_and_uses_no_shell(self):
        original = dict(core.ALLOWED_COMMANDS)
        try:
            core.ALLOWED_COMMANDS["x"] = ["sentinel-nonexistent-binary"]
            with self.assertRaises(FileNotFoundError):
                core.Collector._run("x")
        finally:
            core.ALLOWED_COMMANDS.clear()
            core.ALLOWED_COMMANDS.update(original)

    def test_root_filesystem_not_modified(self):
        before = {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in self.root.rglob("*")}
        self.report()
        after = {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in self.root.rglob("*")}
        self.assertEqual(before, after)

    # --- obsah faktů -----------------------------------------------------------
    def test_facts_content(self):
        f = self.report()["facts"]
        self.assertEqual(f["os"]["value"]["id"], "debian")
        self.assertEqual(f["os"]["value"]["version_id"], "13")
        acc = f["accounts"]["value"]
        self.assertEqual(acc["uid0_accounts"], ["root"])
        self.assertEqual(acc["sudo_group"], ["admin"])
        self.assertEqual(acc["login_accounts"], ["admin", "preflight", "root"])
        self.assertFalse(acc["sentinel_account_present"])
        ssh = f["ssh"]["value"]
        # Include je před hlavními direktivami a sshd bere první výskyt; blok Match se ignoruje
        self.assertEqual(ssh["configured"]["permitrootlogin"], "no")
        self.assertEqual(ssh["configured"]["passwordauthentication"], "no")
        self.assertFalse(ssh["effective"])
        self.assertEqual(f["cgroups"]["value"]["version"], 2)
        self.assertEqual(f["firewall"]["status"], "unknown")
        self.assertTrue(f["firewall_config"]["value"]["ufw_enabled_in_config"])
        self.assertEqual(f["firewall_config"]["value"]["default_input_policy"], "DROP")
        v4 = f["network_ipv4"]["value"]
        self.assertEqual([a["address"] for a in v4["addresses"]], ["192.0.2.10/24"])
        self.assertTrue(v4["default_route"])
        self.assertEqual(v4["private_routes"], ["10.20.0.0/16"])
        self.assertTrue(v4["link_local_route"])
        self.assertFalse(f["network_ipv6"]["value"]["default_route"])
        ports = f["listening_ports"]["value"]
        self.assertEqual([(p["proto"], p["port"]) for p in ports], [("tcp", 22), ("tcp", 22), ("udp", 323)])
        self.assertEqual(f["docker"]["status"], "not_applicable")
        self.assertEqual(f["memory_cpu"]["value"]["mem_total_mib"], 967)
        self.assertEqual(f["console"]["source"], "owner_confirmation")
        self.assertFalse(f["preflight_identity"]["value"]["privileged"])

    def test_unknowns_are_explicit(self):
        os.remove(self.root / "etc/ssh/sshd_config")
        (self.root / "etc/passwd").chmod(0)
        runner = fake_runner({**CMD_OUT, "listening": subprocess.TimeoutExpired("ss", 10),
                              "ip6_addr": RuntimeError("příkaz ip skončil s kódem 1")})
        rep = self.collector(runner=runner).collect("lab-host-01")
        f = rep["facts"]
        self.assertEqual(f["ssh"]["status"], "unknown")
        self.assertIn("neexistuje", f["ssh"]["reason"])
        self.assertEqual(f["listening_ports"]["status"], "unknown")
        self.assertIn("Timeout", f["listening_ports"]["reason"])
        self.assertEqual(f["network_ipv6"]["status"], "unknown")
        self.assertEqual(f["console"]["status"], "unknown")
        if os.geteuid() != 0:  # root čte i soubor s právy 000
            self.assertEqual(f["accounts"]["status"], "unknown")
            self.assertIn("oprávnění", f["accounts"]["reason"])
        for name, fact in f.items():
            with self.subTest(fact=name):
                if fact["status"] != "known":
                    self.assertIsNone(fact["value"])
                    self.assertTrue(fact["reason"])

    def test_docker_socket_detected_without_connecting(self):
        (self.root / "usr/bin").mkdir(parents=True, exist_ok=True)
        (self.root / "usr/bin/docker").write_text("")
        (self.root / "var/run").mkdir(parents=True)
        (self.root / "var/run/docker.sock").write_text("")
        f = self.report()["facts"]["docker"]
        self.assertEqual(f["status"], "known")
        self.assertTrue(f["value"]["root_socket_present"])

    def test_console_requires_complete_owner_confirmation(self):
        for conf in (None, {}, {"confirmed": False, "date": CLOCK, "ref": "x"}, {"confirmed": True, "ref": "x"}):
            with self.subTest(conf=conf):
                self.assertEqual(self.collector().console(conf)["status"], "unknown")

    @unittest.skipIf(vr is None, "jsonschema není nainstalován (requirements-ci.txt)")
    def test_reports_validate_against_schema(self):
        self.assertEqual(vr.validate_document(self.report()), [])
        rep = self.collector(runner=fake_runner({k: RuntimeError("x") for k in CMD_OUT})).collect("lab-host-01")
        self.assertEqual(vr.validate_document(rep), [])


if __name__ == "__main__":
    unittest.main()
