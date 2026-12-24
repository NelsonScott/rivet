#!/bin/bash
# One entry point for every test in the tree, by how long it takes.
#
#   scripts/test.sh small     backend unit tests (one process per module, in parallel) + look contrast.
#                             No network, no window, no GPU. Run on every change.
#   scripts/test.sh medium    the bridge selftest and the real app in nested headless gnome-shells
#                             (qa-e2e.sh, e2e-hardening.sh, the shell extension). Local only, fakes only.
#   scripts/test.sh heavy     what needs this machine's own data or its live session (see `list`).
#   scripts/test.sh all       small, then medium, then heavy; stops at the first tier that fails.
#   scripts/test.sh list      what is in each tier, with counts. Runs nothing.
#
# Environment:
#   RIVET_PYTHON      the interpreter (default /usr/bin/python3: PyGObject and python3-rpm are system
#                     packages, a uv / pyenv python first on PATH has neither)
#   RIVET_TEST_OUT    where logs and screenshots go (default: a fresh directory under
#                     ${XDG_CACHE_HOME:-~/.cache}/rivet-test; PNGs are large, so not /tmp)
#   RIVET_TEST_JOBS   parallel jobs for the backend modules (default: one per module)
#   RIVET_E2E_JOBS    headless shells qa-e2e.sh runs side by side (passed on as QA_JOBS)
#   RIVET_TEST_GPU=1  let the nested shells and WebKit use the graphics card. The default forces Mesa's
#                     software renderer, so a test run never competes for graphics memory.
#   RIVET_HEAVY_LIVE=1  heavy also runs qa-render.sh, which opens a window on the live session.
set -u
ROOT=$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)
PY=${RIVET_PYTHON:-/usr/bin/python3}
[ -x "$PY" ] || PY=$(command -v python3)
# every script below calls plain `python3`: make that the same interpreter
PYDIR=$(dirname "$PY"); export PATH="$PYDIR:$PATH"

BACKEND_MODULES=$(cd "$ROOT/backend/tests" && ls test_*.py | sort)
E2E_DEFAULT="ok warn fail crash held doctor recheck other other-row other-bulk other-remove other-fix other-hacs other-tick other-tick-fail other-tick-only other-hacore other-hacore-none looks abuse abuse-noclaude second-instance release steam flatpak-groups"
E2E_REAL="other-real looks-real flatpak-real"

RESULTS=()          # "status|seconds|name|detail"
TIER_FAILED=0
now() { date +%s.%N; }
since() { awk -v a="$1" -v b="$(now)" 'BEGIN { printf "%.1f", b - a }'; }

out_dir() {
  if [ -z "${OUT:-}" ]; then
    if [ -n "${RIVET_TEST_OUT:-}" ]; then OUT=$RIVET_TEST_OUT
    else OUT="${XDG_CACHE_HOME:-$HOME/.cache}/rivet-test/$(date +%Y%m%d-%H%M%S)-$$"; fi
    mkdir -p "$OUT"; OUT=$(cd "$OUT" && pwd)
  fi
}

record() {  # status seconds name detail
  RESULTS+=("$1|$2|$3|$4")
  [ "$1" = FAIL ] && TIER_FAILED=1
  printf '  %-4s %7ss  %s%s\n' "$1" "$2" "$3" "${4:+  ($4)}"
}

step() {    # name logfile command...   one test program, pass = exit 0
  local name=$1 log=$2; shift 2
  local t0; t0=$(now)
  if "$@" > "$log" 2>&1; then record ok "$(since "$t0")" "$name" ""
  else record FAIL "$(since "$t0")" "$name" "log: $log"; tail -n 25 "$log" | sed 's/^/      /'; fi
}

software_gl() {
  [ "${RIVET_TEST_GPU:-}" = 1 ] && return
  export LIBGL_ALWAYS_SOFTWARE=1 __GLX_VENDOR_LIBRARY_NAME=mesa
  local mesa=/usr/share/glvnd/egl_vendor.d/50_mesa.json
  [ -e "$mesa" ] && export __EGL_VENDOR_LIBRARY_FILENAMES=$mesa
}

count_backend() {
  (cd "$ROOT/backend" && "$PY" - <<'PY'
import collections, unittest
c = collections.Counter()
def walk(s):
    for t in s:
        if isinstance(t, unittest.TestSuite): walk(t)
        else: c[type(t).__module__] += 1
walk(unittest.defaultTestLoader.discover("tests"))
for m in sorted(c): print("    %-28s %d" % (m, c[m]))
print("    %-28s %d" % ("total", sum(c.values())))
PY
  )
}

# ------------------------------------------------------------------ small
tier_small() {
  out_dir; echo "small: logs in $OUT"
  local t0 jobs n=0 f pids=() names=() starts=()
  t0=$(now)
  jobs=${RIVET_TEST_JOBS:-$(echo "$BACKEND_MODULES" | wc -l)}
  for f in $BACKEND_MODULES; do
    while [ "$(jobs -rp | wc -l)" -ge "$jobs" ]; do wait -n; done
    ( cd "$ROOT/backend" && s=$(now) && "$PY" -m unittest discover -s tests -p "$f" > "$OUT/backend-${f%.py}.log" 2>&1
      rc=$?; echo "$rc $(awk -v a="$s" -v b="$(now)" 'BEGIN { printf "%.1f", b - a }')" > "$OUT/backend-${f%.py}.rc" ) &
  done
  wait
  local total=0 ran rc secs log
  for f in $BACKEND_MODULES; do
    log="$OUT/backend-${f%.py}.log"
    read -r rc secs < "$OUT/backend-${f%.py}.rc"
    ran=$(sed -n 's/^Ran \([0-9]*\) tests\{0,1\} in .*/\1/p' "$log" | tail -1); ran=${ran:-0}
    total=$((total + ran)); n=$((n + 1))
    if [ "$rc" = 0 ] && [ "$ran" -gt 0 ]; then record ok "$secs" "backend ${f%.py}" "$ran tests"
    else record FAIL "$secs" "backend ${f%.py}" "$ran tests, log: $log"; tail -n 30 "$log" | sed 's/^/      /'; fi
  done
  echo "  backend: $total tests in $n modules, $(since "$t0") s wall"
  step "look contrast" "$OUT/looks-contrast.log" "$PY" "$ROOT/app/qa/looks-contrast.py"
}

# ------------------------------------------------------------------ medium
inotify_note() {
  # The selftest's file-monitor checks need one free inotify instance; a box running many
  # watchers (IDEs, agents) can be at fs.inotify.max_user_instances, and then they fail.
  "$PY" - <<'PY'
import ctypes, os
libc = ctypes.CDLL(None, use_errno=True)
fds = []
for _ in range(4):
    fd = libc.inotify_init1(0)
    if fd < 0:
        print("  note: this user is at fs.inotify.max_user_instances; the selftest's two file-monitor "
              "checks fail on such a box until other watchers exit")
        break
    fds.append(fd)
for fd in fds: os.close(fd)
PY
}

tier_medium() {
  out_dir; echo "medium: logs and screenshots in $OUT"
  local need missing=""
  for need in gnome-shell dbus-run-session timeout; do command -v "$need" > /dev/null || missing="$missing $need"; done
  "$PY" -c "import gi; gi.require_version('Gtk', '4.0'); gi.require_version('WebKit', '6.0')" 2> /dev/null || missing="$missing PyGObject/GTK4/WebKitGTK6"
  if [ -n "$missing" ]; then record FAIL 0 "medium needs" "missing:$missing"; return; fi
  software_gl
  inotify_note
  step "app selftest (bridge, no window)" "$OUT/selftest.log" "$PY" "$ROOT/app/selftest.py"
  local t0 log=$OUT/e2e.log n
  t0=$(now)
  # shellcheck disable=SC2086
  if QA_JOBS=${RIVET_E2E_JOBS:-} timeout 1500 dbus-run-session -- bash "$ROOT/app/qa-e2e.sh" "$OUT/e2e" $E2E_DEFAULT > "$log" 2>&1; then
    n=$(grep -c ': PASS$' "$log"); record ok "$(since "$t0")" "app e2e (nested headless shell)" "$n scenarios"
  else
    n=$(grep -c ': PASS$' "$log"); record FAIL "$(since "$t0")" "app e2e (nested headless shell)" "$n passed, log: $log"
    grep -a ': FAIL$\|E2E\|no headless' "$log" | sed 's/^/      /'
  fi
  step "app e2e hardening" "$OUT/e2e-hardening.log" timeout 300 dbus-run-session -- bash "$ROOT/app/ui/qa/e2e-hardening.sh" "$OUT/e2e-hardening"
  step "shell extension: badge and menu" "$OUT/shell-ext-headless.log" \
    env RIVET_STATE="$ROOT/shell-ext/fixtures/state-13.json" timeout 200 dbus-run-session -- bash "$ROOT/shell-ext/qa-headless.sh" "$OUT/shell-ext"
  step "shell extension: state transitions" "$OUT/shell-ext-transitions.log" \
    timeout 300 dbus-run-session -- bash "$ROOT/shell-ext/qa-transitions.sh" "$OUT/shell-ext-transitions"
}

# ------------------------------------------------------------------ heavy
heavy_needs() {
  cat <<EOF
heavy needs:
  - this machine's own ~/.local/state/rivet/state.json (rivet-collect has run at least once);
    it is copied into a scratch HOME, never written, and no button is pressed
  - RIVET_HEAVY_LIVE=1 for qa-render.sh: a running GNOME Wayland session with the Rivet shell
    extension enabled; it opens a real window for about 25 s per renderer tier, so say so first
EOF
}

tier_heavy() {
  out_dir; heavy_needs; echo "heavy: logs and screenshots in $OUT"
  software_gl
  local t0 log=$OUT/e2e-real.log n
  if [ -e "$HOME/.local/state/rivet/state.json" ]; then
    t0=$(now)
    # shellcheck disable=SC2086
    if QA_JOBS=${RIVET_E2E_JOBS:-} timeout 900 dbus-run-session -- bash "$ROOT/app/qa-e2e.sh" "$OUT/e2e-real" $E2E_REAL > "$log" 2>&1; then
      n=$(grep -c ': PASS$' "$log"); record ok "$(since "$t0")" "app e2e on this machine's state.json" "$n scenarios"
    else
      n=$(grep -c ': PASS$' "$log"); record FAIL "$(since "$t0")" "app e2e on this machine's state.json" "$n passed, log: $log"
      grep -a ': FAIL$\|E2E' "$log" | sed 's/^/      /'
    fi
  else
    record skip 0 "app e2e on this machine's state.json" "no state.json here"
  fi
  if [ "${RIVET_HEAVY_LIVE:-}" = 1 ]; then
    # the live session paints with the real renderer: that is the whole point of this check
    step "paint check on the live session (qa-render.sh)" "$OUT/render.log" \
      env -u LIBGL_ALWAYS_SOFTWARE -u __GLX_VENDOR_LIBRARY_NAME -u __EGL_VENDOR_LIBRARY_FILENAMES bash "$ROOT/app/qa-render.sh" "$OUT/render"
  else
    record skip 0 "paint check on the live session (qa-render.sh)" "set RIVET_HEAVY_LIVE=1"
  fi
}

# ------------------------------------------------------------------ list
tier_list() {
  echo "small"
  echo "  backend unit tests, one process per module:"
  count_backend
  echo "  app/qa/looks-contrast.py                1 program (every look, light and dark)"
  echo "medium"
  echo "  app/selftest.py                         1 program ($(grep -c '^ *check(' "$ROOT/app/selftest.py") check() call sites)"
  echo "  app/qa-e2e.sh                           $(echo $E2E_DEFAULT | wc -w) scenarios: $E2E_DEFAULT"
  echo "  app/ui/qa/e2e-hardening.sh              1 scenario"
  echo "  shell-ext/qa-headless.sh                1 run (screenshots, no assertion)"
  echo "  shell-ext/qa-transitions.sh             1 run (screenshots, no assertion)"
  echo "heavy"
  echo "  app/qa-e2e.sh                           $(echo $E2E_REAL | wc -w) look-only scenarios: $E2E_REAL"
  echo "  app/qa-render.sh                        1 paint check on the live session (RIVET_HEAVY_LIVE=1)"
  heavy_needs
}

summary() {  # tier seconds
  local fails=0 r
  for r in "${RESULTS[@]}"; do [ "${r%%|*}" = FAIL ] && fails=$((fails + 1)); done
  if [ "$fails" = 0 ]; then echo "$1: PASS in $2 s"; else echo "$1: FAIL ($fails failed) in $2 s"; fi
}

run_tier() {
  local t0; t0=$(now); RESULTS=(); TIER_FAILED=0
  "tier_$1"
  summary "$1" "$(since "$t0")"
  return $TIER_FAILED
}

case "${1:-}" in
  small|medium|heavy) run_tier "$1" ;;
  all) run_tier small && run_tier medium && run_tier heavy ;;
  list) tier_list ;;
  *) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
