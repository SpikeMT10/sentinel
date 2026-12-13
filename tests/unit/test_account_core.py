"""Testy posouzení účtu sentinel a subuid/subgid (DEV-012). Všechna data jsou syntetická."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ansible" / "playbooks" / "module_utils"))

import sentinel_account_core as ac  # noqa: E402

PASSWD = """root:x:0:0:root:/root:/bin/bash
daemon:x:1:1:daemon:/usr/sbin:/usr/sbin/nologin
admin:x:1000:1000:Admin:/home/admin:/bin/bash
"""
GROUP = """root:x:0:
sudo:x:27:admin
admin:x:1000:
"""
SHADOW = """root:*:20000:0:99999:7:::
daemon:*:20000:0:99999:7:::
admin:$y$syntetickyhash:20000:0:99999:7:::
"""
SUBUID = "admin:100000:65536\n"

SENTINEL_PASSWD = "sentinel:x:1001:1001:Sentinel:/home/sentinel:/usr/sbin/nologin\n"
SENTINEL_GROUP = "sentinel:x:1001:\n"
SENTINEL_SHADOW = "sentinel:!:20000:0:99999:7:::\n"


HOME_OK = {"exists": True, "is_symlink": False, "is_dir": True, "uid": 1001, "mode": 0o700, "has_ssh": False}


def files(passwd="", group="", shadow="", subuid="", subgid=None, home=None):
    return {"passwd": PASSWD + passwd, "group": GROUP + group, "shadow": SHADOW + shadow,
            "subuid": SUBUID + subuid, "subgid": SUBUID + (subuid if subgid is None else subgid),
            "home_state": home, "sudoers": [], "doas": None}


def good(subuid="sentinel:165536:65536\n", **kw):
    kw.setdefault("home", dict(HOME_OK))
    return files(SENTINEL_PASSWD, SENTINEL_GROUP, SENTINEL_SHADOW, subuid, **kw)


def assess(f, phase="post", **kw):
    return ac.assess("sentinel", "/home/sentinel", f, phase, **kw)


class ParseTest(unittest.TestCase):
    def test_parsers(self):
        self.assertEqual(ac.parse_passwd(PASSWD)["admin"]["uid"], 1000)
        self.assertEqual(ac.parse_group(GROUP)["sudo"]["members"], ["admin"])
        self.assertEqual(ac.parse_shadow_locked(SHADOW), {"root": True, "daemon": True, "admin": False})
        self.assertEqual(ac.parse_subid("a:100000:65536\n# komentář\n\n"), [("a", 100000, 65536)])

    def test_malformed_files_fail_closed(self):
        for fn, text in ((ac.parse_passwd, "x:1:2\n"), (ac.parse_passwd, "x:x:a:1:::\n"),
                         (ac.parse_group, "g:x:\n"), (ac.parse_subid, "a:1\n"), (ac.parse_subid, "a:1:0\n"),
                         (ac.parse_subid, "a:-1:5\n"), (ac.parse_subid, f"a:{2 ** 32 - 1}:2\n"),
                         (ac.parse_shadow_locked, "jen-jmeno\n"),
                         # N1: úvodní mezera, ne-ASCII a horní indexové číslice
                         (ac.parse_passwd, " sentinel:x:0:0::/root:/bin/bash\n"),
                         (ac.parse_passwd, "x:x:\u0661\u0660\u0660\u0661:1:::\n"),
                         (ac.parse_passwd, "x:x:\u00b2:1:::\n"),
                         (ac.parse_subid, f"a:{2 ** 32 - 2}:2\n")):
            with self.subTest(fn=fn.__name__, text=text), self.assertRaises(ac.ParseError):
                fn(text)


class PlanTest(unittest.TestCase):
    def test_first_free_aligned_range(self):
        self.assertEqual(ac.plan_range([], 65536), 131072)
        self.assertEqual(ac.plan_range([], 65536, minimum=65536), 65536)
        self.assertEqual(ac.plan_range([("admin", 100000, 65536)], 65536), 196608)
        self.assertEqual(ac.plan_range([("a", 131072, 65536), ("b", 196608, 65536)], 65536), 262144)

    def test_planned_range_never_overlaps(self):
        entries = [("a", 100000, 70000), ("b", 262144, 1), ("c", 300000, 200000)]
        start = ac.plan_range(entries, 65536)
        cand = ("", start, 65536)
        self.assertFalse(any(ac._overlap(cand, e) for e in entries))

    def test_no_free_range(self):
        with self.assertRaises(ac.ParseError):
            ac.plan_range([("x", 0, 2 ** 32 - 1)], 65536)


class AssessTest(unittest.TestCase):
    def test_absent_account_is_fine_before_and_fails_after(self):
        pre = assess(files(), "pre")
        self.assertFalse(pre["exists"])
        self.assertEqual(pre["problems"], [])
        self.assertIn("účet neexistuje", assess(files())["problems"])

    def test_compliant_account(self):
        r = assess(good())
        self.assertEqual(r["problems"], [])
        self.assertEqual(r["account"]["supplementary_groups"], [])
        self.assertEqual(r["subuid"]["ranges"], [[165536, 65536]])
        self.assertTrue(r["account"]["locked"])

    def test_supplementary_groups_are_conflict(self):
        for grp in ("sudo:x:27:admin,sentinel\n", "docker:x:999:sentinel\n", "users:x:100:sentinel\n"):
            with self.subTest(grp=grp):
                f = good()
                f["group"] = f["group"].replace("sudo:x:27:admin\n", "") + grp
                problems = assess(f, "pre")["problems"]
                self.assertTrue(any("doplňkové skupiny" in p for p in problems), problems)

    def test_system_or_root_uid_is_conflict(self):
        for uid in ("0", "999"):
            with self.subTest(uid=uid):
                f = good()
                f["passwd"] = f["passwd"].replace("sentinel:x:1001:", f"sentinel:x:{uid}:")
                self.assertTrue(any("uid" in p for p in assess(f, "pre")["problems"]))

    def test_login_shell_home_and_password_are_conflicts(self):
        cases = {
            "shell neodpovídá očekávanému shellu bez přihlášení": ("passwd", "/usr/sbin/nologin\n", "/bin/bash\n"),
            "domovský adresář neodpovídá": ("passwd", "/home/sentinel:", "/opt/sentinel:"),
            "heslo není uzamčeno": ("shadow", "sentinel:!:", "sentinel:$y$hash:"),
        }
        for expected, (key, old, new) in cases.items():
            with self.subTest(expected=expected):
                f = good()
                f[key] = f[key].replace(old, new)
                self.assertIn(expected, assess(f, "pre")["problems"])

    def test_wrong_primary_group(self):
        f = good()
        f["passwd"] = f["passwd"].replace("sentinel:x:1001:1001:", "sentinel:x:1001:1000:")
        self.assertTrue(any("primární skupina" in p for p in assess(f, "pre")["problems"]))

    def test_orphan_group_or_subid_without_account_is_conflict(self):
        self.assertTrue(assess(files(group=SENTINEL_GROUP), "pre")["problems"])
        self.assertTrue(assess(files(subuid="sentinel:165536:65536\n"), "pre")["problems"])

    def test_overlapping_subuid_is_conflict(self):
        problems = assess(good("sentinel:120000:65536\n"), "pre")["problems"]
        self.assertTrue(any("překrývá" in p for p in problems), problems)

    def test_numeric_owner_counts_as_own_range(self):
        r = assess(good("1001:165536:65536\n"))
        self.assertEqual(r["problems"], [])
        self.assertEqual(r["subuid"]["ranges"], [[165536, 65536]])

    def test_multiple_or_small_ranges(self):
        self.assertTrue(any("více rozsahů" in p for p in
                            assess(good("sentinel:165536:65536\nsentinel:231072:65536\n"))["problems"]))
        self.assertTrue(any("menší než" in p for p in assess(good("sentinel:165536:1000\n"))["problems"]))

    def test_missing_ranges_planned_before_and_failed_after(self):
        f = good(subuid="", subgid="")
        pre = assess(f, "pre")
        self.assertEqual(pre["problems"], [])
        self.assertEqual(pre["plan"], {"subuid": 196608, "subgid": 196608})
        self.assertTrue(any("nemá rozsah" in p for p in assess(f)["problems"]))

    def test_invalid_phase(self):
        with self.assertRaises(ValueError):
            ac.assess("sentinel", "/home/sentinel", good(), "maybe")


class ReviewK2Test(unittest.TestCase):
    """Regresní testy nálezů nezávislé revize K2 (PR #34)."""

    def test_v1_duplicate_entries_fail_closed(self):
        cases = [
            ("group", "docker:x:999:sentinel\ndocker:x:999:\n"),
            ("passwd", "sentinel:x:0:0::/root:/bin/bash\n" + SENTINEL_PASSWD),
            ("shadow", "sentinel:$y$hash:20000::::::\n"),
        ]
        for key, extra in cases:
            with self.subTest(key=key):
                f = good()
                f[key] = f[key] + extra if key != "passwd" else PASSWD + extra
                with self.assertRaises(ac.ParseError):
                    assess(f, "pre")

    def test_v1_shared_uid_and_gid(self):
        f = good()
        f["passwd"] += "toor:x:1001:1001::/root:/bin/bash\n"
        self.assertTrue(any("uid účtu sdílí" in p for p in assess(f, "pre")["problems"]))
        f = good()
        f["group"] += "skryta:x:1001:\n"
        self.assertTrue(any("primární skupina" in p for p in assess(f, "pre")["problems"]))

    def test_v2_sudo_rules_are_conflict(self):
        rules = ["sentinel ALL=(ALL) NOPASSWD:ALL", "%sentinel ALL=(ALL) ALL", "#1001 ALL=(ALL) ALL",
                 "%#1001 ALL=(ALL) ALL", "ALL ALL=(ALL) NOPASSWD: /usr/bin/id",
                 "User_Alias AGENTS = sentinel, bob", "admin, \\\n  sentinel ALL=(ALL) ALL",
                 "@include /etc/sudoers.local"]
        for rule in rules:
            with self.subTest(rule=rule):
                f = good()
                f["sudoers"] = [("/etc/sudoers.d/90-test", rule + "\n")]
                self.assertTrue(any("sudoers" in p for p in assess(f, "post")["problems"]), rule)
        f = good()
        f["doas"] = "permit nopass sentinel as root\n"
        self.assertTrue(any("doas" in p for p in assess(f)["problems"]))

    def test_v2_ordinary_sudoers_is_fine(self):
        f = good()
        f["sudoers"] = [("/etc/sudoers", "Defaults env_reset\nroot ALL=(ALL:ALL) ALL\n%sudo ALL=(ALL:ALL) ALL\n"
                                         "#includedir /etc/sudoers.d\n@includedir /etc/sudoers.d\n# sentinel ne\n")]
        f["doas"] = "permit persist :wheel\n"
        self.assertEqual(assess(f)["problems"], [])
        # pravidlo pro účet jiného jména obsahujícího „sentinel“ nevadí
        f["sudoers"].append(("/etc/sudoers.d/x", "sentinel2 ALL=(ALL) ALL\n"))
        self.assertEqual(assess(f)["problems"], [])

    def test_ns1_user_list_parsed_whole(self):
        rules = ["bob,ALL ALL=(ALL) NOPASSWD: ALL", "%sudo, ALL ALL=(ALL) ALL", '"sentinel" ALL=(ALL) NOPASSWD: ALL',
                 "sentin\\el ALL=(ALL) ALL", "+admins ALL=(ALL) ALL", "User_Alias A = bob, ALL",
                 "User_Alias A = bob : B = +ops", "nesmysl bez rovnitka", "%:sentinel ALL=(ALL) ALL"]
        for rule in rules:
            with self.subTest(rule=rule):
                f = good()
                f["sudoers"] = [("/etc/sudoers.d/90-test", rule + "\n")]
                self.assertTrue(any("sudoers" in p for p in assess(f)["problems"]), rule)

    def test_ns1_default_debian_files_pass(self):
        debian = ("#\n# This file MUST be edited with the 'visudo' command as root.\n#\n"
                  "Defaults\tenv_reset\nDefaults\tmail_badpass\n"
                  'Defaults\tsecure_path="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"\n'
                  "Defaults\tuse_pty\n# Host alias specification\n# User privilege specification\n"
                  "root\tALL=(ALL:ALL) ALL\n# Allow members of group sudo to execute any command\n"
                  "%sudo\tALL=(ALL:ALL) ALL\n# See sudoers(5) for more information on \"@include\" directives:\n"
                  "@includedir /etc/sudoers.d\n")
        readme = ("#\n# The default /etc/sudoers file created on installation of the\n"
                  "# sudo  package now includes the directive:\n#\n# \t@includedir /etc/sudoers.d\n#\n")
        cloud = "# Created by cloud-init v. 25.1\n\n# User rules for debian\ndebian ALL=(ALL) NOPASSWD:ALL\n"
        for phase, f in (("post", good()), ("pre", files())):
            f["sudoers"] = [("/etc/sudoers", debian), ("/etc/sudoers.d/README", readme),
                            ("/etc/sudoers.d/90-cloud-init-users", cloud)]
            with self.subTest(phase=phase):
                self.assertEqual(assess(f, phase)["problems"], [])

    def test_ns2_numeric_reference_blocks_new_account(self):
        for rule in ("#1001 ALL=(ALL) NOPASSWD:ALL", "%#1001 ALL=(ALL) ALL", "User_Alias U = #1500"):
            with self.subTest(rule=rule):
                f = files()
                f["sudoers"] = [("/etc/sudoers.d/90-x", rule + "\n")]
                self.assertTrue(any("číselné uid" in p for p in assess(f, "pre")["problems"]))
        f = files()
        f["sudoers"] = [("/etc/sudoers.d/90-x", "#0 ALL=(ALL) ALL\n")]
        self.assertEqual(assess(f, "pre")["problems"], [])

    def test_doas_quoted_name(self):
        f = good()
        f["doas"] = 'permit nopass "sentinel" as root\n'
        self.assertTrue(any("doas" in p for p in assess(f)["problems"]))

    def test_s1_home_must_be_real_own_dir_without_ssh(self):
        bad = {
            "symbolický odkaz": {"is_symlink": True},
            "není adresář": {"is_dir": False},
            "jiný uživatel": {"uid": 0},
            ".ssh": {"has_ssh": True},
        }
        for word, change in bad.items():
            with self.subTest(word=word):
                problems = assess(good(home={**HOME_OK, **change}), "pre")["problems"]
                self.assertTrue(any(word in p for p in problems), problems)
        orphan = assess(files(home=dict(HOME_OK)), "pre")["problems"]
        self.assertTrue(any("bez účtu" in p for p in orphan), orphan)
        self.assertEqual(assess(files(home={"exists": False}), "pre")["problems"], [])
        self.assertTrue(any("0700" in p for p in assess(good(home={**HOME_OK, "mode": 0o755}))["problems"]))

    def test_s2_subid_must_not_cover_real_ids(self):
        f = good()
        f["passwd"] += "bob:x:165600:165600::/home/bob:/bin/bash\n"
        f["group"] += "bob:x:165600:\n"
        self.assertTrue(any("skutečných id" in p for p in assess(f, "pre")["problems"]))
        f = good(subuid="", subgid="")
        f["passwd"] += "bob:x:196700:196700::/home/bob:/bin/bash\n"
        f["group"] += "bob:x:196700:\n"
        plan = assess(f, "pre")["plan"]
        self.assertEqual(plan, {"subuid": 262144, "subgid": 262144})

    def test_s2_useradd_range_predicted_and_checked(self):
        r = assess(files(), "pre")
        self.assertEqual(r["useradd_range"], {"subuid": [165536, 65536], "subgid": [165536, 65536]})
        f = files(passwd="bob:x:170000:170000::/home/bob:/bin/bash\n", group="bob:x:170000:\n")
        self.assertTrue(any("useradd" in p for p in assess(f, "pre")["problems"]))
        f = files()
        f["login_defs"] = "SUB_UID_COUNT 1000\nSUB_GID_COUNT 1000\n"
        self.assertTrue(any("SUB_UID_COUNT" in p for p in assess(f, "pre")["problems"]))

    def test_s4_missing_or_fake_account_files(self):
        for key in ("passwd", "group", "shadow"):
            with self.subTest(key=key):
                f = files()
                f[key] = ""
                with self.assertRaises(ac.ParseError):
                    assess(f, "pre")
        f = files()
        f["passwd"] = "bob:x:1000:1000::/home/bob:/bin/bash\n"
        with self.assertRaises(ac.ParseError):
            assess(f, "pre")


class ReadFilesTest(unittest.TestCase):
    def test_reads_files_and_missing_subid_is_empty(self):
        with tempfile.TemporaryDirectory() as d:
            os.mkdir(os.path.join(d, "etc"))
            for name, text in (("passwd", PASSWD), ("group", GROUP), ("shadow", SHADOW)):
                Path(d, "etc", name).write_text(text, encoding="utf-8")
            out = ac.read_files(d, "/home/sentinel")
            self.assertEqual(out["subuid"], "")
            self.assertEqual(out["sudoers"], [])
            self.assertEqual(out["home_state"], {"exists": False})
            self.assertEqual(assess(out, "pre")["problems"], [])

    def test_missing_shadow_is_error_and_sudoers_dir_read(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "etc", "sudoers.d"))
            for name, text in (("passwd", PASSWD), ("group", GROUP)):
                Path(d, "etc", name).write_text(text, encoding="utf-8")
            with self.assertRaises(ac.ParseError):
                ac.read_files(d)
            Path(d, "etc", "shadow").write_text(SHADOW, encoding="utf-8")
            Path(d, "etc", "sudoers.d", "90-x").write_text("sentinel ALL=(ALL) ALL\n", encoding="utf-8")
            out = ac.read_files(d)
            self.assertEqual(len(out["sudoers"]), 1)

    def test_home_state_symlink_and_ssh(self):
        with tempfile.TemporaryDirectory() as d:
            os.symlink("/etc", os.path.join(d, "odkaz"))
            st = ac.home_state(os.path.join(d, "odkaz"))
            self.assertTrue(st["is_symlink"])
            self.assertFalse(st["has_ssh"])
            os.makedirs(os.path.join(d, "h", ".ssh"))
            self.assertTrue(ac.home_state(os.path.join(d, "h"))["has_ssh"])


if __name__ == "__main__":
    unittest.main()
