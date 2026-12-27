"""One short sentence per Other-machines row (2026-12-27 r, the redesign of "Other machines").

The page draws a machine row as a risk dot, a name, ONE short sentence and one button. That sentence is
the row's `reason`. Until today `reason` was everything the collector knew, in one long line that the
page cut off with an ellipsis. finish() runs once at the end of machines.check_one (and on the row a run
hands back): it keeps every word under `detail`, which the open row shows, and writes the short
sentence into `reason`. Nothing here decides a colour, an action or a count: wording only.

A row this module does not know keeps its `reason` and gets no `detail`, so rows other modules add
(Apple updates Rivet installs, a restart) read exactly as their own module wrote them.
`self_handled: true` is also set on a macOS row while that Mac installs macOS by itself: the page
names such a row in the machine's "Looks after itself" line when it has no button.
"""
from __future__ import annotations

import re


def thing_of(row: dict) -> str:
    return str(row.get("id") or "").split(":", 2)[-1]


def both(items: list, n: int = 3) -> str:
    """"a", "a and b", "a, b and c", "a, b, c and 2 more"."""
    items = [str(x) for x in items]
    if len(items) > n:
        return ", ".join(items[:n]) + f" and {len(items) - n} more"
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1] if items else ""


def _major(v) -> str:
    return str(v or "?").split(".")[0]


def _others(n: int) -> str:
    return "" if n <= 0 else " The other one is routine." if n == 1 else f" The other {n} are routine."


STALE = re.compile(r"^Homebrew last refreshed its own list (.+?), so more may be behind\.")


def brew(row: dict, long: str) -> str | None:
    ms = [p for p in row.get("members") or [] if isinstance(p, dict)]
    live = [p for p in ms if not p.get("stuck") and not p.get("disabled") and not p.get("leftover") and not p.get("kept")]
    gone = [p for p in ms if p.get("leftover") and not p.get("stuck")]
    dead = [p for p in ms if p.get("disabled") and not p.get("leftover") and not p.get("kept")]
    held = [p for p in ms if p.get("stuck") and not p.get("leftover")]
    stale = STALE.match(long)
    if stale and live:
        return f"Homebrew's list is from {stale.group(1)}: more may be behind."
    if live:
        majors = [p for p in live if p.get("leaf") and p.get("severity") == "major"]
        rest = len(live) - len(majors)
        if len(majors) == 1:
            p = majors[0]
            return f"{p['name']} jumps from {_major(p.get('installed'))} to {_major(p.get('latest'))}." + _others(rest)
        if majors:
            return f"{both([p['name'] for p in majors])} jump a major version." + _others(rest)
        if len(live) == 1:
            return f"{live[0]['name']}, an app." if live[0].get("cask") else f"{live[0]['name']}."
        casks = sum(1 for p in live if p.get("cask"))
        mine = sum(1 for p in live if p.get("leaf") and not p.get("cask"))
        deps = len(live) - casks - mine
        parts = [f"{mine} you installed" if mine else "",
                 (f"{deps} dependency" if deps == 1 else f"{deps} dependencies") if deps else "",
                 (f"{casks} app" if casks == 1 else f"{casks} apps") if casks else ""]
        return ", ".join(x for x in parts if x) + ", all routine."
    if gone:
        return f"{len(gone)} leftover{'' if len(gone) == 1 else 's'} nothing uses."
    if dead:
        return f"Homebrew no longer offers {both([p['name'] for p in dead])}."
    if held:
        return f"Could not be updated: {both([p['name'] for p in held])}."
    return None


def apt(row: dict, long: str, label: str) -> str | None:
    ms = [p for p in row.get("members") or [] if isinstance(p, dict)]
    act = [p for p in ms if not p.get("stuck")]
    if row.get("self_handled"):
        return "Installs itself at the next nightly run."
    if not act:
        return f"Could not be updated: {both([p['name'] for p in ms])}." if ms else None
    them = "it" if len(act) == 1 else "them"
    sec = [p["name"] for p in act if p.get("security")]
    left = "nightly run" in long and (" left " in long or "did not take" in long)
    if sec and row.get("risk") == "red":
        tail = f"The nightly run did not take {'it' if len(sec) == 1 else 'them'}." if left else f"{label} does not patch itself."
        return f"{len(sec)} security update{'' if len(sec) == 1 else 's'}: {both(sec)}. {tail}"
    if left:
        return f"{both([p['name'] for p in act])}. The nightly run left {them} out."
    if "Nothing installs these by itself" in long:
        return f"Nothing installs these by itself on {label}." + (" Expect a restart." if any(p.get("core") for p in act) else "")
    return None


# the last one is what the Apple rows say once Rivet may install them (the key on the button says it instead)
SU_TAIL = re.compile(r" (?:macOS is set to install it by itself overnight|It asks for the Mac's password, so it is done at the Mac"
                     r"|Rivet asks for the password of |macOS also installs it by itself).*$")


def tailscale(row: dict, label: str) -> str | None:
    if row.get("self_installs") is True:
        days = row.get("behind_days")
        return f"Set to update itself, but has not for {days} days." if days else "Set to update itself."
    if row.get("can_update") or row.get("action") == "turn_on":
        return "Automatic updates are off on this Mac."
    return f"Automatic updates are off. Turn them on at {label}."


def short(m: dict, row: dict) -> str | None:
    """The one sentence for this row, or None to leave its reason alone."""
    long, thing, label = str(row.get("reason") or ""), thing_of(row), row.get("machine_label") or m.get("label") or "that machine"
    if thing == "brew":
        return brew(row, long)
    if thing == "apt":
        return apt(row, long, label)
    if thing == "tailscale":
        return tailscale(row, label)
    if thing.startswith("su-") and SU_TAIL.search(long):
        return SU_TAIL.sub("", long)
    if thing == "restart":
        k = re.match(r"Kernel (\S+) is installed; ", long)
        return f"Kernel {k.group(1)} waits for a restart." if k else "An installed update asked for a restart." if long else None
    return None


def whole_again(row: dict) -> dict:
    """Before a row that was finished is reworded (Keep it): the long text back in `reason`, so the
    rewording works on every word and finish() makes the short sentence anew."""
    if isinstance(row, dict) and row.get("detail"):
        row["reason"] = row.pop("detail")
    return row


def finish(m: dict, rows: list, entry: dict | None = None) -> None:
    """Shorten `reason` in place; the long text moves to `detail`. Never raises, never drops a word."""
    auto_os = bool(((entry or {}).get("self_updating") or {}).get("enabled")) and m.get("kind") == "mac"
    for row in rows or []:
        try:
            if not isinstance(row, dict) or row.get("source") != "machine" or row.get("status") != "ok" or row.get("as_of"):
                continue
            if auto_os and thing_of(row).startswith("su-macos") and "self_handled" not in row:
                row["self_handled"] = True
            if row.get("detail"):
                continue                    # already done (a row carried through a second pass)
            said = short(m, row)
            if said and said != row.get("reason"):
                row["detail"], row["reason"] = row.get("reason") or "", said
        except Exception:  # noqa: BLE001 - wording must never cost a row
            continue
