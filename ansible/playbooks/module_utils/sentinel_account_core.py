# -*- coding: utf-8 -*-
"""Sentinel – posouzení služebního účtu a subuid/subgid (DEV-012).

Čistá logika bez vedlejších efektů: čte /etc/passwd, /etc/group, /etc/shadow,
/etc/subuid a /etc/subgid a vrací stav účtu a seznam problémů. Nic nezapisuje.
Role `sentinel_account` ji volá před změnou (`phase=pre`, odmítne konflikt
místo přepsání) a po změně (`phase=post`, ověří výsledek).

Pravidla účtu (MASTER M-02, DEV-012):
  * běžný (ne systémový) účet, uid >= 1000, primární skupina stejného jména,
  * žádné doplňkové skupiny (tedy ani sudo, docker, adm …),
  * shell bez přihlášení, uzamčené heslo, očekávaný domovský adresář,
  * právě jeden rozsah subuid a subgid, alespoň `subid_count`, bez překryvu
    s rozsahy jiných účtů.

Pouze standardní knihovna; použitelné z Ansible i z unit testů.
"""

from __future__ import annotations

import os

MIN_UID = 1000
SUBID_MIN = 100000
SUBID_MAX = 2 ** 32 - 1
NOLOGIN_SHELLS = ("/usr/sbin/nologin", "/sbin/nologin", "/bin/false", "/usr/bin/false")
MAX_FILE_BYTES = 4 * 1024 * 1024


class ParseError(ValueError):
    """Soubor účtů má neočekávaný formát – fail-closed."""


def _lines(text: str):
    for no, line in enumerate(text.splitlines(), 1):
        if line.strip() and not line.lstrip().startswith("#"):
            yield no, line


def parse_passwd(text: str) -> dict:
    users = {}
    for no, line in _lines(text):
        parts = line.split(":")
        if len(parts) != 7 or not parts[2].isdigit() or not parts[3].isdigit():
            raise ParseError(f"passwd: neplatný řádek {no}")
        users[parts[0]] = {"uid": int(parts[2]), "gid": int(parts[3]), "home": parts[5], "shell": parts[6]}
    return users


def parse_group(text: str) -> dict:
    groups = {}
    for no, line in _lines(text):
        parts = line.split(":")
        if len(parts) != 4 or not parts[2].isdigit():
            raise ParseError(f"group: neplatný řádek {no}")
        groups[parts[0]] = {"gid": int(parts[2]), "members": [m for m in parts[3].split(",") if m]}
    return groups


def parse_shadow_locked(text: str) -> dict:
    """{uživatel: True/False} – True, pokud heslo nelze použít (!, * nebo prázdné s !)."""
    locked = {}
    for no, line in _lines(text):
        parts = line.split(":")
        if len(parts) < 2:
            raise ParseError(f"shadow: neplatný řádek {no}")
        pw = parts[1]
        locked[parts[0]] = pw.startswith("!") or pw.startswith("*")
    return locked


def parse_subid(text: str) -> list:
    """[(vlastník, start, počet)]; číselné vlastníky (uid) ponechá jako text."""
    entries = []
    for no, line in _lines(text):
        parts = line.strip().split(":")
        if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit() or int(parts[2]) < 1:
            raise ParseError(f"subid: neplatný řádek {no}")
        start, count = int(parts[1]), int(parts[2])
        if start + count - 1 > SUBID_MAX:
            raise ParseError(f"subid: rozsah mimo 32 bitů na řádku {no}")
        entries.append((parts[0], start, count))
    return entries


def _overlap(a, b) -> bool:
    return a[1] < b[1] + b[2] and b[1] < a[1] + a[2]


def owned(entries: list, name: str, uid=None) -> list:
    keys = {name} | ({str(uid)} if uid is not None else set())
    return [e for e in entries if e[0] in keys]


def foreign_overlaps(entries: list, name: str, uid=None) -> list:
    """Rozsahy jiných vlastníků, které se překrývají s rozsahy účtu `name`."""
    mine = owned(entries, name, uid)
    others = [e for e in entries if e not in mine]
    return sorted({o[0] for m in mine for o in others if _overlap(m, o)})


def plan_range(entries: list, count: int, minimum: int = SUBID_MIN) -> int:
    """Nejnižší start >= minimum zarovnaný na `count`, který se nepřekrývá s žádným rozsahem."""
    start = ((minimum + count - 1) // count) * count
    while start + count - 1 <= SUBID_MAX:
        candidate = ("", start, count)
        clash = [e for e in entries if _overlap(candidate, e)]
        if not clash:
            return start
        end = max(e[1] + e[2] for e in clash)
        start = ((end + count - 1) // count) * count
    raise ParseError("subid: není volný rozsah")


def assess(name: str, home: str, files: dict, phase: str = "pre", subid_count: int = 65536) -> dict:
    """Posoudí účet. `files` = obsah passwd, group, shadow, subuid, subgid (text).

    Vrací {"exists", "account", "subuid", "subgid", "plan", "problems"}.
    V `pre` fázi neexistující účet není problém; existující musí vyhovět pravidlům
    (role ho nepřepíše). V `post` fázi musí účet existovat a vyhovět všemu.
    """
    if phase not in ("pre", "post"):
        raise ValueError("phase musí být pre nebo post")
    users = parse_passwd(files["passwd"])
    groups = parse_group(files["group"])
    locked = parse_shadow_locked(files["shadow"])
    subids = {"subuid": parse_subid(files["subuid"]), "subgid": parse_subid(files["subgid"])}
    problems = []
    acct = users.get(name)
    result = {"exists": acct is not None, "account": None, "plan": {}, "problems": problems}

    if acct is None:
        if phase == "post":
            problems.append("účet neexistuje")
        if name in groups:
            problems.append("skupina se jménem účtu už existuje bez účtu – nepřepisuji")
        for kind, entries in subids.items():
            if owned(entries, name):
                problems.append(f"{kind}: rozsah pro neexistující účet už existuje – nepřepisuji")
            result[kind] = {"ranges": [], "foreign_overlaps": []}
        return result

    primary = [g for g, v in groups.items() if v["gid"] == acct["gid"]]
    supplementary = sorted(g for g, v in groups.items() if name in v["members"] and v["gid"] != acct["gid"])
    result["account"] = {"uid": acct["uid"], "primary_group": primary[0] if primary else None,
                         "supplementary_groups": supplementary, "home": acct["home"], "shell": acct["shell"],
                         "locked": locked.get(name)}
    if acct["uid"] < MIN_UID:
        problems.append(f"uid {acct['uid']} je menší než {MIN_UID} (systémový nebo root účet)")
    if primary != [name]:
        problems.append("primární skupina se nejmenuje jako účet")
    if supplementary:
        problems.append("účet má doplňkové skupiny: " + ", ".join(supplementary))
    if acct["shell"] not in NOLOGIN_SHELLS:
        problems.append("shell umožňuje přihlášení")
    if acct["home"] != home:
        problems.append("domovský adresář neodpovídá")
    if locked.get(name) is not True:
        problems.append("heslo není uzamčeno")

    for kind, entries in subids.items():
        mine = owned(entries, name, acct["uid"])
        overlaps = foreign_overlaps(entries, name, acct["uid"])
        result[kind] = {"ranges": [[s, c] for _, s, c in mine], "foreign_overlaps": overlaps}
        if overlaps:
            problems.append(f"{kind}: rozsah se překrývá s jiným účtem")
        if len(mine) > 1:
            problems.append(f"{kind}: účet má více rozsahů")
        elif len(mine) == 1 and mine[0][2] < subid_count:
            problems.append(f"{kind}: rozsah je menší než {subid_count}")
        elif not mine:
            if phase == "post":
                problems.append(f"{kind}: účet nemá rozsah")
            else:
                result["plan"][kind] = plan_range(entries, subid_count)
    return result


def read_files(root: str = "/") -> dict:
    out = {}
    for key, path in (("passwd", "etc/passwd"), ("group", "etc/group"), ("shadow", "etc/shadow"),
                      ("subuid", "etc/subuid"), ("subgid", "etc/subgid")):
        full = os.path.join(root, path)
        try:
            with open(full, "rb") as fh:
                data = fh.read(MAX_FILE_BYTES + 1)
        except FileNotFoundError:
            data = b""
        if len(data) > MAX_FILE_BYTES:
            raise ParseError(f"{path}: soubor je příliš velký")
        out[key] = data.decode("utf-8", "strict")
    return out
