#!/bin/bash
# Repeatable speed numbers for Rivet, on fixtures only: a private D-Bus session, one nested headless
# gnome-shell, a scratch HOME, the fake backends. Never the live session, never a real package tool.
#
#   scripts/perf.sh                 measure, print the table, write $OUT/perf.json
#   scripts/perf.sh --save NAME     also write docs/perf/NAME.json and docs/perf/NAME.md
#   scripts/perf.sh --compare NAME  measure and print the change against docs/perf/NAME.json
#
# What it measures, and why these:
#   start_page_ms      launcher started -> page loaded (GTK + WebKit start; what a click on the icon costs)
#   start_list_ms      launcher started -> the update list is on screen
#   render300_ms ...   the page's own work on a 300-update day (render, accordion, checkbox, filter key)
#   rss_mb             memory of the app and its WebKit processes with the list up (Pss)
#   idle_ticks         CPU ticks in 3 s with the window idle (100 = one core); a busy main loop shows here
#   after_run_ticks    CPU ticks in the 8 s after an update run reached "Done" (redraw after a run)
#   collect_fixture_ms rivet-collect on a fixture (Python start + rules + state.json write)
#   steam_check_ms     the Steam-only re-check that runs on every window focus
#   ui_bytes           app.js + style.css + index.html (parsed on every start)
#   scroll_fps ...     a real wheel (injected into the nested shell) over a 300-update list with the
#                      accordion open: frames shown a second, 95th percentile gap, click to first frame,
#                      CPU ticks a second of the app and of WebKit (app/qa/scroll-wheel.py explains them)
# Scrolling depends on the renderer. The default run (software, 1280x860) guards the page: a costly
# style or a slow wheel handler. RIVET_TEST_GPU=1 scrolls a 2042x1680 window on a 3840x2160 monitor at
# 125% on the graphics card, and is the only one that sees how GTK takes over WebKit's frames (the
# 2026-12-27 lag). Compare it with a baseline saved the same way (docs/perf/baseline-gpu).
# The real collector is not measured here: its time is dnf5, flatpak, fwupd and the network.
#
# Environment: RIVET_PYTHON (default /usr/bin/python3), RIVET_PERF_OUT (default a fresh directory
# under ~/.cache/rivet-perf), RIVET_PERF_STARTS (app launches, default 5), RIVET_TEST_GPU=1 (use the
# graphics card; the default is Mesa's software renderer, so numbers compare across machines' load),
# RIVET_PERF_ONLY=scroll (only the scroll part, about 40 s), RIVET_PERF_SLOW=MS (a wheel handler that
# blocks that long: proves the scroll numbers react).
set -u
ROOT=$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)
PY=${RIVET_PYTHON:-/usr/bin/python3}; [ -x "$PY" ] || PY=$(command -v python3)
export PATH="$(dirname "$PY"):$PATH"
if [ "${RIVET_TEST_GPU:-}" != 1 ]; then
  export LIBGL_ALWAYS_SOFTWARE=1 __GLX_VENDOR_LIBRARY_NAME=mesa
  [ -e /usr/share/glvnd/egl_vendor.d/50_mesa.json ] && export __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/50_mesa.json
fi
if [ -z "${RIVET_PERF_OUT:-}" ]; then RIVET_PERF_OUT="${XDG_CACHE_HOME:-$HOME/.cache}/rivet-perf/$(date +%Y%m%d-%H%M%S)-$$"; fi
mkdir -p "$RIVET_PERF_OUT"; RIVET_PERF_OUT=$(cd "$RIVET_PERF_OUT" && pwd); export RIVET_PERF_OUT
. "$ROOT/app/qa/private-runtime.sh"     # re-executes this script on a private runtime dir and bus
. "$ROOT/app/qa/nested-shell.sh"        # qa_mask_services, qa_wait_display
OUT=$RIVET_PERF_OUT
MODE=""; NAME=""
case "${1:-}" in --save|--compare) MODE=$1; NAME=${2:?name}; ;; "") ;; *) sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;; esac
APPDIR=$ROOT/app
N=${RIVET_PERF_STARTS:-5}
ms() { echo $(( $(date +%s%N) / 1000000 )); }
median() { sort -n | awk '{ a[NR] = $1 } END { if (NR) print a[int((NR + 1) / 2)]; else print "null" }'; }

ONLY=${RIVET_PERF_ONLY:-}
qa_mask_services
if [ -z "$ONLY" ]; then
rm -f "$OUT/shell.log"
gnome-shell --headless --wayland --no-x11 --virtual-monitor 1280x860 > "$OUT/shell.log" 2>&1 &
SH=$!
trap 'kill $SH 2>/dev/null' EXIT
WD=$(qa_wait_display "$OUT/shell.log")
[ -n "$WD" ] || { echo "no headless wayland display"; tail -5 "$OUT/shell.log"; exit 1; }
sleep 3
fi

launch() {   # launch TAG DRIVER SCENARIO: starts the app, sets APP LOG T0
  # no RIVET_QA_SHOTS: a driver's qaShot is then a no-op, so no PNG encode lands in the CPU samples
  local tag=$1 driver=$2 sc=$3 updater=${4:-$APPDIR/rivet-updater}
  QAHOME=$OUT/home-$tag; rm -rf "$QAHOME"; mkdir -p "$QAHOME/fakebin" "$QAHOME/fake-steam"
  ln -sfn "$APPDIR/qa/fake-flatpak.sh" "$QAHOME/fakebin/flatpak"; touch "$QAHOME/fake-steam/steam-running"
  [ -n "${WINSIZE:-}" ] && { mkdir -p "$QAHOME/.config/rivet"; echo "$WINSIZE" > "$QAHOME/.config/rivet/window.json"; }
  LOG=$OUT/app-$tag.log
  { echo "const SCENARIO = \"$sc\", SCROLL_SLOW_MS = ${RIVET_PERF_SLOW:-0};"; cat "$driver"; } > "$OUT/driver-$tag.js"
  T0=$(ms)
  env HOME="$QAHOME" RIVET_STATE_DIR="$QAHOME/.local/state/rivet" WAYLAND_DISPLAY="$WD" GDK_BACKEND=wayland \
    PATH="$QAHOME/fakebin:$PATH" FAKE_STEAM_DIR="$QAHOME/fake-steam" \
    RIVET_APPLY_CMD="python3 $APPDIR/qa/fake-apply.py" RIVET_FAKE_SCENARIO="$sc" \
    RIVET_DOCTOR_CMD="python3 $APPDIR/qa/fake-doctor.py" RIVET_COLLECT_CMD="python3 $APPDIR/qa/fake-collect.py" \
    RIVET_QA_JS="$OUT/driver-$tag.js" RIVET_NO_NOTIFY=1 RIVET_SCROLL_APPDIR="$APPDIR" RIVET_SCROLL_LOG="$OUT/frames-$tag" \
    "$updater" --demo > "$LOG" 2>&1 &
  APP=$!
}
wait_log() {  # wait_log PATTERN SECONDS: prints the ms since T0 when PATTERN showed up
  local i
  for i in $(seq 1 $(( $2 * 100 ))); do
    if grep -aq "$1" "$LOG" 2>/dev/null; then echo $(( $(ms) - T0 )); return 0; fi
    sleep 0.01
  done
  echo null; return 1
}
app_py() { pgrep -P "$APP" -f rivet_app.py | head -1; }
ticks() { awk '{ print $14 + $15 }' "/proc/$1/stat" 2>/dev/null || echo 0; }
stop_app() { local py; py=$(app_py); kill "$APP" 2>/dev/null; sleep 1; [ -n "$py" ] && kill "$py" 2>/dev/null; wait "$APP" 2>/dev/null; }
tree_pss_mb() {  # Pss of a process and everything under it, in MB
  local p=$1 all c; all="$p"
  for c in $(pgrep -P "$p"); do all="$all $c $(pgrep -P "$c" | tr '\n' ' ')"; done
  for c in $all; do awk '/^Pss:/ { print $2 }' "/proc/$c/smaps_rollup" 2>/dev/null; done | awk '{ s += $1 } END { printf "%.0f", s / 1024 }'
}

: > "$OUT/perf-lines"
if [ -z "$ONLY" ]; then
# ---- start-up, page work, memory, idle (N launches; the first one is the cold one)
: > "$OUT/start_page"; : > "$OUT/start_list"; : > "$OUT/rss"; : > "$OUT/idle"
for i in $(seq 1 "$N"); do
  launch "perf$i" "$APPDIR/qa/driver-perf.js" ok
  wait_log 'RIVET_QA_JS: running' 30 >> "$OUT/start_page"
  wait_log '\[PERF\] list_ms=' 30 >> "$OUT/start_list"
  [ "$i" = 1 ] && { cp "$OUT/start_page" "$OUT/start_page_first"; cp "$OUT/start_list" "$OUT/start_list_first"; }
  wait_log '\[PERF\] DRIVER' 60 > /dev/null
  grep -ao '\[PERF\] [a-z0-9_]*=[0-9.a-z]*' "$LOG" | sed 's/^\[PERF\] //' >> "$OUT/perf-lines"
  sleep 8      # the last render settles; e2e waits 6 s before the same sample
  PYP=$(app_py)
  if [ -n "$PYP" ]; then
    tree_pss_mb "$PYP" >> "$OUT/rss"; echo >> "$OUT/rss"
    a=$(ticks "$PYP"); sleep 3; b=$(ticks "$PYP"); echo $(( b - a )) >> "$OUT/idle"
  fi
  stop_app
done

# ---- the 8 s after an update run reached "Done" (driver.js, fake-apply `warn`)
: > "$OUT/after"
for i in 1 2 3; do
  launch "run$i" "$APPDIR/qa/driver.js" warn
  if wait_log 'DRIVER DONE' 60 > /dev/null; then
    PYP=$(app_py); a=$(ticks "$PYP"); sleep 8; b=$(ticks "$PYP"); echo $(( b - a )) >> "$OUT/after"
  fi
  stop_app
done
kill $SH 2>/dev/null; trap - EXIT

# ---- backend on fixtures (no shell needed)
: > "$OUT/collect"; : > "$OUT/steam"
BH=$OUT/home-backend; mkdir -p "$BH/fakebin" "$BH/fake-steam" "$BH/.local/state/rivet"
ln -sfn "$APPDIR/qa/fake-flatpak.sh" "$BH/fakebin/flatpak"
for i in $(seq 1 9); do
  a=$(ms)
  HOME="$BH" RIVET_STATE_DIR="$BH/.local/state/rivet" RIVET_CONFIG_DIR="$BH/.config/rivet" RIVET_NO_NOTIFY=1 RIVET_NO_RELEASE=1 \
    "$PY" "$ROOT/backend/rivet_collect.py" --no-llm --quiet --no-elsewhere --fixture "$ROOT/backend/fixtures/flatpak-steam.json" > "$OUT/collect.log" 2>&1
  echo $(( $(ms) - a )) >> "$OUT/collect"
done
cp "$APPDIR/ui/sample-state.json" "$BH/.local/state/rivet/state.json"
for i in $(seq 1 9); do
  a=$(ms)
  HOME="$BH" RIVET_STATE_DIR="$BH/.local/state/rivet" RIVET_CONFIG_DIR="$BH/.config/rivet" PATH="$BH/fakebin:$PATH" FAKE_STEAM_DIR="$BH/fake-steam" \
    "$PY" "$ROOT/backend/steam_check.py" > "$OUT/steam.log" 2>&1
  echo $(( $(ms) - a )) >> "$OUT/steam"
done

fi

# ---- scrolling: a shell of its own with default settings (no extensions, no first-run dialog, a known
# monitor), the real launcher, and scroll-app.py in the place of rivet_app.py
if [ "${RIVET_TEST_GPU:-}" = 1 ]; then MON=3840x2160@60 SCALE=1.25 WINSIZE='{"width": 2042, "height": 1680}'
else MON=1280x860@60 SCALE=1 WINSIZE='{"width": 1280, "height": 860}'; fi
SHH=$OUT/home-shell; rm -rf "$SHH"; mkdir -p "$SHH/.config/glib-2.0/settings" "$OUT/scroll-app"
printf "[org/gnome/shell]\nwelcome-dialog-last-shown-version='999'\n" > "$SHH/.config/glib-2.0/settings/keyfile"
cp "$APPDIR/rivet-updater" "$OUT/scroll-app/"; ln -sfn "$APPDIR/qa/scroll-app.py" "$OUT/scroll-app/rivet_app.py"
rm -f "$OUT/shell-scroll.log"
env HOME="$SHH" XDG_CONFIG_HOME="$SHH/.config" XDG_DATA_HOME="$SHH/.local/share" XDG_CACHE_HOME="$SHH/.cache" GSETTINGS_BACKEND=keyfile \
  gnome-shell --headless --wayland --no-x11 --virtual-monitor "$MON" > "$OUT/shell-scroll.log" 2>&1 &
SH=$!
trap 'kill $SH 2>/dev/null' EXIT
WD=$(qa_wait_display "$OUT/shell-scroll.log")
[ -n "$WD" ] || { echo "no headless wayland display (scroll)"; tail -5 "$OUT/shell-scroll.log"; exit 1; }
sleep 3
"$PY" "$APPDIR/qa/scroll-wheel.py" scale "$SCALE" && sleep 1
launch scroll "$APPDIR/qa/driver-perf.js" scroll "$OUT/scroll-app/rivet-updater"
if wait_log '\[PERF\] SCROLL READY' 30 > /dev/null; then
  "$PY" "$APPDIR/qa/scroll-wheel.py" run "$OUT/frames-scroll" "$(app_py)" > "$OUT/scroll"
  # the list must really have moved: frames of a page that stood still would look fine
  if [ "$(grep -ao '\[PERF\] scrolled=[0-9]*' "$LOG" | sed 's/.*=//' | sort -n | tail -1)" -gt 1000 ] 2>/dev/null; then
    cat "$OUT/scroll" >> "$OUT/perf-lines"
  else echo "scroll: the list did not move, no numbers" >&2; fi
else echo "scroll: the page never got ready, see $LOG" >&2; fi
stop_app
kill $SH 2>/dev/null; trap - EXIT

"$PY" - "$OUT" "$ROOT" "$MODE" "$NAME" <<'PY'
import json, os, statistics, subprocess, sys
out, root, mode, name = sys.argv[1:5]
def nums(f):
    try: return [float(x) for x in open(os.path.join(out, f)).read().split() if x != "null"]
    except OSError: return []
def med(v): return round(statistics.median(v), 1) if v else None
lines = {}
for ln in open(os.path.join(out, "perf-lines")):
    k, _, v = ln.strip().partition("=")
    if v not in ("", "null") and k not in ("DRIVER",):
        try: lines.setdefault(k, []).append(float(v))
        except ValueError: pass
m = {
    "start_page_ms": med(nums("start_page")), "start_page_first_ms": med(nums("start_page_first")),
    "start_list_ms": med(nums("start_list")), "start_list_first_ms": med(nums("start_list_first")),
    "page_list_ms": med(lines.get("list_ms", [])),
    "render300_ms": med(lines.get("render300_ms", [])), "accordion300_ms": med(lines.get("accordion300_ms", [])),
    "click300_ms": med(lines.get("click300_ms", [])), "filter300_ms": med(lines.get("filter300_ms", [])),
    "rss_mb": med(nums("rss")), "idle_ticks": med(nums("idle")), "after_run_ticks": med(nums("after")),
    "collect_fixture_ms": med(nums("collect")), "steam_check_ms": med(nums("steam")),
    **{k: med(lines.get(k, [])) for k in ("scroll_fps", "scroll_gap_ms", "scroll_first_ms", "scroll_app_ticks", "scroll_web_ticks")},
    "ui_bytes": sum(os.path.getsize(os.path.join(root, "app/ui", f)) for f in ("app.js", "style.css", "index.html")),
}
try: rev = subprocess.run(["git", "-C", root, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
except Exception: rev = ""
doc = {"schema": 1, "commit": rev, "starts": len(nums("start_page")), "renderer": "gpu" if os.environ.get("RIVET_TEST_GPU") == "1" else "software",
       "cpus": os.cpu_count(), "metrics": m}
json.dump(doc, open(os.path.join(out, "perf.json"), "w"), indent=1)
what = {
    "start_page_ms": "launcher started to page loaded, median", "start_page_first_ms": "same, first launch of the run",
    "start_list_ms": "launcher started to list on screen, median", "start_list_first_ms": "same, first launch of the run",
    "page_list_ms": "page navigation start to list on screen", "render300_ms": "render a 300-update day",
    "accordion300_ms": "open the routine accordion (300 updates)", "click300_ms": "one checkbox click (300 updates)",
    "filter300_ms": "one filter keystroke (300 updates)", "rss_mb": "app + WebKit processes, Pss, list up",
    "idle_ticks": "CPU ticks in 3 s, idle window (100 = one core)", "after_run_ticks": "CPU ticks in the 8 s after a run's Done",
    "collect_fixture_ms": "rivet-collect on a fixture", "steam_check_ms": "Steam-only re-check (every window focus)",
    "scroll_fps": "frames shown a second, steady scroll (300 updates; more is better)",
    "scroll_gap_ms": "gap between two of those frames, 95th percentile", "scroll_first_ms": "one wheel click to the first new frame, median",
    "scroll_app_ticks": "CPU ticks a second while scrolling, app (100 = one core)", "scroll_web_ticks": "same, WebKit's web process",
    "ui_bytes": "app.js + style.css + index.html",
}
if os.environ.get("RIVET_PERF_ONLY"): m = {k: v for k, v in m.items() if k.startswith("scroll_")}
base = None
if mode == "--compare":
    base = json.load(open(os.path.join(root, "docs/perf", name + ".json")))["metrics"]
rows = ["| metric | value |" + (" %s | change |" % name if base else "") + " what |", "|---|---|" + ("---|---|" if base else "") + "---|"]
for k, v in m.items():
    extra = ""
    if base is not None:
        b = base.get(k)
        ch = "" if not b or v is None else "%+.0f%%" % ((v - b) / b * 100)
        extra = " %s | %s |" % (b, ch)
    rows.append("| %s | %s |%s %s |" % (k, v, extra, what[k]))
table = "\n".join(rows)
print(table)
if mode == "--save":
    d = os.path.join(root, "docs/perf"); os.makedirs(d, exist_ok=True)
    json.dump(doc, open(os.path.join(d, name + ".json"), "w"), indent=1); open(os.path.join(d, name + ".json"), "a").write("\n")
    open(os.path.join(d, name + ".md"), "w").write(
        "# Rivet speed: %s\n\n`scripts/perf.sh --save %s` at %s, %s renderer, %d CPUs, %d app launches.\n"
        "Fixtures only (nested headless shell, scratch HOME, fake backends).\n\n%s\n" % (name, name, rev or "?", doc["renderer"], doc["cpus"], doc["starts"], table))
    print("saved docs/perf/%s.json and .md" % name)
print("raw files: " + out)
PY
