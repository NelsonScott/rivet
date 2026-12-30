#!/usr/bin/env python3
"""rivet-collect killed mid-check must not leave the `checking` stub on disk.

    python3 backend/tests/test_collect_interrupt.py

2026-10-04: a SIGTERM (systemd TimeoutStartSec, logout) never reached the collector's
`except`, so state.json stayed `status: "checking"` until the next hourly run. Runs the
REAL CLI against fake binaries on PATH, with a `dnf5` that never returns; nothing on the
real system is asked.
"""
import ctypes
import json
import os
import platform
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

BACKEND = Path(__file__).resolve().parent.parent

FAKE_EMPTY = "#!/bin/sh\nexit 0\n"
# `exec` keeps the pid, so the test can check the child really went down with the collector
FAKE_HANG = "#!/bin/sh\necho $$ > \"$FAKE_PIDFILE\"\nexec sleep 60\n"
PREV = {
    "schema": 1, "generated_at": "2026-10-04T10:00:00-04:00", "checked_at": "2026-10-04T10:00:00-04:00",
    "status": "ok", "error": None,
    "host": {"os": "Fedora 44", "kernel_running": "7.2.6-200.fc44.x86_64", "secure_boot": True},
    "flags": {"steam_running": False, "kernel_pending": False, "akmod_nvidia_pending": False,
              "reboot_required": False, "blocked_count": 0, "security_count": 0,
              "held_count": 0, "held_candidates": 0},
    "summary": {"total": 1, "total_bytes": 5},
    "groups": [{"id": "dnf", "title": "System", "subtitle": "dnf",
                "items": [{"id": "dnf:curl", "source": "dnf", "name": "curl", "display_name": "curl"}]},
               {"id": "flatpak", "title": "Apps & runtimes", "subtitle": "Flatpak", "items": []},
               {"id": "fwupd", "title": "Firmware", "subtitle": "fwupd", "items": []},
               {"id": "held", "title": "Held back", "subtitle": "pinned", "items": []}],
}


def wait_for(pred, timeout=20.0, what="condition"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if pred():
                return
        except Exception:
            pass
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


class InterruptTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rivet-int-"))
        bindir = self.tmp / "bin"
        bindir.mkdir()
        for name, body in (("flatpak", FAKE_EMPTY), ("rpm", FAKE_EMPTY), ("fwupdmgr", FAKE_EMPTY),
                           ("mokutil", FAKE_EMPTY), ("dnf5", FAKE_HANG)):
            f = bindir / name
            f.write_text(body)
            f.chmod(f.stat().st_mode | stat.S_IEXEC)
        self.state_dir = self.tmp / "state"
        self.state_dir.mkdir()
        (self.state_dir / "state.json").write_text(json.dumps(PREV))
        (self.tmp / "ops.json").write_text('{"ops": []}')
        self.pidfile = self.tmp / "dnf5.pid"
        self.env = dict(os.environ, PATH=f"{bindir}:/usr/bin:/bin", FAKE_PIDFILE=str(self.pidfile),
                        RIVET_STATE_DIR=str(self.state_dir), RIVET_CONFIG_DIR=str(self.tmp / "cfg"),
                        RIVET_FLATPAK_DRYRUN_FIXTURE=str(self.tmp / "ops.json"), RIVET_NO_NOTIFY="1",
                        RIVET_NO_ELSEWHERE="1", RIVET_NO_RELEASE="1", RIVET_NO_LEFTOVERS="1")

    def state(self):
        return json.loads((self.state_dir / "state.json").read_text())

    def start(self):
        return subprocess.Popen([sys.executable, str(BACKEND / "rivet_collect.py"), "--no-llm", "--quiet"],
                                env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def check_interrupted(self, proc, sig, expect_rc, send=None):
        wait_for(lambda: self.state()["status"] == "checking", what="the checking stub")
        wait_for(self.pidfile.exists, what="the fake dnf5 to start")
        (send or proc.send_signal)(sig)
        _out, err = proc.communicate(timeout=20)
        self.assertEqual(proc.returncode, expect_rc, err)
        st = self.state()
        self.assertEqual((st["status"], st["error"]), ("error", "interrupted"))
        self.assertEqual(st["groups"], PREV["groups"])            # carried like the stub does
        self.assertEqual(st["checked_at"], PREV["checked_at"])
        self.assertEqual(st["summary"], PREV["summary"])
        self.assertIn("interrupted", (self.state_dir / "logs" / "collect.log").read_text())
        # no half-written temp file left behind
        self.assertEqual([p.name for p in self.state_dir.iterdir() if p.name.startswith(".state.json.")], [])
        # the hung child went down with us
        pid = int(self.pidfile.read_text().strip())

        def gone():
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            return False
        wait_for(gone, timeout=5, what="the fake dnf5 to be killed")

    def test_sigterm_marks_the_state_interrupted_and_exits_143(self):
        self.check_interrupted(self.start(), signal.SIGTERM, 143)

    def test_sigint_marks_the_state_interrupted_and_exits_130(self):
        self.check_interrupted(self.start(), signal.SIGINT, 130)

    # 2026-12-30: the kernel may hand a signal for the process to any thread. When a worker thread got it,
    # the handler waited for the main thread, and the main thread waited for the hung dnf5: 3 stopped
    # collectors in 100 under load sat it out. tgkill hands the signal to the thread we name.
    TGKILL = {"x86_64": 234, "aarch64": 131}.get(platform.machine())

    def to_thread(self, proc, pick):
        def send(sig):
            tids = sorted(int(t) for t in os.listdir(f"/proc/{proc.pid}/task") if int(t) != proc.pid)
            self.assertTrue(tids, "the collector has no thread but the main one")
            libc = ctypes.CDLL(None, use_errno=True)
            self.assertEqual(libc.syscall(self.TGKILL, proc.pid, pick(tids), int(sig)), 0, os.strerror(ctypes.get_errno()))
        return send

    @unittest.skipUnless(TGKILL, "no tgkill number for this machine")
    def test_sigterm_handed_to_a_worker_thread_stops_it_just_the_same(self):
        proc = self.start()
        self.check_interrupted(proc, signal.SIGTERM, 143, send=self.to_thread(proc, max))

    @unittest.skipUnless(TGKILL, "no tgkill number for this machine")
    def test_sighup_handed_to_the_oldest_other_thread_stops_it_just_the_same(self):
        proc = self.start()
        self.check_interrupted(proc, signal.SIGHUP, 129, send=self.to_thread(proc, min))


class Children(unittest.TestCase):
    """common.kill_children() and run(): what a process on its way out takes with it."""

    def test_a_child_that_is_not_on_the_list_goes_too(self):
        # in a process of its own: kill_children() takes down EVERY child of the process that calls it
        code = ("import subprocess, sys\n"
                "sys.path.insert(0, sys.argv[1])\n"
                "import common\n"
                "p = subprocess.Popen(['sleep', '60'])\n"
                "print(p.pid, flush=True)\n"
                "common.kill_children(grace=1.0)\n"
                "print('after', flush=True)\n")
        tmp = tempfile.mkdtemp(prefix="rivet-kids-")
        env = dict(os.environ, RIVET_STATE_DIR=tmp + "/state", RIVET_CONFIG_DIR=tmp + "/cfg")
        cp = subprocess.run([sys.executable, "-c", code, str(BACKEND)], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        pid, after = cp.stdout.split()
        self.assertEqual(after, "after")
        with self.assertRaises(ProcessLookupError):
            os.kill(int(pid), 0)

    def test_run_puts_the_child_on_the_list_under_the_lock_it_is_started_under(self):
        sys.path.insert(0, str(BACKEND))
        import common as C
        seen = []

        class Watched(subprocess.Popen):
            def __init__(self, *a, **k):
                seen.append(C._CHILDREN_LOCK.locked())
                super().__init__(*a, **k)

        with mock.patch.object(C.subprocess, "Popen", Watched):
            cp = C.run(["true"])
        self.assertEqual((cp.returncode, seen), (0, [True]))
        self.assertFalse(C._CHILDREN_LOCK.locked())
        self.assertEqual(C._CHILDREN, set())


if __name__ == "__main__":
    unittest.main(verbosity=2)
