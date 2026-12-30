"""Shared helpers for the Rivet backend (stdlib only)."""
from __future__ import annotations

import contextlib
import datetime as _dt
import fcntl
import json
import os
import re
import queue
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

SCHEMA = 1

STATE_DIR = Path(os.environ.get("RIVET_STATE_DIR", Path.home() / ".local/state/rivet"))
LOG_DIR = STATE_DIR / "logs"
STATE_PATH = STATE_DIR / "state.json"
TRIAGE_CACHE_PATH = STATE_DIR / "triage-cache.json"
LAST_SET_PATH = STATE_DIR / "last-pending.json"
CONFIG_DIR = Path(os.environ.get("RIVET_CONFIG_DIR", Path.home() / ".config/rivet"))
SETTINGS_PATH = CONFIG_DIR / "settings.json"

DEFAULT_SETTINGS = {
    "check_interval_min": 60,
    "notify": True,
    "red_includes_reboot": False,
    "theme": "system",
    "show_containers": False,      # 2026-11-01: the podman / Containers section is off by default
    # Claude Code (triage reasons, "what is this" lines) is opt-in: nothing is sent to
    # Anthropic unless the user turns this on in Preferences. Fix it is a button, always explicit.
    "ai_triage": False,
}


def now_iso() -> str:
    return _dt.datetime.now().astimezone().replace(microsecond=0).isoformat()


def ensure_dirs() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)


def load_settings() -> dict:
    s = dict(DEFAULT_SETTINGS)
    try:
        s.update(json.loads(SETTINGS_PATH.read_text()))
    except Exception:
        pass
    return s


def write_json_atomic(path: Path, obj) -> None:
    """tmp + fsync + rename, so readers never see a partial document."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump(obj, fh, indent=2, sort_keys=False)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


@contextlib.contextmanager
def state_lock(folder: Path | None = None, timeout: float = 10.0):
    """Held around "read state.json, change one thing, write it" (2026-12-27 s): the routine run works
    while the app may run something else, and neither may write back an old copy over the other's row.
    Not getting it in time is no reason to lose the change: it goes on without."""
    fd = None
    try:
        folder = folder or STATE_DIR
        folder.mkdir(parents=True, exist_ok=True)
        fd = os.open(folder / "state.lock", os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        end = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > end:
                    break
                time.sleep(0.02)
    except OSError:
        pass
    try:
        yield
    finally:
        if fd is not None:
            os.close(fd)


# ---------------------------------------------------------------- logs

LOG_MAX_BYTES = 2_000_000       # apply.log was 430 KB and collect.log 227 KB after one week


def rotate_log(path: Path) -> bool:
    """`name.log` -> `name.log.1` once it passes LOG_MAX_BYTES; one generation is kept.

    Called before a log is opened for a run, so a run's events are never split across
    two files (the doctor reads "the last run" from apply.log)."""
    try:
        if path.stat().st_size < LOG_MAX_BYTES:
            return False
        os.replace(path, path.with_name(path.name + ".1"))
        return True
    except OSError:
        return False


def apply_log_name() -> str:
    """apply.log, or apply-<lane>.log for a run the app started beside others (RIVET_LANE, 2026-12-30):
    the readers of these files (the doctor, Fix it) look for one run in one piece, and a rotation must
    not take the file away under a system update."""
    lane = os.environ.get("RIVET_LANE", "")
    return f"apply-{lane}.log" if re.fullmatch(r"[a-z0-9-]{1,80}", lane) else "apply.log"


def open_log(name: str):
    """Append handle on LOG_DIR/<name> (rotated first), or None when that fails."""
    try:
        ensure_dirs()
        path = LOG_DIR / name
        rotate_log(path)
        return open(path, "a")
    except Exception:
        return None


def log(msg: str, *, quiet: bool = False, stream=sys.stderr) -> None:
    line = f"[{now_iso()}] {msg}"
    if not quiet:
        print(line, file=stream, flush=True)
    try:
        fh = open_log("collect.log")
        if fh:
            with fh:
                fh.write(line + "\n")
    except Exception:
        pass


def emit_line(sink, line: str) -> None:
    """Write one event line to sink.stream and mirror it to sink.logfh.

    The reader of stdout is the app window. When it is closed mid-run the pipe breaks and
    the write raises BrokenPipeError (Python ignores SIGPIPE, so the error surfaces as an
    exception, which is what we want). The first failure flips sink.stdout_gone, the fd is
    pointed at /dev/null so the interpreter's exit-time flush stays quiet, and the run goes
    on: every later event still reaches the log file, including `done`."""
    if not getattr(sink, "stdout_gone", False):
        try:
            sink.stream.write(line + "\n")
            sink.stream.flush()
        except (BrokenPipeError, OSError, ValueError):
            sink.stdout_gone = True
            _silence_stream(sink.stream)
            if sink.logfh:
                try:
                    sink.logfh.write(json.dumps({"ts": now_iso(), "step": "log", "status": "note",
                                                 "msg": "stdout closed (reader went away); "
                                                        "continuing, events go to this log only"}) + "\n")
                except OSError:
                    pass
    if sink.logfh:
        try:
            sink.logfh.write(line + "\n")
            sink.logfh.flush()
        except OSError:
            pass


def _silence_stream(stream) -> None:
    try:
        fd = stream.fileno()
    except Exception:
        return
    try:
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, fd)
        os.close(null)
    except OSError:
        pass


# ---------------------------------------------------------------- subprocesses

# Every child started through run() while it is alive, so an interrupt handler can
# take them down with us (a hand-run collector killed with SIGTERM must not leave a
# dnf5 behind; under systemd the cgroup kill does this anyway).
_CHILDREN: set = set()
_CHILDREN_LOCK = threading.Lock()


@contextlib.contextmanager
def tracked(proc: subprocess.Popen):
    """kill_children() reaches `proc` inside this block (for a child not started through run())."""
    with _CHILDREN_LOCK:
        _CHILDREN.add(proc)
    try:
        yield proc
    finally:
        with _CHILDREN_LOCK:
            _CHILDREN.discard(proc)


def _own_children() -> set[int]:
    """Every process this one started and has not reaped yet, whichever thread started it (Linux: /proc)."""
    out: set[int] = set()
    try:
        for tid in os.listdir("/proc/self/task"):
            try:
                with open(f"/proc/self/task/{tid}/children") as fh:
                    out.update(int(x) for x in fh.read().split())
            except (OSError, ValueError):
                pass
    except OSError:
        pass
    return out


def _signal_pid(pid: int, sig: int) -> None:
    try:
        os.kill(pid, sig)
    except OSError:
        pass


def _gone(pid: int) -> bool:
    """Reap `pid` if it has ended. Also true when the thread that started it reaped it first."""
    try:
        done, _status = os.waitpid(pid, os.WNOHANG)
    except OSError:
        return True
    return done == pid


def _wait_gone(pids: set[int], seconds: float) -> set[int]:
    deadline = time.monotonic() + seconds
    while True:
        pids = {pid for pid in pids if not _gone(pid)}
        if not pids or time.monotonic() >= deadline:
            return pids
        time.sleep(0.02)


def kill_children(grace: float = 2.0) -> None:
    """Take down everything this process started. Only for a process on its way out (the collector's
    interrupt handler), because the lock is taken and KEPT: run() starts nothing more while we go.

    It is waited for one second at most: the handler may run on the very thread that holds it. And the
    list is not trusted to be complete (2026-12-30: an interrupt between "started" and "on the list"
    left a dnf5 running, about 1 stopped collector in 60 under load): every child /proc still shows
    goes too, TERM first, KILL for what is left after `grace`."""
    _CHILDREN_LOCK.acquire(timeout=1.0)
    try:
        pids = {p.pid for p in list(_CHILDREN) if p.returncode is None}
    except RuntimeError:                # the list changed under us: /proc has them all
        pids = set()
    pids |= _own_children()
    for pid in pids:
        _signal_pid(pid, signal.SIGTERM)
    left = _wait_gone(pids, grace)
    for pid in left:
        _signal_pid(pid, signal.SIGKILL)
    _wait_gone(left, 1.0)


def kill_and_wait(proc: subprocess.Popen, timeout: float = 10.0) -> None:
    """kill() and reap, so a timed-out child never lingers as a zombie."""
    try:
        proc.kill()
    except Exception:
        pass
    try:
        proc.wait(timeout=timeout)
    except Exception:
        pass


GROUP_GRACE_S = 15.0            # a script may have something to put back when it is told to stop


def kill_group(proc: subprocess.Popen) -> None:
    """TERM to the whole process group of `proc` (its leader), then KILL to what is left, and reap."""
    for sig, grace in ((signal.SIGTERM, GROUP_GRACE_S), (signal.SIGKILL, 10.0)):
        try:
            os.killpg(proc.pid, sig)
        except OSError:                             # the group is empty
            pass
        try:
            proc.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            pass


def run(cmd: list[str], *, timeout: int = 120, check: bool = False, env: dict | None = None):
    """Run a command, never raising on non-zero unless check=True.

    stdin is /dev/null: a hand-run collector must never sit on an fwupdmgr or dnf
    prompt. A timeout kills AND reaps the child and comes back as rc 124."""
    if shutil.which(cmd[0]) is None:
        return subprocess.CompletedProcess(cmd, 127, "", f"{cmd[0]}: not found")
    e = dict(os.environ)
    e.setdefault("LC_ALL", "C")
    if env:
        e.update(env)
    try:
        # started and put on the list under ONE lock: kill_children() waits for it, so it never sees a
        # child that runs but is not on the list yet, and once it holds the lock nothing new starts
        with _CHILDREN_LOCK:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, env=e)
            _CHILDREN.add(proc)
    except OSError as exc:
        return subprocess.CompletedProcess(cmd, 127, "", f"{cmd[0]}: {exc}")
    try:
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_and_wait(proc)
            try:
                out, _err = proc.communicate(timeout=5)
            except Exception:
                out = ""
            return subprocess.CompletedProcess(cmd, 124, out or "", f"timeout after {timeout}s")
    finally:
        with _CHILDREN_LOCK:
            _CHILDREN.discard(proc)
    cp = subprocess.CompletedProcess(cmd, proc.returncode, out or "", err or "")
    if check and proc.returncode:
        raise subprocess.CalledProcessError(proc.returncode, cmd, cp.stdout, cp.stderr)
    return cp


class LineStream:
    """A child whose output lines are pulled by a thread, so a wall-clock deadline holds
    even while the child is silent.

    `for raw in proc.stdout` only notices the clock when a line arrives: a flatpak or
    fwupdmgr waiting on a polkit prompt, or a stalled claude, hung rivet-apply forever.
    Here the deadline is checked every second whatever the child does; on expiry the child
    is killed AND reaped, `timed_out` is True and iteration stops. stderr is merged into
    stdout (a separate pipe that nobody drains can block the child), stdin is /dev/null.
    """

    def __init__(self, cmd: list[str], *, timeout: float, env: dict | None = None,
                 cwd: str | None = None, stdin_text: str | None = None, group: bool = False):
        # group (2026-12-29, local actions): a process group of its own, and the deadline ends all of it
        self.group = group
        # stdin_text (2026-12-27 h): one short line the child reads first (less than a pipe holds,
        # so this never blocks), then end of file
        self.proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL if stdin_text is None else subprocess.PIPE,
            text=True, errors="replace", bufsize=1, env=env, cwd=cwd, start_new_session=group)
        if stdin_text is not None:
            try:
                with self.proc.stdin as fh:
                    fh.buffer.write(stdin_text.encode())
            except OSError:
                pass                            # it ended before it read anything: its own words say why
        self.timeout = timeout
        self.deadline = time.monotonic() + timeout
        self.timed_out = False
        self._q: "queue.Queue[str | None]" = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        try:
            assert self.proc.stdout is not None
            for line in self.proc.stdout:
                self._q.put(line)
        except Exception:
            pass
        finally:
            try:
                self.proc.stdout.close()
            except Exception:
                pass
            self._q.put(None)

    def lines(self):
        """Yield raw lines until EOF or the deadline; the child is reaped before returning."""
        idle_after_exit = 0
        while True:
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                self.timed_out = True
                (kill_group if self.group else kill_and_wait)(self.proc)
                return
            try:
                item = self._q.get(timeout=min(remaining, 1.0))
            except queue.Empty:
                # exited, but a grandchild still holds the pipe: do not wait for it
                if self.proc.poll() is not None:
                    idle_after_exit += 1
                    if idle_after_exit >= 2:
                        return
                continue
            if item is None:
                break
            yield item
        self.wait()

    def wait(self, timeout: float = 30.0) -> int | None:
        try:
            self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_and_wait(self.proc)
        return self.proc.returncode

    @property
    def returncode(self) -> int | None:
        return self.proc.returncode


def excerpt(text: str | None, limit: int = 600) -> str:
    """Flatten an advisory/changelog blob into <= limit chars of plain text."""
    if not text:
        return ""
    import html
    import re

    t = re.sub(r"<li>", "\n- ", text)
    t = re.sub(r"</p>\s*<p>", "\n\n", t)
    t = re.sub(r"<[^>]+>", "", t)
    t = html.unescape(t)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    if len(t) > limit:
        t = t[: limit - 1].rstrip() + "…"
    return t


def human_bytes(n: int | None) -> str:
    if not n:
        return "0 B"
    f = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if f < 1024 or unit == "TB":
            return f"{f:.0f} {unit}" if unit == "B" else f"{f:.1f} {unit}"
        f /= 1024
    return f"{f:.1f} TB"


# ---------------------------------------------------------------- root


def root_prefix() -> list[str]:
    """How to run one command as root from here, as argv to put in front of it.

    Nothing when already root. `sudo -n` when that works without a password (it never
    prompts, so it never hangs a GUI child). Otherwise `pkexec`: the desktop's polkit
    dialog asks the user (password, or whatever PAM is set up for polkit), exactly like a
    package install from GNOME Software. Without a NOPASSWD sudo rule, pkexec is the path that
    actually runs."""
    if os.geteuid() == 0:
        return []
    if run(["sudo", "-n", "true"], timeout=10).returncode == 0:
        return ["sudo", "-n"]
    return ["pkexec"]


def root_refusal(prefix: list[str], rc: int, last_line: str = "") -> str | None:
    """Why a root-prefixed command never ran, or None when the exit code is the command's own.

    pkexec: 126 = the dialog was dismissed, 127 = not authorized (or the program is missing).
    sudo -n: 1 plus its "a password is required" line."""
    if prefix[:1] == ["pkexec"]:
        if rc == 126:
            return "the permission prompt was dismissed, so nothing ran"
        if rc == 127:
            return "permission was refused" + (f" ({last_line[:160]})" if last_line else "")
        return None
    if prefix[:1] == ["sudo"] and rc == 1 and re.search(
            r"^sudo: .*(password|a terminal|not allowed|may not run)", last_line, re.I):
        return f"was refused by sudo -n ({last_line[:160]})"
    return None
