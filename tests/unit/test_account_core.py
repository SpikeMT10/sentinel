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


def files(passwd="", group="", shadow="", subuid="", subgid=None):
    return {"passwd": PASSWD + passwd, "group": GROUP + group, "shadow": SHADOW + shadow,
            "subuid": SUBUID + subuid, "subgid": SUBUID + (subuid if subgid is None else subgid)}


def good(subuid="sentinel:165536:65536\n", **kw):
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
                         (ac.parse_shadow_locked, "jen-jmeno\n")):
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
            "shell umožňuje přihlášení": ("passwd", "/usr/sbin/nologin\n", "/bin/bash\n"),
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
        self.assertIn("primární skupina se nejmenuje jako účet", assess(f, "pre")["problems"])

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


class ReadFilesTest(unittest.TestCase):
    def test_reads_files_and_missing_subid_is_empty(self):
        with tempfile.TemporaryDirectory() as d:
            os.mkdir(os.path.join(d, "etc"))
            for name, text in (("passwd", PASSWD), ("group", GROUP), ("shadow", SHADOW)):
                Path(d, "etc", name).write_text(text, encoding="utf-8")
            out = ac.read_files(d)
            self.assertEqual(out["subuid"], "")
            self.assertEqual(assess(out, "pre")["problems"], [])


if __name__ == "__main__":
    unittest.main()
