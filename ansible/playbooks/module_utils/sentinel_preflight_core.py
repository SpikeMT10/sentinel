# -*- coding: utf-8 -*-
"""Sentinel read-only preflight – jádro sběru (DEV-010).

Neprivilegovaná inventura hostu do dokumentu `sentinel.host-inventory.v1`.

Bezpečnostní vlastnosti (vynucené kódem, ověřené testy):
  * odmítne běh pod uid 0 (preflight je záměrně neprivilegovaný),
  * jen čtení souborů a pevný allowlist příkazů bez shellu, s timeoutem a LC_ALL=C,
  * nic nezapisuje, nepřipojuje se k Docker socketu (pouze stat), nečte tajemství,
  * co nelze bez oprávnění zjistit, vrací explicitně jako `unknown` s důvodem.

Modul používá jen standardní knihovnu, aby šel spustit i bez Ansible
(testy) a na čistém Debianu s python3.
"""

from __future__ import annotations

import glob
import ipaddress
import json
import os
import shutil
import subprocess
import uuid
from datetime import datetime, timezone

COLLECTOR_NAME = "sentinel-preflight"
COLLECTOR_VERSION = "0.1.0-dev"
COMMAND_TIMEOUT = 10
MAX_FILE_BYTES = 256 * 1024

# Jediné příkazy, které preflight smí spustit. Žádný z nich nemění stav hostu.
ALLOWED_COMMANDS = {
    "ip4_addr": ["ip", "-j", "-4", "addr", "show"],
    "ip6_addr": ["ip", "-j", "-6", "addr", "show"],
    "ip4_route": ["ip", "-j", "-4", "route", "show", "table", "all"],
    "ip6_route": ["ip", "-j", "-6", "route", "show", "table", "all"],
    "listening": ["ss", "-H", "-l", "-n", "-t", "-u"],
}

REAL_FS = {"ext2", "ext3", "ext4", "xfs", "btrfs", "vfat", "f2fs", "zfs"}
PRIVATE_V4 = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10")]
METADATA_V4 = ipaddress.ip_network("169.254.0.0/16")
SSH_KEYS = ("port", "listenaddress", "permitrootlogin", "passwordauthentication",
            "pubkeyauthentication", "kbdinteractiveauthentication", "allowusers", "allowgroups")


class PreflightRefused(Exception):
    """Běh odmítnut z bezpečnostního důvodu (např. uid 0)."""


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class Collector:
    def __init__(self, root: str = "/", runner=None, clock=utc_now, uid=None):
        self.root = root
        self.runner = runner or self._run
        self.clock = clock
        self.uid = os.geteuid() if uid is None else uid

    # --- primitiva -----------------------------------------------------------
    def path(self, p: str) -> str:
        return os.path.join(self.root, p.lstrip("/"))

    def read(self, p: str) -> str:
        with open(self.path(p), "rb") as fh:
            return fh.read(MAX_FILE_BYTES).decode("utf-8", "replace")

    @staticmethod
    def _run(name: str) -> str:
        argv = ALLOWED_COMMANDS[name]
        exe = shutil.which(argv[0], path="/usr/sbin:/usr/bin:/sbin:/bin")
        if exe is None:
            raise FileNotFoundError(argv[0])
        res = subprocess.run([exe] + argv[1:], capture_output=True, timeout=COMMAND_TIMEOUT, check=False,
                             env={"LC_ALL": "C", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin"}, stdin=subprocess.DEVNULL)
        if res.returncode != 0:
            raise RuntimeError(f"příkaz {argv[0]} skončil s kódem {res.returncode}")
        return res.stdout.decode("utf-8", "replace")

    def cmd(self, name: str) -> str:
        if name not in ALLOWED_COMMANDS:
            raise PreflightRefused(f"příkaz {name} není v allowlistu")
        return self.runner(name)

    def fact(self, status, value, source, ref, reason=None):
        f = {"status": status, "value": value, "source": source, "ref": ref, "observed_at": self.clock()}
        if reason:
            f["reason"] = reason[:512]
        return f

    def unknown(self, source, ref, reason):
        return self.fact("unknown", None, source, ref, reason)

    def guarded(self, fn, source, ref):
        try:
            return fn()
        except PermissionError:
            return self.unknown(source, ref, "Nedostatečné oprávnění neprivilegovaného účtu.")
        except FileNotFoundError:
            return self.unknown(source, ref, "Zdroj na hostu neexistuje.")
        except subprocess.TimeoutExpired:
            return self.unknown(source, ref, f"Timeout {COMMAND_TIMEOUT} s.")
        except (RuntimeError, ValueError, KeyError, OSError) as exc:
            return self.unknown(source, ref, f"Chyba sběru: {type(exc).__name__}: {exc}"[:200])

    # --- jednotlivé fakty ----------------------------------------------------
    def f_os(self):
        def go():
            data = {}
            for line in self.read("/etc/os-release").splitlines():
                k, sep, v = line.partition("=")
                if sep and k in ("ID", "VERSION_ID", "VERSION_CODENAME", "PRETTY_NAME"):
                    data[k.lower()] = v.strip().strip('"')
            u = os.uname()
            data.update({"kernel": u.release, "arch": u.machine})
            return self.fact("known", data, "file", "/etc/os-release")
        return self.guarded(go, "file", "/etc/os-release")

    def f_accounts(self):
        def go():
            users, groups = [], {}
            for line in self.read("/etc/passwd").splitlines():
                parts = line.split(":")
                if len(parts) >= 7:
                    users.append((parts[0], int(parts[2]), parts[6]))
            for line in self.read("/etc/group").splitlines():
                parts = line.split(":")
                if len(parts) >= 4:
                    groups[parts[0]] = [m for m in parts[3].split(",") if m]
            nologin = ("nologin", "false", "sync", "halt", "shutdown")
            return self.fact("known", {
                "uid0_accounts": sorted(u for u, uid, _ in users if uid == 0),
                "login_accounts": sorted(u for u, uid, sh in users
                                         if (uid == 0 or uid >= 1000) and not sh.endswith(nologin)),
                "sudo_group": sorted(groups.get("sudo", [])),
                "docker_group": sorted(groups.get("docker", [])),
                "sentinel_account_present": any(u == "sentinel" for u, _, _ in users),
            }, "file", "/etc/passwd,/etc/group")
        return self.guarded(go, "file", "/etc/passwd,/etc/group")

    def _sshd_lines(self, rel, depth=0):
        if depth > 4:
            raise ValueError("příliš hluboké Include")
        for raw in self.read(rel).splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            key, _, val = line.partition(" ")
            if key.lower() == "match":
                return  # od Match dál platí podmíněně; první blok stačí pro výchozí hodnoty
            if key.lower() == "include":
                for pattern in val.split():
                    pattern = pattern if pattern.startswith("/") else "/etc/ssh/" + pattern
                    for inc in sorted(glob.glob(self.path(pattern))):
                        yield from self._sshd_lines("/" + os.path.relpath(inc, self.root), depth + 1)
                continue
            yield key.lower(), val.strip()

    def f_ssh(self):
        def go():
            seen = {}
            for key, val in self._sshd_lines("/etc/ssh/sshd_config"):
                if key in SSH_KEYS and key not in seen:  # sshd: platí první výskyt
                    seen[key] = val
            return self.fact("known", {"configured": seen, "effective": False,
                                       "note": "Hodnoty z konfiguračních souborů, nikoli `sshd -T` (vyžaduje root)."},
                             "file", "/etc/ssh/sshd_config")
        return self.guarded(go, "file", "/etc/ssh/sshd_config")

    def f_cgroups(self):
        def go():
            if os.path.exists(self.path("/sys/fs/cgroup/cgroup.controllers")):
                ctrl = self.read("/sys/fs/cgroup/cgroup.controllers").split()
                value = {"version": 2, "controllers": sorted(ctrl)}
                deleg = f"/sys/fs/cgroup/user.slice/user-{self.uid}.slice/user@{self.uid}.service/cgroup.controllers"
                if os.path.exists(self.path(deleg)):
                    value["user_delegated_controllers"] = sorted(self.read(deleg).split())
                return self.fact("known", value, "file", "/sys/fs/cgroup/cgroup.controllers")
            mounts = self.read("/proc/mounts")
            if " cgroup " in mounts:
                return self.fact("known", {"version": 1}, "file", "/proc/mounts")
            return self.unknown("file", "/proc/mounts", "cgroup hierarchie nenalezena.")
        return self.guarded(go, "file", "/sys/fs/cgroup")

    def f_firewall(self):
        return self.unknown("derived", "nft list ruleset",
                            "Aktivní pravidla firewallu vyžadují root; preflight je neprivilegovaný. Viz firewall_config.")

    def f_firewall_config(self):
        def go():
            value = {"ufw_installed": os.path.exists(self.path("/usr/sbin/ufw")),
                     "nftables_conf_present": os.path.exists(self.path("/etc/nftables.conf"))}
            if os.path.exists(self.path("/etc/ufw/ufw.conf")):
                for line in self.read("/etc/ufw/ufw.conf").splitlines():
                    if line.startswith("ENABLED="):
                        value["ufw_enabled_in_config"] = line.split("=", 1)[1].strip().lower() == "yes"
            if os.path.exists(self.path("/etc/default/ufw")):
                for line in self.read("/etc/default/ufw").splitlines():
                    k, sep, v = line.partition("=")
                    if sep and k in ("IPV6", "DEFAULT_INPUT_POLICY", "DEFAULT_OUTPUT_POLICY", "DEFAULT_FORWARD_POLICY"):
                        value[k.lower()] = v.strip().strip('"')
            return self.fact("known", value, "file", "/etc/ufw/ufw.conf,/etc/default/ufw")
        return self.guarded(go, "file", "/etc/ufw")

    def _net(self, fam):
        def go():
            addrs = []
            for iface in json.loads(self.cmd(f"ip{fam}_addr") or "[]"):
                if iface.get("ifname") == "lo":
                    continue
                for a in iface.get("addr_info", []):
                    addrs.append({"ifname": iface.get("ifname"), "address": f"{a.get('local')}/{a.get('prefixlen')}",
                                  "scope": a.get("scope")})
            routes = json.loads(self.cmd(f"ip{fam}_route") or "[]")
            value = {"addresses": addrs, "default_route": any(r.get("dst") == "default" for r in routes)}
            if fam == "4":
                private, metadata = [], False
                for r in routes:
                    dst = r.get("dst")
                    if not dst or dst == "default":
                        continue
                    try:
                        net = ipaddress.ip_network(dst if "/" in dst else dst + "/32", strict=False)
                    except ValueError:
                        continue
                    if any(net.subnet_of(p) or p.subnet_of(net) for p in PRIVATE_V4):
                        private.append(str(net))
                    metadata = metadata or net.overlaps(METADATA_V4)
                value["private_routes"] = sorted(set(private))
                value["link_local_route"] = metadata
            return self.fact("known", value, "command", " ".join(ALLOWED_COMMANDS[f"ip{fam}_addr"]))
        return self.guarded(go, "command", f"ip -{fam}")

    def f_listening(self):
        def go():
            ports = []
            for line in self.cmd("listening").splitlines():
                parts = line.split()
                if len(parts) < 5:
                    continue
                local = parts[4]
                host, _, port = local.rpartition(":")
                if port.isdigit():
                    ports.append({"proto": parts[0], "address": host, "port": int(port)})
            ports.sort(key=lambda p: (p["proto"], p["port"], p["address"]))
            return self.fact("known", ports, "command", " ".join(ALLOWED_COMMANDS["listening"]))
        return self.guarded(go, "command", "ss -ltnu")

    def f_docker(self):
        def go():
            installed = any(os.path.exists(self.path(p)) for p in ("/usr/bin/docker", "/usr/bin/dockerd"))
            sock = self.path("/var/run/docker.sock")
            sock_exists = os.path.exists(sock)
            value = {"docker_cli_or_daemon_installed": installed, "root_socket_present": sock_exists,
                     # pouze kontrola práv souboru, socket se neotevírá
                     "root_socket_accessible_to_preflight_user": sock_exists and os.access(sock, os.R_OK | os.W_OK)}
            if not installed and not sock_exists:
                return self.fact("not_applicable", None, "file", "/usr/bin/docker",
                                 "Docker není nainstalován a root socket neexistuje.")
            return self.fact("known", value, "file", "/usr/bin/docker,/var/run/docker.sock")
        return self.guarded(go, "file", "/var/run/docker.sock")

    def f_disks(self):
        def go():
            disks, seen = [], set()
            for line in self.read("/proc/mounts").splitlines():
                parts = line.split()
                if len(parts) < 3 or parts[2] not in REAL_FS or parts[1] in seen:
                    continue
                seen.add(parts[1])
                st = os.statvfs(self.path(parts[1]))
                total = st.f_blocks * st.f_frsize
                if total == 0:
                    continue
                used = (st.f_blocks - st.f_bfree) * st.f_frsize
                inodes = {"inodes_used_percent": round(100 * (st.f_files - st.f_ffree) / st.f_files, 1)} if st.f_files else {}
                disks.append({"mount": parts[1], "fstype": parts[2], "size_gib": round(total / 2**30, 2),
                              "used_percent": round(100 * used / total, 1),
                              "avail_gib": round(st.f_bavail * st.f_frsize / 2**30, 2), **inodes})
            if not disks:
                return self.unknown("file", "/proc/mounts", "Nenalezen žádný podporovaný souborový systém.")
            return self.fact("known", disks, "file", "/proc/mounts")
        return self.guarded(go, "file", "/proc/mounts")

    def f_memory_cpu(self):
        def go():
            mem = {}
            for line in self.read("/proc/meminfo").splitlines():
                k, _, v = line.partition(":")
                if k in ("MemTotal", "SwapTotal"):
                    mem[k] = int(v.split()[0]) // 1024
            return self.fact("known", {"cpu_count": os.cpu_count(), "mem_total_mib": mem.get("MemTotal"),
                                       "swap_total_mib": mem.get("SwapTotal")}, "file", "/proc/meminfo")
        return self.guarded(go, "file", "/proc/meminfo")

    def f_identity(self):
        return self.fact("known", {"uid": self.uid, "privileged": False,
                                   "groups": sorted(os.getgroups())}, "derived", "os.geteuid")

    def console(self, confirmation):
        """Nezávislou konzoli z hostu ověřit nelze; jen potvrzení vlastníka."""
        if confirmation and confirmation.get("confirmed") is True and confirmation.get("ref") and confirmation.get("date"):
            return {"status": "known", "value": {"provider_console": True}, "source": "owner_confirmation",
                    "ref": str(confirmation["ref"])[:256], "observed_at": confirmation["date"]}
        return {"status": "unknown", "value": None, "source": "owner_confirmation", "ref": "inventory",
                "observed_at": self.clock(),
                "reason": "Konzoli nelze ověřit z hostu; chybí potvrzení vlastníka v inventáři."}

    # --- celek -----------------------------------------------------------------
    def collect(self, host_id: str, console_confirmation=None) -> dict:
        if self.uid == 0:
            raise PreflightRefused("Preflight se nespouští pod uid 0 (root); použij neprivilegovaný účet.")
        facts = {
            "os": self.f_os(), "accounts": self.f_accounts(), "ssh": self.f_ssh(), "cgroups": self.f_cgroups(),
            "firewall": self.f_firewall(), "firewall_config": self.f_firewall_config(),
            "network_ipv4": self._net("4"), "network_ipv6": self._net("6"),
            "listening_ports": self.f_listening(), "docker": self.f_docker(), "disks": self.f_disks(),
            "memory_cpu": self.f_memory_cpu(), "preflight_identity": self.f_identity(),
            "console": self.console(console_confirmation),
        }
        return {"schema": "sentinel.host-inventory.v1", "report_id": str(uuid.uuid4()), "host_id": host_id,
                "generated_at": self.clock(),
                "collector": {"name": COLLECTOR_NAME, "version": COLLECTOR_VERSION, "mode": "read-only"},
                "facts": facts}
