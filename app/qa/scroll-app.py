#!/usr/bin/python3
"""The real app plus a listener on its window's frame clock (scripts/perf.sh, scroll part).

rivet_app.py runs unchanged (RIVET_SCROLL_APPDIR says where it is); this writes one "frame <us>" line
to RIVET_SCROLL_LOG for every frame the compositor says it put on screen (GdkFrameTimings, on
CLOCK_MONOTONIC). A frame that was drawn but never shown does not count.
"""
import os
import sys

sys.path.insert(0, os.environ["RIVET_SCROLL_APPDIR"])
import rivet_app  # noqa: E402
from gi.repository import GLib  # noqa: E402

out = open(os.environ["RIVET_SCROLL_LOG"], "w", buffering=1)
real_build = rivet_app.RivetApp.build


def watch(win):
    clock = win.get_surface().get_frame_clock()
    pending = []

    def flush():
        for t in [t for t in pending if t.get_complete()]:      # one may never complete: skip it
            pending.remove(t)
            if t.get_presentation_time():
                out.write("frame %d\n" % t.get_presentation_time())
        del pending[:-20]
        return True

    def after_paint(c):
        pending.append(c.get_current_timings())
        flush()

    clock.connect("after-paint", after_paint)
    GLib.timeout_add(250, flush)        # the last frames of a scroll complete after the clock stops
    out.write("renderer %s\n" % type(win.get_renderer()).__name__)
    return False


def build(self):
    real_build(self)
    self.win.connect("map", lambda w: GLib.timeout_add(500, watch, w))


rivet_app.RivetApp.build = build
sys.exit(rivet_app.main())
