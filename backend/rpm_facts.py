#!/usr/bin/python3
"""What the rpm database and dnf know about the installed packages (2026-12-30, CONTRACT.md "Leftovers").

    facts = rpm_facts.read()          # {"packages": {...}, "unneeded": [...], "extras": [...], "files": {...}} or None

For every installed package: who needs it (packages that require something it provides, or one of its files), who
recommends it, why it is here (dnf's own reason, packages.toml), its one-line summary and its size. Plus two lists
only dnf can give: what it calls unneeded, and what no enabled repository has any more. And the files of the
unneeded ones (only those: mercurial alone has 1822). All read-only, as the user.

A child process reads the database (`rpm_facts.py --scan`), never this one: a locked or broken rpm database would
otherwise hold Python's lock and with it the whole collector. Three children side by side, then the files, about 1 s; it is
kept in rpm-facts.json until the rpm database or packages.toml changes, so an hourly check reads one file. The
key is the database, not a package's version: who needs kmodtool changes when akmods goes, not when kmodtool does.
"""
from __future__ import annotations

import json
import os
import sys
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common  # noqa: E402

VERSION = 2                    # 2: `files`
TIMEOUT_S = 60
MAX_AGE_S = 24 * 3600          # what the repositories still have changes without the rpm database changing
RPMDB = [Path(p) / f for p in ("/usr/lib/sysimage/rpm", "/var/lib/rpm") for f in ("rpmdb.sqlite", "rpmdb.sqlite-wal")]
REASONS = Path("/usr/lib/sysimage/libdnf5/packages.toml")
NA = "%{name}.%{arch}\\n"
UNNEEDED_CMD = ["dnf5", "repoquery", "--quiet", "--installed", "--unneeded", "--queryformat", NA]
# --cacheonly: check-upgrade has just refreshed the same metadata; this must never go to the network itself
EXTRAS_CMD = ["dnf5", "repoquery", "--quiet", "--cacheonly", "--installed", "--extras", "--queryformat", NA]


def cache_path() -> Path:
    return common.STATE_DIR / "rpm-facts.json"


# ---------------------------------------------------------------- the scan (in the child)


def requirement_names(req: str) -> list[str]:
    """The names in one Requires. Plain: itself. Rich ("(a or b)", "(a >= 1 if b)"): every name that may be the
    needed one; the condition behind if / unless is not needed. A name too many only keeps a package."""
    if not req.startswith("("):
        return [req]
    out, skip, after_op, depth, words = [], None, False, 0, []
    for raw in req.split():
        opens = len(raw) - len(raw.lstrip("("))
        word = raw.lstrip("(")
        closes = 0
        while word.endswith(")") and word.count(")") > word.count("("):
            word, closes = word[:-1], closes + 1
        words.append((opens, word, closes))
    for opens, word, closes in words:
        depth += opens
        if word in ("if", "unless"):
            skip = depth
        elif word == "else":
            skip = None
        elif word in ("and", "or", "with", "without"):
            pass
        elif word in ("<", "<=", "=", ">=", ">"):
            after_op = True
        elif after_op:
            after_op = False
        elif word and skip is None:
            out.append(word)
        depth -= closes
        if skip is not None and depth < skip:
            skip = None
    return out


def scan() -> dict:
    """{"name.arch": {name, arch, evrs, summary, size, needed_by, recommended_by}} from the rpm database."""
    import rpm
    ts = rpm.TransactionSet("/", rpm._RPMVSF_NOSIGNATURES | rpm._RPMVSF_NODIGESTS)
    pkgs, provides, wants = {}, {}, {"needed_by": {}, "recommended_by": {}}
    for h in ts.dbMatch():
        name, arch = h[rpm.RPMTAG_NAME], h[rpm.RPMTAG_ARCH]
        if not arch or name == "gpg-pubkey":
            continue
        na = f"{name}.{arch}"
        p = pkgs.setdefault(na, {"name": name, "arch": arch, "evrs": [], "summary": h[rpm.RPMTAG_SUMMARY] or "", "size": 0})
        p["evrs"].append(f"{h[rpm.RPMTAG_EPOCH] or 0}:{h[rpm.RPMTAG_VERSION]}-{h[rpm.RPMTAG_RELEASE]}")
        p["size"] += int(h[rpm.RPMTAG_LONGSIZE] or 0)
        for cap in h[rpm.RPMTAG_PROVIDENAME]:
            provides.setdefault(cap, set()).add(na)
        for key, tag in (("needed_by", rpm.RPMTAG_REQUIRENAME), ("recommended_by", rpm.RPMTAG_RECOMMENDNAME)):
            for req in h[tag]:
                for cap in requirement_names(req):
                    wants[key].setdefault(cap, set()).add(na)
    if not pkgs:
        raise RuntimeError("the rpm database lists no package")
    for key, caps in wants.items():
        found = {}
        for cap, who in caps.items():
            owners = set(provides.get(cap) or ())
            if cap.startswith("/"):
                owners |= {f"{h[rpm.RPMTAG_NAME]}.{h[rpm.RPMTAG_ARCH]}" for h in ts.dbMatch("basenames", cap)}
            for o in owners:
                found.setdefault(o, set()).update(who)
        for na, p in pkgs.items():
            p[key] = sorted(found.get(na, set()) - {na})
    return pkgs


def files_of(nas: list[str]) -> dict[str, list[str]]:
    """{"name.arch": every path the package lists, links and folders too}."""
    import rpm
    ts = rpm.TransactionSet("/", rpm._RPMVSF_NOSIGNATURES | rpm._RPMVSF_NODIGESTS)
    out: dict[str, list[str]] = {}
    for na in nas:
        name, arch = na.rsplit(".", 1)
        for h in ts.dbMatch("name", name):
            if h[rpm.RPMTAG_ARCH] == arch:
                out.setdefault(na, []).extend(h[rpm.RPMTAG_FILENAMES])
    return out


# ---------------------------------------------------------------- the parent's side


def stamp() -> list | None:
    """What the answer depends on: the files dnf and rpm write. None: cannot tell, so nothing is kept."""
    out = []
    for p in [*RPMDB, REASONS]:
        try:
            st = p.stat()
            out.append([str(p), st.st_mtime_ns, st.st_size])
        except OSError:
            continue
    return out if len(out) >= 2 else None


def reasons() -> dict:
    """{"name.arch": "User" | "Dependency" | "Weak Dependency" | "Group" | ...}; raises when unreadable."""
    with REASONS.open("rb") as fh:
        doc = tomllib.load(fh)
    return {na: str(v.get("reason") or "") for na, v in doc["packages"].items() if isinstance(v, dict)}


def _lines(cmd: list[str]) -> list[str] | None:
    cp = common.run(cmd, timeout=TIMEOUT_S)
    if cp.returncode != 0:
        common.log(f"rpm facts: {' '.join(cmd[:2])} exited {cp.returncode}: {cp.stderr.strip()[:160]}", quiet=True)
        return None
    return [ln.strip() for ln in cp.stdout.splitlines() if ln.strip()]


def _scan_child(*args: str) -> dict | None:
    cp = common.run([sys.executable or "python3", str(Path(__file__).resolve()), *(args or ["--scan"])], timeout=TIMEOUT_S)
    if cp.returncode != 0:
        common.log(f"rpm facts: the rpm database could not be read ({cp.stderr.strip()[-160:] or cp.returncode})", quiet=True)
        return None
    try:
        doc = json.loads(cp.stdout)
    except ValueError:
        return None
    return doc if isinstance(doc, dict) and doc else None


def gather() -> dict | None:
    """Everything, read now. None: the rpm database cannot be read. A list dnf did not give is None."""
    fake = os.environ.get("RIVET_RPM_FACTS")
    if fake:                                   # QA: a made-up machine instead of this one
        try:
            doc = json.loads(Path(fake).read_text())
        except (OSError, ValueError):
            return None
        return doc if isinstance(doc.get("packages"), dict) else None
    with ThreadPoolExecutor(max_workers=3) as ex:
        f_scan, f_un, f_ex = ex.submit(_scan_child), ex.submit(_lines, UNNEEDED_CMD), ex.submit(_lines, EXTRAS_CMD)
        pkgs, unneeded, extras = f_scan.result(), f_un.result(), f_ex.result()
    if pkgs is None:
        return None
    try:
        why = reasons()
    except (OSError, ValueError, KeyError, AttributeError) as exc:
        common.log(f"rpm facts: {REASONS} cannot be read ({type(exc).__name__})", quiet=True)
        why = {}
    for na, p in pkgs.items():
        p["reason"] = why.get(na, "")
    files = _scan_child("--files", *unneeded) if unneeded else {}
    return {"packages": pkgs, "unneeded": unneeded, "extras": extras, "files": files}


def read(*, fresh: bool = False) -> dict | None:
    """The facts, from the kept answer while nothing was installed, removed or updated since. Never raises."""
    try:
        key = None if os.environ.get("RIVET_RPM_FACTS") else stamp()
        if key and not fresh:
            try:
                doc = json.loads(cache_path().read_text())
                if (doc.get("version") == VERSION and doc.get("stamp") == key and isinstance(doc.get("packages"), dict)
                        and 0 <= time.time() - doc["at"] < MAX_AGE_S):
                    return doc
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                pass
        facts = gather()
        # kept only when it is whole, and when nothing changed while it was read
        if facts and key and all(facts[k] is not None for k in ("unneeded", "extras", "files")) and stamp() == key:
            common.write_json_atomic(cache_path(), {"version": VERSION, "stamp": key, "at": time.time(), **facts})
        return facts
    except Exception as exc:  # noqa: BLE001 - nobody waits for this and nothing depends on it
        common.log(f"rpm facts: {type(exc).__name__}: {exc}", quiet=True)
        return None


if __name__ == "__main__":
    if sys.argv[1:] == ["--scan"]:
        json.dump(scan(), sys.stdout)
    elif sys.argv[1:2] == ["--files"]:
        json.dump(files_of(sys.argv[2:]), sys.stdout)
    else:
        sys.exit("usage: rpm_facts.py --scan | --files NAME.ARCH ...")
