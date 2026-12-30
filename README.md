<div align="center">

<img src="app/ui/rivet-icon.png" width="96" alt="">

# Rivet

**Updates for Fedora GNOME, with a reason next to each one.**

[![CI](https://github.com/NelsonScott/rivet/actions/workflows/ci.yml/badge.svg)](https://github.com/NelsonScott/rivet/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/NelsonScott/rivet)](https://github.com/NelsonScott/rivet/releases/latest)
[![COPR build](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fcopr.fedorainfracloud.org%2Fapi_3%2Fpackage%3Fownername%3Dscottnelson%26projectname%3Drivet-updater%26packagename%3Drivet-updater%26with_latest_build%3DTrue&query=%24.builds.latest.state&label=copr&color=blue)](https://copr.fedorainfracloud.org/coprs/scottnelson/rivet-updater/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

<img src="docs/screenshot.png" width="840" alt="Rivet listing pending updates: openssl marked security, the kernel and NVIDIA driver marked reboot and rebuild, Flatpak runtimes blocked while Steam runs">

<sub>Demo data</sub>

</div>

Rivet replaces GNOME Software for updates. It shows every pending dnf, Flatpak and
firmware update in one list, says in one line what each one does, and colours it
green, yellow or red so you know which ones to read before you click. It also keeps
an eye on the software GNOME Software never sees.

## Features

- One list for dnf, Flatpak and fwupd, checked hourly by a user timer, with a top-bar
  badge when something is waiting.
- Each update rated green / yellow / red by fixed rules (security advisories,
  kernel, drivers, runtimes), with a short plain reason drawn from the release notes.
- Kernel plus NVIDIA akmod updates wait for the module to build and verify it before
  a reboot is offered, so you do not restart into a black screen.
- Flatpak runtime updates are held while Steam is running, and a Flatpak you pinned
  with `flatpak mask` can be tried again safely and rolled back if it breaks.
- Other software: stale npm, pipx, uv and cargo tools, GNOME extensions, AppImages,
  containers and Home Assistant updates, each with what it is and who uses it.
- Other machines: a Mac or a Debian box you can reach over ssh gets its own short list
  (macOS and Homebrew updates, the Tailscale app, apt packages, a restart that is
  waiting, whether the box patches itself), each rated like the rest. Read-only unless
  you switch updating on for a machine: then Rivet can run its Homebrew and
  apt updates over ssh, and checks afterwards that things still work.
- A Home Assistant core update has its release notes read first: every breaking change
  between your version and the new one is checked against the integrations your Home
  Assistant uses, and installing it checks the configuration, takes a backup and waits
  for Home Assistant to come back on the new version. Home Assistant OS, the supervisor
  and device firmware install from their row too, wherever Home Assistant can do it: Rivet
  waits out the reboot and checks that the new version runs.
- Each system package says what it is and what needs it. The packages nothing needs any
  more are one row you can tick to remove: exactly those or nothing, and you can put them
  back for 30 days. What a running program uses stays, and a program you may be starting
  yourself goes only when you say so. Nothing is guessed, and Rivet never ticks it for you.
- When a run fails, Fix it asks Claude Code to look at the logs and propose a fix you
  approve step by step.
- A new Fedora release shows up as one more row, unticked, with a note on which of your
  repos do not have builds for it yet. Tick it and Update now runs it last: downloads the
  release while you keep working, then asks before restarting into the installer.

## Install

### COPR (Fedora 44, 45 and Rawhide)

```sh
sudo dnf copr enable scottnelson/rivet-updater
sudo dnf install rivet-updater
systemctl --user start rivet-collect.timer    # the hourly timer, now (otherwise from your next login)
systemctl --user start rivet-collect.service  # check now, once
rivet-updater                                 # or open "Rivet" from the app grid
```

For the top-bar badge, log out and back in once (GNOME Shell only sees a newly installed
extension after that), then run `gnome-extensions enable rivet@scottnelson.xyz`.

The package enables the hourly `rivet-collect.timer` for every user through a
systemd preset. The app lives in `/usr/share/rivet`, the CLIs (`rivet-updater`,
`rivet-collect`, `rivet-apply`, `rivet-doctor`) in `/usr/bin`.

### From source (user scope)

```sh
sudo dnf install git python3-gobject python3-rpm gtk4 libadwaita webkitgtk6.0 \
    flatpak flatpak-libs dnf5daemon-server polkit desktop-file-utils gtk-update-icon-cache
git clone https://github.com/NelsonScott/rivet && cd rivet
./install.sh          # CLIs in ~/.local/bin, the hourly user timer
app/install.sh        # the app: launcher, desktop entry, icon
rivet-updater         # or open "Rivet" from the app grid
```

Only the `dnf install` line needs sudo; everything else lands in your home directory.
The top-bar badge is the GNOME Shell extension in `shell-ext/rivet@scottnelson.xyz`:
copy it to `~/.local/share/gnome-shell/extensions/`, log out and back in, then
`gnome-extensions enable rivet@scottnelson.xyz`. A from-source install in
`~/.local/bin` takes precedence over the RPM's `/usr/bin` CLIs.

To build the RPM yourself: `packaging/rpm/make-srpm.sh` writes a source RPM to
`packaging/rpm/out/`, then `rpmbuild --rebuild` it (or `mock`).

If you use Rivet, turn off GNOME Software's automatic update downloads (Software,
Preferences, Automatic Updates off; or `gsettings set org.gnome.software
download-updates false`) so the two do not race for the same transactions.

## Requirements and privacy

Fedora 44 Workstation (GNOME, Wayland). Stock Workstation already has nearly all of
the `dnf install` line above; `fwupd` (firmware), `mokutil` (Secure Boot state) and
`libnotify` are used when present. The app icon ships pre-rendered, so installing
needs no image tools.

What it reads: the dnf metadata and rpm database, `flatpak` remotes and masks,
`fwupd`, Secure Boot state (`mokutil`), and for Other software the version lists of
the tools you have installed (npm, PyPI, crates.io, extensions.gnome.org, Docker Hub,
quay.io). It writes only under `~/.config/rivet` and `~/.local/state/rivet`. The
page loads nothing from the web: its fonts (Manrope, Inter) ship with the app.

What needs root, and why: installing packages goes through dnf5daemon's own polkit
prompt, once per run, the same as GNOME Software. `pkexec` is used for three things
only: retrying an NVIDIA akmods build that lost the rpm lock, a root step of a Fix it
plan you approved, and rolling back a pinned Flatpak. The machine restarts only when
you press Restart and confirm.

Optional parts, shown only when present:

- **Claude Code**: see below.
- **Home Assistant**: create a long-lived access token (your Home Assistant profile,
  Security tab) and put it in `~/.config/rivet/ha.env`, readable only by you:

  ```sh
  install -m 600 /dev/null ~/.config/rivet/ha.env
  echo 'HA_TOKEN=paste-the-token-here' >> ~/.config/rivet/ha.env
  echo 'HA_URL=http://homeassistant.local:8123' >> ~/.config/rivet/ha.env   # only if yours differs
  ```

  `HA_TOKEN` and `HA_URL` in the environment win over the file. Without a token
  nothing about Home Assistant is shown. Rivet never logs or copies the token.
- **Other machines**: list them in `~/.config/rivet/machines.json`. `host` is what
  you would type after `ssh` (an alias from `~/.ssh/config`, or `user@host`), `kind`
  is `mac` or `debian`:

  ```json
  {"machines": [
    {"host": "laptop", "label": "MacBook", "kind": "mac"},
    {"host": "pi@raspberrypi.local", "label": "Pi", "kind": "debian"}
  ]}
  ```

  Rivet logs in with your ssh key only (it never logs in with a password and never accepts a
  new host key: run `ssh laptop` once yourself first) and runs one fixed, read-only
  script per machine at every check: no sudo, no `apt update`, nothing installed. The
  one thing it refreshes is Homebrew's own package list (`brew update`, about once a
  day and when you press Check now), so "behind" is true today. A
  machine that is asleep shows as unreachable and keeps its last list for a week.
  Without the file nothing about other machines is shown.

  Rivet changes nothing on another machine unless its entry says `"apply": true`:

  ```json
  {"host": "laptop", "label": "MacBook", "kind": "mac", "apply": true, "hold_when_unwell": true}
  ```

  Then its Homebrew and apt rows get an Update button
  and a checkbox for Update now. Update shows the exact commands first when the row is
  yellow or red, upgrades exactly the packages in the row, and shows the output as it
  comes. Some steps need that machine's password (an app with its own installer, or apt
  where `sudo` asks for one): Rivet then opens a password box, checks what you typed once,
  uses it for that one run and forgets it. It is never saved, logged or put in a command.
  Afterwards Rivet reads the machine
  again and checks that things still work (Homebrew's services still started, no
  broken links; no half-installed package or newly
  failed service). For Homebrew it puts right what it can in the same run: it restarts a
  service that ran before, links a package that is not linked, installs a missing
  dependency, then checks again. If something is still off the row says "Updated, but ..."
  and **Fix it** tries again, with Claude Code for what Rivet cannot do itself. A stray file in the way is moved to
  `~/moved-by-rivet/` on that machine, never deleted.
  Apple's own updates that need no restart (Command Line Tools, Safari) get
  the same Update, one at a time, with the Mac's password. macOS itself gets "Install and
  restart": it says what the restart means, asks for the Mac's password, and then tells you
  whether the Mac came back and on which version. Rivet offers it only while the Mac is
  plugged in, and never for a new major version. Nothing else in Rivet restarts or
  shuts down another machine, and it never puts these rows in "Update the safe ones".

  With `"routine": true` as well (the app asks once), Rivet does the routine part by itself after an
  hourly check, at most once every 20 hours: Homebrew packages that need no look first, and packages
  nothing uses any more. A new major version of something you installed waits for your click, together
  with the packages it shares with others, and so does anything that wants a password. On a Debian box it only
  acts when everything waiting is routine. It leaves the machine alone when it runs on battery, when this PC is
  busy updating, when a Mac is installing macOS or nobody is logged in there, or while a file you name exists there
  (`"busy_file": "~/.busy"`). It never installs macOS and never restarts anything but Homebrew services
  that were running. What it did is listed in the app; `"routine": false` stops it.

  `"hold_when_unwell": true` leaves that machine alone while this PC reports a problem.
  A package Rivet could not update (it did not build, for example) is remembered and not offered
  again until a newer version appears or a month has passed; the row says why, and which ones
  need you at the machine.

  Old Homebrew packages are cleaned up too: one that was only installed for something
  else, that nothing uses any more, and that is behind or dropped by Homebrew is removed
  as part of Update ("Clean up" when that is all there is). A package of yours that
  Homebrew no longer offers gets its own Remove, which asks first: it cannot be
  installed again from Homebrew. Homebrew itself refuses to remove anything in use. When the
  machine wants its password for a removal, Rivet asks for it the same way as for an update.

  Tailscale on a Mac has no update command; the app updates itself. When it is set to,
  Rivet shows nothing unless it has stayed behind for two weeks. When it is not, one
  button turns its automatic updates on (with `"apply": true`; otherwise the row says
  where to click at the Mac).

A row that Rivet has no way to install (a device whose firmware only its maker's app can
update, say) can run a script of your own: see [docs/LOCAL-ACTIONS.md](docs/LOCAL-ACTIONS.md).

## Claude Code, optional

Rivet works fully without Claude Code: the fixed rules colour every update, each one
gets a plain reason from the rules and its release notes, and every update and
rollback works the same. With the [Claude Code](https://claude.com/claude-code) CLI
installed (`claude` on PATH) and logged in, two things become available:

- **Explain and rate updates** (Preferences, off by default). When you turn it on,
  each hourly check runs `claude -p` to write a one-line reason per update (it may
  raise a colour, never lower it), and once per name a "what is this" line for the
  rows under Other software. What is sent: package names, versions, advisory titles
  and release-note excerpts, and the names of the tools listed under Other software.
  Verdicts are cached, so an unchanged list sends nothing again.
- **Fix it**, a button on a failed run. Only when you press it, `claude -p --model
  opus` (sonnet if opus has no usage left) reads that run's log, the rpm database and
  the journal with read-only tools and proposes a fix you approve step by step.

Both go through your own Claude Code login and count against your own Claude plan.
Rivet never reads an API key and never talks to Anthropic itself. With the setting
off and Fix it not pressed, nothing is sent.

## Develop

```sh
cd backend && python3 -m unittest discover -s tests   # backend tests
python3 app/selftest.py                               # the app bridge, no window
python3 app/qa/looks-contrast.py                      # colour contrast of every look
timeout 900 dbus-run-session -- bash app/qa-e2e.sh /tmp/rivet-e2e   # the real app in a nested headless GNOME Shell
```

The end-to-end suite drives the real GTK/WebKit app against fake backends and saves
screenshots; it never touches your session or runs a real package transaction.
`CONTRACT.md` describes the files and messages between the parts, and
`docs/QA-MATRIX.md` the failure scenarios the suite covers.

## License

MIT, see `LICENSE`. The bundled Manrope and Inter fonts are under the SIL Open Font
License (`app/ui/fonts/OFL-Manrope.txt`, `app/ui/fonts/OFL-Inter.txt`).
