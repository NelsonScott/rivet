"""rivet-apply --other-update machine:<id>:<thing>: the Update button of an Other-machines row.

Added 2026-12-27 (b); see CONTRACT.md "Other machines", "Applying". OFF unless the machine's
entry in machines.json says `"apply": true`. Three things, and only these:

    brew        brew upgrade -- <formulae> / brew upgrade --cask -- <casks>: exactly the row's members
    tailscale   Tailscale update --yes (the standalone Mac app), started detached because the update
                cuts the very ssh link; then the version is polled in fresh ssh sessions
    apt         apt-get install --only-upgrade -y -- <names> as root (the last line of APT_SCRIPT),
                on a box that does not install them itself, and only when that box lets its user
                become root without a password

Rules of this file:
- Everything is rebuilt from state.json AND machines.json. The host is the config entry's; the
  only words of the other machine that travel back to it are package names, each matched against
  NAME_RE and passed as its own quoted argument to a constant script.
- Never macOS itself, Command Line Tools, a restart, a repair: plan() refuses them. Nothing here
  can restart or shut down another machine.
- The exit code does not decide. After brew / apt the machine is read again with the collector's
  own read-only script, and the answer is per package: what upgraded counts, what did not is named
  ("needs you at <label>"); the row is `failed` only when nothing upgraded. After Tailscale its
  version is polled.
- Every update is followed by a look at whether things still work (`after_check` on the row):
  Homebrew's services that ran before still run, nothing is missing, no broken links; Tailscale
  says Running; no unit failed that was not failing before and dpkg is consistent. Read-only
  commands. A problem is SAID (the row ends updated, yellow); nothing is rolled back, restarted
  or repaired, and a check that could not run is said as such, never counted as passed.
- Nothing escalates on THIS PC. The one escalation is on the other machine, inside APT_SCRIPT's
  text, and only when that machine lets its user do it without a password.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import time

import elsewhere as E
import elsewhere_apply as EA
import machines as M
from common import STATE_DIR, LineStream, now_iso
from common import run as sh_run
from elsewhere_apply import Refused

STEP = "other"
THINGS = ("brew", "tailscale", "apt")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+@/:-]{0,127}$")     # no leading dash, no shell character
BEGIN, NOSUDO = "begin", "nosudo"
TAILSCALE_BIN = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
BREW_TIMEOUT_S = float(os.environ.get("RIVET_BREW_TIMEOUT_S", "1800"))
APT_TIMEOUT_S = float(os.environ.get("RIVET_APT_TIMEOUT_S", "1200"))
TAILSCALE_TIMEOUT_S = float(os.environ.get("RIVET_TAILSCALE_TIMEOUT_S", "300"))
POLL_S = float(os.environ.get("RIVET_MACHINE_POLL_S", "5"))
START_TIMEOUT_S = 30
POLL_TIMEOUT_S = 20
CHECK_TIMEOUT_S = float(os.environ.get("RIVET_MACHINE_CHECK_S", "120"))     # the after-check, whole

# Constant text, no single quotes (each travels as ONE single-quoted argument); the package names
# arrive as "$@". The first line every script prints is the proof that it started at all.
BREW_SCRIPT = r"""
export LC_ALL=C HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_ANALYTICS=1 HOMEBREW_NO_ENV_HINTS=1 NONINTERACTIVE=1
printf "@@RIVET begin\n"
B=$(command -v brew 2>/dev/null)
for p in /opt/homebrew/bin/brew /usr/local/bin/brew; do
  if [ -z "$B" ] && [ -x "$p" ]; then B=$p; fi
done
if [ -z "$B" ]; then echo "Homebrew is not installed here."; exit 127; fi
kind=$1; shift
if [ "$kind" = cask ]; then "$B" upgrade --cask -- "$@" 2>&1 </dev/null; else "$B" upgrade -- "$@" 2>&1 </dev/null; fi
"""

# read-only: what Homebrew runs and whether anything is missing; `after` adds the link test of
# the formulae just upgraded ("$@"), one line "<name> <exit code>" each
BREW_CHECK_SCRIPT = r"""
export LC_ALL=C HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_ANALYTICS=1 HOMEBREW_NO_ENV_HINTS=1 NONINTERACTIVE=1
printf "@@RIVET begin\n"
B=$(command -v brew 2>/dev/null)
for p in /opt/homebrew/bin/brew /usr/local/bin/brew; do
  if [ -z "$B" ] && [ -x "$p" ]; then B=$p; fi
done
if [ -z "$B" ]; then exit 127; fi
when=$1; shift
printf "@@RIVET services\n"
"$B" services list --json 2>/dev/null </dev/null
printf "@@RIVET missing\n"
"$B" missing 2>/dev/null </dev/null
printf "@@RIVET missing-done\n"
if [ "$when" = after ]; then
  printf "@@RIVET linkage\n"
  for f in "$@"; do "$B" linkage --test -- "$f" >/dev/null 2>&1 </dev/null; echo "$f $?"; done
fi
printf "@@RIVET end\n"
"""

TAILSCALE_START_SCRIPT = r"""
printf "@@RIVET begin\n"
T=/Applications/Tailscale.app/Contents/MacOS/Tailscale
if [ ! -x "$T" ]; then echo "The standalone Tailscale app is not installed here."; exit 127; fi
L=${TMPDIR:-$HOME}/rivet-tailscale-update.log
nohup "$T" update --yes >"$L" 2>&1 </dev/null &
echo "Started. Its output goes to $L"
"""

TAILSCALE_POLL_SCRIPT = r"""
printf "@@RIVET begin\n"
T=/Applications/Tailscale.app/Contents/MacOS/Tailscale
printf "@@RIVET version\n"
"$T" version 2>/dev/null | head -n 1
printf "@@RIVET status\n"
"$T" status --json 2>/dev/null </dev/null
printf "@@RIVET log\n"
tail -n 6 "${TMPDIR:-$HOME}/rivet-tailscale-update.log" 2>/dev/null
printf "@@RIVET end\n"
"""

APT_SCRIPT = r"""
export LC_ALL=C
printf "@@RIVET begin\n"
if ! command -v apt-get >/dev/null 2>&1; then echo "apt-get is not installed here."; exit 127; fi
if ! sudo -n true 2>/dev/null; then printf "@@RIVET nosudo\n"; exit 77; fi
sudo -n env DEBIAN_FRONTEND=noninteractive apt-get install --only-upgrade -y -- "$@" 2>&1 </dev/null
"""

# read-only: the units that are failed right now
APT_CHECK_SCRIPT = r"""
export LC_ALL=C
printf "@@RIVET begin\n"
printf "@@RIVET failed\n"
systemctl --failed --no-legend --plain 2>/dev/null
printf "@@RIVET end\n"
"""
APT_SHOWN = APT_SCRIPT.strip().splitlines()[-1].split(' "$@"')[0]     # the install line, as the page shows it
SCRIPTS = {"brew": BREW_SCRIPT, "brew-check": BREW_CHECK_SCRIPT, "tailscale-start": TAILSCALE_START_SCRIPT,
           "tailscale-poll": TAILSCALE_POLL_SCRIPT, "apt": APT_SCRIPT, "apt-check": APT_CHECK_SCRIPT}


# --------------------------------------------------------------------------- what a row may run
def thing_of(it: dict) -> str:
    parts = str(it.get("id") or "").split(":", 2)
    return parts[2] if len(parts) == 3 and parts[0] == "machine" else ""


def _names(it: dict, members: list) -> list[str]:
    out = []
    for p in members:
        n = p.get("name") if isinstance(p, dict) else None
        if not isinstance(n, str) or not NAME_RE.match(n):
            raise Refused(f"refusing an odd package name: {n!r}")
        if n not in out:
            out.append(n)
    return out


def plan(it: dict) -> dict:
    """What Update would run for this row: {thing, runs, names, does, ask}. Refused for every row
    that is never updated from here, and for one Rivet cannot rebuild exactly."""
    name = it.get("name") or it.get("id")
    label = it.get("machine_label") or "that machine"
    thing = thing_of(it)
    if it.get("source") != "machine":
        raise Refused(f"{name} is not a row of another machine.")
    if thing.startswith("su-") or thing == "softwareupdate":
        raise Refused(f"{name}: Apple's updates are installed at {label}, never from Rivet.")
    if thing == "restart":
        raise Refused(f"Rivet never restarts another machine: restart {label} yourself.")
    if thing in ("self-update", "dpkg"):
        raise Refused(f"{name}: a repair on {label} is done at the machine, never from Rivet.")
    if thing not in THINGS:
        raise Refused(f"{name}: there is nothing here Rivet can update.")
    if it.get("status") != "ok":
        raise Refused(f"{name} on {label} has nothing to update (check again first).")
    if it.get("as_of"):
        raise Refused(f"{label} did not answer at the last check, so its list is old. Check again first.")
    if thing == "tailscale":
        if not E.vtuple(it.get("latest")) or not E.is_newer(it.get("installed"), it.get("latest")):
            raise Refused(f"{name} on {label}: no newer version in the list (check again first).")
        return {"thing": thing, "runs": [], "names": [], "does": [f"{TAILSCALE_BIN} update --yes"],
                "ask": it.get("via_tailscale") is not False or it.get("severity") == "major"}
    members = it.get("members")
    if not isinstance(members, list) or not members:
        raise Refused(f"{name} on {label} lists no packages (check again first).")
    try:
        count = int(it.get("count") or 0)
    except (TypeError, ValueError):
        count = 0
    if count > len(members):
        raise Refused(f"{name} on {label}: {count} packages are behind but the list holds {len(members)}. "
                      "Rivet only runs what it can show; use the command instead.")
    if thing == "brew":
        formulae = _names(it, [p for p in members if isinstance(p, dict) and not p.get("cask")])
        casks = _names(it, [p for p in members if not isinstance(p, dict) or p.get("cask")])
        does = ([f"brew upgrade -- {' '.join(formulae)}"] if formulae else []) + \
               ([f"brew upgrade --cask -- {' '.join(casks)}"] if casks else [])
        return {"thing": thing, "runs": [("formula", formulae), ("cask", casks)], "names": formulae + casks,
                "does": does, "ask": it.get("risk") != "green"}
    if it.get("self_handled"):
        raise Refused(f"{label} installs these itself at its next nightly run; Rivet leaves them to it.")
    names = _names(it, members)
    return {"thing": thing, "runs": [("apt", names)], "names": names,
            "does": [f"{APT_SHOWN} {' '.join(names)}"],
            "ask": any(isinstance(p, dict) and p.get("core") for p in members)}


def offer(rows: list, m: dict) -> None:
    """The collector's side (machines.check_one, only for a machine with "apply": true that
    answered): mark the rows Update may run. elsewhere.decide_action turns the mark into
    `action: "update"`; the commands shown come from the same plan() the run uses."""
    if m.get("apply") is not True:
        return
    for it in rows:
        for k in ("can_update", "ask", "does"):
            it.pop(k, None)
        try:
            p = plan(it)
        except Refused:
            continue
        if (p["thing"] == "apt") != (m.get("kind") == "debian"):
            continue
        it.update(can_update=True, ask=bool(p["ask"]), does=p["does"])


# --------------------------------------------------------------------------- may it run now
def held_sentence(label: str) -> str:
    return (f"Not now: this PC reported a problem, and {label} is set to be left alone "
            "until that is cleared")


def unwell(state: dict | None) -> str | None:
    """What says this PC is unwell: a check in health.json, or a last check that ended in an error.
    None = it looks fine. The page reads the same two facts (app.js ewHeld)."""
    try:
        checks = json.loads((STATE_DIR / "health.json").read_text()).get("checks") or []
    except Exception:  # noqa: BLE001 - no file, or one nobody can read: no problem reported
        checks = []
    if isinstance(checks, list) and checks:
        first = checks[0] if isinstance(checks[0], dict) else {}
        return str(first.get("title") or first.get("id") or "a health check")
    if isinstance(state, dict) and state.get("status") == "error":
        return "the last check failed"
    return None


def machine_for(it: dict) -> dict:
    """The row's machine as machines.json has it NOW, or Refused."""
    label = it.get("machine_label") or it.get("machine") or "That machine"
    machines, _err = M.load_config(M.config_path())
    m = next((x for x in machines if x["id"] == it.get("machine")), None)
    if m is None:
        raise Refused(f"{label} is not in machines.json (any more). Check again first.")
    if it.get("host") != m["host"]:
        raise Refused(f"{m['label']}: machines.json says {m['host']}, the list says {it.get('host')}. "
                      "Check again first.")
    if m.get("apply") is not True:
        raise Refused(f"Updates from Rivet are switched off for {m['label']} "
                      '(its entry in machines.json needs "apply": true).')
    return m


# --------------------------------------------------------------------------- ssh
def ssh_argv(ssh: str, host: str, script: str, args: list[str]) -> list[str]:
    """`sh -c '<script>' rivet <arg>...` in one ssh session; every argument quoted on its own."""
    return [ssh, *M.SSH_OPTS, "--", host,
            " ".join(["sh -c " + shlex.quote(script), "rivet", *(shlex.quote(a) for a in args)])]


def remote(em, ssh: str, host: str, script: str, args: list[str], timeout: float) -> dict:
    """Run one script on the other machine, its output streamed as progress lines.
    -> {rc, began, marks, lines, last}; `began` False = the script never started (ssh's own
    words are in `lines`, nothing was shown)."""
    res = {"rc": 1, "began": False, "marks": [], "lines": [], "last": ""}
    try:
        ls = LineStream(ssh_argv(ssh, host, script, args), timeout=timeout)
    except OSError as exc:
        res.update(rc=127, lines=[f"cannot run {ssh}: {exc}"])
        return res
    for raw in ls.lines():
        for chunk in re.split(r"[\r\n]", raw):
            line = chunk.strip()
            if not line:
                continue
            if line.startswith(M.MARK):
                mark = line[len(M.MARK):].strip()
                res["marks"].append(mark)
                res["began"] = res["began"] or mark == BEGIN
                continue
            res["lines"].append(line)
            if res["began"]:
                res["last"] = line
                em.emit(STEP, "progress", None, line[:200], line[:500])
    res["rc"] = 124 if ls.timed_out else (ls.returncode if ls.returncode is not None else 1)
    return res


def not_sent(res: dict, m: dict, timeout: float) -> str:
    status, why = M.classify(res["rc"], "\n".join(res["lines"]), {}, m["host"], timeout)
    if status == "unreachable":
        return f"could not reach {m['label']} over ssh ({why}); nothing was changed"
    return f"{m['label']} did not take the command ({str(why).rstrip('.')}); nothing was changed"


def reread(ssh: str, m: dict) -> tuple[str, dict, str | None]:
    """The collector's read-only script again -> (ok | unreachable | failed, sections, why)."""
    deadline = M.DEADLINE_S[m["kind"]]
    cp = sh_run(M.ssh_argv(ssh, m["host"], M.script_for(m["kind"])), timeout=int(deadline))
    sec = M.split_sections(cp.stdout or "")
    status, why = M.classify(cp.returncode, cp.stderr or "", sec, m["host"], deadline)
    return status, sec, why


def how_it_ended(tool: str, res: dict, cap: float, label: str) -> str:
    if res["rc"] == 0:
        return f"{tool} finished"
    if res["rc"] == 124:
        return f"{tool} did not finish within {EA._dur(cap)} and was cut off here (it may still be running on {label})"
    if not res["began"]:
        return f"the connection to {label} was lost before {tool} could be started again"
    return f"{tool} exited {res['rc']}" + (f" ({res['last'][:160]})" if res["last"] else "")


# --------------------------------------------------------------------------- does it still work
def ask(ssh: str, m: dict, script: str, args: list[str], timeout: float) -> dict | None:
    """A read-only script, quietly -> its sections, or None when it never started."""
    cp = sh_run(ssh_argv(ssh, m["host"], script, args), timeout=max(1, int(timeout)))
    sec = M.split_sections(cp.stdout or "")
    return sec if BEGIN in sec else None


def verdict(checked: list, problems: list, not_checked: list, notes: list | None = None) -> dict:
    """`after_check` on the row. `ok` is "no problem found", and only that: what could not be
    checked is listed in `not_checked`, never folded into `checked`."""
    return {"ok": not problems, "checked": checked, "problems": problems, "not_checked": not_checked,
            "notes": notes or [], "at": now_iso()}


def check_line(ac: dict) -> str:
    parts = []
    if ac["checked"]:
        parts.append("Checked: " + ", ".join(ac["checked"]) + ".")
    if ac["not_checked"]:
        parts.append("Not checked: " + "; ".join(ac["not_checked"]) + ".")
    parts.extend(n + "." for n in ac["notes"])
    return " ".join(parts)


def _services(sec: dict | None) -> dict | None:
    """`brew services list --json` -> {name: status}; None = no readable answer."""
    if sec is None or "services" not in sec:
        return None
    raw = "\n".join(sec["services"]).strip()
    try:
        doc = json.loads(raw[raw.index("["):])           # no output at all is no answer, not "none"
    except ValueError:
        return None
    return {str(x.get("name")): str(x.get("status") or "?") for x in doc if isinstance(x, dict)}


def _missing(sec: dict | None) -> list | None:
    if sec is None or "missing-done" not in sec:
        return None
    return [x.strip() for x in sec.get("missing") or [] if x.strip()]


def brew_before(ssh: str, m: dict) -> dict:
    sec = ask(ssh, m, BREW_CHECK_SCRIPT, ["before"], CHECK_TIMEOUT_S)
    return {"services": _services(sec), "missing": _missing(sec)}


def brew_after(ssh: str, m: dict, before: dict, formulae: list[str]) -> dict:
    sec = ask(ssh, m, BREW_CHECK_SCRIPT, ["after", *formulae], CHECK_TIMEOUT_S)
    checked, problems, skipped = [], [], []
    late = "took too long" if sec is not None else f"{m['label']} did not answer"
    was, now = before.get("services"), _services(sec)
    if was is None:
        skipped.append("services (they could not be read before the upgrade)")
    elif now is None:
        skipped.append(f"services ({late})")
    else:
        ran = sorted(n for n, s in was.items() if s == "started")
        down = [n for n in ran if now.get(n) != "started"]
        problems.extend(f"the Homebrew service {n} is not running any more (it says {now.get(n, 'gone')})" for n in down)
        if ran and not down:
            checked.append(f"{M.plural(len(ran), 'service')} still running")
        elif not ran:
            checked.append("no Homebrew service was running before")
    gone_before, gone = before.get("missing"), _missing(sec)
    if gone is None:
        skipped.append(f"missing dependencies ({late})")
    else:
        new = [x for x in gone if x not in (gone_before or [])]
        problems.extend(f"Homebrew now reports a missing dependency ({x[:120]})" for x in new)
        if not new:
            checked.append("nothing missing")
    if formulae:
        got = dict(x.rsplit(" ", 1) for x in (sec or {}).get("linkage") or [] if " " in x)
        broken = [f for f in formulae if got.get(f) not in (None, "0")]
        problems.extend(f"{f} has broken library links" for f in broken)
        todo = [f for f in formulae if f not in got]
        if todo:
            skipped.append(f"broken links of {M.names(todo)} ({late})" if got else f"broken links ({late})")
        elif not broken:
            checked.append("no broken links")
    return verdict(checked, problems, skipped)


def _failed_units(sec: dict | None) -> set | None:
    if sec is None or "end" not in sec:
        return None
    return {x.split()[0] for x in sec.get("failed") or [] if x.split()}


def apt_after(ssh: str, m: dict, before: set | None, sec: dict, rows: list) -> dict:
    checked, problems, skipped, notes = [], [], [], []
    broken = [x.strip() for x in sec.get("dpkg") or [] if x.strip()]
    if "dpkg" not in sec:
        skipped.append("the package database (the read was cut short)")
    elif broken:
        problems.append(f"dpkg reports half-installed packages ({' '.join(broken)[:140]})")
    else:
        checked.append("the package database is consistent")
    now = _failed_units(ask(ssh, m, APT_CHECK_SCRIPT, [], POLL_TIMEOUT_S))
    if before is None:
        skipped.append("failed units (they could not be read before the update)")
    elif now is None:
        skipped.append(f"failed units ({m['label']} did not answer)")
    else:
        new = sorted(now - before)
        problems.extend(f"the unit {u} failed after the update" for u in new)
        if not new:
            checked.append("no unit failed that was not failing before")
    if any(str(r.get("id", "")).endswith(":restart") for r in rows):
        notes.append(f"A restart is waiting on {m['label']}; Rivet does not restart another machine")
    return verdict(checked, problems, skipped, notes)


# --------------------------------------------------------------------------- endings
def _end(em, it: dict, row: dict, result: str, msg: str, **extra) -> int:
    ok = result == "updated"
    em.emit(STEP, "ok" if ok else "fail", 100, msg, None)
    EA.patch_state(row)
    em.done("ok" if ok else "fail", reboot_required=False, kmod_verified=None,
            summary=msg if ok else f"{msg}." if result == "partial" else f"{it['name']} on {it.get('machine_label')}: {msg}.",
            cause=None if ok else msg, other={"id": it["id"], "result": result, "item": row, **extra})
    return 0 if ok else 1


def _fail(em, it: dict, why: str, *, result: str = "failed", row: dict | None = None, **extra) -> int:
    row = dict(row if row is not None else it)
    row["last_run"] = {"at": now_iso(), "result": result, "note": why}
    return _end(em, it, row, result, why, **extra)


def _but(ac: dict | None) -> str:
    """", but <first problem>" for an update that went in and left something off."""
    if not ac or ac["ok"]:
        return ""
    more = len(ac["problems"]) - 1
    return f", but {ac['problems'][0]}" + (f" (and {more} more, in the details)" if more else "")


def _updated(em, it: dict, what: str, ac: dict, *, installed=None, summary: str | None = None) -> int:
    """`what`: "Updated 9 packages on MacBook" (no full stop). The line then says what was checked,
    or what is off; the row ends `updated` either way and carries the verdict."""
    msg = what + (_but(ac) + "." if not ac["ok"] else ".")
    tail = check_line(ac)
    msg += (" " + tail) if tail else ""
    row = EA.updated_row(it, installed, result="updated", note=msg if not ac["ok"] else None)
    for k in ("can_update", "ask", "does"):
        row.pop(k, None)
    row.update(command=None, after_check=ac)
    if summary:
        row.update(summary=summary, members=[], count=0, installed=None, latest=None)
    return _end(em, it, row, "updated", msg, after_check=ac)


def _fresh(it: dict, rows: list, m: dict) -> dict:
    """The row as the machine describes it now (with its Update button again), else the old one."""
    new = next((r for r in rows if r.get("id") == it["id"] and r.get("status") == "ok"), None)
    if new is None:
        return dict(it)
    offer([new], m)
    return E.decide_action(new)


# --------------------------------------------------------------------------- Homebrew, apt
UPGRADING = re.compile(r"^==> (?:Upgrading|Fetching|Installing|Pouring|Downloading)\s+(\S+)")
TROUBLE = re.compile(r"^(?:Error|E|dpkg|fatal): |Operation not permitted|a password is required", re.I)


def reasons(lines: list, names: list[str]) -> dict:
    """{package: what the tool said about it}: the first line of trouble after its "==> Upgrading
    <name>", or one that names it. Only for the sentence; the re-read decides what failed."""
    out, cur = {}, None
    for ln in lines:
        m = UPGRADING.match(ln)
        if m:
            cur = next((n for n in names if m.group(1).split("/")[-1].startswith(n.split("/")[-1])), None)
            continue
        if not TROUBLE.search(ln):
            continue
        who = next((n for n in names if re.search(rf"(?<![\w@.+-]){re.escape(n)}(?![\w@+-])", ln)), cur)
        if who and who not in out:
            out[who] = re.sub(r"^(Error|E): ", "", ln)[:110]
    return out


def run_packages(em, it: dict, m: dict, p: dict, ssh: str) -> int:
    brew = p["thing"] == "brew"
    tool, script, cap = ("brew", BREW_SCRIPT, BREW_TIMEOUT_S) if brew else ("apt-get", APT_SCRIPT, APT_TIMEOUT_S)
    label, names, n = m["label"], p["names"], len(p["names"])
    what = M.plural(n, "Homebrew package" if brew else "package")
    em.emit(STEP, "start", 0, f"Updating {what} on {label}…", "\n".join(f"{m['host']} $ {d}" for d in p["does"]))
    em.emit(STEP, "progress", 2, f"Noting what runs on {label} now, to compare afterwards…", None)
    before = brew_before(ssh, m) if brew else _failed_units(ask(ssh, m, APT_CHECK_SCRIPT, [], POLL_TIMEOUT_S))
    res, sent, said = None, False, []
    for kind, group in p["runs"]:
        if not group:
            continue
        res = remote(em, ssh, m["host"], script, ([kind] if brew else []) + group, cap)
        if not res["began"]:
            if not sent:
                return _fail(em, it, not_sent(res, m, cap))
            break
        sent = True
        said.extend(res["lines"])
        if NOSUDO in res["marks"]:
            return _fail(em, it, f"{label} asks for a password before it lets its user install packages, so Rivet "
                         f"cannot do this from here. Nothing was installed. Run it at the machine, as root: "
                         f"apt-get install --only-upgrade {' '.join(names[:3])}{' …' if n > 3 else ''}",
                         result="needs_you")
    ended = how_it_ended(tool, res, cap, label)
    em.emit(STEP, "progress", 90, f"Reading {label} again to see what it says now…", None)
    status, sec, why = reread(ssh, m)
    rows, left = [], None
    if status == "ok" and brew and "brew-outdated" in sec:
        info = dict(line.split(" ", 1) for line in (sec.get("brew") or []) if " " in line)
        rows = M.rows_brew(E, m, info, sec, time.time()) if info.get("bin") else []
        if not any(r.get("status") != "ok" for r in rows):
            behind = {q["name"] for r in rows for q in r.get("members") or []}
            left = [x for x in names if x in behind]
    elif status == "ok" and not brew and sec.get("apt") is not None and "noapt" not in [x.strip() for x in sec["apt"]]:
        rows, _info = M.rows_debian(E, m, sec, now=time.time())
        behind = {q["name"] for q in M.parse_apt(sec["apt"])}
        left = [x for x in names if x in behind]
    if left is None:
        return _fail(em, it, f"{ended}, but {label} did not give its list afterwards"
                     + (f" ({why})" if why else "") + ", so Rivet could not confirm what was updated. Check again")
    done = [x for x in names if x not in left]
    if not done:
        said_why = reasons(said, names)
        first = next(iter(said_why.values()), None)
        return _fail(em, it, f"nothing was updated on {label}: {ended}" + (f". {first}" if first and first not in ended else ""),
                     row=_fresh(it, rows, m), left=left)
    em.emit(STEP, "progress", 95, f"Checking that things still work on {label}…", None)
    if brew:
        casks = set(p["runs"][1][1])
        ac = brew_after(ssh, m, before, [x for x in done if x not in casks])
    else:
        ac = apt_after(ssh, m, before, sec, rows)
    if not left:
        return _updated(em, it, f"Updated {M.plural(n, 'package')} on {label}", ac,
                        summary=f"{M.plural(n, 'package')} updated")
    # some went in, some did not: each one named, with what the tool said about it
    said_why = reasons(said, left)
    named = ", ".join(x + (f" ({said_why[x]})" if x in said_why else "") for x in left[:6]) \
        + (f" and {len(left) - 6} more" if len(left) > 6 else "")
    note = (f"Updated {len(done)} of {M.plural(n, 'package')} on {label}{_but(ac)}. "
            f"Not updated, needs you at {label}: {named}. {check_line(ac)}").strip()
    row = _fresh(it, rows, m)
    row["after_check"] = ac
    return _fail(em, it, note.rstrip("."), result="partial", row=row, left=left, updated=done, after_check=ac)


# --------------------------------------------------------------------------- Tailscale
def poll_tailscale(ssh: str, m: dict) -> tuple[str, str | None, str | None, list, str | None]:
    """One fresh ssh session -> (ok | unreachable | failed, version, BackendState, last log lines, why)."""
    cp = sh_run(ssh_argv(ssh, m["host"], TAILSCALE_POLL_SCRIPT, []), timeout=POLL_TIMEOUT_S)
    sec = M.split_sections(cp.stdout or "")
    if "version" in sec:
        v = next((x.strip() for x in sec["version"] if x.strip()), None)
        raw = "\n".join(sec.get("status") or []).strip()
        try:
            backend = str(json.loads(raw[raw.index("{"):]).get("BackendState") or "") or None
        except ValueError:
            backend = None
        return "ok", v, backend, [x for x in sec.get("log") or [] if x.strip()], None
    status, why = M.classify(cp.returncode, cp.stderr or "", {}, m["host"], POLL_TIMEOUT_S)
    return status, None, None, [], why


def run_tailscale(em, it: dict, m: dict, p: dict, ssh: str, sleep=time.sleep) -> int:
    label, target, cap = m["label"], str(it.get("latest")), TAILSCALE_TIMEOUT_S
    em.emit(STEP, "start", 0, f"Starting the Tailscale update on {label}…",
            f"{m['host']} $ nohup {p['does'][0]} &")
    res = remote(em, ssh, m["host"], TAILSCALE_START_SCRIPT, [], START_TIMEOUT_S)
    if not res["began"]:
        return _fail(em, it, not_sent(res, m, START_TIMEOUT_S))
    if res["rc"] not in (0, 255):           # 255 = the link went down under us: the update is at work
        return _fail(em, it, f"the update could not be started on {label}"
                     + (f": {res['last'][:160]}" if res["last"] else f" (exit {res['rc']})"))
    em.emit(STEP, "progress", 10, f"Tailscale is updating itself on {label}. The connection may drop for a moment; "
            f"Rivet asks for its version every {POLL_S:g} s (up to {EA._dur(cap)})…", None)
    t0 = time.monotonic()
    said, gone, reachable, version, backend, tail = None, False, True, it.get("installed"), None, []
    new = False
    while True:
        sleep(POLL_S)
        status, v, state, log, why = poll_tailscale(ssh, m)
        if status == "ok":
            reachable, version, backend, tail = True, v or version, state, log or tail
            new = bool(v and E.vtuple(v) and not E.is_newer(v, target))
            if new and state == "Running":
                break
            msg = (f"{label} answers on {v}; Tailscale says {state or 'nothing yet'}, not Running. Waiting…" if new
                   else f"{label} answers; Tailscale still reports {v}. Waiting…" if v
                   else f"{label} answers; Tailscale is being replaced. Waiting…")
        else:
            reachable, gone = False, True
            msg = (f"{label} is unreachable while Tailscale restarts. This is expected; Rivet keeps trying "
                   f"(up to {EA._dur(cap)})…")
        if msg != said:
            em.emit(STEP, "progress", None, msg, f"({why})" if why else None)
            said = msg
        if time.monotonic() - t0 >= cap:
            break
    if not reachable:
        return _fail(em, it, f"{label} has not answered since the Tailscale update started ({EA._dur(cap)} ago). "
                     "It is out of reach: needs you at the Mac", out_of_reach=True)
    if not new:
        for line in tail:
            em.emit(STEP, "progress", None, line[:200], line[:500])
        return _fail(em, it, f"Tailscale on {label} still reports {version}, wanted {target}, "
                     f"{EA._dur(cap)} after the update started" + (f" (its log ends: {tail[-1][:140]})" if tail else ""))
    answers = f"{label} answers on {m['host']}" + (" again" if gone else "")
    if backend == "Running":
        ac = verdict([f"version {version}", "Tailscale says Running", answers], [], [])
    elif backend:
        ac = verdict([f"version {version}", answers],
                     [f"Tailscale says {backend}, not Running, {EA._dur(cap)} after the update"], [])
    else:
        ac = verdict([f"version {version}", answers], [], ["whether Tailscale is running (it gave no status)"])
    return _updated(em, it, f"Tailscale on {label} is now {version}", ac, installed=version)


# --------------------------------------------------------------------------- the entry point
def run(em, it: dict, state: dict | None, *, confirmed: bool = False, sleep=time.sleep) -> int:
    """One machine row. Raises Refused (elsewhere_apply.run turns it into `refused`, exit 2) before
    anything is sent; after that every ending is a done event with the row as it is now."""
    name, label = it.get("name") or it.get("id"), it.get("machine_label") or "that machine"
    p = plan(it)
    m = machine_for(it)
    if (p["thing"] == "apt") != (m["kind"] == "debian"):
        raise Refused(f"{name}: {m['label']} is a {m['kind']} machine in machines.json. Check again first.")
    if it.get("action") != "update":
        raise Refused(f"{name} on {label} has no Update button (check again first).")
    if m.get("hold_when_unwell") is True and unwell(state):
        raise Refused(held_sentence(m["label"]) + ".")
    if p["ask"] and not confirmed:
        raise Refused(f"{name} on {m['label']} is updated only after you confirm it in its row.")
    ssh = os.environ.get("RIVET_SSH_BIN") or shutil.which("ssh")
    if not ssh:
        raise Refused("ssh is not installed on this PC.")
    if p["thing"] == "tailscale":
        return run_tailscale(em, it, m, p, ssh, sleep)
    return run_packages(em, it, m, p, ssh)
