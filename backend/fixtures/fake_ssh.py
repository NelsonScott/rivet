#!/usr/bin/env python3
"""Stand-in for `ssh` (RIVET_SSH_BIN) for Other machines: plays three boxes by host name, so the
real backend/machines.py runs end to end (argv, the quoted script, sections, exit codes) without
a network. Nothing is executed: the script argument is only checked for the kind it belongs to.

    laptop                  a Mac: Tailscale.app behind (it does not install its own updates;
                            FAKE_SSH_TS_AUTO=1: it does), macOS + Command Line Tools waiting, Homebrew
    pi@raspberrypi.local    a Debian box that patches itself nightly; nothing waiting
    nas                     does not answer (No route to host), unless FAKE_SSH_UP names it: then a
                            Debian box with a package its nightly run left behind
    backup@vault            refuses the key (Permission denied)
    `-G host`               prints the "hostname" line `ssh -G` would (laptop: a tailnet name)

FAKE_SSH_LOG=<file> appends one line per call (QA reads it), and `APPLY <what> <args>` for a write.

Applying (2026-12-27 b, backend/machines_apply.py). The apply scripts "work" against a small state
file, FAKE_SSH_STATE=<json file> (what has been upgraded), so the
next read shows what a real machine would. The story per tool:

    FAKE_SSH_BREW   ok (default) | partial (ffmpeg fails to build, the rest upgrade) | fail (locked)
                    | cask (the app fails alone: "Operation not permitted", macOS will not let ssh
                    replace it) | git (gh fails: git cannot read the user's config over ssh)
                    | disabled (openssl@3: "has been disabled because it is a versioned formula")
                    | silentcask (the app is not upgraded and brew says nothing, exit 0)
                    | sudo (the app's installer wants the password: "sudo: a password is required").
                    The last three are the lines of the first real run; several stories may be
                    given, comma separated.
    FAKE_SSH_OLD    packages that can only be removed (2026-12-27 g), comma separated; none by default:
                    leftover (icu4c@77 behind and icu4c@76 current, both disabled, installed as
                    dependencies, unused) | rar (a disabled app) | formula (youtube-dl: disabled, you
                    installed it) | needed (python@3.9: disabled, and ffmpeg uses it) | only (nothing
                    but these is behind) | noinfo (brew info gives no answer)
    FAKE_SSH_REMOVE how `brew uninstall` goes: ok (default) | used (Homebrew refuses icu4c@77: ffmpeg
                    needs it after all) | password (it wants root) | caskpassword (only an app does) | error | drop (the link is lost
                    while brew runs and the machine stays away; the package is gone) | asked (by the
                    time it runs, somebody installed icu4c@77 on purpose and rar is offered again) |
                    service (icu4c@77 runs as a Homebrew service)
    FAKE_SSH_APT    ok (default) | nosudo (sudo wants a password) | dpkg (docker-ce fails to configure)
    FAKE_SSH_AFTER  what is off AFTER an upgrade, comma separated: service (a Homebrew service that
                    ran before now says error) | link (ffmpeg has broken links) | missing (a
                    dependency went missing) | slow (the link test never finishes) | noservices
                    (brew services gives no list) | unlinked (gh installs but a file that is not
                    Homebrew's sits in bin/, so it is not linked) | oldservice (a service of jq,
                    which is being upgraded, runs before and after) | unit (a unit fails after
                    apt) | rootservice (postgresql@17 runs as root) | reboot (apt leaves a restart waiting)
    FAKE_SSH_FIX    what Fix it meets (2026-12-27 i, backend/machines_fix.py), comma separated; without
                    it every step works: stubborn (a restarted service says error again) | keg (the
                    file in gh's way belongs to another package) | nolink (brew link fails, the
                    file goes back) | noinstall (the dependency has no bottle) | password (the
                    install wants the password; with the right one it works) | root (postgresql@17 runs as root) | drop (the link
                    is lost during the restart) | gone (nothing answers after the first step) | nolook (the
                    look is cut off) | removed (postgresql@17 was uninstalled there) | byhand (jq's
                    service was restarted there by hand)
    FAKE_SSH_LESS   packages that are not behind after all, comma separated (without ffmpeg the row is green)
    FAKE_SSH_POWER  battery | ups | none (no readable answer) | cut (the look is cut off); mains without it
    FAKE_SSH_ATWORK what `ps` shows of an install or a restart going on there (2026-12-27 s)
    FAKE_SSH_WHO    who sits at the Mac: a name, root (its login screen), none (no answer); "me" without it
    FAKE_SSH_DEPENDENTS 1: as the real one, `brew upgrade x265` takes every outdated package along that uses x265
    FAKE_SSH_NOUSES 1: brew info does not say what a package runs on
    FAKE_SSH_BUSY   a path that exists on every machine (machines.json "busy_file", 2026-12-27 s)
    FAKE_SSH_DOWN   hosts that do not answer right now, comma separated (connect timed out)
    FAKE_SSH_BACK   with FAKE_SSH_DOWN and FAKE_SSH_STATE: the link comes back by itself, those hosts answer from
                    call number N+1 on (2026-12-30, machines_apply.wait_for_link); "N:dns" = until then ssh cannot
                    resolve the name, "N:refused" = connection refused, "N:closed" = it connects and is cut off
    FAKE_SSH_SLOW   seconds to sleep per output line (app QA: the run is visible)

    FAKE_SSH_TS     Tailscale on the laptop (2026-12-27 f), comma separated: mas (the App Store build)
                    | current (nothing newer) | nostick (the write is accepted, the setting still
                    reads 0) | denied (the write fails) | cut (the link drops after the write).
                    Turning automatic updates on is remembered in FAKE_SSH_STATE, like an upgrade.
                    "Behind for 15 days" is not told here: the test ages machines-tailscale.json.

    FAKE_SSH_SU     Apple's updates on the laptop (2026-12-27 k, backend/machines_apple.py): ok (default) | fail
                    (softwareupdate says so, exit 1) | quiet (exit 0 and it is still waiting) | gone ("No such
                    update", exit 0, as the real one ends) | lost (the link drops, it goes in all the same)
                    | dropped (the link drops, nothing goes in) | nolist (Apple gives no list afterwards)

    FAKE_SSH_MACOS  macOS itself on the laptop (2026-12-27 k, backend/machines_macos.py), comma separated: ok
                    (default: it installs, the link drops, FAKE_SSH_AWAY checks get no answer (default 1), then
                    it is back on the new version) | nologin (back, nobody logged in) | exit0 (the command ends
                    before the link does) | keyless (refuses the key while it is away: its login screen) |
                    noreboot (it said it would and did not) | same (restarted, old version) | rejected (the
                    disk owner's password) | fail | quiet (exit 0, nothing happened) | gone (withdrawn) |
                    dropped (the link drops at 20 %) | battery | busy (something else there installs)

The machine's password (2026-12-27 h, backend/machines_password.py): FAKE_SSH_PASSWORD is the right one.
A script that carries a password gets it on stdin and nowhere else (this fake fails when it sees it in
its arguments). FAKE_SSH_LOG then has `PASSWORD check right | wrong | denied` per attempt.
    FAKE_SSH_SUDO   ok (default) | denied (this user is not in the sudoers file) | lostcheck (the link
                    drops while the password is checked) | lost (it drops after the step got the password)
                    | installer (the password is right and the app's installer fails for its own reason)
                    | echo (a tool prints the password back: Rivet must hide it)

There is no Tailscale update story (2026-12-27 c): the Mac app has no update command, so a script
that tries one is a bug and ends this fake with exit 64.
"""
import json
import os
import shlex
import sys
import time

args = sys.argv[1:]
now = int(time.time())
if os.environ.get("FAKE_SSH_LOG"):
    with open(os.environ["FAKE_SSH_LOG"], "a") as fh:
        fh.write(" ".join((a if len(a) < 60 else a[:57] + "...").replace("\n", " ") for a in args) + "\n")
if "-G" in args:
    host = args[-1]
    print("hostname " + {"laptop": "laptop.tail1234.ts.net"}.get(host, host.split("@")[-1]))
    sys.exit(0)
if "--" not in args or "BatchMode=yes" not in args:
    sys.stderr.write("fake ssh: expected BatchMode and -- before the host\n")
    sys.exit(64)
host, command = args[args.index("--") + 1], args[args.index("--") + 2]
assert command.startswith("sh -c '"), command[:40]
words = shlex.split(command)                 # sh -c <script> [rivet <arg>...]
script, rest = words[2], words[3:]
assert not rest or rest[0] == "rivet", rest
ARGS = rest[1:]
STATE = os.environ.get("FAKE_SSH_STATE")
RIGHT, SUDO = os.environ.get("FAKE_SSH_PASSWORD", ""), os.environ.get("FAKE_SSH_SUDO", "ok")
PW = sys.stdin.readline().rstrip("\n") if "read -r RIVET_PW" in script else None
if PW and (any(PW in a for a in sys.argv) or any(PW in v for k, v in os.environ.items() if k != "FAKE_SSH_PASSWORD")):
    sys.stderr.write("fake ssh: the password is on a command line or in the environment\n")
    sys.exit(64)
ROOT = PW is not None and PW == RIGHT and "SUDO_ASKPASS" in script          # this step can become root
TS_OLD = "1.90.2"


def load() -> dict:
    try:
        return json.load(open(STATE)) if STATE else {}
    except (OSError, ValueError):
        return {}


def save(st: dict) -> None:
    if STATE:
        tmp = STATE + ".tmp"
        json.dump(st, open(tmp, "w"))
        os.replace(tmp, STATE)


def say(line: str) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()
    time.sleep(float(os.environ.get("FAKE_SSH_SLOW") or 0))


def note(what: str) -> None:
    if os.environ.get("FAKE_SSH_LOG"):
        with open(os.environ["FAKE_SSH_LOG"], "a") as fh:
            fh.write(f"APPLY {what} {' '.join(ARGS)}".rstrip() + "\n")


st = load()


def emit(sections: dict) -> None:
    for k, v in sections.items():
        sys.stdout.write(f"@@RIVET {k}\n{v.rstrip()}\n")
    sys.stdout.write("@@RIVET end\n")


def stamp(e: int) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(e)) + ",000"


BREW = {"formulae": [
    {"name": "ffmpeg", "installed_versions": ["7.1.1_3"], "current_version": "9.1_1", "pinned": False},
    {"name": "gh", "installed_versions": ["2.74.0"], "current_version": "2.83.1", "pinned": False},
    {"name": "jq", "installed_versions": ["1.7.1"], "current_version": "1.7.4", "pinned": False},
    {"name": "ripgrep", "installed_versions": ["14.1.1"], "current_version": "14.1.3", "pinned": False},
    {"name": "aom", "installed_versions": ["3.12.1"], "current_version": "3.15.3", "pinned": False},
    {"name": "libpng", "installed_versions": ["1.6.40"], "current_version": "1.6.55", "pinned": False},
    {"name": "openssl@3", "installed_versions": ["3.5.0"], "current_version": "3.5.4", "pinned": False},
    {"name": "x265", "installed_versions": ["4.1"], "current_version": "4.2", "pinned": False}],
    "casks": [{"name": "maccy", "installed_versions": ["2.1.0"], "current_version": "2.8.0", "pinned": False}]}
# what runs on what
USES = {"ffmpeg": ("x265", "aom", "ca-certificates"), "jq": ("oniguruma",)}
OLD = [x for x in os.environ.get("FAKE_SSH_OLD", "").split(",") if x]
REMOVE = os.environ.get("FAKE_SSH_REMOVE", "ok")
# name: (cask, installed, offered, Homebrew's reason code, on request, listed by `brew leaves`)
DEAD = {n: v for story, d in {
    "leftover": {"icu4c@77": (False, "77.1", "77.1_1", "versioned_formula", False, True),
                 "icu4c@76": (False, "76.1_2", "76.1_2", "versioned_formula", False, True)},
    "rar": {"rar": (True, "6.12", "7.23", "fails_gatekeeper_check", True, False)},
    "formula": {"youtube-dl": (False, "2021.12.17", "2021.12.17_1", "unmaintained", True, True)},
    "needed": {"python@3.9": (False, "3.9.1", "3.9.25", "deprecated_upstream", False, False)}}.items()
    if story in OLD for n, v in d.items()}
if "only" in OLD:
    BREW = {"formulae": [], "casks": []}
BREW = {k: [p for p in v if p["name"] not in os.environ.get("FAKE_SSH_LESS", "").split(",")] for k, v in BREW.items()}


def gone(name: str) -> bool:
    return name in (st.get("removed") or [])


for _n, (_cask, _inst, _new, *_rest) in DEAD.items():
    if _inst != _new and not gone(_n):
        BREW["casks" if _cask else "formulae"].append(
            {"name": _n, "installed_versions": [_inst], "current_version": _new, "pinned": False})


def brew_info(cask: bool, names: list, asked: bool = False) -> str:
    """`brew info --json=v2`, the keys Rivet reads, in the shape of the real thing."""
    if "noinfo" in OLD:
        return ""
    known = {p["name"]: p for p in BREW["casks" if cask else "formulae"]}
    out = []
    for n in names:
        d = DEAD.get(n)
        inst = d[1] if d else (known.get(n) or {}).get("installed_versions", [None])[0]
        inst = None if gone(n) else inst
        off = bool(d) and not (asked and cask)
        e = {"disabled": off, "disable_reason": d[3] if off else None, "pinned": False}
        if cask:
            e.update(token=n, installed=inst)
        else:
            e.update(name=n, installed=[{"version": inst, "installed_on_request": bool(asked or not d or d[4]),
                                                **({} if os.environ.get("FAKE_SSH_NOUSES") else {"runtime_dependencies": [
                                                    {"full_name": x, "version": "1", "declared_directly": True} for x in USES.get(n, ())]})}] if inst else [])
        out.append(e)
    return json.dumps({"formulae": [] if cask else out, "casks": out if cask else []}, indent=2)


UU_CFG = ('APT::Periodic::Update-Package-Lists "1";\nAPT::Periodic::Unattended-Upgrade "1";\n'
          'Unattended-Upgrade::Origins-Pattern:: "origin=Debian,codename=${distro_codename},label=Debian";\n'
          'Unattended-Upgrade::Origins-Pattern:: "origin=Debian,codename=${distro_codename}-security,label=Debian-Security";\n')


def debian(*, apt="Listing...", model="", reboot_cfg="", lists_h=9, run_h=6, kernel="6.12.48+deb13-amd64", dpkg="", reboot=""):
    run = now - run_h * 3600
    emit({"os": f"Debian GNU/Linux 13 (trixie)\n{kernel}\n{now}\n{model}",
          "apt": apt,
          "stamps": f"update-stamp {now - lists_h * 3600}\nupgrade-stamp {run}\nunattended-upgrades-stamp {run}",
          "reboot": reboot, "kernels": kernel, "uu-config": UU_CFG + reboot_cfg, "uu-timer": "enabled",
          "uu-log": f"{stamp(run)} INFO Starting unattended upgrades script\n"
                    f"{stamp(run)} INFO No packages found that can be upgraded unattended and no pending auto-removals",
          "dpkg": dpkg})


def routine_look() -> None:
    """machines_routine.LOOK_SCRIPT: is somebody busy there, and is it on mains power. Read-only."""
    power = os.environ.get("FAKE_SSH_POWER", "")
    print("@@RIVET begin")
    if ARGS[0] and ARGS[0] == os.environ.get("FAKE_SSH_BUSY"):
        print("@@RIVET busy")
    if power == "cut":
        sys.exit(255)
    print("@@RIVET at-work\n" + os.environ.get("FAKE_SSH_ATWORK", "") + "\n@@RIVET who")
    if host == "laptop" and os.environ.get("FAKE_SSH_WHO") != "none":
        print(os.environ.get("FAKE_SSH_WHO") or "me")
    print("@@RIVET power")
    if host == "laptop" and power != "none":
        print(f"Now drawing from '{ {'battery': 'Battery Power', 'ups': 'UPS Power'}.get(power, 'AC Power') }'\n"
              " -InternalBattery-0 (id=4653155)\t83%; discharging; 4:01 remaining present: true")
    elif power != "none":
        if power == "battery":
            print("supply|Mains|0||\nsupply|Battery||Discharging|System")
        print("supplies-read")
    print("@@RIVET end")


AFTER = [x for x in os.environ.get("FAKE_SSH_AFTER", "").split(",") if x]


def brew_check() -> None:
    """machines_apply.BREW_CHECK_SCRIPT: services, missing, and (after) the link test. Read-only."""
    when, names = ARGS[0], ARGS[1:]
    assert when in ("before", "after") and "upgrade" not in script, ARGS
    upgraded = bool(st.get("brew_done"))
    upgraded = upgraded or bool(st.get("removed"))
    off = lambda what: what in AFTER and upgraded                      # noqa: E731
    print("@@RIVET begin\n@@RIVET services")
    if "noservices" not in AFTER:
        print(json.dumps([{"name": "dnsmasq", "status": "none", "user": None},
                          {"name": "postgresql@17", "status": "error" if off("service") else "started",
                           "user": "root" if "rootservice" in AFTER else "me",
                           "exit_code": 1 if off("service") else 0},
                          {"name": "syncthing", "status": "started", "user": "me", "exit_code": 0}]
                         # oldservice: a service of a formula that is being upgraded (it keeps running)
                         + ([{"name": "jq", "status": "started", "user": "me", "exit_code": 0}]
                            if "oldservice" in AFTER else [])
                         + ([{"name": "icu4c@77", "status": "started", "user": "me", "exit_code": 0}]
                            if REMOVE == "service" else [])))
    print("@@RIVET missing")
    if off("missing"):
        print("ffmpeg: x265")
    print("@@RIVET missing-done")
    if when == "after":
        print("@@RIVET linkage", flush=True)
        for n in names:
            if "slow" in AFTER:
                time.sleep(30)
            print(f"{n} {1 if n == 'ffmpeg' and 'link' in AFTER else 0}", flush=True)
    print("@@RIVET end")


def lost() -> None:
    sys.stderr.write(f"client_loop: send disconnect: Broken pipe\nConnection to {host} closed by remote host.\n")
    sys.exit(255)


def password_check() -> None:
    """machines_password.CHECK_SCRIPT: one attempt, nothing runs."""
    assert not ARGS and "sudo -S -k" in script and "upgrade" not in script and "apt-get" not in script, ARGS
    say("@@RIVET begin")
    if SUDO == "lostcheck":
        lost()
    how = "wrong" if PW != RIGHT or not RIGHT else "denied" if SUDO == "denied" else "right"
    if os.environ.get("FAKE_SSH_LOG"):
        with open(os.environ["FAKE_SSH_LOG"], "a") as fh:
            fh.write(f"PASSWORD check {how}\n")
    say("@@RIVET " + {"wrong": "pw-wrong", "denied": "pw-denied", "right": "pw-ok"}[how])
    sys.exit(0 if how == "right" else 77)


FIX = [x for x in os.environ.get("FAKE_SSH_FIX", "").split(",") if x]


def fix_done(what: str) -> bool:
    return what in (st.get("fixed") or [])


def fixed(what: str) -> None:
    st["fixed"] = sorted(set(st.get("fixed") or []) | {what})
    save(st)


def fix_look() -> None:
    """machines_fix.LOOK_SCRIPT: what is still wrong. Read-only."""
    up = bool(st.get("brew_done"))
    off = lambda what, step: what in AFTER and up and not fix_done(step)          # noqa: E731
    pg = "error" if off("service", "restart postgresql@17") else "started"
    if "nolook" in FIX:
        print("@@RIVET begin\n@@RIVET services")                  # cut off: nothing may be called right
        sys.exit(255)
    print("@@RIVET begin\n@@RIVET services")
    gone = "removed" in FIX                                      # postgresql@17 was uninstalled there
    print(json.dumps([{"name": "dnsmasq", "status": "none", "user": None}]
                     + ([] if gone else [{"name": "postgresql@17", "status": pg, "user": "root" if "root" in FIX else "me"}]) + [
                      {"name": "syncthing", "status": "started", "user": "me"}]
                     + ([{"name": "jq", "status": "started", "user": "me"}] if "oldservice" in AFTER else [])))
    print("@@RIVET missing")
    if off("missing", "install x265"):
        print("ffmpeg: x265")
    print("@@RIVET missing-done\n@@RIVET formulae")
    for n in ARGS:
        if gone and n == "postgresql@17":
            print(n, "gone", 0)
            continue
        print(n, "no" if n == "gh" and off("unlinked", "link gh") else "yes", 1 if n == "ffmpeg" and off("link", "") else 0)
    # pid 1 = the machine: up for 20 days; jq's service since before the update, or restarted there by hand
    print("@@RIVET info\n" + json.dumps([{"name": "jq", "pid": 501}, {"name": "dnsmasq", "pid": None}]))
    print("@@RIVET ps\n    1 20-04:05:06\n  501 " + ("00:09" if "byhand" in FIX else "3-01:02:03"))
    print("@@RIVET end")


def fix_step(what: str) -> None:
    note(what)
    if "gone" in FIX:
        st["gone"] = True
        save(st)
    say("@@RIVET begin")
    if what == "fix-install":
        say(f"==> Fetching {ARGS[0]}")
        if "noinstall" in FIX:
            say(f"Error: {ARGS[0]}: no bottle available!")
            sys.exit(1)
        if "password" in FIX and not ROOT:
            say("sudo: a password is required")
            sys.exit(1)
        for n in ARGS:
            fixed(f"install {n}")
    elif what == "fix-link":
        f, path = ARGS[0], f"/opt/homebrew/bin/{ARGS[0]}"
        if "keg" in FIX:
            say(f"@@RIVET owned {path}=../Cellar/github-tools/1.0/bin/{f}")
            sys.exit(3)
        say(f"@@RIVET moved {path}=/Users/me/moved-by-rivet/2026-12-27-154205/bin/{f}")
        if "nolink" in FIX:
            say("Error: Could not symlink share/man/man1/gh.1")
            say(f"@@RIVET back {path}")
            sys.exit(1)
        say(f"Linking /opt/homebrew/Cellar/{f}/2.83.1... 214 symlinks created.")
        fixed(f"link {f}")
    else:
        for n in ARGS:
            say(f"==> Successfully stopped `{n}` (label: sh.brew.{n})")
            if "drop" in FIX:
                sys.stderr.write("client_loop: send disconnect: Broken pipe\n")
                sys.exit(255)
            say(f"==> Successfully started `{n}` (label: sh.brew.{n})")
            say(f"@@RIVET restarted {n}=0")
            if "stubborn" not in FIX:
                fixed(f"restart {n}")


def brew_apply() -> None:
    kind, names = ARGS[0], ARGS[1:]
    assert kind in ("formula", "cask") and names, ARGS
    known = {p["name"] for p in BREW["casks" if kind == "cask" else "formulae"]}
    note("brew")
    say("@@RIVET begin")
    stories = os.environ.get("FAKE_SSH_BREW", "ok").split(",")       # several may be told at once
    if "fail" in stories:
        say("Error: Another active Homebrew process is already in progress.")
        say("Please wait for it to finish or terminate it to continue.")
        sys.exit(1)
    odd = [n for n in names if n not in known]
    if odd:
        say(f"Error: No available {kind} with the name \"{odd[0]}\".")
        sys.exit(1)
    say(f"==> Upgrading {len(names)} outdated package{'' if len(names) == 1 else 's'}:")
    done, rc = set(st.get("brew_done") or []), 0
    for n in names:
        if "partial" in stories and n == "ffmpeg":
            say("==> Upgrading ffmpeg")
            say("Error: ffmpeg 9.1_1 did not build")
            rc = 1
            continue
        if "git" in stories and n == "gh":
            say("==> Fetching gh")
            say("fatal: unable to access \"/Users/me/.config/git/config\": Operation not permitted")
            say("Error: Failure while executing; `git fetch --force origin` exited with 128.")
            rc = 1
            continue
        # the three packages the first real run could not update (2026-12-27 e), in brew's own words
        if "disabled" in stories and n == "openssl@3":
            say(f"Error: {n} has been disabled because it is a versioned formula! It was disabled on 2026-10-30.")
            rc = 1
            continue
        if "silentcask" in stories and kind == "cask":
            continue                                # a disabled cask: brew says nothing about it, exit 0
        if "sudo" in stories and kind == "cask" and ROOT:
            say(f"==> Running installer for {n} with `sudo` (which may request your password)...")
            if SUDO == "lost":
                lost()
            if SUDO == "echo":
                say(f"installer: debug: got {PW} from the helper")
            if SUDO == "installer":
                say(f"Error: {n}: Failure while executing; `/usr/bin/sudo -u root -A -E LOGNAME=me USER=me USERNAME=me -- "
                    f"/usr/sbin/installer -pkg /opt/homebrew/Caskroom/{n}/9.9/{n}.pkg -target /` exited with 1. "
                    "Here's the output:")
                say("installer: Error - the package is damaged")
                rc = 1
                continue
            say("installer: The upgrade was successful.")
            done.add(n)
            continue
        if "sudo" in stories and kind == "cask":
            say(f"==> Running installer for {n} with `sudo` (which may request your password)...")
            say("sudo: a terminal is required to read the password; either use the -S option to read from "
                "standard input or configure an askpass helper")
            say("sudo: a password is required")
            say(f"Warning: Reverting upgrade for Cask {n}")
            say(f"Error: {n}: Failure while executing; `/usr/bin/sudo -u root -E LOGNAME=me USER=me USERNAME=me -- "
                f"/usr/sbin/installer -pkg /opt/homebrew/Caskroom/{n}/9.9/{n}.pkg -target /` exited with 1. "
                "Here's the output:")
            rc = 1
            continue
        if "cask" in stories and kind == "cask":
            say(f"==> Upgrading {n}")
            say(f"Error: Failure while executing; `/bin/mv /Applications/{n}.app` exited with 1: Operation not permitted")
            rc = 1
            continue
        say(f"==> Upgrading {n}")
        say(f"==> Pouring {n}--9.9.arm64_sequoia.bottle.tar.gz" if kind == "formula" else f"==> Moving App to /Applications/{n}.app")
        if "unlinked" in AFTER and n == "gh":
            # as a real brew says it when a file that is not its own sits in bin/ (exit 1, the keg is installed)
            for ln in ("Error: The `brew link` step did not complete successfully",
                       "The formula built, but is not symlinked into /opt/homebrew",
                       "Could not symlink bin/gh", "Target /opt/homebrew/bin/gh",
                       "already exists. You may want to remove it:", "  rm \"/opt/homebrew/bin/gh\""):
                say(ln)
            rc = 1
        done.add(n)
    for n in sorted(known - done - set(names)) if kind == "formula" and os.environ.get("FAKE_SSH_DEPENDENTS") else ():
        if any(x in names and x in done for x in USES.get(n, ())):
            say(f"==> Upgrading 1 dependent of upgraded formulae:\n{n}")
            done.add(n)
    st["brew_done"] = sorted(done)
    save(st)
    sys.exit(rc)


TS = os.environ.get("FAKE_SSH_TS", "").split(",")


def ts_auto() -> str:
    return "1" if st.get("ts_auto") else os.environ.get("FAKE_SSH_TS_AUTO", "")


SU = os.environ.get("FAKE_SSH_SU", "ok")
SU_ALL = {"Command Line Tools for Xcode 27.3-27.3":
          "Title: Command Line Tools for Xcode 27.3, Version: 27.3, Size: 525423KiB, Recommended: YES, ",
          "macOS 27.3.1-26C91":
          "Title: macOS 27.3.1, Version: 27.3.1, Size: 6277347KiB, Recommended: YES, Action: restart, "}


def su_list() -> str:
    if st.get("su_nolist"):
        return "Software Update Tool\n\nCan\u2019t connect to the Apple Software Update server.\n"
    left = [k for k in SU_ALL if k not in (st.get("su_done") or [])]
    return "Software Update Tool\n\nFinding available software\n" + (
        "Software Update found the following new or updated software:\n" + "".join(f"* Label: {k}\n\t{SU_ALL[k]}\n" for k in left)
        if left else "No new software available.\n")


def su_history() -> None:
    """machines_apple.HISTORY_SCRIPT. Read-only."""
    assert not ARGS and "--install" not in script
    rows = "".join(f"{k.rsplit('-', 1)[0]:<51}{k.rsplit('-', 1)[1]:<11}12/27/2026, 18:02:11  \n" for k in st.get("su_done") or [])
    emit({"begin": "", "history": "Display Name                                       Version    Date                  \n"
          "------------                                       -------    ----                  \n"
          "Command Line Tools for Xcode 27.2                  27.2       12/12/2026, 17:21:32  \n" + rows})


def su_install() -> None:
    """machines_apple.INSTALL_SCRIPT: one label, no restart."""
    assert len(ARGS) == 1 and "--restart" not in script and "--all" not in script, ARGS
    note("softwareupdate")
    say("@@RIVET begin")
    if not ROOT:
        say("@@RIVET nosudo")
        sys.exit(77)
    label, name = ARGS[0], ARGS[0].rsplit("-", 1)[0]
    say("Software Update Tool")
    say("Finding available software")
    if SU == "gone" or label not in SU_ALL:
        say(f"{label}: No such update")
        say("No updates are available.")
        sys.exit(0)
    assert "Action: restart" not in SU_ALL[label], "this script must never get an update that restarts"
    say(f"Downloading {name}")
    for pct in ("0.00", "20.51", "20.90", "61.00", "100.00"):
        say(f"Downloading: {pct}%")
    if SU == "echo":
        say(f"debug: {PW}")
    if SU == "dropped":
        lost()
    if SU == "fail":
        say(f"Error: {name} failed to install: not enough free space")
        sys.exit(1)
    say(f"Downloaded {name}")
    say(f"Installing {name}")
    if SU == "quiet":
        sys.exit(0)
    st["su_done"] = sorted(set(st.get("su_done") or []) | {label})
    st["su_nolist"] = SU == "nolist"
    save(st)
    if SU == "lost":
        lost()
    say(f"Done with {name}")
    say("Done.")


MAC = os.environ.get("FAKE_SSH_MACOS", "ok").split(",")
BOOT = 1766700000


def power() -> str:
    return (f"Now drawing from '{'Battery' if 'battery' in MAC else 'AC'} Power'\n"
            f"{{ sec = {st.get('boot') or BOOT}, usec = 0 }} Sat Dec 26 00:00:00 2026\n"
            f"{'root' if st.get('nologin') else 'me'}")


def macos_install() -> None:
    """machines_macos.RESTART_SCRIPT: macOS itself, and the restart."""
    assert len(ARGS) == 1 and "--restart" in script and "--stdinpass" in script and "--force" not in script, ARGS
    label = ARGS[0]
    note("macos-restart")
    say("@@RIVET begin")
    for story in ("battery", "busy"):
        if story in MAC:
            say(f"@@RIVET {story}")
            sys.exit(75)
    if not ROOT:
        say("@@RIVET nosudo")
        sys.exit(77)
    assert "Action: restart" in SU_ALL[label]
    say(f"@@RIVET boot={{ sec = {BOOT}, usec = 0 }} Sat Dec 26 00:00:00 2026")
    say("Software Update Tool")
    say("Finding available software")
    if "gone" in MAC:
        say(f"{label}: No such update")
        sys.exit(0)
    if "rejected" in MAC:
        say("Failed to authenticate: Password rejected (3)")
        sys.exit(0)
    if "quiet" in MAC:
        sys.exit(0)
    say("Downloading macOS 27.3.1")
    for pct in ("0.00", "20.10", "45.00", "60.00", "75.50", "98.50", "100.00"):
        say(f"Downloading: {pct}%")
        if "dropped" in MAC and pct == "20.10":
            lost()
        if "fail" in MAC and pct == "75.50":
            say("Error: failed to prepare the update: not enough free space")
            sys.exit(1)
    say("Downloaded: macOS 27.3.1")
    if "noreboot" not in MAC:
        st["boot"], st["mac_away"] = BOOT + 90000, int(os.environ.get("FAKE_SSH_AWAY", "1"))
        if "same" not in MAC:
            st["os"], st["su_done"] = "27.3.1\n26C91", sorted(set(st.get("su_done") or []) | {label})
        st["nologin"], st["keyless"] = "nologin" in MAC, "keyless" in MAC
        save(st)
        if "exit0" not in MAC:
            lost()
    say("Restarting...")


def tailscale_auto_on() -> None:
    """machines_tailscale.AUTO_ON_SCRIPT: the one setting, then the same setting read back."""
    assert not ARGS and "-bool true" in script and "softwareupdate" not in script, ARGS
    note("tailscale-auto")
    say("@@RIVET begin")
    if "denied" in TS:
        say("Could not write domain io.tailscale.ipn.macsys; exiting")
    elif "nostick" not in TS:
        st["ts_auto"] = True
        save(st)
    if "cut" in TS:
        sys.stderr.write("client_loop: send disconnect: Broken pipe\n")
        sys.exit(255)
    say(f"@@RIVET auto={ts_auto() or ('0' if 'nostick' in TS else '')}")


def brew_look() -> None:
    """machines_remove.LOOK_SCRIPT. Read-only."""
    assert ARGS[0] in ("formula", "cask") and ARGS[1:] and "uninstall" not in script, ARGS
    emit({"begin": "", "info": brew_info(ARGS[0] == "cask", ARGS[1:], REMOVE == "asked")})


def brew_remove() -> None:
    kind, name = ARGS                            # one package per session
    assert kind in ("formula", "cask") and "--force" not in script and "HOMEBREW_NO_AUTOREMOVE=1" in script, script
    note("uninstall")
    say("@@RIVET begin")
    if name not in DEAD or DEAD[name][0] != (kind == "cask") or gone(name):
        say(f"Error: No such keg: /opt/homebrew/Cellar/{name}")
        sys.exit(1)
    if REMOVE == "used" and name == "icu4c@77":
        for ln in (f"Error: Refusing to uninstall /opt/homebrew/Cellar/{name}/77.1",
                   "because it is required by ffmpeg, which is currently installed.",
                   "You can override this and force removal with:", f"  brew uninstall --ignore-dependencies {name}"):
            say(ln)
        sys.exit(1)
    say(f"==> Uninstalling Cask {name}" if kind == "cask" else f"Uninstalling /opt/homebrew/Cellar/{name}... (277 files, 85.2MB)")
    wants = REMOVE == "password" or (REMOVE == "caskpassword" and kind == "cask")
    if wants and ROOT:
        if SUDO == "lost":
            lost()
        if SUDO == "echo":
            say(f"rm: debug: got {PW} from the helper")
        if SUDO == "installer":                      # root is there and it fails for its own reason
            say(f"Error: Failure while executing; `/usr/bin/sudo -A -E -- /bin/rm -r -f -- /opt/homebrew/{name}` exited with 1.")
            sys.exit(1)
    elif wants:
        say("sudo: a terminal is required to read the password; either use the -S option to read from "
            "standard input or configure an askpass helper")
        say("sudo: a password is required")
        say(f"Error: Failure while executing; `/usr/bin/sudo -E -- /bin/rm -r -f -- /opt/homebrew/{name}` exited with 1.")
        sys.exit(1)
    if REMOVE == "error":
        say(f"Error: Directory not empty @ dir_s_rmdir - /opt/homebrew/{name}")
        sys.exit(1)
    if kind == "cask":
        say(f"==> Purging files for version {DEAD[name][1]} of Cask {name}")
    st["removed"] = sorted(set(st.get("removed") or []) | {name})
    st["away"] = REMOVE == "drop"
    save(st)
    if REMOVE == "drop":
        sys.stderr.write(f"Connection to {host} closed by remote host.\n")
        sys.exit(255)


def apt_apply() -> None:
    assert ARGS and ("sudo -A true" if PW is not None else "sudo -n true") in script, ARGS
    note("apt")
    say("@@RIVET begin")
    story = os.environ.get("FAKE_SSH_APT", "ok")
    if story == "nosudo" and not ROOT:
        say("@@RIVET nosudo")
        sys.exit(77)
    say("Reading package lists...")
    say(f"The following packages will be upgraded: {' '.join(ARGS)}")
    done, rc = set(st.get("apt_done") or []), 0
    for n in ARGS:
        if story == "dpkg" and n == "docker-ce":
            say("dpkg: error processing package docker-ce (--configure):")
            say(" installed docker-ce package post-installation script subprocess returned error exit status 1")
            st["apt_broken"] = "docker-ce"
            rc = 100
            continue
        say(f"Setting up {n} ...")
        done.add(n)
    if rc:
        say("E: Sub-process /usr/bin/dpkg returned an error code (1)")
    st["apt_done"] = sorted(done)
    save(st)
    sys.exit(rc)


DOWN = host in os.environ.get("FAKE_SSH_DOWN", "").split(",")
if DOWN and os.environ.get("FAKE_SSH_BACK") and STATE:
    back, _, how = os.environ["FAKE_SSH_BACK"].partition(":")
    st["down_calls"] = st.get("down_calls", 0) + 1
    save(st)
    DOWN = st["down_calls"] <= int(back)
    if DOWN and how:
        sys.stderr.write({"dns": f"ssh: Could not resolve hostname {host}: Temporary failure in name resolution\n",
                          "refused": f"ssh: connect to host {host} port 22: Connection refused\n",
                          "closed": "Connection closed by 203.0.113.7 port 22\n"}[how])
        sys.exit(255)
if DOWN or st.get("gone") or (st.get("away") and host == "laptop"):
    sys.stderr.write(f"ssh: connect to host {host} port 22: Operation timed out\n")
    sys.exit(255)
if host == "laptop" and st.get("mac_away"):
    st["mac_away"] -= 1
    save(st)
    sys.stderr.write(f"me@{host}: Permission denied (password,keyboard-interactive).\n" if st.get("keyless")
                     else f"ssh: connect to host {host} port 22: Operation timed out\n")
    sys.exit(255)
if "update --yes" in script or "Tailscale update" in script:
    sys.stderr.write("fake ssh: nothing may try to update Tailscale (the Mac app has no update command)\n")
    sys.exit(64)
elif script.strip() == 'printf "@@RIVET begin\\n"' and (host == "laptop" or host in os.environ.get("FAKE_SSH_UP", "").split(",")):
    assert not ARGS, ARGS                   # machines_apply.wait_for_link (2026-12-30): does it answer at all
    print("@@RIVET begin")
elif "@@RIVET power" in script and (host == "laptop" or host in os.environ.get("FAKE_SSH_UP", "").split(",")):
    routine_look()
elif host == "laptop" and "defaults write" in script:
    tailscale_auto_on()
elif host == "laptop" and "softwareupdate --history" in script:
    su_history()
elif host == "laptop" and "softwareupdate --install" in script and "--restart" in script:
    macos_install()
elif host == "laptop" and "softwareupdate --install" in script:
    su_install()
elif "RIVET_PW" in script and "SUDO_ASKPASS" not in script:
    password_check()
elif host == "laptop" and "@@RIVET formulae" in script:
    fix_look()
elif host == "laptop" and "services restart" in script:
    fix_step("fix-restart")
elif host == "laptop" and " install --formula" in script:
    fix_step("fix-install")
elif host == "laptop" and "link --overwrite --dry-run" in script:
    fix_step("fix-link")
elif host == "laptop" and "var/log/" in script:
    print("@@RIVET begin")
    for n in ARGS:
        print(f"@@RIVET log /opt/homebrew/var/log/{n}.log\nFATAL:  database files are incompatible with server")
    print("@@RIVET end")
elif host == "laptop" and "upgrade --cask" in script:
    brew_apply()
elif host == "laptop" and "uninstall --cask" in script:
    brew_remove()
elif host == "laptop" and "@@RIVET info" in script:
    brew_look()
elif host == "laptop" and "services list --json" in script:
    brew_check()
elif host == "laptop":
    assert "softwareupdate -l" in command
    behind = {k: [p for p in v if p["name"] not in (st.get("brew_done") or [])] for k, v in BREW.items()}
    unused = [n for n, v in DEAD.items() if v[5] and not v[4] and not gone(n)]
    emit({"os": f"{st.get('os') or chr(10).join(('27.2.1', '26C80'))}\narm64\n{now}", "power": power(),
          "auto": "AutomaticDownload=1\nAutomaticallyInstallMacOSUpdates=1\nCriticalUpdateInstall=1",
          "tailscale": f"{'1.90.8' if 'current' in TS else TS_OLD}\n{'mas' if 'mas' in TS else 'standalone'}\nauto={ts_auto()}",
          "brew": f"bin /opt/homebrew/bin/brew\nrefreshed 1\nstamp {now - 600}",
          "brew-leaves": "\n".join(["ffmpeg", "gh", "jq", "ripgrep"] + [n for n, v in DEAD.items() if v[5] and not gone(n)]),
          "brew-outdated": json.dumps(behind),
          "brew-unused": "\n".join(unused),
          "brew-info": brew_info(False, sorted({p["name"] for p in behind["formulae"]} | set(unused))),
          "brew-info-casks": brew_info(True, [p["name"] for p in behind["casks"]]),
          "softwareupdate": su_list()})
elif host == "pi@raspberrypi.local":
    assert "apt list --upgradable" in command
    debian(model="Raspberry Pi 4 Model B Rev 1.5", kernel="6.18.65+rpt-rpi-v8",
           reboot_cfg='Unattended-Upgrade::Origins-Pattern:: "origin=Raspberry Pi Foundation,codename=${distro_codename}";\n'
                      'Unattended-Upgrade::Automatic-Reboot "true";\nUnattended-Upgrade::Automatic-Reboot-Time "04:30";\n')
elif host == "nas" and "nas" in os.environ.get("FAKE_SSH_UP", "").split(",") and "apt-get install" in script:
    apt_apply()
elif host == "nas" and "nas" in os.environ.get("FAKE_SSH_UP", "").split(",") and "systemctl --failed" in script:
    assert "apt list" not in script
    emit({"begin": "", "failed": "smartd.service loaded failed failed Self Monitoring\n"
          + ("docker.service loaded failed failed Docker Application Container Engine"
             if "unit" in AFTER and st.get("apt_done") else "")})
elif host == "nas" and "nas" in os.environ.get("FAKE_SSH_UP", "").split(","):
    waiting = [ln for ln in ("syncthing/syncthing 2.0.12 amd64 [upgradable from: 2.0.9]",
                             "docker-ce/trixie 5:29.1.3-1~debian.13~trixie amd64 [upgradable from: 5:29.0.4-1~debian.13~trixie]")
               if ln.split("/")[0] not in (st.get("apt_done") or [])]
    debian(apt="\n".join(["Listing..."] + waiting), reboot="required" if "reboot" in AFTER and st.get("apt_done") else "",
           dpkg=("The following packages are only half configured:\n " + st["apt_broken"]) if st.get("apt_broken") else "")
elif host == "nas":
    sys.stderr.write("ssh: connect to host nas port 22: No route to host\n")
    sys.exit(255)
elif host == "backup@vault":
    sys.stderr.write("backup@vault: Permission denied (publickey,password).\n")
    sys.exit(255)
else:
    sys.stderr.write(f"ssh: Could not resolve hostname {host.split('@')[-1]}: Name or service not known\n")
    sys.exit(255)
