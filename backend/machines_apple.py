"""Apple's own updates on another Mac: the Update button of a "softwareupdate" row.

Added 2026-12-27 (k); see CONTRACT.md "Other machines", "Apple's updates on a Mac". For a Mac with
"apply": true, one update at a time, by the label `softwareupdate -l` gave at the last check:

    no restart (Command Line Tools, Safari)   `softwareupdate --install <label>` as root there
    macOS itself                              machines_macos.py

How softwareupdate asks for permission (its man page on macOS 27, and the sources in the contract): every
command but --list wants root. macOS itself wants, on Apple silicon, an owner's password as well; the
other updates do not. Root goes through machines_password, like every other step.

Rules of this file:
- The label is the one word of the other machine that travels back to it: LABEL_RE, no leading dash, its
  own quoted argument to a constant script. Never --all, never --recommended.
- An update whose list entry says it restarts is refused by install(), and its script has no --restart.
- The exit code does not decide: `softwareupdate --install` ends 0 for a label Apple no longer has. The
  Mac's own install history and its list, read again, do.
"""
from __future__ import annotations

import os
import re

from elsewhere_apply import Refused

LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._+()-]{0,127}\Z")
# Measured on a real Mac (its install log, 2026-12-12): Command Line Tools took 1 min 38 s once
# downloaded; the download is 0.5 GB. An hour leaves room for a slow line.
INSTALL_TIMEOUT_S = float(os.environ.get("RIVET_APPLE_TIMEOUT_S", "3600"))
LOOK_TIMEOUT_S = 30

INSTALL_SCRIPT = r"""
export LC_ALL=C
printf "@@RIVET begin\n"
if ! command -v softwareupdate >/dev/null 2>&1; then echo "softwareupdate is not installed here."; exit 127; fi
if ! sudo -n true 2>/dev/null; then printf "@@RIVET nosudo\n"; exit 77; fi
sudo -n softwareupdate --install "$1" --agree-to-license 2>&1 </dev/null
"""

# read-only: what this Mac says it installed
HISTORY_SCRIPT = r"""
export LC_ALL=C
printf "@@RIVET begin\n"
printf "@@RIVET history\n"
softwareupdate --history 2>/dev/null </dev/null
printf "@@RIVET end\n"
"""
SCRIPTS = {"install": INSTALL_SCRIPT, "history": HISTORY_SCRIPT}

NOT_OFFERED = re.compile(r"No such update|No updates are available", re.I)
TROUBLE = re.compile(r"No such update|No updates are available|Can.{1,3}t connect|Couldn.{1,3}t communicate|\bfail(ed|ure)?\b|"
                     r"\berror\b|not authorized|password rejected|not enough|insufficient|Password:", re.I)
PERCENT = re.compile(r"^(Downloading|Installing|Preparing):\s*(\d{1,3})(?:\.\d+)?%?$")


# --------------------------------------------------------------------------- what a row may run
def is_apple(thing: str) -> bool:
    return thing.startswith("su-")


def shown(label: str) -> str:
    return f'softwareupdate --install "{label}" --agree-to-license'


def plan(it: dict, *, password: bool = False) -> dict:
    """machines_apply.plan() for a `su-` row: the same answer, or Refused."""
    import machines_macos as MM
    name, label = it.get("name") or it.get("id"), it.get("machine_label") or "that machine"
    a = it.get("apple") if isinstance(it.get("apple"), dict) else None
    if a is not None and MM.wants(it):                      # macOS itself: installs AND restarts, asks first
        return MM.plan(it, password=password)
    if a is None or a.get("restart") is not False:          # unknown counts as "it restarts"
        raise Refused(f"{name}: Apple's updates are installed at {label}, never from Rivet, when they restart it.")
    if it.get("status") != "ok":
        raise Refused(f"{name} on {label} has nothing to update (check again first).")
    if it.get("as_of"):
        raise Refused(f"{label} did not answer at the last check, so its list is old. Check again first.")
    if not isinstance(a.get("label"), str) or not LABEL_RE.match(a["label"]):
        raise Refused(f"{name}: refusing an odd update label: {a.get('label')!r}")
    if not password:
        raise Refused(f"{name} on {label} needs the password of {label}; press Update in Rivet's window, which asks for it.")
    return {"thing": "apple", "runs": [], "names": [str(name)], "does": [shown(a["label"])],
            "ask": it.get("risk") != "green"}


def offered(it: dict) -> None:
    """The collector's side: this row has a button now, and it asks for the password first."""
    it["password"] = {"names": [it["name"]], "only": True}
    it["manual"] = None
    it["reason"] = f"{it['apple'].get('why') or ''} Rivet asks for the password of {it['machine_label']}.".strip()


def old_news(it: dict, m: dict) -> None:
    """A row kept from the last time the machine answered: no button, and it says what it waits for."""
    if isinstance(it.get("apple"), dict) and not str(it.get("manual") or "").startswith("Needs you"):
        it["manual"] = f"Waits for {m['label']}"


# --------------------------------------------------------------------------- the run
class Steps:
    """rivet-apply's emitter with softwareupdate's bare "Downloading: 41.20%" lines said once per percent."""

    def __init__(self, em, what: str):
        self.em, self.what, self.last = em, what, None

    def words(self, verb: str, n: int) -> tuple[str, int]:
        return f"{verb} {self.what}: {n}%", n

    def emit(self, step, status, pct=None, msg="", log=None, **kw):
        m = PERCENT.match(msg or "")
        if m and int(m.group(2)) <= 100:
            said, n = self.words(m.group(1), int(m.group(2)))
            if said == self.last:
                return
            self.last = said
            self.em.emit(step, status, n, said, None, **kw)
            return
        self.em.emit(step, status, pct, msg, log, **kw)


def trouble(lines: list) -> str:
    """What softwareupdate itself said went wrong, or ""."""
    return next((re.sub(r"\s+", " ", x)[:160].rstrip(". ") for x in lines if TROUBLE.search(x)), "")


def in_history(sec: dict | None, title: str, version: str | None) -> bool:
    """`softwareupdate --history`: "Command Line Tools for Xcode 27.3    27.3    12/27/2026, 18:02:11"."""
    want = title if not version or version in title else f"{title} {version}"
    return any(x.strip().startswith(want + " ") for x in (sec or {}).get("history") or [])


def install(em, it: dict, m: dict, ssh: str) -> int:
    """One update that needs no restart. The password was checked before this (machines_apply.password_stop)."""
    import machines as M
    import machines_apply as MA
    a, name, label = it["apple"], it["name"], m["label"]
    what = f"{name} {it.get('latest') or ''}".strip()
    em.emit(MA.STEP, "start", 0, f"Installing {what} on {label}. This takes a few minutes…", f"{label} $ {shown(a['label'])}")
    res = MA.remote(Steps(em, name), ssh, m["host"], INSTALL_SCRIPT, [a["label"]], INSTALL_TIMEOUT_S)
    if not res["began"]:
        return MA._fail(em, it, MA.not_sent(res, m, INSTALL_TIMEOUT_S))
    if MA.NOSUDO in res["marks"]:
        return MA._fail(em, it, f"{label} did not let Rivet install it; nothing was changed", result="needs_you")
    ended, said = MA.how_it_ended("softwareupdate", res, INSTALL_TIMEOUT_S, label), trouble(res["lines"])
    em.emit(MA.STEP, "progress", 95, f"Reading {label} again to see what it says now…", None)
    installed = in_history(MA.ask(ssh, m, HISTORY_SCRIPT, [], LOOK_TIMEOUT_S), a.get("title") or name, it.get("latest"))
    status, sec, why = MA.reread(ssh, m)
    ups = M.parse_softwareupdate(sec["softwareupdate"]) if status == "ok" and "softwareupdate" in sec and "end" in sec else None
    waiting = None if ups is None else any(u["label"] == a["label"] for u in ups)
    if not installed and any(NOT_OFFERED.search(x) for x in res["lines"]):
        return MA._fail(em, it, f"Apple no longer offers {what}, so nothing was installed. Check again for what replaced it")
    if installed or (waiting is False and res["rc"] == 0):
        ac = MA.verdict((["its install history has it"] if installed else []) + (["Apple no longer lists it"] if waiting is False else []),
                        [], [], [])
        return MA._updated(em, it, f"Updated {name} to {it.get('latest')} on {label}", ac, installed=it.get("latest"))
    if waiting is None:
        return MA._fail(em, it, f"{ended}, but {label} did not give its list afterwards" + (f" ({why})" if why else "")
                        + ", so Rivet could not confirm that it was installed. Check again")
    return MA._fail(em, it, f"{what} was not installed on {label}: {ended}" + (f". {said}" if said and said not in ended else ""))
