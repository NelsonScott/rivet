""""Keep it": a package Homebrew no longer offers that its owner wants to keep (2026-12-27 s).

CONTRACT.md "Other machines", "Keep it". STATE_DIR/machines-kept.json:

    {"<machine id>": {"cask:rar": {"at": "<iso>"}}}

A key is what Remove uses (`cask:<name>` / `formula:<name>`); a bare name counts too. A kept package
is never offered for removal again, is never part of a Clean up, is not counted, and stays in the row
with `kept: true` so the page can name it as left alone. When nothing else is left, the row's status is
"kept": in no count, no button. The answer holds until its entry is deleted from the file.

A file that is there and cannot be read keeps everything: Rivet then removes nothing (refusing is the
safe reading of an answer nobody can read), and it is never written over.
"""
from __future__ import annotations

import json

import machines as M
from common import STATE_DIR, now_iso, state_lock, write_json_atomic
from elsewhere_apply import Refused

PATH = STATE_DIR / "machines-kept.json"
UNREADABLE = f"{PATH.name} cannot be read, so Rivet does not know what you want to keep and removes nothing"


def load() -> dict | None:
    """The file; {} when there is none; None when it is there and is not what Rivet writes."""
    try:
        doc = json.loads(PATH.read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) and all(isinstance(v, dict) for v in doc.values()) else None


def is_kept(mid, p, doc: dict | None | bool = False) -> bool:
    """`doc`: load()'s answer when there are many to ask about."""
    import machines_remove as MR
    doc = load() if doc is False else doc
    if doc is None:
        return True
    mine = doc.get(str(mid)) or {}
    return MR.key_of(p) in mine or p.get("name") in mine


def mark(mid: str, members: list) -> None:
    """The collector's side: `kept: true` on what could only be removed and its owner keeps. An
    unreadable file marks nothing (nobody said "keep it" to these); plan() and Remove refuse then."""
    doc = load()
    for p in members:
        if doc and (p.get("disabled") or p.get("leftover")) and is_kept(mid, p, doc):
            p["kept"] = True
            p.pop("remove", None)


def close(row: dict) -> dict:
    """The row once kept packages are all that is left in it."""
    n = sum(1 for p in row.get("members") or [] if p.get("kept"))
    for k in ("can_update", "ask", "does", "button", "password"):
        row.pop(k, None)
    row.update(status="kept", action=None, confirm=False, count=0, stuck_count=0, badge=None, command=None,
               manual=None, risk="green", reason="", severity="unknown", summary=f"{n} left alone")
    return row


def _reworded(row: dict, m: dict) -> dict:
    """The row in state.json right after an answer: the kept package leaves its words and buttons."""
    import elsewhere as E
    import machines_apply as MA
    import machines_remove as MR
    import machines_words                   # 2026-12-27 r: reword the long text, then say it short again
    machines_words.whole_again(row)
    ms = row["members"]
    dead = lambda: [p for p in ms if p.get("disabled") and not p.get("leftover") and not p.get("kept")]     # noqa: E731
    gone = lambda: [p for p in ms if p.get("leftover") and not p.get("kept") and not p.get("stuck")]        # noqa: E731
    words = lambda: (MR.disabled_words(dead()) if dead() else "", MR.leftovers_words(gone()) if gone() else "")     # noqa: E731
    before = words()
    mark(m["id"], ms)
    if all(p.get("kept") for p in ms):
        return close(row)
    for field in ("reason", "detail"):
        if isinstance(row.get(field), str):
            for old, new in zip(before, words()):
                row[field] = row[field].replace(old, new) if old else row[field]
            row[field] = " ".join(row[field].split())
    if not row.get("count"):
        row["summary"] = f"{len(gone())} to clean up" if gone() else f"{len(dead())} no longer offered"
        row["badge"] = "cleanup" if gone() else "retired"
    MA.offer([row], m)
    machines_words.finish(m, [row])
    return E.decide_action(row)


def keep(mid: str, package: str) -> tuple[dict, str]:
    """The answer, written -> (the row as it is now, one sentence). Refused when it is not about a
    package in the list that could be removed. `mid` may also be the row's own id."""
    import elsewhere_apply as EA
    import machines_remove as MR
    from common import STATE_PATH
    mid = mid.split(":")[1] if mid.startswith("machine:") and mid.count(":") == 2 else mid
    machines, _err = M.load_config(M.config_path())
    m = next((x for x in machines if x["id"] == mid), None)
    if m is None:
        raise Refused(f"{mid or 'That machine'} is not in machines.json (any more). Check again first.")
    try:
        state = json.loads(STATE_PATH.read_text())
    except (OSError, ValueError):
        state = {}
    row = EA.find_item(state, f"machine:{mid}:brew")
    p = next((p for p in row.get("members") or [] if isinstance(p, dict) and package in (MR.key_of(p), p.get("name"))), None)
    if p is None or not (p.get("disabled") or p.get("leftover")):
        raise Refused(f"{package.partition(':')[2] or package or 'That package'} is not a package {m['label']} would be asked "
                      "to remove. Check again first.")
    with state_lock():
        doc = load()
        if doc is None:
            raise Refused(UNREADABLE + ".")
        doc.setdefault(mid, {})[MR.key_of(p)] = {"at": now_iso()}
        write_json_atomic(PATH, doc)
    row = _reworded(row, m)
    EA.patch_state(row)
    return row, f"Rivet leaves {p['name']} on {m['label']} alone from now on."
