"""Rivet doing the routine things on another machine by itself (2026-12-27 s).

CONTRACT.md "Other machines", "Routine work without a click". Unattended work on somebody's other
computer is the riskiest thing Rivet does, so this file only ever finds reasons NOT to: whatever it
cannot read, or cannot be sure of, means "nothing this time", and the row keeps its button.

    the stored yes   "routine": true in the machine's entry of machines.json, next to "apply": true.
                     The app asks once (`elsewhere.machines[].routine` = "ask") and writes the answer
                     with `rivet-apply --machine-routine <id> --on | --off`.
    the run          `rivet-apply --routine [id]`, started by systemd after an hourly check that ended
                     well (rivet-collect.service OnSuccess= -> rivet-routine.service). It is the row's
                     own Update without the click: machines_apply.run, which rebuilds and refuses as
                     always, never with a password and never "confirmed".
    the record       STATE_DIR/machines-routine.json: {"<id>": {"started": iso, "working": {...},
                     "changed": [{"at", "kind", "text"}]}}. `changed` is what Rivet did there, today and
                     in the last run, the clicked runs included; the collector copies it into state.json.

What is routine: in the Homebrew row of a Mac, green or yellow, every package that is not a new major
version of something installed on purpose, does not hang together with one (split()), and wants no
password, and the leftovers of that row; the apt row of a Debian box only when all of it is green. Then
the after-check and Rivet's own fix steps. What waits stays in the row, with its Update button. Nothing on a
Mac that restarts, installs macOS or waits at its login screen; its Apple rows (`su-`) are never looked at. Everything else stays a row: refusal() and plan_routine() are the whole list.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import shutil
import time
from pathlib import Path

import machines as M
import machines_apply as MA
import machines_macos as MM
import run_lock
from common import STATE_DIR, STATE_PATH, log, now_iso, state_lock, write_json_atomic
from elsewhere_apply import Refused

PATH = STATE_DIR / "machines-routine.json"
EVERY_S = 20 * 3600                 # at most one routine run per machine in this time
FRESH_S = 30 * 60                   # the check it acts on is not older than this
LOOK_TIMEOUT_S = 20
KINDS = ("updated", "removed", "fixed", "checked", "left")
KEEP = 60                           # lines of the record per machine
THING = {"mac": "brew", "debian": "apt"}

# read-only, constant, no single quotes; "$1" = the entry's busy_file, or empty
LOOK_SCRIPT = r"""
export LC_ALL=C
printf "@@RIVET begin\n"
f=$1
if [ "${f#"~/"}" != "$f" ]; then f=$HOME/${f#"~/"}; fi
if [ -n "$f" ] && [ -e "$f" ]; then printf "@@RIVET busy\n"; fi
if [ -n "$f" ] && [ -L "$f" ]; then printf "@@RIVET busy\n"; fi
printf "@@RIVET at-work\n"
if command -v softwareupdate >/dev/null 2>&1; then
  ps -axo ucomm=,args= 2>/dev/null | grep -E -e "^startosinstall" -e "^shutdown" -e "^Installer Progr" -e "^softwareupdate .* --install" -e "^softwareupdate .* --restart" -e "^softwareupdate .* -[a-zA-Z]*[iR]" | head -n 1
fi
printf "@@RIVET who\n"
if command -v pmset >/dev/null 2>&1; then stat -f %Su /dev/console 2>/dev/null; fi
printf "@@RIVET power\n"
if command -v pmset >/dev/null 2>&1; then
  pmset -g batt 2>/dev/null
else
  for d in /sys/class/power_supply/*; do
    if [ -r "$d/type" ]; then
      echo "supply|$(cat "$d/type")|$(cat "$d/online" 2>/dev/null)|$(cat "$d/status" 2>/dev/null)|$(cat "$d/scope" 2>/dev/null)"
    fi
  done
  echo supplies-read
fi
printf "@@RIVET end\n"
"""
SCRIPTS = {"routine-look": LOOK_SCRIPT}


# --------------------------------------------------------------------------- the record
def load() -> dict | None:
    """{} when there is none; None when it is there and nobody can read it."""
    try:
        doc = json.loads(PATH.read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) and all(isinstance(v, dict) for v in doc.values()) else None


def _ts(at) -> float | None:
    try:
        return _dt.datetime.fromisoformat(at).timestamp()
    except (TypeError, ValueError):
        return None


def changed(rec: dict, now: float | None = None) -> list[dict]:
    """Today's lines and the last run's, newest first. One run's lines share one `at`."""
    rows = [{k: e[k] for k in ("at", "kind", "text")} for e in rec.get("changed") or []
            if isinstance(e, dict) and e.get("kind") in KINDS and isinstance(e.get("text"), str) and _ts(e.get("at"))]
    if not rows:
        return []
    today = _dt.datetime.fromtimestamp(time.time() if now is None else now).date()
    last = max(_ts(e["at"]) for e in rows)
    rows = [e for e in rows if _ts(e["at"]) == last or _dt.datetime.fromtimestamp(_ts(e["at"])).date() == today]
    return sorted(rows, key=lambda e: -_ts(e["at"]))         # stable: a run keeps its own order


def answer(m: dict) -> str:
    if m.get("apply") is not True:
        return "off"
    return {True: "on", False: "off"}.get(m.get("routine"), "ask")


def facts(m: dict, now: float | None = None) -> dict:
    """The collector's side: what this machine's entry in state.json gets. Never raises."""
    rec = (load() or {}).get(m["id"]) or {}
    out = {"routine": answer(m), "changed": changed(rec, now)}
    if isinstance(rec.get("working"), dict) and run_lock.routine_running():     # a run that was killed is not working
        out["working"] = rec["working"]
    return out


def _entry(mid: str, **facts_) -> None:
    """Change this machine's entry in state.json; None takes a key out."""
    with state_lock():
        try:
            doc = json.loads(STATE_PATH.read_text())
            e = next(x for x in doc["elsewhere"]["machines"] if x.get("id") == mid)
        except (OSError, ValueError, KeyError, TypeError, StopIteration, AttributeError):
            return
        for k, v in facts_.items():
            if v is None:
                e.pop(k, None)
            else:
                e[k] = v
        doc["generated_at"] = now_iso()
        write_json_atomic(STATE_PATH, doc)


def _remember(mid: str, change) -> dict:
    """Change this machine's record on disk -> the record. OSError / ValueError when that is not possible."""
    with state_lock():
        doc = load()
        if doc is None:
            raise ValueError(f"{PATH.name} cannot be read")
        rec = doc.setdefault(mid, {})
        change(rec)
        write_json_atomic(PATH, doc)
    return rec


def _named(names: list, versions: dict, n: int = 12) -> str:
    def one(x):
        old, new = versions.get(x) or (None, None)
        return f"{x} {old} → {new}" if old and new and old != new else x
    return ", ".join(one(x) for x in names[:n]) + (f" and {len(names) - n} more" if len(names) > n else "")


def lines_of(it: dict, final: dict, waits: list | None = None) -> list[tuple[str, str]]:
    """What a finished run on a machine row did, for "What changed": [(kind, text)]. [] when nothing was run.
    `waits`: what the routine run left in the row on purpose."""
    o = final.get("other") or {}
    if o.get("result") in ("refused", "dry_run", "password", "turned_on", None):
        return []
    row, ac, out = o.get("item") or {}, o.get("after_check") or {}, []
    was = {p.get("name"): p for p in it.get("members") or [] if isinstance(p, dict)}
    up, gone = list(o.get("updated") or []), list(o.get("removed") or [])
    if up:
        out.append(("updated", f"{M.plural(len(up), 'package')}: "
                    + _named(up, {n: (p.get("installed"), p.get("latest")) for n, p in was.items()})))
    if o["result"] == "updated" and MA.thing_of(it).startswith("su-"):         # Apple's own, clicked
        out.append(("updated", f"{it.get('name')} {it.get('latest') or ''}".strip()))
    for n in gone:
        out.append(("removed", f"{n} ({'a leftover, nothing used it' if (was.get(n) or {}).get('leftover') else 'Homebrew no longer offers it'})"))
    out.extend(("fixed", x) for x in o.get("fixed") or [])
    if ac.get("checked") and (up or gone or o.get("fixed")):
        out.append(("checked", ", ".join(ac["checked"])))
    if up or gone or o.get("fixed"):
        out.extend(("left", f"Not checked: {x}") for x in ac.get("not_checked") or [])
    if up or gone:
        out.extend(("left", x) for x in waits or [])
    label = it.get("machine_label") or "that machine"
    now = {p.get("name"): p for p in row.get("members") or [] if isinstance(p, dict)}
    told = set()
    for n, p in now.items():
        if p.get("kept"):
            continue
        why = f"it needs the password of {label}" if p.get("password") else \
            p.get("stuck") if n in (o.get("left") or []) and p.get("stuck") else \
            "Homebrew no longer offers it" if p.get("disabled") and not p.get("leftover") else None
        if why:
            out.append(("left", f"{n}: {why}"))
            told.add(n)
    out.extend(("left", f"{n}: {why}") for n, why in (o.get("not_removed") or {}).items() if n not in told)
    out.extend(("left", x) for x in o.get("not_fixed") or [])
    if not (up or gone or o.get("fixed")) and final.get("status") != "ok":
        out = [("left", str(final.get("cause") or final.get("summary") or "it did not work").rstrip("."))]
    return [(k, "T" + t[1:] if k == "left" and t.startswith("the ") else t) for k, t in out]


def record(it: dict, final: dict, waits: list | None = None) -> None:
    """Every finished run on a machine row, clicked or routine. The record is a convenience: when it
    cannot be written the run is what it is."""
    lines = lines_of(it, final, waits)
    mid = it.get("machine")
    if not lines or not isinstance(mid, str):
        return
    _write_lines(mid, lines)


def _write_lines(mid: str, lines: list) -> None:
    at = now_iso()

    def add(rec):
        old = changed(rec)
        if old and old[0]["at"] == at:                      # two runs inside one second stay two runs
            old = [dict(e, at=(_dt.datetime.fromisoformat(at) - _dt.timedelta(seconds=1)).isoformat()) if e["at"] == at else e for e in old]
        rec["changed"] = ([{"at": at, "kind": k, "text": t[:600]} for k, t in lines] + old)[:KEEP]
    try:
        rec = _remember(mid, add)
    except (OSError, ValueError):
        return
    _entry(mid, changed=changed(rec))


class Recorder:
    """An emitter that also writes the done event of one machine row into the record."""

    def __init__(self, em, it: dict):
        self.em, self.it = em, it

    def emit(self, *a, **kw):
        self.em.emit(*a, **kw)

    def done(self, status, **kw):
        try:
            record(self.it, dict(kw, status=status))
        finally:
            self.em.done(status, **kw)


# --------------------------------------------------------------------------- the answer
def set_answer(mid: str, on: bool) -> str:
    """Write the answer into machines.json, everything else in the file as it was -> one sentence."""
    path = Path(os.path.realpath(M.config_path()))          # a link stays a link
    machines, _err = M.load_config(path)
    m = next((x for x in machines if x["id"] == mid), None)
    if m is None:
        raise Refused(f"{mid or 'That machine'} is not in machines.json (any more). Check again first.")
    if on and m["apply"] is not True:
        raise Refused(f"Updates from Rivet are switched off for {m['label']} "
                      '(its entry in machines.json needs "apply": true).')
    with state_lock():
        try:
            raw, mode = json.loads(path.read_text()), path.stat().st_mode & 0o777
        except (OSError, ValueError) as exc:
            raise Refused(f"machines.json could not be read ({type(exc).__name__}); nothing was changed.") from exc
        entries = raw.get("machines") if isinstance(raw, dict) else raw
        e = next((e for e in entries if isinstance(e, dict) and str(e.get("host") or "").strip() == m["host"]
                  and M.slug(e.get("id") or m["host"]) == mid), None)
        if e is None:
            raise Refused(f"{m['label']} was not found in machines.json; nothing was changed.")
        e["routine"] = on
        try:
            write_json_atomic(path, raw)
            path.chmod(mode)
        except OSError as exc:
            raise Refused(f"machines.json could not be written ({exc.strerror or exc}); nothing was changed.") from exc
    _entry(mid, routine=answer(dict(m, routine=on)))
    return f"Rivet does the routine things on {m['label']} by itself." if on else f"Rivet keeps asking before it does anything on {m['label']}."


# --------------------------------------------------------------------------- may it run
def _jump(q: dict) -> bool:
    """A new major version of something installed on purpose: the exception that waits for a click."""
    return q.get("leaf") is True and q.get("severity") == "major"


def split(members: list) -> tuple[set, list[str]]:
    """A Homebrew row -> (the packages that are routine, one line for what waits for a click).

    `brew upgrade x265` also upgrades every outdated package that uses x265 (Homebrew's upgrade.rb), and
    it upgrades what a package needs. So what an exception uses, and what uses that, waits with it: else
    ffmpeg 7 -> 9 would go in without its click, or be left broken. When Homebrew did not say who uses
    what, no formula goes in beside an exception; apps and leftovers still do."""
    live = [q for q in members if isinstance(q, dict) and not q.get("disabled") and not q.get("leftover") and not q.get("kept")]
    formulae = {q["name"]: q for q in live if not q.get("cask")}
    jumps = [q for q in live if _jump(q)]
    waits = {q["name"] for q in jumps if not q.get("cask")}         # also one that is stuck: it must not slip in either
    if waits:
        if any(not isinstance(q.get("uses"), list) for q in formulae.values()):
            waits = set(formulae)
        else:
            grew = True
            while grew:
                more = {n for n, q in formulae.items() if n not in waits
                        and (waits & set(q["uses"]) or any(n in formulae[w]["uses"] for w in waits))}
                waits |= more
                grew = bool(more)
    waits |= {q["name"] for q in jumps}
    said = [f"{q['name']} {q.get('installed')} → {q.get('latest')}: a new major version, so it waits for your click"
            for q in jumps if not q.get("stuck")]
    along = [q["name"] for q in live if q["name"] in waits and q not in jumps and not q.get("stuck")]
    if along:
        said.append(f"{_named(along, {})}: {'waits' if len(along) == 1 else 'wait'} with "
                    f"{M.names([q['name'] for q in jumps if not q.get('cask')], 3)}, because Homebrew updates packages that use each other together")
    return {q["name"] for q in live if q["name"] not in waits and not q.get("stuck") and not q.get("password")}, said


def plan_routine(row: dict | None, m: dict) -> dict:
    """machines_apply.plan() of what is routine in this row, plus `only` (those packages; None = the whole row)
    and `waits` (what stays, in words), else Refused with the reason."""
    if not isinstance(row, dict) or row.get("status") != "ok":
        raise Refused("nothing is waiting")
    if MA.thing_of(row) != THING[m["kind"]] or row.get("machine") != m["id"] or row.get("host") != m["host"]:
        raise Refused("the list and machines.json do not agree")
    if row.get("action") != "update":
        raise Refused("its row has no Update button")
    if (row.get("risk"), row.get("confirm")) not in (("green", False), ("yellow", True)):
        raise Refused("its updates want a look first")
    if m["kind"] == "mac":
        only, waits = split(row.get("members") or [])
        return dict(MA.plan(row, only=only), only=only, waits=waits)        # without a password; refuses all that is never updated from here
    p = MA.plan(row)
    if row["risk"] != "green" or p["ask"]:                  # apt takes along what a package needs, and nothing here says what that is
        raise Refused("its updates want a look first")
    by = {q.get("name"): q for q in row["members"]}
    for n in p["names"]:
        if any(by[n].get(k) for k in ("core", "security", "password", "stuck")):
            raise Refused(f"{n} is not routine")
    return dict(p, only=None, waits=[])


def odd_time(rec: dict | None, now: float) -> bool:
    """No record that can be read, or a start that is no time or lies in the future (a clock that was wrong)."""
    if rec is None:
        return True
    return rec.get("started") is not None and not (_ts(rec["started"]) or now + 1e9) <= now + 60


def refusal(m: dict, state: dict, rec: dict | None, now: float) -> str | None:
    """Why the routine run does nothing on this machine now, from what is known on this PC (no ssh yet)."""
    if m.get("apply") is not True or m.get("routine") is not True:
        return "nobody said yes"
    if state.get("status") != "ok" or not isinstance(state.get("elsewhere"), dict):
        return "the last check did not end well"
    e = next((x for x in state["elsewhere"].get("machines") or [] if isinstance(x, dict) and x.get("id") == m["id"]), None)
    if e is None or e.get("status") != "ok" or e.get("host") != m["host"] or e.get("kind") != m["kind"]:
        return "it did not answer at the last check"
    if MM.memo(m["id"], now) or any(isinstance(i, dict) and i.get("machine") == m["id"] and (i.get("restarting") or i.get("login"))
                                    for i in state["elsewhere"].get("items") or []):
        return "it restarts for a macOS update, or waits at its login screen"
    age = now - (_ts(e.get("checked_at")) or 0)
    if not -60 <= age <= FRESH_S:
        return "the last check is too old"
    if m.get("hold_when_unwell") is True and MA.unwell(state):
        return "this PC reported a problem"
    if m.get("busy_file") is False:
        return '"busy_file" in machines.json is not a full path, so it cannot be looked at'
    if rec is None:
        return f"{PATH.name} cannot be read, so it is not known when the last run was"
    if rec.get("started") is not None:
        if odd_time(rec, now):
            return "it is not known when the last run was"
        if now - _ts(rec["started"]) < EVERY_S:
            return "it had its routine run less than 20 hours ago"
    return None


def on_mains(kind: str, lines: list) -> bool | None:
    """True on mains power, False on a battery, None when the machine did not say."""
    if kind == "mac":
        first = next((ln for ln in lines if ln.strip()), "")
        return True if "'AC Power'" in first else False if "Power'" in first else None
    if "supplies-read" not in [x.strip() for x in lines]:
        return None
    sup = [(x.split("|") + [""] * 5)[1:5] for x in lines if x.startswith("supply|")]
    mains = [on for typ, on, _st, _sc in sup if typ == "Mains"]
    if any(typ in ("Battery", "UPS") and st == "Discharging" and sc != "Device" for typ, _on, st, sc in sup):
        return False
    return False if mains and "1" not in mains else True


def look(ssh: str, m: dict) -> str | None:
    """Ask the machine itself, read-only -> why not now, or None."""
    sec = MA.ask(ssh, m, LOOK_SCRIPT, [m.get("busy_file") or ""], LOOK_TIMEOUT_S)
    if sec is None or "end" not in sec:
        return "it did not say whether it is busy"
    if "busy" in sec:
        return f"{m['busy_file']} is there: somebody is busy on it"
    if m["kind"] == "mac":
        if [x for x in sec.get("at-work") or [] if x.strip()]:
            return "it is installing an update of its own, or about to restart"
        who = next((x.strip() for x in sec.get("who") or [] if x.strip()), None)
        if who is None or who == "root":
            return "nobody is logged in there" if who else "it did not say whether somebody is logged in"
    mains = on_mains(m["kind"], sec.get("power") or [])
    return None if mains else "it runs on battery" if mains is False else "it did not say whether it is on mains power"


# --------------------------------------------------------------------------- the run
class Tap:
    """The events of one machine's run: passed on, and turned into `working` for the page."""

    def __init__(self, em, m: dict, p: dict):
        self.em, self.m, self.final = em, m, None
        self.names = p["names"] or list(p.get("remove") or {})
        self.seen: list = []
        self.text = f"Updating {M.plural(len(p['names']), 'package')}" if p["names"] else f"Removing {M.plural(len(self.names), 'leftover')}"
        self.at, self.shown = 0.0, None

    def show(self, force: bool = False) -> None:
        w = {"text": self.text, "done": max(0, len(self.seen) - 1) if self.seen else 0, "of": len(self.names)}
        if self.text.startswith(("Checking", "Restarting", "Linking", "Installing", "Putting")):
            w["done"] = w["of"]
        if w == self.shown or (not force and time.monotonic() - self.at < 1.0):
            return
        self.at, self.shown = time.monotonic(), w
        try:
            _remember(self.m["id"], lambda rec: rec.update(working=w))
        except (OSError, ValueError):
            pass
        _entry(self.m["id"], working=w)

    def emit(self, step, status, pct=None, msg="", log=None, **kw):
        self.em.emit(step, status, pct, msg, log, **dict(kw, machine=self.m["id"]))
        msg, line = str(msg or ""), str(log or "")
        if msg.endswith("…") and not line.startswith(msg[:40]):         # Rivet's own words, not a line of the tool
            what = re.sub(rf" (?:on|from) {re.escape(self.m['label'])}$", "", msg[:-1])
            hit = re.match(r"Removing (\S+)$", what)
            if hit and hit.group(1) in self.names and hit.group(1) not in self.seen:
                self.seen.append(hit.group(1))
            elif re.match(r"(Restarting|Linking|Installing|Putting) ", what):
                self.text = what
            elif re.match(r"(Checking|Reading) ", what):
                self.text = "Checking that things still work"
            return self.show(force=True)
        hit = re.match(r"(?:==> Upgrading|Setting up) (\S+)", line)
        name = MA._named(hit.group(1), self.names) if hit else None
        if name and name not in self.seen:
            self.seen.append(name)
            self.show()

    def done(self, status, **kw):
        self.final = dict(kw, status=status)
        self.em.done(status, **kw)


def _say(m: dict, why: str) -> None:
    log(f"routine: {m['label']}: {why}", quiet=True)


def one(em, m: dict, ssh: str) -> str | None:
    """The routine run of one machine, under the lock -> why nothing was run, or None."""
    try:
        state = json.loads(STATE_PATH.read_text())
    except (OSError, ValueError):
        state = {}
    state = state if isinstance(state, dict) else {}
    doc = load()
    rec = None if doc is None else doc.get(m["id"]) or {}
    why = refusal(m, state, rec, time.time())
    if why:
        if odd_time(rec, time.time()):                      # not this time, and from now on it is known again
            if rec is None:                                 # for every machine: none of them may run early
                write_json_atomic(PATH, {x["id"]: {"started": now_iso()} for x in M.load_config(M.config_path())[0]})
            else:
                _remember(m["id"], lambda r: r.update(started=now_iso()))
        return why
    row = next((i for i in state["elsewhere"].get("items") or [] if isinstance(i, dict)
                and i.get("id") == f"machine:{m['id']}:{THING[m['kind']]}"), None)
    try:
        p = plan_routine(row, m)
    except Refused as exc:
        return str(exc).rstrip(".")
    why = look(ssh, m)
    if why:
        return why
    now = next((x for x in M.load_config(M.config_path())[0] if x["id"] == m["id"]), None)
    if now != m:                                            # the answer, or anything else about it, changed meanwhile
        return "its entry in machines.json just changed"
    _remember(m["id"], lambda r: r.update(started=now_iso()))      # before anything is sent: a run that dies counts
    tap = Tap(em, m, p)
    tap.show(force=True)
    try:
        MA.run(tap, row, state, confirmed=False, only=p["only"])
        record(row, tap.final or {}, p["waits"])
        _say(m, str((tap.final or {}).get("summary")))
    except Refused as exc:                                  # nothing was sent
        return str(exc).rstrip(".")
    except Exception as exc:                                # noqa: BLE001 - the next check still shows the row as it is
        _write_lines(m["id"], [("left", f"The routine run stopped: {type(exc).__name__}: {exc}"[:300])])
        raise
    finally:
        try:
            _remember(m["id"], lambda r: r.pop("working", None))
        except (OSError, ValueError):
            pass
        _entry(m["id"], working=None)
    return None


def run(make_em, only: str | None = None) -> int:
    """`rivet-apply --routine [id]`. One `done` per machine it worked on; when it did nothing, a single
    done that says why. Exit 0 unless Rivet itself broke or `id` is not a machine: how an update went
    is on its row. `make_em(log=bool)`: the hourly "nothing to do" stays out of apply.log."""
    machines, _err = M.load_config(M.config_path())
    asked = [m for m in machines if only in (None, "", m["id"])]
    said, rc, ran = [], 0, 0
    if only and not asked:
        said, rc = [f"{only} is not in machines.json"], 2
    ssh = os.environ.get("RIVET_SSH_BIN") or shutil.which("ssh")
    em = None
    for m in asked:
        if m["apply"] is not True or m["routine"] is not True:      # not even looked at, let alone locked for
            if only:
                said.append(f"{m['label']}: nobody said yes to routine work there")
            continue
        if ran:
            time.sleep(run_lock.LET_GO_S)                   # a run started meanwhile goes first
        with run_lock.routine(m["label"]) as mine:
            if not ssh:
                why = "ssh is not installed on this PC"
            elif not mine:
                why = "another run is going on"
            else:
                em = em or make_em(log=True)
                try:
                    why = one(em, m, ssh)
                    ran += why is None
                except Exception as exc:  # noqa: BLE001 - one machine never stops the next
                    why, rc = f"{type(exc).__name__}: {exc}"[:200], 1
        if why:
            _say(m, why)
            said.append(f"{m['label']}: {why}")
    if not ran:
        msg = "No routine work was done" + (f" ({'; '.join(said)})" if said else "") + "."
        make_em(log=False).done("ok" if rc == 0 else "fail", reboot_required=False, kmod_verified=None, summary=msg,
                                cause=None if rc == 0 else msg, routine={"ran": 0, "why": said})
    return rc
