# -*- coding: utf-8 -*-
"""Sentinel – posouzení služebního účtu a subuid/subgid (DEV-012).

Čistá logika bez vedlejších efektů: čte soubory účtů a vrací stav účtu
a seznam problémů. Nic nezapisuje. Role `sentinel_account` ji volá před
změnou (`phase=pre`, konflikt = konec, nic se nepřepíše) a po změně
(`phase=post`, ověření výsledku).

Pravidla účtu (MASTER M-02, DEV-012):
  * běžný účet, uid >= 1000, jedinečné uid, primární skupina stejného jména
    s jedinečným gid,
  * žádné doplňkové skupiny (tedy ani sudo, docker, adm …),
  * žádné pravidlo v sudoers/doas, které účet zmiňuje,
  * shell bez přihlášení, uzamčené heslo, domovský adresář je skutečný
    adresář účtu bez `.ssh`,
  * právě jeden rozsah subuid a subgid (>= subid_count) bez překryvu s rozsahy
    jiných účtů ani se skutečnými uid/gid existujících účtů a skupin.

Fail-closed: duplicitní záznamy, neočekávaný formát, chybějící passwd/group/
shadow nebo nečitelná konfigurace sudo = chyba, ne „žádný problém“.

Pouze standardní knihovna; použitelné z Ansible i z unit testů.
"""

from __future__ import annotations

import os
import re
import stat

MIN_UID = 1000
SUBID_MIN = 100000
SUBID_MAX = 2 ** 32 - 2  # (uid_t)-1 je vyhrazeno
NOLOGIN_SHELLS = ("/usr/sbin/nologin", "/sbin/nologin", "/bin/false", "/usr/bin/false")
MAX_FILE_BYTES = 4 * 1024 * 1024
NUM = re.compile(r"^[0-9]{1,10}$")
NAME = re.compile(r"^[A-Za-z0-9_.][A-Za-z0-9_.-]*\$?$")
REQUIRED_FILES = ("passwd", "group", "shadow")
SUDOERS_DIR = "/etc/sudoers.d"
_SUDO_TOKEN = re.compile(r"[^\s,=():!]+")


class ParseError(ValueError):
    """Soubor účtů nebo konfigurace má neočekávaný formát – fail-closed."""


def _num(value: str, where: str) -> int:
    if not NUM.match(value):
        raise ParseError(f"{where}: neplatné číslo")
    return int(value)


def _lines(text: str, kind: str):
    for no, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        if line != line.strip():
            raise ParseError(f"{kind}: bílé znaky na začátku nebo konci řádku {no}")
        yield no, line


def _unique_name(seen: dict, name: str, kind: str, no: int):
    if not NAME.match(name):
        raise ParseError(f"{kind}: neplatné jméno na řádku {no}")
    if name in seen:
        raise ParseError(f"{kind}: duplicitní záznam na řádku {no}")


def parse_passwd(text: str) -> dict:
    users = {}
    for no, line in _lines(text, "passwd"):
        parts = line.split(":")
        if len(parts) != 7:
            raise ParseError(f"passwd: neplatný řádek {no}")
        _unique_name(users, parts[0], "passwd", no)
        users[parts[0]] = {"uid": _num(parts[2], f"passwd:{no}"), "gid": _num(parts[3], f"passwd:{no}"),
                           "home": parts[5], "shell": parts[6]}
    return users


def parse_group(text: str) -> dict:
    groups = {}
    for no, line in _lines(text, "group"):
        parts = line.split(":")
        if len(parts) != 4:
            raise ParseError(f"group: neplatný řádek {no}")
        _unique_name(groups, parts[0], "group", no)
        groups[parts[0]] = {"gid": _num(parts[2], f"group:{no}"), "members": [m for m in parts[3].split(",") if m]}
    return groups


def parse_shadow_locked(text: str) -> dict:
    """{uživatel: True/False} – True, pokud heslo nelze použít (! nebo *)."""
    locked = {}
    for no, line in _lines(text, "shadow"):
        parts = line.split(":")
        if len(parts) < 2:
            raise ParseError(f"shadow: neplatný řádek {no}")
        _unique_name(locked, parts[0], "shadow", no)
        locked[parts[0]] = parts[1].startswith(("!", "*"))
    return locked


def parse_subid(text: str) -> list:
    """[(vlastník, start, počet)]; číselné vlastníky (uid) ponechá jako text."""
    entries = []
    for no, line in _lines(text, "subid"):
        parts = line.split(":")
        if len(parts) != 3:
            raise ParseError(f"subid: neplatný řádek {no}")
        start, count = _num(parts[1], f"subid:{no}"), _num(parts[2], f"subid:{no}")
        if count < 1 or start + count - 1 > SUBID_MAX:
            raise ParseError(f"subid: rozsah mimo povolené meze na řádku {no}")
        entries.append((parts[0], start, count))
    return entries


def parse_login_defs(text: str) -> dict:
    """Hodnoty SUB_UID_*/SUB_GID_* z /etc/login.defs (chybějící = výchozí hodnoty shadow)."""
    out = {"SUB_UID_MIN": 100000, "SUB_UID_MAX": 600100000, "SUB_UID_COUNT": 65536,
           "SUB_GID_MIN": 100000, "SUB_GID_MAX": 600100000, "SUB_GID_COUNT": 65536}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0] in out:
            out[parts[0]] = _num(parts[1], f"login.defs {parts[0]}")
    return out


def _overlap(a, b) -> bool:
    return a[1] < b[1] + b[2] and b[1] < a[1] + a[2]


def owned(entries: list, name: str, uid=None) -> list:
    keys = {name} | ({str(uid)} if uid is not None else set())
    return [e for e in entries if e[0] in keys]


def occupied(entries: list, ids: dict) -> list:
    """Rozsahy subid + skutečná id účtů/skupin (jako rozsahy délky 1) – vše, s čím se nesmí překrývat."""
    return list(entries) + [(f"id:{name}", i, 1) for name, i in ids.items()]


def foreign_overlaps(entries: list, name: str, uid, ids: dict) -> list:
    """Vlastníci rozsahů nebo účty/skupiny, jejichž id leží v rozsahu účtu `name`."""
    mine = owned(entries, name, uid)
    others = [e for e in occupied(entries, ids) if e not in mine]
    return sorted({o[0] for m in mine for o in others if _overlap(m, o)})


def plan_range(entries: list, count: int, minimum: int = SUBID_MIN, ids: dict | None = None) -> int:
    """Nejnižší start >= minimum zarovnaný na `count`, který se nepřekrývá s rozsahy ani s id účtů."""
    taken = occupied(entries, ids or {})
    start = ((minimum + count - 1) // count) * count
    while start + count - 1 <= SUBID_MAX:
        clash = [e for e in taken if _overlap(("", start, count), e)]
        if not clash:
            return start
        end = max(e[1] + e[2] for e in clash)
        start = ((end + count - 1) // count) * count
    raise ParseError("subid: není volný rozsah")


def predict_useradd_range(entries: list, minimum: int, maximum: int, count: int):
    """Rozsah, který přidělí useradd (shadow find_new_sub_*: první volné místo od minima, bez zarovnání).

    Vrací start nebo None, pokud useradd nic nepřidělí (count 0) či nenajde místo.
    """
    if count == 0:
        return None
    start = minimum
    for _, s, c in sorted(entries, key=lambda e: e[1]):
        if s + c <= start:
            continue
        if s >= start + count:
            break
        start = s + c
    return start if start + count - 1 <= maximum else None


_ALIAS = re.compile(r"^(User|Runas|Host|Cmnd|Cmd)_Alias\s+(.*)$")


def _user_list_problems(users: list, uid: int | None) -> list:
    """Problémy v seznamu uživatelů pravidla nebo User_Alias (fail-closed)."""
    out = []
    for u in users:
        if u == "ALL" or u == "!ALL":
            out.append("pravidlo pro všechny uživatele (ALL)")
        elif any(c in u for c in "\"\\") or u.lstrip("!").startswith("+"):
            out.append("uvozovky, escapování nebo netgroup v seznamu uživatelů – nelze ověřit")
        elif uid is None and re.match(r"^!?%?#[0-9]+$", u) and int(u.lstrip("!%#")) >= MIN_UID:
            out.append("pravidlo pro číselné uid/gid, které může dostat nový účet")
    return out


def sudo_problems(name: str, uid: int | None, gid: int | None, sudoers: list, doas: str | None) -> list:
    """Konzervativní kontrola sudoers a doas: zmínka účtu nebo nejasná konstrukce = problém.

    `sudoers` = [(cesta, text)] pro /etc/sudoers a všechny soubory v /etc/sudoers.d.
    Seznam uživatelů pravidla (a User_Alias) se prochází celý: `ALL` kdekoli, uvozovky,
    escapování, netgroup (`+…`) i řádek, který nejde rozložit, jsou problém. U ještě
    neexistujícího účtu je problém i číselná reference `#n`/`%#n` s n >= MIN_UID (revize K2, NS1/NS2).
    """
    problems = []
    refs = {name, f"%{name}", f"%:{name}"}
    if uid is not None:
        refs |= {f"#{uid}"}
    if gid is not None:
        refs |= {f"%#{gid}"}
    for path, text in sudoers:
        where = f"sudoers ({os.path.basename(path)})"
        logical = text.replace("\\\r\n", " ").replace("\\\n", " ")
        for line in logical.splitlines():
            line = line.strip()
            if not line:
                continue
            if re.match(r"^[@#]include(dir)?\b", line):
                if not re.match(rf"^[@#]includedir\s+{re.escape(SUDOERS_DIR)}/?$", line):
                    problems.append(f"{where}: nepodporovaná direktiva include – nelze ověřit")
                continue
            if line.startswith("#") and not re.match(r"^#[0-9]", line):
                continue
            if re.match(r"^Defaults\b", line):
                continue
            found = []
            if refs & set(_SUDO_TOKEN.findall(line)) or re.search(rf"(?<![\w.-]){re.escape(name)}(?![\w.-])", line):
                found.append("pravidlo zmiňuje účet")
            alias = _ALIAS.match(line)
            if "=" not in line:
                found.append("řádek nelze rozložit – nelze ověřit")
            elif alias:
                if alias.group(1) == "User":
                    for definition in alias.group(2).split(":"):
                        members = definition.split("=", 1)[1] if "=" in definition else ""
                        found += _user_list_problems([m.strip() for m in members.split(",") if m.strip()], uid)
            else:
                head = re.sub(r"\s*,\s*", ",", line.split("=", 1)[0].strip())
                parts = head.split()
                if len(parts) < 2:
                    found.append("řádek nelze rozložit – nelze ověřit")
                else:
                    found += _user_list_problems([u for u in parts[0].split(",") if u], uid)
            problems += [f"{where}: {f}" for f in dict.fromkeys(found)]
    if doas is not None:
        for line in doas.splitlines():
            tokens = [t.strip('"') for t in re.findall(r"[^\s]+", line.split("#", 1)[0])]
            if name in tokens or f":{name}" in tokens:
                problems.append("doas.conf: pravidlo zmiňuje účet")
    return problems


def home_problems(home_state: dict | None, uid: int | None, phase: str) -> list:
    """Domovský adresář: neexistuje, nebo je to skutečný adresář účtu bez .ssh (nikdy symlink)."""
    if not home_state or not home_state.get("exists"):
        return ["domovský adresář neexistuje"] if phase == "post" else []
    problems = []
    if home_state.get("is_symlink"):
        return ["domovský adresář je symbolický odkaz – nepřebírám"]
    if not home_state.get("is_dir"):
        return ["domovský adresář není adresář – nepřebírám"]
    if uid is None:
        problems.append("domovský adresář existuje bez účtu – nepřebírám")
    elif home_state.get("uid") != uid:
        problems.append("domovský adresář vlastní jiný uživatel – nepřebírám")
    if home_state.get("has_ssh"):
        problems.append("domovský adresář obsahuje .ssh – nepřebírám (možné přihlášení klíčem)")
    if phase == "post" and home_state.get("mode") != 0o700:
        problems.append("domovský adresář nemá práva 0700")
    return problems


def assess(name: str, home: str, files: dict, phase: str = "pre", subid_count: int = 65536,
           shell: str = "/usr/sbin/nologin") -> dict:
    """Posoudí účet. `files` viz `read_files()`.

    Vrací {"exists", "account", "subuid", "subgid", "plan", "useradd_range", "problems"}.
    V `pre` fázi neexistující účet není problém; existující musí vyhovět všem pravidlům
    (role ho nepřepíše). V `post` fázi musí účet existovat a vyhovět všemu.
    """
    if phase not in ("pre", "post"):
        raise ValueError("phase musí být pre nebo post")
    for key in REQUIRED_FILES:
        if not files.get(key):
            raise ParseError(f"{key}: soubor chybí nebo je prázdný")
    users = parse_passwd(files["passwd"])
    groups = parse_group(files["group"])
    locked = parse_shadow_locked(files["shadow"])
    if users.get("root", {}).get("uid") != 0:
        raise ParseError("passwd: chybí root s uid 0 – soubor nevypadá jako skutečný /etc/passwd")
    defs = parse_login_defs(files.get("login_defs", ""))
    subids = {"subuid": parse_subid(files.get("subuid", "")), "subgid": parse_subid(files.get("subgid", ""))}
    ids = {"subuid": {n: u["uid"] for n, u in users.items()}, "subgid": {n: g["gid"] for n, g in groups.items()}}
    problems = []
    acct = users.get(name)
    result = {"exists": acct is not None, "account": None, "plan": {}, "useradd_range": {}, "problems": problems}

    if acct is None:
        if phase == "post":
            problems.append("účet neexistuje")
        if name in groups:
            problems.append("skupina se jménem účtu už existuje bez účtu – nepřepisuji")
        problems.extend(home_problems(files.get("home_state"), None, phase))
        problems.extend(sudo_problems(name, None, None, files.get("sudoers", []), files.get("doas")))
        for kind, entries in subids.items():
            result[kind] = {"ranges": [], "foreign_overlaps": []}
            if owned(entries, name):
                problems.append(f"{kind}: rozsah pro neexistující účet už existuje – nepřepisuji")
            pre = "SUB_UID" if kind == "subuid" else "SUB_GID"
            count = defs[f"{pre}_COUNT"]
            if count and count < subid_count:
                problems.append(f"login.defs: {pre}_COUNT je menší než {subid_count} – useradd by přidělil malý rozsah")
            start = predict_useradd_range(entries, defs[f"{pre}_MIN"], defs[f"{pre}_MAX"], count)
            if start is not None:
                result["useradd_range"][kind] = [start, count]
                clash = sorted({o[0] for o in occupied([], ids[kind]) if _overlap(("", start, count), o)})
                if clash:
                    problems.append(f"{kind}: rozsah, který přidělí useradd, zasahuje do id existujícího účtu nebo skupiny")
        return result

    primary = [g for g, v in groups.items() if v["gid"] == acct["gid"]]
    supplementary = sorted(g for g, v in groups.items() if name in v["members"] and v["gid"] != acct["gid"])
    result["account"] = {"uid": acct["uid"], "primary_group": primary[0] if len(primary) == 1 else None,
                         "supplementary_groups": supplementary, "home": acct["home"], "shell": acct["shell"],
                         "locked": locked.get(name)}
    if acct["uid"] < MIN_UID:
        problems.append(f"uid {acct['uid']} je menší než {MIN_UID} (systémový nebo root účet)")
    if sorted(n for n, u in users.items() if u["uid"] == acct["uid"]) != [name]:
        problems.append("uid účtu sdílí jiný účet")
    if primary != [name]:
        problems.append("primární skupina se nejmenuje jako účet nebo její gid sdílí jiná skupina")
    if supplementary:
        problems.append("účet má doplňkové skupiny: " + ", ".join(supplementary))
    if acct["shell"] != shell or shell not in NOLOGIN_SHELLS:
        problems.append("shell neodpovídá očekávanému shellu bez přihlášení")
    if acct["home"] != home:
        problems.append("domovský adresář neodpovídá")
    if locked.get(name) is not True:
        problems.append("heslo není uzamčeno")
    problems.extend(home_problems(files.get("home_state"), acct["uid"], phase))
    problems.extend(sudo_problems(name, acct["uid"], acct["gid"], files.get("sudoers", []), files.get("doas")))

    for kind, entries in subids.items():
        mine = owned(entries, name, acct["uid"])
        overlaps = foreign_overlaps(entries, name, acct["uid"], ids[kind])
        result[kind] = {"ranges": [[s, c] for _, s, c in mine], "foreign_overlaps": overlaps}
        if overlaps:
            problems.append(f"{kind}: rozsah se překrývá s jiným účtem nebo zasahuje do skutečných id")
        if len(mine) > 1:
            problems.append(f"{kind}: účet má více rozsahů")
        elif len(mine) == 1 and mine[0][2] < subid_count:
            problems.append(f"{kind}: rozsah je menší než {subid_count}")
        elif not mine:
            if phase == "post":
                problems.append(f"{kind}: účet nemá rozsah")
            else:
                result["plan"][kind] = plan_range(entries, subid_count, ids=ids[kind])
    return result


def _read(path: str, required: bool) -> str:
    try:
        with open(path, "rb") as fh:
            data = fh.read(MAX_FILE_BYTES + 1)
    except FileNotFoundError:
        if required:
            raise ParseError(f"{path}: soubor chybí")
        return ""
    if len(data) > MAX_FILE_BYTES:
        raise ParseError(f"{path}: soubor je příliš velký")
    return data.decode("utf-8", "strict")


def home_state(path: str) -> dict:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return {"exists": False}
    state = {"exists": True, "is_symlink": stat.S_ISLNK(st.st_mode), "is_dir": stat.S_ISDIR(st.st_mode),
             "uid": st.st_uid, "mode": stat.S_IMODE(st.st_mode)}
    state["has_ssh"] = state["is_dir"] and not state["is_symlink"] and os.path.lexists(os.path.join(path, ".ssh"))
    return state


def read_files(root: str = "/", home: str | None = None) -> dict:
    """Načte vše, co `assess` potřebuje. Chybějící passwd/group/shadow = ParseError."""
    def p(rel):
        return os.path.join(root, rel.lstrip("/"))
    out = {key: _read(p(f"/etc/{key}"), key in REQUIRED_FILES) for key in ("passwd", "group", "shadow", "subuid", "subgid")}
    out["login_defs"] = _read(p("/etc/login.defs"), False)
    sudoers = []
    main = _read(p("/etc/sudoers"), False)
    if main:
        sudoers.append(("/etc/sudoers", main))
    sdir = p(SUDOERS_DIR)
    if os.path.isdir(sdir):
        for entry in sorted(os.listdir(sdir)):
            full = os.path.join(sdir, entry)
            if os.path.isfile(full):
                sudoers.append((f"{SUDOERS_DIR}/{entry}", _read(full, True)))
    out["sudoers"] = sudoers
    doas = p("/etc/doas.conf")
    out["doas"] = _read(doas, True) if os.path.exists(doas) else None
    out["home_state"] = home_state(p(home)) if home else None
    return out
