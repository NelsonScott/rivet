"""One lock between the runs somebody started and the routine run nobody watches (2026-12-27 s).

STATE_DIR/run.lock, an flock, so it is gone the moment its process is:

    app_run()     every rivet-apply run that changes something (the app's, or one typed by hand) holds
                  it SHARED for as long as it lives.
    routine()     `rivet-apply --routine` holds it EXCLUSIVE while it works on one machine. It never
                  waits: somebody else's run means "not now".

A run started while the routine works is not stopped: updating this PC and updating another computer
do not touch. Only a run on another machine's row is refused (`busy` names the machine), and the
routine lets go between two machines, where a run that is waiting gets the lock first.
"""
from __future__ import annotations

import contextlib
import fcntl
import os
import threading
import time

from common import STATE_DIR

PATH = STATE_DIR / "run.lock"
POLL_S = 0.05
LET_GO_S = 0.4                      # between two machines: long enough for a waiting run to take it


def _open() -> int:
    PATH.parent.mkdir(parents=True, exist_ok=True)
    return os.open(PATH, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)


def _try(fd: int, how: int) -> bool:
    try:
        fcntl.flock(fd, how | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


@contextlib.contextmanager
def app_run():
    """-> None, or the name of the machine the routine run works on right now. A lock that cannot be
    made never stops a run somebody asked for."""
    try:
        fd = _open()
    except OSError:
        yield None
        return
    stop, waiter, busy = threading.Event(), None, None
    try:
        if not _try(fd, fcntl.LOCK_SH):
            busy = os.pread(fd, 200, 0).decode("utf-8", "replace").strip() or "another machine"

            def wait():
                while not stop.is_set() and not _try(fd, fcntl.LOCK_SH):
                    time.sleep(POLL_S)
            waiter = threading.Thread(target=wait, daemon=True)
            waiter.start()
        yield busy
    finally:
        stop.set()
        if waiter:
            waiter.join()
        os.close(fd)


@contextlib.contextmanager
def routine(label: str):
    """-> True when nothing else runs and the lock is ours, else False. No lock file, no run."""
    try:
        fd = _open()
    except OSError:
        yield False
        return
    try:
        got = _try(fd, fcntl.LOCK_EX)
        if got:
            os.ftruncate(fd, 0)
            os.pwrite(fd, label.encode()[:200], 0)
        yield got
    finally:
        os.close(fd)


def routine_running() -> bool:
    """Is a routine run at work right now (it is the only one that holds the lock exclusively)?"""
    try:
        fd = os.open(PATH, os.O_RDONLY | os.O_CLOEXEC)
    except OSError:
        return False
    try:
        return not _try(fd, fcntl.LOCK_SH)
    finally:
        os.close(fd)
