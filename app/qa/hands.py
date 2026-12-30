#!/usr/bin/python3
"""The hands of a window scenario of qa-e2e.sh: a real mouse, the window manager, and signals to the page's process.

  hands.py APP_LOG APP_PID ANSWERS SHOTS

A driver script in the page asks with a log line `[HANDS] {"n": 3, "do": "click", ...}` (qa/driver-lib.js: hands()).
Each request is done in the order it was asked; one JSON line per request goes to ANSWERS, which the page can read.
The mouse and the window live in the nested shell only (qa/hands@rivet.qa over its private bus).

  click x y ih [hold] [watch: [x, y]]   page pixels; ih = the page's innerHeight. Pressed for `hold` ms (90), as a
                                        finger does. With `watch`: ms from the press until that pixel of the
                                        SCREEN had another colour (`glass`), at most 5000.
  wheel n_ [x y ih] | resize w h | maximize | unmaximize | close | open (what a click on Rivet's icon does)
                                        resize / maximize / unmaximize with corner {right, bottom, want}: `followed` =
                                        ms until the window has its new size AND the page's mark is in its corner
  stop | cont                           SIGSTOP / SIGCONT to the page's process
  colour right bottom [want]            the colour of the screen that far from the window's lower right corner; with
                                        `want` it waits up to 3 s for it (`ms`: how long that took)
  crowd                                 how busy the PC is, see crowd()
  mem                                   PSS in MB of the app and of the page's process
  snap name                             PNG of the whole nested screen
  seq steps: [...]                      these, one after the other (for what the page cannot ask for: it is stopped)
  wait ms | until log [ms]              ... until the app's log has a line that matches
  touch name                            an empty file in the scratch state dir (a fake waits for it)
"""
import json
import os
import re
import signal
import subprocess
import sys
import time

from gi.repository import Gio, GLib

RT = os.environ.get("RIVET_QA_RUNTIME_DIR")
if not RT or os.environ.get("XDG_RUNTIME_DIR") != RT:
    sys.exit("hands.py: only inside a nested session (app/qa/private-runtime.sh)")
LOG, APP, ANSWERS, SHOTS = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
SHELL_LOG = os.environ["QA_SHELL_LOG"]
bus = Gio.bus_get_sync(Gio.BusType.SESSION)


def call(method, sig=None, *a):
    r = bus.call_sync("org.gnome.Shell", "/xyz/scottnelson/RivetHands", "xyz.scottnelson.RivetHands", method,
                      GLib.Variant(sig, a) if sig else None, None, Gio.DBusCallFlags.NONE, 15000, None).unpack()
    return r[0] if r else None


def frame():
    return json.loads(call("Frame"))


def below(pid):
    for kid in subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True).stdout.split():
        yield int(kid)
        yield from below(kid)


def comm(pid):
    try:
        with open("/proc/%d/comm" % pid) as fh:
            return fh.read().strip()
    except OSError:
        return ""


def web():
    return [p for p in below(APP) if comm(p).startswith("WebKitWebProc")]


def app_py():
    """The app itself (python3), below the launcher."""
    for p in [APP] + list(below(APP)):
        try:
            with open("/proc/%d/cmdline" % p, "rb") as fh:
                if b"rivet_app.py" in fh.read():
                    return p
        except OSError:
            pass
    return APP


def pss(pid):
    try:
        with open("/proc/%d/smaps_rollup" % pid) as fh:
            return round(int(re.search(r"^Pss:\s+(\d+)", fh.read(), re.M).group(1)) / 1024)
    except (OSError, AttributeError):
        return 0


def watched(since):
    """The answer of the shell's Watch, from its log: [hands] watched {...}"""
    for _ in range(600):
        with open(SHELL_LOG, errors="replace") as fh:
            fh.seek(since)
            m = re.search(r"\[hands\] watched (\{.*\})", fh.read())
        if m:
            return json.loads(m.group(1))
        time.sleep(.02)
    return {"changed": False}


def still(x, y):
    """Waits until that point of the screen has had one colour for 0.2 s (at most 4 s)."""
    was, since, end = None, time.time(), time.time() + 4
    while time.time() < end:
        now = call("Watch", "(ddi)", x, y, 0)
        if now != was:
            was, since = now, time.time()
        elif time.time() - since > .2:
            return
        time.sleep(.03)


def crowd():
    """How much longer a piece of work takes on the clock than on the processor, right now: 1.0 = nobody in the way.
    About 0.4 s of work, so that a pause of a CPU quota (100 ms each) is in it. Knows nothing of the page."""
    t0, c0 = time.perf_counter(), time.process_time()
    while time.process_time() - c0 < .4:
        sum(range(2000))
    return round((time.perf_counter() - t0) / (time.process_time() - c0), 2)


def do(c):
    what = c["do"]
    if what == "click":
        f = frame()
        if not f:
            return {"error": "no window"}
        top = f["y"] + f["h"] - c["ih"]
        call("Pointer", "(dd)", f["x"] + c["x"], top + c["y"])
        time.sleep(.15)
        since = None
        if c.get("watch"):                                # the hover settles, so that it is not what `watch` sees
            still(f["x"] + c["watch"][0], top + c["watch"][1])
        if c.get("watch"):
            since = os.path.getsize(SHELL_LOG)
            call("Watch", "(ddi)", f["x"] + c["watch"][0], top + c["watch"][1], 5000)
        at, wall = time.monotonic_ns() // 1000, time.time()
        call("Button", "(b)", True)
        time.sleep(c.get("hold", 90) / 1000)
        up = time.monotonic_ns() // 1000
        call("Button", "(b)", False)
        out = {"pressed": round(wall * 1000), "released": round(wall * 1000 + (up - at) / 1000)}
        if since is not None:
            w = watched(since)
            # before the button was up it was not this click
            out["glass"] = round((w["at"] - up) / 1000) if w.get("changed") and w["at"] >= up else None
        return out
    if what == "wheel":
        f = frame()
        if "x" in c and f:                                # over that point of the page
            call("Pointer", "(dd)", f["x"] + c["x"], f["y"] + f["h"] - c["ih"] + c["y"])
            time.sleep(.15)
        return call("Wheel", "(i)", c["n_"]) or {}
    if what in ("resize", "maximize", "unmaximize", "close"):
        was, t0 = frame(), time.time()
        call("Window", "(sii)", what, int(c.get("w", 0)), int(c.get("h", 0)))
        corner = c.get("corner")
        if not corner:
            time.sleep(.4)
            return {"frame": frame()}
        # timed out here, not in the page: a page that stands still would only start its clock when it is free again
        while True:
            f = frame()
            moved = f and (f["w"], f["h"]) != (was["w"], was["h"])
            got = call("Watch", "(ddi)", f["x"] + f["w"] - corner["right"], f["y"] + f["h"] - corner["bottom"], 0) if moved else None
            if got == corner["want"] or time.time() - t0 > 8:
                return {"frame": f, "colour": got, "followed": round((time.time() - t0) * 1000)}
            time.sleep(.02)
    if what == "open":
        bus.call_sync("xyz.scottnelson.Rivet", "/xyz/scottnelson/Rivet", "org.freedesktop.Application", "Activate",
                      GLib.Variant("(a{sv})", ({},)), None, Gio.DBusCallFlags.NO_AUTO_START, 5000, None)
        time.sleep(.5)
        return {"frame": frame()}
    if what == "frame":
        return {"frame": frame()}
    if what in ("stop", "cont"):
        pids = web()
        for p in pids:
            os.kill(p, signal.SIGSTOP if what == "stop" else signal.SIGCONT)
        return {"pids": pids}
    if what == "colour":
        t0 = time.time()
        while True:
            f = frame()
            got = call("Watch", "(ddi)", f["x"] + f["w"] - c["right"], f["y"] + f["h"] - c["bottom"], 0) if f else None
            if not c.get("want") or got == c["want"] or time.time() - t0 > 3:
                return {"colour": got, "frame": f, "ms": round((time.time() - t0) * 1000)}
            time.sleep(.03)
    if what == "crowd":
        return {"crowd": crowd()}
    if what == "mem":
        return {"app": pss(app_py()), "page": sum(pss(p) for p in web())}
    if what == "snap":
        return {"ok": call("Snap", "(s)", os.path.join(SHOTS, re.sub(r"[^A-Za-z0-9_.-]", "_", c["name"]) + ".png"))}
    if what == "seq":
        return {"steps": [do(x) for x in c["steps"]]}
    if what == "wait":
        time.sleep(c["ms"] / 1000)
        return {}
    if what == "until":
        end = time.time() + c.get("ms", 60000) / 1000
        while time.time() < end:
            with open(LOG, errors="replace") as fh:
                if any(re.search(c["log"], ln) and "[HANDS]" not in ln for ln in fh):
                    return {"seen": True}
            time.sleep(.1)
        return {"seen": False}
    if what == "touch":
        open(os.path.join(os.environ["QA_STATE_DIR"], os.path.basename(c["name"])), "w").close()
        return {}
    return {"error": "unknown"}


def main():
    pos, rest = 0, ""
    open(ANSWERS, "w").close()
    while os.path.exists("/proc/%d" % APP):
        with open(LOG, errors="replace") as fh:
            fh.seek(pos)
            new = fh.read()
            pos = fh.tell()
        *lines, rest = (rest + new).split("\n")
        for ln in lines:
            m = re.search(r"\[HANDS\] (\{.*\})", ln)
            if not m:
                continue
            c = json.loads(m.group(1))
            try:
                r = do(c)
            except Exception as exc:                  # said, and the next request still gets done
                r = {"error": "%s: %s" % (type(exc).__name__, exc)}
            with open(ANSWERS, "a") as fh:
                fh.write(json.dumps(dict({"n": c["n"], "do": c["do"], "at": round(time.time() * 1000)}, **(r or {}))) + "\n")
        time.sleep(.03)


try:
    main()
finally:
    for p in web():                                   # never leave a stopped page behind
        try:
            os.kill(p, signal.SIGCONT)
        except OSError:
            pass
