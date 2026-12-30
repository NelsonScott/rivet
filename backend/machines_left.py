"""What Rivet could not update on another machine, remembered so it stops offering it.

Added 2026-12-27 (e); see CONTRACT.md "Other machines", "What could not be updated". The first real
run left three Homebrew packages that can never go in from here (a disabled formula, a disabled
cask brew says nothing about, a cask whose installer wants the password), and the row went on
offering an Update that could only fail again. STATE_DIR/machines-left.json:

    {"<machine id>": {"brew" | "apt": {"<package>": {"latest": "<version it was tried for>",
                                                     "why": "<one plain sentence>", "at": "<iso>"}}}}

machines_apply.record() writes it after a run, from what the second read says is still behind.
machines.rows_brew / rows_debian ask current(): a package in the file WITH THE SAME `latest` is
`stuck` (not offered, not counted towards the colour); an entry whose version moved on, whose
package is no longer behind, or that is older than 30 days is dropped (a new version, or a month,
is a new chance).

The file is advice, never authority: missing, unreadable or oddly shaped means "nothing is stuck",
and nothing here can make Rivet run anything.
"""
from __future__ import annotations

import datetime as _dt
import json
import re

from common import STATE_DIR, now_iso, state_lock, write_json_atomic

PATH = STATE_DIR / "machines-left.json"
KEEP_S = 30 * 86400
# 2026-12-27 h: not a dead end but a question: with the machine's password it can go in, so machines.py
# offers these again on a machine Rivet may update (`password: true` on the member, never `stuck`)
PASSWORD, APT_PASSWORD = "its installer asks for the Mac's password", "installing it asks for the machine's password"
PASSWORDS = (PASSWORD, APT_PASSWORD)
DISABLED = "Homebrew no longer offers it"       # nobody can update it, there or here: no words where a button would be
THINGS = ("brew", "apt", "brew-remove")         # brew-remove (g): leftovers Homebrew would not let go


def at_machine(why, thing: str) -> bool:
    """2026-12-27 g: would being at that machine help? For apt yes (its repairs need root there); for
    Homebrew only when a password or a macOS permission was in the way, not when a package does not
    build or Homebrew dropped it."""
    return isinstance(why, str) and bool(why) and (
        thing == "apt" or bool(re.search(r"password|not permitted", why, re.I)))


def no_reason(thing: str) -> str:
    return f"{'Homebrew' if thing == 'brew' else 'apt'} did not upgrade it and gave no reason"


def load() -> dict:
    """The file, keeping only what has the right shape. Never raises."""
    try:
        doc = json.loads(PATH.read_text())
    except (OSError, ValueError):
        return {}
    out: dict = {}
    if not isinstance(doc, dict):
        return out
    for mid, things in doc.items():
        if not isinstance(mid, str) or not isinstance(things, dict):
            continue
        for thing, pkgs in things.items():
            if thing not in THINGS or not isinstance(pkgs, dict):
                continue
            for name, e in pkgs.items():
                if isinstance(name, str) and isinstance(e, dict) and all(
                        isinstance(e.get(k), str) and e.get(k) for k in ("latest", "why", "at")):
                    out.setdefault(mid, {}).setdefault(thing, {})[name] = {
                        "latest": e["latest"], "why": e["why"][:200], "at": e["at"]}
    return out


def _save(doc: dict) -> None:
    doc = {mid: {t: p for t, p in things.items() if p} for mid, things in doc.items()}
    doc = {mid: things for mid, things in doc.items() if things}
    try:
        if doc or PATH.exists():
            PATH.parent.mkdir(parents=True, exist_ok=True)
            write_json_atomic(PATH, doc)
    except OSError:
        pass                                    # advice: a state dir that cannot be written loses it


def _age(at: str, now: float) -> float | None:
    try:
        return now - _dt.datetime.fromisoformat(at).timestamp()
    except (TypeError, ValueError):
        return None


def current(mid: str, thing: str, behind: dict, now: float) -> dict:
    """{package: why} for the packages of `behind` ({name: latest}) that are stuck right now.
    Entries that no longer apply are dropped from the file on the way."""
    doc = load()
    mine = (doc.get(mid) or {}).get(thing) or {}
    keep = {}
    for name, e in mine.items():
        age = _age(e["at"], now)
        if name in behind and str(behind[name]) == e["latest"] and age is not None and age <= KEEP_S:
            keep[name] = e
    if keep != mine:
        with state_lock():                      # 2026-12-30: another machine's run may be writing its own part now
            doc = load()
            now_mine = (doc.get(mid) or {}).get(thing) or {}
            doc.setdefault(mid, {})[thing] = {n: e for n, e in now_mine.items() if n in keep or mine.get(n) != e}
            _save(doc)
    return {name: e["why"] for name, e in keep.items()}


def record(mid: str, thing: str, left: dict, done: list) -> None:
    """After a run: `left` = {package: (latest it was tried for, why)} goes in, `done` comes out."""
    if thing not in THINGS or not (left or done):
        return
    with state_lock():                          # 2026-12-30: two machines may finish at the same moment
        doc = load()
        mine = doc.setdefault(mid, {}).setdefault(thing, {})
        before = json.dumps(mine, sort_keys=True)
        for name in done:
            mine.pop(name, None)
        for name, (latest, why) in left.items():
            if latest:
                mine[name] = {"latest": str(latest), "why": str(why or no_reason(thing))[:200], "at": now_iso()}
        if json.dumps(mine, sort_keys=True) != before:
            _save(doc)
