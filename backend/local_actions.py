"""Local actions: your own script behind a row Rivet has no way to update.

Added 2026-12-29; see docs/LOCAL-ACTIONS.md (for users) and CONTRACT.md "Local actions". Some updates can
only be installed by something Rivet will never know: a vendor's app, a web page, a cable. Who has a
script for that can hang it on the row, in CONFIG_DIR/local-actions.json (a list):

    {"match": "ha:update.desk_lamp_firmware"        the row id, or {"id": ...}, {"entity_id": ...},
                                                    {"source": ..., "name": ...}; what is given must all match
     "label": "Update with my script",              the button
     "script": "/home/you/bin/lamp-firmware",       absolute, a regular file of yours, not writable by others
     "before": "Plug the lamp in first.",           optional: shown right before it starts, Continue / Not now
     "minutes": 15,                                 optional: it is stopped after this
     "says": "Only the vendor's tool can."}         optional: the row's one sentence

The collector calls offer(): a row that matches and that Rivet cannot run itself gets `action: "local"`.
rivet-apply --other-update calls run(), which believes neither the page nor state.json about WHAT to
run: the entry is looked up again here. The script gets no shell, no arguments, no terminal and a small
environment (RIVET_ROW_ID, _NAME, _FROM, _TO); it runs as the user, and nothing here can become root.
Its exit code is only a claim: 0 = "done", and then the collector's own check of that row decides;
75 = "a person is needed", its last line says for what; anything else failed.

The file is advice for the collector: missing, broken or odd means "no local actions", never an error.
"""
from __future__ import annotations

import json
import os
import re
import stat
import time

import elsewhere as E
from common import CONFIG_DIR, log

PATH = CONFIG_DIR / "local-actions.json"
MINUTES, MAX_MINUTES = 15, 240
NEEDS_YOU = 75                      # EX_TEMPFAIL: the script's "I need you", its last line says why
KEYS = {"id", "entity_id", "source", "name"}
OPEN = ("open", "copy", None)       # the actions that run nothing: only such a row can get a local one
KEEP_ENV = ("PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "XDG_RUNTIME_DIR",
            "DBUS_SESSION_BUS_ADDRESS", "SSH_AUTH_SOCK")
ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


def _line(v, limit: int) -> str | None:
    s = re.sub(r"\s+", " ", v).strip() if isinstance(v, str) else ""
    return s[:limit] or None


def _entry(e) -> dict | None:
    """One entry in its clean form, or None for one that is not usable."""
    if not isinstance(e, dict):
        return None
    m = e.get("match")
    m = {"id": m} if isinstance(m, str) else m
    if not isinstance(m, dict) or not m or set(m) - KEYS or not all(isinstance(v, str) and v for v in m.values()):
        return None
    if not ("id" in m or "entity_id" in m or {"source", "name"} <= set(m)):
        return None                 # a name alone, or a whole source, would hit rows nobody meant
    if not isinstance(e.get("script"), str) or not e["script"] or "\0" in e["script"]:
        return None
    n = e.get("minutes", MINUTES)
    ok = isinstance(n, (int, float)) and not isinstance(n, bool) and 0 < n <= MAX_MINUTES
    if e.get("before") is not None and _line(e["before"], 300) is None:
        return None                 # it wanted to ask something first and cannot: then it must not run at all
    return {"match": m, "script": e["script"], "label": _line(e.get("label"), 40) or "Update",
            "before": _line(e.get("before"), 300), "says": _line(e.get("says"), 300), "minutes": n if ok else MINUTES}


def load() -> list[dict]:
    """The usable entries. Never raises."""
    try:
        doc = json.loads(PATH.read_text())
    except (OSError, ValueError):
        return []
    return [e for e in map(_entry, doc) if e] if isinstance(doc, list) else []


def find(it: dict, entries: list[dict]) -> dict | None:
    return next((e for e in entries if all(it.get(k) == v for k, v in e["match"].items())), None)


def script_problem(path: str) -> str | None:
    """Why this script must not be started, as the end of a sentence about it."""
    if not os.path.isabs(path):
        return "is not an absolute path"
    try:
        st = os.lstat(path)
    except OSError:
        return "is not there"
    if not stat.S_ISREG(st.st_mode):
        return "is not a regular file"
    if st.st_uid != os.getuid():
        return "belongs to another user"
    if st.st_mode & 0o022:
        return "can be changed by others (chmod go-w)"
    if not os.access(path, os.X_OK):
        return "is not executable (chmod u+x)"
    return None


def eligible(it: dict) -> bool:
    """May this row have a local action at all? Not one Rivet runs itself, not a row of another machine
    (machines.json has its own switch), not a container that holds data (never updated from Rivet)."""
    return it.get("status") == "ok" and it.get("action") in OPEN and it.get("source") != "machine" \
        and not it.get("stateful")


def offer(items: list[dict]) -> None:
    """The collector's step, after decide_action. Never raises: a check must not fail over this file."""
    try:
        entries = load()
        for it in items:
            if it.pop("local", None) is not None:
                it.pop("button", None)      # a reused row from a check when there was an entry for it
            e = find(it, entries) if entries and eligible(it) else None
            if not e:
                continue
            why = script_problem(e["script"])
            if why:
                log(f"local action for {it.get('id')} not offered: {e['script']} {why}")
                continue
            it.update(action="local", button=e["label"], confirm=False,
                      local={"before": e["before"], "minutes": e["minutes"], "says": e["says"],
                             "script": E.tilde(e["script"])})      # for the eye only: run() never reads it back
    except Exception as exc:  # noqa: BLE001
        log(f"local actions skipped: {type(exc).__name__}: {exc}")


# --------------------------------------------------------------------------- the run (rivet-apply)
def rebuild(it: dict) -> dict:
    """The entry for this row as the file says it NOW; elsewhere_apply.Refused when it must not run."""
    from elsewhere_apply import Refused
    name = it.get("name") or it.get("id")
    own = E.decide_action(dict(it))         # what Rivet itself would do with the row, whatever state.json says
    if it.get("action") != "local" or not eligible(own):
        raise Refused(f"{name} has no local action.")
    e = find(it, load())
    if not e:
        raise Refused(f"There is no local action for {name} any more (local-actions.json).")
    why = script_problem(e["script"])
    if why:
        raise Refused(f"Not started: {E.tilde(e['script'])} {why}.")
    return e


def script_env(it: dict) -> dict:
    env = {k: os.environ[k] for k in KEEP_ENV if os.environ.get(k)}
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    for k, v in (("ID", "id"), ("NAME", "name"), ("FROM", "installed"), ("TO", "latest")):
        env["RIVET_ROW_" + k if k in ("ID", "NAME") else "RIVET_" + k] = str(it.get(v) or "").replace("\0", "")
    return env


def check_again(it: dict) -> tuple[dict | None, str | None]:
    """The collector's own check, for this row's source: (the row as it is now or None = gone, error)."""
    entry = next((r for r in E.REGISTRY if r[0] == it.get("source")), None)
    if not entry:
        return None, "nothing checks it any more"
    r, _dt = E.run_one(entry[0], entry[2], entry[3])
    if r.get("status") != "ok":
        return None, str(r.get("error") or r.get("hint") or "the check gave no answer").rstrip(".")
    now = next((i for i in r.get("items") or [] if i.get("id") == it["id"]), None)
    if now and now.get("status") != "ok":
        return None, str(now.get("hint") or "the check gave no answer").rstrip(".")
    return now, None


class _Lines:
    """The run's Emitter, with the script's last lines kept and terminal colours taken out."""

    def __init__(self, em):
        self.em, self.last = em, []

    def emit(self, step, status, pct=None, msg="", log=None, **extra):
        msg, log = ANSI.sub("", msg or ""), ANSI.sub("", log or "")
        self.last = (self.last + [log])[-4:]
        self.em.emit(step, status, pct, msg, log, **extra)


def run(em, it: dict, *, confirmed: bool = False) -> int:
    """`confirmed`: the person answered Continue to `before` just now. Without it such a script never starts,
    whoever calls."""
    import elsewhere_apply as EA
    from rivet_apply import stream_lines
    e = rebuild(it)
    name = it.get("name") or it["id"]
    if e["before"] and not confirmed:
        raise EA.Refused(f"Not started: {name} needs you first. {e['before']}")
    em.emit(EA.STEP, "start", 0, f"Running your script for {name}…", f"$ {E.tilde(e['script'])}")
    tap, t0 = _Lines(em), time.monotonic()
    rc, last = stream_lines([e["script"]], tap, EA.STEP, timeout=e["minutes"] * 60, env=script_env(it),
                            cwd=os.path.dirname(e["script"]), group=True)
    last = ANSI.sub("", last).strip()
    if rc == NEEDS_YOU:
        why = (last or "The script needs you, but did not say for what").rstrip(".")
        return _end(em, it, "needs_you", f"{name}: {why}.", why + ".")
    if rc:
        n = f"{e['minutes']:g} minute{'' if e['minutes'] == 1 else 's'}"
        why = f"it did not finish in {n} and was stopped" if rc == 124 and time.monotonic() - t0 >= e["minutes"] * 60 \
            else last if rc == 127 and last and not tap.last \
            else f"exit {rc}" + (f": {last[:200]}" if last else "")
        return _end(em, it, "failed", f"The script for {name} failed ({why}).", why, cause="\n".join(tap.last) or why)
    em.emit(EA.STEP, "progress", 95, f"The script is done. Checking {name} again…", None)
    now, err = check_again(it)
    if err:
        why = f"The script finished, but {name} could not be checked: {err}."
        return _end(em, it, "failed", why, why)
    have = (now or {}).get("installed")
    if now and (not have or E.is_newer(have, it.get("latest"))):
        why = f"The script finished, but {name} is still at {have or 'its old version'}."
        return _end(em, dict(it, installed=have), "failed", why, why)
    return _end(em, it, "updated", f"{name} is now {have or it.get('latest')}.", None, have=have)


def _end(em, it: dict, result: str, summary: str, note: str | None, *, cause: str | None = None, have=None) -> int:
    import elsewhere_apply as EA
    ok = result == "updated"
    row = EA.updated_row(it, have, result=result, note=note)
    em.emit(EA.STEP, "ok" if ok else "fail", 100, summary, None)
    EA.patch_state(row)
    em.done("ok" if ok else "fail", reboot_required=False, kmod_verified=None, summary=summary,
            cause=None if ok else cause or note, other={"id": it["id"], "result": result, "item": row})
    return 0 if ok else 1
