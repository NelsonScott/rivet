#!/bin/bash
# End-to-end QA of the real GTK/WebKit app without touching the live session.
#
#   timeout 900 dbus-run-session -- bash app/qa-e2e.sh /tmp/rivet-e2e [scenario ...]
#   QA_JOBS=1 ...    one shell, scenarios one after another in the order given
#
# QA_JOBS=N (default 4, never more than the scenarios asked for) runs N workers side by side. Each
# worker is this script again with its own runtime dir, D-Bus session and nested gnome-shell; it takes
# the next scenario, longest first, until none is left. The parent prints every scenario's block whole
# and in the order of the list, then E2E PASS / E2E FAIL. Files in $OUT: app-<sc>.log, home-<sc>/,
# driver-<sc>.js, shots/<name>.png; the shell's own log is shell.log with one worker, else shell-<n>.log
# (and worker-<n>.log for what a worker says outside a scenario).
# Every shell and app needs inotify instances, and a user has only 128 (fs.inotify.max_user_instances).
# Without one the app cannot watch state.json and a scenario checks less than it says, still green. So the
# nested session keeps desktop services nobody here uses off its bus, a worker reserves an instance for
# its next app, and the default of 4 workers drops when there is no room for them (2 instances each: bus and app).
# A scenario that ran without its monitor is named in a note at the end.
#
# Nested headless gnome-shell (same trick as shell-ext/qa-headless.sh) + the actual
# app with a scratch HOME, fake apply/collect backends, and qa/driver.js clicking
# through Update now -> result screen -> back to the list, once per scenario
# (default: ok warn fail crash held; see qa/fake-apply.py). "held" drives the Held back
# section instead (qa/driver-held.js): try -> watcher sees the game die -> rolled back;
# try the next build -> watcher sees it stay up -> kept. "doctor" drives Fix it on a failed
# update (qa/driver-doctor.js + qa/fake-doctor.py: no Claude call, no command run). "other"
# (alias "elsewhere") checks the Other software section (groups, one-line rows, badges only),
# drives its Update / Install in HA buttons against qa/fake-apply.py, then the "nothing pending"
# status strip and the trimmed hero, light + dark (qa/driver-other.js); "other-row" shoots a row
# collapsed / expanded; "other-bulk" drives "Update the safe ones (N)" (confirmation, a run with
# one failure, Stop after this one); "other-remove" drives Remove on the unused HA add-on
# (confirmation, a refused first try with the HA fallback, then the row goes; the bridge must
# have run rivet-apply --other-remove twice); "other-fix" (2026-11-01) checks containers are off by
# default, fails Alexa Media Player and drives Fix it (the real other_fix.run on canned evidence,
# qa/fake-claude.py instead of claude); "other-hacs" (2026-12-13) HACS's unaccepted warning: amber, Open HACS,
# no Fix it (the real run_ha against fake_ha.py); "other-tick" / "other-tick-fail" / "other-tick-only"
# (2026-11-10) tick Other-software rows for Update now (system run first, then the rows on the
# result screen; a failed system run keeps them ticked; only Other rows: no system run at all; the
# bridge's start order is checked in its log); "other-hacore" / "other-hacore-none" (2026-11-10) show the
# investigated Home Assistant core row (red: touches MQTT / amber: none touch), its confirmation, the
# expected restart and the outcome (back on the new version / rolled back); "other-haos" (2026-12-29) installs Home Assistant OS
# from its row (no question; back on the old version, then ticked with an add-on and back on the new one); "other-machines" (2026-12-27) shows
# Other machines from the real machines.py through fixtures/fake_ssh.py (groups, status lines, colours, no Update); "other-machines-apply" (2026-12-27 b) switches "apply" on and runs the
# real rivet-apply through fake_ssh.py (confirmation, a streamed run, amber / green / "Updated, but", the hold); "newer" (2026-12-27 j) runs the app from a scratch git
# checkout, commits there under the open window and restarts it for real (qa/driver-newer.js); "other-real" looks at THIS box's state.json, presses
# nothing. other / other-row / other-bulk run with show_containers on in the scratch settings.json. "looks" picks every look x light/dark through Preferences > Look and scans the painted
# text contrast (qa/driver-looks.js); "looks-real" shoots the looks on THIS box's state.json.
# "other-lanes" (2026-12-30) runs this PC, a Mac and Home Assistant side by side (about 20 s each), kills the page in the middle, and
# prints the wall time against the sum (qa/driver-lanes.js). "other-lanes-after": tailscale is in the system update, so they wait for it.
# "other-local" (2026-12-29) runs a local action (the owner's script behind a firmware row) through the real backend (qa/driver-local.js).
# "flood" (2026-12-30): 12,000 lines and more of output without a pause, and real mouse clicks meanwhile (qa/driver-flood.js,
# qa/hands.py: how long until each shows on the screen, does every click count, memory, the log files).
# "frozen", "frozen-long", "frozen-open", "frozen-alone" (2026-12-30): the page's process is stopped in the middle of a run (qa/driver-frozen.js).
# "window", "window-result", "window-fix", "window-password" (2026-12-30): resize, maximise, close and open the window in every phase; the page
# has to follow on the screen, nothing may be cut off or covered (qa/driver-window.js).
# "steam" (2026-11-10) drives the Steam-only re-check (qa/driver-steam.js): focus and Quit Steam
# against qa/fake-flatpak.sh, and checks that the fake collector never ran. Every scenario gets
# that fake as `flatpak` (Steam running unless the scratch state.json says otherwise), so no run
# ever asks the real Steam.
# "triage-late" (2026-12-24) runs the real rivet-collect with a slow fake claude: the list shows before the
# model answers, then a row changes colour in place (qa/driver-triage.js).
# "flatpak-groups" (2026-12-07) checks the Flatpak section's grouping (qa/driver-flatpak.js on
# qa/flatpak-groups-state.py); "flatpak-real" shoots it on THIS box's state.json.
# warn/fail/crash also open
# "Show details" and save PNGs of the real WebKit view to $OUT/shots/. After each run
# it measures the app's CPU while idle: the 2026-09-18 bug was the main loop spinning
# after rivet-apply exited.
set -u

DEFAULT_SCENARIOS="ok warn fail crash held doctor recheck triage-late other other-row other-bulk other-remove other-fix other-hacs other-tick other-tick-fail other-tick-only other-local leftovers other-lanes other-lanes-after other-hacore other-hacore-none other-haos other-machines other-machines-apply other-machines-tailscale other-machines-password other-machines-remove other-machines-apple other-machines-fix other-machines-routine other-machines-page looks abuse abuse-noclaude second-instance release steam flatpak-groups flood frozen frozen-long frozen-open frozen-alone window window-result window-fix window-password small big big-stop buttons buttons-dark buttons-run buttons-fix"
# driven with a real mouse and a real window manager (qa/hands.py): they get qa/driver-lib.js in front of their driver
WINDOW_SCENARIOS="leftovers flood frozen frozen-long frozen-open frozen-alone window window-result window-fix window-password small big big-stop buttons buttons-dark buttons-run buttons-fix"
# hand-out order for QA_JOBS > 1, longest first (seconds measured 2026-12-24: looks 230, steam 45 ... abuse-noclaude 15);
# a scenario missing here still runs, before the others
LONGEST_FIRST="looks looks-real leftovers flood frozen frozen-long frozen-open frozen-alone window window-result window-fix window-password small big big-stop buttons buttons-dark buttons-run buttons-fix steam newer newer-died held other-lanes other-lanes-after other-bulk other-hacore other-haos other elsewhere other-hacore-none flatpak-groups flatpak-real other-real other-machines-apply other-machines-tailscale other-machines-password other-machines-remove other-machines-apple other-machines-fix other-machines-routine other-machines-page other-row other-machines second-instance other-remove other-fix other-tick abuse other-tick-only other-tick-fail doctor ok other-hacs release crash warn recheck triage-late fail abuse-noclaude"

qa_commit() {   # qa_commit DIR MESSAGE: commit everything in a scratch checkout
  [ -d "$1/.git" ] || git -c init.defaultBranch=main init -q "$1"
  git -C "$1" add -A && git -C "$1" -c user.name=qa -c user.email=qa@example.com -c commit.gpgsign=false commit -q -m "$2"
}

kill_tree() { local c; for c in $(pgrep -P "$1"); do kill_tree "$c"; done; kill "$1" 2>/dev/null; }

inotify_free() {   # inotify_free MAX: how many instances can be had right now, counted up to MAX
  python3 -c "import ctypes, sys; c = ctypes.CDLL(None); print(sum(c.inotify_init1(0) >= 0 for _ in range(int(sys.argv[1]))))" "$1"
}

reserve_inotify() {   # worker only: hold the instance the next app's file monitor needs; WebKit would take it otherwise
  # $1 = seconds during which the caller has the launch lock for it (0: the holder locks for itself)
  rm -f "$QA_WORK/held-$QA_WORKER"
  python3 -c "
import ctypes, fcntl, os, sys, time
c, parent, lock = ctypes.CDLL(None), os.getppid(), open(sys.argv[2], 'a')
ours = time.time() + float(sys.argv[3])
while os.getppid() == parent:
    if time.time() >= ours: fcntl.flock(lock, fcntl.LOCK_EX)   # never while an app is starting: that would take the one just freed for it
    got = c.inotify_init1(0) >= 0
    fcntl.flock(lock, fcntl.LOCK_UN)
    if got: open(sys.argv[1], 'w').close(); break
    time.sleep(0.1)
while os.getppid() == parent: time.sleep(0.5)" "$QA_WORK/held-$QA_WORKER" "$QA_WORK/launch.lock" "$1" 8>&- &
  HOLDER=$!
}

launch_turn() {   # worker only: one app starts at a time, on the instance held for it
  local t0=$SECONDS
  for _ in $(seq 1 450); do [ -e "$QA_WORK/held-$QA_WORKER" ] && break; sleep 0.2; done
  [ -e "$QA_WORK/held-$QA_WORKER" ] || echo "$SC: no free inotify instance after 90 s, starting anyway" >&2
  exec 8>> "$QA_WORK/launch.lock"; flock 8
  kill "$HOLDER" 2>/dev/null; wait "$HOLDER" 2>/dev/null
  [ $((SECONDS - t0)) -lt 3 ] || echo "$SC: waited $((SECONDS - t0)) s for its turn to start" >&2
}

launch_done() {   # the page is up: the app has its monitor, its WebKit processes took what was left
  for _ in $(seq 1 50); do grep -q 'RIVET_QA_JS: running' "$LOG" && break; sleep 0.2; done
  flock -u 8
}

monitor_note() {   # monitor_note OUT SCENARIO...: which scenarios ran without the app's state.json monitor
  local out=$1 sc n; shift
  n=$(for sc in "$@"; do grep -qs 'file monitor unavailable' "$out/app-$sc.log" && printf ' %s' "$sc"; done)
  [ -z "$n" ] || echo "note: no inotify instance was free, so no state.json monitor in:$n"
}

run_parallel() {   # run_parallel JOBS OUT SCENARIO...
  local jobs=$1 out=$2 work sc n pids="" queue="" failed=0; shift 2
  work=$out/.work; rm -rf "$work"; mkdir -p "$work" "$out/shots"
  for sc in "$@"; do case " $LONGEST_FIRST " in *" $sc "*) ;; *) queue="$queue $sc" ;; esac; done
  for sc in $LONGEST_FIRST; do case " $* " in *" $sc "*) queue="$queue $sc" ;; esac; done
  for n in $(seq 1 "$jobs"); do
    # without RIVET_QA_RUNTIME_DIR, private-runtime.sh gives the worker a runtime dir and a bus of its own
    # shellcheck disable=SC2086
    env -u RIVET_QA_RUNTIME_DIR QA_WORKER="$n" QA_WORK="$work" bash "$0" "$out" $queue > "$out/worker-$n.log" 2>&1 &
    pids="$pids $!"
  done
  # shellcheck disable=SC2064
  trap "for p in $pids; do kill_tree \$p; done; exit 143" TERM INT HUP
  for sc in "$@"; do
    while [ ! -e "$work/$sc.rc" ]; do
      # shellcheck disable=SC2086
      if ! kill -0 $pids 2>/dev/null && [ ! -e "$work/$sc.rc" ]; then break; fi   # every worker is gone
      sleep 0.2
    done
    if [ -e "$work/$sc.rc" ]; then
      # A scenario shoots into its own dir: two scenarios may use the same name (doctor-working), and the
      # later one in the list has to win, as in a serial run.
      cp -rp "$work/shots-$sc/." "$out/shots/"
      cat "$work/$sc.out"
      [ "$(cat "$work/$sc.rc")" = 0 ] || failed=1
    else
      cat "$work/$sc.out" 2>/dev/null
      echo "$sc: no result, its worker ended early (see $out/worker-*.log)"; echo "$sc: FAIL"; failed=1
    fi
  done
  wait
  trap - TERM INT HUP
  for n in $(seq 1 "$jobs"); do grep -a '^headless display\|^no headless' "$out/worker-$n.log" | sed "s/^/worker $n: /"; done
  monitor_note "$out" "$@"
  rm -rf "$work"
  ls -l "$out/shots" 2>/dev/null | tail -n +2
  [ "$failed" = 0 ] && echo "E2E PASS" || { echo "E2E FAIL"; exit 1; }
}

if [ -z "${RIVET_QA_RUNTIME_DIR:-}" ] && [ -z "${QA_WORKER:-}" ]; then
  JOBS=${QA_JOBS:-4}
  case "$JOBS" in *[!0-9]*|0) echo "QA_JOBS must be a number from 1 up, not '$JOBS'" >&2; exit 2 ;; esac
  if [ $# -gt 1 ]; then P_LIST=${*:2}; else P_LIST=$DEFAULT_SCENARIOS; fi
  P_N=$(echo "$P_LIST" | wc -w)
  [ "$JOBS" -gt "$P_N" ] && JOBS=$P_N
  if [ -z "${QA_JOBS:-}" ] && [ "$JOBS" -gt 1 ]; then
    P_FIT=$(( $(inotify_free $((2 * JOBS))) / 2 )); [ "$P_FIT" -ge 1 ] || P_FIT=1
    if [ "$P_FIT" -lt "$JOBS" ]; then
      echo "note: $P_FIT worker(s) instead of $JOBS: too few free inotify instances (fs.inotify.max_user_instances)"
      JOBS=$P_FIT
    fi
  fi
  # the same scenario twice would share one home: only the serial path can do that
  [ "$(echo "$P_LIST" | tr -s ' ' '\n' | sort | uniq -d)" = "" ] || JOBS=1
  if [ "$JOBS" -gt 1 ]; then
    # shellcheck disable=SC2086
    run_parallel "$JOBS" "${1:-/tmp/rivet-e2e}" $P_LIST
    exit 0
  fi
fi

. "$(dirname "$(readlink -f "$0")")/qa/private-runtime.sh"   # own runtime dir: keeps the live document portal
. "$(dirname "$(readlink -f "$0")")/qa/nested-shell.sh"      # qa_mask_services, qa_wait_display
OUT=${1:-/tmp/rivet-e2e}; mkdir -p "$OUT/shots"; shift || true
SCENARIOS=${*:-$DEFAULT_SCENARIOS}
HERE=$(dirname "$(readlink -f "$0")")

[ -n "${QA_WORKER:-}" ] && reserve_inotify 0
qa_mask_services
SHELL_LOG=$OUT/shell${QA_WORKER:+-$QA_WORKER}.log; rm -f "$SHELL_LOG"
# The shell has a scratch HOME since 2026-12-30: default settings whatever this box has, and the QA extension
# qa/hands@rivet.qa (a mouse and a window manager for the scenarios of WINDOW_SCENARIOS, see qa/hands.py)
SHH=$OUT/home-shell${QA_WORKER:+-$QA_WORKER}; rm -rf "$SHH"; mkdir -p "$SHH/.config/glib-2.0/settings" "$SHH/.local/share/gnome-shell/extensions"
ln -s "$HERE/qa/hands@rivet.qa" "$SHH/.local/share/gnome-shell/extensions/"
printf "[org/gnome/shell]\nwelcome-dialog-last-shown-version='999'\nenabled-extensions=['hands@rivet.qa']\ndisable-user-extensions=false\n[org/gnome/desktop/interface]\nenable-hot-corners=false\n" > "$SHH/.config/glib-2.0/settings/keyfile"
env HOME="$SHH" XDG_CONFIG_HOME="$SHH/.config" XDG_DATA_HOME="$SHH/.local/share" XDG_CACHE_HOME="$SHH/.cache" GSETTINGS_BACKEND=keyfile \
  gnome-shell --headless --wayland --no-x11 --virtual-monitor "${QA_MONITOR:-1600x1000}" > "$SHELL_LOG" 2>&1 &
SH=$!
WD=$(qa_wait_display "$SHELL_LOG")
if [ -z "$WD" ]; then echo "no headless wayland display"; tail -5 "$SHELL_LOG"; kill $SH; exit 1; fi
sleep 3
echo "headless display: $WD"

run_scenario() {   # run_scenario NAME: prints its block, returns 0 when it passed
  SC=$1
  SHOTS=$OUT/shots; [ -n "${QA_WORKER:-}" ] && { SHOTS=$QA_WORK/shots-$SC; mkdir -p "$SHOTS"; }
  QAHOME=$OUT/home-$SC; rm -rf "$QAHOME"; mkdir -p "$QAHOME"
  LOG=$OUT/app-$SC.log
  DRIVER=$HERE/qa/driver.js; LIMIT=45
  APPLY_SC=$SC; DOCTOR_SC=ok; ENVX=""; COLLECT=$HERE/qa/fake-collect.py
  if [ "$SC" = abuse ] || [ "$SC" = abuse-noclaude ]; then
    # 2026-11-01 abuse pass (qa/driver-abuse.js, docs/QA-MATRIX.md). abuse: a stale document portal
    # (fake-doctor's health world), HA going away mid-bulk (fake-apply abuse), 0 and 300 updates.
    # abuse-noclaude: no claude CLI, no HA, the rpm password prompt cancelled (fake-apply cancel).
    DRIVER=$HERE/qa/driver-abuse.js; LIMIT=150
    mkdir -p "$QAHOME/.local/state/rivet"; cp "$HERE/ui/sample-state.json" "$QAHOME/.local/state/rivet/state.json"
    if [ "$SC" = abuse ]; then ENVX="RIVET_HEALTH_SCENARIO=portal-stale"
    else APPLY_SC=cancel; ENVX="RIVET_CLAUDE_BIN=$QAHOME/no-such-claude"; fi
  fi
  if [ "$SC" = triage-late ]; then
    # 2026-12-24: the REAL rivet-collect on qa/triage-late.json with a `claude` that takes 6 s: the
    # list is on screen before the model answers, then one row turns amber in place
    DRIVER=$HERE/qa/driver-triage.js; LIMIT=60
    mkdir -p "$QAHOME/.config/rivet"; echo '{"ai_triage": true}' > "$QAHOME/.config/rivet/settings.json"
    ENVX="RIVET_CLAUDE_BIN=$HERE/../backend/fixtures/fake_triage_claude.py FAKE_TRIAGE_DIR=$QAHOME FAKE_TRIAGE_SLEEP=6 RIVET_NO_ELSEWHERE=1"
    COLLECT="$HERE/../backend/rivet_collect.py --quiet --fixture $HERE/qa/triage-late.json"
  fi
  if [ "$SC" = second-instance ]; then
    # 2026-11-01: a second `rivet-updater` while one is open must only raise the first window (GApplication
    # single instance; RIVET_QA_UNIQUE=1 keeps it on for this QA run)
    DRIVER=$HERE/qa/driver-render.js; LIMIT=40; ENVX="RIVET_QA_UNIQUE=1"
  fi
  if [ "$SC" = doctor ]; then
    # a failed update, then Fix it -> (fake) diagnosis -> Run the fix -> Fixed
    DRIVER=$HERE/qa/driver-doctor.js; LIMIT=75; APPLY_SC=fail
  fi
  if [ "$SC" = recheck ]; then
    # 2026-10-12: verify "failed" (raced depmod) -> Fix it -> "nothing to run, safe to restart"
    # -> the app re-checks the module itself -> Restart now offered (the driver never clicks it)
    DRIVER=$HERE/qa/driver-doctor.js; LIMIT=75; APPLY_SC=kmodfail; DOCTOR_SC=nofix
  fi
  if [ "$SC" = other-real ]; then
    # look-only shots of THIS box's real state.json (copied in; buttons are never pressed and
    # would only reach qa/fake-apply.py anyway)
    DRIVER=$HERE/qa/driver-other.js; LIMIT=60
    mkdir -p "$QAHOME/.local/state/rivet"; cp "$HOME/.local/state/rivet/state.json" "$QAHOME/.local/state/rivet/"
  fi
  if [ "$SC" = flatpak-groups ] || [ "$SC" = flatpak-real ]; then
    # 2026-12-07: the Flatpak section's grouping (qa/driver-flatpak.js): every NVIDIA driver runtime
    # in one row, a runtime with its .Locale and its user/system twin in one row. Looks only.
    # flatpak-real: THIS box's state.json, shots only (the driver's counts are the fixture's).
    DRIVER=$HERE/qa/driver-flatpak.js; LIMIT=80
    if [ "$SC" = flatpak-real ]; then mkdir -p "$QAHOME/.local/state/rivet"; cp "$HOME/.local/state/rivet/state.json" "$QAHOME/.local/state/rivet/"
    else python3 "$HERE/qa/flatpak-groups-state.py" "$QAHOME/.local/state/rivet/state.json"; fi
  fi
  if [ "$SC" = looks ]; then
    # 2026-10-31: every look x light/dark through Preferences > Look, painted-contrast scan, g y, type size
    DRIVER=$HERE/qa/driver-looks.js; LIMIT=300
  fi
  if [ "$SC" = looks-real ]; then
    DRIVER=$HERE/qa/driver-looks.js; LIMIT=150
    mkdir -p "$QAHOME/.local/state/rivet"; cp "$HOME/.local/state/rivet/state.json" "$QAHOME/.local/state/rivet/"
  fi
  case "$SC" in other|elsewhere|other-row|other-bulk)
    # 2026-11-01: the Containers section is off by default; these scenarios look at it
    mkdir -p "$QAHOME/.config/rivet"; echo '{"show_containers": true}' > "$QAHOME/.config/rivet/settings.json" ;;
  esac
  if [ "$SC" = other-real ] || [ "$SC" = looks-real ]; then
    # the user's own settings (containers on or off as set)
    mkdir -p "$QAHOME/.config/rivet"; cp "$HOME/.config/rivet/settings.json" "$QAHOME/.config/rivet/" 2>/dev/null || true
  fi
  if [ "$SC" = other-row ]; then
    DRIVER=$HERE/qa/driver-other.js; LIMIT=65
  fi
  if [ "$SC" = other-bulk ]; then
    # 2026-10-31 c: the bulk path goes through the bridge's otherUpdateMany -> fake-apply.py per row;
    # 2026-11-01: the HA run ends with --ha-restart, which reads the scratch state.json
    DRIVER=$HERE/qa/driver-other.js; LIMIT=130
    mkdir -p "$QAHOME/.local/state/rivet"; cp "$HERE/ui/sample-state.json" "$QAHOME/.local/state/rivet/state.json"
  fi
  if [ "$SC" = other-fix ]; then
    # 2026-11-01: a failed HA install, then Fix it through the bridge's otherFix -> fake-apply.py
    # --other-fix -> the REAL backend on canned evidence with qa/fake-claude.py
    DRIVER=$HERE/qa/driver-other.js; LIMIT=110
    mkdir -p "$QAHOME/.local/state/rivet"; cp "$HERE/ui/sample-state.json" "$QAHOME/.local/state/rivet/state.json"
  fi
  if [ "$SC" = other-hacs ]; then
    # 2026-12-13: HACS refuses every install until its warning is accepted (HTTP 500, the reason in
    # the body). Install in HA on Alexa runs the REAL run_ha against fake_ha.py `hacs`: the row must
    # say so in amber with Open HACS and no Fix it.
    DRIVER=$HERE/qa/driver-other.js; LIMIT=80
    mkdir -p "$QAHOME/.local/state/rivet"; cp "$HERE/ui/sample-state.json" "$QAHOME/.local/state/rivet/state.json"
  fi
  if [ "$SC" = other-remove ]; then
    # 2026-11-01: Remove -> the bridge's otherRemove -> qa/fake-apply.py --other-remove (first
    # try refused by the fake live re-check, second removes the row from the scratch state.json)
    DRIVER=$HERE/qa/driver-other.js; LIMIT=95
    # the remove patches state.json on disk, so the sample has to BE the scratch state.json
    mkdir -p "$QAHOME/.local/state/rivet"; cp "$HERE/ui/sample-state.json" "$QAHOME/.local/state/rivet/state.json"
  fi
  case "$SC" in other-tick|other-tick-fail|other-tick-only)
    # 2026-11-10: Other-software rows ticked for Update now (qa/driver-other.js): the system run
    # (fake-apply ok, or `fail` for other-tick-fail) and the ticked rows through the bridge's
    # otherUpdateMany ticked:true -> fake-apply.py --other-update, patching the scratch state.json
    DRIVER=$HERE/qa/driver-other.js; LIMIT=110
    [ "$SC" = other-tick-fail ] && APPLY_SC=fail
    [ "$SC" != other-tick-only ] && ENVX="${ENVX:-} FAKE_APPLY_SLOW=4"       # long enough to be seen running on a busy box
    mkdir -p "$QAHOME/.local/state/rivet"; cp "$HERE/ui/sample-state.json" "$QAHOME/.local/state/rivet/state.json" ;;
  esac
  if [ "$SC" = other-local ]; then
    # 2026-12-29: a local action on the smart plug's firmware row (qa/local_state.py: the config, the script
    # and what the plug runs, all in the scratch HOME; the row gets its button from the REAL local_actions.offer)
    DRIVER=$HERE/qa/driver-local.js; LIMIT=100; APPLY_SC=other-local
    HOME="$QAHOME" RIVET_STATE_DIR="$QAHOME/.local/state/rivet" python3 "$HERE/qa/local_state.py"
  fi
  if [ "$SC" = leftovers ]; then
    # 2026-12-30: who needs a package, and the row of packages nothing needs any more (qa/driver-leftovers.js): the
    # REAL rivet-collect and rivet-apply on the made-up PC of backend/fixtures/fake_leftovers.py, one story per run
    DRIVER=$HERE/qa/driver-leftovers.js; LIMIT=160; ENVX="RIVET_CLAUDE_BIN=$QAHOME/no-such-claude"
    HOME="$QAHOME" RIVET_STATE_DIR="$QAHOME/.local/state/rivet" RIVET_FAKE_SCENARIO=leftovers QA_COLLECT_S=0.1 python3 "$HERE/qa/fake-collect.py"
  fi
  if [ "$SC" = other ] || [ "$SC" = elsewhere ]; then
    # 2026-10-31: the Other software section from sample-state.json (qa/driver-other.js);
    # its buttons run qa/fake-apply.py --other-update, never a real npm / podman / HA call
    DRIVER=$HERE/qa/driver-other.js; LIMIT=95
  fi
  if [ "$SC" = release ]; then
    # 2026-11-03: the newer-Fedora row (fake-collect adds it from the real release.py), the
    # selection rules, Update now with the release step last (fake-apply `release`), the
    # "Ready for Fedora 45" result; Restart now is never clicked
    DRIVER=$HERE/qa/driver-release.js; LIMIT=75
    # the row has to be in state.json before the app starts (the demo serves the sample otherwise)
    HOME="$QAHOME" RIVET_STATE_DIR="$QAHOME/.local/state/rivet" RIVET_FAKE_SCENARIO=release \
      RIVET_NO_NOTIFY=1 python3 "$HERE/qa/fake-collect.py"
  fi
  case "$SC" in other-hacore|other-hacore-none)
    # 2026-11-10: Home Assistant core. fake-collect runs the REAL ha_core.py investigation (canned notes,
    # fake_ha.py, qa/fake-claude.py) before the app starts; Install in HA runs the REAL run_core through
    # fake-apply.py against a fake_ha.py that goes away and comes back (hacore: new version; hacore-none:
    # rolled back). Nothing leaves 127.0.0.1.
    DRIVER=$HERE/qa/driver-other.js; LIMIT=130; APPLY_SC=${SC#other-}
    HOME="$QAHOME" RIVET_STATE_DIR="$QAHOME/.local/state/rivet" RIVET_FAKE_SCENARIO=$APPLY_SC \
      RIVET_NO_NOTIFY=1 python3 "$HERE/qa/fake-collect.py" ;;
  esac
  if [ "$SC" = other-haos ]; then
    # 2026-12-29: Home Assistant OS. The row comes from the REAL collect_ha, Install in HA runs the REAL
    # ha_system.py, both against a fake_ha.py on 127.0.0.1 whose "VM" reboots.
    DRIVER=$HERE/qa/driver-other.js; LIMIT=130; APPLY_SC=haos
    HOME="$QAHOME" RIVET_STATE_DIR="$QAHOME/.local/state/rivet" RIVET_FAKE_SCENARIO=haos \
      RIVET_NO_NOTIFY=1 python3 "$HERE/qa/fake-collect.py"
  fi
  if [ "$SC" = other-lanes-after ]; then
    # 2026-12-30 b: tailscale is in the system update, so the Mac and Home Assistant wait for its end (lanes.SHAKES)
    DRIVER=$HERE/qa/driver-lanes.js; LIMIT=90; APPLY_SC=lanes; ENVX="QA_LANES_SYS=0.7 QA_LANES_SSH_SLOW=0.2 QA_LANES_TAILSCALE=1"
    HOME="$QAHOME" RIVET_STATE_DIR="$QAHOME/.local/state/rivet" RIVET_FAKE_SCENARIO=lanes QA_LANES_TAILSCALE=1 \
      RIVET_NO_NOTIFY=1 python3 "$HERE/qa/fake-collect.py"
  fi
  case "$SC" in buttons|buttons-dark|buttons-run)
    # 2026-12-30: every button and link of every screen is pressed once (qa/driver-buttons.js); buttons-fix: on a failed update and in Fix it
    if [ "$SC" = buttons-run ]; then APPLY_SC=lanes; else APPLY_SC=machines-apply; fi
    DRIVER=$HERE/qa/driver-buttons.js; LIMIT=240; ENVX="RIVET_HEALTH_SCENARIO=portal-stale QA_LANES_SYS=4 QA_LANES_SSH_SLOW=0.4 QA_COLLECT_S=1"
    HOME="$QAHOME" RIVET_STATE_DIR="$QAHOME/.local/state/rivet" RIVET_FAKE_SCENARIO=$APPLY_SC \
      RIVET_NO_NOTIFY=1 python3 "$HERE/qa/fake-collect.py" ;;
  buttons-fix)
    DRIVER=$HERE/qa/driver-buttons.js; LIMIT=100; APPLY_SC=fail; ENVX="RIVET_FAKE_PACE=2.5" ;;
  esac
  if [ "$SC" = big ] || [ "$SC" = big-stop ]; then
    # 2026-12-30: 300 updates and 60 rows on three machines (qa/big_state.py), all ticked; big-stop: Stop after these
    DRIVER=$HERE/qa/driver-big.js; LIMIT=90; APPLY_SC=big; ENVX="FAKE_APPLY_SLOW=1.5 QA_LANES_SYS=0.5"
    HOME="$QAHOME" RIVET_STATE_DIR="$QAHOME/.local/state/rivet" RIVET_FAKE_SCENARIO=big \
      RIVET_NO_NOTIFY=1 python3 "$HERE/qa/fake-collect.py"
  fi
  if [ "$SC" = small ]; then
    # 2026-12-30: what the page said or showed that was not true (qa/driver-small.js); the setup of other-lanes-after
    DRIVER=$HERE/qa/driver-small.js; LIMIT=80; APPLY_SC=lanes; ENVX="QA_LANES_SYS=1.5 QA_LANES_SSH_SLOW=0.2 QA_LANES_TAILSCALE=1"
    HOME="$QAHOME" RIVET_STATE_DIR="$QAHOME/.local/state/rivet" RIVET_FAKE_SCENARIO=lanes QA_LANES_TAILSCALE=1 \
      RIVET_NO_NOTIFY=1 python3 "$HERE/qa/fake-collect.py"
  fi
  if [ "$SC" = other-lanes ]; then
    # 2026-12-30: a run on three places at once. The system update is a slow canned one, the Mac the REAL
    # rivet-apply through fake_ssh.py, Home Assistant OS the REAL ha_system.py against fake_ha.py. In the middle
    # this script kills the page's process (below): the bridge must finish the plan and the new page must show it.
    DRIVER=$HERE/qa/driver-lanes.js; LIMIT=100; APPLY_SC=lanes
    HOME="$QAHOME" RIVET_STATE_DIR="$QAHOME/.local/state/rivet" RIVET_FAKE_SCENARIO=lanes \
      RIVET_NO_NOTIFY=1 python3 "$HERE/qa/fake-collect.py"
  fi
  if [ "$SC" = other-machines ]; then
    # 2026-12-27: Other machines. fake-collect runs the REAL machines.py through fixtures/fake_ssh.py
    # before the app starts (a Mac, a self-patching Pi, a NAS that is off, a box that refuses the key).
    # Read-only: the driver checks no row in a machine group has an Update button or a checkbox.
    DRIVER=$HERE/qa/driver-other.js; LIMIT=80
    HOME="$QAHOME" RIVET_STATE_DIR="$QAHOME/.local/state/rivet" RIVET_FAKE_SCENARIO=machines \
      RIVET_NO_NOTIFY=1 python3 "$HERE/qa/fake-collect.py"
  fi
  if [ "$SC" = other-machines-apply ]; then
    # 2026-12-27 b: the same machines with "apply": true. Update runs the REAL rivet-apply
    # (machines_apply.py) through fake-apply.py with fixtures/fake_ssh.py as ssh; the NAS is
    # hold_when_unwell and fake-doctor's stale document portal makes this PC unwell until its fix.
    DRIVER=$HERE/qa/driver-other.js; LIMIT=170; APPLY_SC=machines-apply; ENVX="RIVET_HEALTH_SCENARIO=portal-stale"
    HOME="$QAHOME" RIVET_STATE_DIR="$QAHOME/.local/state/rivet" RIVET_FAKE_SCENARIO=machines-apply \
      RIVET_NO_NOTIFY=1 python3 "$HERE/qa/fake-collect.py"
  fi
  if [ "$SC" = other-machines-tailscale ]; then
    # 2026-12-27 f: a Mac whose Tailscale does not update itself: one button turns that on (the REAL
    # rivet-apply through fake_ssh.py), the row goes, and comes back yellow when it stays behind 15 days
    DRIVER=$HERE/qa/driver-other.js; LIMIT=110; APPLY_SC=machines-tailscale
    HOME="$QAHOME" RIVET_STATE_DIR="$QAHOME/.local/state/rivet" RIVET_FAKE_SCENARIO=machines-tailscale \
      RIVET_NO_NOTIFY=1 python3 "$HERE/qa/fake-collect.py"
  fi
  if [ "$SC" = other-machines-password ]; then
    # 2026-12-27 h: a step that needs the other machine's password. The driver types into the native box
    # (qaPassword); the REAL rivet-apply gets it on stdin and hands it to fixtures/fake_ssh.py.
    DRIVER=$HERE/qa/driver-password.js; LIMIT=120; APPLY_SC=machines-password; ENVX="FAKE_SSH_PASSWORD=qa-c4nary-pw"
    HOME="$QAHOME" RIVET_STATE_DIR="$QAHOME/.local/state/rivet" RIVET_FAKE_SCENARIO=machines-password \
      RIVET_NO_NOTIFY=1 python3 "$HERE/qa/fake-collect.py"
  fi
  if [ "$SC" = other-machines-remove ]; then
    # 2026-12-27 g: the Mac has only old packages left: two leftovers and an app Homebrew dropped.
    # Clean up and Remove run the REAL rivet-apply (machines_remove.py) through fake-apply.py. Removing the app
    # stops on the Mac's password, so the driver gives it in Rivet's box: a wrong one first, then the right one.
    DRIVER=$HERE/qa/driver-other.js; LIMIT=140; APPLY_SC=machines-remove; ENVX="FAKE_SSH_PASSWORD=qa-c4nary-pw"
    HOME="$QAHOME" RIVET_STATE_DIR="$QAHOME/.local/state/rivet" RIVET_FAKE_SCENARIO=machines-remove \
      RIVET_NO_NOTIFY=1 python3 "$HERE/qa/fake-collect.py"
  fi
  if [ "$SC" = other-machines-apple ]; then
    # 2026-12-27 k: Apple's own updates on a Mac, through the REAL rivet-apply (machines_apple.py) and fake_ssh.py
    DRIVER=$HERE/qa/driver-apple.js; LIMIT=180; APPLY_SC=machines-apple; ENVX="FAKE_SSH_PASSWORD=qa-c4nary-pw"
    HOME="$QAHOME" RIVET_STATE_DIR="$QAHOME/.local/state/rivet" RIVET_FAKE_SCENARIO=machines-apple \
      RIVET_NO_NOTIFY=1 python3 "$HERE/qa/fake-collect.py"
  fi
  if [ "$SC" = other-machines-page ]; then
    # 2026-12-27 r: what only the redesigned page shows: the routine question, "What changed", Keep it and a
    # machine Rivet is working on. The fixtures of other-machines-routine (the REAL bridge, rivet-apply
    # --machine-routine / --machine-keep / --routine through fake_ssh.py); here every answer is a click on the page.
    DRIVER=$HERE/qa/driver-other.js; LIMIT=130; APPLY_SC=machines-routine
    HOME="$QAHOME" RIVET_STATE_DIR="$QAHOME/.local/state/rivet" RIVET_FAKE_SCENARIO=machines-routine \
      RIVET_NO_NOTIFY=1 python3 "$HERE/qa/fake-collect.py"
  fi
  case "$SC" in frozen|frozen-long|frozen-open|frozen-alone)
    # 2026-12-30: the page's process is stopped (SIGSTOP: alive, but it answers nothing) in the middle of a run on three
    # places: for 20 s, for longer than the whole run, and until somebody clicks Rivet's icon again;
    # frozen-alone: nobody does anything, Rivet starts the page again by itself (after 8 s here, 30 s for real)
    DRIVER=$HERE/qa/driver-frozen.js; LIMIT=80; APPLY_SC=lanes; ENVX="QA_LANES_SYS=0.5 QA_LANES_SSH_SLOW=0.3"
    [ "$SC" = frozen ] && ENVX="QA_LANES_SYS=2.2"
    [ "$SC" = frozen-open ] && ENVX="QA_LANES_SYS=1.2"
    [ "$SC" = frozen-alone ] && ENVX="QA_LANES_SYS=1.8 RIVET_QA_FROZEN_S=8"
    HOME="$QAHOME" RIVET_STATE_DIR="$QAHOME/.local/state/rivet" RIVET_FAKE_SCENARIO=lanes \
      RIVET_NO_NOTIFY=1 python3 "$HERE/qa/fake-collect.py" ;;
  esac
  if [ "$SC" = window ] || [ "$SC" = window-result ]; then
    # 2026-12-30: the window is resized, maximised, closed and opened in every phase (window: list, running; window-result: result, checking)
    DRIVER=$HERE/qa/driver-window.js; LIMIT=75; APPLY_SC=flood
    ENVX="FAKE_APPLY_SLOW=4 QA_FLOOD_LINES=${QA_FLOOD_LINES:-12000} QA_FLOOD_BATCH=${QA_FLOOD_BATCH:-500} QA_FLOOD_MAX_S=240 QA_COLLECT_S=240"
    mkdir -p "$QAHOME/.local/state/rivet"; cp "$HERE/ui/sample-state.json" "$QAHOME/.local/state/rivet/state.json"
  fi
  if [ "$SC" = window-fix ]; then
    # ... and on a failed update, while Fix it streams, and on what it found
    DRIVER=$HERE/qa/driver-window.js; LIMIT=75; APPLY_SC=fail; ENVX="RIVET_FAKE_PACE=1.6"
  fi
  if [ "$SC" = window-password ]; then
    # ... and with a machine's password box open
    DRIVER=$HERE/qa/driver-window.js; LIMIT=80; APPLY_SC=machines-password; ENVX="FAKE_SSH_PASSWORD=qa-c4nary-pw"
    HOME="$QAHOME" RIVET_STATE_DIR="$QAHOME/.local/state/rivet" RIVET_FAKE_SCENARIO=machines-password \
      RIVET_NO_NOTIFY=1 python3 "$HERE/qa/fake-collect.py"
  fi
  if [ "$SC" = flood ]; then
    # 2026-12-30: 12,000 lines of output as fast as they come, and real clicks meanwhile
    DRIVER=$HERE/qa/driver-flood.js; LIMIT=60; ENVX="FAKE_APPLY_SLOW=4 QA_FLOOD_MAX_S=200"
    mkdir -p "$QAHOME/.local/state/rivet"; cp "$HERE/ui/sample-state.json" "$QAHOME/.local/state/rivet/state.json"
  fi
  APPDIR=${QA_APPDIR:-$HERE}        # QA_APPDIR=<another checkout>/app: these checks on that version of the app
  if [ "${SC%-died}" = newer ]; then
    # 2026-12-27 j: the app runs from a scratch checkout of this tree, so a commit can land under the open
    # window and Restart Rivet can really restart it (single instance on, as for a user)
    DRIVER=$HERE/qa/driver-newer.js; LIMIT=100; ENVX="RIVET_QA_UNIQUE=1 FAKE_APPLY_SLOW=8"
    mkdir -p "$QAHOME/.local/state/rivet" "$QAHOME/checkout"; cp "$HERE/ui/sample-state.json" "$QAHOME/.local/state/rivet/state.json"
    cp -r "$HERE" "$HERE/../backend" "$HERE/../data" "$QAHOME/checkout/"
    APPDIR=$QAHOME/checkout/app; qa_commit "$QAHOME/checkout" one
  fi
  if [ "$SC" = other-machines-routine ]; then
    # 2026-12-27 s: the answer (machineRoutine), then a check whose routine run (the REAL rivet-apply --routine
    # through fake_ssh.py, started as systemd does) shows up in the page data, then machineKeep
    DRIVER=$HERE/qa/driver-routine.js; LIMIT=90; APPLY_SC=machines-routine
    HOME="$QAHOME" RIVET_STATE_DIR="$QAHOME/.local/state/rivet" RIVET_FAKE_SCENARIO=machines-routine \
      RIVET_NO_NOTIFY=1 python3 "$HERE/qa/fake-collect.py"
  fi
  if [ "$SC" = other-machines-fix ]; then
    # 2026-12-27 i: Fix it on another machine's Homebrew row, the REAL machines_fix.py through
    # fake-apply.py and fixtures/fake_ssh.py, on a PC without Claude Code.
    DRIVER=$HERE/qa/driver-other.js; LIMIT=170; APPLY_SC=machines-fix; ENVX="RIVET_CLAUDE_BIN=/nonexistent/claude FAKE_SSH_PASSWORD=qa-c4nary-pw"
    HOME="$QAHOME" RIVET_STATE_DIR="$QAHOME/.local/state/rivet" RIVET_FAKE_SCENARIO=machines-fix \
      RIVET_NO_NOTIFY=1 python3 "$HERE/qa/fake-collect.py"
  fi
  if [ "$SC" = held ]; then
    DRIVER=$HERE/qa/driver-held.js; LIMIT=110
    # the trial reads state.json from disk, so the fake collector runs once before the app
    HOME="$QAHOME" RIVET_STATE_DIR="$QAHOME/.local/state/rivet" RIVET_FAKE_SCENARIO=held \
      RIVET_NO_NOTIFY=1 python3 "$HERE/qa/fake-collect.py"
  fi
  if [ "$SC" = steam ]; then
    # state.json says Steam runs (the sample: 3 runtime rows blocked), stamped now so the
    # after-a-boot re-collect stays out of it; the fake flatpak says Steam is gone
    DRIVER=$HERE/qa/driver-steam.js; LIMIT=90
    mkdir -p "$QAHOME/.local/state/rivet"
    python3 -c "import json,sys,datetime; d=json.load(open(sys.argv[1])); d['generated_at']=datetime.datetime.now().astimezone().isoformat(timespec='seconds'); json.dump(d,open(sys.argv[2],'w'))" \
      "$HERE/ui/sample-state.json" "$QAHOME/.local/state/rivet/state.json"
  fi
  # qa/fake-flatpak.sh as `flatpak` (2026-11-10): Steam "runs" when the scratch state.json says so
  # (or there is none: the demo sample says it does), except in "steam", which starts with it gone
  FAKE_STEAM_DIR=$QAHOME/fake-steam; mkdir -p "$QAHOME/fakebin" "$FAKE_STEAM_DIR"
  ln -sfn "$HERE/qa/fake-flatpak.sh" "$QAHOME/fakebin/flatpak"
  if [ "$SC" != steam ] && python3 -c "import json,os,sys; p=sys.argv[1]; sys.exit(os.path.exists(p) and json.load(open(p)).get('flags',{}).get('steam_running') is False)" \
      "$QAHOME/.local/state/rivet/state.json" 2>/dev/null; then touch "$FAKE_STEAM_DIR/steam-running"; fi
  ANSWERS=$OUT/hands-$SC.log; LIB=/dev/null
  case " $WINDOW_SCENARIOS " in *" $SC "*) LIB=$HERE/qa/driver-lib.js; ENVX="$ENVX RIVET_QA_UNIQUE=1"
    LIMIT=$((LIMIT * 4)) ;; esac          # they adapt to a busy PC (QA.pace) and say DONE or FAILED themselves: this is only for one that hangs
  { echo "const SCENARIO = \"$SC\", QA_ANSWERS = \"$ANSWERS\";"; cat "$LIB"; [ -n "${QA_CUT:-}" ] && echo "const QA_CUT = $QA_CUT;"; cat "$DRIVER"; } > "$OUT/driver-$SC.js"
  [ -n "${QA_WORKER:-}" ] && launch_turn
  env $ENVX HOME="$QAHOME" RIVET_STATE_DIR="$QAHOME/.local/state/rivet" WAYLAND_DISPLAY="$WD" GDK_BACKEND=wayland \
    PATH="$QAHOME/fakebin:$PATH" FAKE_STEAM_DIR="$FAKE_STEAM_DIR" \
    RIVET_APPLY_CMD="python3 $HERE/qa/fake-apply.py" RIVET_FAKE_SCENARIO="$APPLY_SC" \
    RIVET_DOCTOR_CMD="python3 $HERE/qa/fake-doctor.py" RIVET_DOCTOR_SCENARIO="$DOCTOR_SC" \
    RIVET_COLLECT_CMD="python3 $COLLECT" \
    RIVET_QA_JS="$OUT/driver-$SC.js" RIVET_QA_SHOTS="$SHOTS" RIVET_NO_NOTIFY=1 \
    "$APPDIR/rivet-updater" --demo > "$LOG" 2>&1 &
  APP=$!
  [ -n "${QA_WORKER:-}" ] && launch_done
  if [ "${SC%-died}" = newer ]; then
    ( while kill -0 $APP 2>/dev/null; do
        if grep -q '\[QA\] newer: want commit' "$LOG"; then
          echo 'window.__newer = true;' >> "$APPDIR/ui/app.js"
          sed -i 's/^def main(argv=None):$/&\n    log("qa: new python code, pid %d" % os.getpid())/' "$APPDIR/rivet_app.py"
          qa_commit "$QAHOME/checkout" two; break
        fi
        sleep 0.2
      done ) &
  fi
  [ "$LIB" = /dev/null ] || QA_SHELL_LOG="$SHELL_LOG" QA_STATE_DIR="$QAHOME/.local/state/rivet" python3 "$HERE/qa/hands.py" "$LOG" "$APP" "$ANSWERS" "$SHOTS" 8>&- &
  if [ "$SC" = other-lanes ]; then
    ( while kill -0 $APP 2>/dev/null; do
        if grep -q '\[QA\] other-lanes: want the page killed' "$LOG"; then
          # the page's process is somewhere below the app (never another Rivet's): walk down from it
          for p in $(ps -eo pid=,ppid=,comm= | awk -v top="$APP" '{ up[$1]=$2; name[$1]=$3 }
              END { for (p in name) if (name[p] == "WebKitWebProces") { q=p; while (q > 1 && q != top) q=up[q]; if (q == top) print p } }'); do
            kill -9 "$p" && echo "$SC: killed the page's process ($p) at $(date +%T)"
          done; break
        fi
        sleep 0.2
      done ) &
  fi
  if [ "$SC" = steam ]; then
    # the driver asks for Steam to "start" (or to refuse to quit) with "[QA] steam: want <marker>"
    ( seen=0
      while kill -0 $APP 2>/dev/null; do
        mapfile -t W < <(grep -o '\[QA\] steam: want [a-z-]*' "$LOG" | awk '{print $4}')
        while [ $seen -lt ${#W[@]} ]; do touch "$FAKE_STEAM_DIR/${W[$seen]}"; seen=$((seen+1)); done
        sleep 0.2
      done ) &
  fi
  if [ "$SC" = second-instance ]; then
    for _ in $(seq 1 100); do sleep 0.2; grep -q '\[QA\]' "$LOG" && break; done
    t0=$(date +%s%N)
    env $ENVX HOME="$QAHOME" RIVET_STATE_DIR="$QAHOME/.local/state/rivet" WAYLAND_DISPLAY="$WD" GDK_BACKEND=wayland \
      RIVET_NO_NOTIFY=1 timeout 20 "$HERE/rivet-updater" --demo > "$OUT/app-$SC-second.log" 2>&1
    rc2=$?; dt=$(( ($(date +%s%N) - t0) / 1000000 ))
    echo "$SC: the second launch exited $rc2 after ${dt} ms"
  fi
  # DRIVER FAILED ends the wait too: the driver is finished, the verdict below still wants DRIVER DONE
  for _ in $(seq 1 $((LIMIT * 5))); do sleep 0.2; grep -q 'DRIVER DONE\|DRIVER TIMEOUT\|DRIVER FAILED' "$LOG" && break; done
  # let the last qaShot finish: get_snapshot + save_to_png of a full-size texture costs ~3 s of
  # main-thread CPU on the DMA-BUF tiers and would otherwise be read as "idle" load.
  # 6 s, not 4: after a run's "Done" the app redraws for about 3 s and is quiet again about 5 s after
  # DRIVER DONE (ok, doctor, release; the page has no animation then). A spinning main loop never stops.
  sleep 6
  PY=$(pgrep -P $APP -f rivet_app.py || echo $APP)
  # after Restart Rivet the launcher's child is the new launcher, and the app is that one's child
  [ "${SC%-died}" = newer ] && PY=$(pgrep -P "$(pgrep -P $APP | head -1)" -f rivet_app.py || echo $APP)
  t1=$(awk '{print $14+$15}' /proc/$PY/stat 2>/dev/null); sleep 3; t2=$(awk '{print $14+$15}' /proc/$PY/stat 2>/dev/null)
  ticks=$(( ${t2:-0} - ${t1:-0} ))
  # a worker stops its app and takes the instance back while no other app starts (its WebKit would get it)
  [ -n "${QA_WORKER:-}" ] && { exec 8>> "$QA_WORK/launch.lock"; flock 8; }
  kill $APP 2>/dev/null; sleep 1; kill "$PY" 2>/dev/null   # the launcher forwards TERM, this is belt and braces
  # the parent copies this scenario's PNGs to $OUT/shots: let the log name the place they end up in
  [ "$SHOTS" = "$OUT/shots" ] || sed -i "s|$SHOTS/|$OUT/shots/|" "$LOG"
  if [ -n "${QA_WORKER:-}" ]; then
    reserve_inotify 5
    for _ in $(seq 1 45); do [ -e "$QA_WORK/held-$QA_WORKER" ] && break; sleep 0.1; done
    flock -u 8
  fi
  grep -E '\[QA\]|\[rivet\]' "$LOG" | sed 's/^CONSOLE LOG //'
  echo "$SC: idle CPU: $ticks ticks in 3 s (100 ticks = one full core)"
  EXTRA=ok
  if [ "$SC" = other-remove ]; then
    n=$(grep -c "other remove: .*--other-remove ha:update.matter_server_update" "$LOG")
    echo "$SC: bridge ran rivet-apply --other-remove $n time(s) (want 2)"
    [ "$n" = 2 ] || EXTRA=bad
    if python3 -c "import json,sys; d=json.load(open(sys.argv[1])); sys.exit(any(i['id']=='ha:update.matter_server_update' for i in d['elsewhere']['items']))" "$QAHOME/.local/state/rivet/state.json"; then
      echo "$SC: the row is gone from the scratch state.json"; else echo "$SC: the row is still in the scratch state.json"; EXTRA=bad; fi
  fi
  if [ "$SC" = other-machines-page ]; then
    # what the bridge ran for the page's three clicks, in order, and what the routine run then wrote on the fake Mac
    got=$(grep -o 'machine answer: .*' "$LOG" | sed 's/.* --machine-/--machine-/' | tr '\n' '|')
    want='--machine-routine laptop --on|--machine-keep laptop --package cask:rar|--machine-routine laptop --off|'
    echo "$SC: the bridge ran: ${got:-nothing}"
    [ "$got" = "$want" ] || { echo "$SC: wanted $want"; EXTRA=bad; }
    got=$(grep '^APPLY ' "$QAHOME/.local/state/rivet/fake-ssh.log" 2>/dev/null | tr '\n' '|')
    want='APPLY brew formula gh jq ripgrep libpng openssl@3|APPLY brew cask maccy|APPLY fix-restart postgresql@17|'
    echo "$SC: writes the fake Mac received: ${got:-none}"
    [ "$got" = "$want" ] || { echo "$SC: wanted $want"; EXTRA=bad; }
  fi
  if [ "$SC" = other-machines-apply ]; then
    # what the "machines" were actually sent: these three writes, in this order, nothing else
    got=$(grep '^APPLY ' "$QAHOME/.local/state/rivet/fake-ssh.log" 2>/dev/null | tr '\n' '|')
    want='APPLY brew formula ffmpeg gh jq ripgrep aom x265 libpng openssl@3|APPLY brew cask maccy|APPLY apt docker-ce syncthing|'
    # 2026-12-27 e: and what could not go in is remembered for the next check
    if python3 -c "import json,sys; d=json.load(open(sys.argv[1]))['laptop']['brew']; print('$SC: remembered:', {k: v['why'] for k, v in d.items()}); sys.exit(sorted(d) != ['maccy', 'openssl@3'])" "$QAHOME/.local/state/rivet/machines-left.json"; then :; else EXTRA=bad; fi
    echo "$SC: writes the fake machines received: ${got:-none}"
    [ "$got" = "$want" ] || { echo "$SC: wanted $want"; EXTRA=bad; }
  fi
  if [ "$SC" = other-machines-tailscale ]; then
    got=$(grep '^APPLY ' "$QAHOME/.local/state/rivet/fake-ssh.log" 2>/dev/null | tr '\n' '|')
    echo "$SC: writes the fake machines received: ${got:-none} (want one: APPLY tailscale-auto)"
    [ "$got" = 'APPLY tailscale-auto|' ] || EXTRA=bad
  fi
  if [ "$SC" = other-machines-password ]; then
    # one attempt per answer in the box plus one per run, each write once, and the password nowhere on disk or in the log
    got=$(grep -E '^(APPLY|PASSWORD) ' "$QAHOME/.local/state/rivet/fake-ssh.log" 2>/dev/null | tr '\n' '|')
    want='PASSWORD check wrong|PASSWORD check right|PASSWORD check right|APPLY brew cask maccy|PASSWORD check right|PASSWORD check right|APPLY apt docker-ce syncthing|'
    echo "$SC: the fake machines saw: ${got:-nothing}"
    [ "$got" = "$want" ] || { echo "$SC: wanted $want"; EXTRA=bad; }
    if grep -rlE 'c4nary-pw|not-the-one' "$QAHOME" "$LOG"; then echo "$SC: the password is in the files above"; EXTRA=bad
    else echo "$SC: the password is in no file of the scratch HOME and not in the app's log"; fi
  fi
  if [ "$SC" = other-machines-remove ]; then
    got=$(grep -E '^(APPLY|PASSWORD) ' "$QAHOME/.local/state/rivet/fake-ssh.log" 2>/dev/null | tr '\n' '|')
    want='APPLY uninstall formula icu4c@76|APPLY uninstall formula icu4c@77|APPLY uninstall cask rar|PASSWORD check wrong|PASSWORD check right|PASSWORD check right|APPLY uninstall cask rar|'
    echo "$SC: the fake machine saw: ${got:-none}"
    [ "$got" = "$want" ] || { echo "$SC: wanted $want"; EXTRA=bad; }
    if grep -rlE 'c4nary-pw|not-the-one' "$QAHOME" "$LOG"; then echo "$SC: the password is in the files above"; EXTRA=bad
    else echo "$SC: the password is in no file of the scratch HOME and not in the app's log"; fi
  fi
  if [ "$SC" = other-machines-fix ]; then
    got=$(grep '^APPLY fix' "$QAHOME/.local/state/rivet/fake-ssh.log" 2>/dev/null | tr '\n' '|')
    # 2026-12-27 s: the first three are the update's own steps
    want='APPLY fix-install x265|APPLY fix-link gh|APPLY fix-restart postgresql@17|APPLY fix-restart postgresql@17|APPLY fix-restart postgresql@17|APPLY fix-install x265|'
    if grep -rl 'c4nary-pw' "$QAHOME" "$LOG"; then echo "$SC: the password is in the files above"; EXTRA=bad; fi
    echo "$SC: repairs the fake Mac received: ${got:-none}"
    [ "$got" = "$want" ] || { echo "$SC: wanted $want"; EXTRA=bad; }
  fi
  if [ "$SC" = other-machines-apple ]; then
    got=$(grep -E '^(APPLY|PASSWORD) ' "$QAHOME/.local/state/rivet/fake-ssh.log" 2>/dev/null | tr '\n' '|')
    want='PASSWORD check right|PASSWORD check right|APPLY softwareupdate Command Line Tools for Xcode 27.3-27.3|PASSWORD check right|PASSWORD check right|APPLY macos-restart macOS 27.3.1-26C91|'
    echo "$SC: the fake Mac saw: ${got:-nothing}"
    [ "$got" = "$want" ] || { echo "$SC: wanted $want"; EXTRA=bad; }
    if grep -rlE 'c4nary-pw' "$QAHOME" "$LOG"; then echo "$SC: the password is in the files above"; EXTRA=bad
    else echo "$SC: the password is in no file of the scratch HOME and not in the app's log"; fi
  fi
  if [ "$SC" = other-machines-routine ]; then
    got=$(grep '^APPLY ' "$QAHOME/.local/state/rivet/fake-ssh.log" 2>/dev/null | tr '\n' '|')
    want='APPLY brew formula gh jq ripgrep libpng openssl@3|APPLY brew cask maccy|APPLY fix-restart postgresql@17|'      # not ffmpeg, x265, aom
    echo "$SC: writes the fake Mac received: ${got:-none}"
    [ "$got" = "$want" ] || { echo "$SC: wanted $want"; EXTRA=bad; }
  fi
  if [ "$SC" = other-fix ]; then
    n=$(grep -c "other fix: .*--other-fix ha:update.alexa_media_player_update" "$LOG")
    echo "$SC: bridge ran rivet-apply --other-fix $n time(s) (want 1)"; [ "$n" = 1 ] || EXTRA=bad
    if python3 -c "import json,sys; d=json.load(open(sys.argv[1])); print('fake claude saw:', d['allowed'][:1], '... problems:', d['problems']); sys.exit(bool(d['problems']) or not d['session'])" "$QAHOME/.local/state/rivet/fake-claude-argv.json"; then :; else EXTRA=bad; fi
    k=$(grep -c '"step": "fix".*Fixed: HACS had downloaded' "$QAHOME/.local/state/rivet/logs/apply.log" 2>/dev/null)
    echo "$SC: apply.log has the Fix it result: $k line(s)"; [ "${k:-0}" -ge 1 ] || EXTRA=bad
  fi
  if [ "$SC" = other-hacs ]; then
    n=$(grep -c "other fix: " "$LOG")
    echo "$SC: Fix it processes started: $n (want 0)"; [ "$n" = 0 ] || EXTRA=bad
    if python3 -c "import json,sys; d=json.load(open(sys.argv[1])); r=[i for i in d['elsewhere']['items'] if i['id']=='ha:update.alexa_media_player_update'][0]['last_run']; print('$SC: scratch state.json last_run:', r['result'], r.get('link')); sys.exit(r['result']!='needs_you' or not r.get('link','').endswith('/hacs/dashboard'))" "$QAHOME/.local/state/rivet/state.json"; then :; else EXTRA=bad; fi
  fi
  if [ "$SC" = second-instance ]; then
    a=$(grep -c 'activate: Rivet is already open' "$LOG")
    w=$(grep -c 'ready\|\[QA\]\|serving' "$OUT/app-$SC-second.log")
    echo "$SC: first instance raised its window $a time(s) (want 1); the second served $w page line(s) (want 0)"
    { [ "$rc2" = 0 ] && [ "$a" = 1 ] && [ "$w" = 0 ] && [ "$dt" -lt 10000 ]; } || EXTRA=bad
  fi
  if [ "$SC" = abuse ]; then
    n=$(grep -c "other restart: .*--ha-restart" "$LOG")
    echo "$SC: Home Assistant restarts while it was unreachable: $n (want 0)"; [ "$n" = 0 ] || EXTRA=bad
    k=$(grep -c "health: .*--fix doc-portal" "$LOG")
    echo "$SC: health fixes run by the bridge: $k (want 1)"; [ "$k" = 1 ] || EXTRA=bad
  fi
  if [ "$SC" = abuse-noclaude ]; then
    n=$(grep -c "other fix: \|doctor diagnose: " "$LOG")
    echo "$SC: Fix it processes started: $n (want 0)"; [ "$n" = 0 ] || EXTRA=bad
  fi
  if [ "$SC" = release ]; then
    n=$(grep -c "release reboot:" "$LOG")
    echo "$SC: restarts into the installer started by the bridge: $n (want 0: the driver never clicks Restart now)"; [ "$n" = 0 ] || EXTRA=bad
    [ -e "$QAHOME/.local/state/rivet/release-reboot.calls" ] && { echo "$SC: fake-apply --release-reboot was called"; EXTRA=bad; }
    grep -q '\[QA\] release: FAIL' "$LOG" && EXTRA=bad
  fi
  if [ "$SC" = steam ]; then
    n=$(cat "$QAHOME/.local/state/rivet/fake-collect.calls" 2>/dev/null | wc -l)
    echo "$SC: collector runs: $n (want 0)"; [ "$n" = 0 ] || EXTRA=bad
    k=$(grep -c '^kill com.valvesoftware.Steam' "$FAKE_STEAM_DIR/flatpak.calls" 2>/dev/null)
    echo "$SC: flatpak kill calls: $k (want 2)"; [ "$k" = 2 ] || EXTRA=bad
    grep -q '\[QA\] steam: FAIL' "$LOG" && EXTRA=bad
    python3 -c "import json,sys; d=json.load(open(sys.argv[1])); print('$SC: state.json on disk: steam_running=%s blocked_count=%s checked_at=%s' % (d['flags']['steam_running'], d['flags']['blocked_count'], d['checked_at']))" "$QAHOME/.local/state/rivet/state.json"
  fi
  if [ "$SC" = leftovers ]; then
    # what the daemon was asked to do, in order: nothing for the refused run, never a removal of more than was planned
    got=$(tr '\n' '|' < "$QAHOME/.local/state/rivet/leftovers-tx.log" 2>/dev/null)
    want='Upgrade 5|Remove 29|Remove 29|Remove 15|Install 27|'
    echo "$SC: transactions: ${got:-none}"; [ "$got" = "$want" ] || { echo "$SC: wanted $want"; EXTRA=bad; }
    got=$(grep -o 'machine answer: .*' "$LOG" | sed 's/.*--leftover-//' | tr '\n' '|'); P='program subversion.x86_64'
    K() { printf 'keep %s.x86_64|keep %s.x86_64 --off|' "$1" "$1"; }      # Keep it, then Offer it again
    want="$(K vpnc)$P|$(K subversion)$P|$(K evince-libs)"
    echo "$SC: answers: $got"; [ "$got" = "$want" ] || { echo "$SC: wanted $want"; EXTRA=bad; }
  fi
  if [ "$SC" = other-local ]; then
    # the script ran once per Continue (4), never for a Not now, always with 0 arguments; ruff went before the plug
    got=$(sort "$QAHOME/lamp/calls" 2>/dev/null | uniq -c | sed 's/^ *//')
    echo "$SC: the script was run: ${got:-never}"
    [ "$got" = "4 0|ha:update.smart_plug_firmware|Smart Plug Firmware|1.0.08|1.0.10" ] || EXTRA=bad
    seq=$(grep -oE "\[rivet\] other update: .*--other-update .*" "$LOG" | sed 's/.*--other-update //' | tr '\n' '|')
    P="ha:update.smart_plug_firmware --confirmed|"; want="uv:ruff|$P$P$P$P"
    echo "$SC: bridge order: ${seq:-nothing}"; [ "$seq" = "$want" ] || { echo "$SC: wanted $want"; EXTRA=bad; }
  fi
  case "$SC" in other-tick|other-tick-fail|other-tick-only)
    # the order the bridge started things in (2026-12-30): rivet-apply --plan and Home Assistant's row at once, this
    # PC's row after the system update, and not at all when that failed
    seq=$(grep -oE "\[rivet\] (apply: .*--plan|other update: .*--other-update [^ ]+)" "$LOG" | sed -E 's/.*apply: .*/apply/; s/.*--other-update /other:/' | tr '\n' ' ')
    want=$(case "$SC" in other-tick) echo "apply other:ha:update.samba_share_update other:uv:ruff ";; other-tick-fail) echo "apply other:ha:update.samba_share_update ";; other-tick-only) echo "other:npm:verdaccio other:npm:pnpm ";; esac)
    echo "$SC: bridge order: ${seq:-nothing} (want: $want)"; [ "$seq" = "$want" ] || EXTRA=bad
    if [ "$SC" = other-tick ]; then
      n=$(grep -c "refresh: deferred until the ticked" "$LOG")
      echo "$SC: the post-apply check waited for the ticked rows: $n (want 1)"; [ "$n" = 1 ] || EXTRA=bad
    fi ;;
  esac
  case "$SC" in other-hacore|other-hacore-none)
    n=$(grep -c "other update: .*--other-update ha:update.home_assistant_core_update --confirmed" "$LOG")
    echo "$SC: bridge ran the core install with --confirmed $n time(s) (want 1)"; [ "$n" = 1 ] || EXTRA=bad
    if python3 -c "import json,sys; r=[p for m,p in json.load(open(sys.argv[1])) if m=='POST']; print('$SC: fake HA got POSTs:', r); sys.exit(r != ['/api/config/core/check_config','/api/services/update/install'])" "$QAHOME/.local/state/rivet/fake-ha-requests.json"; then :; else EXTRA=bad; fi ;;
  esac
  if [ "$SC" = other-haos ]; then
    seq=$(grep -oE "\[rivet\] other update: .*--other-update .*" "$LOG" | sed -E 's/.*--other-update //' | tr '\n' ' ')
    want="ha:update.home_assistant_operating_system_update ha:update.samba_share_update ha:update.home_assistant_operating_system_update "
    echo "$SC: bridge order: ${seq:-nothing} (want: $want)"; [ "$seq" = "$want" ] || EXTRA=bad
    for n in 1 2; do
      python3 -c "import json,sys; r=[p for m,p in json.load(open(sys.argv[1])) if m=='POST']; print('$SC: run $n, fake HA got POSTs:', r); sys.exit(r != ['/api/config/core/check_config','/api/services/update/install'])" "$QAHOME/.local/state/rivet/fake-ha-requests-$n.json" || EXTRA=bad
    done
  fi
  if [ "$SC" = other-lanes-after ]; then
    awk '{ s[$3]=$1; e[$3]=$2; n[$3]++ } END { m="machine:laptop:brew"; h="ha:update.samba_share_update"
        printf "other-lanes-after: the system update ended, then after %.1f s the MacBook and after %.1f s Home Assistant began\n", s[m]-e["system"], s[h]-e["system"]
        exit !(n["system"]==1 && n[m]==1 && n[h]==1 && s[m]>=e["system"] && s[h]>=e["system"] && s[m]<e[h] && s[h]<e[m]) }' \
      "$QAHOME/.local/state/rivet/lanes-times.log" || EXTRA=bad
  fi
  if [ "$SC" = other-lanes ]; then
    n=$(grep -c "the page's process ended .*loading it again" "$LOG")
    echo "$SC: the page was killed and loaded again $n time(s) (want 1)"; [ "$n" = 1 ] || EXTRA=bad
    python3 "$HERE/qa/lanes-times.py" "$QAHOME/.local/state/rivet/lanes-times.log" || EXTRA=bad
    ls "$QAHOME/.local/state/rivet/logs" | grep '^apply' | tr '\n' ' '; echo "<- log files"
  fi
  case "$SC" in frozen|frozen-long|frozen-open|frozen-alone)
    # every ticked row ran exactly once, whatever the page did
    got=$(awk '{ print $3 }' "$QAHOME/.local/state/rivet/lanes-times.log" | sort | tr '\n' ' ')
    want="ha:update.home_assistant_operating_system_update ha:update.samba_share_update machine:laptop:brew system uv:ruff "
    echo "$SC: ran: $got"; [ "$got" = "$want" ] || { echo "$SC: wanted $want"; EXTRA=bad; } ;;
  esac
  case "$SC" in window|window-result) ;; *) false ;; esac && rm -f "$QAHOME"/.local/state/rivet/logs/apply*.log*
  if [ "$SC" = flood ]; then
    F=$QAHOME/.local/state/rivet
    for step in install:apply.log other:apply-ha.log; do
      want=$(awk -v s="${step%%:*}" '$1 == s { n += $2 } END { print n + 0 }' "$F/flood-lines"); n=$(cat "$F/logs/${step#*:}" "$F/logs/${step#*:}.1" 2>/dev/null | grep -c '"log": "flood ')
      echo "$SC: ${step#*:} has $n of the $want lines that were printed"; { [ "$n" = "$want" ] && [ "$n" -ge 3000 ]; } || EXTRA=bad
    done
    rm -f "$F"/logs/apply*.log*      # 100 MB of nothing
  fi
  if [ "$LIB" != /dev/null ] && grep -a 'CONSOLE.*ERROR\|receive(.*failed\|hit a bug' "$LOG" | head -5 | grep .; then
    echo "$SC: the page's console has the errors above"; EXTRA=bad
  fi
  if [ "${SC%-died}" = newer ]; then
    n=$(grep -c 'qa: new python code' "$LOG"); m=$(grep -c "new python code, pid $PY\$" "$LOG")
    echo "$SC: the new Python code started $n time(s) (want 1), and it is the process that is running: $m (want 1)"
    { [ "$n" = 1 ] && [ "$m" = 1 ]; } || EXTRA=bad
    grep -q '\[QA\] newer: FAIL' "$LOG" && EXTRA=bad
    if [ "$SC" = newer-died ] && ! grep -q 'restarting Rivet, not loading a newer page into this window' "$LOG"; then
      echo "$SC: the app did not say that it restarts instead of loading the newer page"; EXTRA=bad
    fi
    if kill -0 "$PY" 2>/dev/null; then echo "$SC: the app outlived the stop"; EXTRA=bad; fi
  fi
  if [ "$SC" = triage-late ]; then grep -q '\[QA\] triage-late: FAIL' "$LOG" && EXTRA=bad; fi
  if [ "$SC" = flatpak-groups ]; then grep -q '\[QA\] flatpak-groups: FAIL' "$LOG" && EXTRA=bad; fi
  if [ "$SC" = other-bulk ]; then
    n=$(grep -c "other restart: .*--ha-restart" "$LOG")
    echo "$SC: bridge restarted Home Assistant $n time(s) (want 1)"; [ "$n" = 1 ] || EXTRA=bad
  fi
  if grep -q 'DRIVER DONE' "$LOG" && [ "$ticks" -lt 30 ] && [ "$EXTRA" = ok ]; then echo "$SC: PASS"; else echo "$SC: FAIL"; tail -20 "$LOG"; return 1; fi
}

FAILED=0
for S in $SCENARIOS; do
  if [ -n "${QA_WORKER:-}" ]; then
    mkdir "$QA_WORK/claim-$S" 2>/dev/null || continue   # mkdir is the lock: another worker has this one
    run_scenario "$S" > "$QA_WORK/$S.out"; echo $? > "$QA_WORK/rc.$QA_WORKER"
    mv "$QA_WORK/rc.$QA_WORKER" "$QA_WORK/$S.rc"
  else
    run_scenario "$S" || FAILED=1
  fi
done
kill $SH ${HOLDER:-} 2>/dev/null; wait 2>/dev/null
[ -n "${QA_WORKER:-}" ] && exit 0
# shellcheck disable=SC2086
monitor_note "$OUT" $SCENARIOS
ls -l "$OUT/shots" 2>/dev/null | tail -n +2
[ "$FAILED" = 0 ] && echo "E2E PASS" || { echo "E2E FAIL"; exit 1; }
