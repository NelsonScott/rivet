"""rivet-apply --other-update machine:<id>:<thing>: the Update button of an Other-machines row.

Added 2026-12-27 (b); see CONTRACT.md "Other machines", "Applying". OFF unless the machine's
entry in machines.json says `"apply": true`. Two things, and only these:

    brew        brew upgrade -- <formulae> / brew upgrade --cask -- <casks>: exactly the row's members
    apt         apt-get install --only-upgrade -y -- <names> as root (the last line of APT_SCRIPT),
                on a box that does not install them itself, and only when that box lets its user
                become root without a password

Rules of this file:
- Everything is rebuilt from state.json AND machines.json. The host is the config entry's; the
  only words of the other machine that travel back to it are package names, each matched against
  NAME_RE and passed as its own quoted argument to a constant script.
- Never macOS itself, a restart, a repair: plan() refuses them. Nothing here can restart or shut
  down another machine. Apple's updates that need no restart (2026-12-27 k) are machines_apple.
- Never an update of Tailscale (2026-12-27 c): the Mac app has no update command (`Tailscale update`
  answers "not supported on this platform" and exits 0). The one thing its row can run is the
  switch in machines_tailscale (2026-12-27 f): one constant `defaults write`, as the user, that
  makes the app update itself. Its action is `turn_on`, never `update`.
- The exit code does not decide. After brew / apt the machine is read again with the collector's
  own read-only script, and the answer is per package: what upgraded counts, what did not is named
  ("needs you at <label>"); the row is `failed` only when nothing upgraded.
- Every update is followed by a look at whether things still work (`after_check` on the row):
  Homebrew's services that ran before still run, nothing is missing, no broken links; no unit failed that was not failing before and dpkg is consistent. Read-only
  commands. A problem is SAID (the row ends updated, yellow); nothing is rolled back. For Homebrew the
  steps of machines_fix that need no password and no root run at once (restart a service that ran
  before, link, install what is missing; 2026-12-27 s) and the machine is looked at again; and a check that could not run is said as such, never counted as passed.
- Nothing escalates on THIS PC. The one escalation is on the other machine, inside APT_SCRIPT's
  text, and only when that machine lets its user do it without a password.
- A machine that cannot be reached YET is waited for, about a minute, before the first thing of a
  run (2026-12-30, `wait_for_link`): a system update on this PC can restart what the other machine
  is reached over, and its row starts right after. Only "ssh could not connect" is waited for, and
  the one thing sent meanwhile is a printf. The wait never ends a run: the run's own first step
  says what it always said.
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
import machines_apple as MAP
import machines_macos as MM
import machines_left as ML
import machines_password as MP
import machines_remove as MR
import machines_tailscale as MT
from common import STATE_DIR, LineStream, now_iso
from common import run as sh_run
from elsewhere_apply import Refused

STEP = "other"
THINGS = ("brew", "apt")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+@/:-]{0,127}$")     # no leading dash, no shell character
BEGIN, NOSUDO = "begin", "nosudo"
BREW_TIMEOUT_S = float(os.environ.get("RIVET_BREW_TIMEOUT_S", "1800"))
APT_TIMEOUT_S = float(os.environ.get("RIVET_APT_TIMEOUT_S", "1200"))
POLL_TIMEOUT_S = 20
CHECK_TIMEOUT_S = float(os.environ.get("RIVET_MACHINE_CHECK_S", "120"))     # the after-check, whole
LINK_WAIT_S = float(os.environ.get("RIVET_MACHINE_LINK_S", "60"))           # a link that is not back yet: how long
LINK_STEPS_S = (3, 6, 12)                                                   # between tries; then every 12 s
# ssh never got as far as the other machine. NOT in here, on purpose: a refused key, an unknown host
# key, a connection that was open and then dropped. Those do not get better by waiting.
NOT_YET_RE = re.compile(r"timed out|no route to host|network is unreachable|could not resolve hostname|"
                        r"name or service not known|temporary failure in name resolution|connection refused|"
                        r"host is down", re.I)

# Constant text, no single quotes (each travels as ONE single-quoted argument); the package names
# arrive as "$@". The first line every script prints is the proof that it started at all.
BREW_SCRIPT = r"""
export LC_ALL=C HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_ANALYTICS=1 HOMEBREW_NO_ENV_HINTS=1 NONINTERACTIVE=1 HOMEBREW_NO_AUTOREMOVE=1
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

# read-only: does it answer at all (2026-12-30, wait_for_link)
REACH_SCRIPT = r"""
printf "@@RIVET begin\n"
"""
SCRIPTS = {"brew": BREW_SCRIPT, "brew-check": BREW_CHECK_SCRIPT, "apt": APT_SCRIPT, "apt-check": APT_CHECK_SCRIPT,
           "tailscale-auto": MT.AUTO_ON_SCRIPT, "reach": REACH_SCRIPT}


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


def plan(it: dict, *, password: bool = False, only: set | None = None) -> dict:
    """What Update would run for this row: {thing, runs, names, does, ask}, and for Homebrew
    `remove` ({leftover: its version}, 2026-12-27 g). Refused for every row
    that is never updated from here, and for one Rivet cannot rebuild exactly. `password`
    (2026-12-27 h): the machine's password is at hand, so the packages that need it are in. `only`
    (2026-12-27 s, Homebrew): the packages machines_routine found routine; the rest of the row is left as it is."""
    name = it.get("name") or it.get("id")
    label = it.get("machine_label") or "that machine"
    thing = thing_of(it)
    if it.get("source") != "machine":
        raise Refused(f"{name} is not a row of another machine.")
    if MAP.is_apple(thing):                 # 2026-12-27 k
        return MAP.plan(it, password=password)
    if thing == "softwareupdate":
        raise Refused(f"{name}: Apple's updates are installed at {label}, never from Rivet.")
    if thing == "restart":
        raise Refused(f"Rivet does not restart {label}: restart it yourself.")
    if thing in ("self-update", "dpkg"):
        raise Refused(f"{name}: a repair on {label} is done at the machine, never from Rivet.")
    if thing == "tailscale" and not MT.can_turn_on(it):
        raise Refused(f"{name}: the Mac app has no update command; it updates from its own menu at {label}.")
    if thing not in (*THINGS, "tailscale"):
        raise Refused(f"{name}: there is nothing here Rivet can update.")
    if it.get("status") != "ok":
        raise Refused(f"{name} on {label} has nothing to update (check again first).")
    if it.get("as_of"):
        raise Refused(f"{label} did not answer at the last check, so its list is old. Check again first.")
    if thing == "tailscale":                # 2026-12-27 f: no packages, one constant line, one click
        return {"thing": thing, "runs": [], "names": [], "does": [MT.WRITE], "ask": False}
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
    # 2026-12-27 e: what Rivet already failed to update at this version is not tried again
    members = [p for p in members if not (isinstance(p, dict) and p.get("stuck"))]
    if thing == "brew":             # 2026-12-27 g: what Homebrew no longer offers is not updated either
        dead = [p for p in members if isinstance(p, dict) and (p.get("disabled") or p.get("leftover"))]
        members = [p for p in members if p not in dead]
        import machines_keep                # 2026-12-27 s: what its owner keeps is not cleaned up either
        gone = [p for p in dead if p.get("leftover") is True and not p.get("cask") and not p.get("kept")
                and not machines_keep.is_kept(it.get("machine"), p)]
        if dead and not members and not gone:
            raise Refused(f"{name} on {label}: Homebrew no longer offers what is left, so there is nothing to update.")
    else:
        gone = []
    if not members and not gone:
        here = any(ML.at_machine(p.get("stuck"), thing) for p in it["members"] if isinstance(p, dict))
        raise Refused(f"{name} on {label}: what is left could not be updated from here"
                      + (f"; it needs you at {label}." if here else "."))
    if not password:
        members = [p for p in members if not (isinstance(p, dict) and p.get("password"))]
        if not members and not gone:
            raise Refused(f"{name} on {label}: what is left needs the password of {label}; "
                          "press Update in Rivet's window, which asks for it.")
    if thing == "brew":
        if only is not None:
            members = [p for p in members if isinstance(p, dict) and p.get("name") in only]
            if not members and not gone:
                raise Refused(f"{name} on {label}: nothing in it is routine.")
        formulae = _names(it, [p for p in members if isinstance(p, dict) and not p.get("cask")])
        casks = _names(it, [p for p in members if not isinstance(p, dict) or p.get("cask")])
        does = ([f"brew upgrade -- {' '.join(formulae)}"] if formulae else []) + \
               ([f"brew upgrade --cask -- {' '.join(casks)}"] if casks else []) + \
               [MR.shown("formula", n) for n in _names(it, gone)]
        return {"thing": thing, "runs": [("formula", formulae), ("cask", casks)], "names": formulae + casks,
                "remove": {p["name"]: p.get("latest") for p in gone}, "does": does, "ask": it.get("risk") != "green" if only is None else it.get("risk") not in ("green", "yellow")}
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
        for k in ("can_update", "ask", "does", "button", "password"):
            it.pop(k, None)
        if m.get("kind") == "mac" and thing_of(it) == "brew":
            MR.offer(it)
        try:
            p = plan(it, password=True)
        except Refused:
            MM.not_offered(it)
            continue
        if (p["thing"] == "apt") != (m.get("kind") == "debian"):
            continue
        it.update(can_update=True, ask=bool(p["ask"]), does=p["does"])
        if p["thing"] == "tailscale":
            MT.offered(it)
            continue                    # never asks for a password: it writes one setting as the user
        if p["thing"] in ("apple", "macos"):
            (MAP if p["thing"] == "apple" else MM).offered(it)
            continue
        asks = [q["name"] for q in it["members"] if q.get("password") and q["name"] in p["names"]]
        if asks:                    # 2026-12-27 h: the app asks for the password before it runs this row
            it["password"] = {"names": asks, "only": len(asks) == len(p["names"]) and not p.get("remove")}
        if not p["names"]:
            it["button"] = "Clean up"       # 2026-12-27 g: only leftovers to remove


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


def check_password(ssh: str, host: str) -> tuple[str, str]:
    """2026-12-27 h: the held password, tried once on that machine -> machines_password.check()."""
    return (MP.OK, "") if MP.checked(host) else MP.check(ssh_argv(ssh, host, MP.CHECK_SCRIPT, []), host)


def remote(em, ssh: str, host: str, script: str, args: list[str], timeout: float, *, plain: bool = False) -> dict:
    """Run one script on the other machine, its output streamed as progress lines.
    -> {rc, began, marks, lines, last}, plus `password` when it was not right (then rc is 77); `began` False = the script never started (ssh's own
    words are in `lines`, nothing was shown). When rivet-apply holds the machine's password
    (2026-12-27 h) the script gets it, checked first; `plain` = this step does not need it."""
    res = {"rc": 1, "began": False, "marks": [], "lines": [], "last": ""}
    secret = None
    if MP.held() and not plain:
        ok, said = check_password(ssh, host)
        if ok != MP.OK:
            res.update(rc=77, lines=[{MP.WRONG: "wrong password", MP.DENIED: "this user may not do that there"}
                                     .get(ok, said or "the password could not be checked")], password=ok)
            return res
        script, secret = MP.wrap(script), MP.line()
    try:
        ls = LineStream(ssh_argv(ssh, host, script, args), timeout=timeout, stdin_text=secret)
    except OSError as exc:
        res.update(rc=127, lines=[f"cannot run {ssh}: {exc}"])
        return res
    for raw in ls.lines():
        for chunk in re.split(r"[\r\n]", MP.scrub(raw)):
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
    if res["rc"] == 255:
        return f"the connection to {label} was lost while {tool} ran (it may still be running there)"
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


def _users(sec: dict | None) -> dict:
    """The same list -> {name: the user it runs as}; {} = no readable answer."""
    raw = "\n".join((sec or {}).get("services") or [])
    try:
        return {str(x.get("name")): x.get("user") for x in json.loads(raw[raw.index("["):]) if isinstance(x, dict)}
    except ValueError:
        return {}


def _missing(sec: dict | None) -> list | None:
    if sec is None or "missing-done" not in sec:
        return None
    return [x.strip() for x in sec.get("missing") or [] if x.strip()]


def brew_before(ssh: str, m: dict) -> dict:
    sec = ask(ssh, m, BREW_CHECK_SCRIPT, ["before"], CHECK_TIMEOUT_S)
    return {"services": _services(sec), "users": _users(sec), "missing": _missing(sec)}


def brew_after(ssh: str, m: dict, before: dict, formulae: list[str], said: list | None = None) -> dict:
    """`said`: what brew printed during the upgrade (for the packages it installed but could not link)."""
    import machines_fix
    sec = ask(ssh, m, BREW_CHECK_SCRIPT, ["after", *formulae], CHECK_TIMEOUT_S)
    checked, problems, skipped, notes = [], [], [], []
    fix: dict = {"ran": [], "missing": before.get("missing") or []}      # by kind, for Fix it (machines_fix.py, 2026-12-27 i)
    late = "took too long" if sec is not None else f"{m['label']} did not answer"
    was, now = before.get("services"), _services(sec)
    if was is None:
        skipped.append("services (they could not be read before the upgrade)")
    elif now is None:
        skipped.append(f"services ({late})")
    else:
        ran = sorted(n for n, s in was.items() if s == "started")
        down = [n for n in ran if now.get(n) != "started"]
        off, users = [n for n in ran if n in down or n in formulae], _users(sec)
        root = [n for n in off if "root" in (users.get(n), (before.get("users") or {}).get(n))]
        fix.update(ran=ran, old=[n for n in ran if n in formulae], restart=[n for n in off if n not in root], by_hand=root, since=now_iso())
        there = {n: f"; it runs as root there, so it needs you at {m['label']}" for n in root}
        problems.extend(f"the Homebrew service {n} is not running any more (it says {now.get(n, 'gone')})" + there.get(n, "") for n in down)
        if ran and not down:
            checked.append(f"{M.plural(len(ran), 'service')} still running")
        elif not ran:
            checked.append("no Homebrew service was running before")
        # seen on the first real run (2026-12-27): brew does not restart a service it upgrades, so
        # it goes on running the old version (from a folder brew has since removed). Said, not done.
        notes.extend(f"{n} still runs the version from before the upgrade until it is restarted "
                     f"(brew services restart {n})" + there.get(n, "") for n in ran if n in formulae and n not in down)
    gone_before, gone = before.get("missing"), _missing(sec)
    if gone is None:
        skipped.append(f"missing dependencies ({late})")
    else:
        new = [x for x in gone if x not in (gone_before or [])]
        problems.extend(f"Homebrew now reports a missing dependency ({x[:120]})" for x in new)
        fix["install"] = machines_fix.deps_of(new)
        if not new:
            checked.append("nothing missing")
    if formulae:
        got = dict(x.rsplit(" ", 1) for x in (sec or {}).get("linkage") or [] if " " in x)
        broken = [f for f in formulae if got.get(f) not in (None, "0")]
        problems.extend(f"{f} has broken library links" for f in broken)
        fix["linkage"] = broken
        todo = [f for f in formulae if f not in got]
        if todo:
            skipped.append(f"broken links of {M.names(todo)} ({late})" if got else f"broken links ({late})")
        elif not broken:
            checked.append("no broken links")
    # also from the first real run: a file that is not Homebrew's sits where the new version's
    # command should go, so brew installs it and leaves it unlinked: the old command keeps running
    fix["link"] = list(unlinked(said or [], formulae))
    for f, target in unlinked(said or [], formulae).items():
        problems.append(f"{f} was installed but is not in use: " + (f"{target} is in the way and is not Homebrew's"
                        if target else "Homebrew could not link it") + f" (brew link --overwrite {f})")
    ac = verdict(checked, problems, skipped, notes)
    if any(fix.get(k) for k in (*machines_fix.KINDS, "by_hand")):
        ac["fix"] = {k: v for k, v in fix.items() if v or k in ("ran", "missing")}
    return ac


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
    import machines_fix
    if not row.get("after_check") and machines_fix.is_open(it):
        row["after_check"] = it["after_check"]
    machines_fix.mark(row)                      # may Fix it be offered (2026-12-27 i)
    em.emit(STEP, "ok" if ok else "fail", 100, msg, None)
    EA.patch_state(row)
    em.done("ok" if ok else "fail", reboot_required=False, kmod_verified=None,
            summary=msg if ok else f"{msg}." if result == "partial"
            else f"{it['name']} on {it.get('machine_label')}: {msg.rstrip('.')}.",
            cause=None if ok else msg, other={"id": it["id"], "result": result, "item": row, **extra})
    return 0 if ok else 1


def _fail(em, it: dict, why: str, *, result: str = "failed", row: dict | None = None, **extra) -> int:
    row = dict(row if row is not None else it)
    row["last_run"] = {"at": now_iso(), "result": result, "note": why}
    # h: the app offers it again, with the password; g: and for which package
    row["last_run"].update({k: extra[k] for k in ("needs_password", "package") if extra.get(k)})
    return _end(em, it, row, result, why, **extra)


def then(fixed: list) -> str:
    """", then restarted postgresql@17 and linked gh" (2026-12-27 s)."""
    return ", then " + ", ".join(fixed[:-1]) + (" and " if len(fixed) > 1 else "") + fixed[-1] if fixed else ""


def _but(ac: dict | None) -> str:
    """", but <first problem>" for an update that went in and left something off."""
    if not ac or ac["ok"]:
        return ""
    more = len(ac["problems"]) - 1
    return f", but {ac['problems'][0]}" + (f" (and {more} more, in the details)" if more else "")


def _updated(em, it: dict, what: str, ac: dict, *, installed=None, summary: str | None = None,
             still: dict | None = None, **facts) -> int:
    """`what`: "Updated 9 packages on MacBook" (no full stop). The line then says what was checked,
    or what is off; the row ends `updated` either way and carries the verdict. `still`: the row as
    the machine describes it now, when packages Rivet did not try (stuck ones) are still behind:
    the run is `updated`, the row stays in the list with them. The row's note is the first sentence."""
    msg = note = what + (_but(ac) + "." if not ac["ok"] else ".")
    tail = check_line(ac)
    msg += (" " + tail) if tail else ""
    if still is not None:
        row = dict(still, after_check=ac,
                   last_run={"at": now_iso(), "result": "updated", "note": note})
        return _end(em, it, row, "updated", msg, after_check=ac, **facts)
    row = EA.updated_row(it, installed, result="updated", note=note)
    for k in ("can_update", "ask", "does", "button", "badge", "password"):
        row.pop(k, None)
    row.update(command=None, after_check=ac)
    if summary:
        row.update(summary=summary, members=[p for p in it.get("members") or [] if p.get("kept")], count=0, installed=None, latest=None)
    return _end(em, it, row, "updated", msg, after_check=ac, **facts)


def _fresh(it: dict, rows: list, m: dict) -> dict:
    """The row as the machine describes it now (with its Update button again), else the old one."""
    new = next((r for r in rows if r.get("id") == it["id"] and r.get("status") == "ok"), None)
    if new is None:
        return dict(it)
    offer([new], m)
    import machines_words                   # 2026-12-27 r: the same short sentence the collector writes
    machines_words.finish(m, [new])
    return E.decide_action(new)


# --------------------------------------------------------------------------- Homebrew, apt
UPGRADING = re.compile(r"^==> (?:Upgrading|Fetching|Installing|Pouring|Downloading)\s+(\S+)")
TROUBLE = re.compile(r"^(?:Error|E|dpkg|fatal): |Operation not permitted|a password is required", re.I)


NOT_LINKED = "The `brew link` step did not complete successfully"


def _named(token: str, names: list[str]) -> str | None:
    """The package a "==> Upgrading jq" / "==> Pouring jq--1.8.2.arm64_x.bottle.tar.gz" line is about.
    The whole name, never a prefix: `node` is not `node_exporter`."""
    base = token.split("/")[-1].split("--")[0]
    return next((n for n in names if n.split("/")[-1] == base), None)


def unlinked(lines: list, names: list[str]) -> dict:
    """{formula: the file in the way, or ""}: brew installed the new version and could not link it."""
    out, cur, want = {}, None, None
    for ln in lines:
        m = UPGRADING.match(ln)
        if m:
            cur, want = _named(m.group(1), names) or (None if ln.startswith("==> Upgrading") else cur), None
        elif NOT_LINKED in ln and cur:
            out.setdefault(cur, "")
            want = cur
        elif want and ln.startswith("Target "):
            out[want], want = ln[len("Target "):].strip()[:120], None
    return out


def reasons(lines: list, names: list[str]) -> dict:
    """{package: what the tool said about it}: the first line of trouble after its "==> Upgrading
    <name>", or one that names it. Only for the sentence; the re-read decides what failed."""
    out, cur = {}, None
    for ln in lines:
        m = UPGRADING.match(ln)
        if m:
            cur = _named(m.group(1), names) or (None if ln.startswith("==> Upgrading") else cur)
            continue
        if not TROUBLE.search(ln):
            continue
        who = next((n for n in names if re.search(rf"(?<![\w@.+-]){re.escape(n)}(?![\w@+-])", ln)), cur)
        if who and who not in out:
            out[who] = re.sub(r"^(Error|E): ", "", ln)[:110]
    return out


DISABLED, PASSWORD = ML.DISABLED, ML.PASSWORD


def why_left(lines: list, name: str, thing: str) -> str:
    """One short sentence for a package that is still behind after the run (2026-12-27 e). The
    three cases of the first real run by name; else what the tool said; else that it said nothing."""
    about = re.compile(rf"(?<![\w@.+-]){re.escape(name)}(?![\w@+-])")
    mine = [ln for ln in lines if about.search(ln)]
    if thing == "brew" and any("has been disabled" in ln for ln in mine):
        return DISABLED
    root = APT_SHOWN.split()[0]             # the word brew uses too when a cask's installer wants root
    # with the password at hand (2026-12-27 h) those lines are normal, and the installer failed for its own reason
    if thing == "brew" and not MP.held() and any(root in ln and ("Running installer for" in ln or
                                               ("Failure while executing" in ln and "installer" in ln))
                               for ln in mine):
        return PASSWORD
    return reasons(lines, [name]).get(name) or ML.no_reason(thing)


def not_updated(left: list, whys: dict, thing: str, label: str) -> str:
    """"Not updated, needs you at MacBook: maccy (...). Not updated: ffmpeg (did not build)." 2026-12-27 g:
    "needs you" only for what being at the machine helps with."""
    here = [x for x in left if ML.at_machine(whys[x], thing)]
    rest = [x for x in left if x not in here]
    return " ".join(([f"Not updated, needs you at {label}: {_named_list(here, whys)}."] if here else [])
                    + ([f"Not updated: {_named_list(rest, whys)}."] if rest else []))


def brew_rows(m: dict, sec: dict) -> list | None:
    """The Homebrew row of a second read (a list of one, or empty); None = no readable answer."""
    if "brew-outdated" not in sec:
        return None
    info = dict(line.split(" ", 1) for line in (sec.get("brew") or []) if " " in line)
    got = M.rows_brew(E, m, info, sec, time.time()) if info.get("bin") else []
    return None if any(r.get("status") not in ("ok", "kept") for r in got) else got


def _named_list(left: list, whys: dict, n: int = 6) -> str:
    return ", ".join(x + ("" if "gave no reason" in whys[x] else f" ({whys[x]})") for x in left[:n]) \
        + (f" and {len(left) - n} more" if len(left) > n else "")


def run_packages(em, it: dict, m: dict, p: dict, ssh: str) -> int:
    brew = p["thing"] == "brew"
    tool, script, cap = ("brew", BREW_SCRIPT, BREW_TIMEOUT_S) if brew else ("apt-get", APT_SCRIPT, APT_TIMEOUT_S)
    label, names, n = m["label"], p["names"], len(p["names"])
    if brew and not names:
        return MR.run_clean_up(em, it, m, p["remove"], ssh)
    what = M.plural(n, "Homebrew package" if brew else "package")
    if p.get("remove"):
        what += f" and removing {M.plural(len(p['remove']), 'leftover')}"
    em.emit(STEP, "start", 0, f"Updating {what} on {label}…", "\n".join(f"{label} $ {d}" for d in p["does"]))
    em.emit(STEP, "progress", 2, f"Noting what runs on {label} now, to compare afterwards…", None)
    before = brew_before(ssh, m) if brew else _failed_units(ask(ssh, m, APT_CHECK_SCRIPT, [], POLL_TIMEOUT_S))
    res, sent, said, whole = None, False, [], True
    for kind, group in p["runs"]:
        if not group:
            continue
        res = remote(em, ssh, m["host"], script, ([kind] if brew else []) + group, cap, plain=kind == "formula")
        if not res["began"]:
            if not sent:
                return _fail(em, it, not_sent(res, m, cap))
            whole = False
            break
        sent = True
        whole = whole and res["rc"] not in (124, 255)       # cut off or the link lost: not the package's fault
        said.extend(res["lines"])
        if NOSUDO in res["marks"]:
            # 2026-12-27 h: remembered, so from now on Update asks for the password first
            latest = {q["name"]: q.get("latest") for q in it["members"]}
            ML.record(m["id"], p["thing"], {x: (latest.get(x), ML.APT_PASSWORD) for x in names}, [])
            row = dict(it, members=[dict(q, password=True) if q["name"] in names else q for q in it["members"]])
            offer([row], m)
            return _fail(em, it, f"{label} asks for a password before it lets its user install packages. "
                         f"Nothing was installed. Press Update again and Rivet asks for the password of {label}",
                         result="needs_you", row=E.decide_action(row), needs_password=True)
    ended = how_it_ended(tool, res, cap, label)
    # 2026-12-27 g: then the leftovers, once the upgrades are through (one may have started to use them)
    cl = MR.clean_up(em, ssh, m, p["remove"], before["services"]) if brew and whole and p["remove"] else None
    removed = cl["removed"] if cl else []
    more = {"needs_password": True} if cl and cl["password"] else {}
    em.emit(STEP, "progress", 90, f"Reading {label} again to see what it says now…", None)
    status, sec, why = reread(ssh, m)

    def read_rows() -> tuple[list, dict | None]:
        """The second read as rows, and {package still behind: its newest version}."""
        if status == "ok" and brew:
            got = brew_rows(m, sec)
            if got is not None:
                return got, M.brew_behind(sec)      # from brew's own list: the row may leave a package out
        elif status == "ok" and not brew and sec.get("apt") is not None and "noapt" not in [x.strip() for x in sec["apt"]]:
            got, _info = M.rows_debian(E, m, sec, now=time.time())
            return got, {q["name"]: q.get("latest") for q in M.parse_apt(sec["apt"])}
        return [], None

    rows, behind = read_rows()
    if behind is None:
        return _fail(em, it, f"{ended}, but {label} did not give its list afterwards"
                     + (f" ({why})" if why else "") + ", so Rivet could not confirm what was updated. Check again")
    left = [x for x in names if x in behind]
    done = [x for x in names if x not in left]
    # 2026-12-27 e: remember what is still behind, so the row stops offering it (machines_left).
    # Only after a run that ended by itself; and when NOTHING went in and the tool failed, only the
    # packages it named for a reason that will not change (a locked Homebrew is not the package's fault).
    whys = {x: why_left(said, x, p["thing"]) for x in left}
    if whole:
        keep = left if done or (res and res["rc"] == 0) else [x for x in left if whys[x] in (DISABLED, PASSWORD)]
        ML.record(m["id"], p["thing"], {x: (behind.get(x), whys[x]) for x in keep}, done)
        if keep:
            rows, _ = read_rows()                           # the row as it is offered from now on
    if not done and not removed:
        only_pw = whole and all(whys[x] in ML.PASSWORDS for x in left)          # 2026-12-27 h
        said_why = reasons(said, names)
        first = next(iter(said_why.values()), None)
        kept = f". {MR.kept_words(cl['kept'])}" if cl and cl["kept"] else ""
        if only_pw:
            return _fail(em, it, f"Nothing was updated on {label}: {M.names(left, 6)} {'needs' if len(left) == 1 else 'need'} "
                         f"the password of {label}. Press Update and Rivet asks for it{kept}",
                         result="needs_you", row=_fresh(it, rows, m), left=left, needs_password=True)
        return _fail(em, it, f"nothing was updated on {label}: {ended}" + (f". {first}" if first and first not in ended else "")
                     + kept, row=_fresh(it, rows, m), left=left, **more)
    em.emit(STEP, "progress", 95, f"Checking that things still work on {label}…", None)
    import machines_fix
    fixed: list = []
    if brew:
        casks = set(p["runs"][1][1])
        ac = brew_after(ssh, m, before, [x for x in done if x not in casks], said)
        ac, fixed = machines_fix.after_update(em, ssh, m, ac)          # 2026-12-27 s: put right in the same run
        if cl and (cl["lost"] or cl["kept"]):
            ac["notes"].append(f"{cl['lost']}, so Rivet could not confirm what was removed" if cl["lost"]
                               else MR.kept_words(cl["kept"]))
    else:
        ac = apt_after(ssh, m, before, sec, rows)
    ac = machines_fix.with_earlier(ssh, m, it, ac)          # 2026-12-27 i: a problem from an earlier run stays
    facts = {"updated": done, "removed": removed, "not_removed": cl["kept"] if cl else {}, "fixed": fixed,
             "not_fixed": machines_fix.open_points(ac)}
    if not left:
        # packages Rivet did not try (stuck at this version) may still be behind: then the row stays
        still = next((r for r in rows if r.get("id") == it["id"] and r.get("status") == "ok"), None)
        also = f" and removed {M.plural(len(removed), 'leftover')} ({M.names(removed)})" if removed else ""
        if more:
            return _fail(em, it, f"Updated {M.plural(n, 'package')} on {label}{also}{then(fixed)}{_but(ac)}. {check_line(ac)}".rstrip(". "),
                         result="needs_you", row=dict(_fresh(it, rows, m), after_check=ac), after_check=ac, **more, **facts)
        return _updated(em, it, f"Updated {M.plural(n, 'package')} on {label}{also}{then(fixed)}", ac,
                        summary=f"{M.plural(n, 'package')} updated" + (f", {len(removed)} removed" if removed else ""),
                        still=_fresh(it, rows, m) if still else None, **facts)
    # some went in, some did not: each one named, with what the tool said about it
    # 2026-12-27 h: what only wants the password is not "needs you at": Update asks for it
    asks = [x for x in left if whys[x] in ML.PASSWORDS]
    rest = [x for x in left if x not in asks]
    note = (f"Updated {len(done)} of {M.plural(n, 'package')} on {label}{then(fixed)}{_but(ac)}. "
            + (f"Removed {M.plural(len(removed), 'leftover')} ({M.names(removed)}). " if removed else "")
            + (f"{not_updated(rest, whys, p['thing'], label)} " if rest else "")
            + (f"Not updated, needs the password of {label}: {M.names(asks, 6)}. " if asks else "")
            + check_line(ac)).strip()
    row = _fresh(it, rows, m)
    row["after_check"] = ac
    if asks:
        more = {"needs_password": True}
    return _fail(em, it, note.rstrip("."), result="needs_you" if cl and cl["password"] else "partial", row=row, left=left,
                 after_check=ac, **more, **facts)


# --------------------------------------------------------------------------- the entry point
_answered: set = set()        # hosts that answered in this process: not asked again
_silent: set = set()          # hosts that were waited for in vain: the next row does not wait again


def wait_for_link(em, ssh: str, m: dict) -> bool:
    """2026-12-30: before the first thing of a run, does the machine answer? A system update on this
    PC can restart what it is reached over (Tailscale, NetworkManager), and its row starts right
    after: the first command then met a link that was still coming back and the row failed.
    Waited for: only "ssh could not connect" (NOT_YET_RE), for LINK_WAIT_S in all. Sent: a printf,
    nothing else, so trying again is always safe. -> True when it had to wait and the machine came
    back. This never ends a run: whatever the answer, the run's own first step says the rest."""
    host, end, waited = m["host"], time.monotonic() + LINK_WAIT_S, False
    if host in _answered or host in _silent:
        return False
    for n in range(100):
        cp = sh_run(ssh_argv(ssh, host, REACH_SCRIPT, []), timeout=POLL_TIMEOUT_S)
        if cp.returncode == 0:
            _answered.add(host)
            return waited
        if cp.returncode != 255 or not NOT_YET_RE.search(cp.stderr or ""):
            return False                    # a refused key, no ssh, a script that died: not a matter of time
        pause = LINK_STEPS_S[min(n, len(LINK_STEPS_S) - 1)]
        if time.monotonic() + pause > end:
            _silent.add(host)
            return False
        if not waited:
            em.emit(STEP, "start", 0, f"{m['label']} does not answer yet. Trying again for up to a minute…",
                    M.ssh_said(cp.stderr or ""))
        waited = True
        time.sleep(pause)
    return False


def password_stop(em, it: dict, m: dict, ssh: str, **extra) -> int | None:
    """2026-12-27 h: the held password, checked before anything else of a run is sent. None = go on (it
    is right, or none was given); else the run ended here, nothing changed. Also for machines_remove."""
    if not MP.held():
        return None
    em.emit(STEP, "start", 0, f"Checking the password of {m['label']}…", None)
    ok, said = check_password(ssh, m["host"])
    if ok == MP.OK:
        return None
    if ok == MP.WRONG:
        extra["needs_password"] = True
    return _fail(em, it, MP.sentence(ok, m["label"], said), result="needs_you" if ok in (MP.WRONG, MP.DENIED) else "failed",
                 password=ok, **extra)


def run(em, it: dict, state: dict | None, *, confirmed: bool = False, only: set | None = None) -> int:
    """One machine row. Raises Refused (elsewhere_apply.run turns it into `refused`, exit 2) before
    anything is sent; after that every ending is a done event with the row as it is now."""
    name, label = it.get("name") or it.get("id"), it.get("machine_label") or "that machine"
    p = plan(it, password=MP.held(), only=only)
    m = machine_for(it)
    if (p["thing"] == "apt") != (m["kind"] == "debian"):
        raise Refused(f"{name}: {m['label']} is a {m['kind']} machine in machines.json. Check again first.")
    if it.get("action") != {"tailscale": "turn_on", "macos": "restart_update"}.get(p["thing"], "update"):
        raise Refused(f"{name} on {label} has no Update button (check again first).")
    if m.get("hold_when_unwell") is True and unwell(state):
        raise Refused(held_sentence(m["label"]) + ".")
    if p["ask"] and not confirmed:
        raise Refused(f"{name} on {m['label']} is updated only after you confirm it in its row.")
    ssh = os.environ.get("RIVET_SSH_BIN") or shutil.which("ssh")
    if not ssh:
        raise Refused("ssh is not installed on this PC.")
    if p["thing"] == "tailscale":
        return MT.turn_on(em, it, m, ssh)   # a click on its own, never in a run with others: one ssh session, no wait
    wait_for_link(em, ssh, m)
    stopped = password_stop(em, it, m, ssh)
    if stopped is not None:
        return stopped
    if p["thing"] in ("apple", "macos"):
        return (MAP if p["thing"] == "apple" else MM).install(em, it, m, ssh)
    return run_packages(em, it, m, p, ssh)


def run_check_password(em, item_id: str, state: dict | None) -> int:
    """`rivet-apply --check-password ID --password-stdin` (2026-12-27 h): is this the password of that
    row's machine? One attempt, nothing else runs, the row is not touched. done.other.password =
    ok | wrong | denied | lost | failed."""
    def end(ok: str, msg: str, rc: int) -> int:
        em.done("ok" if rc == 0 else "fail", reboot_required=False, kmod_verified=None, summary=msg,
                cause=None if rc == 0 else msg, other={"id": item_id, "result": "password", "item": None, "password": ok})
        return rc
    try:
        it = EA.find_item(state or {}, item_id)
        if it.get("source") != "machine":
            raise Refused("That is not a row of another machine.")
        if thing_of(it) == "tailscale":
            raise Refused(f"{it.get('name')} needs no password.")
        m = machine_for(it)
        if m.get("hold_when_unwell") is True and unwell(state):
            raise Refused(held_sentence(m["label"]) + ".")
        ssh = os.environ.get("RIVET_SSH_BIN") or shutil.which("ssh")
        if not ssh:
            raise Refused("ssh is not installed on this PC.")
        if not MP.held():
            raise Refused("No password was given; nothing was changed.")
    except Refused as exc:
        return end(MP.FAILED, str(exc), 2)
    ok, said = check_password(ssh, m["host"])
    return end(ok, f"The password of {m['label']} is right." if ok == MP.OK else MP.sentence(ok, m["label"], said) + ".",
               0 if ok == MP.OK else 1)
