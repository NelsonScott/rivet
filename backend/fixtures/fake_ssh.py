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
    FAKE_SSH_APT    ok (default) | nosudo (sudo wants a password) | dpkg (docker-ce fails to configure)
    FAKE_SSH_AFTER  what is off AFTER an upgrade, comma separated: service (a Homebrew service that
                    ran before now says error) | link (ffmpeg has broken links) | missing (a
                    dependency went missing) | slow (the link test never finishes) | noservices
                    (brew services gives no list) | unlinked (gh installs but a file that is not
                    Homebrew's sits in bin/, so it is not linked) | oldservice (a service of jq,
                    which is being upgraded, runs before and after) | unit (a unit fails after
                    apt) | reboot (apt leaves a restart waiting)
    FAKE_SSH_DOWN   hosts that do not answer right now, comma separated (connect timed out)
    FAKE_SSH_SLOW   seconds to sleep per output line (app QA: the run is visible)

    FAKE_SSH_TS     Tailscale on the laptop (2026-12-27 f), comma separated: mas (the App Store build)
                    | current (nothing newer) | nostick (the write is accepted, the setting still
                    reads 0) | denied (the write fails) | cut (the link drops after the write).
                    Turning automatic updates on is remembered in FAKE_SSH_STATE, like an upgrade.
                    "Behind for 15 days" is not told here: the test ages machines-tailscale.json.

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


AFTER = [x for x in os.environ.get("FAKE_SSH_AFTER", "").split(",") if x]


def brew_check() -> None:
    """machines_apply.BREW_CHECK_SCRIPT: services, missing, and (after) the link test. Read-only."""
    when, names = ARGS[0], ARGS[1:]
    assert when in ("before", "after") and "upgrade" not in script, ARGS
    upgraded = bool(st.get("brew_done"))
    off = lambda what: what in AFTER and upgraded                      # noqa: E731
    print("@@RIVET begin\n@@RIVET services")
    if "noservices" not in AFTER:
        print(json.dumps([{"name": "dnsmasq", "status": "none", "user": None},
                          {"name": "postgresql@17", "status": "error" if off("service") else "started", "user": "me",
                           "exit_code": 1 if off("service") else 0},
                          {"name": "syncthing", "status": "started", "user": "me", "exit_code": 0}]
                         # oldservice: a service of a formula that is being upgraded (it keeps running)
                         + ([{"name": "jq", "status": "started", "user": "me", "exit_code": 0}]
                            if "oldservice" in AFTER else [])))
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
    st["brew_done"] = sorted(done)
    save(st)
    sys.exit(rc)


TS = os.environ.get("FAKE_SSH_TS", "").split(",")


def ts_auto() -> str:
    return "1" if st.get("ts_auto") else os.environ.get("FAKE_SSH_TS_AUTO", "")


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


if host in os.environ.get("FAKE_SSH_DOWN", "").split(","):
    sys.stderr.write(f"ssh: connect to host {host} port 22: Operation timed out\n")
    sys.exit(255)
if "update --yes" in script or "Tailscale update" in script:
    sys.stderr.write("fake ssh: nothing may try to update Tailscale (the Mac app has no update command)\n")
    sys.exit(64)
elif host == "laptop" and "defaults write" in script:
    tailscale_auto_on()
elif "RIVET_PW" in script and "SUDO_ASKPASS" not in script:
    password_check()
elif host == "laptop" and "upgrade --cask" in script:
    brew_apply()
elif host == "laptop" and "services list --json" in script:
    brew_check()
elif host == "laptop":
    assert "softwareupdate -l" in command
    behind = {k: [p for p in v if p["name"] not in (st.get("brew_done") or [])] for k, v in BREW.items()}
    emit({"os": f"27.2.1\n26C80\narm64\n{now}",
          "auto": "AutomaticDownload=1\nAutomaticallyInstallMacOSUpdates=1\nCriticalUpdateInstall=1",
          "tailscale": f"{'1.90.8' if 'current' in TS else TS_OLD}\n{'mas' if 'mas' in TS else 'standalone'}\nauto={ts_auto()}",
          "brew": f"bin /opt/homebrew/bin/brew\nrefreshed 1\nstamp {now - 600}",
          "brew-leaves": "ffmpeg\ngh\njq\nripgrep",
          "brew-outdated": json.dumps(behind),
          "softwareupdate": "Software Update Tool\n\nFinding available software\n"
                            "Software Update found the following new or updated software:\n"
                            "* Label: Command Line Tools for Xcode 27.3-27.3\n"
                            "\tTitle: Command Line Tools for Xcode 27.3, Version: 27.3, Size: 525423KiB, Recommended: YES, \n"
                            "* Label: macOS 27.3.1-26C91\n"
                            "\tTitle: macOS 27.3.1, Version: 27.3.1, Size: 6277347KiB, Recommended: YES, Action: restart, \n"})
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
