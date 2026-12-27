#!/usr/bin/python3
"""Turn a mouse wheel in a nested shell and time what the window shows (scripts/perf.sh, scroll part).

  scroll-wheel.py scale 1.25           set the nested monitor's scale (before the app starts)
  scroll-wheel.py run FRAMES APP_PID   scroll, then print "scroll_...=value" lines

The mouse exists only in the nested shell on this private bus (Mutter's RemoteDesktop interface): its
events take the path of a real wheel (shell, Wayland, GTK, WebKit). Refuses to run on the live
session's bus. FRAMES is what app/qa/scroll-app.py writes: the time each frame was put on screen.

Three numbers for three kinds of "lag":
  scroll_fps, scroll_gap_ms   frames shown during 3 s of steady scrolling; 95th percentile of the gaps
  scroll_first_ms             one click of the wheel -> the first new frame on screen (input latency)
  scroll_app_ticks, _web_     CPU ticks per second of scrolling (100 = one core): the app process
                              (GTK) and WebKit's web process. These move before frames are dropped.
"""
import os
import statistics
import subprocess
import sys
import time

from gi.repository import Gio, GLib

RT = os.environ.get("RIVET_QA_RUNTIME_DIR")
if not RT or os.environ.get("XDG_RUNTIME_DIR") != RT:
    sys.exit("scroll-wheel.py: only inside a nested session (app/qa/private-runtime.sh)")
bus = Gio.bus_get_sync(Gio.BusType.SESSION)


def call(name, path, iface, method, args=None):
    return bus.call_sync(name, path, iface, method, args, None, Gio.DBusCallFlags.NONE, 5000, None).unpack()


DISPLAY = ("org.gnome.Mutter.DisplayConfig", "/org/gnome/Mutter/DisplayConfig", "org.gnome.Mutter.DisplayConfig")


def monitor():
    """(serial, connector, mode, logical width, logical height)"""
    serial, mons, logical, _ = call(*DISPLAY, "GetCurrentState")
    mode = next(m for m in mons[0][1] if m[6].get("is-current"))
    return serial, mons[0][0][0], mode, mode[1] / logical[0][2], mode[2] / logical[0][2]


def set_scale(want):
    serial, connector, mode, _, _ = monitor()
    scale = min(mode[5], key=lambda s: abs(s - want))
    call(*DISPLAY, "ApplyMonitorsConfig", GLib.Variant("(uua(iiduba(ssa{sv}))a{sv})", (
        serial, 1, [(0, 0, scale, 0, True, [(connector, mode[0], {})])], {})))


def ticks(pid):
    with open("/proc/%s/stat" % pid) as fh:
        f = fh.read().rsplit(")", 1)[1].split()
    return int(f[11]) + int(f[12])


def web_process(app):
    """The WebKitWebProcess below the app (bwrap sits in between)."""
    todo = [str(app)]
    while todo:
        pid = todo.pop()
        for kid in subprocess.run(["pgrep", "-P", pid], capture_output=True, text=True).stdout.split():
            with open("/proc/%s/comm" % kid) as fh:
                if fh.read().startswith("WebKitWebProc"):
                    return kid
            todo.append(kid)
    sys.exit("scroll-wheel.py: no web process under %s" % app)


def run(frames_file, app):
    _, _, _, w, h = monitor()
    web = web_process(app)
    name = "org.gnome.Mutter.RemoteDesktop"
    ses = call(name, "/org/gnome/Mutter/RemoteDesktop", name, "CreateSession")[0]

    def ev(method, sig, *a):
        call(name, ses, name + ".Session", method, GLib.Variant(sig, a))

    def click(n):
        at = time.monotonic_ns() // 1000
        ev("NotifyPointerAxisDiscrete", "(ui)", 0, n)
        return at

    call(name, ses, name + ".Session", "Start")
    time.sleep(.3)
    for _ in range(40):         # a new shell's pointer starts at 0,0; one big jump sets off the hot corner
        ev("NotifyPointerMotionRelative", "(dd)", w / 80, h / 80)
        time.sleep(.01)
    time.sleep(.7)
    singles = []
    for _ in range(8):
        singles.append(click(1))
        time.sleep(.6)
    rounds, app_ticks, web_ticks, secs = [], 0, 0, 0
    for _ in range(3):          # 3 s down the list each, 20 clicks a second
        a0, w0, begin = ticks(app), ticks(web), time.monotonic()
        for i in range(60):
            click(1)
            time.sleep(max(0, begin + (i + 1) * .05 - time.monotonic()))
        end = time.monotonic()
        rounds.append(((begin + .2) * 1e6, end * 1e6))       # the first 0.2 s is the start, not the flow
        time.sleep(.4)          # work still queued belongs to this scroll
        app_ticks += ticks(app) - a0
        web_ticks += ticks(web) - w0
        secs += end - begin
    time.sleep(.6)
    call(name, ses, name + ".Session", "Stop")

    with open(frames_file) as fh:
        shown = sorted(int(ln.split()[1]) for ln in fh if ln.startswith("frame "))
    first = [next((f for f in shown if f > at), None) for at in singles]
    first = [(f - at) / 1000 for f, at in zip(first, singles) if f and f - at < 600000]
    fps, gaps = [], []
    for a, b in rounds:
        inside = [f for f in shown if a <= f <= b]
        fps.append(len(inside) / ((b - a) / 1e6))
        gaps += [(y - x) / 1000 for x, y in zip(inside, inside[1:])]
    gaps.sort()

    def out(key, value):
        print("%s=%s" % (key, "null" if value is None else "%.1f" % value))
    out("scroll_fps", statistics.median(fps))
    out("scroll_gap_ms", gaps[int(len(gaps) * .95)] if gaps else None)
    out("scroll_first_ms", statistics.median(first) if len(first) >= 5 else None)
    out("scroll_app_ticks", app_ticks / secs)
    out("scroll_web_ticks", web_ticks / secs)


if sys.argv[1:2] == ["scale"]:
    set_scale(float(sys.argv[2]))
elif sys.argv[1:2] == ["run"]:
    run(sys.argv[2], int(sys.argv[3]))
else:
    sys.exit(__doc__)
