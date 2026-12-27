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

FAKE_SSH_LOG=<file> appends one line per call (QA reads it).
"""
import json
import os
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


def debian(*, apt="Listing...", model="", reboot_cfg="", lists_h=9, run_h=6, kernel="6.12.48+deb13-amd64"):
    run = now - run_h * 3600
    emit({"os": f"Debian GNU/Linux 13 (trixie)\n{kernel}\n{now}\n{model}",
          "apt": apt,
          "stamps": f"update-stamp {now - lists_h * 3600}\nupgrade-stamp {run}\nunattended-upgrades-stamp {run}",
          "reboot": "", "kernels": kernel, "uu-config": UU_CFG + reboot_cfg, "uu-timer": "enabled",
          "uu-log": f"{stamp(run)} INFO Starting unattended upgrades script\n"
                    f"{stamp(run)} INFO No packages found that can be upgraded unattended and no pending auto-removals",
          "dpkg": ""})


if host == "laptop":
    assert "softwareupdate -l" in command
    emit({"os": f"27.2.1\n26C80\narm64\n{now}",
          "auto": "AutomaticDownload=1\nAutomaticallyInstallMacOSUpdates=1\nCriticalUpdateInstall=1",
          "tailscale": "1.90.2\nstandalone",
          "brew": f"bin /opt/homebrew/bin/brew\nrefreshed 1\nstamp {now - 600}",
          "brew-leaves": "ffmpeg\ngh\njq\nripgrep",
          "brew-outdated": json.dumps(BREW),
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
elif host == "nas" and "nas" in os.environ.get("FAKE_SSH_UP", "").split(","):
    debian(apt="Listing...\nsyncthing/syncthing 2.0.12 amd64 [upgradable from: 2.0.9]\n"
               "docker-ce/trixie 5:29.1.3-1~debian.13~trixie amd64 [upgradable from: 5:29.0.4-1~debian.13~trixie]")
elif host == "nas":
    sys.stderr.write("ssh: connect to host nas port 22: No route to host\n")
    sys.exit(255)
elif host == "backup@vault":
    sys.stderr.write("backup@vault: Permission denied (publickey,password).\n")
    sys.exit(255)
else:
    sys.stderr.write(f"ssh: Could not resolve hostname {host.split('@')[-1]}: Name or service not known\n")
    sys.exit(255)
