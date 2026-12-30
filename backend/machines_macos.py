"""macOS itself on another Mac: "Install and restart", and the time the Mac is away for it.

Added 2026-12-27 (k, part 2); see CONTRACT.md "Other machines", "macOS itself". The one thing in Rivet
that restarts another machine: macOS's own update, on a Mac with "apply": true, on the user's click and
answered confirmation, with that Mac's password. Never ticked, never in a batch, never a new major
version, never on battery, never while something else there installs or restarts.

What softwareupdate wants (its man page on macOS 27; sources in the contract): root, and on Apple silicon
the password of an owner of the disk too (`--user`, `--stdinpass`). It has to come without a newline:
with one, macOS 27 answers "Password rejected". Both come from the one password of machines_password.

The Mac goes away in the middle of this, so the run ends "restarting" and the next checks say the rest.
machines-restart.json holds, per machine, what was started and when: no command, no password. The file is
advice: missing or broken means nothing is known to be restarting, and nothing in it can start anything.
NOT proven on a real Mac: everything after the click.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import threading

from common import STATE_DIR, now_iso, state_lock, write_json_atomic
from elsewhere_apply import Refused
import machines_apple as MAP

PATH = STATE_DIR / "machines-restart.json"
BUTTON = "Install and restart"
BACK_MIN = 10                           # measured on a real Mac: 4 to 5 minutes for a small update
AWAY_S = 45 * 60                        # no answer for this long after the restart is still "restarting"
KEEP_S = 7 * 86400
INSTALL_TIMEOUT_S = float(os.environ.get("RIVET_MACOS_TIMEOUT_S", str(2 * 3600)))      # a 6 GB download, then the preparing
_LOCK = threading.Lock()                # the collector reads its machines in parallel

# The password is read before the pipe starts, so sudo's own question cannot race it for the FIFO;
# printf is the shell's own, so it is in no argument list. No --force: an app that will not quit may stop it.
RESTART_SCRIPT = r"""
export LC_ALL=C
printf "@@RIVET begin\n"
if ! command -v softwareupdate >/dev/null 2>&1; then echo "softwareupdate is not installed here."; exit 127; fi
if ! pmset -g batt 2>/dev/null | head -n 1 | grep -q "AC Power"; then printf "@@RIVET battery\n"; exit 75; fi
if ps -axo ucomm=,args= 2>/dev/null | grep -Eq -e "^startosinstall" -e "^shutdown" -e "^Installer Progr" -e "^softwareupdate .* --install" -e "^softwareupdate .* --download" -e "^softwareupdate .* --restart" -e "^softwareupdate .* -[a-zA-Z]*[idR]"; then printf "@@RIVET busy\n"; exit 75; fi
if [ -z "$SUDO_ASKPASS" ] || ! sudo -n true 2>/dev/null; then printf "@@RIVET nosudo\n"; exit 77; fi
printf "@@RIVET boot=%s\n" "$(sysctl -n kern.boottime 2>/dev/null)"
caffeinate -is -w $$ >/dev/null 2>&1 </dev/null &
if [ "$(uname -m)" = arm64 ]; then
  P=$("$SUDO_ASKPASS")
  printf "%s" "$P" | sudo -n softwareupdate --install "$1" --restart --agree-to-license --user "$(id -un)" --stdinpass 2>&1
else
  sudo -n softwareupdate --install "$1" --restart --agree-to-license 2>&1 </dev/null
fi
"""
SCRIPTS = {"restart": RESTART_SCRIPT}

AUTH = re.compile(r"failed to authenticate|authentication fail|password rejected|incorrect password|not (?:a |an )?(?:volume )?owner", re.I)
READY = re.compile(r"^(Downloaded|Installed|Restarting|Done)\b", re.I)
READY_PCT = 95                          # without the password it stops at 98.5; a link lost past this is the restart
CUT = (255, 143, 137, 129)              # ssh lost, or its shell ended by the Mac going down


# --------------------------------------------------------------------------- the row
def _major(v) -> str:
    return str(v or "").split(".")[0]


def wants(it: dict) -> bool:
    """macOS's own update within the version this Mac is on, that restarts it."""
    a = it.get("apple") if isinstance(it.get("apple"), dict) else {}
    return a.get("os") is True and a.get("restart") is True and _major(it.get("latest")).isdigit() \
        and _major(it.get("installed")) == _major(it.get("latest"))


def shown(label: str) -> str:
    return f'softwareupdate --install "{label}" --restart --agree-to-license --user "$(id -un)" --stdinpass'


def hands_off(it: dict | None) -> str | None:
    """Why nothing else (Fix it, Claude) may touch this row, or None: its button restarts that Mac, or the
    Mac is restarting for it. other_fix.refusal() asks before anything else about a machine row."""
    it = it or {}
    if it.get("restarting") is True or it.get("login") is True:
        return f"{it.get('machine_label') or 'That machine'} is away for a macOS update. There is nothing to fix; the next check says how it went."
    if it.get("action") == "restart_update":
        return f"{it.get('name') or 'macOS'}: Fix it never installs macOS or restarts {it.get('machine_label') or 'another machine'}. Use {BUTTON}."
    return None


def plan(it: dict, *, password: bool = False) -> dict:
    """machines_apply.plan() for a row wants() says yes to: the same answer, or Refused."""
    name, label, a = it.get("name"), it.get("machine_label") or "that machine", it["apple"]
    if it.get("status") != "ok":
        raise Refused(f"{name} on {label} has nothing to update (check again first).")
    if it.get("as_of"):
        raise Refused(f"{label} did not answer at the last check, so its list is old. Check again first.")
    if not isinstance(a.get("label"), str) or not MAP.LABEL_RE.match(a["label"]):
        raise Refused(f"{name}: refusing an odd update label: {a.get('label')!r}")
    if a.get("battery"):
        raise Refused(f"{label} runs on battery. Plug it in, then check again.")
    if not password:
        raise Refused(f"{name} on {label} needs the password of {label}; press {BUTTON} in Rivet's window, which asks for it.")
    return {"thing": "macos", "runs": [], "names": [str(name)], "does": [shown(a["label"])], "ask": True}


def offered(it: dict) -> None:
    """The collector's side: the button, and one line on why pressing it beats waiting."""
    a, label = it["apple"], it["machine_label"]
    it.update(button=BUTTON, manual=None, password={"names": [f"{it['name']} {it.get('latest') or ''}".strip()], "only": True})
    it["reason"] = f"{a.get('why') or ''} " + (
        "macOS also installs it by itself, but Apple spreads that over weeks." if a.get("auto") else f"Rivet asks for the password of {label}.")


def not_offered(it: dict) -> None:
    """apply is on and plan() said no: on battery it is the plug it waits for, not the person."""
    if (it.get("apple") or {}).get("battery") and wants(it):
        it["manual"] = f"Plug in {it['machine_label']} first"


# --------------------------------------------------------------------------- what the Mac says about itself
def boot_of(text) -> int | None:
    m = re.search(r"\bsec = (\d+)", str(text or ""))
    return int(m.group(1)) if m else None


def power(sec: dict) -> dict:
    """The read script's `power` section -> {battery, boot, user}; None = it did not say."""
    lines = [x.strip() for x in (sec or {}).get("power") or [] if x.strip()]
    user = next((x for x in lines if re.fullmatch(r"[A-Za-z0-9._-]+", x)), None)
    return {"battery": any("Battery Power" in x for x in lines), "boot": next((b for b in map(boot_of, lines) if b), None), "user": user}


# --------------------------------------------------------------------------- the memo
def _load() -> dict:
    try:
        doc = json.loads(PATH.read_text())
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in doc.items() if isinstance(v, dict)} if isinstance(doc, dict) else {}


def _put(mid: str, entry: dict | None) -> None:
    with _LOCK, state_lock():
        doc = _load()
        if entry is None and mid not in doc:
            return
        doc.pop(mid, None)
        if entry is not None:
            doc[mid] = entry
        try:
            PATH.parent.mkdir(parents=True, exist_ok=True)
            write_json_atomic(PATH, doc)
        except OSError:
            pass


def memo(mid: str, now: float) -> tuple[dict, float] | None:
    """What was started on this machine and how long ago, or None."""
    e = _load().get(mid)
    try:
        age = now - _dt.datetime.fromisoformat(e["at"]).timestamp()
        ok = all(isinstance(e[k], str) for k in ("id", "from", "to"))
    except (KeyError, TypeError, ValueError):
        return None
    return (e, age) if ok and -300 <= age <= KEEP_S else None


# --------------------------------------------------------------------------- the checks after it
def away(m: dict, status: str, why: str | None, now: float) -> str | None:
    """The Mac did not answer: the sentence for its row when that is because of a restart Rivet asked
    for, else None. A refused key counts: before anyone logs in, a Mac with FileVault takes no keys."""
    import machines as M
    got = memo(m["id"], now) if m.get("kind") == "mac" and status != "ok" else None
    refused = (why or "").startswith(M.NO_LOGIN)
    if got is None or (status == "failed" and not refused and got[1] > AWAY_S):
        return None
    e, age = got
    if age <= AWAY_S and not refused:
        verb = "is restarting" if e.get("sure") else "is probably restarting"
        return f"{m['label']} {verb} to install macOS {e['to']}. It is usually back in about {BACK_MIN} minutes."
    return f"{m['label']} restarted for macOS {e['to']} and probably waits at its login screen. Log in there once."


def say_away(rows: list, entry: dict, said: str) -> None:
    waits = "login screen" in said
    rows[0].update(hint=said, restarting=not waits, login=waits)
    entry.update(note="Waits at its login screen" if waits else "Restarting for a macOS update")


def back(E, m: dict, rows: list, info: dict, sec: dict, now: float) -> None:
    """The Mac answered: how did it go? Settles the memo; `rows` gets the verdict on the macOS row."""
    import machines as M
    import machines_apply as MA
    got = memo(m["id"], now)
    if got is None:
        return
    e, age = got
    os_l = [x.strip() for x in sec.get("os") or []] + ["", ""]
    version, build, pw = os_l[0], os_l[1], power(sec)
    old = next((r for r in rows if r["id"] == e["id"]), None)
    there = build == e["build"] if e.get("build") else version == e["to"]
    if there or (version != e["from"] and not E.is_newer(version, e["to"])):
        _put(m["id"], None)
        off = pw["user"] == "root"
        ac = MA.verdict([f"it is back, on macOS {version}"], [f"nobody is logged in at {m['label']} yet, so what starts with the login there is off"]
                        if off else [], [])
        row = M.mrow(E, m, e["id"].split(":", 2)[2], "macOS", version, version, status="updated", risk="green", reason="",
                     what="The operating system.", after_check=ac,
                     last_run={"at": now_iso(), "result": "updated", "note": None if not off else ac["problems"][0]})
        rows[:] = [row] + [r for r in rows if r is not old]
        return
    booted = bool(pw["boot"] and e.get("boot") and pw["boot"] > e["boot"] + 60)
    if not booted and age <= AWAY_S and e.get("sure"):
        say = f"{m['label']} is about to restart for macOS {e['to']}. If an app there asks to save something, answer it."
        row = M.mrow(E, m, e["id"].split(":", 2)[2], "macOS", version, e["to"], status="cant_check", risk="yellow", reason="",
                     what="The operating system.", hint=say, restarting=True)
        rows[:] = [row] + [r for r in rows if r is not old]
        return
    _put(m["id"], None)
    if not e.get("sure") and not booted:
        return                                  # the link broke half way and nothing came of it: offered as before
    said = (f"{m['label']} restarted but is still on macOS {version}; the update did not go in." if booted else
            f"{m['label']} did not restart. An open app may have stopped it: save your work there, then try again.")
    if old is not None:
        old["last_run"] = {"at": now_iso(), "result": "failed", "note": said}
    else:
        info["note"] = said.rstrip(".")


# --------------------------------------------------------------------------- the run
class Steps(MAP.Steps):
    """One counter runs through both halves: to 60 it downloads, after that it prepares."""
    top = 0

    def words(self, verb, n):
        self.top = max(self.top, n)
        return (f"Downloading {self.what}: {n}%" if n < 60 else f"Preparing {self.what}: {n}%. The restart follows by itself"), n


def install(em, it: dict, m: dict, ssh: str) -> int:
    """The password was checked and the confirmation answered before this (machines_apply.run)."""
    import elsewhere_apply as EA
    import machines_apply as MA
    a, label = it["apple"], m["label"]
    what = f"{it['name']} {it['latest']}"
    em.emit(MA.STEP, "start", 0, f"Installing {what} on {label}. Half an hour or more, then it restarts…",
            f"{label} $ {shown(a['label'])}")
    steps = Steps(em, what)
    res = MA.remote(steps, ssh, m["host"], RESTART_SCRIPT, [a["label"]], INSTALL_TIMEOUT_S)
    if not res["began"]:
        return MA._fail(em, it, MA.not_sent(res, m, INSTALL_TIMEOUT_S))
    for mark, words in (("battery", f"{label} runs on battery. Plug it in and try again; nothing was changed"),
                        ("busy", f"{label} is already installing something or about to restart; nothing was changed"),
                        (MA.NOSUDO, f"{label} did not let Rivet install it; nothing was changed")):
        if mark in res["marks"]:
            return MA._fail(em, it, words, result="needs_you")
    lines = [x for x in res["lines"] if not x.startswith("Password:")]          # its prompt, also when the password was given
    no = next((x for x in lines if AUTH.search(x)), None)
    if no:
        return MA._fail(em, it, f"{label} did not take the password for {what} ({no[:120].rstrip('. ')}). The user Rivet logs in as "
                                "there has to be an owner of its disk. It does not restart", result="needs_you")
    if any(MAP.NOT_OFFERED.search(x) for x in lines):
        return MA._fail(em, it, f"Apple no longer offers {what}, so nothing was installed. Check again for what replaced it")
    ended, said = MA.how_it_ended("softwareupdate", res, INSTALL_TIMEOUT_S, label), MAP.trouble(lines)
    ready = steps.top >= READY_PCT or any(READY.search(x) for x in lines)
    build = re.search(r"-(\d+[A-Z]\d+[a-z]?)\Z", a["label"])
    e = {"id": it["id"], "from": it["installed"], "to": it["latest"], "build": build.group(1) if build else None, "at": now_iso(),
         "boot": next((boot_of(x) for x in res["marks"] if x.startswith("boot=")), None), "sure": True}
    if ready and (res["rc"] in CUT or (res["rc"] == 0 and not said)):
        _put(m["id"], e)
        msg = (f"{label} is restarting to install {what}. It is usually back in about {BACK_MIN} minutes; the next check says how it "
               "went. If it waits at its login screen, log in there once.")
        row = {k: v for k, v in it.items() if k not in ("can_update", "ask", "does", "button", "password", "badge", "last_run")}
        row.update(status="cant_check", action=None, confirm=False, manual=None, restarting=True, hint=f"Restarting for {what}. The next check says how it went.")
        em.emit(MA.STEP, "ok", 100, msg, None)
        EA.patch_state(row)
        em.done("ok", reboot_required=False, kmod_verified=None, summary=msg, other={"id": it["id"], "result": "restarting", "item": row})
        return 0
    if res["rc"] in (*CUT, 124):
        _put(m["id"], dict(e, sure=False))      # it may go on there: a Mac that goes away now is probably restarting
        return MA._fail(em, it, f"{ended}. If it goes on, {label} restarts by itself; the next check says")
    return MA._fail(em, it, f"{what} was not installed on {label}: {ended}" + (f". {said}" if said and said not in ended else "")
                    + ". It does not restart")
