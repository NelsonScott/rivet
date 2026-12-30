"""What needs a package on this PC, and the packages nothing needs any more (2026-12-30, CONTRACT.md "Leftovers").

Two things for the page, both worked out and never guessed (no model, no "you never use this": Linux keeps no record
of that):

  put_needs(items, facts)    every dnf row gets `needs`: who needs it, how it came, what it is
  section(facts)             the top-level `leftovers` of state.json: ONE row, "35 packages nothing needs any more"

dnf's own unneeded list (what `dnf autoremove` would take) is where the row starts; the rules in why_stays() and
split() take packages out again. All rules are here, one test each in test_leftovers.ItStays, and anything
unknown means "not this time". Removing them, and putting them back, is leftovers_apply.py.

    leftovers-kept.json      {"evince-libs.x86_64": {"at": iso}}      "Keep it": never offered again
    leftovers-removed.json   {"packages": [{name, arch, evr, size_bytes, summary, at}]}      for "Put them back"
"""
from __future__ import annotations

import datetime as _dt
import fnmatch
import glob
import json
import os
import re
import tomllib
from pathlib import Path

import common
import lanes
from common import now_iso, write_json_atomic

REMOVE_ID = "leftovers:dnf"             # in a plan: remove what the row lists
UNDO_ID = "leftovers:undo"              # in a plan: put back what was removed
UNDO_DAYS = 30
SHOWN = 4                               # names in a line before "and N more"
NA_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,199}\.[a-z0-9_]{2,12}\Z")

# ---------------------------------------------------------------- the rules: what always stays

# (patterns, why). The first that matches the package's name decides.
FAMILIES = (
    (("kernel", "kernel-*", "kmod", "kmod-*", "akmod", "akmods", "akmod-*", "kmodtool", "dkms", "*-dkms"), "it belongs to the kernel and its modules"),
    (("*nvidia*", "cuda*", "libcuda*"), "it belongs to the NVIDIA driver"),
    (("grub2*", "grubby", "shim*", "efi*", "mokutil", "systemd-boot*", "sdubby", "os-prober"), "it belongs to starting this PC"),
    (("dracut*", "plymouth*", "linux-firmware*", "*-firmware", "microcode_ctl"), "it belongs to starting this PC"),
    (("systemd*", "glibc*", "libgcc", "libstdc++", "filesystem", "setup", "basesystem", "bash", "coreutils*", "util-linux*",
      "dbus*", "pam", "pam-libs", "polkit*", "selinux-policy*", "cryptsetup*", "lvm2*", "btrfs-progs", "fedora-release*"), "Fedora itself is built on it"),
    (("rpm", "rpm-*", "dnf*", "libdnf*", "python3-libdnf*", "python3-dnf*", "librepo", "libsolv"), "it installs and removes packages"),
    # packaging/rivet-updater.spec Requires: run from a checkout, no package says that Rivet needs them
    (("rivet-updater", "python3-gobject*", "python3-rpm", "gtk4", "libadwaita", "webkitgtk6.0", "flatpak", "flatpak-libs",
      "hicolor-icon-theme"), "Rivet itself runs on it"),
)


def family(name: str) -> str | None:
    for pats, why in FAMILIES:
        if any(fnmatch.fnmatchcase(name, p) for p in pats):
            return why
    # what the network, ssh and Python stand on: the same list that makes other machines wait (lanes.SHAKES)
    return "the network or Rivet stands on it" if lanes.shakes([name]) else None


PROTECTED_CONF = ["/etc/dnf/dnf.conf", "/etc/dnf/libdnf5.conf.d/*.conf", "/usr/share/dnf5/libdnf.conf.d/*.conf"]
PROTECTED_DIR = "/etc/dnf/protected.d/*.conf"
VERSIONLOCK = Path("/etc/dnf/versionlock.toml")


class Unknown(Exception):
    """Something a rule needs cannot be read: then nothing is offered."""


def protected() -> list[str]:
    """dnf's own protected packages: the `protected_packages` lines and the files they point at."""
    out, files = [], set(glob.glob(PROTECTED_DIR))
    try:
        for conf in (p for pat in PROTECTED_CONF for p in sorted(glob.glob(pat))):
            for m in re.finditer(r"(?m)^\s*protected_packages\s*=\s*(.*(?:\n[ \t]+\S.*)*)", Path(conf).read_text()):
                for word in re.split(r"[\s,]+", m.group(1)):
                    if word.startswith("glob:"):
                        files.update(glob.glob(word[5:]))
                    elif word:
                        out.append(word)
        for f in sorted(files):
            out += [ln.strip() for ln in Path(f).read_text().splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    except (OSError, UnicodeDecodeError) as exc:
        raise Unknown(f"dnf's list of protected packages cannot be read ({exc})") from exc
    return out


def pinned() -> list[str]:
    """Packages held at a version with `dnf versionlock`. (Rivet's own held-back things, holds.py, are Flatpaks:
    they bring what they need along and use no package.)"""
    try:
        doc = tomllib.loads(VERSIONLOCK.read_text())
        return [str(p["name"]) for p in doc.get("packages") or []]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise Unknown(f"the list of packages held at a version cannot be read ({VERSIONLOCK})") from exc


def why_stays(na: str, p: dict | None, *, prot: list, pins: list, kept: dict, extras: list) -> str | None:
    """Why this one package of dnf's list stays, looking at nothing but itself; None = it may go."""
    if not p:
        return "the rpm database does not know it"
    name = p["name"]
    if family(name):
        return family(name)
    if any(fnmatch.fnmatchcase(name, pat) for pat in prot):
        return "dnf protects it"
    if p.get("reason") == "User":
        return "you installed it"
    if p.get("reason") == "Group":
        return "it came with a part of Fedora you have"
    if p.get("reason") not in ("Dependency", "Weak Dependency"):
        return "dnf does not know why it is here"
    if any(fnmatch.fnmatchcase(name, pat) for pat in pins):
        return "it is held at its version"
    if len(p.get("evrs") or []) != 1:
        return "several versions of it are installed"
    if na in extras:
        return "no repository has it any more, so it could not be put back"
    if na in kept or name in kept:
        return "you keep it"
    return None


def split(facts: dict | None, kept: dict | None = None) -> tuple[list[str], dict[str, str]]:
    """(what may go, {what stays: why}) of dnf's unneeded list. Raises Unknown when a rule cannot be answered."""
    if not facts:
        raise Unknown("the rpm database could not be read")
    if facts.get("unneeded") is None:
        raise Unknown("dnf did not say which packages nothing needs")
    if facts.get("extras") is None:
        raise Unknown("dnf did not say which packages could be put back")
    kept = load_kept() if kept is None else kept
    if kept is None:
        raise Unknown(f"{kept_path().name} cannot be read, so Rivet does not know what you want to keep")
    pkgs, unneeded = facts["packages"], list(dict.fromkeys(facts["unneeded"]))
    ctx = {"prot": protected(), "pins": pinned(), "kept": kept, "extras": facts["extras"]}
    stays: dict[str, str] = {}
    for na in unneeded:
        why = why_stays(na, pkgs.get(na), **ctx)
        if why:
            stays[na] = why
    go = [na for na in unneeded if na not in stays]
    # Until nothing changes: what is used by something that stays, stays; and what uses a leftover that stays, stays
    # too: dnf takes the no longer needed parts of a removed package along, and there is no unprivileged way to tell
    # its daemon not to, so removing the user would take the kept one with it.
    listed = set(unneeded)
    users = {na: [u for k in ("needed_by", "recommended_by") for u in pkgs[na].get(k) or []] for na in unneeded if na in pkgs}
    while True:
        gone, moved = set(go), {}
        for na in go:
            u = next((u for u in users[na] if u not in gone), None)
            if u:
                moved[na] = f"{_name(u, pkgs)} uses it" + (" and stays" if u in listed else "")
        for na, us in users.items():
            if na in stays:
                for u in us:
                    if u in gone and u not in moved:
                        moved[u] = f"it uses {_name(na, pkgs)}, which stays"
        if not moved:
            return go, stays
        stays.update(moved)
        go = [na for na in go if na not in moved]


# ---------------------------------------------------------------- words


def _name(na: str, pkgs: dict) -> str:
    return (pkgs.get(na) or {}).get("name") or na.rsplit(".", 1)[0]


def and_list(names: list[str], total: int | None = None) -> str:
    """"a", "a and b", "a, b and c", "a, b, c, d and 12 more"."""
    more = (total if total is not None else len(names)) - len(names)
    parts = list(names) + ([f"{more} more"] if more > 0 else [])
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1] if parts else ""


def size(n: int) -> str:
    """As the page says it (fmtBytes in app.js)."""
    for unit, div in (("GB", 1e9), ("MB", 1e6), ("KB", 1e3)):
        if n >= div:
            v = n / div
            return f"{v:.1f} {unit}" if v < 10 and unit != "KB" else f"{v:.0f} {unit}"
    return f"{n} B"


def packages(n: int) -> str:
    return f"{n} package" + ("" if n == 1 else "s")


def row_words(n: int, bytes_: int) -> str:
    return f"{packages(n)} nothing needs any more ({size(bytes_)})"


def needs_of(na: str, facts: dict, going: set | None = None) -> dict | None:
    """`needs` of one package: {by, by_count, came, line, what, leftover}. None when the database has no such package."""
    pkgs = facts["packages"]
    p = pkgs.get(na)
    if not p:
        return None

    def names(key):
        return list(dict.fromkeys(n for n in (_name(u, pkgs) for u in p.get(key) or []) if n != p["name"]))
    by, rec = names("needed_by"), names("recommended_by")
    # what somebody chose to have says more than one more library: those first
    chosen = {_name(u, pkgs) for u in p.get("needed_by") or [] if (pkgs.get(u) or {}).get("reason") == "User"}
    by.sort(key=lambda n: (n not in chosen, n.lower()))
    came = {"User": "user", "Group": "group", "Dependency": "dependency", "Weak Dependency": "dependency"}.get(p.get("reason"), "unknown")
    leftover = na in (going or ())
    how = {"user": "You installed it.", "group": "It is part of Fedora's base."}.get(came, "")
    if came == "user" and family(p["name"]) and not family(p["name"]).startswith("Rivet"):
        how = "It is part of Fedora's base."          # the installer writes the kernel and the like down as chosen
    if leftover:
        line = "Nothing needs it any more." + (f" Only other leftovers use it ({and_list(by[:SHOWN], len(by))})." if by else "")
    elif by:
        line = f"Needed by {and_list(by[:SHOWN], len(by))}." + (f" {how}" if how else "")
    elif how:
        line = f"{how} No other package needs it."
    elif rec:
        line = f"It came with {and_list(rec[:SHOWN], len(rec))}, which works better with it but can do without."
    elif came == "dependency":
        line = "It came with something else. No other package needs it now."
    else:
        line = "No other package needs it. dnf does not know how it came here."
    return {"by": by[:SHOWN], "by_count": len(by), "came": came, "line": line, "what": p.get("summary") or None, "leftover": leftover}


# ---------------------------------------------------------------- the collector's side


def going_now(facts: dict | None) -> set:
    try:
        return set(split(facts)[0])
    except Unknown:
        return set()


def put_needs(items: list[dict], facts: dict | None) -> int:
    """`needs` on every dnf row the facts know. Without facts the rows stay as they are. Returns how many."""
    if not facts:
        return 0
    going, n = going_now(facts), 0
    for it in items:
        if it.get("source") != "dnf" or it.get("op") == "release":
            continue
        name = str(it.get("name") or "")
        arch = str(it.get("ref") or "").rsplit(".", 1)[-1]
        needs = next((x for x in (needs_of(f"{name}.{a}", facts, going) for a in (arch, "noarch", "x86_64")) if x), None)
        if needs:
            it["needs"] = needs
            n += 1
    return n


def section(facts: dict | None) -> dict:
    """The top-level `leftovers` of state.json. Never raises: what cannot be known is `status: "unknown"` + why."""
    doc = {"status": "ok", "why": None, "checked_at": now_iso(), "count": 0, "size_bytes": 0, "summary": "", "members": [],
           "kept": [], "stays": [], "undo": None}
    try:
        go, stays = split(facts)
    except Unknown as exc:
        doc.update(status="unknown", why=str(exc))
        return doc
    pkgs = facts["packages"]
    gone = set(go)

    def member(na):
        p = pkgs[na]
        return {"id": na, "name": p["name"], "arch": p["arch"], "evr": p["evrs"][0], "size_bytes": p["size"], "summary": p.get("summary") or "",
                "used_by": sorted({_name(u, pkgs) for u in p.get("needed_by") or [] if u in gone})}
    doc["members"] = sorted((member(na) for na in go), key=lambda m: (-m["size_bytes"], m["name"]))
    doc["count"] = len(go)
    doc["size_bytes"] = sum(m["size_bytes"] for m in doc["members"])
    doc["summary"] = row_words(doc["count"], doc["size_bytes"]) if go else ""
    kept = load_kept() or {}
    for na, why in sorted(stays.items()):
        entry = {"id": na, "name": _name(na, pkgs), "why": why}
        doc["kept" if na in kept else "stays"].append(entry)
    doc["undo"] = undo_offer(set(pkgs))
    return doc


# ---------------------------------------------------------------- the two files


def kept_path() -> Path:
    return common.STATE_DIR / "leftovers-kept.json"


def removed_path() -> Path:
    return common.STATE_DIR / "leftovers-removed.json"


def load_kept() -> dict | None:
    """{} when there is none; None when it is there and is not what Rivet writes: then nothing is offered."""
    try:
        doc = json.loads(kept_path().read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) and all(isinstance(v, dict) for v in doc.values()) else None


def load_removed() -> list[dict]:
    """What was removed in the last UNDO_DAYS days. Unreadable = nothing to offer back."""
    try:
        rows = json.loads(removed_path().read_text())["packages"]
        limit = _dt.datetime.now().astimezone() - _dt.timedelta(days=UNDO_DAYS)
        return [r for r in rows if NA_RE.match(f"{r['name']}.{r['arch']}") and _dt.datetime.fromisoformat(r["at"]) > limit]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []


def remember_removed(rows: list[dict]) -> None:
    """Added to what is remembered; the same package twice is its newest removal. Older than 30 days drops out."""
    with common.state_lock():
        new = {f"{r['name']}.{r['arch']}": r for r in load_removed() + rows}
        write_json_atomic(removed_path(), {"packages": list(new.values())})


def forget_removed(ids: set) -> None:
    """These are still there after all (dnf stopped before them): nothing to put back."""
    with common.state_lock():
        write_json_atomic(removed_path(), {"packages": [r for r in load_removed() if f"{r['name']}.{r['arch']}" not in ids]})


def undo_offer(installed: set) -> dict | None:
    """{count, size_bytes, names, at, until}: removed by Rivet, not installed now, less than 30 days ago."""
    rows = [r for r in load_removed() if f"{r['name']}.{r['arch']}" not in installed]
    if not rows:
        return None
    first = min(_dt.datetime.fromisoformat(r["at"]) for r in rows)
    return {"count": len(rows), "size_bytes": sum(int(r.get("size_bytes") or 0) for r in rows), "names": sorted(r["name"] for r in rows),
            "at": max(r["at"] for r in rows), "until": (first + _dt.timedelta(days=UNDO_DAYS)).isoformat(timespec="seconds")}


def patch_state(new: dict, path: Path | None = None) -> None:
    """Swap `leftovers` in state.json (tmp + rename, under the lock); nothing without a state.json."""
    path = path or common.STATE_PATH
    with common.state_lock(path.parent):
        try:
            doc = json.loads(path.read_text())
        except (OSError, ValueError):
            return
        doc["leftovers"] = new
        doc["generated_at"] = now_iso()
        write_json_atomic(path, doc)


def keep(na: str, on: bool = True, *, facts: dict | None = None) -> tuple[bool, str]:
    """"Keep it" / "Offer it again": the answer is written, and the row worked out again. (ok, one sentence)."""
    import rpm_facts
    if not NA_RE.match(na or ""):
        return False, "That is not a package name."
    facts = facts or rpm_facts.read()
    if on and (not facts or na not in (facts.get("unneeded") or [])):
        return False, f"{na.rsplit('.', 1)[0]} is not one of the leftovers now. Check again first."
    with common.state_lock():
        doc = load_kept()
        if doc is None:
            return False, f"{kept_path().name} cannot be read, so nothing was changed."
        if on:
            doc[na] = {"at": now_iso()}
        else:
            doc.pop(na, None)
        write_json_atomic(kept_path(), doc)
    patch_state(section(facts))
    name = na.rsplit(".", 1)[0]
    return True, f"Rivet leaves {name} alone from now on." if on else f"{name} is offered again."
