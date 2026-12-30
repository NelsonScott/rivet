#!/usr/bin/env python3
"""Rivet — GTK4 + WebKitGTK 6.0 shell around app/ui.

The UI is plain HTML/JS in app/ui. It talks to this process over the bridge
defined in CONTRACT.md:

    JS  -> py : window.webkit.messageHandlers.rivet.postMessage(JSON.stringify({cmd, ...}))
    py  -> JS : window.rivet.receive({type: "state"|"settings"|"progress"|"error", ...})

Everything that is not GTK lives in `Bridge`, so the command dispatcher can be
exercised without opening a window (see app/selftest.py).

Usage: rivet-updater [--demo] [--version]
  --version  (the launcher answers it: backend/app_version.py)
  --demo  use app/ui/sample-state.json when there is no real state.json, and
          default the apply command to `rivet-apply --dry-run` (falling back to
          a built-in fake event stream when rivet-apply is not installed yet).
"""

import importlib.util
import json
import os
import re
import shlex
import shutil
import signal
import sys
import time
import traceback
from datetime import datetime

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("WebKit", "6.0")
from gi.repository import Gio, GLib, Gtk, WebKit  # noqa: E402

try:
    gi.require_version("Adw", "1")
    from gi.repository import Adw  # noqa: E402

    HAVE_ADW = True
except (ValueError, ImportError):  # pragma: no cover - libadwaita is present on F44
    Adw = None
    HAVE_ADW = False

APP_ID = "xyz.scottnelson.Rivet"
HERE = os.path.dirname(os.path.abspath(__file__))
UI_DIR = os.path.join(HERE, "ui")
INDEX = os.path.join(UI_DIR, "index.html")
SAMPLE = os.path.join(UI_DIR, "sample-state.json")

STATE_DIR = os.path.expanduser("~/.local/state/rivet")
STATE_FILE = os.path.join(STATE_DIR, "state.json")
CONF_DIR = os.path.expanduser("~/.config/rivet")
SETTINGS_FILE = os.path.join(CONF_DIR, "settings.json")
WINDOW_FILE = os.path.join(CONF_DIR, "window.json")
APPLY_LOG = os.path.join(STATE_DIR, "logs", "apply.log")
HEALTH_FILE = os.path.join(STATE_DIR, "health.json")     # backend/health.py, 2026-11-01



def _cli(name):
    """Where a backend CLI lives: ~/.local/bin (install.sh, and what QA's scratch HOME fakes)
    wins; else /usr/bin (the rivet-updater RPM). Neither: the ~/.local/bin path, so the
    "not installed yet (...)" messages keep naming the from-source location."""
    local = os.path.expanduser("~/.local/bin/" + name)
    if not os.path.exists(local) and os.path.exists("/usr/bin/" + name):
        return "/usr/bin/" + name
    return local


COLLECT_BIN = _cli("rivet-collect")
APPLY_BIN = _cli("rivet-apply")
DOCTOR_BIN = _cli("rivet-doctor")
DOCTOR_DIR = os.path.join(STATE_DIR, "doctor")
DOCTOR_LOG = os.path.join(STATE_DIR, "logs", "doctor.log")

DEFAULT_SETTINGS = {
    "check_interval_min": 60,
    "notify": True,
    "red_includes_reboot": False,
    "theme": "system",
    "look": "periwinkle",          # ui/looks/<id>.css; the page owns the list, unknown ids fall back
    "type_size": "compact",        # compact | comfortable (WebKit page zoom, see TYPE_ZOOM)
    "show_containers": False,      # 2026-11-01: the Containers (podman) section, off for now
    "ai_triage": False,            # Claude Code reasons + "what is this" lines: opt-in, off by default
}
TYPE_ZOOM = {"compact": 1.0, "comfortable": 1.12}
DEFAULT_SIZE = (1280, 860)

STEAM_REF = "com.valvesoftware.Steam"
# the Steam-only re-check (2026-11-10): the backend sits next to app/ (source tree and RPM alike)
STEAM_CHECK = os.path.join(os.path.dirname(HERE), "backend", "steam_check.py")
STEAM_FOCUS_GAP_S = 5        # focus re-checks: at most one per this many seconds
STEAM_QUIT_WAIT_S = 5        # after Quit Steam: how long Steam may take to leave `flatpak ps`


def _load_backend(name):
    """A module of backend/ by path: app/ is not on the backend's import path."""
    spec = importlib.util.spec_from_file_location(
        "rivet_" + name, os.path.join(os.path.dirname(HERE), "backend", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


LANES = _load_backend("lanes")      # what of a ticked run goes where (2026-12-30)


def _load_app_version():
    """backend/app_version.py. None when it is missing or broken; the app then has no version to
    show and is otherwise the same."""
    try:
        return _load_backend("app_version")
    except Exception as exc:  # noqa: BLE001
        print("[rivet] no version: %r" % exc, file=sys.stderr, flush=True)
        return None


# 2026-12-27 j: read ONCE, here, while this very code is being loaded. On a git checkout the files move
# on under an open window; what the window says about itself must stay what it runs.
VERSION = _load_app_version()
LOADED = VERSION.identity() if VERSION else None
STARTED_AT = datetime.now().astimezone().isoformat(timespec="seconds")
LAUNCHER = os.path.join(HERE, "rivet-updater")


def log(*a):
    print("[rivet]", *a, file=sys.stderr, flush=True)


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as exc:
        log("cannot read %s: %s" % (path, exc))
        return default


def write_json_atomic(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


class Bridge:
    """Every UI command, with no GTK widgets involved.

    push(obj)     -> send a message to the UI
    confirm(text, detail, cb) -> ask the user; cb(bool). Injected by the window.
    """

    def __init__(self, push, confirm=None, demo=False):
        self.push = push
        self.confirm = confirm or (lambda text, detail, cb: cb(False))
        self.demo = demo
        self.settings = self.load_settings()
        self.last_kmod_verified = None
        self.last_release = None         # done.release of the last run (a downloaded newer Fedora)
        self._applying = False
        self.on_busy_changed = None  # injected by the window: cb(busy: bool) on every change
        self.doctor_active = False   # the UI is on the doctor view (investigation or result)
        self._state_pending = False  # state.json changed while pushes were held back
        self._cur_step = "download"
        self._done_seen = False
        self._last_msg = None
        self._monitor = None
        self._fake_timer = None
        self._procs = []             # live Gio.Subprocess objects; emptied by _release()
        self._collect_proc = None    # the running rivet-collect, if any (one at a time)
        self._collect_from = None    # checked_at of state.json when that one started
        self._collect_again = False  # it was stopped to make room for a fresh check
        self._buf = b""
        self._held_watch = None      # the --verify-held process, while it is watching
        self._held_verdict = False   # the watcher reached a verdict and is acting on it
        self._doctor = None          # the running rivet-doctor process context, if any
        self._other = None           # the running Other-software update, if any
        self._run = None             # the run in progress: "Update now" or "Update the safe ones" (2026-12-30)
        self._last_run = None        # the one before it, until the page says its result was seen
        self._run_seq = 0
        self._sys_proc = None        # the rivet-apply --plan process whose output counts
        self.on_attention = None     # injected by the window: something waits for an answer, show yourself
        # The password of another machine (2026-12-27 h, CONTRACT.md "With that machine's password"):
        # typed into a native box (never the page), kept here only until the run it was typed for is over.
        self.ask_password = None     # injected by the window: ask(spec, answer) -> the box
        self._asking = False         # a box is open
        self._pw = None              # for a ticked run: {machine id: password, or None = skipped}
        self._pw_why = {}            # and, where the check failed, the sentence for the row
        self._pw_retry = {}          # row id -> (msg, flag) of a run that ended "needs the password"
        self._local_ask = None       # a local action's `before` on screen: {id, name, text, label, at} (2026-12-29)
        self._answers = 0            # answers about another machine being written (2026-12-27 s)
        self._health = None          # the running `rivet-doctor health` process, if any
        self._steam = None           # the running Steam-only re-check, if any (2026-11-10)
        self._steam_last = -1e9      # monotonic start of the last one (focus debounce)
        self._steam_after = False    # a Quit Steam re-check waits for a blocker to end
        self.on_restart_app = None   # injected by the window: close and start again from disk
        self._version = None         # {text, build} of the code this process loaded
        self._disk = None            # identity of other code on disk, None while it is the same
        self._disk_info = None       # what the page is told about it
        self._restart_queued = False # 2026-12-27 r: Restart Rivet was asked for while something ran
        self._restart_calm = 0       # looks in a row that found nothing running

    BUSY_MSG = "Not now: another operation is still running. Wait for it to finish."
    NO_CLAUDE = ("Fix it needs Claude Code: install it (claude.com/claude-code), run `claude` once "
                 "to log in, then open Rivet again.")

    # ------------------------------------------------------------ capabilities
    # 2026-11-01 abuse pass: on a machine without the Claude Code CLI, Fix it must not be offered
    # (the UI shows a note instead) and must not start if a stale page asks for it anyway.
    # Same lookup as the backend (rivet_doctor.claude_bin); RIVET_CLAUDE_BIN, when set, decides.
    CLAUDE_CANDIDATES = ("~/.local/bin/claude", "/usr/local/bin/claude", "/usr/bin/claude")

    @classmethod
    def claude_path(cls):
        env = os.environ.get("RIVET_CLAUDE_BIN")
        if env:
            return env if os.path.isfile(env) and os.access(env, os.X_OK) else None
        for c in cls.CLAUDE_CANDIDATES:
            c = os.path.expanduser(c)
            if os.path.isfile(c) and os.access(c, os.X_OK):
                return c
        return shutil.which("claude")

    def push_caps(self):
        self.push({"type": "caps", "caps": {"claude": bool(self.claude_path())}})

    # ----------------------------------------------------------------- busy
    # `applying` is set while anything changes the system (rivet-apply, a held-back
    # verify/keep/rollback). `busy` adds a running rivet-doctor. The window watches
    # busy so a close mid-operation hides instead of killing the child's stdout pipe.
    # 2026-12-30: a run (`_run`) counts as applying from its first process to its last one; while it only
    # asks for passwords nothing changes yet, so that is busy (no second run) but not applying.
    @property
    def applying(self):
        return self._applying or (self._run is not None and self._run["phase"] == "running")

    @applying.setter
    def applying(self, value):
        value = bool(value)
        if value == self._applying:
            return
        self._applying = value
        self._notify_busy()

    @property
    def doctor_running(self):
        return self._doctor is not None and not self._doctor["done"]

    @property
    def busy(self):
        return self._applying or self._run is not None or self.doctor_running

    @property
    def only_asking(self):
        """A run whose passwords are being asked for: nothing has started, closing the window ends it."""
        return self._run is not None and self._run["phase"] == "asking" and not self._applying and not self.doctor_running

    def _notify_busy(self):
        if self._steam_after and not self.busy:
            # a Quit Steam re-check waited for this operation; idle, so the flags settle first
            GLib.idle_add(lambda: (self._steam_resume(), False)[1])
        cb = self.on_busy_changed
        if cb is None:
            return
        try:
            cb(self.busy)
        except Exception:
            log("busy callback failed:\n" + traceback.format_exc())

    # ------------------------------------------------------- child processes
    def _track(self, proc):
        self._procs.append(proc)
        return proc

    def _release(self, proc):
        """Exit-callback bookkeeping: forget the process and close its pipes."""
        try:
            self._procs.remove(proc)
        except ValueError:
            pass
        for stream in (proc.get_stdout_pipe(), proc.get_stderr_pipe()):
            if stream is None or stream.is_closed():
                continue
            try:
                stream.close(None)
            except GLib.Error as exc:
                log("closing a child pipe: %s" % exc.message)

    @staticmethod
    def _exit_info(proc):
        """(exit code or None, how it ended) for a waited-for Gio.Subprocess.

        get_exit_status() is only meaningful after get_if_exited(); a signaled
        child must read "killed by signal 15", not "exited 1".
        """
        if proc.get_if_exited():
            rc = proc.get_exit_status()
            return rc, "exited with code %s" % rc
        if proc.get_if_signaled():
            sig = proc.get_term_sig()
            try:
                name = " (%s)" % signal.Signals(sig).name
            except (ValueError, AttributeError):
                name = ""
            return None, "was killed by signal %s%s" % (sig, name)
        return None, "ended"

    @staticmethod
    def _interrupted(proc, rc):
        """Died by a signal, or exited 128+N (the shell convention a handler uses
        after catching signal N: 143 = SIGTERM, 130 = SIGINT)."""
        if proc.get_if_signaled():
            return True
        if rc is None or rc <= 128:
            return False
        try:
            signal.Signals(rc - 128)
            return True
        except ValueError:
            return False

    # ---------------------------------------------------------------- state
    def load_settings(self):
        s = dict(DEFAULT_SETTINGS)
        s.update(read_json(SETTINGS_FILE, {}) or {})
        return s

    def save_settings(self):
        write_json_atomic(SETTINGS_FILE, self.settings)

    def load_state(self):
        doc = read_json(STATE_FILE)
        if doc is None and self.demo:
            doc = read_json(SAMPLE)
            if doc is not None:
                log("demo: serving app/ui/sample-state.json")
        if doc is None:
            return {
                "schema": 1,
                "generated_at": None,
                "checked_at": None,
                "status": "error",
                "error": "No state yet — run rivet-collect (%s)."
                % ("installed" if os.path.exists(COLLECT_BIN) else "not installed"),
                "host": {"os": "Fedora", "kernel_running": os.uname().release, "secure_boot": None},
                "flags": {},
                "summary": {"total": 0, "total_bytes": 0},
                "groups": [],
            }
        return doc

    def push_state(self):
        self._state_pending = False
        doc = self.load_state()
        self.push({"type": "state", "state": doc, "shakes": self._shaking(doc)})
        self.push_health()

    @staticmethod
    def _shaking(doc):
        """{row id: package}: the system updates that make the other machines and Home Assistant wait for their end
        (LANES.SHAKES), so that a checkbox can say when its row will run."""
        groups = (doc or {}).get("groups") or []
        ids = [i["id"] for g in groups if isinstance(g, dict) for i in g.get("items") or [] if isinstance(i, dict) and str(i.get("id")).startswith("dnf:")]
        hits = {i: LANES.shakes(LANES.package_names([i], groups)) for i in ids}
        return {i: hit[0] for i, hit in hits.items() if hit}

    # ------------------------------------------------------------ health (2026-11-01)
    # backend/health.py writes health.json (rivet-collect, `rivet-doctor health`); the page
    # shows each problem as a banner with its one fix. Own message type, so it never waits
    # behind a held-back state push.
    def push_health(self, doc=None):
        doc = doc if isinstance(doc, dict) else read_json(HEALTH_FILE)
        if isinstance(doc, dict) and isinstance(doc.get("checks"), list):
            self.push({"type": "health", "health": doc})

    def _health_spawn(self, *args, on_event=None):
        if self._health is not None:
            return False
        argv = self._doctor_argv("health", *args)
        if argv is None:
            if self.demo:
                self.push_health({"checked_at": None, "checks": [], "demo": True})
            return False
        log("health: %s" % " ".join(argv))
        try:
            proc = Gio.Subprocess.new(argv, Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_MERGE)
        except GLib.Error as exc:
            log("health: could not start %s: %s" % (argv[0], exc.message))
            return False
        self._health = proc
        self._track(proc)
        proc.communicate_utf8_async(None, None, self._health_finished, on_event)
        return True

    def _health_finished(self, proc, res, on_event):
        try:
            try:
                _ok, out, _err = proc.communicate_utf8_finish(res)
            except GLib.Error as exc:
                log("health: %s" % exc.message)
                out = ""
            done = None
            for line in (out or "").splitlines():
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(ev, dict):
                    continue
                if on_event:
                    self.push({"type": "health", "event": ev})
                if ev.get("step") == "done":
                    done = ev
            if done is None and on_event:
                rc, how = self._exit_info(proc)
                self.push({"type": "health", "event": {
                    "ts": None, "step": "done", "status": "fail", "pct": 100, "synthetic": True,
                    "summary": "rivet-doctor health %s before reporting a result." % how,
                    "msg": None, "log": None, "health": None}})
            self.push_health((done or {}).get("health"))
        except Exception:
            log("internal error in the health reader:\n%s" % traceback.format_exc())
        finally:
            self._health = None
            self._release(proc)

    HEALTH_IDS = ("doc-portal",)

    def cmd_healthFix(self, msg):
        cid = str(msg.get("id") or "")
        if cid not in self.HEALTH_IDS:
            log("healthFix: refusing %r" % cid)
            return
        if not self._health_spawn("--fix", cid, on_event=True):
            self.push({"type": "health", "event": {
                "ts": None, "step": "done", "status": "fail", "pct": 100, "synthetic": True, "msg": None,
                "log": None, "health": None, "fixed": None,
                "summary": "Not now: a health check is still running." if self._health is not None
                else "rivet-doctor is not installed yet (%s)." % DOCTOR_BIN}})

    def _flush_pending_state(self):
        """Push the state.json change that arrived while pushes were held back."""
        if self._state_pending and not (self.applying or self.doctor_active):
            log("pushing the state.json change held back meanwhile")
            self.push_state()

    def push_settings(self):
        self.push({"type": "settings", "settings": self.settings})

    def push_error(self, msg):
        self.push({"type": "error", "msg": str(msg)})

    # -------------------------------------------------------------- monitor
    def start_monitor(self):
        """Watch state.json so the collector timer refreshes an open window.

        The backend writes atomically (tmp + rename), so watch the directory:
        a rename does not always reach a monitor attached to the old inode.
        """
        try:
            os.makedirs(STATE_DIR, exist_ok=True)
            d = Gio.File.new_for_path(STATE_DIR)
            self._monitor = d.monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)
            self._monitor.connect("changed", self._on_dir_changed)
        except GLib.Error as exc:
            log("file monitor unavailable: %s" % exc)

    def _on_dir_changed(self, _mon, gfile, other, event):
        # An atomic rewrite shows up as RENAMED(tmp -> state.json): the interesting
        # name can be in either slot, so check both.
        names = set()
        for f in (gfile, other):
            if f is not None:
                names.add(os.path.basename(f.get_path() or ""))
        if "state.json" not in names:
            return
        if event in (
            Gio.FileMonitorEvent.CHANGES_DONE_HINT,
            Gio.FileMonitorEvent.CREATED,
            Gio.FileMonitorEvent.MOVED_IN,
            Gio.FileMonitorEvent.RENAMED,
        ):
            self.check_version()
            if self._collect_again:
                return                 # the old check's list; the fresh check's is on its way
            if self.applying or self.doctor_active:
                # A state push makes the UI redraw the list, which would throw the
                # user out of the progress / doctor screen. Hold it until they leave.
                self._state_pending = True
                log("state.json changed on disk — holding (%s)"
                    % ("applying" if self.applying else "doctor view"))
                return
            log("state.json changed on disk — pushing")
            self.push_state()

    # -------------------------------------------------------------- dispatch
    def handle(self, raw):
        try:
            msg = json.loads(raw) if isinstance(raw, (str, bytes)) else dict(raw)
        except (ValueError, TypeError) as exc:
            log("bad message from UI: %s" % exc)
            return
        cmd = msg.get("cmd")
        fn = getattr(self, "cmd_" + str(cmd), None)
        if fn is None:
            log("unknown command %r" % cmd)
            return
        try:
            fn(msg)
        except Exception as exc:  # keep the UI alive whatever happens
            log("command %s failed: %r" % (cmd, exc))
            self.push_error("%s failed: %s" % (cmd, exc))

    # commands -------------------------------------------------------------
    def cmd_ready(self, _msg):
        # A freshly loaded page shows the list, unless a doctor is still streaming
        # (its next event pulls the UI back onto the doctor view).
        self.doctor_active = self.doctor_running
        self.push_settings()
        self.push_caps()
        self.push_state()
        self.check_version(push=False)
        self.push_version()
        if self._run or self._last_run:
            self._push_run(replay=True)   # a page that was loaded again paints the run where it is now
        if self._local_ask:
            self._push_local_ask()        # a page that was loaded again still has to answer it
        self._health_spawn()          # a fresh look (a stat + a systemctl call), result pushed
        self._refresh_if_pre_boot()

    # ----------------------------------------------- version, newer on disk (2026-12-27 j)
    # Everything in the window (this file, the page) was read once at start; the backend CLIs are read
    # at every run. So after the code on disk moved, an old window talks to new CLIs until it restarts.
    # Looked at when the window opens, gains focus, or state.json changes: a few small file reads.
    def check_version(self, push=True):
        """Did the code on disk move since this process loaded its own? Tells the page when that changed."""
        if not VERSION:
            return
        now = VERSION.identity()
        disk = now if VERSION.moved(LOADED, now) else None
        if disk == self._disk:
            return
        self._disk, self._disk_info = disk, None
        if disk:
            mine, other = self._loaded_version(), VERSION.describe(disk)
            newer = None if None in (mine["build"], other["build"]) else other["build"] > mine["build"]
            self._disk_info = {"text": other["text"], "newer": newer}
            log("version: running %s, on disk %s" % (mine["text"], other["text"]))
        if push:
            self.push_version()

    def _loaded_version(self):
        if self._version is None:
            self._version = VERSION.describe(LOADED) if VERSION else {"text": "unknown version", "build": None}
        return self._version

    def push_version(self, refused=None):
        v = {"text": self._loaded_version()["text"], "started_at": STARTED_AT, "disk": self._disk_info,
             "queued": self._restart_queued}
        self.push(dict({"type": "version", "version": v}, **({"refused": refused} if refused else {})))

    def restart_blocker(self):
        """Why the app must not restart now, or None. A restart drops the pipes of everything it started."""
        if self._local_ask:
            return "an update waits for your answer"
        if self.applying or self._held_watch is not None or self._other is not None:
            return "an update is running"
        if self._asking or self._pw is not None or self._run is not None:
            # the box is open, or what was typed waits for its run (between the box and the first row)
            return "a password was asked for and its update has not run yet"
        if self.doctor_running:
            return "a fix is running"
        if self._collect_proc is not None or self._health is not None:
            return "a check is running"
        if self._answers:
            return "an answer is being saved"
        return None

    RESTART_POLL_MS = 500            # how often a queued restart looks whether the run is over
    RESTART_SETTLE = 3               # ... and for how many looks in a row it must be (the last events get drawn)

    def cmd_restartApp(self, msg):
        """Restart Rivet itself (never the computer: that is `restart`).
        2026-12-27 r: `when_done: true` while something runs queues it: the window restarts by itself
        when nothing runs any more (restartCancel takes that back). The button is never dead."""
        if not os.access(LAUNCHER, os.X_OK):
            log("restart Rivet: not now, %s is missing" % LAUNCHER)
            self.push_version(refused="%s is missing" % LAUNCHER)
            return
        why = self.restart_blocker()
        if why and (msg or {}).get("when_done") is True:
            log("restart Rivet: queued, %s" % why)
            if not self._restart_queued:
                self._restart_queued, self._restart_calm = True, 0
                GLib.timeout_add(self.RESTART_POLL_MS, self._restart_tick)
            self.push_version()
        elif why:
            log("restart Rivet: not now, %s" % why)
            self.push_version(refused=why)
        elif self.on_restart_app:
            GLib.idle_add(self._restart_app_now)       # not from inside WebKit's callback

    def cmd_restartCancel(self, _msg=None):
        """"Do not restart": the queued restart is off; whatever runs is not touched."""
        if self._restart_queued:
            log("restart Rivet: the queued restart was taken back")
        self._restart_queued = False
        self.push_version()

    def _restart_tick(self):
        """A queued restart waits here. It goes when nothing has run for a moment, and never while
        restart_blocker() names something: the same rule as a click."""
        if not self._restart_queued:
            return False
        if self._disk is None:                         # the code on disk is this window's again: nothing to restart into
            self.cmd_restartCancel()
            return False
        if self.restart_blocker():
            self._restart_calm = 0
            return True
        self._restart_calm += 1
        if self._restart_calm < self.RESTART_SETTLE:
            return True
        self._restart_queued = False
        if not os.access(LAUNCHER, os.X_OK) or not self.on_restart_app:
            self.push_version(refused="%s is missing" % LAUNCHER)
            return False
        log("restart Rivet: the run is over, restarting as asked")
        self.on_restart_app()
        return False

    def _restart_app_now(self):
        why = self.restart_blocker()                   # a message handled in between may have started something
        if why:
            self.push_version(refused=why)
        else:
            self.on_restart_app()
        return False

    def page_died(self, load):
        """The page's process ended and the window is about to load the page again: load() does that.
        The page comes from disk, this process does not (2026-12-30 d). When the code on disk has moved since
        Rivet started, a page loaded again would be a newer page in an older window. So with nothing running
        Rivet restarts instead, the same restart as the button. While something runs the page is loaded all the
        same (the run has to stay on screen) and the restart waits for its end: the new page hears `queued` and
        offers "Do not restart". True = this takes care of it, the caller loads nothing."""
        self.check_version(push=False)
        if self._disk is None or not self.on_restart_app or not os.access(LAUNCHER, os.X_OK):
            return False
        if self.restart_blocker():
            self._page_restart_later()
            return False
        GLib.idle_add(self._page_restart, load)        # not from inside WebKit's callback
        return True

    def _page_restart_later(self):
        log("the page ended and the code on disk has moved: restarting Rivet when what runs is over (%s)" % self.restart_blocker())
        if not self._restart_queued:
            self._restart_queued, self._restart_calm = True, 0
            GLib.timeout_add(self.RESTART_POLL_MS, self._restart_tick)

    def _page_restart(self, load):
        if self.restart_blocker():                     # something began in between: the page first, the restart after it
            self._page_restart_later()
            load()
        else:
            log("the page ended and the code on disk has moved: restarting Rivet, not loading a newer page into this window")
            self.on_restart_app()
        return False

    def _refresh_if_pre_boot(self):
        """A state.json written before the current boot describes the previous
        boot (typically the updates the reboot finished). The collector timer
        re-runs OnBootSec later; the first window after a boot starts that check
        itself rather than show the old list meanwhile. Once per process."""
        if getattr(self, "_boot_checked", False) or self.demo or self.applying:
            return
        self._boot_checked = True
        doc = self.load_state()
        if doc.get("status") != "ok":
            return                 # checking already / error: nothing to second-guess
        try:
            gen = datetime.fromisoformat(str(doc.get("generated_at"))).timestamp()
            with open("/proc/uptime") as f:
                booted = time.time() - float(f.read().split()[0])
        except (TypeError, ValueError, OSError):
            return
        if gen < booted:
            log("state.json predates this boot (%s); re-collecting" % doc.get("generated_at"))
            self.cmd_refresh({})

    def cmd_leaveDoctor(self, _msg):
        """The UI left the doctor view (back to the list): state pushes resume."""
        self.doctor_active = False
        self._flush_pending_state()

    cmd_backToList = cmd_leaveDoctor     # alias, in case the UI names it that way

    def cmd_refresh(self, _msg):
        self.doctor_active = False        # the UI is on the loading screen now
        if self._run is not None and self._run["ticked"]:
            # 2026-11-10: rows ticked for Update now are running; a collector now would race their
            # state.json patches (and npm outdated vs npm install). It runs when the run ends.
            log("refresh: deferred until the ticked Other-software rows finish")
            self._run["refresh"] = True
            return
        if self._collect_proc is not None:
            doc = self.load_state()
            if doc.get("status") != "ok" or doc.get("checked_at") == self._collect_from:
                # the escape-hatch button on a slow check: one collector at a time
                log("refresh: a collector is already running, not starting another")
                return
            # 2026-12-24: its list is out and only the model's comments are missing. That list
            # is old news now (an update may just have installed half of it): stop it, start over.
            if not self._collect_again:
                log("refresh: the running collector already wrote its list; stopping it for a fresh check")
                self._collect_again = True
                self._push_checking(doc)
                self._collect_proc.send_signal(15)
            return
        cmd = os.environ.get("RIVET_COLLECT_CMD")
        # --fresh (2026-12-27): a check started from the app is one somebody is looking at, so
        # Other machines refreshes Homebrew's own list now instead of once a day
        argv = shlex.split(cmd) if cmd else [COLLECT_BIN, "--quiet", "--fresh"]
        if not cmd and not os.path.exists(COLLECT_BIN):
            log("rivet-collect not installed; re-reading state.json only")
            self.push_state()
            self.push_error("rivet-collect is not installed yet (%s)." % COLLECT_BIN)
            return
        doc = self.load_state()
        self._push_checking(doc)
        try:
            proc = Gio.Subprocess.new(
                argv, Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_PIPE
            )
        except GLib.Error as exc:
            self.push_error("could not start %s: %s" % (argv[0], exc.message))
            self.push_state()
            return
        self._track(proc)
        self._collect_proc = proc
        self._collect_from = doc.get("checked_at")
        ctx = {"proc": proc, "buf": b"", "argv": argv, "last": None, "lines": 0}
        self._collect_read(proc.get_stderr_pipe(), ctx)

    def _push_checking(self, doc):
        now = datetime.now().astimezone().isoformat(timespec="seconds")   # a fresh stub, not a stale one
        self.push({"type": "state", "state": dict(doc, status="checking", generated_at=now)})

    def _collect_read(self, stream, ctx):
        stream.read_bytes_async(self.CHUNK, self.READ_PRIORITY, None, self._collect_chunk, ctx)

    def _collect_chunk(self, stream, res, ctx):
        # Drain the collector's stderr: a pipe nobody reads fills up after 64 KB and
        # a chatty collector blocks on it forever. Lines go to our log, the last one
        # is kept for the error message.
        try:
            data = stream.read_bytes_finish(res).get_data() or b""
        except GLib.Error as exc:
            log("collector stderr: %s" % exc.message)
            data = b""
        except Exception:
            log("collector stderr reader failed:\n" + traceback.format_exc())
            data = b""
        try:
            if data:
                ctx["buf"] += data
                while b"\n" in ctx["buf"]:
                    line, ctx["buf"] = ctx["buf"].split(b"\n", 1)
                    self._collect_line(line, ctx)
                self._collect_read(stream, ctx)
                return
            if ctx["buf"].strip():
                self._collect_line(ctx["buf"], ctx)
            ctx["buf"] = b""
        except Exception:
            log("collector stderr handling failed:\n" + traceback.format_exc())
        ctx["proc"].wait_async(None, self._collect_done, ctx)

    def _collect_line(self, raw, ctx):
        line = raw.decode("utf-8", "replace").rstrip()
        if not line:
            return
        ctx["last"] = line
        ctx["lines"] += 1
        if ctx["lines"] <= 200:
            log("collector: %s" % line)
        elif ctx["lines"] == 201:
            log("collector: (more stderr follows; not logged)")

    def _collect_done(self, proc, res, ctx):
        self._collect_proc = None
        again, self._collect_again = self._collect_again, False
        try:
            try:
                proc.wait_finish(res)
                rc, how = self._exit_info(proc)
            except GLib.Error as exc:
                self.push_error("collector failed: %s" % exc.message)
                rc, how = None, None
            if rc != 0 and how is not None and not again:
                tail = (" Last message: %s" % ctx["last"][:200]) if ctx.get("last") else ""
                name = os.path.basename(ctx["argv"][0])
                if self._interrupted(proc, rc):
                    # rivet-collect catches SIGTERM/SIGINT, writes status "error" /
                    # error "interrupted" to state.json itself and exits 128+N. The
                    # state push below carries that message; an error toast here
                    # would only talk over it.
                    log("%s interrupted (%s); state.json carries the message.%s" % (name, how, tail))
                else:
                    self.push_error("%s %s.%s" % (name, how, tail))
        except Exception:
            log("collector exit handling failed:\n" + traceback.format_exc())
        finally:
            self._release(proc)
            if again:
                self.cmd_refresh({})
            else:
                self.push_state()
            self._steam_resume()

    def cmd_apply(self, msg):
        """Update now: `items` = the system updates, `then` (2026-12-30) = the ticked Other-software rows.
        One message starts the whole run, and from here on the bridge owns it (see `_run_begin`)."""
        items = [str(i) for i in (msg.get("items") or [])]
        then = self._row_ids(msg.get("then"))
        if not items:
            if msg.get("then"):
                self.cmd_otherUpdateMany({"ids": msg["then"], "ticked": True})
            return
        if self.busy:
            log("apply refused: %s is still running"
                % ("a held-back operation" if self._held_watch else
                   "an update" if self.applying or self._run else "rivet-doctor"))
            self.push_error(self.BUSY_MSG)
            return
        if not os.environ.get("RIVET_APPLY_CMD") and not os.path.exists(APPLY_BIN) and not self.demo:
            self.push_error("rivet-apply is not installed yet (%s)." % APPLY_BIN)
            return
        self.doctor_active = False
        self._run_begin(items, then, True)

    def _system_spawn(self, items):
        """The system part of a run: one `rivet-apply --plan`. False: it did not start (said in an error)."""
        self._done_seen = False
        self._cur_step = "download"
        self._last_msg = None
        self.last_kmod_verified = None   # a verdict belongs to ONE run, never the previous
        self.last_release = None         # done.release of this run: the newer Fedora, downloaded
        self._sys_proc = None
        env_cmd = os.environ.get("RIVET_APPLY_CMD")
        if not env_cmd and not os.path.exists(APPLY_BIN):
            log("demo: rivet-apply not installed, using the built-in fake stream")
            self._fake_apply(items)
            return True
        plan_path = os.path.join(
            GLib.get_tmp_dir(), "rivet-plan-%d-%d.json" % (os.getpid(), int(time.time()))
        )
        write_json_atomic(plan_path, {"items": items})
        if env_cmd:
            argv = shlex.split(env_cmd) + ["--plan", plan_path]
        else:
            argv = [APPLY_BIN] + (["--dry-run"] if self.demo else []) + ["--plan", plan_path]
        log("apply: %s" % " ".join(argv))
        try:
            proc = Gio.Subprocess.new(
                argv, Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_MERGE
            )
        except GLib.Error as exc:
            self._run_drop("could not start %s: %s" % (argv[0], exc.message))
            return False
        self._track(proc)
        self._sys_proc = proc
        self._buf = b""
        self._read_chunk(proc.get_stdout_pipe(), proc)
        return True

    CHUNK = 16384
    # Behind GTK's own work (a redraw is 120): with the default priority a run that prints without a pause got
    # every turn of the main loop, and a click showed on the screen a second or two later (2026-12-30).
    READ_PRIORITY = GLib.PRIORITY_DEFAULT_IDLE

    def _read_chunk(self, stream, proc):
        stream.read_bytes_async(self.CHUNK, self.READ_PRIORITY, None, self._on_chunk, proc)

    def _on_chunk(self, stream, res, proc):
        # Raw chunked reads, split on newlines here. A zero-length read is EOF
        # and only EOF. DataInputStream.read_line_finish() hands back b"" for
        # BOTH a blank line and EOF (never None), which made the old reader
        # re-arm itself forever once rivet-apply exited: the main loop spun at
        # 85% CPU and the window stopped answering clicks (2026-09-18).
        #
        # Nothing in here may escape: an exception in a GLib callback is only
        # printed, the read would never be re-armed and `applying` would stay
        # set for good. So: log it, synthesize the failure, keep draining.
        try:
            data = stream.read_bytes_finish(res).get_data() or b""
        except GLib.Error as exc:
            log("apply stream error: %s" % exc.message)
            data = b""
        except Exception:
            self._apply_internal_error("read")
            data = b""
        if not data:
            try:
                if proc is self._sys_proc:
                    self._flush_partial()
            except Exception:
                self._apply_internal_error("last line")
            proc.wait_async(None, self._on_apply_exit, None)
            return
        if proc is not self._sys_proc:       # the tail of a run that had its verdict; another one is on
            self._read_chunk(stream, proc)
            return
        self._buf += data
        try:
            while b"\n" in self._buf:
                line, self._buf = self._buf.split(b"\n", 1)
                self._handle_line(line)
        except Exception:
            self._apply_internal_error("line")
        self._read_chunk(stream, proc)

    def _apply_internal_error(self, where):
        """A bug in our own reader: never leave the UI waiting or `applying` stuck."""
        log("internal error in the apply reader (%s):\n%s" % (where, traceback.format_exc()))
        if self._done_seen:
            return
        self._done_seen = True
        self._push_synthetic_done(
            "Rivet hit an internal error while reading rivet-apply's output (%s); "
            "the run itself may well have finished. Check the log." % where, None)

    def _handle_line(self, raw):
        line = raw.decode("utf-8", "replace").strip()
        if line:
            self._forward_event(line)

    def _flush_partial(self):
        tail, self._buf = self._buf, b""
        if tail.strip():
            self._handle_line(tail)

    def _on_apply_exit(self, proc, res, _u):
        try:
            try:
                proc.wait_finish(res)
            except GLib.Error as exc:
                log("apply wait: %s" % exc.message)
            if proc is self._sys_proc:
                self._apply_finished(proc)
        except Exception:
            self._apply_internal_error("exit")
        finally:
            self._release(proc)
            if proc is self._sys_proc:
                self._sys_proc = None
                self._system_over()          # this PC's other rows are next, or the run is over
            self._flush_pending_state()
            # state.json still lists what was just installed; re-collect so the
            # list is current before the next window (or the reboot) reads it.
            # The done screen is kept: a state push never replaces it.
            GLib.timeout_add(600, lambda: (self.cmd_refresh({}), False)[1])

    def _forward_event(self, line):
        try:
            ev = json.loads(line)
        except ValueError:
            ev = None
        if not isinstance(ev, dict):
            # Not a contract event (a stray tool line): keep it, attached to the
            # step that is currently running, so it shows up in the details log.
            ev = {"ts": None, "step": self._cur_step, "status": "progress", "pct": None,
                  "msg": None, "log": line}
        if self._done_seen:
            log("ignoring output after the done event: %s" % line[:120])
            return
        if ev.get("step") == "done":
            self.last_kmod_verified = ev.get("kmod_verified")
            rel = ev.get("release")
            self.last_release = rel if isinstance(rel, dict) and rel.get("downloaded") else None
            self._done_seen = True
        elif ev.get("step"):
            self._cur_step = ev["step"]
        if ev.get("step") != "done" and (ev.get("msg") or ev.get("log")):
            self._last_msg = ev.get("msg") or ev.get("log")
        self._push_progress(ev)

    def _apply_finished(self, proc):
        rc, how = self._exit_info(proc)
        if self._done_seen:
            # rivet-apply told us how it ended; its summary is the truth. The old
            # code pushed "rivet-apply exited 1." over it whenever kmod_verified
            # was null, which hid the real story on 2026-09-21.
            if rc != 0:
                log("rivet-apply %s after its done event" % how)
            return
        # No done event at all (crash, kill, OOM): say what IS known.
        self._done_seen = True
        self._push_synthetic_done("rivet-apply %s before reporting a result." % how, rc)

    def _push_synthetic_done(self, cause, rc):
        summary = "%s Last step reached: %s.%s Full log: %s" % (
            cause, self._cur_step,
            (" Last message: %s." % str(self._last_msg)[:240].rstrip(".")) if self._last_msg else "",
            APPLY_LOG)
        self._push_progress({
            "ts": None, "step": "done", "status": "fail", "pct": 100, "msg": summary, "log": None,
            "reboot_required": False, "kmod_verified": None, "summary": summary,
            "cause": cause, "error": None, "last_msg": self._last_msg, "warnings": [], "results": {},
            "log_path": APPLY_LOG, "synthetic": True, "last_step": self._cur_step,
            "exit_code": rc})

    # ------------------------------------------------------------ held back
    # Try / verify / keep / roll back a pinned Flatpak ref (CONTRACT.md, "Held back").
    # Each command is one rivet-apply process streamed to the UI as {"type":"held"}
    # messages. Every process gets its OWN buffer: the watcher and a manual Keep /
    # Roll back can overlap, and they must not share the apply reader's state.
    def _held_argv(self, *args):
        env_cmd = os.environ.get("RIVET_APPLY_CMD")
        if env_cmd:
            return shlex.split(env_cmd) + list(args)
        if self.demo or not os.path.exists(APPLY_BIN):
            return None          # demo never touches a real pin
        return [APPLY_BIN] + list(args)

    def _held_run(self, action, ref, *args):
        argv = self._held_argv(*args)
        if argv is None:
            if self.demo:
                self._fake_held(action, ref)
            else:
                self.push_error("rivet-apply is not installed yet (%s)." % APPLY_BIN)
            return None
        log("held %s: %s" % (action, " ".join(argv)))
        try:
            proc = Gio.Subprocess.new(
                argv, Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_MERGE)
        except GLib.Error as exc:
            self._held_push_done(action, ref, "could not start %s: %s" % (argv[0], exc.message))
            return None
        self._track(proc)
        ctx = {"proc": proc, "buf": b"", "done": False, "action": action, "ref": ref,
               "last": None, "cancelled": False}
        self._held_read(proc.get_stdout_pipe(), ctx)
        return ctx

    def _held_read(self, stream, ctx):
        stream.read_bytes_async(self.CHUNK, self.READ_PRIORITY, None, self._held_chunk, ctx)

    def _held_chunk(self, stream, res, ctx):
        # Same rules as _on_chunk: a zero-length read is EOF and only EOF, and no
        # exception may escape (it would leave `applying` set and the UI waiting).
        try:
            data = stream.read_bytes_finish(res).get_data() or b""
        except GLib.Error as exc:
            log("held stream error: %s" % exc.message)
            data = b""
        except Exception:
            self._held_internal_error(ctx, "read")
            data = b""
        if not data:
            try:
                if ctx["buf"].strip():
                    self._held_line(ctx["buf"], ctx)
            except Exception:
                self._held_internal_error(ctx, "last line")
            ctx["buf"] = b""
            ctx["proc"].wait_async(None, self._held_exit, ctx)
            return
        ctx["buf"] += data
        try:
            while b"\n" in ctx["buf"]:
                line, ctx["buf"] = ctx["buf"].split(b"\n", 1)
                self._held_line(line, ctx)
        except Exception:
            self._held_internal_error(ctx, "line")
        self._held_read(stream, ctx)

    def _held_internal_error(self, ctx, where):
        log("internal error in the held reader (%s, %s):\n%s"
            % (ctx["action"], where, traceback.format_exc()))
        if ctx["done"] or ctx["cancelled"]:
            return
        ctx["done"] = True
        self._held_push_done(
            ctx["action"], ctx["ref"],
            "Rivet hit an internal error while reading rivet-apply's output (%s). Nothing "
            "is rolled back automatically; the trial, if one was started, is still on disk."
            % where)

    def _held_line(self, raw, ctx):
        line = raw.decode("utf-8", "replace").strip()
        if not line or ctx["cancelled"] or ctx["done"]:
            return
        try:
            ev = json.loads(line)
        except ValueError:
            ev = None
        if not isinstance(ev, dict):
            ev = {"ts": None, "step": "held", "status": "progress", "pct": None, "msg": None,
                  "log": line}
        if ev.get("verdict") in ("ok", "fail") and ctx is self._held_watch:
            self._held_verdict = True      # from here on the watcher owns the outcome
        if ev.get("step") == "done":
            ctx["done"] = True
        elif ev.get("msg") or ev.get("log"):
            ctx["last"] = ev.get("msg") or ev.get("log")
        self.push({"type": "held", "event": ev})

    def _held_exit(self, proc, res, ctx):
        # A cancelled watcher (manual Keep / Roll back won) must NOT clear `applying`:
        # the manual operation that replaced it is running and owns the flag now.
        owns_flag = ctx["action"] in ("keep", "rollback", "verify") and not ctx["cancelled"]
        try:
            try:
                proc.wait_finish(res)
            except GLib.Error as exc:
                log("held wait: %s" % exc.message)
            rc, how = self._exit_info(proc)
            if ctx is self._held_watch:
                self._held_watch = None
            if owns_flag:
                self.applying = False
            if ctx["cancelled"]:
                return
            if not ctx["done"]:
                ctx["done"] = True
                self._held_push_done(
                    ctx["action"], ctx["ref"],
                    "rivet-apply %s before reporting a result. Nothing is rolled back "
                    "automatically; the trial, if one was started, is still on disk.%s" % (
                        how, (" Last message: %s" % str(ctx["last"])[:200]) if ctx["last"] else ""))
            # No refresh here: the result screen's Done button asks for one, and two
            # collectors racing each other redraw the list twice.
        except Exception:
            self._held_internal_error(ctx, "exit")
        finally:
            if ctx is self._held_watch:
                self._held_watch = None
            if owns_flag:
                self.applying = False
            self._release(proc)
            self._flush_pending_state()

    def _held_push_done(self, action, ref, summary, result="failed", clear=True):
        """One synthetic terminal event. `clear` releases `applying`; a refusal of a
        second command must leave the running operation's flag alone."""
        if clear:
            self.applying = False
        self.push({"type": "held", "event": {
            "ts": None, "step": "done", "status": "fail", "pct": 100, "msg": summary, "log": None,
            "summary": summary, "cause": summary, "synthetic": True, "log_path": APPLY_LOG,
            "held": {"action": action, "result": result, "ref": ref}}})

    def _held_refuse(self, action, ref):
        log("held %s refused: another operation is still running" % action)
        self._held_push_done(action, ref, self.BUSY_MSG, result="refused", clear=False)

    def _held_stop_watch(self):
        """Manual Keep / Roll back wins over the watcher, unless it already has a verdict."""
        ctx = self._held_watch
        if ctx is None:
            return True
        if self._held_verdict:
            return False
        ctx["cancelled"] = True
        self._held_watch = None
        self.applying = False            # the flag changes hands here, not at its exit
        try:
            ctx["proc"].send_signal(15)    # held_ops turns SIGTERM into a clean exit
        except Exception as exc:
            log("could not stop the watcher: %r" % exc)
        return True

    def cmd_tryHeld(self, msg):
        ref = str(msg.get("ref") or "")
        if not ref:
            return
        if self.busy:
            self._held_refuse("try", ref)
            return
        self._held_verdict = False
        args = ["--try-held", ref] + (["--force"] if msg.get("force") else [])
        self._held_run("try", ref, *args)

    def cmd_verifyHeld(self, msg):
        ref = str(msg.get("ref") or "")
        if not ref:
            return
        if self._held_watch is not None:
            if self._held_watch["ref"] == ref:
                # The UI is already waiting on exactly this watcher (a re-send after a
                # reload, say): it will deliver its own done event. Say so, start nothing.
                log("verifyHeld: already watching %s" % ref)
                self.push({"type": "held", "event": {
                    "ts": None, "step": "watch", "status": "progress", "pct": None, "msg": None,
                    "log": "Already watching; nothing restarted.",
                    "held": {"action": "verify", "ref": ref}}})
                return
            self._held_refuse("verify", ref)
            return
        if self.busy:                      # an apply, a manual keep/rollback or the doctor
            self._held_refuse("verify", ref)
            return
        self._held_verdict = False
        timeout = msg.get("timeout") or 240
        self.applying = True               # keep collector refreshes from redrawing the screen
        self._held_watch = self._held_run("verify", ref, "--verify-held", ref,
                                          "--timeout", str(timeout))
        if self._held_watch is None and not self.demo:
            self.applying = False

    def cmd_keepHeld(self, msg):
        self._held_manual("keep", "--keep-held", msg)

    def cmd_rollbackHeld(self, msg):
        self._held_manual("rollback", "--rollback-held", msg)

    def _held_manual(self, action, flag, msg):
        ref = str(msg.get("ref") or "")
        if not ref:
            return
        if (self.applying and self._held_watch is None) or self.doctor_running:
            # busy with something that is NOT the watcher (the watcher is the one
            # thing a manual Keep / Roll back is allowed to replace)
            self._held_refuse(action, ref)
            return
        if not self._held_stop_watch():
            log("held %s ignored: the watcher already reached a verdict" % action)
            return
        self.applying = True
        if self._held_run(action, ref, flag, ref) is None and not self.demo:
            self.applying = False

    def _fake_held(self, action, ref):
        """--demo: a canned stream, so the screens can be seen without touching a pin."""
        held = {"ref": ref, "display_name": "gamescope", "label": "the game",
                "from_version": "3.16.28", "to_version": "3.16.30"}
        seq = {
            "try": [("trial", "start", 0, "Checking gamescope…"),
                    ("trial", "progress", 30, "Updating gamescope to 3.16.30…"),
                    ("trial", "awaiting_verify", 100, "gamescope 3.16.30 is installed. Now launch the game. I'm watching."),
                    ("done", "ok", "awaiting_verify", "Demo: nothing was changed.")],
            "verify": [("watch", "start", 0, "Waiting for you to launch the game…"),
                       ("watch", "progress", 30, "The game is running, 25 s…"),
                       ("watch", "progress", 80, "The game is running, 60 s…"),
                       ("done", "ok", "kept", "gamescope 3.16.30 kept. Pin removed. (demo)")],
            "keep": [("done", "ok", "kept", "gamescope 3.16.30 kept. Pin removed. (demo)")],
            "rollback": [("done", "ok", "rolled_back",
                          "Rolled back to 3.16.28 and pinned again. 3.16.30 is marked bad. (demo)")],
        }[action]

        def step(i):
            if i < len(seq):
                name, status, a, b = seq[i]
                if name == "done":
                    ev = {"step": "done", "status": status, "summary": b, "msg": b,
                          "held": dict(held, action=action, result=a)}
                    self.applying = False
                else:
                    ev = {"step": name, "status": status, "pct": a, "msg": b, "log": None,
                          "held": held}
                self.push({"type": "held", "event": ev})
                GLib.timeout_add(900, step, i + 1)
            return False

        GLib.timeout_add(250, step, 0)

    # ------------------------------------------------------------ fix it (doctor)
    # "Fix it" on a failed result: rivet-doctor diagnose (Claude, read-only tools)
    # streams {"type":"doctor","mode":"diagnose","event":ev}; its done event carries
    # the diagnosis and the path of the saved fix. "Run the fix" streams the same
    # way with mode "run". One process at a time; a second click is ignored.
    def _doctor_argv(self, *args):
        env_cmd = os.environ.get("RIVET_DOCTOR_CMD")
        if env_cmd:
            return shlex.split(env_cmd) + list(args)
        if os.path.exists(DOCTOR_BIN):
            # --demo never calls Claude and never runs a fix: canned story
            return [DOCTOR_BIN] + list(args) + (["--fake", "ok"] if self.demo else [])
        return None

    def _doctor_run(self, mode, *args):
        self.doctor_active = True         # the UI is on the doctor view from here on
        if self.doctor_running:
            if self._doctor["mode"] == mode:
                # The contract's "second click is ignored": the running process keeps
                # streaming into the view the UI just reset, and its done ends the wait.
                log("doctor: already running %s, ignoring the second click" % mode)
                return None
            self._doctor_push_done(mode, "Not now: the doctor is still busy with the %s. "
                                   "Wait for it to finish." % (
                                       "diagnosis" if self._doctor["mode"] == "diagnose" else "fix"))
            return None
        if self.applying:
            self._doctor_push_done(mode, self.BUSY_MSG)
            return None
        argv = self._doctor_argv(*args)
        if argv is None:
            self._doctor_push_done(mode, "rivet-doctor is not installed yet (%s)." % DOCTOR_BIN)
            return None
        log("doctor %s: %s" % (mode, " ".join(argv)))
        try:
            proc = Gio.Subprocess.new(
                argv, Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_MERGE)
        except GLib.Error as exc:
            self._doctor_push_done(mode, "could not start %s: %s" % (argv[0], exc.message))
            return None
        self._track(proc)
        ctx = {"proc": proc, "buf": b"", "done": False, "mode": mode, "last": None, "step": None}
        self._doctor = ctx
        self._notify_busy()
        self._doctor_read(proc.get_stdout_pipe(), ctx)
        return ctx

    def _doctor_read(self, stream, ctx):
        stream.read_bytes_async(self.CHUNK, self.READ_PRIORITY, None, self._doctor_chunk, ctx)

    def _doctor_chunk(self, stream, res, ctx):
        # Same rules as _on_chunk: zero-length read = EOF, and nothing may escape.
        try:
            data = stream.read_bytes_finish(res).get_data() or b""
        except GLib.Error as exc:
            log("doctor stream error: %s" % exc.message)
            data = b""
        except Exception:
            self._doctor_internal_error(ctx, "read")
            data = b""
        if not data:
            try:
                if ctx["buf"].strip():
                    self._doctor_line(ctx["buf"], ctx)
            except Exception:
                self._doctor_internal_error(ctx, "last line")
            ctx["buf"] = b""
            ctx["proc"].wait_async(None, self._doctor_exit, ctx)
            return
        ctx["buf"] += data
        try:
            while b"\n" in ctx["buf"]:
                line, ctx["buf"] = ctx["buf"].split(b"\n", 1)
                self._doctor_line(line, ctx)
        except Exception:
            self._doctor_internal_error(ctx, "line")
        self._doctor_read(stream, ctx)

    def _doctor_internal_error(self, ctx, where):
        log("internal error in the doctor reader (%s, %s):\n%s"
            % (ctx["mode"], where, traceback.format_exc()))
        if ctx["done"]:
            return
        self._doctor_push_done(
            ctx["mode"], "Rivet hit an internal error while reading rivet-doctor's output "
            "(%s). Check %s." % (where, DOCTOR_LOG), ctx=ctx)

    def _doctor_line(self, raw, ctx):
        line = raw.decode("utf-8", "replace").strip()
        if not line or ctx["done"]:
            return
        try:
            ev = json.loads(line)
        except ValueError:
            ev = None
        if not isinstance(ev, dict):
            ev = {"ts": None, "step": ctx["step"] or "doctor", "status": "progress", "pct": None,
                  "msg": None, "log": line}
        if ev.get("step") == "done":
            ctx["done"] = True
        else:
            if ev.get("step"):
                ctx["step"] = ev["step"]
            if ev.get("msg") or ev.get("log"):
                ctx["last"] = ev.get("msg") or ev.get("log")
        self.push({"type": "doctor", "mode": ctx["mode"], "event": ev})
        if ev.get("step") == "done" and ctx["mode"] == "diagnose":
            self._maybe_recheck(ev)

    # 2026-10-12: rivet-apply's verify raced depmod, said "NVIDIA module NOT verified", and
    # the doctor then found nothing wrong ("nothing to run, safe to restart"). The run's
    # kmod_verified=False still blocked Restart, with no way out but a reboot from a terminal.
    # So a diagnosis of that shape re-runs the check for real: `rivet-apply --verify-kmod`
    # (read-only, ~1 s). Its events stream to the UI as mode "recheck"; a done with
    # kmod_verified true lifts the block.
    FAKE_RECHECK = [
        {"ts": None, "step": "verify", "status": "start", "pct": 0,
         "msg": "Verifying the NVIDIA module for 7.2.6-200.fc44.x86_64…", "log": None},
        {"ts": None, "step": "verify", "status": "progress", "pct": 90,
         "msg": "modinfo -k 7.2.6-200.fc44.x86_64 nvidia: ok", "log": None},
        {"ts": None, "step": "verify", "status": "ok", "pct": 100,
         "msg": "NVIDIA module verified for the new kernel.", "log": None},
        {"ts": None, "step": "done", "status": "ok", "pct": 100, "reboot_required": True,
         "kmod_verified": True, "kver": "7.2.6-200.fc44.x86_64",
         "summary": "The NVIDIA module is verified for 7.2.6-200.fc44.x86_64. A reboot is needed to finish."},
    ]

    def _maybe_recheck(self, ev):
        if ev.get("status") != "ok" or self.last_kmod_verified is not False:
            return
        g = ev.get("diagnosis") or {}
        if (g.get("fix") or {}).get("available") or (g.get("reboot") or {}).get("safe") != "yes":
            return
        argv = self._held_argv("--verify-kmod")      # same resolution rules as the held ops
        if argv is None:
            if self.demo:
                self._recheck_events([dict(e) for e in self.FAKE_RECHECK])
            else:
                log("recheck: rivet-apply is not installed (%s)" % APPLY_BIN)
            return
        log("recheck: %s" % " ".join(argv))
        try:
            proc = Gio.Subprocess.new(
                argv, Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_MERGE)
        except GLib.Error as exc:
            log("recheck: could not start %s: %s" % (argv[0], exc.message))
            return
        self._track(proc)
        proc.communicate_utf8_async(None, None, self._recheck_finished, None)

    def _recheck_finished(self, proc, res, _u):
        try:
            try:
                _ok, out, _err = proc.communicate_utf8_finish(res)
            except GLib.Error as exc:
                log("recheck: %s" % exc.message)
                out = ""
            evs = []
            for line in (out or "").splitlines():
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if isinstance(ev, dict):
                    evs.append(ev)
            self._recheck_events(evs)
        except Exception:
            log("internal error in the recheck reader:\n%s" % traceback.format_exc())
        finally:
            self._release(proc)

    def _recheck_events(self, evs):
        done = next((e for e in evs if e.get("step") == "done"), None)
        if done is None:
            log("recheck: rivet-apply --verify-kmod ended without a done event")
            return
        if done.get("kmod_verified") is True:
            self.last_kmod_verified = True
            self._run_lifted(done)
        log("recheck: kmod_verified=%r" % done.get("kmod_verified"))
        for ev in evs:
            self.push({"type": "doctor", "mode": "recheck", "event": ev})

    def _run_lifted(self, ev):
        """The kept run gets the new verdict too (2026-12-30 b): a page loaded again painted the old "do NOT
        restart". A run that failed only on the module is a good one now; one with another problem stays failed."""
        run = self._last_run
        old = run["system"]["done"] if run else None
        if not old or old.get("kmod_verified") is not False:
            return
        res = old.get("results") or {}
        only = (str(old.get("cause") or "").startswith("The NVIDIA kernel module") and not old.get("error")
                and not any(v.get("missing") or v.get("failed") for v in res.values() if isinstance(v, dict)))
        new = dict(old, kmod_verified=True, reboot_required=bool(ev.get("reboot_required")))
        if old.get("status") == "fail":
            new.update({"status": "ok", "cause": None, "summary": ev.get("summary")} if only else
                       {"cause": "The NVIDIA module is verified now. Something else in this run did not go through; the details have it."})
        run["system"]["done"] = new
        run["restart"] = self._restart_offer(run)

    def _restart_offer(self, run):
        done = run["system"]["done"] or {}
        return ("blocked" if done.get("kmod_verified") is False else "release" if self.last_release and run["items"]
                else "restart" if done.get("reboot_required") else "none")

    def _doctor_exit(self, proc, res, ctx):
        try:
            try:
                proc.wait_finish(res)
            except GLib.Error as exc:
                log("doctor wait: %s" % exc.message)
            rc, how = self._exit_info(proc)
            if not ctx["done"]:
                self._doctor_push_done(
                    ctx["mode"], "rivet-doctor %s before reporting a result.%s" % (
                        how, (" Last message: %s" % str(ctx["last"])[:200]) if ctx["last"] else ""),
                    ctx=ctx)
            elif rc != 0:
                log("rivet-doctor %s after its done event" % how)
        except Exception:
            self._doctor_internal_error(ctx, "exit")
        finally:
            ctx["done"] = True
            self._release(proc)
            self._notify_busy()

    def _doctor_push_done(self, mode, summary, ctx=None):
        if ctx is not None:
            ctx["done"] = True
        self.push({"type": "doctor", "mode": mode, "event": {
            "ts": None, "step": "done", "status": "fail", "pct": 100, "msg": summary, "log": None,
            "summary": summary, "cause": summary, "synthetic": True, "log_path": DOCTOR_LOG,
            "diagnosis": None, "fix_path": None}})
        if ctx is not None:
            self._notify_busy()

    def cmd_fixIt(self, msg):
        if not self.claude_path() and not self.demo:
            self.doctor_active = True
            self._doctor_push_done("diagnose", self.NO_CLAUDE)
            return
        log_path = str(msg.get("log") or APPLY_LOG)
        self._doctor_run("diagnose", "diagnose", "--log", log_path)

    def cmd_runFix(self, msg):
        self.doctor_active = True
        path = str(msg.get("fix") or "")
        # Only a diagnosis rivet-doctor wrote itself, never an arbitrary file.
        real = os.path.realpath(path) if path else ""
        if not real or not real.startswith(os.path.realpath(DOCTOR_DIR) + os.sep) \
                or not os.path.isfile(real):
            self._doctor_push_done("run", "No saved diagnosis to run (%s)." % (path or "none"))
            return
        self._doctor_run("run", "run", "--fix", real)

    def cmd_quitSteam(self, _msg):
        argv = ["flatpak", "kill", STEAM_REF]
        log("quitSteam: %s" % " ".join(argv))
        try:
            proc = Gio.Subprocess.new(
                argv, Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_SILENCE
            )
        except GLib.Error as exc:
            self.push_error("could not run flatpak kill: %s" % exc.message)
            return
        self._track(proc)
        proc.wait_async(None, self._steam_done, None)

    def _steam_done(self, proc, res, _u):
        try:
            proc.wait_finish(res)
        except GLib.Error as exc:
            log("flatpak kill: %s" % exc.message)
        finally:
            self._release(proc)
        # 2026-11-10: no full collect (21 s) to learn one fact: poll `flatpak ps` until Steam
        # is gone (at most STEAM_QUIT_WAIT_S), then re-derive the Steam rows in state.json
        self.steam_recheck("quit")

    # ------------------------------------------------- Steam-only re-check (2026-11-10)
    # backend/steam_check.py: `flatpak ps` + the collector's own rules on the Steam rows only,
    # written to state.json when something changed (checked_at kept). Runs after Quit Steam and
    # when the window gains focus (at most once per STEAM_FOCUS_GAP_S), never next to anything
    # that writes state.json or redraws the screen: an apply, a held trial, an Other software
    # run or bulk run, a doctor run, a collector.
    def _steam_blocker(self):
        if self._collect_proc is not None:
            return "a check is running"
        if self.applying or self._held_watch is not None:
            return "an update is running"
        if self._run is not None or self._other is not None:
            return "an Other software run is going"
        if self.doctor_running:
            return "the doctor is running"
        return None

    def steam_recheck(self, reason="focus"):
        """Start one Steam-only re-check; False when it did not start (debounced, busy, or
        nothing on disk to correct). A Quit Steam that cannot run now runs when the blocker ends."""
        quit_ = reason == "quit"
        if not quit_ and time.monotonic() - self._steam_last < STEAM_FOCUS_GAP_S:
            return False
        if self._steam is not None or self._steam_blocker():
            if quit_:
                self._steam_after = True
                log("steam check after Quit Steam: waiting (%s)"
                    % ("a re-check is running" if self._steam is not None else self._steam_blocker()))
            return False
        why = None
        if not os.path.isfile(STATE_FILE):
            why = "no state.json yet"          # demo sample, first run: nothing to correct
        elif not os.path.isfile(STEAM_CHECK):
            why = "%s is missing" % STEAM_CHECK
        else:
            argv = [sys.executable, STEAM_CHECK]
            if quit_:
                argv += ["--wait-gone", str(STEAM_QUIT_WAIT_S)]
            try:
                proc = Gio.Subprocess.new(argv, Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_MERGE)
            except GLib.Error as exc:
                why = "could not start: %s" % exc.message
        if why:
            log("steam check (%s): not run, %s" % (reason, why))
            if quit_:                          # the page is waiting to hear how Quit Steam went
                self.push({"type": "steam", "event": {"reason": reason, "steam_running": None, "changed": False,
                                                      "wrote": False, "skipped": why, "waited_ms": 0}})
            return False
        self._steam_last = time.monotonic()
        self._steam = {"proc": proc, "reason": reason, "t0": time.monotonic()}
        self._track(proc)
        proc.communicate_utf8_async(None, None, self._steam_finished, self._steam)
        return True

    def _steam_finished(self, proc, res, ctx):
        out = None
        try:
            try:
                _ok, text, _err = proc.communicate_utf8_finish(res)
            except GLib.Error as exc:
                log("steam check: %s" % exc.message)
                text = ""
            for line in (text or "").splitlines():
                try:
                    ev = json.loads(line)
                except ValueError:
                    if line.strip():
                        log("steam check: %s" % line[:300])
                    continue
                if isinstance(ev, dict):
                    out = ev
            if out is None:
                rc, how = self._exit_info(proc)
                out = {"steam_running": None, "changed": False, "wrote": False,
                       "skipped": "steam check %s without a result" % how, "waited_ms": 0}
            ms = int((time.monotonic() - ctx["t0"]) * 1000)
            log("steam check (%s): steam_running=%s wrote=%s skipped=%s in %d ms"
                % (ctx["reason"], out.get("steam_running"), out.get("wrote"), out.get("skipped"), ms))
            if out.get("wrote"):
                if self.applying or self.doctor_active:
                    self._state_pending = True
                else:
                    self.push_state()
            self.push({"type": "steam", "event": dict(out, reason=ctx["reason"], ms=ms)})
        except Exception:
            log("internal error in the steam check reader:\n%s" % traceback.format_exc())
        finally:
            self._steam = None
            self._release(proc)
            self._steam_resume()

    def _steam_resume(self):
        """Run the Quit Steam re-check that had to wait, once nothing blocks it any more."""
        if self._steam_after and self._steam is None and not self._steam_blocker():
            self._steam_after = False
            self.steam_recheck("quit")

    def cmd_restart(self, msg):
        if self.last_kmod_verified is False:
            self.push_error(
                "Refusing to reboot: the NVIDIA kernel module was not verified for the new kernel."
            )
            return
        if self._run is not None or self._other is not None:
            # 2026-11-10: the UI disables Restart now until everything the run started has finished
            # (2026-12-30: on every machine), and a restart that slips through is refused here too
            self.push_error("Not yet: Other software is still updating. Restart when it finishes.")
            return
        if msg.get("release") is not None:
            # 2026-11-03: restart INTO the downloaded release upgrade. Not logind: dnf5's own
            # `system-upgrade reboot` (rivet-apply --release-reboot, as root through polkit),
            # and only for the version this run downloaded.
            try:
                version = int(msg.get("release"))
            except (TypeError, ValueError):
                self.push_error("Refusing to restart: no release version.")
                return
            if not self.last_release or int(self.last_release.get("version") or 0) != version:
                self.push_error("Refusing to restart: Fedora %d was not downloaded in this run." % version)
                return
            detail = ("The computer restarts into the Fedora %d installer: a text screen with progress "
                      "for 20 to 60 minutes, then it comes back on Fedora %d. Do not power it off "
                      "while that runs." % (version, version))
            self.confirm("Restart and install Fedora %d?" % version, detail,
                         lambda ok: self._do_release_reboot(ok, version))
            return
        detail = "The system will reboot now to finish applying the updates."
        self.confirm("Restart now?", detail, self._do_reboot)

    def _do_release_reboot(self, ok, version):
        if not ok:
            return
        if self.busy:
            self.push_error(self.BUSY_MSG)
            return
        env_cmd = os.environ.get("RIVET_APPLY_CMD")
        if env_cmd:
            argv = shlex.split(env_cmd) + ["--release-reboot", str(version)]
        elif os.path.exists(APPLY_BIN):
            argv = [APPLY_BIN, "--release-reboot", str(version)]
        elif self.demo:
            self.push_error("Demo: this is where the computer would restart into the Fedora %d installer." % version)
            return
        else:
            self.push_error("rivet-apply is not installed yet (%s)." % APPLY_BIN)
            return
        log("release reboot: %s" % " ".join(argv))
        try:
            proc = Gio.Subprocess.new(
                argv, Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_MERGE
            )
        except GLib.Error as exc:
            self.push_error("could not start %s: %s" % (argv[0], exc.message))
            return
        self._track(proc)
        proc.communicate_utf8_async(None, None, self._release_reboot_done, version)

    def _release_reboot_done(self, proc, res, version):
        """The machine is going down on success; a refusal (prompt dismissed, nothing
        downloaded) comes back as the done event's cause and is shown as an error."""
        try:
            _ok, out, _err = proc.communicate_utf8_finish(res)
        except GLib.Error as exc:
            out = ""
            log("release reboot: %s" % exc.message)
        finally:
            self._release(proc)
        done = None
        for line in (out or "").splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if isinstance(ev, dict) and ev.get("step") == "done":
                done = ev
        rc, how = self._exit_info(proc)
        if done and done.get("status") == "ok":
            log("release reboot: %s" % done.get("summary"))
            return
        cause = (done or {}).get("cause") or (done or {}).get("summary") or ("rivet-apply %s." % how)
        self.push_error("Not restarted: %s" % cause.rstrip(".").replace("Not restarted: ", ""))

    def _do_reboot(self, ok):
        if not ok:
            return
        if self.last_kmod_verified is False:
            self.push_error("Refusing to reboot: NVIDIA kernel module not verified.")
            return
        if self.busy:                    # something was started while the question was on screen
            self.push_error(self.BUSY_MSG)
            return
        if os.environ.get("RIVET_QA_JS"):        # a test drives the page: the system bus in its shell is the real one
            log("qa: this is where the computer would restart")
            return
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
            bus.call_sync(
                "org.freedesktop.login1",
                "/org/freedesktop/login1",
                "org.freedesktop.login1.Manager",
                "Reboot",
                GLib.Variant("(b)", (True,)),
                None,
                Gio.DBusCallFlags.NONE,
                -1,
                None,
            )
        except GLib.Error as exc:
            self.push_error("Reboot refused: %s" % exc.message)

    def cmd_openUrl(self, msg):
        url = msg.get("url") or ""
        if not url.startswith(("http://", "https://")):
            log("refusing to open %r" % url)
            return
        try:
            Gio.AppInfo.launch_default_for_uri(url, None)
        except GLib.Error as exc:
            self.push_error("could not open %s: %s" % (url, exc.message))

    # ------------------------------------------------------------ other software
    # An Update / Install in HA button (CONTRACT.md "Other software", 2026-10-31 b): one
    # `rivet-apply --other-update ID`. The UI sends only the row id; rivet-apply rebuilds
    # the command from state.json. Streamed as {"type":"other","event":ev}, own buffer.
    def cmd_otherUpdate(self, msg):
        if self.is_local(self._row(msg.get("id"))):
            return self._local_start(str(msg.get("id")))
        need = self._password_need(self._row(msg.get("id")))
        if need and self._run is None:
            return self._with_password(msg, "--other-update", need)
        return self._other_spawn(msg, "--other-update")

    # ---- local actions (2026-12-29, backend/local_actions.py): your own script behind a row ----
    # Its optional `before` is not a confirmation (the click or the tick was that) but a step for the
    # person: "plug it in". So it is asked when the row's turn comes, here and not on the page, and only
    # its answer becomes --confirmed; rivet-apply refuses a script with a `before` without that.
    is_local = staticmethod(LANES.is_local)

    def _local_start(self, rid, at=None):
        """Run it, or ask first. In a run (`at`) the answer continues the run. False: nothing started or asked."""
        it = self._row(rid)
        before = ((it or {}).get("local") or {}).get("before")
        if not before or not self.is_local(it):
            return self._other_spawn({"id": rid}, "--other-update", at=at)
        if self._local_ask or (self.busy and not at):
            self._other_push_done(rid, self.BUSY_MSG, result="refused", clear=False, at=at)
            return False
        self._local_ask = {"id": rid, "name": str(it.get("name") or rid), "text": str(before)[:300],
                           "label": str(it.get("button") or "Update"), "at": at}
        log("local action %s: asking first" % rid)
        self._push_local_ask()
        if self.on_attention:                # the window was closed while the run went on: it has a question now
            self.on_attention()
        return True

    def _push_local_ask(self):
        a = self._local_ask
        self.push({"type": "local", "ask": {k: a[k] for k in ("id", "name", "text", "label")} if a else None})

    def cmd_localAnswer(self, msg):
        """Continue ({id, go: true}) or Not now. Not now skips this row; the rest of a batch goes on."""
        a = self._local_ask
        if not a or msg.get("id") != a["id"]:
            return
        self._local_ask = None
        self._push_local_ask()
        go = msg.get("go") is True
        log("local action %s: %s" % (a["id"], "continue" if go else "not now"))
        at = a["at"]
        if go:
            try:
                started = self._other_spawn({"id": a["id"], "confirmed": True}, "--other-update", at=at)
            except Exception as exc:         # the run goes on without it
                log("local action:\n" + traceback.format_exc())
                started = False
                self._other_push_done(a["id"], "Not run: Rivet hit an error of its own (%s)." % exc, clear=False, at=at)
        else:
            started = False
            self._other_push_done(a["id"], "Not now: nothing was started.", clear=False,
                                  result="skipped" if at else "cancelled", at=at)
            if at and a["id"] in at[1]["ran"]:
                at[1]["ran"].remove(a["id"])
                at[1]["skipped"].append(a["id"])
        if at and not started:
            self._lane_row_over(*at)

    # ---- the password of another machine (2026-12-27 h) ----
    # Why a GTK box and not the page: the page is a web view that renders text from package lists,
    # advisories and other machines, and everything it sends is a JSON message. The password never
    # enters it: this side reads the GTK entry and writes it to rivet-apply's stdin, nothing else.
    WRONG_TRIES = 2                  # the box is shown again once after a wrong one; each is ONE attempt there

    def _row(self, rid):
        doc = self.load_state() or {}
        return next((i for i in ((doc.get("elsewhere") or {}).get("items") or [])
                     if isinstance(i, dict) and i.get("id") == rid), None)

    @staticmethod
    def _password_need(it):
        """{"names": [...], "only": bool} when Update on this row needs its machine's password."""
        p = it.get("password") if it and it.get("source") == "machine" and it.get("action") in ("update", "restart_update") else None
        return p if isinstance(p, dict) and isinstance(p.get("names"), list) and p["names"] else None

    def _ask(self, rid, spec, done):
        """The box, and the one check of what was typed. done(result, password, why): `ok` with a
        password that is right, else cancel | without | failed (`why` = the sentence for the row)."""
        if self.ask_password is None or self._asking:
            done("failed", None, "Rivet cannot ask for a password right now; nothing was changed.")
            return
        self._asking = True
        tries = [0]

        def end(result, pw=None, why=None):
            self._asking = False
            box[0].close()
            done(result, pw, why)

        def answer(kind, pw=None):
            if kind != "ok":
                end(kind)
                return
            tries[0] += 1
            box[0].busy("Checking the password on %s…" % spec["label"])
            self._check_password(rid, pw, lambda how, why: checked(pw, how, why))

        def checked(pw, how, why):
            if how == "ok":
                end("ok", pw)
            elif how == "wrong" and tries[0] < self.WRONG_TRIES:
                box[0].again(PasswordBox.WRONG)
            else:
                end("failed", None, why)
        box = [self.ask_password(spec, answer)]

    def _apply_argv(self, *args):
        env_cmd = os.environ.get("RIVET_APPLY_CMD")
        return (shlex.split(env_cmd) if env_cmd else [APPLY_BIN]) + list(args)

    @staticmethod
    def _give(proc, password):
        """The password down a child's stdin, then end of file. Not logged, not kept."""
        pipe = proc.get_stdin_pipe()
        try:
            pipe.write_all((password + "\n").encode(), None)
        except GLib.Error as exc:
            log("the child did not take its input: %s" % exc.message)
        try:
            pipe.close(None)
        except GLib.Error:
            pass

    def _check_password(self, rid, password, cb):
        """`rivet-apply --check-password ID --password-stdin` -> cb(ok | wrong | denied | lost | failed, why)."""
        argv = self._apply_argv("--check-password", rid, "--password-stdin")
        log("password check: %s" % " ".join(argv))
        try:
            proc = Gio.Subprocess.new(argv, Gio.SubprocessFlags.STDIN_PIPE | Gio.SubprocessFlags.STDOUT_PIPE
                                      | Gio.SubprocessFlags.STDERR_SILENCE)
        except GLib.Error as exc:
            why = "could not start %s: %s" % (argv[0], exc.message)      # exc is gone when the lambda runs
            GLib.idle_add(lambda: (cb("failed", why), False)[1])
            return
        self._track(proc)

        def ended(p, res):
            how, why = "failed", "The password could not be checked; nothing was changed."
            try:
                _ok, out, _err = p.communicate_utf8_finish(res)
                ev = json.loads((out or "").strip().splitlines()[-1])
                how, why = str((ev.get("other") or {}).get("password") or "failed"), ev.get("summary") or why
            except (GLib.Error, ValueError, IndexError, AttributeError) as exc:
                log("password check: no answer (%s)" % type(exc).__name__)
            finally:
                self._release(p)
            log("password check: %s" % how)
            cb(how, why)
        proc.communicate_utf8_async(password + "\n", None, ended)      # its stdin, then end of file

    def _with_password(self, msg, flag, need=None):
        """One row's own button: ask, check, run. Cancel runs nothing."""
        rid = str(msg.get("id") or "")
        it = self._row(rid) or {}
        if self.busy or self._asking:
            self._other_push_done(rid, self.BUSY_MSG, result="refused", clear=False)
            return False
        label = it.get("machine_label") or "that machine"
        names = (need or {}).get("names") or []
        pkg = str(msg.get("package") or "").partition(":")[2] if flag == "--other-remove" else ""
        what = "Removing %s" % pkg if pkg else it.get("name") or rid
        spec = {"label": label, "names": names, "row": what, "rest": bool(need) and not need.get("only")}

        def done(result, pw, why):
            if result == "ok":
                self._other_spawn(msg, flag, secret=pw)
            elif result == "without":
                self._other_spawn(msg, flag)
            else:
                self._other_push_done(rid, why or "Cancelled; nothing was changed.",
                                      result="cancelled" if result == "cancel" else "failed", clear=False)
        self._ask(rid, spec, done)
        return True

    def cmd_otherPassword(self, msg):
        """The button "... with the password of <label>" on a run that ended asking for it: the same
        run again, exactly as it was started (whatever its flag), now with the password."""
        rid = str(msg.get("id") or "")
        again = self._pw_retry.get(rid)
        if again is None:
            self._other_push_done(rid, "Run it again first; Rivet no longer knows which step asked.", result="refused", clear=False)
            return False
        # a Remove is about its one package, whatever else in the row would ask (2026-12-27 g)
        need = None if again[1] == "--other-remove" else self._password_need(self._row(rid))
        return self._with_password(again[0], again[1], need)

    def cmd_machinePassword(self, msg):
        """Ask for what these rows need, once per machine. Ends with {"type": "password", "ids"}, whatever
        was answered: a skipped machine only leaves out the packages that need it. Update now does this
        by itself since 2026-12-30 (`_run_begin`); the command stays for whoever still sends it."""
        if self._run is not None or self._asking:
            return
        ids = [str(i) for i in (msg.get("ids") or [])[:50]]
        self._pw, self._pw_why = None, {}        # a new run asks anew
        self._ask_many(ids, lambda: self.push({"type": "password", "ids": ids}))

    def _tick_need(self, it):
        """What a ticked row needs its machine's password for; a row that is not tickable never asks."""
        return self._password_need(it) if self.other_tickable(it) else None

    def _ask_many(self, ids, then):
        todo = {}
        for rid in ids:
            it = self._row(rid)
            need = self._tick_need(it)
            if need and it.get("machine") not in (self._pw or {}):
                t = todo.setdefault(it.get("machine"), {"rid": rid, "label": it.get("machine_label") or "that machine", "names": []})
                t["names"] += need["names"]
        if not todo:
            then()
            return
        if self._pw is None:
            self._pw = {}
            GLib.timeout_add_seconds(30, self._pw_tick)
        mid, t = next(iter(todo.items()))

        def done(result, pw, why):
            if self._pw is None:
                self._pw = {}
            self._pw[mid] = pw if result == "ok" else None
            if result == "failed" and why:
                self._pw_why[mid] = why
            try:
                self._ask_many(ids, then)
            except Exception as exc:         # called back from the box: nobody above would say it
                self._run_failed_to_start(exc)
        self._ask(t["rid"], {"label": t["label"], "names": t["names"], "row": "", "rest": False, "batch": True}, done)

    def _pw_tick(self):
        """Nothing that was typed outlives its run: also when the run it was typed for never came."""
        if self._pw is None:
            return False
        if self.busy or self._asking:
            return True
        self._pw = None
        return False

    # Fix it on a failed row (CONTRACT.md, 2026-11-01): one `rivet-apply --other-fix ID`
    # (a bounded claude -p run, see backend/other_fix.py), streamed exactly like an Update.
    def cmd_otherFix(self, msg):
        if not self.claude_path() and not self.demo and not self._fix_by_steps(str(msg.get("id") or "")):
            self._other_push_done(str(msg.get("id") or ""), self.NO_CLAUDE, result="refused", clear=False)
            return False
        if self._run is not None:
            rid = str(msg.get("id") or "")
            self._other_push_done(rid, self.BUSY_MSG, result="refused", clear=False)
            return False
        return self._other_spawn(msg, "--other-fix")

    # 2026-12-27 i: another machine's Homebrew row that Rivet's own steps can fix needs no Claude Code
    def _fix_by_steps(self, rid):
        items = ((self.load_state() or {}).get("elsewhere") or {}).get("items") or []
        return any(isinstance(i, dict) and i.get("id") == rid and self.is_machine(i) and i.get("can_fix") == "steps"
                   for i in items)

    # Restart Home Assistant core (2026-11-01): after an integration install that left
    # `restart_pending` (once per bulk run, at its end), or from the row's Restart button.
    # rivet-apply --ha-restart refuses unless Home Assistant says a restart is pending.
    RESTART_ID = "ha:_restart"

    def cmd_haRestart(self, _msg=None):
        if self._run is not None:
            self._other_push_done(self.RESTART_ID, self.BUSY_MSG, result="refused", clear=False)
            return False
        return self._other_spawn({"id": self.RESTART_ID}, "--ha-restart")

    def _ha_restart_auto(self):
        log("other: an integration waits for a Home Assistant restart; restarting it")
        self._other_spawn({"id": self.RESTART_ID}, "--ha-restart")
        return False

    # Remove on an UNUSED Home Assistant add-on (CONTRACT.md "Remove", 2026-11-01): one
    # `rivet-apply --other-remove ID`, streamed exactly like an Update. rivet-apply checks
    # the row (HA add-on, `unused: true`, a slug) and re-counts its entities live first.
    def cmd_otherRemove(self, msg):
        if self._run is not None:
            rid = str(msg.get("id") or "")
            log("otherRemove %s refused: a bulk update is running" % rid)
            self._other_push_done(rid, self.BUSY_MSG, result="refused", clear=False)
            return False
        # 2026-12-27 g: one package of another machine (`package`: "cask:rar"), after its confirmation
        if str(msg.get("id") or "").startswith("machine:") and not self.PACKAGE_RE.match(str(msg.get("package") or "")):
            log("otherRemove %s refused: no package" % msg.get("id"))
            return False
        return self._other_spawn(msg, "--other-remove")

    # ---- answers about another machine (2026-12-27 s, CONTRACT.md "Routine work without a click") ----
    # Written by rivet-apply (machines.json, machines-kept.json), which also puts them into state.json;
    # then the page gets the fresh state. Nothing is sent to the machine, so a running update is no reason to wait.
    MACHINE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9:-]{0,79}\Z")

    def cmd_machineRoutine(self, msg):
        """{id: machine id, on: bool}: may Rivet do the routine things there by itself."""
        if not isinstance(msg.get("on"), bool):
            log("machineRoutine refused: on=%r" % (msg.get("on"),))
            return False
        return self._machine_answer(msg, ["--machine-routine", str(msg.get("id") or ""), "--on" if msg["on"] else "--off"])

    def cmd_machineKeep(self, msg):
        """{id: machine id, package: "cask:rar"}: never ask to remove it again."""
        if not self.PACKAGE_RE.match(str(msg.get("package") or "")):
            log("machineKeep refused: no package")
            return False
        return self._machine_answer(msg, ["--machine-keep", str(msg.get("id") or ""), "--package", str(msg["package"])])

    # leftovers.NA_RE: "evince-libs.x86_64"
    LEFTOVER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,199}\.[a-z0-9_]{2,12}\Z")

    def cmd_leftoverKeep(self, msg):
        """{id: "evince-libs.x86_64", on: bool}: never offer to remove this package of this PC (on: false: offer it again)."""
        return self._leftover_answer(msg, "--leftover-keep")

    def cmd_leftoverProgram(self, msg):
        """{id: "mercurial.x86_64", on: bool}: this program no package needs may go with the leftovers (on: false: leave it)."""
        return self._leftover_answer(msg, "--leftover-program")

    def _leftover_answer(self, msg, arg):
        if not isinstance(msg.get("on"), bool) or not self.LEFTOVER_RE.match(str(msg.get("id") or "")):
            log("%s refused: on=%r" % (msg.get("cmd"), msg.get("on")))
            return False
        return self._save_answer([arg, str(msg["id"])] + ([] if msg["on"] else ["--off"]))

    def _machine_answer(self, msg, args):
        if not self.MACHINE_ID_RE.match(str(msg.get("id") or "")):
            log("%s refused: an odd id" % args[0])
            return False
        return self._save_answer(args)

    def _save_answer(self, args):
        """One short rivet-apply that writes an answer down and puts it into state.json; then the page gets the state."""
        env_cmd = os.environ.get("RIVET_APPLY_CMD")
        if not env_cmd and (self.demo or not os.path.exists(APPLY_BIN)):
            self.push_error("Demo: nothing was saved." if self.demo else "rivet-apply is not installed yet (%s)." % APPLY_BIN)
            return False
        argv = (shlex.split(env_cmd) if env_cmd else [APPLY_BIN]) + args
        log("machine answer: %s" % " ".join(argv))
        try:
            proc = Gio.Subprocess.new(argv, Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE)
        except GLib.Error as exc:
            self.push_error("could not start %s: %s" % (argv[0], exc.message))
            return False
        self._track(proc)
        self._answers += 1

        def ended(p, res):
            why = "Rivet could not save that answer."
            try:
                _ok, out, _err = p.communicate_utf8_finish(res)
                ev = json.loads((out or "").strip().splitlines()[-1])
                why = None if ev.get("status") == "ok" else ev.get("summary") or why
            except (GLib.Error, ValueError, IndexError, AttributeError) as exc:
                log("machine answer: no result (%s)" % type(exc).__name__)
            finally:
                self._answers -= 1
                self._release(p)
            if why:
                self.push_error(why)
            if self.applying or self.doctor_active:
                self._state_pending = True         # as for any change on disk: never over a progress screen
            else:
                self.push_state()
        proc.communicate_utf8_async(None, None, ended)
        return True

    PACKAGE_RE = re.compile(r"^(cask|formula):[A-Za-z0-9][A-Za-z0-9._+@/:-]{0,127}\Z")

    def _other_spawn(self, msg, flag, secret=None, at=None):
        """One rivet-apply for one row. `at` = (run, lane) when it is part of a run (2026-12-30): others may
        be going then, and the run, not `applying`, says that something is."""
        rid = str(msg.get("id") or "")
        if not rid or len(rid) > 300:
            return False
        if not at and self.busy:
            log("%s %s refused: busy" % (flag, rid))
            self._other_push_done(rid, self.BUSY_MSG, result="refused", clear=False)
            return False
        env_cmd = os.environ.get("RIVET_APPLY_CMD")
        if env_cmd:
            argv = shlex.split(env_cmd) + [flag, rid]
        elif self.demo or not os.path.exists(APPLY_BIN):
            if self.demo:
                if flag in ("--other-fix", "--ha-restart"):
                    self._fake_other_misc(rid, flag, at)
                else:
                    self._fake_other(rid, remove=flag == "--other-remove", at=at)
                return True
            if at:
                self._other_push_done(rid, "rivet-apply is not installed yet (%s)." % APPLY_BIN, clear=False, at=at)
            else:
                self.push_error("rivet-apply is not installed yet (%s)." % APPLY_BIN)
            return False
        else:
            argv = [APPLY_BIN, flag, rid]
        if flag == "--other-update" and msg.get("confirmed") is True:
            # 2026-11-10: HA core installs only with this (the row's confirmation, or ticked for
            # Update now); rivet-apply refuses core without it. Harmless for any other row.
            argv.append("--confirmed")
        if flag == "--other-remove" and rid.startswith("machine:"):
            argv += ["--package", str(msg.get("package"))] + (["--confirmed"] if msg.get("confirmed") is True else [])
        if secret is not None:
            argv.append("--password-stdin")
        log("other %s: %s" % ({"--other-remove": "remove", "--other-fix": "fix", "--ha-restart": "restart"}
                              .get(flag, "update"), " ".join(argv)))
        try:
            launcher = Gio.SubprocessLauncher.new(
                Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_MERGE
                | (Gio.SubprocessFlags.STDIN_PIPE if secret is not None else Gio.SubprocessFlags.NONE))
            if at and len(at[0]["lanes"]) > 1 and at[1]["kind"] in ("machine", "ha"):
                # its own log file: apply.log is read as one run after another (common.apply_log_name)
                launcher.setenv("RIVET_LANE", re.sub(r"[^a-z0-9-]", "-", at[1]["id"].lower())[:80], True)
            proc = launcher.spawnv(argv)
        except GLib.Error as exc:
            self._other_push_done(rid, "could not start %s: %s" % (argv[0], exc.message), clear=False, at=at)
            return False
        # From here on it RUNS (2026-12-30 c): whatever trips now must not reach the caller, who would call the row
        # failed and start the next one beside it. The process is followed to its end, that end is the row's.
        ctx = {"proc": proc, "buf": b"", "done": False, "id": rid, "last": None, "restart": False, "at": at, "again": (dict(msg), flag)}
        if at:
            at[1]["proc"] = proc
        else:
            self.applying = True
            self._other = ctx
        try:
            self._track(proc)
            self._pw_retry.pop(rid, None)
            if secret is not None:
                self._give(proc, secret)
        except Exception:
            log("%s has started, then:\n%s" % (rid, traceback.format_exc()))
            if secret is not None:           # without its end of file it would wait for the password forever
                try:
                    proc.get_stdin_pipe().close(None)
                except GLib.Error:
                    pass
        self._other_read(proc.get_stdout_pipe(), ctx)
        return True

    # "Update the safe ones (N)" (CONTRACT.md, 2026-10-31 c): the same otherUpdate path once per
    # id, the next only after the previous rivet-apply has exited. Every id must be in the
    # safe set as state.json has it NOW; anything else is refused and skipped, never run.
    # 2026-11-01: Home Assistant add-ons and integrations join at any non-major bump; a major still asks in its own row.
    # 2026-12-27 b: a row of another machine is never in it, whatever else it says.
    @staticmethod
    def other_safe(it):
        return bool(it) and (it.get("source") != "machine"
                             and it.get("status") == "ok" and it.get("action") in ("update", "ha_install")
                             and not it.get("confirm") and it.get("severity") != "major"
                             and not it.get("warning") and not it.get("pulled")
                             and it.get("kind") not in ("core", "os", "supervisor", "firmware")
                             and (it.get("severity") == "patch" or it.get("source") == "podman"
                                  or (it.get("source") == "ha" and it.get("kind") in ("addon", "integration"))))

    # Rows ticked for "Update now" (2026-11-10, `ticked: true`): the same queue, but an id only has
    # to be updatable from its own row (the per-row Update / Install in HA), not safe: ticking it
    # was the confirmation. Open / Copy rows still never run.
    # 2026-12-29: HA OS / supervisor / firmware too, where Home Assistant can install them (their
    # action says so); they run at the end of Home Assistant's lane, see HA_LAST.
    # HA core (2026-11-10, later the same day) is tickable: it runs LAST, after the add-ons and
    # integrations and their one Home Assistant restart, with --confirmed.
    # 2026-12-29: a row of another machine with Update is tickable (again): one ssh run at a time per
    # machine, beside everything else (2026-12-30, LANES.plan). The tick is the consent, so the batch passes --confirmed
    # for a row that asks when its own button is pressed (`confirm`). A setting (turn_on), macOS itself
    # (restart_update) and a row that only removes things ("Clean up") are not.
    other_tickable = staticmethod(LANES.tickable)
    ha_last = staticmethod(LANES.ha_last)
    is_core = staticmethod(LANES.is_core)
    is_machine = staticmethod(LANES.is_machine)
    HA_LAST = LANES.HA_LAST              # what Home Assistant's lane runs at its end, in this order

    TICK_WAIT_MS = 30000

    RUN_ROWS = 50                        # Other-software rows in one run; more wait for the next one, and the page says so

    @staticmethod
    def _row_ids(ids):
        out = []
        for rid in (ids if isinstance(ids, list) else [])[:1000]:
            rid = str(rid or "")
            if rid and len(rid) <= 300 and rid not in out:
                out.append(rid)
        return out

    def cmd_otherUpdateMany(self, msg, waited=0):
        ids, ticked = self._row_ids(msg.get("ids")), msg.get("ticked") is True
        if not ids:
            if ticked and msg.get("ids"):        # a click on Update now always gets an answer
                self.push_error("Nothing was started: Rivet does not know the ticked rows. Check for updates, then try again.")
            return
        if ticked and self.busy and self._run is None and self._other is None and waited < self.TICK_WAIT_MS:
            # something else is just ending (a doctor, a held trial): wait for it, bounded, instead of refusing
            def later():
                try:
                    self.cmd_otherUpdateMany(msg, waited + 200)
                except Exception as exc:         # handle() is not above us any more
                    log("otherUpdateMany:\n" + traceback.format_exc())
                    self.push_error("The updates could not start: %s." % exc)
                return False
            GLib.timeout_add(200, later)
            return
        if self.busy:
            log("otherUpdateMany refused: busy")
            for rid in ids:
                self._other_push_done(rid, self.BUSY_MSG, result="refused", clear=False)
            self._push_batch({"ids": ids, "ran": [], "refused": ids, "ticked": ticked, "stopped": False})
            return
        self._run_begin([], ids, ticked)

    # ---- the run (2026-12-30, CONTRACT.md "Side by side") ----
    # "Update now" and "Update the safe ones" are one run each. Its plan, what has run, what comes after
    # and whether a restart is offered live HERE: a page that froze, crashed, was closed or is loaded
    # again can neither drop nor repeat a row. backend/lanes.py says which row runs where; every lane is
    # one rivet-apply after another, and lanes do not wait for each other, except the owner's own
    # scripts, which start when all others are over. The page gets {"type": "run"} on every change of
    # the plan, and the whole story again (`replay`) when it loads or asks (runState).
    def _run_begin(self, items, ids, ticked):
        self._run_seq += 1
        ids, later = ids[:self.RUN_ROWS], ids[self.RUN_ROWS:]
        if later:
            log("%d rows are more than one run takes; they stay ticked" % len(later))
        run = {"id": self._run_seq, "phase": "asking", "ticked": ticked, "items": items, "ids": ids, "later": later,
               "stop": False, "refresh": False, "lanes": [], "rows": {}, "events": {}, "restart": None,
               "system": {"steps": {}, "log": [], "done": None}, "started_at": datetime.now().astimezone().isoformat(timespec="seconds")}
        self._run, self._last_run = run, None
        # everything that needs the person comes first: each machine's password, one box after the other
        try:
            self._ask_many(ids if ticked else [], lambda: self._run_start(run))
        except Exception as exc:
            self._run_failed_to_start(exc)
        if self._run is run and run["phase"] == "asking":
            self._push_run()

    def _rows(self):
        doc = self.load_state() or {}
        return {i.get("id"): i for i in ((doc.get("elsewhere") or {}).get("items") or []) if isinstance(i, dict)}

    def _run_start(self, run):
        """Everything up to the first process: a failure in here ends the run, whatever it is (2026-12-30 b:
        a full /tmp left it "running" with nothing in it, and the typed password in memory)."""
        self._sys_proc = None
        try:
            if not self._run_plan(run):
                return                      # _system_spawn has said why, and dropped it
        except Exception as exc:
            if self._sys_proc is None:
                self._run_failed_to_start(exc)
                return
            log("run start:\n" + traceback.format_exc())      # rivet-apply is running: its end is the run's
        self._notify_busy()
        self._push_run()
        for lane in run["lanes"]:
            for rid in lane["refused"]:
                self._other_push_done(rid, ("Not run: %s cannot be updated from Rivet now (or is gone)." if run["ticked"] else
                                            "Not part of a bulk update: %s needs its own click (or is gone).")
                                      % ((run["rows"].get(rid) or {}).get("name") or rid), result="refused", clear=False, at=(run, lane))
        for lane in run["lanes"]:
            if lane["kind"] != "local" and not lane["now"] and not lane["waits"]:
                self._lane_next(run, lane)
        self._run_check(run)

    def _run_failed_to_start(self, exc):
        log("the run could not start:\n" + traceback.format_exc())
        self._asking = False
        self._run_drop("The updates could not start: %s. Nothing was changed." % (
            getattr(exc, "strerror", None) or getattr(exc, "message", None) or str(exc) or type(exc).__name__).rstrip("."))

    def _run_plan(self, run):
        rows = self._rows()
        run["rows"] = {rid: rows.get(rid) for rid in run["ids"]}
        run["lanes"] = LANES.plan(rows, run["ids"], system=bool(run["items"]), one=not run["ticked"],
                                  packages=LANES.package_names(run["items"], (self.load_state() or {}).get("groups")), allowed=self.other_tickable if run["ticked"] else self.other_safe)
        for lane in run["lanes"]:
            lane.update(now=None, proc=None, over=False, ran=[], skipped=[], held=[], restart=False, restarted=False, ha_down=None)
        run["phase"] = "running"
        if run["items"]:
            pc = run["lanes"][0]
            pc["queue"].remove(LANES.SYSTEM)
            pc["now"] = LANES.SYSTEM
            if not self._system_spawn(run["items"]):
                return False
        if run["ids"]:
            log("other update many%s: %d to run, %d refused" % (
                " (ticked)" if run["ticked"] else "", sum(len(x["queue"]) for x in run["lanes"]), sum(len(x["refused"]) for x in run["lanes"])))
            log("run %d: %s" % (run["id"], " | ".join("%s%s: %s" % (x["id"], " (after the system update)" if x["waits"] else "", ", ".join(
                (["the system update"] if x["now"] else []) + x["queue"]) or "nothing") for x in run["lanes"])))
        return True

    def _run_drop(self, why):
        """The system update could not even be started: nothing ran, so there is no run and the ticks stay."""
        run, self._run = self._run, None
        self._pw, self._pw_why = None, {}
        self.push({"type": "run", "run": None})
        self.push_error(why)
        self._notify_busy()
        if run and run["refresh"]:
            GLib.idle_add(lambda: (self.cmd_refresh({}), False)[1])

    def cmd_otherStop(self, _msg):
        run = self._run
        if run is None or run["phase"] != "running" or run["stop"]:
            return
        log("other update many: stop after the current row (%d dropped)" % sum(len(x["queue"]) for x in run["lanes"]))
        run["stop"] = True
        self._push_run()
        if self._local_ask:                 # it waits for an answer, nothing runs: stopping is "not now"
            self.cmd_localAnswer({"id": self._local_ask["id"]})

    def _push_batch(self, b):
        self.push({"type": "other", "event": {"ts": None, "step": "batch", "status": "done", "pct": 100,
                                              "msg": None, "log": None, "batch": b}})

    def _lane_next(self, run, lane):
        """Start what is next in this lane. A bug on the way ends that row, not the run (2026-12-30 b): it
        mostly runs from an idle callback, where an exception is printed and the lane would never end."""
        try:
            return self._lane_step(run, lane)
        except Exception as exc:
            log("run %d, %s:\n%s" % (run["id"], lane["id"], traceback.format_exc()))
            if self._run is not run or lane["over"] or lane["proc"]:
                return False                 # a row of this lane is running: its end goes on with the lane (_other_exit)
            rid, lane["at"], lane["now"] = lane.get("at"), None, None
            if self._local_ask and (self._local_ask["at"] or (None, None))[1] is lane:
                self._local_ask = None
            if rid is None:                  # not about one row: nothing more here can be trusted to start
                left, lane["queue"] = lane["queue"], []
                log("run %d, %s: giving up on %s" % (run["id"], lane["id"], ", ".join(left) or "nothing"))
            else:
                left = [rid]
            for x in left:
                if x not in lane["ran"]:
                    lane["ran"].append(x)
                try:
                    self._other_push_done(x, "Not updated: Rivet hit an error of its own (%s). Try it again on its own row."
                                          % (str(exc) or type(exc).__name__), clear=False, at=(run, lane))
                except Exception:
                    log("telling the page:\n" + traceback.format_exc())
            if rid is None:
                self._lane_over(run, lane)
            else:
                GLib.idle_add(self._lane_next, run, lane)
            return False

    def _lane_step(self, run, lane):
        """With nothing left the lane is over."""
        if self._run is not run or lane["over"] or lane["now"]:
            return False
        lane["at"] = None
        queue, at = lane["queue"], (run, lane)
        while True:
            ends = run["stop"] or not queue
            if (ends or self.ha_last(run["rows"].get(queue[0]))) and lane["restart"] and not lane["restarted"] and not lane["ha_down"]:
                # an integration from this run waits for a restart: ONE restart for the whole run
                lane["restarted"] = True
                log("other update many: restarting Home Assistant once for the integrations")
                lane["now"] = self.RESTART_ID
                if self._other_spawn({"id": self.RESTART_ID}, "--ha-restart", at=at):
                    self._push_run()
                    return False
                lane["now"] = None
            if ends:
                self._lane_over(run, lane)
                return False
            rid = lane["at"] = queue.pop(0)
            if lane["ha_down"] and rid.startswith("ha:"):
                # CONTRACT "Update the safe ones" (2026-11-01 abuse pass): a failed row does not stop
                # the rest, EXCEPT that once Home Assistant could not be reached its remaining rows are
                # skipped (each would only wait for the same dead host).
                lane["skipped"].append(rid)
                self._other_push_done(rid, "Skipped: Home Assistant could not be reached a moment ago, so nothing "
                                      "was sent. Check again when it is back.", result="skipped", clear=False, at=at)
                continue
            it, planned = self._row(rid), run["rows"].get(rid)
            need, secret = self._password_need(it), None
            if need:
                secret = (self._pw or {}).get(it.get("machine"))
                if secret is None and need.get("only"):
                    lane["skipped"].append(rid)
                    self._other_push_done(rid, self._pw_why.get(it.get("machine")) or "Skipped: it needs the password of %s."
                                          % (it.get("machine_label") or "that machine"), result="skipped", clear=False, at=at)
                    continue
            lane["ran"].append(rid)
            lane["now"] = rid
            if self.is_local(planned):
                started = self._local_start(rid, at)
            else:
                # the tick was the consent (2026-12-29): what asks when its own button is pressed gets --confirmed
                asks = self.is_core(planned) or (self.is_machine(planned) and planned.get("confirm") is True)
                started = self._other_spawn({"id": rid, "confirmed": run["ticked"] and asks}, "--other-update", secret=secret, at=at)
            if started:
                lane["at"] = None
                self._push_run()
                return False
            lane["now"] = None              # it never started: its done is already pushed, go on

    def _lane_row_over(self, run, lane):
        lane["proc"] = None
        if self._run is run:
            lane["now"] = None
            GLib.idle_add(self._lane_next, run, lane)

    def _system_over(self):
        """rivet-apply --plan has exited. This PC's other rows follow, unless it failed: then they are
        held (not run, still ticked), like the owner's scripts; the other machines go on."""
        run = self._run
        pc = next((x for x in run["lanes"] if x["now"] == LANES.SYSTEM), None) if run else None
        if pc is None:
            return
        pc["now"] = None
        if ((run["system"]["done"] or {}).get("status") or "fail") == "fail":
            for lane in run["lanes"]:
                if lane is pc or lane["kind"] == "local":
                    lane["held"], lane["queue"] = lane["queue"], []
        # a day the system update had to be over first (LANES.SHAKES): now they start, failed or not
        after = [lane for lane in run["lanes"] if lane["waits"]]
        for lane in after:
            lane["waits"] = None
        for lane in [pc] + after:
            self._lane_next(run, lane)

    def _lane_over(self, run, lane):
        lane["over"] = True
        if self._pw and lane["kind"] == "machine":
            self._pw.pop(lane["id"][2:], None)      # that machine is done: what was typed for it goes now, not at the run's end
        if len(run["lanes"]) > 1:
            log("run %d: %s is done" % (run["id"], lane["id"]))
        self._push_run()
        self._run_check(run)

    def _run_check(self, run):
        """Everything else over: the owner's own scripts, one at a time; then the run itself is over."""
        if self._run is not run or not all(x["over"] for x in run["lanes"] if x["kind"] != "local"):
            return
        local = next((x for x in run["lanes"] if x["kind"] == "local" and not x["over"]), None)
        if local is None:
            self._run_end(run)
        else:
            self._lane_next(run, local)

    def _run_end(self, run):
        run["phase"] = "over"
        run["restart"] = self._restart_offer(run)
        self._run, self._last_run = None, run
        self._pw, self._pw_why = None, {}   # the run they were typed for is over
        self._push_run()
        try:
            self._run_told(run)
        except Exception:                    # the run is over, whatever happens to the news of it
            log("run end:\n" + traceback.format_exc())
        self._notify_busy()

    def _run_told(self, run):
        if run["ids"]:
            def every(key):
                return [rid for x in run["lanes"] for rid in x[key]]
            self._push_batch({"ids": run["ids"], "later": run["later"], "ran": every("ran"), "refused": every("refused"), "skipped": every("skipped"),
                              "held": every("held"), "ticked": run["ticked"], "stopped": bool(run["stop"] and every("queue")),
                              "lanes": [self._lane_view(run, x) for x in run["lanes"]]})
        self._flush_pending_state()
        if run["refresh"]:
            # a check asked for while the ticked rows ran (the one after Update now) runs now
            GLib.idle_add(lambda: (self.cmd_refresh({}), False)[1])

    # ---- what the page is told about it
    def _lane_view(self, run, x):
        return {"id": x["id"], "kind": x["kind"], "label": x["label"], "ids": x["ids"], "now": x["now"], "over": x["over"], "waits": x["waits"],
                "ran": x["ran"], "refused": x["refused"], "skipped": x["skipped"], "held": x["held"],
                "left": x["queue"] if x["over"] else [],
                "done": [rid for rid in x["ids"] if (run["events"].get(rid) or {}).get("done")]}

    def _push_run(self, replay=False):
        try:
            self._tell_run(replay)
        except Exception:                    # telling the page never stops the run
            log("run message:\n" + traceback.format_exc())

    def _tell_run(self, replay):
        run = self._run or self._last_run
        if run is None:
            self.push({"type": "run", "run": None})
            return
        view = {k: run[k] for k in ("id", "phase", "ticked", "items", "ids", "later", "stop", "restart", "started_at")}
        view["lanes"] = [self._lane_view(run, x) for x in run["lanes"]]
        msg = {"type": "run", "run": view}
        if replay:
            sy = run["system"]
            other = []
            for rid, e in run["events"].items():
                if e["msg"] or e["pct"] is not None:
                    other.append({"step": "other", "status": "progress", "msg": e["msg"], "pct": e["pct"], "log": None, "other_id": rid})
                other += [{"step": "other", "status": "progress", "msg": None, "pct": None, "log": line, "other_id": rid} for line in e["lines"]]
                if e["done"]:
                    other.append(e["done"])
            msg["replay"] = {"system": list(sy["steps"].values()) + ([sy["done"]] if sy["done"] else []),
                             "log": sy["log"], "other": other, "rows": [i for i in run["rows"].values() if i]}
        self.push(msg)

    def cmd_runState(self, _msg=None):
        """The page asks where the run is: all of it, as if it had been there from the start."""
        self._push_run(replay=True)

    def cmd_runSeen(self, msg):
        """The result was seen (the page left it): a page loaded later starts on the list."""
        if self._last_run and msg.get("id") == self._last_run["id"]:
            self._last_run = None

    def _push_progress(self, ev):
        """One event of the system update: to the page, and into the run for a page that comes later."""
        run = self._run
        if run is not None:
            ev.setdefault("lane", LANES.PC)
            sy = run["system"]
            if ev.get("log"):
                sy["log"] = (sy["log"] + [str(ev["log"])])[-200:]
            if ev.get("step") == "done":
                sy["done"] = ev
            elif ev.get("step"):
                was = sy["steps"].setdefault(ev["step"], {"step": ev["step"], "msg": None, "pct": None, "log": None})
                was.update({k: ev[k] for k in ("status", "msg", "pct", "warning") if ev.get(k) is not None})
        self.push({"type": "progress", "event": ev})
        if run is not None and ev.get("step") == "done" and not run["ids"]:
            self._run_end(run)              # nothing else in it: the verdict is the end, whatever the process still does

    def _push_other(self, ev, at=None):
        """One event of a row, likewise."""
        if at:
            run, lane = at
            ev["lane"] = lane["id"]
            e = run["events"].setdefault(ev.get("other_id"), {"msg": None, "pct": None, "lines": [], "done": None})
            if ev.get("step") == "done":
                e["done"] = ev
                item = (ev.get("other") or {}).get("item") if isinstance(ev.get("other"), dict) else None
                if item and ev.get("other_id") in run["rows"]:
                    run["rows"][ev["other_id"]] = item
            else:
                e["msg"], e["pct"] = ev.get("msg") or e["msg"], ev["pct"] if ev.get("pct") is not None else e["pct"]
                line = ev.get("log") or (ev.get("msg") if ev.get("status") in ("ok", "fail") else None)
                if line:
                    e["lines"] = (e["lines"] + [str(line)])[-40:]
        self.push({"type": "other", "event": ev})

    def _other_read(self, stream, ctx):
        stream.read_bytes_async(self.CHUNK, self.READ_PRIORITY, None, self._other_chunk, ctx)

    def _other_chunk(self, stream, res, ctx):
        # Same rules as _on_chunk: a zero-length read is EOF and only EOF, nothing may escape.
        try:
            data = stream.read_bytes_finish(res).get_data() or b""
        except GLib.Error as exc:
            log("other stream error: %s" % exc.message)
            data = b""
        except Exception:
            log("other reader:\n" + traceback.format_exc())
            data = b""
        if not data:
            try:
                if ctx["buf"].strip():
                    self._other_line(ctx["buf"], ctx)
            except Exception:
                log("other last line:\n" + traceback.format_exc())
            ctx["buf"] = b""
            ctx["proc"].wait_async(None, self._other_exit, ctx)
            return
        ctx["buf"] += data
        try:
            while b"\n" in ctx["buf"]:
                line, ctx["buf"] = ctx["buf"].split(b"\n", 1)
                self._other_line(line, ctx)
        except Exception:
            log("other line:\n" + traceback.format_exc())
        self._other_read(stream, ctx)

    def _other_line(self, raw, ctx):
        line = raw.decode("utf-8", "replace").strip()
        if not line or ctx["done"]:
            return
        try:
            ev = json.loads(line)
        except ValueError:
            ev = None
        if not isinstance(ev, dict):
            ev = {"ts": None, "step": "other", "status": "progress", "pct": None, "msg": None, "log": line}
        if ev.get("step") == "done":
            ctx["done"] = True
            ev.setdefault("other", {"id": ctx["id"], "result": "failed", "item": None})
            if isinstance(ev.get("other"), dict) and ev["other"].get("restart_pending") and ev.get("status") == "ok":
                ctx["restart"] = True
            if self._wants_password(ev):
                self._pw_retry[ctx["id"]] = ctx["again"]
            if isinstance(ev.get("other"), dict) and ev["other"].get("unreachable"):
                ctx["ha_down"] = str(ev.get("cause") or "unreachable")[:160]
        elif ev.get("msg") or ev.get("log"):
            ctx["last"] = ev.get("msg") or ev.get("log")
        ev.setdefault("other_id", ctx["id"])
        self._push_other(ev, ctx["at"])

    @staticmethod
    def _wants_password(ev):
        """A machine run that stopped on that machine's password says `needs_password: true` in its done
        event (at the top, in `other`, or in the row's last_run: any of the three counts)."""
        o = ev.get("other") if isinstance(ev.get("other"), dict) else {}
        item = o.get("item") if isinstance(o.get("item"), dict) else {}
        return True in (ev.get("needs_password"), o.get("needs_password"), (item.get("last_run") or {}).get("needs_password"))

    def _other_exit(self, proc, res, ctx):
        try:
            try:
                proc.wait_finish(res)
            except GLib.Error as exc:
                log("other wait: %s" % exc.message)
            rc, how = self._exit_info(proc)
            if not ctx["done"]:
                ctx["done"] = True
                self._other_push_done(ctx["id"], "rivet-apply %s before reporting a result.%s" % (
                    how, (" Last message: %s" % str(ctx["last"])[:200]) if ctx["last"] else ""),
                    clear=False, at=ctx["at"])
        except Exception:
            log("other exit:\n" + traceback.format_exc())
        finally:
            self._release(proc)
            if ctx["at"]:
                run, lane = ctx["at"]
                lane["restart"] = lane["restart"] or bool(ctx.get("restart"))
                lane["ha_down"] = ctx.get("ha_down") or lane["ha_down"]
                self._lane_row_over(run, lane)
            else:
                if self._other is ctx:
                    self._other = None
                self.applying = False
                self._flush_pending_state()
                if ctx.get("restart"):
                    GLib.idle_add(self._ha_restart_auto)

    def _other_push_done(self, rid, summary, result="failed", clear=True, at=None):
        if clear and not at:
            self.applying = False
        self._push_other({
            "ts": None, "step": "done", "status": "fail", "pct": 100, "msg": summary, "log": None,
            "summary": summary, "cause": summary, "synthetic": True, "other_id": rid,
            "other": {"id": rid, "result": result, "item": None}}, at)

    def _fake_other(self, rid, remove=False, at=None):
        """--demo: a canned run for the row, so the screens can be seen; nothing changes."""
        doc = self.load_state() or {}
        it = next((i for i in ((doc.get("elsewhere") or {}).get("items") or []) if i.get("id") == rid), {})
        name, to = it.get("name") or rid, it.get("latest") or "?"
        ha = it.get("source") == "ha"
        if remove and it.get("source") == "machine":        # 2026-12-27 g: the row stays, nothing is played
            self._other_push_done(rid, "Demo: nothing was removed.", result="refused", clear=False)
            return
        if remove:
            self.applying = True

            def fin():
                self.applying = False
                self.push({"type": "other", "event": {
                    "ts": None, "step": "done", "status": "ok", "pct": 100, "other_id": rid,
                    "summary": "%s was uninstalled from Home Assistant. (demo: nothing was changed)" % name,
                    "other": {"id": rid, "result": "removed", "item": None, "removed": True}}})
                return False
            self.push({"type": "other", "event": {"ts": None, "step": "other", "status": "start", "pct": 0,
                                                  "msg": "Uninstalling %s… (demo)" % name, "other_id": rid,
                                                  "log": "supervisor/api POST /addons/%s/uninstall" % it.get("addon_slug")}})
            GLib.timeout_add(1200, fin)
            return
        cmd = ("POST /api/services/update/install {\"entity_id\": \"%s\"}" % it.get("entity_id")) if ha \
            else "$ " + str(it.get("command") or "")
        seq = [("start", 0, "Updating %s…" % name, cmd),
               ("progress", 40, "Installing %s… 40%%" % name if ha else "fetching %s@%s" % (name, to), None),
               ("progress", None, "changed 1 package in 2s (demo, nothing ran)", "changed 1 package in 2s (demo, nothing ran)"),
               ("ok", 100, "%s is now %s. (demo)" % (name, to), None)]
        if ha and it.get("kind") == "core":      # 2026-11-10: what a core install looks like
            seq = [("start", 0, "Checking Home Assistant's configuration first… (demo)", "POST /api/config/core/check_config"),
                   ("progress", 10, "Configuration is valid. Home Assistant takes a backup first, then installs %s… (demo)" % to, None),
                   ("progress", 12, "Asking Home Assistant to install %s… (demo)" % to, cmd),
                   ("progress", 40, "Home Assistant is restarting, this is expected. Rivet waits for it (up to 30 min)… (demo)", None),
                   ("progress", 70, "Home Assistant answers again and is starting (starting)… (demo)", None),
                   ("ok", 100, "Home Assistant is now %s and running. (demo)" % to, None)]
        self.applying = not at

        def step(i):
            if i < len(seq):
                status, pct, m, lg = seq[i]
                self._push_other({"ts": None, "step": "other", "status": status,
                                  "pct": pct, "msg": m, "log": lg, "other_id": rid}, at)
                GLib.timeout_add(500, step, i + 1)
            else:
                row = dict(it, status="updated", installed=to, action=None, confirm=False)
                self._push_other({
                    "ts": None, "step": "done", "status": "ok", "pct": 100, "other_id": rid,
                    "summary": "%s is now %s. (demo: nothing was changed)" % (name, to),
                    "other": {"id": rid, "result": "installed" if ha else "updated", "item": row}}, at)
                self._fake_over(at)
            return False

        GLib.timeout_add(200, step, 0)

    def _fake_over(self, at):
        """A canned run ended: the next row of its lane, or nothing runs any more."""
        if at:
            self._lane_row_over(*at)
        else:
            self.applying = False

    def _fake_other_misc(self, rid, flag, at=None):
        """--demo for Fix it and the HA restart: canned events, nothing runs."""
        fix = flag == "--other-fix"
        seq = ([("start", 0, "Gathering what happened… (demo)", None),
                ("progress", 30, "Asking Claude (opus) to look into it… (demo)", "$ claude -p --model opus (Fix it tools only)"),
                ("progress", None, "Checking: state", "$ rivet-apply --fix-tool state %s" % rid)] if fix else
               [("start", 0, "Checking Home Assistant's configuration before restarting… (demo)", None),
                ("progress", 40, "Home Assistant is restarting… (demo)", None)])
        self.applying = not at

        def step(i):
            if i < len(seq):
                status, pct, m, lg = seq[i]
                self._push_other({"ts": None, "step": "fix" if fix else "other", "status": status,
                                  "pct": pct, "msg": m, "log": lg, "other_id": rid}, at)
                GLib.timeout_add(500, step, i + 1)
                return False
            summary = ("Fixed: Home Assistant needed a restart to load it (demo: nothing was changed)." if fix
                       else "Restarted Home Assistant. (demo: nothing was changed)")
            self._push_other({
                "ts": None, "step": "done", "status": "ok", "pct": 100, "other_id": rid, "summary": summary,
                "other": {"id": rid, "result": "fixed" if fix else "restarted", "item": None, "items": []}}, at)
            self._fake_over(at)
            return False

        GLib.timeout_add(200, step, 0)

    def cmd_copyText(self, msg):
        """Other software's Copy button (2026-10-31): one line of text onto the GTK clipboard."""
        text = str(msg.get("text") or "").replace("\r", " ").replace("\n", " ").strip()[:500]
        if not text:
            return
        try:
            from gi.repository import Gdk  # noqa: PLC0415 - only needed here
            clip = Gdk.Display.get_default().get_clipboard()
            try:
                clip.set(text)
            except TypeError:
                clip.set_content(Gdk.ContentProvider.new_for_value(text))
        except Exception as exc:  # noqa: BLE001
            self.push_error("could not copy: %s" % exc)

    def cmd_setSetting(self, msg):
        key, value = msg.get("key"), msg.get("value")
        if key not in DEFAULT_SETTINGS:
            log("ignoring unknown setting %r" % key)
            return
        if key == "look" and not (isinstance(value, str) and re.fullmatch(r"[a-z0-9-]{1,32}", value)):
            log("refusing look=%r" % value)
            return
        if key in ("show_containers", "ai_triage") and not isinstance(value, bool):
            log("refusing %s=%r" % (key, value))
            return
        if key == "type_size" and value not in TYPE_ZOOM:
            log("refusing type_size=%r" % value)
            return
        if key == "check_interval_min":
            try:
                value = int(value)
            except (TypeError, ValueError):
                value = 0
            if value <= 0:
                log("refusing check_interval_min=%r" % msg.get("value"))
                self.push_error("The check interval must be at least 1 minute.")
                self.push_settings()           # put the saved value back on screen
                return
        self.settings[key] = value
        self.save_settings()
        if key == "check_interval_min":
            self.write_timer_dropin(value)
        self.push_settings()
        if key in ("show_containers", "ai_triage") and value and not self.busy:
            self.cmd_refresh({})           # both only take effect on a check: check now

    # ------------------------------------------------------------ systemd
    def write_timer_dropin(self, minutes):
        """Contract: the app applies the interval by rewriting a timer drop-in."""
        try:
            minutes = int(minutes)
        except (TypeError, ValueError):
            return False
        if minutes <= 0:
            log("refusing a timer interval of %s min" % minutes)
            return False
        unit_dir = os.path.expanduser("~/.config/systemd/user/rivet-collect.timer.d")
        try:
            os.makedirs(unit_dir, exist_ok=True)
            path = os.path.join(unit_dir, "interval.conf")
            body = "[Timer]\nOnUnitActiveSec=\nOnUnitActiveSec=%dmin\n" % minutes
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("# written by Rivet; edit Preferences instead\n" + body)
        except OSError as exc:
            log("could not write timer drop-in: %s" % exc)
            self.push_error("Could not write the timer drop-in: %s" % exc)
            return False
        if not os.path.exists(
            os.path.expanduser("~/.config/systemd/user/rivet-collect.timer")
        ) and not os.path.exists("/usr/lib/systemd/user/rivet-collect.timer"):
            return True  # unit not installed yet; the drop-in will apply when it is
        # ONE shell, sequential: the restart must see the reloaded drop-in. Two
        # concurrent Gio.Subprocess calls raced each other here before.
        systemctl = os.environ.get("RIVET_SYSTEMCTL_BIN") or "systemctl"
        script = "%s --user daemon-reload && %s --user restart rivet-collect.timer" % (
            shlex.quote(systemctl), shlex.quote(systemctl))
        argv = ["bash", "-c", script]
        try:
            proc = Gio.Subprocess.new(
                argv, Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_PIPE)
        except GLib.Error as exc:
            log("%s: %s" % (script, exc.message))
            self.push_error("The interval is saved, but the timer could not be restarted: %s"
                            % exc.message)
            return False
        self._track(proc)
        # communicate_* drains stderr for us (a bare wait would leave the pipe unread)
        proc.communicate_utf8_async(None, None, self._timer_done, script)
        return True

    def _timer_done(self, proc, res, script):
        try:
            err = ""
            try:
                _ok, _out, err = proc.communicate_utf8_finish(res)
            except GLib.Error as exc:
                log("%s: %s" % (script, exc.message))
            rc, how = self._exit_info(proc)
            if rc != 0:
                tail = (err or "").strip().splitlines()
                tail = tail[-1] if tail else "no error output"
                log("timer restart failed (%s): %s" % (how, tail))
                self.push_error("The interval is saved, but systemctl %s: %s" % (how, tail))
        except Exception:
            log("timer restart handling failed:\n" + traceback.format_exc())
        finally:
            self._release(proc)

    # ---------------------------------------------------- demo event stream
    FAKE = [
        ("download", "start", 0, "resolving", "Resolving updates (dnf5, flatpak, fwupd)…"),
        ("download", "progress", 35, "35% of the payload", "Downloading kernel-7.2.5-200.fc44.x86_64.rpm … done"),
        ("download", "progress", 80, "80% of the payload", "Downloading akmod-nvidia-615.71.09-1.fc44.x86_64.rpm … done"),
        ("download", "ok", 100, "download complete", "Verifying GPG signatures … ok"),
        ("install", "start", 0, "transaction check", "Running transaction check … ok"),
        ("install", "progress", 50, "installing packages", "Installing : kernel-7.2.5-200.fc44.x86_64"),
        ("install", "ok", 100, "transaction complete", "Transaction complete"),
        ("akmod", "start", 0, "please wait, do not reboot yet", "akmods: building NVIDIA 615.71.09 for kernel 7.2.5-200.fc44"),
        ("akmod", "progress", 60, "compiling", "nvidia-kmod: LD [M] nvidia.ko nvidia-drm.ko"),
        ("akmod", "ok", 100, "built and signed", "akmods: kmod-nvidia-7.2.5-200.fc44.x86_64-615.71.09 installed"),
        ("fwupd", "ok", 100, "scheduled for next boot", "fwupd: dbx-20260707 scheduled for next boot"),
        ("verify", "start", 10, "boot entries and module signatures", "Checking /boot/loader/entries … 7.2.5 present"),
        ("verify", "ok", 100, "everything checks out", "modinfo -k 7.2.5-200.fc44.x86_64 nvidia: 615.71.09, signed"),
    ]

    def _fake_apply(self, items):
        seq = list(self.FAKE)
        seq.append(("done", "ok", None, None, None))

        def step(i):
            if i >= len(seq):
                return False
            name, status, pct, msg, logline = seq[i]
            if name == "done":
                ev = {
                    "ts": None, "step": "done", "status": "ok", "reboot_required": True,
                    "kmod_verified": True,
                    "summary": "Demo run: %d items, nothing was actually changed." % len(items),
                }
            else:
                ev = {"ts": None, "step": name, "status": status, "pct": pct,
                      "msg": msg, "log": logline}
            self._forward_event(json.dumps(ev))
            if name == "done":
                self._system_over()
            GLib.timeout_add(420, step, i + 1)
            return False

        GLib.timeout_add(250, step, 0)


# ---------------------------------------------------------------- GTK shell
class PageQueue:
    """What goes to the page, in order, with the output of a run in bundles (2026-12-30).

    A run can print 12,000 lines in a few seconds. One script call per line kept the page busy for minutes, and a
    page that did not answer had all of them piling up in memory. Now lines of output wait here and go out together,
    {"type": "many", "msgs": [...]}, and the next bundle only when the page has taken the last one. Meanwhile the
    oldest lines beyond KEEP are dropped: the page shows only the last ones anyway and the log file has them all.
    Everything else (a step that starts or ends, a result, a state) is never dropped and never overtaken.

    send(obj, taken): hand one message to the page, call taken() when it was handled (or can never be)."""
    GAP_MS = 50
    KEEP = 300

    def __init__(self, send, later=GLib.timeout_add):
        self.send, self.later = send, later
        self.lines, self.waiting, self.timer, self.gen, self.dropped = [], False, False, 0, 0

    @staticmethod
    def is_line(obj):
        ev = obj.get("event") if obj.get("type") in ("progress", "other") else None
        return isinstance(ev, dict) and ev.get("status") == "progress" and ev.get("step") != "done"

    def push(self, obj):
        if not self.is_line(obj):
            self.flush()
            self.send(obj, None)
            return
        self.lines.append(obj)
        if len(self.lines) > 2 * self.KEEP:              # in one go now and then, not one by one
            self.dropped += len(self.lines) - self.KEEP
            del self.lines[:-self.KEEP]
        if not self.waiting and not self.timer:
            self.timer = True
            self.later(self.GAP_MS, self._tick)

    def _tick(self):
        self.timer = False
        if not self.waiting:
            self.flush()
        return False

    def flush(self):
        if not self.lines:
            return
        out, self.lines, self.waiting = self.lines[-self.KEEP:], [], True
        gen = self.gen
        self.send({"type": "many", "msgs": out}, lambda: self._taken(gen))

    def _taken(self, gen):
        if gen != self.gen:
            return                                       # an answer of a page that is gone
        self.waiting = False
        if self.lines and not self.timer:
            self.timer = True
            self.later(self.GAP_MS, self._tick)

    def reset(self):
        """The page's process is gone: what was on its way is lost, and the new page gets the whole run anyway."""
        self.lines, self.waiting, self.gen = [], False, self.gen + 1


class PasswordBox:
    """The password of another machine, typed into a GTK entry inside Rivet's window (2026-12-27 h).
    answer(kind, password): ok | cancel | without. The box stays open while the password is checked
    (busy), can say it was wrong (again), and forgets what was typed when it closes."""

    # 2026-12-27 r: the layout of the redesign (one sentence why, the field, one line about what happens
    # to the password, Cancel / Continue). Still a GTK box: what is typed never enters the page.
    USED = "Used for this one run, not saved."
    WRONG = "Wrong password. Nothing was changed. You can try once more."
    CSS = (b".rivet-pw .pw-title{font-weight:800;font-size:16px}"
           b".rivet-pw .pw-why{font-size:13.5px}"
           b".rivet-pw .pw-note{font-size:12.5px}"
           b".rivet-pw .pw-note.error{font-weight:700}"
           b".rivet-pw entry.error{outline:2px solid @error_color;outline-offset:1px}"
           b".rivet-pw .pw-rest{font-weight:600}")
    _css = None

    def __init__(self, win, spec, answer):
        self.answer, self.open, self.checking, self.gone = answer, True, False, False
        label, names = spec["label"], spec["names"]
        what = ", ".join(names[:3]) + (" and %d more" % (len(names) - 3) if len(names) > 3 else "")
        batch = bool(spec.get("batch"))          # asked before a ticked run: Skip leaves out only what needs it
        if what:
            text = "%s asks for its password before it installs %s." % (label, what) + (" Skip leaves out only that." if batch else "")
        else:
            text = "%s on %s stopped because that machine asks for its password." % (spec["row"], label)
        if PasswordBox._css is None:
            PasswordBox._css = Gtk.CssProvider()
            PasswordBox._css.load_from_data(self.CSS)
            Gtk.StyleContext.add_provider_for_display(win.get_display(), PasswordBox._css,
                                                      Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0, margin_top=20, margin_bottom=20,
                      margin_start=22, margin_end=22)
        box.add_css_class("rivet-pw")
        head = Gtk.Box(spacing=10, margin_bottom=14)
        key = Gtk.Image.new_from_icon_name("dialog-password-symbolic")
        key.add_css_class("accent")
        head.append(key)
        title = Gtk.Label(label="Password for %s" % label, xalign=0, wrap=True)
        title.add_css_class("pw-title")
        head.append(title)
        box.append(head)
        why = Gtk.Label(label=text, wrap=True, xalign=0, max_width_chars=52)
        why.add_css_class("pw-why")
        box.append(why)
        self.entry = Gtk.PasswordEntry(show_peek_icon=True, activates_default=False, margin_top=14,
                                       placeholder_text="The password you log in to %s with" % label)
        self.entry.update_property([Gtk.AccessibleProperty.LABEL], ["Password for %s" % label])   # for a screen reader
        self.entry.connect("activate", lambda _e: self.press("ok"))
        self.entry.connect("changed", lambda _e: self._sync())
        box.append(self.entry)
        # one line under the field: red when the password was wrong, "Checking ..." while it is tried
        self.note = Gtk.Label(wrap=True, xalign=0, max_width_chars=60, visible=False)
        self.note.add_css_class("pw-note")
        self.spin = Gtk.Spinner(visible=False)
        row = Gtk.Box(spacing=8, margin_top=8)
        row.append(self.spin)
        row.append(self.note)
        box.append(row)
        self.used = Gtk.Label(label=self.USED, wrap=True, xalign=0, margin_top=8)
        self.used.add_css_class("pw-note")
        self.used.add_css_class("dim-label")
        box.append(self.used)
        btns = Gtk.Box(spacing=8, margin_top=18)
        self.btns = {}
        if spec["rest"]:
            # some packages go in without it: a quiet way out on the left, never the obvious button
            b = Gtk.Button(label="Update the rest without it", halign=Gtk.Align.START)
            b.add_css_class("flat")
            b.add_css_class("pw-rest")
            b.connect("clicked", lambda _b: self.press("without"))
            self.btns["without"] = b
            btns.append(b)
        btns.append(Gtk.Box(hexpand=True))
        for kind, text in (("cancel", "Skip" if batch else "Cancel"), ("ok", "Continue")):
            b = Gtk.Button(label=text)
            b.connect("clicked", lambda _b, k=kind: self.press(k))
            self.btns[kind] = b
            btns.append(b)
        self.btns["ok"].add_css_class("suggested-action")
        box.append(btns)
        if HAVE_ADW and hasattr(Adw, "Dialog"):
            self.dlg = Adw.Dialog(title="Password for %s" % label, content_width=440)
            self.dlg.set_child(box)
            self.dlg.set_can_close(True)
            self.dlg.connect("closed", lambda _d: self._closed())
            self.dlg.set_focus(self.entry)
            self.dlg.present(win)
        else:  # pragma: no cover - no libadwaita
            self.dlg = Gtk.Window(title="Rivet", transient_for=win, modal=True, resizable=False)
            self.dlg.set_child(box)
            self.dlg.connect("close-request", lambda _d: (self._closed(), False)[1])
            self.dlg.present()
        self.entry.grab_focus()
        self._sync()

    def _sync(self):
        self.btns["ok"].set_sensitive(not self.checking and bool(self.entry.get_text()))

    def _say(self, text, bad=False):
        self.note.set_label(text)
        self.note.set_visible(bool(text))
        (self.note.add_css_class if bad else self.note.remove_css_class)("error")

    def press(self, kind):
        if not self.open or self.checking or (kind == "ok" and not self.entry.get_text()):
            return
        if kind == "ok":
            self.answer("ok", self.entry.get_text())
        else:
            self.answer(kind)

    def _lock(self, on):
        self.checking = on
        self.spin.set_visible(on)
        self.spin.set_spinning(on)
        self.entry.set_sensitive(not on)
        for b in self.btns.values():
            b.set_sensitive(not on)
        if hasattr(self.dlg, "set_can_close"):
            self.dlg.set_can_close(not on)          # the check ends by itself, within half a minute
        self._sync()

    def busy(self, text):
        self._say(text)
        self._lock(True)

    def again(self, text):
        """It was wrong: one red line, the field ringed red, and the button says what a second press is."""
        self._lock(False)
        self.entry.set_text("")
        self._say(text, bad=True)
        self.entry.add_css_class("error")
        self.btns["ok"].set_label("Try once more")
        self.entry.grab_focus()

    def close(self):
        if not self.open:
            return
        self.open = False
        self.entry.set_text("")
        if self.gone:
            return
        if hasattr(self.dlg, "force_close"):
            self.dlg.force_close()
        else:  # pragma: no cover
            self.dlg.destroy()

    def _closed(self):
        """Escape, or the window manager: the same as Cancel."""
        if self.open:
            self.gone = True
            self.answer("cancel")


class RivetApp(Adw.Application if HAVE_ADW else Gtk.Application):
    def __init__(self, demo=False):
        # QA only: a driver instance must not hand itself over to an already-running
        # Rivet (the live one owns APP_ID on the session bus).
        # RIVET_QA_UNIQUE=1 (qa-e2e.sh second-instance) keeps the real single-instance behaviour
        # inside the nested session to prove a second launch only raises the first window.
        qa_alone = os.environ.get("RIVET_QA_JS") and os.environ.get("RIVET_QA_UNIQUE") != "1"
        flags = Gio.ApplicationFlags.NON_UNIQUE if qa_alone else Gio.ApplicationFlags.FLAGS_NONE
        super().__init__(application_id=APP_ID, flags=flags)
        self.demo = demo
        self.win = None
        self.webview = None
        self.bridge = None
        self._hidden_while_busy = False
        self._queue = PageQueue(self._send)
        self._ping_at, self._ping_gen, self._looking = None, 0, False      # see _page_ping
        self._page_deaths = []         # when the page's process died, see _on_page_died
        self.restart_env = None        # set by restart_app: main() starts the app again with it

    def do_activate(self):
        if self.win:
            # a second `rivet-updater` (desktop icon, notification, terminal) lands here over D-Bus and
            # exits: one window, one Bridge, one writer of state.json / settings.json
            log("activate: Rivet is already open; raising its window")
            self._hidden_while_busy = False
            self.win.present()
            # 2026-12-30: is the page frozen? The run is not in it, so a new page costs nothing.
            self._page_ping()
            GLib.timeout_add(self.OPEN_ANSWER_MS, lambda: (self._page_silent(self.OPEN_ANSWER_MS / 1000), False)[1])
            self._on_focus()
            return
        self.build()
        self.win.present()
        self._recheck_steam()          # opened: not only on focus (a window may open unfocused)

    # WebKit's own "is-web-process-responsive" only turns false once somebody clicks or types into the frozen page, so
    # Rivet asks by itself: a script that does nothing, and how long its answer takes (2026-12-30).
    OPEN_ANSWER_MS = 2000              # Rivet was opened again: this long, then the page is started again
    PAGE_LOOK_S = 5                    # while anything runs: asked this often ...
    PAGE_FROZEN_S = int(os.environ.get("RIVET_QA_FROZEN_S") or 30)      # ... and silent this long = started again

    def _page_ping(self):
        if self._ping_at is not None or not self.webview:
            return
        self._ping_at = time.monotonic()
        gen = self._ping_gen

        def answered(view, res, _u=None):
            try:
                view.evaluate_javascript_finish(res)
            except GLib.Error:
                pass
            if gen == self._ping_gen:
                self._ping_at = None
        self.webview.evaluate_javascript("0", -1, None, None, None, answered, None)

    def _page_silent(self, seconds):
        """No answer for that long: end the page's process; `web-process-terminated` loads it again."""
        if self._ping_at is None or time.monotonic() - self._ping_at < seconds - .1:
            return False
        log("the page has not answered for %d s; starting it again" % (time.monotonic() - self._ping_at))
        self._ping_at, self._ping_gen = None, self._ping_gen + 1
        self.webview.terminate_web_process()
        return True

    def _page_look(self):
        if not self.bridge.busy:
            self._looking = False
            return False
        if not self._page_silent(self.PAGE_FROZEN_S):
            self._page_ping()
        return True

    PAGE_DEATHS = 3                    # in a minute: more often, and loading it again does not help

    def _on_page_died(self, _view, why):
        """The page's own process crashed, ran out of memory or was ended: load it again. It asks for the
        run with `ready` and paints it where it is (2026-12-30)."""
        self._queue.reset()
        self._ping_at, self._ping_gen = None, self._ping_gen + 1
        now = time.monotonic()
        self._page_deaths = [t for t in self._page_deaths if now - t < 60] + [now]
        again = len(self._page_deaths) <= self.PAGE_DEATHS
        log("the page's process ended (%s); %s" % (getattr(why, "value_nick", why), "loading it again" if again else "not again"))
        if again and not (self.bridge and self.bridge.page_died(self._load_page)):
            self._load_page()

    def _load_page(self):
        self.webview.load_uri(Gio.File.new_for_path(INDEX).get_uri())

    def _on_attention(self):
        """Bridge callback: a question waits (a local action's `before`). A window closed meanwhile comes back."""
        if self._hidden_while_busy and self.win:
            self._hidden_while_busy = False
            log("a question waits: bringing the window back")
            self.win.present()

    def _on_busy_changed(self, busy):
        """Bridge callback: an operation began (watch the page), or one that outlived a close has finished."""
        if busy and not self._looking and self.webview:
            self._looking = True
            GLib.timeout_add_seconds(self.PAGE_LOOK_S, self._page_look)
        if busy or not self._hidden_while_busy or not self.win:
            return
        self._hidden_while_busy = False
        log("operation finished while the window was hidden — bringing it back")
        self.win.present()

    def build(self):
        size = read_json(WINDOW_FILE, {}) or {}
        w = int(size.get("width") or DEFAULT_SIZE[0])
        h = int(size.get("height") or DEFAULT_SIZE[1])

        WindowClass = Adw.ApplicationWindow if HAVE_ADW else Gtk.ApplicationWindow
        self.win = WindowClass(application=self, title="Rivet")
        self.win.set_default_size(max(w, 640), max(h, 480))
        self.win.set_size_request(640, 480)

        ucm = WebKit.UserContentManager()
        ucm.register_script_message_handler("rivet", None)
        ucm.connect("script-message-received::rivet", self.on_script_message)

        self.webview = WebKit.WebView(user_content_manager=ucm)
        self.webview.set_background_color(_rgba(0, 0, 0, 0))
        settings = self.webview.get_settings()
        settings.set_property("enable-developer-extras", True)
        settings.set_property("enable-write-console-messages-to-stdout", True)
        settings.set_property("allow-file-access-from-file-urls", True)
        settings.set_property("allow-universal-access-from-file-urls", True)
        self.webview.connect("web-process-terminated", self._on_page_died)
        self.webview.set_vexpand(True)
        self.webview.set_hexpand(True)

        header_cls = Adw.HeaderBar if HAVE_ADW else Gtk.HeaderBar
        header = header_cls()
        header.set_title_widget(Gtk.Label(label=""))
        if HAVE_ADW:
            header.add_css_class("flat")

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(header)
        box.append(self.webview)
        if HAVE_ADW:
            self.win.set_content(box)
        else:
            self.win.set_child(box)

        self.bridge = Bridge(self.push, confirm=self.confirm, demo=self.demo)
        self.bridge.on_busy_changed = self._on_busy_changed
        self.bridge.ask_password = self._ask_password
        self.bridge.on_restart_app = self.restart_app
        self.bridge.on_attention = self._on_attention
        self.bridge.start_monitor()
        if HAVE_ADW:
            self._apply_adw_scheme(self.bridge.settings.get("theme", "system"))
        self._apply_type_size(self.bridge.settings.get("type_size", "compact"))

        self.win.connect("close-request", self.on_close)
        self.win.connect("notify::is-active", self._on_active)
        qa_js = os.environ.get("RIVET_QA_JS")
        if qa_js:
            self.webview.connect("load-changed", self._on_load_changed, qa_js)
        self.webview.load_uri(Gio.File.new_for_path(INDEX).get_uri())

    def _on_load_changed(self, view, event, qa_js):
        """RIVET_QA_JS=<file.js>: run a driver script in the page after load.

        Test-only. It lets a headless run click through the real UI without a
        pointer (see the Done-button regression check in app/qa-e2e.sh).
        """
        if event != WebKit.LoadEvent.FINISHED:
            return
        try:
            with open(qa_js, "r", encoding="utf-8") as fh:
                js = fh.read()
        except OSError as exc:
            log("RIVET_QA_JS: %s" % exc)
            return
        log("RIVET_QA_JS: running %s" % qa_js)
        try:
            view.evaluate_javascript(js, -1, None, None, None, None, None)
        except TypeError:
            view.evaluate_javascript(js, -1, None, None, None)

    def _on_active(self, win, _pspec):
        if win.is_active():
            self._on_focus()

    def _on_focus(self):
        self._recheck_steam()
        if self.bridge:
            self.bridge.check_version()

    def restart_app(self):
        """Close this window the normal way; main() then turns this process into the launcher on disk."""
        env = dict(os.environ)
        try:
            # without a token from the window that was clicked, GNOME opens the new one behind the others
            token = self.win.get_display().get_app_launch_context().get_startup_notify_id(None, [])
            if token:
                env["XDG_ACTIVATION_TOKEN"] = token
        except Exception as exc:  # noqa: BLE001 - only the focus depends on it
            log("restart Rivet: no activation token: %s" % exc)
        log("restart Rivet: closing this window")
        self.restart_env = env
        self.win.close()
        self.quit()

    def _recheck_steam(self):
        """Opened or back in focus: is Steam still what state.json says? (2026-11-10; the bridge
        debounces it and skips it while anything runs)"""
        if self.bridge:
            self.bridge.steam_recheck("focus")

    def _apply_type_size(self, size):
        """Type size = WebKit page zoom: every look, its type and its layout scale as one."""
        try:
            self.webview.set_zoom_level(TYPE_ZOOM.get(size, 1.0))
        except Exception as exc:  # pragma: no cover
            log("zoom: %s" % exc)

    def _apply_adw_scheme(self, theme):
        try:
            sm = Adw.StyleManager.get_default()
            sm.set_color_scheme({
                "dark": Adw.ColorScheme.FORCE_DARK,
                "light": Adw.ColorScheme.FORCE_LIGHT,
            }.get(theme, Adw.ColorScheme.DEFAULT))
        except Exception as exc:  # pragma: no cover
            log("style manager: %s" % exc)

    # --------------------------------------------------------- bridge glue
    def push(self, obj):
        self._queue.push(obj)

    def _send(self, obj, taken):
        if not self.webview:
            return
        payload = json.dumps(json.dumps(obj, ensure_ascii=False))
        js = "window.rivet && window.rivet.receive(JSON.parse(%s));" % payload

        def ran(view, res, _u=None):
            try:
                view.evaluate_javascript_finish(res)
            except GLib.Error as exc:                    # the page went away under it
                log("page: %s" % exc.message)
            taken()
        cb = ran if taken else None
        try:
            self.webview.evaluate_javascript(js, -1, None, None, None, cb, None)
        except TypeError:
            # older/newer signature: (script, length, world, source, cancellable, cb, data)
            self.webview.evaluate_javascript(js, -1, None, None, None)
            if taken:
                GLib.idle_add(lambda: (taken(), False)[1])

    def on_script_message(self, _ucm, value):
        # WebKit 6.0 hands over a JSCValue; older bindings wrap it.
        if hasattr(value, "get_js_value"):
            value = value.get_js_value()
        try:
            raw = value.to_string()
        except Exception as exc:
            log("bad script message: %r" % exc)
            return
        if not self.bridge:
            return
        try:
            msg = json.loads(raw)
        except ValueError:
            msg = {}
        if msg.get("cmd") == "qaDeaf" and os.environ.get("RIVET_QA_JS"):
            # QA only: from here on what the page asks for is written down and nothing of it happens (every button is pressed)
            self._qa_deaf = msg.get("on") is True
            log("qa: %s" % ("deaf" if self._qa_deaf else "listening again"))
            return
        if getattr(self, "_qa_deaf", False) and not str(msg.get("cmd")).startswith("qa"):
            log("qa: heard %s" % str(raw)[:200])
            return
        if HAVE_ADW and msg.get("cmd") == "setSetting" and msg.get("key") == "theme":
            self._apply_adw_scheme(msg.get("value"))
        if msg.get("cmd") == "setSetting" and msg.get("key") == "type_size" and msg.get("value") in TYPE_ZOOM:
            self._apply_type_size(msg.get("value"))
        if msg.get("cmd") == "qaShot":
            self._qa_shot(str(msg.get("name") or "shot"))
            return
        if msg.get("cmd") == "qaFocus" and os.environ.get("RIVET_QA_JS"):
            # QA only: a window in the headless session never becomes active, so focus cannot
            # move away and back; this runs what a real focus change runs
            log("qa: focus")
            self._on_focus()
            return
        if msg.get("cmd") == "qaPageDies" and os.environ.get("RIVET_QA_JS"):
            # QA only: what a crash of the page's own process does (WebKit then says web-process-terminated)
            log("qa: ending the page's process")
            self.webview.terminate_web_process()
            return
        if msg.get("cmd") == "qaPassword" and os.environ.get("RIVET_QA_JS"):
            # QA only (never without a driver script): type into the native box and press a button of it
            box = getattr(self, "_pw_box", None)
            log("qa: password box: %s%s" % (msg.get("press"), "" if box and box.open else " (no box is open)"))
            if box and box.open:
                box.entry.set_text(str(msg.get("text") or ""))
                box.press(str(msg.get("press") or "ok"))
            return
        if msg.get("cmd") == "qaWindow":
            self._qa_window(str(msg.get("name") or "window"))
            return
        self.bridge.handle(raw)

    def _ask_password(self, spec, answer):
        self._pw_box = PasswordBox(self.win, spec, answer)
        return self._pw_box

    def _qa_window(self, name, tries=40):
        """QA only: PNG of the whole window with what GTK draws over the page (the password box)."""
        outdir = os.environ.get("RIVET_QA_SHOTS")
        if not (outdir and os.environ.get("RIVET_QA_JS")):
            return
        path = os.path.join(outdir, re.sub(r"[^A-Za-z0-9_.-]", "_", name) + ".png")
        try:
            w, h = self.win.get_width(), self.win.get_height()
            snap = Gtk.Snapshot()
            Gtk.WidgetPaintable.new(self.win).snapshot(snap, w, h)
            node = snap.to_node()
            if node is None and tries:              # between two frames there is nothing to draw yet
                self.win.queue_draw()
                GLib.timeout_add(25, lambda: (self._qa_window(name, tries - 1), False)[1])
                return
            self.win.get_renderer().render_texture(node, None).save_to_png(path)
            box = getattr(self, "_pw_box", None)
            log("qa window: %s (password box: %s)" % (path, "open, labelled: %s, says: %s" % (
                Gtk.test_accessible_has_property(box.entry, Gtk.AccessibleProperty.LABEL), box.note.get_label() or "nothing")
                                                      if box and box.open else "closed"))
        except Exception as exc:
            log("qa window failed: %r" % exc)

    def _qa_shot(self, name):
        """QA only (RIVET_QA_JS + RIVET_QA_SHOTS=<dir>): PNG of the real WebKit view."""
        outdir = os.environ.get("RIVET_QA_SHOTS")
        if not (outdir and os.environ.get("RIVET_QA_JS")):
            return
        path = os.path.join(outdir, re.sub(r"[^A-Za-z0-9_.-]", "_", name) + ".png")

        def got(view, res, _u=None):
            try:
                tex = view.get_snapshot_finish(res)
                tex.save_to_png(path)
                log("qa shot: %s" % path)
            except Exception as exc:
                log("qa shot failed: %r" % exc)
        self.webview.get_snapshot(WebKit.SnapshotRegion.VISIBLE, WebKit.SnapshotOptions.NONE,
                                  None, got)

    def confirm(self, text, detail, cb):
        if hasattr(Gtk, "AlertDialog"):
            dlg = Gtk.AlertDialog()
            dlg.set_message(text)
            dlg.set_detail(detail)
            dlg.set_buttons(["Cancel", "Restart"])
            dlg.set_cancel_button(0)
            dlg.set_default_button(1)

            def done(d, res, _u=None):
                try:
                    cb(d.choose_finish(res) == 1)
                except GLib.Error:
                    cb(False)

            dlg.choose(self.win, None, done)
            return
        dlg = Gtk.MessageDialog(  # pragma: no cover - GTK < 4.10 fallback
            transient_for=self.win, modal=True, text=text, secondary_text=detail,
            buttons=Gtk.ButtonsType.OK_CANCEL,
        )
        dlg.connect("response", lambda d, r: (cb(r == Gtk.ResponseType.OK), d.destroy()))
        dlg.present()

    def on_close(self, win):
        try:
            write_json_atomic(WINDOW_FILE, {
                "width": win.get_width() or DEFAULT_SIZE[0],
                "height": win.get_height() or DEFAULT_SIZE[1],
            })
        except OSError as exc:
            log("could not save window size: %s" % exc)
        if self.bridge and self.bridge.busy and not self.bridge.only_asking:
            # Quitting now would close the stdout pipe of a running rivet-apply (or
            # rivet-doctor fix) mid-transaction. Hide instead: the app stays alive,
            # the window comes back by itself when the operation ends (or on the
            # next launch, which activates this instance).
            log("close while busy: hiding the window, the operation keeps running")
            self._hidden_while_busy = True
            win.set_visible(False)
            return True
        return False


def _rgba(r, g, b, a):
    from gi.repository import Gdk

    c = Gdk.RGBA()
    c.red, c.green, c.blue, c.alpha = r, g, b, a
    return c


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    demo = "--demo" in argv
    argv = [a for a in argv if a != "--demo"]
    if "--help" in argv or "-h" in argv:
        print(__doc__)
        return 0
    if HAVE_ADW:
        Adw.init()
    app = RivetApp(demo=demo)
    rc = app.run(argv)
    if app.restart_env is not None:
        # exec, not a second process: this one (its D-Bus name, its window) is gone for certain before the
        # new one looks for a running Rivet, and the launcher above keeps waiting on the same pid.
        args = [LAUNCHER] + (["--demo"] if demo else []) + argv[1:]
        log("restart Rivet: starting %s" % " ".join(args))
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)      # Python ignores it, and exec would pass that on
        try:
            os.execve(LAUNCHER, args, app.restart_env)
        except OSError as exc:
            log("restart Rivet: could not start %s: %s" % (LAUNCHER, exc))
            return 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
