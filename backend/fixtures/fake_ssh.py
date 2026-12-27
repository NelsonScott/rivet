#!/usr/bin/env python3
"""Stand-in for `ssh` (RIVET_SSH_BIN) for Other machines: plays three boxes by host name, so the
real backend/machines.py runs end to end (argv, the quoted script, sections, exit codes) without
a network. Nothing is executed: the script argument is only checked for the kind it belongs to.

    laptop                  a Mac: Tailscale.app behind, macOS + Command Line Tools waiting, Homebrew
    pi@raspberrypi.local    a Debian box that patches itself nightly; nothing waiting
    nas                     does not answer (No route to host), unless FAKE_SSH_UP names it: then a
                            Debian box with a package its nightly run left behind
    backup@vault            refuses the key (Permission denied)
    `-G host`               prints the "hostname" line `ssh -G` would (laptop: a tailnet name)

FAKE_SSH_LOG=<file> appends one line per call (QA reads it), and `APPLY <what> <args>` for a write.

Applying (2026-12-27 b, backend/machines_apply.py). The apply scripts "work" against a small state
file, FAKE_SSH_STATE=<json file> (what has been upgraded, when the Tailscale update started), so the
next read shows what a real machine would. The story per tool:

    FAKE_SSH_BREW   ok (default) | partial (ffmpeg fails to build, the rest upgrade) | fail (locked)
                    | cask (the app fails alone: "Operation not permitted", macOS will not let ssh
                    replace it) | git (gh fails: git cannot read the user's config over ssh)
    FAKE_SSH_TS     ok (default: the link drops for FAKE_SSH_TS_DOWN_S, default 3 s, then answers on
                    the new version) | never (it never answers again) | stuck (answers, still old)
                    | stopped (back on the new version, but BackendState stays Stopped)
    FAKE_SSH_APT    ok (default) | nosudo (sudo wants a password) | dpkg (docker-ce fails to configure)
    FAKE_SSH_AFTER  what is off AFTER an upgrade, comma separated: service (a Homebrew service that
                    ran before now says error) | link (ffmpeg has broken links) | missing (a
                    dependency went missing) | slow (the link test never finishes) | noservices
                    (brew services gives no list) | unit (a unit fails after apt) | reboot (apt
                    leaves a restart waiting)
    FAKE_SSH_SLOW   seconds to sleep per output line (app QA: the run is visible)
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
TS_NEW, TS_OLD = "1.90.8", "1.90.2"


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


def ts_version() -> str:
    """What Tailscale.app reports now: the new version once an `ok` update has had its restart."""
    t = st.get("ts_started")
    return TS_NEW if t and os.environ.get("FAKE_SSH_TS", "ok") in ("ok", "stopped") else TS_OLD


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
                          {"name": "syncthing", "status": "started", "user": "me", "exit_code": 0}]))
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


def ts_down() -> bool:
    """Is the laptop off the tailnet right now (the update is restarting the VPN client)?"""
    t, story = st.get("ts_started"), os.environ.get("FAKE_SSH_TS", "ok")
    if not t or story == "stuck":
        return False
    return story == "never" or time.time() < t + float(os.environ.get("FAKE_SSH_TS_DOWN_S") or 3)


def brew_apply() -> None:
    kind, names = ARGS[0], ARGS[1:]
    assert kind in ("formula", "cask") and names, ARGS
    known = {p["name"] for p in BREW["casks" if kind == "cask" else "formulae"]}
    note("brew")
    say("@@RIVET begin")
    story = os.environ.get("FAKE_SSH_BREW", "ok")
    if story == "fail":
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
        if story == "partial" and n == "ffmpeg":
            say("==> Upgrading ffmpeg")
            say("Error: ffmpeg 9.1_1 did not build")
            rc = 1
            continue
        if story == "git" and n == "gh":
            say("==> Fetching gh")
            say("fatal: unable to access \"/Users/me/.config/git/config\": Operation not permitted")
            say("Error: Failure while executing; `git fetch --force origin` exited with 128.")
            rc = 1
            continue
        if story == "cask" and kind == "cask":
            say(f"==> Upgrading {n}")
            say(f"Error: Failure while executing; `/bin/mv /Applications/{n}.app` exited with 1: Operation not permitted")
            rc = 1
            continue
        say(f"==> Upgrading {n}")
        say(f"==> Pouring {n}.arm64_sequoia.bottle.tar.gz" if kind == "formula" else f"==> Moving App to /Applications/{n}.app")
        done.add(n)
    st["brew_done"] = sorted(done)
    save(st)
    sys.exit(rc)


def apt_apply() -> None:
    assert ARGS and "sudo -n true" in script, ARGS
    note("apt")
    say("@@RIVET begin")
    story = os.environ.get("FAKE_SSH_APT", "ok")
    if story == "nosudo":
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


if host == "laptop" and ts_down():
    sys.stderr.write("ssh: connect to host laptop port 22: Operation timed out\n")
    sys.exit(255)
elif host == "laptop" and "upgrade --cask" in script:
    brew_apply()
elif host == "laptop" and "services list --json" in script:
    brew_check()
elif host == "laptop" and "update --yes" in script:
    assert "nohup" in script and not ARGS, ARGS
    note("tailscale")
    say("@@RIVET begin")
    st["ts_started"] = time.time()
    save(st)
    say("Started. Its output goes to /var/folders/zz/T/rivet-tailscale-update.log")
elif host == "laptop" and "@@RIVET version" in script:
    assert "update --yes" not in script
    emit({"begin": "", "version": ts_version(),
          "status": json.dumps({"Version": ts_version(), "BackendState": "Stopped" if os.environ.get("FAKE_SSH_TS") == "stopped"
                                and st.get("ts_started") else "Running", "Self": {"Online": True}}),
          "log": "Downloading https://pkgs.tailscale.com/stable/Tailscale-latest-macos.zip\n"
                 + ("Update complete" if ts_version() == TS_NEW else "Verifying the download...")})
elif host == "laptop":
    assert "softwareupdate -l" in command
    behind = {k: [p for p in v if p["name"] not in (st.get("brew_done") or [])] for k, v in BREW.items()}
    emit({"os": f"27.2.1\n26C80\narm64\n{now}",
          "auto": "AutomaticDownload=1\nAutomaticallyInstallMacOSUpdates=1\nCriticalUpdateInstall=1",
          "tailscale": f"{ts_version()}\nstandalone",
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
