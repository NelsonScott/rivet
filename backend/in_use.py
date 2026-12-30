"""What of these packages is in use right now (2026-12-30, CONTRACT.md "Leftovers"): the facts behind two rules.

    in_use.look({"name.arch": [its files]}) -> {"name.arch": why it stays}         raises Unknown

  running    a process Rivet may read has one of the files as its program, or has it loaded. No package "needs" a
             codec or a plugin that a program opens by its path; the process that holds it does.
  service    a systemd unit among the files is switched on or running, for the system or for this user.
  wallpaper  the desktop's picture is one of the files.

All of it changes without the rpm database changing, so nothing here is ever kept: it is read at every check and
once more right before dnf is asked. Read-only, as the user. Another user's process cannot be read and is passed
over; a whole question without an answer is Unknown, and then no leftover is offered.

`fake` ({"running": [[name, [files]]], "units": {"system": {unit: {"enabled", "active"}}, "user": {}}, "wallpapers":
[paths]}, null = cannot be read) stands in for this PC: the made-up machines carry it (fixtures/fake_leftovers.py).
"""
from __future__ import annotations

import glob
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import unquote, urlparse

import common

PROC = Path("/proc")
TIMEOUT_S = 20
UNIT_RE = re.compile(r"^(?:/usr)?/lib/systemd/(system|user)/([^/]+\.(?:service|socket|timer|path))\Z")
# read-only; the units come behind it. A unit that is not there answers too, so one call does for all of them
UNITS_CMD = {"system": ["systemctl", "show", "--property=Id,Names,ActiveState,UnitFileState", "--"],
             "user": ["systemctl", "--user", "show", "--property=Id,Names,ActiveState,UnitFileState", "--"]}
WALLPAPER_CMDS = (["gsettings", "list-recursively", "org.gnome.desktop.background"],
                  ["gsettings", "list-recursively", "org.gnome.desktop.screensaver"])
# where a switched-on instance of a template (vpnc@home.service) is a link; systemctl does not list those
LINK_DIRS = {"system": ["/etc/systemd/system", "/run/systemd/system"],
             "user": ["~/.config/systemd/user", "/etc/systemd/user", "$XDG_RUNTIME_DIR/systemd/user"]}


class Unknown(Exception):
    """Something a rule needs cannot be read: then nothing is offered."""


# ---------------------------------------------------------------- reading this PC


def running() -> list[tuple[str, set[str]]]:
    """[(name, files it runs from or has loaded)] of every process Rivet may read."""
    out = []
    try:
        pids = [p for p in os.listdir(PROC) if p.isdigit()]
        own_root, own_mounts = _root("self")
    except OSError as exc:
        raise Unknown(f"the running programs cannot be listed ({exc.strerror})") from exc
    for pid in pids:
        files = set()
        try:
            files.add(os.readlink(PROC / pid / "exe"))
        except OSError:
            pass
        try:
            with open(PROC / pid / "maps", encoding="utf-8", errors="surrogateescape") as fh:
                files.update(ln[ln.index("/"):].rstrip("\n") for ln in fh if "/" in ln)
        except OSError:
            pass
        if not files:
            continue                         # another user's, a kernel thread, or gone in the meantime
        root, mounts = _root(pid)
        if None not in (root, own_root, mounts, own_mounts) and root != own_root and mounts != own_mounts:
            continue                         # in a container or a Flatpak: its /usr is not this PC's
        try:
            name = (PROC / pid / "comm").read_text(errors="replace").strip()
        except OSError:
            continue
        out.append((name or "a program", files))
    if not out:
        raise Unknown("the running programs cannot be read")
    return out


def _root(pid: str) -> tuple:
    """(its root folder, its mounts), None for what cannot be read. A browser's sandbox has another root and the same
    mounts, a hardened service the same root and other mounts: both run from this PC's files."""
    root = mounts = None
    try:
        st = os.stat(PROC / pid / "root")
        root = st.st_dev, st.st_ino
        mounts = os.readlink(PROC / pid / "ns/mnt")
    except OSError:
        pass
    return root, mounts


def units(scope: str, names: list[str]) -> dict[str, dict]:
    """{unit: {"enabled", "active"}} for these units of one manager; a template stands for all its instances."""
    ask = [n.replace("@.", "@*.") for n in names]
    cp = common.run(UNITS_CMD[scope] + ask, timeout=TIMEOUT_S)
    if cp.returncode != 0:
        raise Unknown(f"systemctl did not say which services are on ({(cp.stderr.strip() or f'exit {cp.returncode}')[:120]})")
    out = {n: {"enabled": False, "active": False} for n in names}
    seen = set()
    for block in cp.stdout.split("\n\n"):
        props = dict(ln.split("=", 1) for ln in block.splitlines() if "=" in ln)
        for full in {props.get("Id", ""), *props.get("Names", "").split()}:
            n = full if full in out else re.sub(r"@.*(\.[a-z]+)\Z", r"@\1", full)
            if n in out:
                seen.add(n)
                out[n]["enabled"] |= props.get("UnitFileState") in ("enabled", "enabled-runtime")
                out[n]["active"] |= props.get("ActiveState", "inactive") not in ("inactive", "failed")
    silent = [n for n in names if n not in seen and "@." not in n]
    if silent:
        raise Unknown(f"systemctl did not answer for {silent[0]}")
    for n in names:
        if "@." in n:
            stem, suffix = n.split("@.", 1)
            out[n]["enabled"] |= any(glob.glob(f"{glob.escape(os.path.expandvars(os.path.expanduser(d)))}/*.{kind}/{glob.escape(stem)}@?*.{suffix}")
                                     for d in LINK_DIRS[scope] for kind in ("wants", "requires", "upholds"))
    return out


def wallpapers() -> list[str]:
    """The desktop's and the lock screen's pictures. No GNOME settings = none."""
    out = []
    for cmd in WALLPAPER_CMDS:
        cp = common.run(cmd, timeout=TIMEOUT_S)
        for uri in re.findall(r"(?m)^\S+ picture-uri(?:-dark)? ['\"](.*)['\"]$", cp.stdout if cp.returncode == 0 else ""):
            u = urlparse(uri)
            if u.scheme in ("file", "") and u.path:
                out.append(unquote(u.path))
    return out


# ---------------------------------------------------------------- the rules


def _loaded(path: str, owners: dict[str, set]) -> set:
    """Whose file a process holds. A file an update replaced says " (deleted)", and may carry the old version in its
    name (libx.so.1.2.3, now libx.so.1.2.4): then the library's shorter names, which the package still has, decide."""
    if not path.endswith(" (deleted)"):
        return owners.get(path, set())
    path = path[:-len(" (deleted)")]
    found = set(owners.get(path, ()))
    while not found and re.search(r"\.so(\.\d+)+\Z", path):
        path = path.rsplit(".", 1)[0]
        found = set(owners.get(path, ())) if not path.endswith(".so") else set()
    return found


def _service_words(unit: str, st: dict) -> str | None:
    stem, kind = unit.rsplit(".", 1)
    what = f"its {kind if kind in ('socket', 'timer') else 'service'} {stem.rstrip('@')}"
    if st["enabled"]:
        return f"{what} is switched on"
    return f"{what} is {'running' if kind == 'service' else 'switched on'}" if st["active"] else None


def look(files: dict[str, list[str]], fake: dict | None = None) -> dict[str, str]:
    from leftovers import SHOWN, and_list            # it imports this module
    if not files:
        return {}
    owners: dict[str, set] = {}
    asked: dict[str, dict[str, set]] = {"system": {}, "user": {}}
    for na, paths in files.items():
        for f in paths:
            m = UNIT_RE.match(f)
            if m:
                asked[m.group(1)].setdefault(m.group(2), set()).add(na)
            for p in {f, os.path.realpath(f)}:            # rpm says /lib64/x and lists links; a process says what is behind
                owners.setdefault(p, set()).add(na)
    if fake is not None:
        def get(key):
            if fake.get(key) is None:
                raise Unknown({"running": "the running programs cannot be read", "units": "systemctl did not say which services are on"}[key])
            return fake[key]
        procs = [(name, set(fs)) for name, fs in get("running")]
        states = {s: {u: {"enabled": False, "active": False, **((get("units").get(s) or {}).get(u) or {})} for u in us} for s, us in asked.items() if us}
        pictures = fake.get("wallpapers") or []
    else:
        with ThreadPoolExecutor(max_workers=3) as ex:
            f_units = {s: ex.submit(units, s, sorted(us)) for s, us in asked.items() if us}
            f_pics = ex.submit(wallpapers)
            procs = running()
            states, pictures = {s: f.result() for s, f in f_units.items()}, f_pics.result()
    out: dict[str, str] = {}
    users: dict[str, set] = {}
    for name, held in procs:
        for path in held:
            for na in _loaded(path, owners):
                users.setdefault(na, set()).add(name)
    for na, names in users.items():
        ns = sorted(names, key=str.lower)
        out[na] = f"{and_list(ns[:SHOWN], len(ns))} {'is' if len(ns) == 1 else 'are'} using it right now"
    for pic in pictures:
        for na in owners.get(pic, set()) | owners.get(os.path.realpath(pic), set()):
            out.setdefault(na, "your wallpaper is one of its pictures")
    for scope, us in asked.items():
        for unit, nas in sorted(us.items()):
            why = _service_words(unit, states[scope][unit])
            for na in nas if why else ():
                out.setdefault(na, why)
    return out
