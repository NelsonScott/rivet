# Rivet: agent notes

A Fedora update app for GNOME: one list for dnf, Flatpak and firmware, each update
rated green / yellow / red with a one-line reason, plus the other software on the
box (npm, pipx, uv, cargo, GNOME extensions, Home Assistant, containers). The
contract between the parts is `CONTRACT.md`; read it before changing a file format,
a bridge command or an event.

## Stack

- Backend: Python 3 stdlib only (`backend/`), plus PyGObject for dnf5daemon (D-Bus)
  and libflatpak. CLIs `rivet-collect`, `rivet-apply`, `rivet-doctor`; hourly
  `rivet-collect.timer` (systemd user unit) writes `~/.local/state/rivet/state.json`.
- App: GTK4 + WebKitGTK 6.0 via PyGObject (`app/rivet_app.py`), the page is plain
  HTML/CSS/JS in `app/ui/` (no build step). App id `xyz.scottnelson.Rivet`, launcher
  `rivet-updater`.
- Shell extension `shell-ext/rivet@scottnelson.xyz`: top-bar badge (GNOME Shell 50).
- AI: the Claude Code CLI (`claude -p`) on the user's subscription, never an API
  key. Triage, "what is this" lines and Fix it all degrade to nothing when `claude`
  is missing.
- Root only through dnf5daemon's polkit action, flatpak-system-helper, and `pkexec`
  for three named cases (akmods retry, a Fix it root step, a held rollback).
  `test_abuse.Privilege` pins the call sites.

## Commands

```sh
cd backend && python3 -m unittest discover -s tests     # backend, ~30 s
python3 app/selftest.py                                 # the bridge, no window
python3 app/qa/looks-contrast.py                        # look tokens >= 4.5:1
timeout 900 dbus-run-session -- bash app/qa-e2e.sh /tmp/rivet-e2e [scenario ...]   # real app, nested headless shell
./install.sh && app/install.sh                          # user scope install (no sudo)
rivet-updater --demo                                    # serves app/ui/sample-state.json when there is no state
```

## Testing

One entry point, three tiers by cost. Small before every commit, medium before merging,
heavy before a release.

```sh
scripts/test.sh small    # 953 backend tests (one process per module, in parallel) + look contrast
scripts/test.sh medium   # bridge selftest, the real app and the shell extension in nested headless shells; the backend tests in one process
scripts/test.sh heavy    # this machine's own state.json; RIVET_HEAVY_LIVE=1 adds the live-session paint check
scripts/test.sh all      # small, then medium, then heavy; stops at the first tier that fails
scripts/test.sh list     # what is in each tier, with counts
```

| tier | needs | measured (2026-12-24, 32 cores) |
|------|-------|----------|
| small | `/usr/bin/python3` with python3-rpm. No network, window or GPU | 11 s (was 43 s as one `unittest discover`) |
| medium | PyGObject, GTK4, WebKitGTK 6, gnome-shell, dbus-run-session. Fakes only, scratch HOME | 283 s (was 1210 s serial); e2e alone 240 s (was 1102 s) |
| heavy | `~/.local/state/rivet/state.json` from a real collect; a live GNOME session for `qa-render.sh` | not timed |

- CI runs every backend module in ONE process (`unittest discover`), small one process per module. The two differ:
  in one process the backend's folders are fixed by the first module that imports it, while `os.environ` holds what the
  last module wrote, so a test that starts `rivet_apply.py` must hand it the folders its own process uses
  (`test_machines_apply.Base` does). CI was red for three days on this without anyone looking (2026-12-27 to 30).
  Medium now runs the one-process way too (`backend-one`), and after a push: `gh run list --branch main --limit 1`.
- The runner uses `/usr/bin/python3` (override: `RIVET_PYTHON`). A uv or pyenv python first on
  PATH has no `rpm` and no `gi`: `test_apply.VerifyTest.test_epoch_zero_and_newer_than_planned`
  fails under it and the app cannot start.
- Medium and heavy force Mesa's software renderer so a test run never takes graphics memory
  (`RIVET_TEST_GPU=1` turns that off). Logs and PNGs go to `~/.cache/rivet-test/<run>`
  (`RIVET_TEST_OUT`), not `/tmp`.
- `app/qa-e2e.sh` runs 4 nested shells side by side (`QA_JOBS`, `RIVET_E2E_JOBS` through the
  runner); `looks` alone takes about 225 s and sets the floor. Medium runs the selftest beside it,
  and the small shell runs too when 48 inotify instances are free (otherwise after it, two at a
  time: the 283 s above was measured that way, on a box with 14 free).
- Every script that starts a nested shell sources `app/qa/nested-shell.sh` and calls
  `qa_mask_services` first: portals, gvfs, evolution and the file indexer stay off the private bus
  (they cost about 10 inotify instances a session and would index the real HOME).
- The window and the page under stress (2026-12-30): e2e `flood`, `frozen*`, `window*`, `big*`, `buttons*`, `small`
  (`WINDOW_SCENARIOS`). They get `qa/driver-lib.js` and a real mouse and window manager from outside the page
  (`qa/hands.py`, a shell extension in the nested shell); a console error fails them. A new button must change something
  or ask for something when pressed, and say why (a title) while it is grey, or `buttons*` fails. `QA_APPDIR=<checkout>/app`
  runs any scenario on another version. With `RIVET_QA_JS` set, Restart now never reaches logind.
- Time limits in those scenarios follow the PC (2026-12-30, `within` / `pace` in `qa/driver-lib.js`): three real clicks on
  a plain page laid over the window, plain work, and how long a process outside waits for a core give a factor. The limit is
  multiplied by it, never by more than 5, and printed (`grep -h "pace,\|limit" app-*.log`). On a quiet PC the strict limit
  stays. A page made 0.35 s slower at every paint failed `big-stop` and `flood` at load 20 to 30; at x5 a slowdown of 0.7 s can pass, so
  look at a run on a quiet PC before a release. Never sleep and then compare: `settled()` waits until a value stops changing.
  A scenario ends when its work has ended, or the idle rule (30 ticks in 3 s) counts what is left.
- Start a run in the background with `setsid`, not `nohup`: under `nohup` the hang-up signal is ignored and
  `test_machines_password.RealShell` fails (0 instead of 129).
- Known red on 2026-12-24, both older than the tiers: e2e `looks` (the "AI" tag is 4.19:1 in Nord
  dark) and e2e `abuse-noclaude` (the check `!/restart/i` meets "No restart needed.").
- Small gives every test module a scratch `RIVET_STATE_DIR` / `RIVET_CONFIG_DIR`; a module run
  by hand must set its own before importing the backend (see the top of `test_apply.py`).
- The selftest's two file-monitor checks need a free inotify instance. On a box at
  `fs.inotify.max_user_instances` they fail; the runner prints a note when that is the case.

## Speed

`scripts/perf.sh` (about 3 min, fixtures only, nested headless shells) prints start-up, page
work on a 300-update day, scrolling, memory, idle CPU and the backend on a fixture; `--compare baseline`
shows the change against `docs/perf/baseline.json`, `--save NAME` writes a new one. Baseline
2026-12-27: list on screen 614 ms after launch, a 300-update render 10 ms, a click 23 ms, 216 MB,
idle CPU 0, scrolling 60 frames a second. The real collector is not in it (dnf5, flatpak, the
network; 2.2 s typical in `collect.log`, 15 s when new updates go to the model).

Scrolling (`scroll_*`) turns a real wheel in the nested shell and reads when the compositor showed
each frame. The default run (software, 1280x860) only guards the page. What GTK does with WebKit's
frames shows on the graphics card alone, so after touching the launcher, or a GTK / WebKitGTK / driver
update, run (30 s, some graphics memory):

```sh
RIVET_TEST_GPU=1 RIVET_PERF_ONLY=scroll scripts/perf.sh --compare baseline-gpu   # 4K at 125%
```

- 2026-12-27: with NVIDIA, GTK's Vulkan renderer cannot import WebKit's buffers and copied every
  frame through main memory: 24 frames a second, 48 ms to the first frame, 2 cores busy. The launcher
  now picks GTK's GL renderer there (59, 18 ms, 4 %). `GDK_DEBUG=dmabuf` shows it: "Used
  GskGLRenderer for downloading" on every frame is the bad case.
- That also moved the software baseline on an NVIDIA machine (list on screen 535 to 614 ms, 178 to
  216 MB): GL on llvmpipe instead of Vulkan on lavapipe. On the card itself start-up and memory did
  not change (measured old against new, twice).
- `scroll_first_ms` and `scroll_web_ticks` move first; frames a second stay at 60 until much later.
  `RIVET_PERF_SLOW=60` (a wheel handler that blocks 60 ms) takes the first frame from 18 to 76 ms.

## QA rules ("it compiles" is not "it works")

1. Backend tests, selftest and looks-contrast clean before any commit; CI runs the
   first two in a Fedora container (`.github/workflows/ci.yml`).
2. UI changes: run the matching `qa-e2e.sh` scenario (nested headless gnome-shell,
   scratch HOME, fake apply/collect/doctor/claude) and LOOK at the PNGs in
   `$OUT/shots`, light and dark. Never test against the live session or a real
   package transaction.
3. Every failure mode gets a fake first (`backend/fixtures`, `app/qa/fake-*.py`);
   `docs/QA-MATRIX.md` lists the scenarios and what each showed.
4. Nothing personal in the tree: `test_abuse.PersonalResidue` scans every tracked
   file. Machine-specific entries go in the git-ignored `backend/know.local.json`.

## Design notes worth knowing

- First principle (the owner, 2026-12-29): Rivet exists to make his life as easy as possible. Anything Rivet can
  run safely gets a checkbox, and a tick IS the consent: no second question behind a tick, no row that looks
  tickable and is not. What a row will do belongs in its sentence and its details, not in a panel that stops him.
  "Open it elsewhere" is a last resort: if a tool, an API or Claude Code can do the update, Rivet does it and
  watches it come back. The one standing exception is macOS itself on a Mac (it restarts that machine).
  Safety comes from what Rivet does around a run (order, checks before and after, a clear result), not from friction.

- `state.json` is additive: readers ignore unknown groups, flags and message types.
  Every write is tmp + fsync + rename.
- Risk colour is deterministic first (`backend/rules.py`); the model may raise a
  colour, never lower it.
- The list never waits for the model: rivet-collect writes state.json, then asks, then
  `update_state` patches the rows on disk (2026-12-24, `test_collect_triage`, e2e `triage-late`).
- Kernel + akmod-nvidia: Rivet waits for the module build and verifies it before it
  offers a reboot (`kmod_verified`).
- Other software rows are rebuilt from state.json on apply; the UI never sends a
  command line. Containers that hold data never get an Update button.
- Home Assistant core (2026-11-10, `backend/ha_core.py`): its release notes are read and
  judged against the integrations in use (patch/monthly in code, the model may only raise);
  installing needs `--confirmed`, checks the config, waits out the restart, never runs in a
  safe-ones batch and runs last in a ticked one, only HA OS after it.
  QA: `backend/fixtures/fake_ha.py`, e2e `other-hacore` / `other-hacore-none`.
- Home Assistant OS, the supervisor, device firmware (2026-12-29, `backend/ha_system.py`): Install in HA and a
  checkbox wherever the entity has the INSTALL feature (without it: Open). No question, not even for a major; the
  row's `reason` says what it costs. Judged only by the entity's `installed_version` read back once Home Assistant
  is RUNNING. End of a batch: firmware, supervisor, core, OS (`lanes.HA_LAST`, the only
  copy). The supervisor's entity can lag 5 min behind, so do not shorten its wait. NOT proven on a real Home
  Assistant. QA: `FakeHA(story, kind="os")`, `test_ha_system`, selftest "HA core", e2e `other-haos`.
- A newer Fedora (`backend/release.py`) is one unticked dnf row; rivet-apply only
  downloads it, last; `--release-reboot` is the one command that restarts the machine.
- Other machines (2026-12-27, `backend/machines.py`): the boxes in `~/.config/rivet/machines.json`
  (ssh alias, label, kind mac | debian) are read over ssh on every check, one fixed script each, key
  login only, no root, nothing installed; `test_machines.ReadOnly` audits the scripts. The one refresh:
  `brew update` when Homebrew's list is over 20 h old, or 10 min on `rivet-collect --fresh` (what the
  app's Check now runs); its exit code is ignored, the list's age is read after. Homebrew and
  apt are ONE row each with members; an unreachable machine keeps its last rows a week. Rows carry
  `risk` + `reason`, and their action is Copy or nothing unless the machine has `"apply": true`.
  QA: `backend/fixtures/fake_ssh.py`, e2e `other-machines`.
- Updating another machine (2026-12-27 b, `backend/machines_apply.py`), OFF by default: only
  `"apply": true` (a real bool) in the machine's machines.json entry gives its Homebrew
  and apt rows `action: "update"`. `rivet-apply --other-update machine:<id>:<thing>`
  rebuilds everything from state.json AND machines.json (host from the config, names through one
  strict pattern, four constant scripts with the names as quoted arguments), streams the output, then
  reads the machine again with the collector's script and judges per package by that. macOS, a
  restart, a release upgrade, dpkg repair and anything that reboots are refused (exit 2, nothing
  sent); `test_machines_apply.WriteCommands` pins every write line. apt needs passwordless sudo on
  the other box (`needs_you` otherwise); nothing on this PC escalates (`test_abuse.Privilege`).
  Tailscale is never updated (2026-12-27 c): on macOS `Tailscale update` answers "not supported on
  this platform" and exits 0, so that path was removed; `self_installs` comes from one
  `defaults read` and decides whether there is a row at all (next note). After every update a
  read-only check (`after_check`: services still started, nothing missing, no broken links /
  dpkg consistent, no newly failed unit): a problem makes the row "Updated, but
  ..." in yellow and nothing is repaired or rolled back. `"hold_when_unwell": true` refuses while
  health.json lists a check or the last state.json is an error. Machine rows with Update can be ticked for
  Update now (2026-12-29, gone for two days in r): side by side with the rest, `--confirmed` for a yellow
  one because the tick was the consent; the bridge asks each machine's password once before anything runs. Never in the safe set.
  QA: `fake_ssh.py` stories (`FAKE_SSH_BREW` / `_APT` / `_AFTER`), selftest "other machines",
  e2e `other-machines-apply`.
- Tailscale on a Mac (2026-12-27 f, `backend/machines_tailscale.py`): no row while the app updates
  itself (`self_installs`), until it has been behind 14 days (`machines-tailscale.json`, advice like
  machines-left.json); off + `"apply": true` = one button, `action: "turn_on"` (a setting, so never
  ticked, batched or safe): one constant `defaults write`, judged by reading it back. NOT proven on a
  real Mac: that the updater then installs by itself, which is what the 14 days are for.
  QA: `fake_ssh.py` `FAKE_SSH_TS`, e2e `other-machines-tailscale`.
- What could not be updated on another machine (2026-12-27 e, `backend/machines_left.py`): after a
  Homebrew / apt run rivet-apply writes `machines-left.json` (machine, thing, package: the version
  tried, one plain reason, when) from what the second read says is still behind. The collector marks
  those members `stuck` while the SAME version is on offer: not in Update, not in the colour or the
  confirmation, listed last; all stuck = no Update, "Needs you at <label>". A newer version, the
  package no longer behind, or 30 days drops an entry. The file is advice: broken or missing means
  nothing is stuck, and it can only take packages out of a run. A run cut off or disconnected
  records nothing; a run where nothing went in and the tool failed records only "Homebrew disabled
  it" / "its installer asks for the Mac's password". By hand, run a test module only with scratch
  `RIVET_STATE_DIR` AND `RIVET_CONFIG_DIR`: `test_abuse` otherwise opens the real machines.json.
- That machine's password (2026-12-27 h, `backend/machines_password.py`): a step that needs root on
  another machine asks for its password in a native GTK box (`PasswordBox`, never the page), sends it
  over stdin only (`rivet-apply --password-stdin`, ssh's stdin, a FIFO for `sudo -A`), tries it once
  first and forgets it. Packages that only wanted the password are `password: true`, not `stuck`. A new
  write step gets it by running through `machines_apply.remote()` and ending with `needs_password: true`.
  The helper's trap stops the shell that holds the password twice, before and after the folder goes (2027-01-01): a
  shell that has only just started loses the first TERM (dash: 72 of 200 runs of a step that ends at once).
  QA: `test_machines_password` (canary scan, line pins), selftest "machine password", e2e
  `other-machines-password`.
- Apple's updates on a Mac (2026-12-27 k, `backend/machines_apple.py`): a `su-` row that needs no restart
  has Update, always with the Mac's password; one label, one quoted argument. `softwareupdate` exits 0
  for things it did not do, so its `--history` and its list decide. NOT proven on a real Mac.
  QA: `FAKE_SSH_SU` stories, `test_machines_apple`, e2e `other-machines-apple`.
- macOS itself on a Mac (2026-12-27 k, `backend/machines_macos.py`): `action: "restart_update"`, the only
  thing that restarts another machine; always confirmed, never ticked. The run ends `restarting` and
  `machines-restart.json` lets the next checks say restarting / at its login screen / back on X. The owner's
  password goes to `--stdinpass` WITHOUT a newline. No "tonight" (it would keep the password for hours).
  NOT proven on a real Mac. QA: `FAKE_SSH_MACOS`, `test_machines_macos`, e2e `other-machines-apple`.
- Homebrew packages that can only be removed (2026-12-27 g, `backend/machines_remove.py`): a leftover
  (behind or disabled, installed as a dependency, unused) goes with the row's Update, alone it is
  "Clean up"; a package of yours Homebrew disabled gets Remove (`--other-remove machine:<id>:brew
  --package cask:<name> --confirmed`). Plain `brew uninstall`, never forced, looked at again right
  before, judged by `brew info` after. Every script that writes needs `HOMEBREW_NO_AUTOREMOVE=1`:
  without it brew removes all other unneeded formulae too. "Needs you at" only where
  `machines_left.at_machine` says being there helps. A removal the machine stops on its password ends
  `needs_you` + `needs_password`; the app then asks and runs the same Remove / Clean up again with it. QA: `FAKE_SSH_OLD` / `FAKE_SSH_REMOVE`, `test_machines_remove`, e2e
  `other-machines-remove`.
- Version (2026-12-27 j, `backend/app_version.py`): the only place that works it out; `identity()` (file
  reads, at load and on focus) and `describe()` (words, runs `git rev-list --count` on THAT commit). The
  number is spec/metainfo version + commit count, nothing to bump per commit. Restart Rivet execs the
  launcher on disk; anything new that runs a child process belongs in `Bridge.restart_blocker`.
  A page that is loaded again comes from disk, the window's own code does not (2026-12-30 d): when the code on disk has
  moved, `Bridge.page_died` restarts Rivet instead of loading it, or queues that restart behind whatever runs.
  QA: `test_app_version`, selftest "version", e2e `newer` (a scratch checkout, a real restart), `newer-died`.
- Fix it on another machine (2026-12-27 i, `backend/machines_fix.py`): Homebrew rows only, on a click.
  `brew_after` lists what is off by kind (`after_check.fix`), `mark()` turns that into `can_fix`
  (`steps` | `claude`), the only thing the page and the bridge look at. Rivet's own steps come first
  (install missing, link, restart services that ran before), then a second look decides "Fixed"; Claude
  gets only the rest, through `other_fix.py`. A stray file in a link's way is moved to
  `~/moved-by-rivet/<date-time>/` there, never deleted. An install that wants
  the password ends `needs_password` and runs when a click brings it; a root service is "needs you at", no
  password. An open problem stays on the row (`still_open`, called by `machines.check_one`) until the
  read-only look finds it gone; a silent machine keeps it. It also outlives a Clean up / Remove (`MR.finish`)
  and brings back a row `rows_brew` would hide. New write lines are pinned in `test_machines_fix.WriteCommands`; the link script
  runs for real in `TheLinkScript` (stub brew). `RIVET_CLAUDE_BIN`, when set, decides whether Claude is
  there: a QA run that forgets it on a box with Claude Code would call the real one.
- Routine work on another machine (2026-12-27 s, `backend/machines_routine.py`, OFF until `"routine": true` next to
  `"apply": true`): `rivet-routine.service` runs `rivet-apply --routine` after each hourly check
  (`OnSuccess=`, a new unit: `./install.sh` once). It is `machines_apply.run` without the click, so a new kind of row or
  package that must not go in unattended belongs in `split()` / `plan_routine()` / `refusal()` (a yellow Homebrew row is split: a major jump
  waits, with what it uses, because brew upgrades outdated dependents along; member field `uses`); anything unknown means
  "nothing this time". `test_machines_routine.ItDoesNot` has one test per reason. `run_lock.py`: every rivet-apply run holds
  the lock shared, the routine exclusively. An update now runs machines_fix's own steps itself (`after_update`: no Claude, no root, no
  password). "Keep it" = `machines-kept.json` (`machines_keep.py`), row status `kept`. What was done, clicked or not, goes through `Recorder` into
  `machines[].changed`. Anything that patches state.json does it inside `common.state_lock()`.
  QA: `FAKE_SSH_LESS=ffmpeg` (a green row) / `_DEPENDENTS` / `_NOUSES` / `_ATWORK` / `_WHO` / `_POWER` / `_BUSY`, selftest "Keep it", e2e `other-machines-routine`.
- The redesign of Other machines, the page (2026-12-27 r, `app/ui/app.js` from "Other machines, redesigned",
  CONTRACT.md top): a machine row is a dot, a name, ONE sentence, ONE button (`mgKind` decides which, from the
  row's data, never from its id); what wants nothing is words in a foot line (`mgSplit`), not a row. `reason`
  is short and `detail` holds the long text (`backend/machines_words.py`, a hook at the end of
  `machines.check_one`): a new machine row with a long reason gets its sentence THERE, and tests read
  `detail or reason`. A key and "…" on a button = it asks for the password; no sentence says so. A machine row's
  checkbox (2026-12-29, `ewTickable` / `other_tickable`, the same rule twice) sits left of the dot, `mgTicks` decides the
  column for all machine cards at once; a tick never opens a panel. A run's outcome is the row's sentence and
  goes when `elsewhere.checked_at` changes (a fixture that keeps it constant keeps results forever). The
  removal of ONE package lives in that package's row (`mgPkgRun`). Restart Rivet queues behind a run
  (`restartApp {when_done}`, `_restart_tick`, `version.queued`). The routine question, "What changed" and
  Keep it read `machines[].routine / changed / working` and send `machineRoutine` / `machineKeep`.
  A row patched outside the collector gets its short sentence in `elsewhere_apply.patch_state`; code that rewords
  a finished row calls `machines_words.whole_again` first (Keep it does). The question is asked only on a machine
  with `apply` and something Rivet could do. A Mac that restarts is a foot line with a spinner; one that waits at
  its login screen is a row (it wants you).
  QA: `test_machines_words`, selftest "queued restart", e2e `other-machines*`, `other-machines-page` (the real
  bridge on the fixtures of `other-machines-routine`, every answer a click), `newer` (`FAKE_APPLY_SLOW` keeps a
  run long enough).
- Local actions (2026-12-29, `backend/local_actions.py`, `docs/LOCAL-ACTIONS.md`): the owner's own script behind a
  row Rivet cannot run (`local-actions.json` in RIVET_CONFIG_DIR; no file = nothing changes). `offer()` runs after
  `decide_action` and only over `open` / `copy` / null, so a new kind of row that must never get one belongs in
  `eligible()`. The run believes neither the page nor state.json about what to start; exit 0 is a claim that the
  collector's own check judges, 75 = needs you. `before` is asked by the bridge when the row's turn comes
  (`_local_ask`), never by the tick; only Continue becomes `--confirmed`. Local rows run last in a batch. The scripts
  themselves are private and never go in this repo.
  QA: `backend/fixtures/local-action.sh` (one story per run), selftest "local actions", e2e `other-local`.
- Side by side (2026-12-30, `backend/lanes.py` = the plan, the run engine in `Bridge`, CONTRACT.md top): Update now runs
  one lane for this PC, one per machine, one for Home Assistant, then the owner's scripts; one `rivet-apply` process at
  a time in each. The bridge owns the run and the page only paints `run` messages, so never drive a next step from
  the page, and never keep something only the page knows. A new kind of row gets its lane in `lanes.lane_of`; anything
  that must wait for everything asks `Bridge.busy`. Anything two processes may write goes inside `common.state_lock()`
  (not re-entrant). A failed system update holds this PC's rows and the scripts, not the other machines. "lane" is never
  shown. `lanes.SHAKES` (b) is the list of packages whose update makes machines and Home Assistant wait for its end: a
  package that restarts the network, or that ssh or rivet-apply need to start, belongs there with its words and a line in
  `test_lanes.FAMILIES`. Whatever fails before the first process goes through `_run_drop`; a bug in `_lane_step`
  ends its row, not the run (selftest `never_stuck`). NOT proven on real machines: a dnf run that updates ssh, NetworkManager or Python while another lane works.
  A machine that ssh cannot connect to yet is waited for, about a minute, before a row's first step (c, `machines_apply.wait_for_link`:
  one printf, before the password is tried, never ends a run). Tests that play a machine that is off set the wait to 0
  (`test_machines_apply.Base`); a QA script that starts rivet-apply against one sets `RIVET_MACHINE_LINK_S=0` or it waits a minute.
  QA: `test_lanes` (three writers at once), selftest `side_by_side`, e2e `other-lanes-after`, `other-lanes` (`qa/lanes-times.py` prints
  both times; `kill -9` on the page half way).
- Who needs a package, and the leftovers (2026-12-30 d, `backend/rpm_facts.py` reads, `leftovers.py` has every rule,
  `in_use.py` what runs right now, `leftovers_apply.py` removes and puts back; CONTRACT.md "Leftovers"): facts from the rpm database, never the model, never
  "you never use this". A new reason to leave a package alone goes in `leftovers.FAMILIES` / `why_stays()` / `_work_out()` with its test in
  `test_leftovers.ItStays`; unknown means it stays. What runs, which services are on and the wallpaper (e) are read fresh at
  every check and right before dnf, never from `rpm-facts.json`; a made-up PC brings its own (`facts["machine"]`), and
  `test_leftovers.Base` fails a test that reads this PC's. A package with a command or a launcher is a program: only
  "Remove it too" (`leftovers-programs.json`, broken = no) puts it in the tick. Only its own tick removes (`leftovers:dnf` in the plan): keep it out of
  every bulk select, the counts and the routine. The transaction is refused unless it is exactly the planned names, and the
  rpm database says what happened. A leftover that uses one that stays, stays too: dnf5daemon always takes a removed package's
  own unneeded dependencies along and an unprivileged session cannot turn that off. A test or QA script that starts the real
  collector sets `RIVET_NO_LEFTOVERS=1` (or `RIVET_RPM_FACTS`), or it reads this PC's database (small went from 50 to 248 s).
  NOT proven on a real PC: the daemon's removal and put-back themselves.
  QA: `fixtures/fake_leftovers.py` (`Box`, one knob per story), `test_leftovers`, selftest "leftovers", e2e `leftovers`.
- Looks (`app/ui/looks/`) only re-point CSS custom properties; see its README.
