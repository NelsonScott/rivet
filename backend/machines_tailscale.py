"""Tailscale on a Mac: leave it alone while it updates itself, and one switch that makes it do so.

Added 2026-12-27 (f); see CONTRACT.md "Other machines", "Tailscale on a Mac". The Mac app has no
update command; it updates through its own built-in updater. So a row for it is only worth showing
when somebody can do something about it:

    updates itself, behind less than 14 days    no row at all
    updates itself, behind 14 days or more      a yellow row that says so (the safety net)
    does not update itself                      a row; with "apply": true its one button turns the
                                                app's own automatic updates on (AUTO_ON_SCRIPT)
    the App Store build                         no row, the App Store updates it (machines.rows_mac)

STATE_DIR/machines-tailscale.json remembers since when a Mac that updates itself has been behind:

    {"<machine id>": {"since": "<iso>", "installed": "<the version it had then>"}}

The clock starts at the first check that finds the app behind AND set to update itself. A newer
version appearing does not restart it. It is cleared when the app is current or automatic updates are
off, and starts again when the installed version moved on (the updater did its job, just not all the
way). The file is advice: missing, unreadable or oddly shaped means "since now", and nothing in it
can make Rivet run anything.
"""
from __future__ import annotations

import datetime as _dt
import json
import threading

from common import STATE_DIR, state_lock, write_json_atomic

PATH = STATE_DIR / "machines-tailscale.json"
QUIET_DAYS = 14
BUTTON = "Turn on"
WRITE = "defaults write io.tailscale.ipn.macsys SUAutomaticallyUpdate -bool true"
TIMEOUT_S = 30
_LOCK = threading.Lock()                # the collector reads its machines in parallel

# The one write, as the user (no root), then the same setting read back in the same session.
# Constant text, no single quotes, no arguments; listed in machines_apply.SCRIPTS so the
# write-command pin covers it.
AUTO_ON_SCRIPT = r"""
export LC_ALL=C
printf "@@RIVET begin\n"
@WRITE@ 2>&1 </dev/null
printf "@@RIVET auto=%s\n" "$(defaults read io.tailscale.ipn.macsys SUAutomaticallyUpdate 2>/dev/null)"
""".replace("@WRITE@", WRITE)


# --------------------------------------------------------------------------- since when
def _load() -> dict:
    try:
        doc = json.loads(PATH.read_text())
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in doc.items() if isinstance(v, dict)} if isinstance(doc, dict) else {}


def _save(doc: dict) -> None:
    try:
        PATH.parent.mkdir(parents=True, exist_ok=True)
        write_json_atomic(PATH, doc)
    except OSError:
        pass                                    # advice: a state dir that cannot be written loses it


def forget(mid: str) -> None:
    """Current, or not updating itself: the clock is off."""
    with _LOCK, state_lock():
        doc = _load()
        if doc.pop(mid, None) is not None:
            _save(doc)


def behind_days(mid: str, installed: str, now: float) -> int:
    """Whole days this Mac has been behind while set to update itself; starts the clock if needed."""
    with _LOCK, state_lock():
        doc = _load()
        e = doc.get(mid) or {}
        try:
            age = now - _dt.datetime.fromisoformat(e["since"]).timestamp()
        except (KeyError, TypeError, ValueError):
            age = -1.0
        if age >= 0 and e.get("installed") == installed:
            return int(age // 86400)
        since = _dt.datetime.fromtimestamp(now).astimezone().isoformat()
        doc[mid] = {"since": since, "installed": installed}
        _save(doc)
        return 0


# --------------------------------------------------------------------------- the row
def row(E, m: dict, installed: str, latest: str, *, auto: bool, tailnet: bool, now: float) -> dict | None:
    """The row of a standalone Tailscale.app that is behind, or None while it looks after itself."""
    import machines as M
    label, sev = m["label"], E.severity(installed, latest)
    facts = {"what": "Mesh VPN client (the standalone Mac app, not the App Store one).",
             "link": "https://tailscale.com/changelog", "manual": f"Needs you at {label}",
             "self_installs": auto, "via_tailscale": tailnet}
    if auto:
        days = behind_days(m["id"], installed, now)
        if days < QUIET_DAYS:
            return None
        return M.mrow(E, m, "tailscale", "Tailscale", installed, latest, risk="yellow", behind_days=days,
                      reason=f"{label} is set to update Tailscale by itself and has not for {days} days. "
                             f"Its menu there has the update.", **facts)
    forget(m["id"])
    return M.mrow(E, m, "tailscale", "Tailscale", installed, latest, risk="yellow" if sev == "major" else "green",
                  reason=f"The Mac app has no update command. At {label}: the Tailscale icon in the menu "
                         f"bar, Settings, turn on Automatically install updates, or pick the update there.", **facts)


def outdated_news(it: dict) -> bool:
    """A kept row (the Mac does not answer) from before this rule: it updates itself, so no row."""
    return it.get("self_installs") is True and not it.get("behind_days")


# --------------------------------------------------------------------------- the switch
def can_turn_on(it: dict) -> bool:
    return it.get("self_installs") is False


def offered(it: dict) -> None:
    """machines_apply.offer() gave this row its button: say what it does, not where to click."""
    it.update(button=BUTTON, manual=None,
              reason=f"Tailscale on {it['machine_label']} is not set to update itself. "
                     f"Turn that on once and Rivet leaves it alone.")


def turn_on(em, it: dict, m: dict, ssh: str) -> int:
    """Run AUTO_ON_SCRIPT on the Mac. What the setting says afterwards decides, not the exit code."""
    import elsewhere_apply as EA
    import machines_apply as MA
    label = m["label"]
    em.emit(MA.STEP, "start", 0, f"Turning on Tailscale's automatic updates on {label}…", f"{label} $ {WRITE}")
    res = MA.remote(em, ssh, m["host"], AUTO_ON_SCRIPT, [], TIMEOUT_S, plain=True)   # never with a password
    if not res["began"]:
        return MA._fail(em, it, MA.not_sent(res, m, TIMEOUT_S))
    said = next((x[5:].strip() for x in res["marks"] if x.startswith("auto=")), None)
    if said is None:
        return MA._fail(em, it, f"the connection to {label} was lost before Rivet could read the setting back. "
                                "Check again")
    if said != "1":
        return MA._fail(em, it, f"the setting did not stick: {label} still says Tailscale does not update itself"
                        + (f" ({res['last'][:160]})" if res["last"] else ""))
    forget(m["id"])                             # its 14 days start at the next check
    msg = f"Tailscale now updates itself on {label}."
    em.emit(MA.STEP, "ok", 100, msg, None)
    EA.patch_state(it, remove=True)
    em.done("ok", reboot_required=False, kmod_verified=None, summary=msg,
            other={"id": it["id"], "result": "turned_on", "item": None, "removed": True})
    return 0
