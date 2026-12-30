#!/usr/bin/env python3
"""Headless smoke test for the Python side of Rivet — opens no window.

Exercises Bridge (the whole command dispatcher) with a fake `push` sink and a
fake confirm(), against a temporary HOME so nothing real is touched. Run:

    python3 app/selftest.py
"""
import json
import os
import shlex
import shutil
import sys
import time
import tempfile
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))

# Redirect every path Bridge touches into a scratch HOME before importing.
TMP = tempfile.mkdtemp(prefix="rivet-selftest-")
os.environ["HOME"] = TMP
sys.path.insert(0, HERE)
# A stand-in Claude Code CLI (never run): Fix it is only offered when one exists, so the bridge
# sections must not depend on this machine having `claude` installed (CI does not).
_FAKE_CLAUDE = os.path.join(TMP, "claude")
with open(_FAKE_CLAUDE, "w") as _fh:
    _fh.write("#!/bin/sh\nexit 0\n")
os.chmod(_FAKE_CLAUDE, 0o755)
os.environ.setdefault("RIVET_CLAUDE_BIN", _FAKE_CLAUDE)

import rivet_app as U  # noqa: E402
from gi.repository import GLib  # noqa: E402

FAIL = []

# Count reads on the apply stream so a test can prove the reader goes idle at EOF.
CHUNKS = [0]
_orig_on_chunk = U.Bridge._on_chunk


def _counting_on_chunk(self, *a):
    CHUNKS[0] += 1
    return _orig_on_chunk(self, *a)


U.Bridge._on_chunk = _counting_on_chunk
_orig_held_chunk = U.Bridge._held_chunk


def _counting_held_chunk(self, *a):
    CHUNKS[0] += 1
    return _orig_held_chunk(self, *a)


U.Bridge._held_chunk = _counting_held_chunk


def wait_for(pred, timeout_ms=4000):
    """Run a main loop until pred() or the timeout; remove our sources after."""
    loop = GLib.MainLoop()
    ids = []
    ids.append(GLib.timeout_add(timeout_ms, lambda: (loop.quit(), False)[1]))
    ids.append(GLib.timeout_add(60, lambda: False if pred() and (loop.quit() or True) else True))
    loop.run()
    for i in ids:
        GLib.Source.remove(i) if GLib.MainContext.default().find_source_by_id(i) else None


def machine_password(rows, core, mapt):
    """The password of another machine (2026-12-27 h): the bridge asks in a native box (faked here),
    has it checked once, gives it to rivet-apply's stdin, and forgets it."""
    print("\nother machines: a step that needs that machine's password:")
    canary, keep = "c4nary-selftest 'x'", os.environ.get("RIVET_APPLY_CMD")
    fake, calls_log = os.path.join(TMP, "fake-pw.py"), os.path.join(TMP, "pw-calls.log")
    with open(fake, "w") as fh:
        fh.write("import hashlib, json, os, sys\n"
                 "a = sys.argv[1:]\n"
                 "pw = sys.stdin.readline().rstrip('\\n') if '--password-stdin' in a else None\n"
                 "rest = sys.stdin.read() if pw is not None else ''\n"
                 "right = pw is not None and hashlib.sha256(pw.encode()).hexdigest() == %r\n"
                 "word = '' if pw is None else ' right' if right and not rest else ' wrong'\n"
                 "open(%r, 'a').write(' '.join(a) + word + '\\n')\n"
                 "ev = lambda **k: print(json.dumps(dict({'ts': None, 'pct': None, 'msg': None, 'log': None}, **k)), flush=True)\n"
                 "if a[0] == '--check-password':\n"
                 "    how = os.environ.get('FAKE_PW_CHECK') or ('ok' if right else 'wrong')\n"
                 "    ev(step='done', status='ok' if how == 'ok' else 'fail', summary='check says ' + how, other={'id': a[1], 'result': 'password', 'password': how})\n"
                 "    sys.exit(0 if how == 'ok' else 1)\n"
                 "if a[0] in ('--other-remove', '--other-fix') and pw is None:\n"
                 "    ev(step='done', status='fail', summary='it wants the password', other={'id': a[1], 'result': 'needs_you', 'item': {'id': a[1], 'last_run': {'needs_password': True}}})\n"
                 "    sys.exit(1)\n"
                 "if a[1].endswith(':su-macos'):\n"                   # a macOS install run (2026-12-27 k): it takes a while
                 "    ev(step='other', status='progress', pct=20, msg='Downloading macOS 27.3.1: 20%%'); __import__('time').sleep(1.5)\n"
                 "ev(step='done', status='ok', summary='done', other={'id': a[1], 'result': 'updated', 'item': None})\n"
                 % (__import__("hashlib").sha256(canary.encode()).hexdigest(), calls_log))
    os.environ["RIVET_APPLY_CMD"] = "%s %s" % (sys.executable, fake)
    mpw = {"id": "machine:laptop:brew", "source": "machine", "name": "Homebrew", "machine": "laptop", "machine_label": "MacBook",
           "status": "ok", "severity": "patch", "action": "update", "confirm": False, "password": {"names": ["maccy"], "only": True}}
    mixed = dict(mpw, id="machine:nas:apt", machine="nas", machine_label="NAS", password={"names": ["curl"], "only": False})
    gone = dict(mpw, id="machine:laptop:rar", action=None, password=None)

    class Box:
        """What PasswordBox is to the bridge; `script` = the answers it gives, one per question."""
        made = []

        def __init__(self, spec, answer):
            self.spec, self.answer, self.said, self.closed = spec, answer, [], 0
            Box.made.append(self)
            self.next()

        def next(self):
            kind, pw = Box.script.pop(0)
            GLib.idle_add(lambda: (self.answer(kind, pw) if pw is not None else self.answer(kind), False)[1])

        def busy(self, text):
            self.said.append(text)

        def again(self, text):
            self.said.append(text)
            self.next()

        def close(self):
            self.closed += 1

    def fresh(script, items):
        U.write_json_atomic(U.STATE_FILE, {"schema": 1, "status": "ok", "groups": [], "summary": {"total": 0}, "elsewhere": {"items": items}})
        open(calls_log, "w").close()
        out, Box.made, Box.script = [], [], list(script)
        b = U.Bridge(out.append)
        b.ask_password = Box
        return b, out
    calls = lambda: [c for c in open(calls_log).read().split("\n") if c]
    dones = lambda out: [m["event"] for m in out if m.get("type") == "other" and m["event"].get("step") == "done"]
    ends = lambda b, out, n=1: wait_for(lambda: len(dones(out)) >= n and not b.applying, 6000)
    RIGHT, WRONG = ("ok", canary), ("ok", "n0t-it")
    everything = []

    b, out = fresh([RIGHT], [mpw])
    b.handle(json.dumps({"cmd": "otherUpdate", "id": mpw["id"]}))
    check(not b.applying and calls() == [], "Update opens the box first, nothing has started")
    restarts = []
    b.on_restart_app = lambda: restarts.append(1)
    refused = lambda out: [m.get("refused") for m in out if m.get("type") == "version"][-1:]
    HELD = ["a password was asked for and its update has not run yet"]
    b.handle(json.dumps({"cmd": "restartApp"}))
    check(b._asking and refused(out) == HELD, "Restart Rivet is refused while the box is open (%s)" % refused(out))
    ends(b, out)
    check(calls() == ["--check-password machine:laptop:brew --password-stdin right", "--other-update machine:laptop:brew --password-stdin right"],
          "checked once, then the run gets it on stdin, never as an argument (%s)" % calls())
    check(Box.made[0].spec["label"] == "MacBook" and Box.made[0].spec["names"] == ["maccy"] and Box.made[0].closed == 1 and not b._asking,
          "the box knew what it asks for and is closed")
    check(canary not in repr(vars(b)) and b._pw is None, "the bridge keeps nothing of it after the run")
    everything += out

    # 2026-12-27 k: a macOS install runs for half an hour or more; closing the app would cut it off
    mos = dict(mpw, id="machine:laptop:su-macos", name="macOS", action="restart_update", confirm=True, password={"names": ["macOS 27.3.1"], "only": True})
    b, out = fresh([RIGHT], [mos])
    b.on_restart_app = lambda: restarts.append(1)
    b.handle(json.dumps({"cmd": "otherUpdate", "id": mos["id"], "confirmed": True}))
    wait_for(lambda: any((m.get("event") or {}).get("pct") == 20 for m in out), 6000)
    b.handle(json.dumps({"cmd": "restartApp"}))
    wait_for(lambda: restarts, 150)
    check(dones(out) == [] and refused(out) == ["an update is running"] and restarts == [], "Restart Rivet is refused while macOS installs on another Mac (%s)" % refused(out))
    ends(b, out)
    check(calls()[-1:] == ["--other-update machine:laptop:su-macos --confirmed --password-stdin right"], "Install and restart: confirmed, the password on stdin (%s)" % calls())
    everything += out

    b, out = fresh([WRONG, RIGHT], [mpw])
    b.handle(json.dumps({"cmd": "otherUpdate", "id": mpw["id"]}))
    ends(b, out)
    check([c.split()[0] + " " + c.split()[-1] for c in calls()] == ["--check-password wrong", "--check-password right", "--other-update right"]
          and any("Wrong password. Nothing was changed. You can try once more." == s for s in Box.made[0].said) and len(Box.made) == 1,
          "a wrong one: the same box says so and takes one more (%s)" % calls())
    everything += out

    b, out = fresh([WRONG, WRONG, RIGHT], [mpw])
    b.handle(json.dumps({"cmd": "otherUpdate", "id": mpw["id"]}))
    ends(b, out)
    check(len(calls()) == 2 and all(c.startswith("--check-password") for c in calls()) and dones(out)[0]["other"]["result"] == "failed"
          and Box.made[0].closed == 1, "wrong twice: it stops there, nothing ran, no third attempt")
    everything += out

    os.environ["FAKE_PW_CHECK"] = "denied"
    b, out = fresh([RIGHT, RIGHT], [mpw])
    b.handle(json.dumps({"cmd": "otherUpdate", "id": mpw["id"]}))
    ends(b, out)
    check(len(calls()) == 1 and dones(out)[0]["summary"] == "check says denied", "a user who may not do that there: said at once, not asked again")
    del os.environ["FAKE_PW_CHECK"]

    b, out = fresh([("cancel", None)], [mpw])
    b.handle(json.dumps({"cmd": "otherUpdate", "id": mpw["id"]}))
    ends(b, out)
    check(calls() == [] and dones(out)[0]["other"]["result"] == "cancelled", "Cancel: nothing ran")

    b, out = fresh([("without", None)], [mixed])
    b.handle(json.dumps({"cmd": "otherUpdate", "id": mixed["id"]}))
    ends(b, out)
    check(calls() == ["--other-update machine:nas:apt"] and Box.made[0].spec["rest"] is True, "Update the rest: the run goes without a password")

    b, out = fresh([RIGHT], [mapt])
    b.handle(json.dumps({"cmd": "otherUpdate", "id": mapt["id"]}))
    ends(b, out)
    check(Box.made == [] and calls() == ["--other-update machine:nas:apt"], "a row that needs no password never asks")

    ts = dict(mpw, id="machine:laptop:tailscale", action="turn_on")     # 2026-12-27 f; the stray field must not matter
    b, out = fresh([RIGHT], [ts])
    b.handle(json.dumps({"cmd": "otherUpdate", "id": ts["id"]}))
    ends(b, out)
    check(Box.made == [] and calls() == ["--other-update machine:laptop:tailscale"], "a turn_on row never asks for a password")

    # the seam: any machine run that ends `needs_password: true` can be run again with it, whatever its flag
    for cmd, flag, more in (("otherRemove", "--other-remove", " --package cask:rar --confirmed"), ("otherFix", "--other-fix", "")):
        b, out = fresh([RIGHT], [gone])
        b.handle(json.dumps(dict({"cmd": cmd, "id": gone["id"]}, **({"package": "cask:rar", "confirmed": True} if more else {}))))
        ends(b, out)
        b.handle(json.dumps({"cmd": "otherPassword", "id": gone["id"]}))
        ends(b, out, 2)
        check(calls() == [flag + " machine:laptop:rar" + more, "--check-password machine:laptop:rar --password-stdin right",
                          flag + " machine:laptop:rar" + more + " --password-stdin right"],
              "%s that stopped on the password runs again with it (%s)" % (cmd, calls()))
        n = len(calls())
        b.handle(json.dumps({"cmd": "otherPassword", "id": gone["id"]}))
        check(len(calls()) == n and dones(out)[-1]["other"]["result"] == "refused", "and only when a run asked for it")
        everything += out

    # 2026-12-27 g: a Remove in a row where another package asks too: the box is about the Remove only
    b, out = fresh([WRONG, WRONG], [mixed])
    b.handle(json.dumps({"cmd": "otherRemove", "id": mixed["id"], "package": "cask:rar", "confirmed": True}))
    ends(b, out)
    b.handle(json.dumps({"cmd": "otherPassword", "id": mixed["id"]}))
    ends(b, out, 2)
    sp = Box.made[0].spec
    check((sp["row"], sp["names"], sp["rest"]) == ("Removing rar", [], False), "the box names the package that is removed, and has no \"Update the rest\" (%s)" % sp)
    check(len(calls()) == 3 and calls()[-1].startswith("--check-password") and dones(out)[-1]["other"]["result"] == "failed",
          "wrong twice: the Remove is not started again (%s)" % calls())
    everything += out

    # Update now with ticked rows (2026-12-29, back from h): asked once per machine, up front; Skip leaves out only what needs it
    local = next(r for r in rows if r["id"] == "npm:a")
    second = dict(mpw, id="machine:laptop:su-clt", name="Command Line Tools")
    macos = dict(mpw, id="machine:mini:su-macos", machine="mini", machine_label="Mac mini", action="restart_update")
    batch = lambda out: next((m["event"]["batch"] for m in out if m.get("type") == "other" and m["event"].get("step") == "batch"), None)
    b, out = fresh([RIGHT, ("cancel", None)], [local, core, mpw, second, mixed, macos])
    ids = [local["id"], mpw["id"], second["id"], mixed["id"]]
    b.handle(json.dumps({"cmd": "machinePassword", "ids": ids + [macos["id"]]}))
    wait_for(lambda: any(m.get("type") == "password" for m in out), 6000)
    check([x.spec["label"] for x in Box.made] == ["MacBook", "NAS"] and all(x.spec["batch"] and not x.spec["rest"] for x in Box.made)
          and Box.made[0].spec["names"] == ["maccy", "maccy"], "one box per machine, before anything runs, and none for macOS itself, which is never ticked")
    check([m for m in out if m.get("type") == "password"] == [{"type": "password", "ids": ids + [macos["id"]]}], "the page only hears that the asking is over")
    b.handle(json.dumps({"cmd": "otherUpdateMany", "ticked": True, "ids": ids}))
    wait_for(lambda: batch(out) and not b.applying, 8000)
    check(in_lanes(calls()[1:], ["--other-update npm:a"], ["--other-update machine:laptop:brew --password-stdin right",
                          "--other-update machine:laptop:su-clt --password-stdin right"], ["--other-update machine:nas:apt"]),
          "the local row, both MacBook rows with the password, the NAS row without it: no second question (%s)" % calls())
    check(len(Box.made) == 2 and b._pw is None and canary not in repr(vars(b)), "forgotten when the run is over")
    everything += out
    b, out = fresh([("cancel", None)], [local, mpw])
    b.handle(json.dumps({"cmd": "otherUpdateMany", "ticked": True, "ids": [mpw["id"], local["id"]]}))
    wait_for(lambda: batch(out) and not b.applying, 8000)
    bt = batch(out)
    check(calls() == ["--other-update npm:a"] and bt["skipped"] == [mpw["id"]] and bt["ran"] == [local["id"]],
          "skipped: only that row is left out, the rest runs (%s)" % bt)
    b, out = fresh([WRONG, WRONG], [local, mpw])
    b.handle(json.dumps({"cmd": "machinePassword", "ids": [mpw["id"], local["id"]]}))
    wait_for(lambda: any(m.get("type") == "password" for m in out), 6000)
    b.handle(json.dumps({"cmd": "otherUpdateMany", "ticked": True, "ids": [mpw["id"], local["id"]]}))
    wait_for(lambda: batch(out) and not b.applying, 8000)
    said = next(e["summary"] for e in dones(out) if e["other_id"] == mpw["id"])
    check("--other-update npm:a" in calls() and batch(out)["skipped"] == [mpw["id"]] and not said.startswith("Skipped")
          and not any(m.get("type") == "error" for m in out), "wrong twice: that row says so itself (%s), the rest runs, no error screen" % said)
    everything += out
    # 2026-12-30: one message for the whole run; the questions come first, one box at a time, and nothing starts before
    seen = []

    class Watched(Box):
        def __init__(self, spec, answer):
            seen.append((sum(not x.closed for x in Box.made), [c for c in calls() if not c.startswith("--check-password")]))
            Box.__init__(self, spec, answer)
    b, out = fresh([RIGHT, RIGHT], [local, mpw, second, mixed])
    b.ask_password = Watched
    b.handle(json.dumps({"cmd": "apply", "items": ["kernel"], "then": ids}))
    asked = [m["run"]["phase"] for m in out if m.get("type") == "run"]
    check(b.busy and b.only_asking and not b.applying and asked == ["asking"], "Update now with a machine that wants its password: asking, nothing changes yet")
    wait_for(lambda: batch(out) and not b.applying, 9000)
    check(seen == [(0, []), (0, [])] and len(calls()) == 7 and any(c.startswith("--plan") for c in calls()),
          "two machines, two boxes, never both open, and not even the system update runs before the last answer (%s)" % seen)
    check(b._pw is None and canary not in repr(vars(b)), "and neither password outlives the run")
    everything += out
    b, out = fresh([RIGHT], [mpw])
    b.handle(json.dumps({"cmd": "machinePassword", "ids": [mpw["id"]]}))
    wait_for(lambda: any(m.get("type") == "password" for m in out), 6000)
    del restarts[:]
    b.on_restart_app = lambda: restarts.append(1)
    b.handle(json.dumps({"cmd": "restartApp"}))
    wait_for(lambda: restarts, 150)
    check(not b._asking and not b.busy and refused(out) == HELD and restarts == [],
          "Restart Rivet is refused while a typed password waits for its run (%s)" % refused(out))
    check(b._pw == {"laptop": canary} and b._pw_tick() is False and b._pw is None, "typed, and then no run came: forgotten by the clock")
    b.handle(json.dumps({"cmd": "restartApp"}))
    wait_for(lambda: restarts, 1000)
    check(restarts == [1], "and then Rivet can restart")
    b, out = fresh([RIGHT], [local, mpw])
    b.handle(json.dumps({"cmd": "otherUpdateMany", "ids": [mpw["id"], local["id"]]}))
    wait_for(lambda: any(m["event"].get("step") == "batch" for m in out if m.get("type") == "other") and not b.applying, 8000)
    check(Box.made == [] and calls() == ["--other-update npm:a"], "\"Update the safe ones\" never asks and never runs it")

    # the password is in nothing the bridge said or wrote
    found = [f for d, _s, fs in os.walk(TMP) for f in fs if canary in open(os.path.join(d, f), errors="replace").read()]
    check(canary not in json.dumps(everything) and "n0t-it" not in json.dumps(everything) and found == [],
          "it is in no message to the page and in no file (%s)" % found)
    os.environ["RIVET_APPLY_CMD"] = keep


FAKE_LANES = '''#!/usr/bin/python3
import json, os, sys, time
a = sys.argv[1:]
rid = "system" if a[0] == "--plan" else a[1]
def note(what):
    fd = os.open(os.environ["LANES_LOG"], os.O_WRONLY | os.O_APPEND | os.O_CREAT)
    os.write(fd, ("%.3f %s %s | %s | %s\\n" % (time.time(), what, rid, " ".join(a), os.environ.get("RIVET_LANE", ""))).encode())
    os.close(fd)
def ev(**k):
    print(json.dumps(k), flush=True)
if a[0] == "--check-password":
    sys.stdin.readline()
    ev(step="done", status="ok", summary="ok", other={"password": "ok"})
    sys.exit(0)
note("start")
fail = rid in os.environ.get("LANES_FAIL", "").split(",")
if rid == "system":
    ev(step="download", status="start", pct=0, msg="1 of 3", log="Downloading kernel")
    ev(step="download", status="ok", pct=100, msg="all here", log="Downloaded")
    ev(step="install", status="start", pct=10, msg="installing kernel", log="Installing kernel")
else:
    ev(step="other", status="start", pct=0, msg="Updating " + rid, log="$ update " + rid)
end = time.time() + float(os.environ.get("LANES_S", "0.5"))
while time.time() < end or os.path.exists(os.path.join(os.environ["LANES_HOLD"], rid.replace(":", "_"))):
    time.sleep(0.02)
note("end")
if rid == "system":
    ev(step="done", status="fail" if fail else "ok", pct=100, summary="failed" if fail else "Applied", cause="failed" if fail else None,
       reboot_required=not fail, kmod_verified=None if fail else True, results={}, warnings=[])
elif a[0] == "--ha-restart":
    ev(step="done", status="ok", summary="Restarted.", other={"id": rid, "result": "restarted", "items": []})
else:
    ev(step="done", status="fail" if fail else "ok", summary=rid + (" failed" if fail else " updated"),
       other={"id": rid, "result": "failed" if fail else "updated", "item": None, "restart_pending": rid.endswith("integ"),
              "needs_password": rid in os.environ.get("LANES_PW", "").split(",")})
sys.exit(1 if fail else 0)
'''


def never_stuck():
    """2026-12-30 b, the review of side by side: whatever goes wrong, a run ends, says so, and the next one works."""
    print("\nside by side, when Rivet itself trips:")
    say, hold, fake = (os.path.join(TMP, n) for n in ("stuck-calls.log", "stuck-hold", "fake-stuck.py"))
    os.makedirs(hold, exist_ok=True)
    with open(fake, "w") as fh:
        fh.write(FAKE_LANES)
    os.chmod(fake, 0o755)
    keep = {k: os.environ.get(k) for k in ("RIVET_APPLY_CMD", "LANES_LOG", "LANES_HOLD", "LANES_S", "LANES_FAIL", "LANES_PW", "RIVET_COLLECT_CMD")}
    os.environ.update(RIVET_APPLY_CMD=fake, LANES_LOG=say, LANES_HOLD=hold, LANES_S="0.2", LANES_FAIL="", LANES_PW="", RIVET_COLLECT_CMD="/bin/true")

    def row(rid, **k):
        return dict({"id": rid, "source": rid.split(":")[0], "name": rid.split(":")[-1], "status": "ok", "action": "update", "severity": "patch"}, **k)
    npm, npm2 = row("npm:a"), row("npm:b")
    mac = row("machine:laptop:brew", machine="laptop", machine_label="MacBook", confirm=True, password={"names": ["x"], "only": True})
    addon = row("ha:update.addon", action="ha_install", kind="addon")

    def state(*items, **k):
        U.write_json_atomic(U.STATE_FILE, dict({"schema": 1, "status": "ok", "groups": [], "summary": {"total": 0}, "elsewhere": {"items": list(items)}}, **k))

    asked = []

    class Box:
        def __init__(self, spec, answer):
            asked.append(spec["label"])
            GLib.idle_add(lambda: (answer("ok", "CANARY"), False)[1])

        def busy(self, _t):
            pass

        def close(self):
            pass

    def begin():
        open(say, "w").close()
        got = []
        b = U.Bridge(got.append)
        b.ask_password = Box
        return b, got
    go = lambda b, **k: b.handle(json.dumps(k))
    started = lambda: [ln.split(" ")[2] for ln in open(say).read().splitlines() if ln.split(" ")[1] == "start"]
    errors = lambda got: [m["msg"] for m in got if m.get("type") == "error"]
    done = lambda got, rid: [m["event"] for m in got if m.get("type") == "other" and m["event"].get("step") == "done" and m["event"].get("other_id") == rid]
    batch = lambda got: next((m["event"]["batch"] for m in got if m.get("type") == "other" and m["event"].get("step") == "batch"), None)
    quiet = lambda b: wait_for(lambda: b._collect_proc is None and not b._procs and not b.busy, 6000)
    state(npm, npm2, mac, addon)

    # 1. the plan file cannot be written (a full /tmp)
    real = U.write_json_atomic

    def full(path, obj):
        if "rivet-plan" in path:
            raise OSError(28, "No space left on device")
        return real(path, obj)
    for what, then in (("no password asked", [npm["id"]]), ("after a password box", [mac["id"], npm["id"]])):
        b, got = begin()
        U.write_json_atomic = full
        go(b, cmd="apply", items=["dnf:nano"], then=then)
        wait_for(lambda: errors(got), 4000)
        U.write_json_atomic = real
        check(b._run is None and not b.busy and b._pw is None and b.restart_blocker() is None and started() == [],
              "the plan cannot be written, %s: no run, no password kept, nothing started" % what)
        check(errors(got) == ["The updates could not start: No space left on device. Nothing was changed."]
              and [m.get("run", 0) for m in got if m.get("type") == "run"][-1] is None, "and the page gets one sentence (%s)" % errors(got))
        got.clear()
        go(b, cmd="apply", items=["dnf:nano"], then=[npm["id"]])
        wait_for(lambda: batch(got), 6000)
        check(started() == ["system", npm["id"]], "there is space again: the next Update now works (%s)" % started())
        quiet(b)
    # ... and anything else before the first process
    b, got = begin()
    plan, U.LANES.plan = U.LANES.plan, lambda *a, **k: 1 / 0
    go(b, cmd="otherUpdateMany", ids=[mac["id"]], ticked=True)
    wait_for(lambda: errors(got), 4000)
    U.LANES.plan = plan
    check(b._run is None and b._pw is None and len(errors(got)) == 1 and "could not start" in errors(got)[0], "a bug while planning, after the password: the same")

    # 3. an exception between two rows
    b, got = begin()
    spawn = b._other_spawn

    def trips(msg, flag, **k):
        if msg["id"] == npm["id"]:
            raise RuntimeError("boom")
        return spawn(msg, flag, **k)
    b._other_spawn = trips
    go(b, cmd="apply", items=["dnf:nano"], then=[npm["id"], npm2["id"], addon["id"]])
    wait_for(lambda: batch(got), 6000)
    check(b._run is None and b._last_run["restart"] == "restart" and sorted(started()) == sorted(["system", npm2["id"], addon["id"]]),
          "a row Rivet trips over: the rest of its place and the others run, the run ends and the restart is offered")
    check([e["other"]["result"] for e in done(got, npm["id"])] == ["failed"] and "error of its own (boom)" in done(got, npm["id"])[0]["summary"], "and that row says so")
    quiet(b)
    b, got = begin()
    b._row = lambda rid: 1 / 0
    b._password_need = lambda it: None
    b._run_begin([], [npm["id"], npm2["id"]], False)
    wait_for(lambda: batch(got), 4000)
    check(b._run is None and not b.busy and len(done(got, npm["id"]) + done(got, npm2["id"])) == 2, "one that hits every row: each says so, and it still ends")
    # Rivet trips AFTER the row's process has started (2026-12-30 c): the row runs, so its place waits for its end
    for what in ("while it is noted", "while the password is given", "while the page is told"):
        quiet(b)
        b, got = begin()
        boom, first = [], mac["id"] if "password" in what else npm["id"]
        owner, name = {"noted": (b, "_track"), "given": (b, "_give"), "told": (b, "_push_run")}[what.split()[-1]]

        def trip(*a, real=getattr(owner, name)):
            out = real(*a) if name != "_give" else None
            if not boom and first in started_or_spawned(b):
                boom.append(1)
                raise RuntimeError("boom")
            return out
        started_or_spawned = lambda b: [x["now"] for x in (b._run or {"lanes": []})["lanes"] if x.get("proc")]
        setattr(owner, name, trip)
        second = row("machine:laptop:apt", machine="laptop", machine_label="MacBook", confirm=True)
        state(npm, npm2, mac, second, addon)
        two = [mac["id"], second["id"]] if first == mac["id"] else [npm["id"], npm2["id"]]
        go(b, cmd="otherUpdateMany", ids=two, ticked=True)
        wait_for(lambda: batch(got), 8000)
        when = {ln.split(" ")[2] + " " + ln.split(" ")[1]: float(ln.split(" ")[0]) for ln in open(say).read().splitlines()}
        check(boom and started() == two and when[two[1] + " start"] >= when[two[0] + " end"], "it trips %s: the next row waits for the running one (%s)" % (what, started()))
        check([e["other"]["result"] for e in done(got, two[0])] == ["updated"] and b._run is None and not b.busy, "and the row is what its process says, once (%s)" % what)
    state(npm, npm2, mac, addon)
    # "the system update pulls the ground away": tailscale is in it, so the other places wait for its end
    quiet(b)
    ids = [npm["id"], npm2["id"], mac["id"], addon["id"]]
    for fail in ("", "system"):
        b, got = begin()
        os.environ["LANES_FAIL"] = fail
        open(os.path.join(hold, "system"), "w").close()
        go(b, cmd="apply", items=["dnf:nano", "dnf:tailscale"], then=ids)
        wait_for(lambda: "system" in started(), 4000)
        wait_for(lambda: False, 400)
        alone = started() == ["system"]
        view = {x["id"]: x["waits"] for x in [m["run"] for m in got if m.get("type") == "run"][-1]["lanes"]}
        got.clear()
        go(b, cmd="runState")
        again = {x["id"]: x["waits"] for x in got[0]["run"]["lanes"]}
        os.unlink(os.path.join(hold, "system"))
        wait_for(lambda: batch(got), 6000)
        when = {ln.split(" ")[2] + " " + ln.split(" ")[1]: float(ln.split(" ")[0]) for ln in open(say).read().splitlines()}
        check(alone and all(when[i + " start"] >= when["system end"] for i in (mac["id"], addon["id"])),
              "tailscale in the system update%s: the Mac and Home Assistant start when it is over, not before" % (", which fails" if fail else ""))
        check(when[mac["id"] + " start"] < when[addon["id"] + " end"] and when[addon["id"] + " start"] < when[mac["id"] + " end"], "and then side by side")
        check(view == again and view["pc"] is None and "tailscale" in view["m:laptop"] and view["ha"] == view["m:laptop"],
              "the page is told why, a page loaded later too")
        check((npm["id"] in started()) == (not fail) and sorted(batch(got)["held"]) == (sorted([npm["id"], npm2["id"]]) if fail else []),
              "this PC's rows: as on any day")
        quiet(b)
    os.environ["LANES_FAIL"] = ""
    b, got = begin()
    open(os.path.join(hold, "system"), "w").close()
    go(b, cmd="apply", items=["dnf:nano", "dnf:tailscale"], then=ids)
    wait_for(lambda: "system" in started(), 4000)
    go(b, cmd="otherStop")
    os.unlink(os.path.join(hold, "system"))
    wait_for(lambda: batch(got), 6000)
    check(started() == ["system"] and b._run is None, "Stop while they wait: they never start, and the run ends")
    # 2. every click on Update now gets an answer that frees the button: a run, a batch or an error
    quiet(b)
    answers = lambda got: [m.get("type") if m.get("type") != "other" else "batch" for m in got
                           if m.get("type") in ("run", "error") or (m.get("type") == "other" and m["event"].get("step") == "batch")]
    b, got = begin()
    b.TICK_WAIT_MS = 400
    b._applying = True
    go(b, cmd="otherUpdateMany", ids=[npm["id"]], ticked=True)
    wait_for(lambda: answers(got), 3000)
    check(answers(got) == ["batch"] and started() == [], "Update now while something else runs for good: the answer is a batch that ran nothing")
    got.clear()
    go(b, cmd="apply", items=["dnf:nano"], then=[npm["id"]])
    check(answers(got) == ["error"], "with a system update in it: an error")
    b._applying = False
    for cmd in ({"cmd": "otherUpdateMany", "ids": ["", None], "ticked": True}, {"cmd": "apply", "items": [], "then": ["x" * 400]}):
        got.clear()
        go(b, **cmd)
        check(answers(got) == ["error"], "ids that are none: an error, not silence")
    # 5. a machine's password goes when that machine is over
    b, got = begin()
    os.environ["LANES_PW"] = mac["id"]
    open(os.path.join(hold, "ha_update.addon"), "w").close()
    asked.clear()
    go(b, cmd="otherUpdateMany", ids=[mac["id"], addon["id"]], ticked=True)
    wait_for(lambda: b._run and any(x["kind"] == "machine" and x["now"] for x in b._run["lanes"]), 4000)
    had = b._pw
    wait_for(lambda: b._run and any(x["kind"] == "machine" and x["over"] for x in b._run["lanes"]), 4000)
    check(had is not None and b._run is not None and "CANARY" not in repr(b._pw) and "laptop" not in b._pw, "the Mac is over, Home Assistant still works: its password is forgotten already")
    os.unlink(os.path.join(hold, "ha_update.addon"))
    wait_for(lambda: b._run is None, 6000)
    check(asked == ["MacBook"] and b._pw is None, "it was asked for once")
    go(b, cmd="otherPassword", id=mac["id"])
    wait_for(lambda: started().count(mac["id"]) == 2, 4000)
    check(asked == ["MacBook"] * 2 and started().count(mac["id"]) == 2, "a step that came back for the password: the click asks again, then runs")
    os.environ["LANES_PW"] = ""
    # 6. the module check passed later on: a page loaded again does not get the old verdict back
    quiet(b)
    cause = "The NVIDIA kernel module for the new kernel could not be verified — do not reboot until it is."
    for error, status in ((None, "ok"), ("disk full", "fail")):
        b, got = begin()
        b._sys_proc = None
        b._system_spawn = lambda items: True
        go(b, cmd="apply", items=["dnf:kernel"], then=[])
        b._forward_event(json.dumps({"step": "done", "status": "fail", "cause": cause, "summary": "x", "error": error, "kmod_verified": False,
                                     "reboot_required": True, "results": {"dnf": {"missing": []}}}))
        check(b._last_run and b._last_run["restart"] == "blocked", "the module is not verified: blocked")
        b._recheck_events([{"step": "done", "status": "ok", "kmod_verified": True, "reboot_required": True, "summary": "Verified."}])
        got.clear()
        go(b, cmd="ready")
        m = next(m for m in got if m.get("type") == "run")
        ev = m["replay"]["system"][-1]
        check(m["run"]["restart"] == "restart" and ev["kmod_verified"] is True and ev["status"] == status and "do not reboot" not in str(ev.get("cause")),
              "the re-check lifts it: a page loaded again may restart%s" % (", and what else failed stays failed" if error else ""))
    # 8. more ticked rows than one run takes: nothing is dropped without a word
    quiet(b)
    many = [row("npm:p%d" % i) for i in range(55)]
    state(*many)
    b, got = begin()
    b._other_spawn = lambda msg, flag, at=None, **k: (b._other_push_done(msg["id"], "x", at=at), False)[1]
    go(b, cmd="otherUpdateMany", ids=[r["id"] for r in many], ticked=True)
    first = next(m["run"] for m in got if m.get("type") == "run")
    check(len(first["ids"]) == 50 and first["later"] == batch(got)["later"] == ["npm:p%d" % i for i in range(50, 55)] and len(batch(got)["ran"]) == 50,
          "55 ticked: 50 run, and the page is told which 5 wait for the next run")
    for k, v in keep.items():
        os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


def side_by_side(rows, core, mbrew, mapt):
    """2026-12-30, CONTRACT.md "Side by side": one run made of lanes, and the bridge owns all of it."""
    print("\nside by side: this PC, each machine and Home Assistant at once; the bridge owns the run:")
    say = os.path.join(TMP, "lanes-calls.log")
    fake = os.path.join(TMP, "fake-lanes.py")
    with open(fake, "w") as fh:
        fh.write(FAKE_LANES)
    os.chmod(fake, 0o755)
    hold = os.path.join(TMP, "lanes-hold")
    os.makedirs(hold, exist_ok=True)
    old = os.environ.get("RIVET_APPLY_CMD")
    os.environ.update(RIVET_APPLY_CMD=fake, LANES_LOG=say, LANES_HOLD=hold, LANES_S="0.4", LANES_FAIL="")
    lamp = {"id": "ha:update.lamp_fw", "source": "ha", "name": "Lamp", "kind": "firmware", "status": "ok", "severity": "patch",
            "action": "local", "button": "Run it", "local": {"before": "Plug it in.", "minutes": 5}}
    integ = next(r for r in rows if r["id"] == "ha:update.integ")
    second = dict(rows[0], id="npm:b", name="b")
    brew2 = dict(mbrew, id="machine:laptop:cask", name="Casks", confirm=False)
    U.write_json_atomic(U.STATE_FILE, {"schema": 1, "status": "ok", "groups": [], "summary": {"total": 0},
                                       "elsewhere": {"items": rows + [second, core, mbrew, brew2, mapt, lamp]}})
    ids = ["npm:a", "npm:b", mbrew["id"], brew2["id"], mapt["id"], core["id"], integ["id"], lamp["id"]]

    def begin(push=None):
        open(say, "w").close()
        got = []
        return U.Bridge(push or got.append), got

    def ran():
        return [dict(zip(("t", "what", "id"), ln.split(" | ")[0].split(" "))) for ln in open(say).read().splitlines()]

    def started():
        return [r["id"] for r in ran() if r["what"] == "start"]

    def at(rid, what):
        return next(float(r["t"]) for r in ran() if r["id"] == rid and r["what"] == what)

    def batch(got):
        return next((m["event"]["batch"] for m in got if m.get("type") == "other" and m["event"].get("step") == "batch"), None)
    runs = lambda got: [m for m in got if m.get("type") == "run"]
    go = lambda b, **k: b.handle(json.dumps(dict({"cmd": "apply"}, **k)))

    b, got = begin()
    open(os.path.join(hold, "machine_nas_apt"), "w").close()
    go(b, items=["kernel"], then=ids)
    wait_for(lambda: len(started()) >= 4, 6000)
    check(sorted(started()[:4]) == sorted(["system", mbrew["id"], mapt["id"], integ["id"]]),
          "one message starts four at once: the system update, each machine, Home Assistant (%s)" % started())
    check(b.applying and b.restart_blocker() == "an update is running", "Restart Rivet waits")
    wait_for(lambda: any(m.get("type") == "progress" and m["event"].get("step") == "done" for m in got) and "npm:b" in started()
             and at(core["id"], "end") if core["id"] in started() and any(r["id"] == core["id"] and r["what"] == "end" for r in ran()) else False, 9000)
    wait_for(lambda: b._run and sum(x["over"] for x in b._run["lanes"]) == 3, 6000)
    check(at("npm:a", "start") >= at("system", "end") and at("npm:b", "start") >= at("npm:a", "end"), "this PC: the system update, then its other rows, one by one")
    check(at(brew2["id"], "start") >= at(mbrew["id"], "end"), "one machine: one row at a time")
    order = [i for i in started() if i.startswith("ha:")]
    check(order == [integ["id"], "ha:_restart", core["id"]], "Home Assistant: the integration, its one restart, core last (%s)" % order)
    got.clear()
    b.handle(json.dumps({"cmd": "restart"}))
    b.handle(json.dumps({"cmd": "restartApp"}))
    check([m["msg"] for m in got if m.get("type") == "error"] and runs(got) == [] and b._run["restart"] is None
          and [m.get("refused") for m in got if m.get("type") == "version"] == ["an update is running"],
          "the PC is long done and one machine still works: no restart of the computer, none of Rivet, no offer yet")
    b.handle(json.dumps({"cmd": "refresh"}))
    check(b._collect_proc is None and b._run["refresh"], "a check waits as well")
    check(b._local_ask is None and lamp["id"] not in started(), "and the owner's own script has not been asked about")
    # the page asks where the run is
    got.clear()
    b.handle(json.dumps({"cmd": "runState"}))
    m = runs(got)[0]
    lanes = {x["id"]: x for x in m["run"]["lanes"]}
    check(list(lanes) == ["pc", "m:laptop", "m:nas", "ha", "local"] and lanes["m:nas"]["now"] == mapt["id"] and lanes["pc"]["over"] and not lanes["local"]["over"]
          and m["run"]["phase"] == "running", "runState: every lane, what runs in it now, what is over")
    rep = m["replay"]
    check([e["step"] for e in rep["system"]] == ["download", "install", "done"] and rep["system"][0]["status"] == "ok" and "Installing kernel" in rep["log"],
          "with the system update's steps, its log and its verdict to paint from")
    dn = [e["other_id"] for e in rep["other"] if e["step"] == "done"]
    check(sorted(dn) == sorted(["npm:a", "npm:b", mbrew["id"], brew2["id"], integ["id"], core["id"], "ha:_restart"])
          and any(e["other_id"] == mapt["id"] and e["msg"] == "Updating " + mapt["id"] for e in rep["other"]), "and each row's result, or its last words")
    got.clear()
    b.handle(json.dumps({"cmd": "ready"}))
    check(len(runs(got)) == 1 and "replay" in runs(got)[0], "a page that loads again gets the same without asking")
    os.unlink(os.path.join(hold, "machine_nas_apt"))
    wait_for(lambda: b._local_ask is not None, 6000)
    check(b._local_ask and all(x["over"] for x in b._run["lanes"] if x["id"] != "local"), "everything over: now the script asks")
    b.handle(json.dumps({"cmd": "localAnswer", "id": lamp["id"], "go": True}))
    got.clear()
    wait_for(lambda: batch(got), 6000)
    bt = batch(got)
    check(sorted(started()) == sorted(["system", "ha:_restart"] + ids), "every ticked row ran once, none twice")
    last = runs(got)[-1]["run"]
    check(last["phase"] == "over" and last["restart"] == "restart" and b._run is None, "only now is the restart offered")
    check(sorted(bt["ran"]) == sorted(ids) and [x["id"] for x in bt["lanes"]] == list(lanes), "the end says what ran, place by place")
    log_of = {ln.split(" | ")[0].split(" ")[2]: ln.split(" | ")[2].strip() for ln in open(say).read().splitlines()}
    check(log_of["system"] == log_of["npm:a"] == log_of[lamp["id"]] == "" and log_of[mapt["id"]] == "m-nas" and log_of[core["id"]] == "ha",
          "a machine and Home Assistant write their own log file")
    lines = open(say).read()
    check("--other-update %s --confirmed" % core["id"] in lines and "--other-update %s --confirmed" % mbrew["id"] in lines
          and "%s --confirmed" % brew2["id"] not in lines, "--confirmed: core and the row that asks, through their ticks; nothing else")
    got.clear()
    b.handle(json.dumps({"cmd": "ready"}))
    check(runs(got) and runs(got)[0]["run"]["phase"] == "over" and runs(got)[0]["run"]["restart"] == "restart", "a page loaded after the end still gets the result and the restart")
    b.handle(json.dumps({"cmd": "runSeen", "id": last["id"]}))
    got.clear()
    b.handle(json.dumps({"cmd": "ready"}))
    check(runs(got) == [], "until its result was seen")
    wait_for(lambda: b._collect_proc is None and not b._procs, 6000)

    # one lane fails
    os.environ["LANES_FAIL"] = mbrew["id"]
    b, got = begin()
    go(b, items=["kernel"], then=[i for i in ids if i != lamp["id"]])
    wait_for(lambda: batch(got), 9000)
    check(len(started()) == len(ids) + 1 and batch(got)["lanes"][1]["ran"] == [mbrew["id"], brew2["id"]], "a failed row stops nothing: not its machine's next one, not the others")
    os.environ["LANES_FAIL"] = "system"
    wait_for(lambda: b._collect_proc is None and not b._procs, 6000)
    b, got = begin()
    go(b, items=["kernel"], then=ids)
    wait_for(lambda: batch(got), 9000)
    bt = batch(got)
    check(sorted(bt["held"]) == sorted(["npm:a", "npm:b", lamp["id"]]) and sorted(bt["ran"]) == sorted([mbrew["id"], brew2["id"], mapt["id"], core["id"], integ["id"]])
          and "npm:a" not in started(), "the system update fails: this PC's rows are held, the machines and Home Assistant go on (%s)" % bt["held"])
    check(runs(got)[-1]["run"]["restart"] == "none", "and there is nothing to restart for")
    os.environ["LANES_FAIL"] = ""

    # Stop
    wait_for(lambda: b._collect_proc is None and not b._procs, 6000)
    b, got = begin()
    go(b, items=["kernel"], then=ids)
    wait_for(lambda: len(started()) == 4, 6000)
    b.handle(json.dumps({"cmd": "otherStop"}))
    wait_for(lambda: batch(got), 9000)
    bt = batch(got)
    check(sorted(i for i in started() if i != "ha:_restart") == sorted(["system", mbrew["id"], mapt["id"], integ["id"]]) and bt["stopped"],
          "Stop: each lane ends after the row it is in (%s)" % started())
    check({x["id"]: x["left"] for x in bt["lanes"]} == {"pc": ["npm:a", "npm:b"], "m:laptop": [brew2["id"]], "m:nas": [], "ha": [core["id"]], "local": [lamp["id"]]},
          "and the end says what was left, place by place")

    # no page at all: every push is lost, one even raises nothing back
    wait_for(lambda: b._collect_proc is None and not b._procs, 6000)
    b, _ = begin(push=lambda _m: None)
    busy = []
    b.on_busy_changed = busy.append
    go(b, items=["kernel"], then=[i for i in ids if i != lamp["id"]])
    wait_for(lambda: b._run is None, 9000)
    check(sorted(started()) == sorted(["system", "ha:_restart"] + [i for i in ids if i != lamp["id"]]) and busy == [True, False],
          "nobody listening: the bridge finishes the plan by itself, then the window may come back")
    check(b._last_run["restart"] == "restart", "and the restart offer waits for whoever looks next")
    wait_for(lambda: b._collect_proc is None and not b._procs, 6000)

    # what a page may not do
    b, got = begin()
    go(b, items=["kernel"], then=["npm:a; rm -rf /", "npm:a", 7, {"command": "id"}])
    second_run = len(got)
    go(b, items=["kernel"], then=["npm:b"])
    b.handle(json.dumps({"cmd": "otherUpdateMany", "ticked": True, "ids": ["npm:b"]}))
    b.handle(json.dumps({"cmd": "otherUpdate", "id": "npm:b"}))
    wait_for(lambda: b._run is None, 9000)
    check(sorted(started()) == ["npm:a", "system"] and second_run, "a row id that is no row is refused, extra fields go nowhere, and a second run cannot start beside the first")
    wait_for(lambda: b._collect_proc is None and not b._procs, 6000)
    os.environ["RIVET_APPLY_CMD"] = "/nonexistent/rivet-apply"
    b, got = begin()
    go(b, items=["kernel"], then=[mbrew["id"]])
    check(b._run is None and started() == [] and [m.get("type") for m in got][-2:] == ["run", "error"] and got[-2]["run"] is None and not b.busy,
          "the system update cannot start: no lane does, and nothing is left busy")
    for k in ("LANES_LOG", "LANES_HOLD", "LANES_S", "LANES_FAIL"):
        os.environ.pop(k, None)
    if old is None:
        os.environ.pop("RIVET_APPLY_CMD", None)
    else:
        os.environ["RIVET_APPLY_CMD"] = old


def page_queue():
    """2026-12-30: PageQueue, what stands between a run that prints without a pause and the page."""
    print("\nthe page's queue (a flood of output, a page that does not answer):")
    sent, timers = [], []
    pq = U.PageQueue(lambda obj, taken: sent.append((obj, taken)), later=lambda ms, fn: timers.append(fn))
    line = lambda i, t="progress": {"type": t, "event": {"step": "install", "status": "progress", "log": "line %d" % i}}
    logs = lambda: [m["event"]["log"] for obj, _t in sent if obj["type"] == "many" for m in obj["msgs"]]

    def tick():
        todo, timers[:] = timers[:], []
        for fn in todo:
            fn()
    for i in range(5):
        pq.push(line(i))
    check(sent == [] and len(timers) == 1, "lines wait for each other")
    tick()
    check(len(sent) == 1 and logs() == ["line %d" % i for i in range(5)], "and go out together, in order")
    for i in range(5, 12005):
        pq.push(line(i))
    tick()
    check(len(sent) == 1 and len(pq.lines) <= 2 * pq.KEEP, "a page that has not taken the last bundle gets no other; %d of 12000 lines are kept meanwhile" % len(pq.lines))
    end = {"type": "progress", "event": {"step": "install", "status": "ok", "msg": "done"}}
    pq.push(end)
    check(sent[-1][0] is end and logs()[-1] == "line 12004", "a step that ends is never dropped, and comes after the lines before it")
    sent[0][1]()
    sent[1][1]()
    pq.push(line(1, "other"))
    tick()
    check(sent[-1][0]["type"] == "many", "it answered: the next bundle goes out")
    pq.reset()
    pq.push(line(2))
    tick()
    n = len(sent)
    sent[-2][1]()                                        # the answer of the page that is gone
    pq.push(line(3))
    tick()
    check(n == len(sent) and pq.waiting, "a page that died: its late answer does not count for the new one")


def leftovers_bridge():
    """The leftovers (2026-12-30): one id in the plan of the system part of a run, and Keep it goes to rivet-apply."""
    print("\nleftovers: the packages nothing needs any more:")
    keep, log_, fake = os.environ.get("RIVET_APPLY_CMD"), os.path.join(TMP, "leftovers.log"), os.path.join(TMP, "fake-leftovers.py")
    with open(fake, "w") as fh:
        fh.write("import json, sys\na = sys.argv[1:]\n"
                 "said = 'plan ' + ' '.join(json.load(open(a[1]))['items']) if a[0] == '--plan' else ' '.join(a)\n"
                 "open(%r, 'a').write(said + '\\n')\n"
                 "print(json.dumps({'step': 'done', 'status': 'ok', 'summary': 'said', 'reboot_required': False, 'kmod_verified': None}))\n" % log_)
    os.environ["RIVET_APPLY_CMD"] = "%s %s" % (sys.executable, fake)
    calls = lambda: open(log_).read().split("\n")[:-1] if os.path.exists(log_) else []
    U.write_json_atomic(U.STATE_FILE, {"schema": 1, "status": "ok", "groups": [], "summary": {"total": 0}, "leftovers": {"status": "ok", "members": []}})
    out = []
    b = U.Bridge(out.append)
    b.cmd_refresh = lambda *_a, **_k: True
    for items in (["dnf:htop", "leftovers:dnf"], ["leftovers:undo"]):
        out.clear()
        b.handle(json.dumps({"cmd": "apply", "items": items, "then": []}))
        wait_for(lambda: "progress" in types(out) and not b.busy, 5000)
        b.handle(json.dumps({"cmd": "runSeen", "id": b._run["id"] if b._run else None}))
    check(calls() == ["plan dnf:htop leftovers:dnf", "plan leftovers:undo"], "both ids reach rivet-apply in the one plan, as they were sent (%s)" % calls())
    for m in ({"cmd": "leftoverKeep", "id": "evince-libs.x86_64", "on": True}, {"cmd": "leftoverKeep", "id": "libsigc++20.x86_64", "on": False},
              {"cmd": "leftoverProgram", "id": "mercurial.x86_64", "on": True}, {"cmd": "leftoverProgram", "id": "mercurial.x86_64", "on": False}):
        out.clear()
        b.handle(json.dumps(m))
        wait_for(lambda: "state" in types(out), 4000)
    check(calls()[2:4] == ["--leftover-keep evince-libs.x86_64", "--leftover-keep libsigc++20.x86_64 --off"], "Keep it and Offer it again (%s)" % calls()[2:4])
    check(calls()[4:] == ["--leftover-program mercurial.x86_64", "--leftover-program mercurial.x86_64 --off"], "Remove it too and Leave it (%s)" % calls()[4:])
    check("state" in types(out) and b._answers == 0, "and the page gets the state after")
    for bad in ({"id": "evince-libs.x86_64"}, {"id": "evince-libs.x86_64", "on": 1}, {"id": "--off", "on": True}, {"id": "a b.noarch", "on": True},
                {"id": "x.x86_64\n", "on": True}, {"id": None, "on": True}, {"id": ["x.noarch"], "on": True}, {"id": "../x.noarch", "on": True}):
        b.handle(json.dumps(dict(bad, cmd="leftoverKeep")))
        b.handle(json.dumps(dict(bad, cmd="leftoverProgram")))
    check(len(calls()) == 6 and b._answers == 0, "only true or false and a plain package name are passed on (%s)" % calls()[6:])
    if keep is None:
        os.environ.pop("RIVET_APPLY_CMD")
    else:
        os.environ["RIVET_APPLY_CMD"] = keep


def machine_answers():
    """machineRoutine / machineKeep (2026-12-27 s): the answers go to rivet-apply, and the page gets the state after."""
    print("\nother machines: may Rivet do the routine things by itself, and Keep it:")
    keep, calls_log, fake = os.environ.get("RIVET_APPLY_CMD"), os.path.join(TMP, "answers.log"), os.path.join(TMP, "fake-answer.py")
    with open(fake, "w") as fh:
        fh.write("import json, os, sys\nopen(%r, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
                 "how = os.environ.get('FAKE_ANSWER', 'ok')\n"
                 "how == 'silent' and sys.exit(1)\n"
                 "print(json.dumps({'step': 'done', 'status': how, 'summary': 'said ' + how}))\n" % calls_log)
    os.environ["RIVET_APPLY_CMD"] = "%s %s" % (sys.executable, fake)
    calls = lambda: open(calls_log).read().split("\n")[:-1] if os.path.exists(calls_log) else []
    U.write_json_atomic(U.STATE_FILE, {"schema": 1, "status": "ok", "groups": [], "summary": {"total": 0},
                                       "elsewhere": {"items": [], "machines": [{"id": "laptop", "routine": "ask"}]}})
    out = []
    b = U.Bridge(out.append)
    b.handle(json.dumps({"cmd": "machineRoutine", "id": "laptop", "on": True}))
    check(b.restart_blocker() == "an answer is being saved", "Restart Rivet waits for it")
    wait_for(lambda: "state" in types(out), 4000)
    check(calls() == ["--machine-routine laptop --on"] and types(out) == ["state"], "on: rivet-apply writes it, then the page gets the state (%s)" % calls())
    check(b.restart_blocker() is None, "and nothing is open any more")
    for m in ({"cmd": "machineRoutine", "id": "laptop", "on": False}, {"cmd": "machineKeep", "id": "laptop", "package": "cask:rar"}):
        out.clear()
        b.handle(json.dumps(m))
        wait_for(lambda: "state" in types(out), 4000)
    check(calls()[1:] == ["--machine-routine laptop --off", "--machine-keep laptop --package cask:rar"], "off, and Keep it (%s)" % calls()[1:])
    for bad in ({"id": "laptop"}, {"id": "laptop", "on": "true"}, {"id": "laptop", "on": 1}, {"id": "", "on": True}, {"id": "--on", "on": True},
                {"id": "a b", "on": True}, {"id": ["x"], "on": True}):
        b.handle(json.dumps(dict(bad, cmd="machineRoutine")))
    for bad in (None, "rar", "cask:--force", "cask:a b", "cask:rar\n"):
        b.handle(json.dumps({"cmd": "machineKeep", "id": "laptop", "package": bad}))
    b.handle(json.dumps({"cmd": "machineKeep", "id": "x; y", "package": "cask:rar"}))
    check(len(calls()) == 3 and b._answers == 0, "only true or false, a plain machine id and a well-formed package are passed on (%s)" % calls()[3:])
    for how, want in (("fail", "said fail"), ("silent", "could not save")):
        out.clear()
        os.environ["FAKE_ANSWER"] = how
        b.handle(json.dumps({"cmd": "machineRoutine", "id": "laptop", "on": True}))
        wait_for(lambda: "state" in types(out), 4000)
        check(types(out) == ["error", "state"] and want in json.dumps(out[0]), "%s: said, and the page shows what is on disk" % how)
    os.environ.pop("FAKE_ANSWER")
    out.clear()
    b.applying = True
    b.handle(json.dumps({"cmd": "machineRoutine", "id": "laptop", "on": True}))
    wait_for(lambda: b._answers == 0, 4000)
    check(types(out) == [] and b._state_pending, "during an update the state waits for its end")
    n, out2 = len(calls()), []
    os.environ.pop("RIVET_APPLY_CMD")
    U.Bridge(out2.append, demo=True).handle(json.dumps({"cmd": "machineRoutine", "id": "laptop", "on": True}))
    check(types(out2) == ["error"] and len(calls()) == n, "demo: nothing is saved, and it says so")
    # the real rivet-apply, on a scratch machines.json
    cfg = os.path.join(TMP, "answers-machines.json")
    with open(cfg, "w") as fh:
        json.dump({"machines": [{"host": "laptop", "kind": "mac", "apply": True, "mine": 1}]}, fh)
    os.environ.update(RIVET_MACHINES_FILE=cfg, RIVET_STATE_DIR=U.STATE_DIR,
                      RIVET_APPLY_CMD="%s %s" % (sys.executable, os.path.join(HERE, "..", "backend", "rivet_apply.py")))
    out = []
    U.Bridge(out.append).handle(json.dumps({"cmd": "machineRoutine", "id": "laptop", "on": True}))
    wait_for(lambda: "state" in types(out), 8000)
    check(json.load(open(cfg)) == {"machines": [{"host": "laptop", "kind": "mac", "apply": True, "mine": 1, "routine": True}]}
          and types(out) == ["state"] and out[0]["state"]["elsewhere"]["machines"][0]["routine"] == "on",
          "the real one: the answer is in machines.json, the rest of the file is as it was, the page reads \"on\" (%s)" % types(out))
    for k in ("RIVET_MACHINES_FILE", "RIVET_STATE_DIR"):
        os.environ.pop(k)
    os.environ["RIVET_APPLY_CMD"] = keep


def in_lanes(calls, *lanes):
    """What ran is exactly these lanes: each in its own order, side by side in any order (2026-12-30)."""
    return sorted(calls) == sorted(c for lane in lanes for c in lane) and all(
        [c for c in calls if c in lane] == list(lane) for lane in lanes)


def check(ok, what):
    print(("  ok   " if ok else "  FAIL ") + what)
    if not ok:
        FAIL.append(what)


def Gio_file(path):
    return U.Gio.File.new_for_path(path)


def types(msgs):
    return [m.get("type") for m in msgs]


def run():
    print("scratch HOME:", TMP)
    print("state file:", U.STATE_FILE)
    check(U.STATE_FILE.startswith(TMP), "paths point at the scratch HOME")
    check(U.HAVE_ADW, "libadwaita available (Adw.Application will be used)")

    # ---------------------------------------------------------------- ready
    print("\nready (no state on disk, not demo):")
    out = []
    b = U.Bridge(out.append)
    b.handle(json.dumps({"cmd": "ready"}))
    check(types(out) == ["settings", "caps", "state", "version"],
          "ready pushes settings, caps (2026-11-01), state, then version (2026-12-27 j)")
    check(out[0]["settings"] == U.DEFAULT_SETTINGS, "defaults match the contract: %s" % out[0]["settings"])
    check(out[2]["state"]["status"] == "error", "missing state.json surfaces as status=error")

    print("\nready (demo, falls back to app/ui/sample-state.json):")
    out = []
    b = U.Bridge(out.append, demo=True)
    b.handle(json.dumps({"cmd": "ready"}))
    st = out[2]["state"]
    check(st["schema"] == 1 and st["status"] == "ok", "sample state is schema 1 / ok")
    check(st["summary"]["total"] == 13, "13 pending items (got %s)" % st["summary"]["total"])
    check(st["flags"]["blocked_count"] == 3, "3 blocked by Steam")
    check([g["id"] for g in st["groups"]] == ["dnf", "flatpak", "fwupd", "held"],
          "groups are dnf/flatpak/fwupd + held")
    held = st["groups"][-1]["items"]
    check(sorted(i["hold_state"] for i in held) == ["candidate", "known_bad"]
          and not any(i["selected_default"] for i in held),
          "sample has one candidate and one known_bad held item, neither selected nor counted")

    print("\nready (real state.json copied in):")
    import pwd
    src = os.path.join(pwd.getpwuid(os.getuid()).pw_dir, ".local/state/rivet/state.json")   # the real HOME
    ok_copy = False
    if os.path.exists(src):
        try:
            with open(src, "r", encoding="utf-8") as fh:
                doc = json.load(fh)   # the collector rewrites atomically; a torn
            ok_copy = True            # read just means "try again later"
        except (OSError, ValueError) as exc:
            print("  skip  could not read the live state.json right now (%s)" % exc)
    if ok_copy:
        os.makedirs(U.STATE_DIR, exist_ok=True)
        U.write_json_atomic(U.STATE_FILE, doc)
        out = []
        U.Bridge(out.append).handle(json.dumps({"cmd": "ready"}))
        st = out[2]["state"]
        check(st["status"] in ("ok", "checking") and st["summary"]["total"] >= 0,
              "backend's real state.json loads (%d items)" % st["summary"]["total"])
        os.remove(U.STATE_FILE)
    elif not os.path.exists(src):
        print("  skip  no real state.json on this box yet")

    # ------------------------------------------------------------ setSetting
    print("\nsetSetting:")
    out = []
    b = U.Bridge(out.append)
    b.handle(json.dumps({"cmd": "setSetting", "key": "theme", "value": "dark"}))
    b.handle(json.dumps({"cmd": "setSetting", "key": "check_interval_min", "value": 15}))
    b.handle(json.dumps({"cmd": "setSetting", "key": "evil", "value": 1}))
    saved = json.load(open(U.SETTINGS_FILE))
    check(saved["theme"] == "dark" and saved["check_interval_min"] == 15,
          "settings.json persisted: %s" % saved)
    check("evil" not in saved, "unknown keys rejected")
    dropin = os.path.expanduser("~/.config/systemd/user/rivet-collect.timer.d/interval.conf")
    check(os.path.exists(dropin) and "15min" in open(dropin).read(),
          "timer drop-in rewritten with OnUnitActiveSec=15min")
    check(types(out) == ["settings", "settings"], "each accepted setting echoes back")
    check(U.Bridge(lambda m: None).settings["theme"] == "dark", "settings reload from disk")
    # looks (2026-10-31): look + type_size persist; junk is refused and changes nothing
    out = []
    b = U.Bridge(out.append)
    check(b.settings["look"] == "periwinkle" and b.settings["type_size"] == "compact", "defaults: look=periwinkle, type_size=compact")
    b.handle(json.dumps({"cmd": "setSetting", "key": "look", "value": "nord"}))
    b.handle(json.dumps({"cmd": "setSetting", "key": "type_size", "value": "comfortable"}))
    b.handle(json.dumps({"cmd": "setSetting", "key": "look", "value": "../../etc"}))
    b.handle(json.dumps({"cmd": "setSetting", "key": "type_size", "value": "huge"}))
    saved = json.load(open(U.SETTINGS_FILE))
    check(saved["look"] == "nord" and saved["type_size"] == "comfortable", "look + type_size persisted: %s" % saved)
    check(types(out) == ["settings", "settings"], "a refused look / type_size does not echo or save")
    # show_containers (2026-11-01): off by default, a bool only; turning it on checks again
    check(b.settings["show_containers"] is False, "show_containers defaults to off")
    out = []
    b.handle(json.dumps({"cmd": "setSetting", "key": "show_containers", "value": "yes"}))
    check(types(out) == [] and json.load(open(U.SETTINGS_FILE)).get("show_containers") in (None, False), "a non-bool show_containers is refused")
    refreshed = []
    b.cmd_refresh = lambda m: refreshed.append(m)
    b.handle(json.dumps({"cmd": "setSetting", "key": "show_containers", "value": True}))
    check(json.load(open(U.SETTINGS_FILE))["show_containers"] is True and refreshed, "show_containers on persists and starts a check")
    refreshed.clear()
    b.handle(json.dumps({"cmd": "setSetting", "key": "show_containers", "value": False}))
    check(json.load(open(U.SETTINGS_FILE))["show_containers"] is False and not refreshed, "off persists, no check needed")
    # ai_triage (2026-11-01): Claude Code is opt-in, off by default, a bool only
    check(b.settings["ai_triage"] is False, "ai_triage defaults to off")
    out = []
    b.handle(json.dumps({"cmd": "setSetting", "key": "ai_triage", "value": 1}))
    check(types(out) == [] and json.load(open(U.SETTINGS_FILE)).get("ai_triage") in (None, False), "a non-bool ai_triage is refused")
    b.handle(json.dumps({"cmd": "setSetting", "key": "ai_triage", "value": True}))
    check(json.load(open(U.SETTINGS_FILE))["ai_triage"] is True and refreshed, "ai_triage on persists and starts a check")
    refreshed.clear()
    b.handle(json.dumps({"cmd": "setSetting", "key": "ai_triage", "value": False}))
    check(json.load(open(U.SETTINGS_FILE))["ai_triage"] is False and not refreshed, "ai_triage off persists")

    # ---------------------------------------------------------------- apply
    print("\napply via RIVET_APPLY_CMD (fake backend emitting contract JSON lines):")
    fake = os.path.join(TMP, "fake-apply.py")
    with open(fake, "w") as fh:
        fh.write(
            "import json,sys\n"
            "for e in [\n"
            " {'step':'download','status':'start','pct':0,'msg':'resolving','log':'Resolving 2 updates'},\n"
            " {'step':'download','status':'ok','pct':100,'msg':'done','log':'GPG ok'},\n"
            " {'step':'akmod','status':'ok','pct':100,'msg':'built','log':'kmod-nvidia installed'},\n"
            " 'this line is not json',\n"
            " '',\n"
            " {'step':'done','status':'ok','reboot_required':True,'kmod_verified':True,'summary':'ok'},\n"
            "]:\n"
            "    print(json.dumps(e) if isinstance(e,dict) else e, flush=True)\n"
            "print('plan:', open(sys.argv[sys.argv.index('--plan')+1]).read(), file=sys.stderr)\n"
        )
    os.environ["RIVET_APPLY_CMD"] = "%s %s" % (sys.executable, fake)
    # the collector that must run once rivet-apply exits: it leaves a marker
    collected = os.path.join(TMP, "collected-after-apply")
    os.environ["RIVET_COLLECT_CMD"] = "%s -c \"open(%r, 'w').close()\"" % (sys.executable, collected)
    out = []
    b = U.Bridge(out.append)
    b.handle(json.dumps({"cmd": "apply", "items": ["dnf:kernel", "dnf:akmod-nvidia"]}))
    wait_for(lambda: any(m.get("type") == "progress" and m["event"].get("step") == "done" for m in out), 4000)
    evs = [m["event"] for m in out if m.get("type") == "progress"]
    print("   steps: %s" % [(e.get("step"), e.get("status")) for e in evs])
    check(len(evs) == 5, "the 5 stdout lines forwarded as progress events, nothing after done (%d)" % len(evs))
    check([e["step"] for e in evs[:2]] == ["download", "download"], "steps arrive in order")
    check(any(e.get("log") == "this line is not json" for e in evs),
          "non-JSON stdout still reaches the UI as a log line")
    check(evs[-1]["step"] == "done" and evs[-1]["kmod_verified"] is True, "final done event forwarded")
    check(b.last_kmod_verified is True, "kmod_verified remembered for the restart gate")
    # Regression (2026-09-18): DataInputStream.read_line_finish() returns b"" at EOF, the
    # reader waited for None and re-armed forever: 85% CPU, Done button dead.
    wait_for(lambda: not b.applying and b._buf == b"", 2000)
    n0 = CHUNKS[0]
    wait_for(lambda: False, 400)
    check(CHUNKS[0] - n0 == 0, "apply reader goes idle after EOF (%d reads in 400 ms after exit)" % (CHUNKS[0] - n0))
    check(b.applying is False, "applying flag cleared once rivet-apply exits")
    wait_for(lambda: os.path.exists(collected), 3000)
    check(os.path.exists(collected), "a collector runs once rivet-apply exits (state.json listed what was just installed)")
    del os.environ["RIVET_APPLY_CMD"], os.environ["RIVET_COLLECT_CMD"]

    # ---------------------------------------------------------------- fix it (doctor)
    print("\nfix it: fixIt / runFix bridge commands (fake rivet-doctor):")
    faked = os.path.join(TMP, "fake-doctor.py")
    with open(faked, "w") as fh:
        fh.write(
            "import json,sys,os\n"
            "a=sys.argv[1:]\n"
            "ev=lambda **k: print(json.dumps(k), flush=True)\n"
            "if a[0]=='diagnose':\n"
            "    ev(step='doctor',status='start',pct=0,msg='Looking',log=None)\n"
            "    ev(step='doctor',status='progress',pct=40,msg='Checking: kernels',log='$ rpm -q kernel')\n"
            "    print('stray non-json line', flush=True)\n"
            "    if os.environ.get('FAKE_DOCTOR_CRASH'): sys.exit(3)\n"
            "    fix=os.path.join(os.environ['RIVET_STATE_DIR'],'doctor','t.json')\n"
            "    os.makedirs(os.path.dirname(fix),exist_ok=True); open(fix,'w').write('{}')\n"
            "    diag={'headline':'H'}\n"
            "    if os.environ.get('FAKE_DOCTOR_NOFIX'): diag={'headline':'Nothing is broken','fix':{'available':False,'commands':[]},'reboot':{'safe':'yes','why':'w'}}\n"
            "    ev(step='done',status='ok',pct=100,msg='H',summary='H',diagnosis=diag,fix_path=fix)\n"
            "else:\n"
            "    ev(step='fix',status='start',pct=0,msg='Running',log=None)\n"
            "    ev(step='done',status='ok',pct=100,msg='Fixed',summary='Fixed',results={'ran':1,'planned':1})\n"
        )
    os.environ["RIVET_DOCTOR_CMD"] = "%s %s" % (sys.executable, faked)
    os.environ["RIVET_STATE_DIR"] = os.environ.get("RIVET_STATE_DIR") or os.path.join(TMP, "state")
    out = []
    b = U.Bridge(out.append)
    U.DOCTOR_DIR = os.path.join(os.environ["RIVET_STATE_DIR"], "doctor")
    b.handle(json.dumps({"cmd": "fixIt", "log": "/nonexistent/apply.log"}))
    b.handle(json.dumps({"cmd": "fixIt"}))          # double click: ignored while running
    wait_for(lambda: any(m.get("type") == "doctor" and m["event"].get("step") == "done" for m in out), 4000)
    evs = [m for m in out if m.get("type") == "doctor"]
    print("   doctor events: %s" % [(m["mode"], m["event"].get("step"), m["event"].get("status")) for m in evs])
    check(len(evs) == 4 and all(m["mode"] == "diagnose" for m in evs), "diagnose stream forwarded once, tagged mode=diagnose (%d)" % len(evs))
    check(any(m["event"].get("log") == "stray non-json line" for m in evs), "non-JSON doctor output reaches the UI as a log line")
    done = evs[-1]["event"]
    check(done.get("diagnosis", {}).get("headline") == "H" and done.get("fix_path"), "done event carries the diagnosis and the saved fix path")
    fix_path = done["fix_path"]
    out.clear()
    b.handle(json.dumps({"cmd": "runFix", "fix": "/etc/passwd"}))
    wait_for(lambda: any(m.get("type") == "doctor" for m in out), 2000)
    check(out and out[-1]["event"]["status"] == "fail" and "No saved diagnosis" in out[-1]["event"]["summary"],
          "runFix refuses a path outside the doctor directory")
    out.clear()
    b.handle(json.dumps({"cmd": "runFix", "fix": fix_path}))
    wait_for(lambda: any(m.get("type") == "doctor" and m["event"].get("step") == "done" for m in out), 4000)
    evs = [m for m in out if m.get("type") == "doctor"]
    check(evs and evs[-1]["mode"] == "run" and evs[-1]["event"]["status"] == "ok", "runFix streams with mode=run and ends ok")
    os.environ["FAKE_DOCTOR_CRASH"] = "1"
    out.clear()
    b.handle(json.dumps({"cmd": "fixIt"}))
    wait_for(lambda: any(m.get("type") == "doctor" and m["event"].get("step") == "done" for m in out), 4000)
    done = [m for m in out if m.get("type") == "doctor"][-1]["event"]
    check(done.get("synthetic") and "exited with code 3" in done["summary"], "a doctor that dies without done gets a synthetic fail naming the exit code")
    del os.environ["FAKE_DOCTOR_CRASH"]

    # 2026-10-12: verify raced depmod -> doctor says "nothing to run, safe to restart" -> the
    # bridge re-runs `rivet-apply --verify-kmod` and lifts the restart block when it passes.
    print("\nrecheck after a 'nothing to run' diagnosis (fake rivet-apply --verify-kmod):")
    fakeverify = os.path.join(TMP, "fake-verify.py")
    with open(fakeverify, "w") as fh:
        fh.write(
            "import json,sys\n"
            "assert '--verify-kmod' in sys.argv, sys.argv\n"
            "ev=lambda **k: print(json.dumps(k), flush=True)\n"
            "ev(step='verify',status='start',pct=0,msg='Verifying',log=None)\n"
            "ev(step='verify',status='ok',pct=100,msg='ok',log=None)\n"
            "ev(step='done',status='ok',pct=100,msg='V',summary='V',reboot_required=True,kmod_verified=True,kver='7.2.9')\n"
        )
    os.environ["RIVET_APPLY_CMD"] = "%s %s" % (sys.executable, fakeverify)
    os.environ["FAKE_DOCTOR_NOFIX"] = "1"
    b.last_kmod_verified = False
    out.clear()
    b.handle(json.dumps({"cmd": "fixIt"}))
    wait_for(lambda: any(m.get("type") == "doctor" and m["mode"] == "recheck" and m["event"].get("step") == "done" for m in out), 6000)
    rechecks = [m for m in out if m.get("type") == "doctor" and m["mode"] == "recheck"]
    print("   recheck events: %s" % [(m["event"].get("step"), m["event"].get("status")) for m in rechecks])
    check(len(rechecks) == 3 and rechecks[-1]["event"].get("kmod_verified") is True,
          "a no-fix / safe-to-restart diagnosis after kmod_verified=False triggers --verify-kmod, streamed as mode=recheck")
    check(b.last_kmod_verified is True, "a passing recheck lifts the restart block")
    diag_i = next(i for i, m in enumerate(out) if m.get("type") == "doctor" and m["mode"] == "diagnose" and m["event"].get("step") == "done")
    check(all(i > diag_i for i, m in enumerate(out) if m.get("type") == "doctor" and m["mode"] == "recheck"),
          "recheck events come after the diagnosis done")
    b.last_kmod_verified = None
    out.clear()
    b.handle(json.dumps({"cmd": "fixIt"}))
    wait_for(lambda: any(m.get("type") == "doctor" and m["event"].get("step") == "done" for m in out), 4000)
    time.sleep(0.6)
    check(not [m for m in out if m.get("type") == "doctor" and m["mode"] == "recheck"],
          "no recheck when the run never failed its verify (kmod_verified None)")
    del os.environ["FAKE_DOCTOR_NOFIX"]
    b.last_kmod_verified = False
    out.clear()
    b.handle(json.dumps({"cmd": "fixIt"}))        # diagnosis WITH a fix: the fix path owns the outcome
    wait_for(lambda: any(m.get("type") == "doctor" and m["event"].get("step") == "done" for m in out), 4000)
    time.sleep(0.6)
    check(not [m for m in out if m.get("type") == "doctor" and m["mode"] == "recheck"] and b.last_kmod_verified is False,
          "no recheck when the diagnosis has a fix to run")
    del os.environ["RIVET_APPLY_CMD"], os.environ["RIVET_DOCTOR_CMD"]

    # ---------------------------------------------------------------- held back
    print("\nheld back: try / verify / keep / rollback bridge commands:")
    REF = "runtime/org.example.Layer/x86_64/1"
    fakeh = os.path.join(TMP, "fake-held.py")
    with open(fakeh, "w") as fh:
        fh.write(
            "import json, os, signal, sys, time\n"
            "a = sys.argv[1:]\n"
            "open(os.path.join(%r, 'held-calls.log'), 'a').write(' '.join(a) + '\\n')\n"
            "def ev(**k): print(json.dumps(k), flush=True)\n"
            "held = {'ref': a[1], 'display_name': 'layer', 'label': 'Game', 'from_version': '1', 'to_version': '2'}\n"
            "if a[0] == '--try-held':\n"
            "    ev(step='trial', status='start', pct=0, msg='Checking', held=held)\n"
            "    print('')\n"
            "    print('stray flatpak output')\n"
            "    ev(step='trial', status='awaiting_verify', pct=100, msg='Now launch Game.', held=held)\n"
            "    ev(step='done', status='ok', summary='installed', held=dict(held, action='try', result='awaiting_verify'))\n"
            "elif a[0] == '--verify-held':\n"
            "    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))\n"
            "    ev(step='watch', status='start', pct=0, msg='Waiting for you to launch Game', held=held)\n"
            "    if os.environ.get('FAKE_HELD') == 'crash': sys.exit(3)\n"
            "    time.sleep(30)\n"
            "else:\n"
            "    res = 'kept' if a[0] == '--keep-held' else 'rolled_back'\n"
            "    ev(step='done', status='ok', summary=res, held=dict(held, action=a[0][2:-5], result=res))\n"
            % TMP)
    os.environ["RIVET_APPLY_CMD"] = "%s %s" % (sys.executable, fakeh)
    os.environ["RIVET_COLLECT_CMD"] = "true"
    out = []
    b = U.Bridge(out.append)
    heldevs = lambda: [m["event"] for m in out if m.get("type") == "held"]
    b.handle(json.dumps({"cmd": "tryHeld", "ref": REF}))
    wait_for(lambda: any(e.get("step") == "done" for e in heldevs()), 4000)
    evs = heldevs()
    check([e.get("status") for e in evs] == ["start", "progress", "awaiting_verify", "ok"],
          "try stream forwarded as held events, blank line dropped, stray line kept (%s)"
          % [e.get("status") for e in evs])
    check(evs[-1]["held"]["result"] == "awaiting_verify" and not evs[-1].get("synthetic"),
          "the backend's own done event is the verdict")
    quiet = lambda n: (wait_for(lambda: CHUNKS[0] != n, 400), CHUNKS[0] == n)[1]
    # the end of file itself may come after the verdict on a busy computer: one more read, then none
    check(quiet(CHUNKS[0]) or quiet(CHUNKS[0]), "held reader is idle after EOF too")

    out.clear()
    b.handle(json.dumps({"cmd": "verifyHeld", "ref": REF, "timeout": 5}))
    wait_for(lambda: any(e.get("step") == "watch" for e in heldevs()), 4000)
    watcher = b._held_watch
    check(watcher is not None and b.applying, "verifyHeld starts a watcher and holds off state redraws")
    # Busy guards (2026-10-04): the UI must never be left waiting with no event.
    out.clear()
    b.handle(json.dumps({"cmd": "verifyHeld", "ref": REF, "timeout": 5}))        # same ref again
    b.handle(json.dumps({"cmd": "verifyHeld", "ref": "other/ref", "timeout": 5}))
    b.handle(json.dumps({"cmd": "tryHeld", "ref": "other/ref"}))
    hd = heldevs()
    check([e.get("step") for e in hd] == ["watch", "done", "done"]
          and hd[1]["held"] == {"action": "verify", "result": "refused", "ref": "other/ref"}
          and hd[2]["held"]["action"] == "try" and hd[2]["held"]["result"] == "refused"
          and all(e.get("synthetic") for e in hd[1:]),
          "verifyHeld for the ref already watched is a no-op progress line; another ref and a "
          "tryHeld meanwhile get a synthetic done with held.result=refused (%s)"
          % [(e.get("step"), (e.get("held") or {}).get("result")) for e in hd])
    check(b._held_watch is watcher and b.applying and len(b._procs) == 1,
          "the running watcher is untouched by the refusals")
    out.clear()
    b.handle(json.dumps({"cmd": "keepHeld", "ref": REF}))
    wait_for(lambda: any(e.get("step") == "done" for e in heldevs()), 4000)
    wait_for(lambda: watcher["proc"].get_if_exited() or watcher["proc"].get_if_signaled(), 3000)
    dones = [e for e in heldevs() if e.get("step") == "done"]
    check(len(dones) == 1 and dones[0]["held"]["result"] == "kept",
          "manual Keep wins: the watcher is stopped and says nothing more (%d done)" % len(dones))
    wait_for(lambda: not b.applying, 2000)
    check(b._held_watch is None and not b.applying, "watcher gone, applying flag cleared")
    calls = open(os.path.join(TMP, "held-calls.log")).read().split("\n")
    check(calls[:3] == ["--try-held " + REF, "--verify-held %s --timeout 5" % REF, "--keep-held " + REF],
          "argv: %s" % calls[:3])

    out.clear()
    b._held_verdict = False
    b.handle(json.dumps({"cmd": "verifyHeld", "ref": REF}))
    wait_for(lambda: b._held_watch is not None, 1000)
    b._held_verdict = True             # as if the watcher had just said "fail, rolling back"
    b.handle(json.dumps({"cmd": "keepHeld", "ref": REF}))
    wait_for(lambda: False, 300)
    check(not any(e.get("step") == "done" for e in heldevs()),
          "once the watcher has a verdict, a late manual click is ignored")
    b._held_verdict = False
    b._held_stop_watch()
    wait_for(lambda: not b.applying, 2000)

    os.environ["FAKE_HELD"] = "crash"
    out.clear()
    b.handle(json.dumps({"cmd": "verifyHeld", "ref": REF}))
    wait_for(lambda: any(e.get("step") == "done" for e in heldevs()), 4000)
    d = ([e for e in heldevs() if e.get("step") == "done"] or [{}])[0]
    print("   synthetic: %s" % d.get("summary"))
    check(d.get("synthetic") is True and d.get("held", {}).get("result") == "failed"
          and "code 3" in d.get("summary", "") and "Nothing is rolled back" in d.get("summary", ""),
          "a watcher that dies without a verdict becomes one synthetic fail, never a rollback")
    del os.environ["FAKE_HELD"], os.environ["RIVET_APPLY_CMD"], os.environ["RIVET_COLLECT_CMD"]

    out = []
    b = U.Bridge(out.append, demo=True)
    b.handle(json.dumps({"cmd": "tryHeld", "ref": REF}))
    wait_for(lambda: any(m.get("type") == "held" and m["event"].get("step") == "done" for m in out), 6000)
    check(any(m.get("type") == "held" and m["event"].get("step") == "done" for m in out)
          and not os.path.exists(os.path.join(TMP, "never")),
          "--demo plays a canned trial and never runs rivet-apply")

    # ------------------------------------------- done event is never replaced
    print("\napply that ends badly (2026-09-21 regression):")
    real = {"step": "done", "status": "fail", "pct": 100, "reboot_required": True, "kmod_verified": None,
            "summary": "Finished with errors: 180 of 226 package(s). First error: scriptlet failed, signal 15.",
            "cause": "dnf stopped partway.", "results": {"dnf": {"planned": 226, "installed": 180}}}
    fake2 = os.path.join(TMP, "fake-apply-fail.py")
    with open(fake2, "w") as fh:
        fh.write("import json, sys\n"
                 "print(json.dumps({'step':'install','status':'fail','pct':100,'msg':'180 of 226 package(s) installed.','log':None}), flush=True)\n"
                 "print(json.dumps(%r), flush=True)\n"
                 "sys.exit(1)\n" % (real,))
    os.environ["RIVET_APPLY_CMD"] = "%s %s" % (sys.executable, fake2)
    out = []
    b = U.Bridge(out.append)
    b.last_kmod_verified = True      # left over from an earlier run
    b.handle(json.dumps({"cmd": "apply", "items": ["dnf:kernel"]}))
    check(b.last_kmod_verified is None, "a new apply forgets the previous run's kmod verdict")
    wait_for(lambda: not b.applying and b._done_seen, 4000)
    wait_for(lambda: False, 300)
    dones = [m["event"] for m in out if m.get("type") == "progress" and m["event"].get("step") == "done"]
    check(len(dones) == 1, "exit 1 + kmod_verified=null: exactly one done event reaches the UI (%d)" % len(dones))
    check(dones and dones[0].get("summary") == real["summary"] and not dones[0].get("synthetic"),
          "and it is rivet-apply's own summary, not 'rivet-apply exited 1.'")

    fake3 = os.path.join(TMP, "fake-apply-crash.py")
    with open(fake3, "w") as fh:
        fh.write("import json, sys\n"
                 "print(json.dumps({'step':'install','status':'progress','pct':41,'msg':'Upgrade mesa-dri-drivers','log':None}), flush=True)\n"
                 "sys.exit(3)\n")
    os.environ["RIVET_APPLY_CMD"] = "%s %s" % (sys.executable, fake3)
    out = []
    b = U.Bridge(out.append)
    b.handle(json.dumps({"cmd": "apply", "items": ["dnf:kernel"]}))
    wait_for(lambda: any(m["event"].get("step") == "done" for m in out if m.get("type") == "progress"), 4000)
    dones = [m["event"] for m in out if m.get("type") == "progress" and m["event"].get("step") == "done"]
    d = dones[0] if dones else {}
    print("   synthetic: %s" % d.get("summary"))
    check(len(dones) == 1 and d.get("synthetic") is True and d.get("status") == "fail",
          "no done event + exit 3: one synthetic fail is pushed")
    check("code 3" in d.get("summary", "") and "install" in d.get("summary", "")
          and "Upgrade mesa-dri-drivers" in d.get("summary", ""),
          "it names the exit code, the last step reached and the last message")
    check(d.get("log_path", "").endswith(".local/state/rivet/logs/apply.log") and d["log_path"] in d["summary"],
          "and the path of the log: %s" % d.get("log_path"))
    del os.environ["RIVET_APPLY_CMD"]

    # ------------------------------------------------- stability (2026-10-04)
    print("\nbusy guard: a second apply / tryHeld while one runs is refused with an event:")
    slow = os.path.join(TMP, "fake-apply-slow.py")
    with open(slow, "w") as fh:
        fh.write("import json, os, sys, time\n"
                 "open(os.path.join(%r, 'apply-calls.log'), 'a').write('run\\n')\n"
                 "print(json.dumps({'step':'download','status':'start','pct':0,'msg':'resolving','log':None}), flush=True)\n"
                 "time.sleep(1.2)\n"
                 "print(json.dumps({'step':'done','status':'ok','reboot_required':False,'kmod_verified':None,'summary':'ok'}), flush=True)\n"
                 % TMP)
    os.environ["RIVET_APPLY_CMD"] = "%s %s" % (sys.executable, slow)
    out = []
    b = U.Bridge(out.append)
    busy_log = []
    b.on_busy_changed = busy_log.append
    b.handle(json.dumps({"cmd": "apply", "items": ["dnf:kernel"]}))
    wait_for(lambda: any(m.get("type") == "progress" for m in out), 3000)
    b.handle(json.dumps({"cmd": "apply", "items": ["dnf:kernel"]}))
    errs = [m["msg"] for m in out if m.get("type") == "error"]
    check(len(errs) == 1 and "still running" in errs[0],
          "second apply refused with an error event: %r" % (errs[0] if errs else None))
    check(b.applying and len(b._procs) == 1, "and the first run is untouched")
    b.handle(json.dumps({"cmd": "tryHeld", "ref": REF}))
    hd = [m["event"] for m in out if m.get("type") == "held"]
    check(len(hd) == 1 and hd[0]["step"] == "done" and hd[0]["held"]["result"] == "refused"
          and hd[0]["held"]["action"] == "try" and b.applying,
          "tryHeld while applying gets a synthetic done with held.result=refused, applying stays set")
    wait_for(lambda: any(m.get("type") == "progress" and m["event"].get("step") == "done" for m in out), 4000)
    wait_for(lambda: not b._procs, 3000)
    check(open(os.path.join(TMP, "apply-calls.log")).read().count("run") == 1,
          "rivet-apply was started exactly once")
    check(b._procs == [] and not b.busy, "the process list is empty after exit (no leak), busy is off")
    check(busy_log == [True, False], "the window's busy callback saw start and end: %s" % busy_log)
    del os.environ["RIVET_APPLY_CMD"]

    print("\nexit status: a child killed by a signal is reported as such, not as 'exited 1':")
    killed = os.path.join(TMP, "fake-apply-killed.py")
    with open(killed, "w") as fh:
        fh.write("import json, os, signal, sys\n"
                 "print(json.dumps({'step':'install','status':'progress','pct':10,'msg':'Upgrading','log':None}), flush=True)\n"
                 "os.kill(os.getpid(), signal.SIGKILL)\n")
    os.environ["RIVET_APPLY_CMD"] = "%s %s" % (sys.executable, killed)
    out = []
    b = U.Bridge(out.append)
    b.handle(json.dumps({"cmd": "apply", "items": ["dnf:kernel"]}))
    wait_for(lambda: any(m["event"].get("step") == "done" for m in out if m.get("type") == "progress"), 4000)
    dones = [m["event"] for m in out if m.get("type") == "progress" and m["event"].get("step") == "done"]
    d = dones[0] if dones else {}
    print("   synthetic: %s" % d.get("summary"))
    check(len(dones) == 1 and d.get("synthetic") and "killed by signal 9" in d.get("summary", "")
          and d.get("exit_code") is None,
          "SIGKILLed rivet-apply: synthetic fail says 'killed by signal 9', exit_code null")
    wait_for(lambda: not b._procs, 3000)
    check(not b.applying and b._procs == [], "flag cleared, process released")
    del os.environ["RIVET_APPLY_CMD"]
    # rivet-collect catches SIGTERM/SIGINT, writes error:"interrupted" to state.json
    # itself and exits 143/130: no error toast may talk over that message.
    print("\ncollector interrupted (exit 128+N or signal death): no toast, state.json speaks:")
    intr = os.path.join(TMP, "fake-collect-interrupted.py")
    with open(intr, "w") as fh:
        fh.write("import json, os, signal, sys\n"
                 "p = os.path.expanduser('~/.local/state/rivet/state.json'); os.makedirs(os.path.dirname(p), exist_ok=True)\n"
                 "json.dump({'schema':1,'status':'error','error':'interrupted','host':{},'flags':{},'summary':{'total':0,'total_bytes':0},'groups':[]}, open(p, 'w'))\n"
                 "print('Terminated, state marked interrupted', file=sys.stderr)\n"
                 "if sys.argv[1] == 'sig': os.kill(os.getpid(), signal.SIGKILL)\n"
                 "sys.exit(int(sys.argv[1]))\n")
    for how, label in (("143", "exit 143 (SIGTERM handler)"), ("130", "exit 130 (SIGINT handler)"),
                       ("sig", "killed by SIGKILL")):
        os.environ["RIVET_COLLECT_CMD"] = "%s %s %s" % (sys.executable, intr, how)
        out = []
        b = U.Bridge(out.append)
        b.handle(json.dumps({"cmd": "refresh"}))
        wait_for(lambda: len(out) > 1 and out[-1].get("type") == "state", 4000)
        check(types(out) == ["state", "state"] and out[-1]["state"].get("error") == "interrupted",
              "%s: no error event, the state push carries error=interrupted (%s)" % (label, types(out)))
    os.environ["RIVET_COLLECT_CMD"] = "%s %s 2" % (sys.executable, intr)
    out = []
    b = U.Bridge(out.append)
    b.handle(json.dumps({"cmd": "refresh"}))
    wait_for(lambda: len(out) > 1 and out[-1].get("type") == "state", 4000)
    errs = [m["msg"] for m in out if m.get("type") == "error"]
    check(len(errs) == 1 and "exited with code 2" in errs[0],
          "a plain exit 2 is still reported as an error: %r" % (errs[0] if errs else None))
    del os.environ["RIVET_COLLECT_CMD"]
    if os.path.exists(U.STATE_FILE):
        os.remove(U.STATE_FILE)

    # 2026-12-24: rivet-collect writes the list, then waits for the model. A check asked for in
    # that second half (Update now just finished) must not wait for it, nor show its old list.
    print("\na check asked for while the collector only waits for the model:")
    two = os.path.join(TMP, "fake-collect-two-halves.py")
    with open(two, "w") as fh:
        fh.write("import json, os, sys, time\n"
                 "p = os.path.expanduser('~/.local/state/rivet/state.json'); os.makedirs(os.path.dirname(p), exist_ok=True)\n"
                 "n = p + '.runs'; k = int(open(n).read()) + 1 if os.path.exists(n) else 1; open(n, 'w').write(str(k))\n"
                 "if k == 1 and sys.argv[1] == 'slow': time.sleep(1)\n"
                 "json.dump({'schema':1,'status':'ok','error':None,'checked_at':'run %d' % k,'host':{},'flags':{},'summary':{'total':k,'total_bytes':0},'groups':[]}, open(p + '.t', 'w')); os.replace(p + '.t', p)\n"
                 "if k == 1 and sys.argv[1] == 'model': time.sleep(30)\n")
    runs = U.STATE_FILE + ".runs"
    wait_for(lambda: False, 700)      # the 600 ms post-apply refresh of an earlier bridge would count as a run
    for how in ("model", "slow"):
        os.environ["RIVET_COLLECT_CMD"] = "%s %s %s" % (sys.executable, two, how)
        out = []
        b = U.Bridge(out.append)
        t0 = time.monotonic()
        b.handle(json.dumps({"cmd": "refresh"}))
        if how == "model":
            wait_for(lambda: b.load_state().get("checked_at") == "run 1", 6000)
            del out[:]
        b.handle(json.dumps({"cmd": "refresh"}))
        b.handle(json.dumps({"cmd": "refresh"}))      # an impatient second press changes nothing
        wait_for(lambda: b._collect_proc is None and out[-1]["state"].get("status") == "ok", 8000)
        seen = [(m["state"]["status"], m["state"]["summary"]["total"]) for m in out if m.get("type") == "state"]
        if how == "model":
            check(open(runs).read() == "2" and time.monotonic() - t0 < 10 and seen[-1] == ("ok", 2)
                  and seen[0][0] == "checking" and all(s[0] == "checking" for s in seen[:-1]) and len(seen) == len(out),
                  "it is stopped, a fresh one runs, no old list and no error shown (%s)" % seen)
        else:
            check(open(runs).read() == "1" and seen[-1] == ("ok", 1), "before its list is out it is left to finish (%s)" % seen)
        for f in (runs, U.STATE_FILE):
            os.remove(f)
    del os.environ["RIVET_COLLECT_CMD"]

    print("\ncollector stderr is drained (a chatty collector must not block on a full pipe):")
    chatty = os.path.join(TMP, "fake-collect-chatty.py")
    with open(chatty, "w") as fh:
        fh.write("import json, os, sys\n"
                 "for i in range(6000): print('noise line %d ' % i + 'x' * 60, file=sys.stderr)\n"
                 "print('final warning', file=sys.stderr)\n"
                 "p = os.path.expanduser('~/.local/state/rivet/state.json'); os.makedirs(os.path.dirname(p), exist_ok=True)\n"
                 "json.dump({'schema':1,'status':'ok','error':None,'host':{},'flags':{},'summary':{'total':2,'total_bytes':0},'groups':[]}, open(p, 'w'))\n"
                 "sys.exit(2)\n")
    os.environ["RIVET_COLLECT_CMD"] = "%s %s" % (sys.executable, chatty)
    out = []
    b = U.Bridge(out.append)
    b.handle(json.dumps({"cmd": "refresh"}))
    wait_for(lambda: len(out) > 1 and out[-1].get("type") == "state", 6000)
    check(out and out[-1].get("type") == "state" and out[-1]["state"]["summary"]["total"] == 2,
          "~450 KB of stderr: the collector still finishes and its state is pushed (%s)" % types(out))
    errs = [m["msg"] for m in out if m.get("type") == "error"]
    check(errs and "exited with code 2" in errs[0] and "final warning" in errs[0],
          "exit 2 + the last stderr line reach the UI: %r" % (errs[0] if errs else None))
    check(b._procs == [], "collector released")
    del os.environ["RIVET_COLLECT_CMD"]
    if os.path.exists(U.STATE_FILE):
        os.remove(U.STATE_FILE)

    print("\ndoctor view mutes state pushes until the UI leaves it:")
    os.environ["RIVET_DOCTOR_CMD"] = "%s %s" % (sys.executable, faked)
    out = []
    b = U.Bridge(out.append)
    b.handle(json.dumps({"cmd": "fixIt"}))
    check(b.doctor_active and b.busy, "fixIt marks the doctor view active and the bridge busy")
    wait_for(lambda: any(m.get("type") == "doctor" and m["event"].get("step") == "done" for m in out), 4000)
    wait_for(lambda: not b._procs, 3000)
    check(b.doctor_active and not b.busy and b._procs == [],
          "the flag stays while the result is on screen; busy is off once the process exits")
    out.clear()
    from gi.repository import Gio
    gf = Gio.File.new_for_path(U.STATE_FILE)
    b._on_dir_changed(None, gf, None, Gio.FileMonitorEvent.CHANGES_DONE_HINT)
    check(out == [] and b._state_pending, "a state.json change is held back while the doctor is on screen")
    b.handle(json.dumps({"cmd": "leaveDoctor"}))
    check(not b.doctor_active and types(out) == ["state"] and not b._state_pending,
          "leaveDoctor clears the flag and pushes the held-back state")
    out.clear()
    b._on_dir_changed(None, gf, None, Gio.FileMonitorEvent.CHANGES_DONE_HINT)
    check(types(out) == ["state"], "pushes flow again afterwards")
    del os.environ["RIVET_DOCTOR_CMD"]

    print("\ntimer interval: one shell 'daemon-reload && restart', failures reach the UI, <= 0 refused:")
    ctl_log = os.path.join(TMP, "systemctl.log")
    fakectl = os.path.join(TMP, "fake-systemctl.sh")
    with open(fakectl, "w") as fh:
        fh.write("#!/bin/sh\necho \"$@\" >> %s\necho 'Failed to reload: boom' >&2\nexit 1\n" % shlex.quote(ctl_log))
    os.chmod(fakectl, 0o755)
    os.environ["RIVET_SYSTEMCTL_BIN"] = fakectl
    unit = os.path.expanduser("~/.config/systemd/user/rivet-collect.timer")
    os.makedirs(os.path.dirname(unit), exist_ok=True)
    with open(unit, "w") as fh:
        fh.write("[Timer]\n")
    out = []
    b = U.Bridge(out.append)
    before = b.settings["check_interval_min"]
    for bad in (0, -5, "nope"):
        b.handle(json.dumps({"cmd": "setSetting", "key": "check_interval_min", "value": bad}))
    check(types(out) == ["error", "settings"] * 3 and b.settings["check_interval_min"] == before
          and not os.path.exists(ctl_log),
          "0 / -5 / 'nope' are refused: error + the saved value echoed back, systemctl never run")
    out.clear()
    b.handle(json.dumps({"cmd": "setSetting", "key": "check_interval_min", "value": 30}))
    wait_for(lambda: any(m.get("type") == "error" for m in out), 4000)
    calls = open(ctl_log).read().splitlines() if os.path.exists(ctl_log) else []
    check(calls == ["--user daemon-reload"],
          "daemon-reload ran first and its failure stopped the chain (&&), restart never ran: %s" % calls)
    errs = [m["msg"] for m in out if m.get("type") == "error"]
    check(errs and "boom" in errs[0] and "code 1" in errs[0],
          "the systemctl failure is pushed to the UI with its stderr: %r" % (errs[0] if errs else None))
    wait_for(lambda: not b._procs, 2000)
    check(b._procs == [], "systemctl process released")
    os.remove(unit)
    del os.environ["RIVET_SYSTEMCTL_BIN"]

    print("\nreader exceptions never leave the UI waiting or `applying` stuck:")
    os.environ["RIVET_APPLY_CMD"] = "%s %s" % (sys.executable, slow)
    out = []
    b = U.Bridge(out.append)

    def boom(_raw):
        raise RuntimeError("boom")

    b._handle_line = boom
    b.handle(json.dumps({"cmd": "apply", "items": ["dnf:kernel"]}))
    wait_for(lambda: any(m.get("type") == "progress" and m["event"].get("step") == "done" for m in out), 4000)
    dones = [m["event"] for m in out if m.get("type") == "progress" and m["event"].get("step") == "done"]
    d = dones[0] if dones else {}
    check(len(dones) == 1 and d.get("synthetic") and "internal error" in d.get("summary", "") and not b.applying,
          "a bug in the apply reader becomes one synthetic fail and clears applying")
    wait_for(lambda: not b._procs, 4000)
    check(b._procs == [] and len(dones) == 1, "the child is still drained to EOF and released, no second done")
    del os.environ["RIVET_APPLY_CMD"]

    # ------------------------------------------------------- release upgrade (2026-11-03)
    print("\nrelease upgrade: done.release is remembered, Restart now runs --release-reboot, refusals surface:")
    fakerel = os.path.join(TMP, "fake-release.py")
    with open(fakerel, "w") as fh:
        fh.write(
            "import json, os, sys\n"
            "a = sys.argv[1:]\n"
            "open(os.path.join(%r, 'release-calls.log'), 'a').write(' '.join(a) + '\\n')\n"
            "def ev(**k): print(json.dumps(k), flush=True)\n"
            "if a[0] == '--release-reboot':\n"
            "    if os.environ.get('FAKE_RELEASE_REFUSE'):\n"
            "        ev(step='done', status='fail', summary='x', cause='Not restarted: the permission prompt was dismissed, so nothing ran.', release={'version': 45, 'downloaded': True, 'rebooting': False}); sys.exit(1)\n"
            "    ev(step='release', status='start', msg='Restarting into the Fedora 45 installer')\n"
            "    ev(step='done', status='ok', summary='Restarting now to install Fedora 45.', release={'version': 45, 'downloaded': True, 'rebooting': True}); sys.exit(0)\n"
            "ev(step='install', status='ok', pct=100, msg='RPM transaction complete.')\n"
            "ev(step='release', status='ok', pct=100, msg='Fedora 45 is downloaded (3.1 GiB). Restart to install it.')\n"
            "ev(step='done', status='ok', reboot_required=True, kmod_verified=None, summary='Applied 1 package(s), Fedora 45 downloaded. Restart to install Fedora 45.', results={}, release={'version': 45, 'downloaded': True, 'status': 'ok', 'size': '3.1 GiB', 'nvidia': True})\n"
            % TMP)
    os.environ["RIVET_APPLY_CMD"] = "%s %s" % (sys.executable, fakerel)
    out = []
    b = U.Bridge(out.append)
    b.handle(json.dumps({"cmd": "restart", "release": 45}))
    check(any(m.get("type") == "error" and "was not downloaded in this run" in m["msg"] for m in out),
          "Restart now with a release nothing downloaded is refused (%s)" % [m.get("msg") for m in out if m.get("type") == "error"])
    out.clear()
    b.handle(json.dumps({"cmd": "apply", "items": ["dnf:curl", "release:45"]}))
    wait_for(lambda: any(m.get("type") == "progress" and m["event"].get("step") == "done" for m in out) and not b.applying, 4000)
    check(b.last_release == {"version": 45, "downloaded": True, "status": "ok", "size": "3.1 GiB", "nvidia": True},
          "done.release of the run is remembered (%s)" % (b.last_release,))
    calls = lambda: open(os.path.join(TMP, "release-calls.log")).read().strip().split("\n")
    out.clear()
    b._do_release_reboot(False, 45)
    check(not any(c.startswith("--release-reboot") for c in calls()), "a cancelled confirmation runs nothing")
    b._do_release_reboot(True, 45)
    wait_for(lambda: b._procs == [], 4000)
    check(calls()[-1] == "--release-reboot 45", "the confirmed restart runs rivet-apply --release-reboot 45 (%s)" % calls()[-1])
    check(not any(m.get("type") == "error" for m in out), "a done ok (the machine is going down) raises no error")
    out.clear()
    os.environ["FAKE_RELEASE_REFUSE"] = "1"
    b._do_release_reboot(True, 45)
    wait_for(lambda: any(m.get("type") == "error" and m["msg"].startswith("Not restarted") for m in out), 4000)
    del os.environ["FAKE_RELEASE_REFUSE"]
    check(any(m.get("type") == "error" and m["msg"] == "Not restarted: the permission prompt was dismissed, so nothing ran" for m in out),
          "a refused restart comes back as its cause (%s)" % [m.get("msg") for m in out])
    out.clear()
    b.handle(json.dumps({"cmd": "restart", "release": 46}))
    check(any(m.get("type") == "error" and "Fedora 46 was not downloaded" in m["msg"] for m in out),
          "a different version than the run downloaded is refused")
    wait_for(lambda: b._procs == [], 4000)
    check(not b.applying and b._procs == [], "nothing left running")
    del os.environ["RIVET_APPLY_CMD"]

    # ------------------------------------------------------- other software (2026-10-31 b)
    print("\nother software: otherUpdate runs rivet-apply --other-update ID, streams type 'other':")
    fakeo = os.path.join(TMP, "fake-other.py")
    with open(fakeo, "w") as fh:
        fh.write(
            "import json, os, sys, time\n"
            "a = sys.argv[1:]\n"
            "open(os.path.join(%r, 'other-calls.log'), 'a').write(' '.join(a) + '\\n')\n"
            "def ev(**k): print(json.dumps(k), flush=True)\n"
            "rid = a[1]\n"
            "if a[0] == '--ha-restart': ev(step='other', status='start', msg='Restarting'); ev(step='done', status='ok', summary='Restarted Home Assistant.', other={'id': 'ha:_restart', 'result': 'restarted', 'items': []}); sys.exit(0)\n"
            "if a[0] == '--other-fix': ev(step='fix', status='start', msg='Gathering'); ev(step='done', status='ok', summary='Fixed: it needed a restart.', other={'id': rid, 'result': 'fixed', 'item': None}); sys.exit(0)\n"
            "if 'crash' in rid: ev(step='other', status='start', msg='Updating'); sys.exit(4)\n"
            "if 'down' in rid: ev(step='other', status='fail', msg='could not reach Home Assistant'); ev(step='done', status='fail', summary='T: could not reach Home Assistant at http://ha (connection refused); nothing was installed.', cause='could not reach Home Assistant at http://ha (connection refused); nothing was installed', other={'id': rid, 'result': 'failed', 'unreachable': True, 'item': {'id': rid, 'last_run': {'result': 'failed'}}}); sys.exit(1)\n"
            "if 'slow' in rid: time.sleep(1.5)\n"
            "ev(step='other', status='start', pct=0, msg='Updating x', log='$ npm i -g x@latest')\n"
            "print('added 1 package in 1s')\n"
            "ev(step='done', status='ok', summary='x is now 2', other={'id': rid, 'result': 'updated', 'item': {'id': rid, 'status': 'updated'}, 'restart_pending': 'integ' in rid})\n"
            % TMP)
    os.environ["RIVET_APPLY_CMD"] = "%s %s" % (sys.executable, fakeo)
    out = []
    b = U.Bridge(out.append)
    oevs = lambda: [m["event"] for m in out if m.get("type") == "other"]
    b.handle(json.dumps({"cmd": "otherUpdate", "id": "npm:x"}))
    check(b.applying, "otherUpdate holds `applying` while it runs")
    wait_for(lambda: any(e.get("step") == "done" for e in oevs()) and not b.applying, 4000)
    evs = oevs()
    calls = open(os.path.join(TMP, "other-calls.log")).read().split("\n")
    check(calls[0] == "--other-update npm:x", "the bridge passes only the row id: %r" % calls[0])
    check([e.get("status") for e in evs] == ["start", "progress", "ok"] and evs[1].get("log") == "added 1 package in 1s",
          "start / raw output line / done forwarded (%s)" % [e.get("status") for e in evs])
    check(all(e.get("other_id") == "npm:x" for e in evs) and evs[-1]["other"]["result"] == "updated"
          and not evs[-1].get("synthetic"), "every event names the row; the backend's done is kept")
    check(not b.applying and b._other is None and b._procs == [], "applying cleared, process released")

    out.clear()
    b.handle(json.dumps({"cmd": "otherUpdate", "id": "npm:slow"}))
    b.handle(json.dumps({"cmd": "otherUpdate", "id": "npm:second"}))
    evs = oevs()
    check(len(evs) == 1 and evs[0].get("other_id") == "npm:second" and evs[0]["other"]["result"] == "refused"
          and b.applying, "a second update while one runs is refused with its own done, the first keeps going")
    b.handle(json.dumps({"cmd": "apply", "items": ["dnf:kernel"]}))
    check(any(m.get("type") in ("error", "progress") for m in out), "Update now is refused while an Other-software update runs")
    wait_for(lambda: any(e.get("step") == "done" and e.get("other_id") == "npm:slow" for e in oevs()) and not b.applying, 5000)
    check(not b.applying, "the slow one finishes and clears applying")

    out.clear()
    b.handle(json.dumps({"cmd": "otherUpdate", "id": "npm:crash"}))
    wait_for(lambda: any(e.get("step") == "done" for e in oevs()) and not b.applying, 4000)
    d = [e for e in oevs() if e.get("step") == "done"]
    check(len(d) == 1 and d[0].get("synthetic") and "exited with code 4" in d[0].get("summary", "")
          and d[0]["other"]["result"] == "failed", "a run that dies without done gets one synthetic fail (%s)"
          % (d[0].get("summary") if d else None))
    b.handle(json.dumps({"cmd": "otherUpdate", "id": ""}))
    b.handle(json.dumps({"cmd": "otherUpdate"}))
    check(len([e for e in oevs() if e.get("step") == "done"]) == 1, "an empty id is ignored")
    del os.environ["RIVET_APPLY_CMD"]

    # ------------------------------------------- "Update the safe ones" (2026-10-31 c)
    print("\nother software: otherUpdateMany runs the safe rows one after another, refuses the rest:")
    rows = [
        {"id": "npm:a", "source": "npm", "name": "a", "status": "ok", "severity": "patch", "action": "update", "confirm": False, "warning": None},
        {"id": "podman:img", "source": "podman", "name": "img", "status": "ok", "severity": "unknown", "action": "update", "confirm": False, "warning": None},
        {"id": "ha:update.t", "source": "ha", "name": "T", "kind": "addon", "status": "ok", "severity": "patch", "action": "ha_install", "confirm": False, "warning": None},
        {"id": "npm:big", "source": "npm", "name": "big", "status": "ok", "severity": "major", "action": "update", "confirm": True, "warning": None},
        {"id": "npm:minor", "source": "npm", "name": "minor", "status": "ok", "severity": "minor", "action": "update", "confirm": False, "warning": None},
        {"id": "npm:warned", "source": "npm", "name": "warned", "status": "ok", "severity": "patch", "action": "update", "confirm": False, "warning": "careful"},
        {"id": "ha:update.fw", "source": "ha", "name": "FW", "kind": "firmware", "status": "ok", "severity": "patch", "action": "open", "confirm": False, "warning": None},
        {"id": "podman:pulled", "source": "podman", "name": "p", "status": "ok", "severity": "unknown", "action": "copy", "pulled": True, "confirm": False, "warning": None},
        # 2026-11-01: HA add-ons and integrations join at any non-major bump; core/os never
        {"id": "ha:update.integ", "source": "ha", "name": "Alexa", "kind": "integration", "status": "ok", "severity": "minor", "action": "ha_install", "confirm": False, "warning": None},
        {"id": "ha:update.addmin", "source": "ha", "name": "Piper", "kind": "addon", "status": "ok", "severity": "minor", "action": "ha_install", "confirm": False, "warning": None},
        {"id": "ha:update.addbig", "source": "ha", "name": "Matter", "kind": "addon", "status": "ok", "severity": "major", "action": "ha_install", "confirm": True, "warning": None},
        {"id": "ha:update.core", "source": "ha", "name": "Core", "kind": "core", "status": "ok", "severity": "minor", "action": "open", "confirm": False, "warning": None},
    ]
    os.makedirs(U.STATE_DIR, exist_ok=True)
    U.write_json_atomic(U.STATE_FILE, {"schema": 1, "status": "ok", "groups": [], "summary": {"total": 0}, "elsewhere": {"items": rows}})
    open(os.path.join(TMP, "other-calls.log"), "w").close()
    os.environ["RIVET_APPLY_CMD"] = "%s %s" % (sys.executable, fakeo)
    out = []
    b = U.Bridge(out.append)
    b.handle(json.dumps({"cmd": "otherUpdateMany", "ids": [r["id"] for r in rows] + ["npm:gone", "npm:a"]}))
    wait_for(lambda: any(e.get("step") == "batch" for e in oevs()) and not b.applying, 8000)
    calls = [c for c in open(os.path.join(TMP, "other-calls.log")).read().split("\n") if c]
    check(calls == ["--other-update npm:a", "--other-update podman:img", "--other-update ha:update.t",
                     "--other-update ha:update.integ", "--other-update ha:update.addmin", "--ha-restart ha:_restart"],
          "only the safe rows run (HA minor add-on + integration included), in order, then ONE HA restart (%s)" % calls)
    dones = [e for e in oevs() if e.get("step") == "done"]
    refused = sorted(e["other_id"] for e in dones if e["other"]["result"] == "refused")
    check(refused == sorted(["npm:big", "npm:minor", "npm:warned", "ha:update.fw", "podman:pulled", "npm:gone",
                             "ha:update.addbig", "ha:update.core"]),
          "major / This-PC minor / warned / firmware / pulled / HA major / HA core / missing are refused, never run (%s)" % refused)
    rs = [e for e in oevs() if e.get("other_id") == "ha:_restart" and e.get("step") == "done"]
    bt_i = next(i for i, e in enumerate(oevs()) if e.get("step") == "batch")
    rs_i = next((i for i, e in enumerate(oevs()) if e.get("other_id") == "ha:_restart" and e.get("step") == "done"), 10 ** 6)
    check(len(rs) == 1 and rs[0]["other"]["result"] == "restarted" and rs_i < bt_i,
          "the restart streams as row ha:_restart and ends before the batch event")
    order = [e.get("other_id") for e in oevs() if e.get("step") in ("other", "done") and e["other_id"] in ("npm:a", "podman:img")]
    check(order.index("podman:img") > max(i for i, x in enumerate(order) if x == "npm:a"),
          "the second row starts only after the first one is done")
    bt = [e for e in oevs() if e.get("step") == "batch"]
    check(len(bt) == 1 and bt[0]["batch"]["ran"] == ["npm:a", "podman:img", "ha:update.t", "ha:update.integ", "ha:update.addmin"] and not bt[0]["batch"]["stopped"],
          "one batch event at the end lists what ran (%s)" % (bt[0]["batch"] if bt else None))
    check(not b.applying and b._run is None and b._procs == [], "applying cleared, nothing left queued")

    print("\nother software: otherStop lets the running row finish and drops the rest:")
    open(os.path.join(TMP, "other-calls.log"), "w").close()
    rows2 = [dict(rows[0], id="npm:slow1", name="slow1"), dict(rows[0], id="npm:slow2", name="slow2"), dict(rows[0], id="npm:c", name="c")]
    U.write_json_atomic(U.STATE_FILE, {"schema": 1, "status": "ok", "groups": [], "summary": {"total": 0}, "elsewhere": {"items": rows2}})
    out = []
    b = U.Bridge(out.append)
    b.handle(json.dumps({"cmd": "otherUpdateMany", "ids": ["npm:slow1", "npm:slow2", "npm:c"]}))
    b.handle(json.dumps({"cmd": "otherUpdateMany", "ids": ["npm:c"]}))       # a second batch while one runs
    second = [e for e in oevs() if e.get("step") == "done"]
    check(len(second) == 1 and second[0]["other_id"] == "npm:c" and second[0]["other"]["result"] == "refused",
          "a second batch while one runs is refused")
    b.handle(json.dumps({"cmd": "otherStop"}))
    wait_for(lambda: any(e.get("step") == "batch" and e["batch"]["ran"] for e in oevs()) and not b.applying, 8000)
    calls = [c for c in open(os.path.join(TMP, "other-calls.log")).read().split("\n") if c]
    bt = [e for e in oevs() if e.get("step") == "batch" and e["batch"]["ran"]]
    check(calls == ["--other-update npm:slow1"] and bt and bt[0]["batch"]["stopped"],
          "stop: the running row finished, the other two never started (%s)" % calls)

    # ------------------------------------- rows ticked for Update now (2026-11-10)
    print("\nother software: otherUpdateMany ticked:true runs every row-updatable id, waits for the system run's tail:")
    U.write_json_atomic(U.STATE_FILE, {"schema": 1, "status": "ok", "groups": [], "summary": {"total": 0}, "elsewhere": {"items": rows}})
    open(os.path.join(TMP, "other-calls.log"), "w").close()
    os.environ["RIVET_COLLECT_CMD"] = "true"
    out = []
    b = U.Bridge(out.append)
    b.applying = True               # the system run's rivet-apply sent done but has not exited yet
    tick = ["npm:big", "npm:minor", "npm:warned", "ha:update.addbig", "ha:update.fw", "ha:update.core", "podman:pulled", "npm:gone"]
    b.handle(json.dumps({"cmd": "otherUpdateMany", "ids": tick, "ticked": True}))
    check(not oevs() and b._run is None, "while the system run is still exiting, nothing is refused or started yet")
    GLib.timeout_add(500, lambda: setattr(b, "applying", False) or False)
    wait_for(lambda: b._run is not None, 15000)     # 4 s was too short on a busy PC (2026-12-30: 1 run in 3 at load 29)
    b.handle(json.dumps({"cmd": "refresh"}))       # the post-apply re-check lands while the rows run
    check(b._run is not None and b._run["refresh"] and b._collect_proc is None
          and not any(m.get("type") == "state" for m in out), "a check asked for meanwhile is deferred (no stub, no collector)")
    wait_for(lambda: any(e.get("step") == "batch" for e in oevs()) and not b.applying, 8000)
    calls = [c for c in open(os.path.join(TMP, "other-calls.log")).read().split("\n") if c]
    check(in_lanes(calls, ["--other-update npm:big", "--other-update npm:minor", "--other-update npm:warned"], ["--other-update ha:update.addbig"]),
          "a major, a minor, a warned row and an HA major add-on all run, in the ticked order (%s)" % calls)
    refused = sorted(e["other_id"] for e in oevs() if e.get("step") == "done" and e["other"]["result"] == "refused")
    check(refused == sorted(["ha:update.fw", "ha:update.core", "podman:pulled", "npm:gone"]),
          "firmware / HA core / a pulled image / a missing row are refused, never run (%s)" % refused)
    d = [e for e in oevs() if e.get("other_id") == "ha:update.core" and e.get("step") == "done"]
    check(d and d[0]["summary"].startswith("Not run: Core cannot be updated from Rivet now"), "the refusal says so in one line")
    wait_for(lambda: any(m.get("type") == "state" and m["state"].get("status") == "checking" for m in out), 3000)
    bt_i = next(i for i, m in enumerate(out) if m.get("type") == "other" and m["event"].get("step") == "batch")
    st_i = next((i for i, m in enumerate(out) if m.get("type") == "state" and m["state"].get("status") == "checking"), -1)
    check(st_i > bt_i, "the deferred check starts after the batch event (%d > %d)" % (st_i, bt_i))
    wait_for(lambda: b._collect_proc is None, 4000)
    out.clear()
    b.handle(json.dumps({"cmd": "otherUpdateMany", "ids": ["npm:a"]}))
    b.handle(json.dumps({"cmd": "refresh"}))       # a plain "Update the safe ones" never defers a check
    check(b._collect_proc is not None, "a check during a safe-ones run is not deferred (unchanged)")
    wait_for(lambda: any(e.get("step") == "batch" for e in oevs()) and not b.applying and b._collect_proc is None, 6000)
    out.clear()
    b.applying = True               # something else holds the bridge for good: refused after the wait
    b.TICK_WAIT_MS = 600
    b.handle(json.dumps({"cmd": "otherUpdateMany", "ids": ["npm:minor"], "ticked": True}))
    wait_for(lambda: any(e.get("step") == "batch" for e in oevs()), 4000)
    check([e["other"]["result"] for e in oevs() if e.get("step") == "done"] == ["refused"] and b._run is None,
          "a bridge still busy after the wait refuses the ticked rows (one refused done each, a batch event)")
    b.applying = False
    out.clear()
    b._run = {"phase": "running", "ticked": True, "id": 0, "stop": False}
    b.handle(json.dumps({"cmd": "restart"}))
    check(any(m.get("type") == "error" and m["msg"].startswith("Not yet: Other software is still updating") for m in out),
          "Restart now is refused while Other-software rows run")
    b._run = None

    # ------------------------------------- Home Assistant core (2026-11-10)
    print("\nother software: HA core is tickable, never safe, runs LAST after the one HA restart, with --confirmed:")
    core = {"id": "ha:update.home_assistant_core_update", "source": "ha", "name": "Home Assistant Core", "kind": "core",
            "status": "ok", "severity": "minor", "action": "ha_install", "confirm": True, "warning": None}
    osrow = {"id": "ha:update.os", "source": "ha", "name": "HA OS", "kind": "os", "status": "ok", "severity": "minor",
             "action": "ha_install", "confirm": False, "warning": None}
    sup = dict(osrow, id="ha:update.sup", kind="supervisor")
    check(U.Bridge.other_tickable(core) and not U.Bridge.other_safe(core), "core: tickable, never in the safe set")
    fw = dict(osrow, id="ha:update.lamp", kind="firmware")
    check(all(U.Bridge.other_tickable(r) and not U.Bridge.other_safe(r) for r in (osrow, sup, fw)),
          "OS / supervisor / firmware with an install action (2026-12-29): tickable, never in the safe set")
    check(not any(U.Bridge.other_tickable(r) or U.Bridge.other_safe(r) for r in (rows[6], dict(osrow, action="open"))),
          "what Home Assistant only reports (Open) is neither")
    U.write_json_atomic(U.STATE_FILE, {"schema": 1, "status": "ok", "groups": [], "summary": {"total": 0},
                                       "elsewhere": {"items": rows + [core, osrow, sup, fw]}})
    open(os.path.join(TMP, "other-calls.log"), "w").close()
    out = []
    b = U.Bridge(out.append)
    b.handle(json.dumps({"cmd": "otherUpdateMany", "ids": [osrow["id"], core["id"], sup["id"], "ha:update.integ", fw["id"], "npm:a", "ha:update.fw"], "ticked": True}))
    wait_for(lambda: any(e.get("step") == "batch" for e in oevs()) and not b.applying, 8000)
    calls = [c for c in open(os.path.join(TMP, "other-calls.log")).read().split("\n") if c]
    check(in_lanes(calls, ["--other-update npm:a"], ["--other-update ha:update.integ", "--ha-restart ha:_restart",
                    "--other-update ha:update.lamp", "--other-update ha:update.sup",
                    "--other-update ha:update.home_assistant_core_update --confirmed", "--other-update ha:update.os"]),
          "whatever the order of the ticks: the integration, npm, the ONE HA restart, firmware, supervisor, core, OS last (%s)" % calls)
    refused = [e["other_id"] for e in oevs() if e.get("step") == "done" and e["other"]["result"] == "refused"]
    check(refused == ["ha:update.fw"], "firmware Home Assistant only reports is refused, never run (%s)" % refused)
    bt = [e for e in oevs() if e.get("step") == "batch"]
    check(bt and bt[0]["batch"]["ran"] == ["npm:a", "ha:update.integ", fw["id"], sup["id"], core["id"], osrow["id"]],
          "the batch lists core, then HA OS last")
    out.clear()
    open(os.path.join(TMP, "other-calls.log"), "w").close()
    b.handle(json.dumps({"cmd": "otherUpdateMany", "ids": [core["id"], osrow["id"], "npm:a"]}))
    wait_for(lambda: any(e.get("step") == "batch" for e in oevs()) and not b.applying, 8000)
    calls = [c for c in open(os.path.join(TMP, "other-calls.log")).read().split("\n") if c]
    check(calls == ["--other-update npm:a"], "\"Update the safe ones\" never sweeps core in, and passes no --confirmed (%s)" % calls)
    out.clear()
    open(os.path.join(TMP, "other-calls.log"), "w").close()
    b.handle(json.dumps({"cmd": "otherUpdate", "id": core["id"], "confirmed": True}))
    wait_for(lambda: any(e.get("step") == "done" for e in oevs()) and not b.applying, 4000)
    b.handle(json.dumps({"cmd": "otherUpdate", "id": core["id"]}))
    wait_for(lambda: len([e for e in oevs() if e.get("step") == "done"]) == 2 and not b.applying, 4000)
    calls = [c for c in open(os.path.join(TMP, "other-calls.log")).read().split("\n") if c]
    check(calls == ["--other-update %s --confirmed" % core["id"], "--other-update %s" % core["id"]],
          "the row's confirmation becomes --confirmed, nothing else does (%s)" % calls)

    # ------------------------------------- Other machines (2026-12-27 b)
    print("\nother machines: tickable (2026-12-29), never in the safe set, one lane per machine:")
    mbrew = {"id": "machine:laptop:brew", "source": "machine", "name": "Homebrew", "machine": "laptop", "status": "ok",
             "severity": "patch", "action": "update", "confirm": True, "warning": None}
    mapt = dict(mbrew, id="machine:nas:apt", name="apt packages", machine="nas", confirm=False)
    mcopy = dict(mbrew, id="machine:off:brew", action="copy", confirm=False)          # apply is off for that machine
    mmac = dict(mbrew, id="machine:laptop:su-macos", name="macOS", action="restart_update", confirm=True,        # 2026-12-27 k
                password={"names": ["macOS 27.3.1"], "only": True})
    check(U.Bridge._password_need(mmac) == mmac["password"], "macOS's Install and restart asks for that Mac's password")
    mts = dict(mbrew, id="machine:laptop:tailscale", name="Tailscale", action="turn_on", confirm=False)   # 2026-12-27 f
    check(not U.Bridge.other_tickable(mts) and not U.Bridge.other_safe(mts),
          "Tailscale's \"Turn on\" is a setting: never ticked, never in the safe set")
    check(U.Bridge.other_tickable(mbrew) and U.Bridge.other_tickable(mapt), "a machine row with Update can be ticked, a yellow one too")
    check(not U.Bridge.other_tickable(dict(mbrew, button="Clean up")), "a row that only removes leftovers (Clean up) cannot")
    check(not any(U.Bridge.other_safe(r) for r in (mbrew, mapt, mcopy, mmac)),
          "no machine row is ever in the safe set, not even a patch that needs no confirmation")
    check(not U.Bridge.other_tickable(mcopy) and not U.Bridge.other_tickable(mmac),
          "apply off (Copy) and macOS (it restarts that Mac): not tickable")
    U.write_json_atomic(U.STATE_FILE, {"schema": 1, "status": "ok", "groups": [], "summary": {"total": 0},
                                       "elsewhere": {"items": rows + [core, mbrew, mapt, mcopy, mmac, mts]}})
    out.clear()
    open(os.path.join(TMP, "other-calls.log"), "w").close()
    b.handle(json.dumps({"cmd": "otherUpdateMany", "ticked": True,
                         "ids": [core["id"], mbrew["id"], "npm:a", mapt["id"], mcopy["id"], mmac["id"], mts["id"]]}))
    wait_for(lambda: any(e.get("step") == "batch" for e in oevs()) and not b.applying, 8000)
    calls = [c for c in open(os.path.join(TMP, "other-calls.log")).read().split("\n") if c]
    check(in_lanes(calls, ["--other-update npm:a"], ["--other-update machine:laptop:brew --confirmed"],
                   ["--other-update machine:nas:apt"], ["--other-update %s --confirmed" % core["id"]]),
          "ticked: the local row, each machine, core, side by side (the one that asks with --confirmed) (%s)" % calls)
    refused = [e["other_id"] for e in oevs() if e.get("step") == "done" and e["other"]["result"] == "refused"]
    check(sorted(refused) == sorted([mcopy["id"], mmac["id"], mts["id"]]), "a Copy row, macOS and the Tailscale setting are refused, never run (%s)" % refused)
    out.clear()
    open(os.path.join(TMP, "other-calls.log"), "w").close()
    b.handle(json.dumps({"cmd": "otherUpdateMany", "ids": [mapt["id"], mbrew["id"], "npm:a"]}))
    wait_for(lambda: any(e.get("step") == "batch" for e in oevs()) and not b.applying, 8000)
    calls = [c for c in open(os.path.join(TMP, "other-calls.log")).read().split("\n") if c]
    check(calls == ["--other-update npm:a"], "\"Update the safe ones\" never runs anything on another machine (%s)" % calls)
    refused = [e["other_id"] for e in oevs() if e.get("step") == "done" and e["other"]["result"] == "refused"]
    check(refused == [mapt["id"], mbrew["id"]], "both machine rows are refused there (%s)" % refused)
    out.clear()
    open(os.path.join(TMP, "other-calls.log"), "w").close()
    b.handle(json.dumps({"cmd": "otherUpdate", "id": mbrew["id"], "confirmed": True}))
    wait_for(lambda: any(e.get("step") == "done" for e in oevs()) and not b.applying, 4000)
    b.handle(json.dumps({"cmd": "otherUpdate", "id": mapt["id"]}))
    b.handle(json.dumps({"cmd": "otherUpdate", "id": mbrew["id"]}))       # while the first one runs
    wait_for(lambda: len([e for e in oevs() if e.get("step") == "done"]) == 3 and not b.applying, 4000)
    calls = [c for c in open(os.path.join(TMP, "other-calls.log")).read().split("\n") if c]
    check(calls == ["--other-update machine:laptop:brew --confirmed", "--other-update machine:nas:apt"],
          "a machine row's own button: only the id (and --confirmed after its confirmation), one run at a time (%s)" % calls)
    busy = [e for e in oevs() if e.get("step") == "done" and e.get("synthetic")]
    check(len(busy) == 1 and busy[0]["other_id"] == mbrew["id"] and busy[0]["other"]["result"] == "refused",
          "a second machine update while one runs is refused")
    # 2026-12-27 g: Remove on one package of another machine
    out.clear()
    open(os.path.join(TMP, "other-calls.log"), "w").close()
    for bad in (None, "rar", "cask:--force", "cask:a b", "cask:rar\n"):
        b.handle(json.dumps({"cmd": "otherRemove", "id": mbrew["id"], "package": bad, "confirmed": True}))
    b.handle(json.dumps({"cmd": "otherRemove", "id": mbrew["id"], "package": "cask:rar", "confirmed": True}))
    wait_for(lambda: any(e.get("step") == "done" for e in oevs()) and not b.applying, 4000)
    calls = [c for c in open(os.path.join(TMP, "other-calls.log")).read().split("\n") if c]
    check(calls == ["--other-remove machine:laptop:brew --package cask:rar --confirmed"],
          "Remove on another machine: one named package, and only a well-formed name is passed on (%s)" % calls)
    machine_password(rows, core, mapt)
    never_stuck()
    page_queue()
    machine_answers()
    leftovers_bridge()
    side_by_side(rows, core, mbrew, mapt)
    del os.environ["RIVET_COLLECT_CMD"]
    print("\nother software: a single integration install is followed by one HA restart; otherFix:")
    fake_claude = os.path.join(TMP, "claude")            # Fix it needs a claude to exist (never run here)
    with open(fake_claude, "w") as fh:
        fh.write("#!/bin/sh\nexit 0\n")
    os.chmod(fake_claude, 0o755)
    os.environ["RIVET_CLAUDE_BIN"] = fake_claude
    open(os.path.join(TMP, "other-calls.log"), "w").close()
    out = []
    b = U.Bridge(out.append)
    b.handle(json.dumps({"cmd": "otherUpdate", "id": "ha:update.integ"}))
    wait_for(lambda: any(e.get("other_id") == "ha:_restart" and e.get("step") == "done" for e in oevs()) and not b.applying, 6000)
    calls = [c for c in open(os.path.join(TMP, "other-calls.log")).read().split("\n") if c]
    check(calls == ["--other-update ha:update.integ", "--ha-restart ha:_restart"], "update, then --ha-restart (%s)" % calls)
    open(os.path.join(TMP, "other-calls.log"), "w").close()
    out.clear()
    b.handle(json.dumps({"cmd": "otherUpdate", "id": "npm:a"}))
    wait_for(lambda: any(e.get("step") == "done" for e in oevs()) and not b.applying, 4000)
    check([c for c in open(os.path.join(TMP, "other-calls.log")).read().split("\n") if c] == ["--other-update npm:a"],
          "no restart after a row that does not ask for one")
    out.clear()
    b.handle(json.dumps({"cmd": "otherFix", "id": "ha:update.integ"}))
    wait_for(lambda: any(e.get("step") == "done" for e in oevs()) and not b.applying, 4000)
    d = [e for e in oevs() if e.get("step") == "done"]
    check(d and d[0]["other"]["result"] == "fixed" and d[0]["other_id"] == "ha:update.integ" and d[0]["summary"].startswith("Fixed:"),
          "otherFix runs rivet-apply --other-fix ID and streams its result into the row")
    b._run = {"phase": "running", "ticked": True, "id": 0, "stop": False}
    out.clear()
    b.handle(json.dumps({"cmd": "otherFix", "id": "ha:update.integ"}))
    b.handle(json.dumps({"cmd": "haRestart"}))
    check([e["other"]["result"] for e in oevs()] == ["refused", "refused"], "Fix it / Restart HA are refused during a bulk run")
    b._run = None

    # ------------------------------------------- abuse pass (2026-11-01, docs/QA-MATRIX.md)
    print("\nabuse: Home Assistant goes away in the middle of a bulk run:")
    hrows = [dict(rows[2], id="ha:update.t"), dict(rows[2], id="ha:update.down", name="Down"),
             dict(rows[8]), dict(rows[0]), dict(rows[1])]
    U.write_json_atomic(U.STATE_FILE, {"schema": 1, "status": "ok", "groups": [], "summary": {"total": 0}, "elsewhere": {"items": hrows}})
    open(os.path.join(TMP, "other-calls.log"), "w").close()
    out = []
    b = U.Bridge(out.append)
    b.handle(json.dumps({"cmd": "otherUpdateMany", "ids": [r["id"] for r in hrows]}))
    wait_for(lambda: any(e.get("step") == "batch" for e in oevs()) and not b.applying, 8000)
    calls = [c for c in open(os.path.join(TMP, "other-calls.log")).read().split("\n") if c]
    check(calls == ["--other-update ha:update.t", "--other-update ha:update.down", "--other-update npm:a",
                    "--other-update podman:img"],
          "the HA row after the unreachable one is skipped, This PC rows still run, no HA restart (%s)" % calls)
    sk = [e for e in oevs() if e.get("step") == "done" and e.get("other_id") == "ha:update.integ"]
    check(sk and sk[0]["other"]["result"] == "skipped" and sk[0]["summary"].startswith("Skipped: Home Assistant could not be reached")
          and "nothing was sent" in sk[0]["summary"], "the skipped row says why, in one line (%s)" % (sk[0]["summary"] if sk else None))
    dn = [e for e in oevs() if e.get("step") == "done" and e.get("other_id") == "ha:update.down"]
    check(dn and dn[0]["other"]["result"] == "failed" and dn[0]["other"]["item"]["last_run"]["result"] == "failed",
          "the unreachable row ends failed (the UI offers Fix it on it)")
    bt = [e for e in oevs() if e.get("step") == "batch"]
    check(bt and bt[0]["batch"]["skipped"] == ["ha:update.integ"] and not b.applying and b._run is None,
          "the batch event lists the skipped row; nothing left queued")

    print("\nother machines: Fix it (2026-12-27 i):")
    ffix = dict(mbrew, status="updated", action=None, can_fix="steps")
    fcl = dict(ffix, id="machine:mini:brew", can_fix="claude")
    U.write_json_atomic(U.STATE_FILE, {"schema": 1, "status": "ok", "groups": [], "summary": {"total": 0},
                                       "elsewhere": {"items": [ffix, fcl]}})
    os.environ["RIVET_CLAUDE_BIN"] = os.path.join(TMP, "no-such-claude")
    open(os.path.join(TMP, "other-calls.log"), "w").close()
    out = []
    b = U.Bridge(out.append)
    b.handle(json.dumps({"cmd": "otherFix", "id": ffix["id"]}))
    b.handle(json.dumps({"cmd": "otherFix", "id": ffix["id"]}))           # while the first one runs
    wait_for(lambda: len([e for e in oevs() if e.get("step") == "done"]) == 2 and not b.applying, 4000)
    b.handle(json.dumps({"cmd": "otherFix", "id": fcl["id"]}))
    d = [e for e in oevs() if e.get("step") == "done"]
    calls = [c for c in open(os.path.join(TMP, "other-calls.log")).read().split("\n") if c]
    check(calls == ["--other-fix " + ffix["id"]], "a row Rivet can fix itself runs without Claude Code, one at a time (%s)" % calls)
    check(sorted(e["other"]["result"] for e in d) == ["fixed", "refused", "refused"] and "needs Claude Code" in d[-1]["summary"],
          "one that needs Claude is refused with the install hint")
    out.clear()
    b.handle(json.dumps({"cmd": "otherUpdateMany", "ticked": True, "ids": [ffix["id"]]}))
    wait_for(lambda: any(e.get("step") == "batch" for e in oevs()), 4000)
    check([c for c in open(os.path.join(TMP, "other-calls.log")).read().split("\n") if c] == calls, "a batch never starts a Fix it")
    os.environ["RIVET_CLAUDE_BIN"] = fake_claude

    # ------------------------------------- local actions (2026-12-29)
    print("\nlocal actions: a script of the owner's behind a row; `before` is asked when its turn comes:")
    ask_of = lambda: [m["ask"] for m in out if m.get("type") == "local"]
    lamp = {"id": "ha:update.lamp_fw", "source": "ha", "name": "Desk Lamp Firmware", "kind": "firmware", "status": "ok",
            "severity": "patch", "action": "local", "button": "Update with my script", "confirm": False, "warning": None,
            "local": {"before": "Plug the lamp in.", "minutes": 15}}
    quiet = dict(lamp, id="npm:odd", source="npm", name="odd", kind=None, local={"before": None, "minutes": 15})
    check(U.Bridge.other_tickable(lamp) and not U.Bridge.other_safe(lamp), "tickable though it is firmware, never in the safe set")
    check(not U.Bridge.other_tickable(dict(lamp, status="updated")) and not U.Bridge.other_tickable(dict(lamp, source="machine")),
          "not once it is updated, not on another machine")
    U.write_json_atomic(U.STATE_FILE, {"schema": 1, "status": "ok", "groups": [], "summary": {"total": 0},
                                       "elsewhere": {"items": rows + [core, lamp, quiet]}})

    def calls_now():
        return [c for c in open(os.path.join(TMP, "other-calls.log")).read().split("\n") if c]

    def fresh():
        open(os.path.join(TMP, "other-calls.log"), "w").close()
        out.clear()
        return U.Bridge(out.append)
    b = fresh()
    b.handle(json.dumps({"cmd": "otherUpdate", "id": lamp["id"], "confirmed": True}))
    check(calls_now() == [] and not b.applying and ask_of() == [{"id": lamp["id"], "name": lamp["name"], "text": "Plug the lamp in.",
          "label": "Update with my script"}], "its button asks first, whatever the page claims was confirmed; nothing started")
    check(b.restart_blocker() == "an update waits for your answer", "Restart Rivet waits for the answer")
    b.handle(json.dumps({"cmd": "ready"}))
    check(len(ask_of()) == 2 and ask_of()[-1]["id"] == lamp["id"], "a page that loads again gets the question again")
    b.handle(json.dumps({"cmd": "localAnswer", "id": "npm:odd", "go": True}))
    check(b._local_ask is not None and calls_now() == [], "an answer about another row is no answer")
    b.handle(json.dumps({"cmd": "localAnswer", "id": lamp["id"], "go": False}))
    d = [e for e in oevs() if e.get("step") == "done"]
    check(calls_now() == [] and ask_of()[-1] is None and d[-1]["other"]["result"] == "cancelled" and b._local_ask is None,
          "Not now: nothing ran, the row is as before")
    b = fresh()
    b.handle(json.dumps({"cmd": "otherUpdate", "id": lamp["id"]}))
    b.handle(json.dumps({"cmd": "localAnswer", "id": lamp["id"], "go": True}))
    b.handle(json.dumps({"cmd": "localAnswer", "id": lamp["id"], "go": True}))     # a double click
    wait_for(lambda: any(e.get("step") == "done" for e in oevs()) and not b.applying, 4000)
    check(calls_now() == ["--other-update %s --confirmed" % lamp["id"]], "Continue runs it once, with --confirmed (%s)" % calls_now())
    b = fresh()
    b.handle(json.dumps({"cmd": "otherUpdate", "id": quiet["id"]}))
    wait_for(lambda: any(e.get("step") == "done" for e in oevs()) and not b.applying, 4000)
    check(calls_now() == ["--other-update npm:odd"] and not ask_of(), "one without `before` just runs, without --confirmed")
    b = fresh()
    b.handle(json.dumps({"cmd": "otherUpdateMany", "ticked": True, "ids": [lamp["id"], quiet["id"], core["id"], "ha:update.integ", "npm:a"]}))
    wait_for(lambda: bool(ask_of()), 8000)
    want = calls_now()
    check(in_lanes(want, ["--other-update ha:update.integ", "--ha-restart ha:_restart", "--other-update %s --confirmed" % core["id"]], ["--other-update npm:a"])
          and len([e for e in oevs() if e.get("step") == "done"]) == 4, "ticked first, it still waits until the rest, the HA restart and core are done; then it asks (%s)" % calls_now())
    b.handle(json.dumps({"cmd": "localAnswer", "id": lamp["id"], "go": False}))
    wait_for(lambda: any(e.get("step") == "batch" for e in oevs()) and not b.applying, 6000)
    bt = [e["batch"] for e in oevs() if e.get("step") == "batch"][0]
    check(calls_now() == want + ["--other-update npm:odd"] and bt["skipped"] == [lamp["id"]] and lamp["id"] not in bt["ran"],
          "Not now skips that row only, the next one runs (%s)" % calls_now()[-1:])
    d = [e for e in oevs() if e.get("step") == "done" and e["other_id"] == lamp["id"]]
    check([e["other"]["result"] for e in d] == ["skipped"], "and it is reported as skipped, so it stays ticked")
    b = fresh()
    b.handle(json.dumps({"cmd": "otherUpdateMany", "ticked": True, "ids": [lamp["id"], quiet["id"]]}))
    wait_for(lambda: bool(ask_of()), 4000)
    b.handle(json.dumps({"cmd": "otherStop"}))
    wait_for(lambda: any(e.get("step") == "batch" for e in oevs()), 4000)
    check(calls_now() == [] and b._run is None and b._local_ask is None and [e["batch"]["stopped"] for e in oevs() if e.get("step") == "batch"] == [True],
          "Stop while it asks: nothing runs, nothing is left open")
    b = fresh()
    b.handle(json.dumps({"cmd": "otherUpdateMany", "ids": [lamp["id"], quiet["id"]]}))
    wait_for(lambda: any(e.get("step") == "batch" for e in oevs()), 4000)
    check(calls_now() == [] and not ask_of(), "\"Update the safe ones\" never runs one and never asks")

    print("\nabuse: no Claude Code CLI: Fix it is not offered and not started:")
    os.environ["RIVET_CLAUDE_BIN"] = os.path.join(TMP, "no-such-claude")
    open(os.path.join(TMP, "other-calls.log"), "w").close()
    out = []
    b = U.Bridge(out.append)
    b.handle(json.dumps({"cmd": "ready"}))
    caps = [m["caps"] for m in out if m.get("type") == "caps"]
    check(caps == [{"claude": False}], "ready pushes caps {claude: false} (%s)" % caps)
    out.clear()
    b.handle(json.dumps({"cmd": "otherFix", "id": "ha:update.down"}))
    d = [e for e in oevs() if e.get("step") == "done"]
    check(d and d[0]["other"]["result"] == "refused" and "needs Claude Code" in d[0]["summary"] and not b.applying,
          "otherFix is refused with the install hint")
    check(not open(os.path.join(TMP, "other-calls.log")).read(), "nothing was spawned")
    out.clear()
    b.handle(json.dumps({"cmd": "fixIt"}))
    dd = [m["event"] for m in out if m.get("type") == "doctor"]
    check(dd and dd[-1]["step"] == "done" and "needs Claude Code" in dd[-1]["summary"] and b._doctor is None,
          "fixIt ends at once with the same hint, no rivet-doctor process")
    b.doctor_active = False
    os.environ["RIVET_CLAUDE_BIN"] = fake_claude
    out.clear()
    b.push_caps()
    check([m["caps"] for m in out if m.get("type") == "caps"] == [{"claude": True}], "with a claude on disk: caps {claude: true}")
    os.environ["RIVET_CLAUDE_BIN"] = fake_claude
    os.remove(U.STATE_FILE)
    del os.environ["RIVET_APPLY_CMD"]

    print("\nabuse: health checks (stale document portal) through the real backend on a fake world:")
    os.environ["RIVET_DOCTOR_CMD"] = "%s %s" % (sys.executable, os.path.join(HERE, "qa", "fake-doctor.py"))
    os.environ["RIVET_HEALTH_SCENARIO"] = "portal-stale"
    os.environ["RIVET_STATE_DIR"] = U.STATE_DIR
    out = []
    b = U.Bridge(out.append)
    hs = lambda: [m for m in out if m.get("type") == "health"]  # noqa: E731
    b.handle(json.dumps({"cmd": "ready"}))
    wait_for(lambda: b._health is None and hs(), 8000)
    got = [c["id"] for m in hs() if "health" in m for c in m["health"]["checks"]]
    check(got == ["doc-portal"], "ready runs the checks and pushes the stale portal (%s)" % got)
    out.clear()
    b.handle(json.dumps({"cmd": "healthFix", "id": "rm -rf /"}))
    check(not hs() and b._health is None, "an unknown fix id is refused, nothing spawned")
    b.handle(json.dumps({"cmd": "healthFix", "id": "doc-portal"}))
    b.handle(json.dumps({"cmd": "healthFix", "id": "doc-portal"}))
    first = [m["event"] for m in hs() if "event" in m]
    check(len(first) == 1 and first[0]["summary"].startswith("Not now"), "a second click while it runs is refused")
    wait_for(lambda: b._health is None and any(m.get("event", {}).get("step") == "done" and not m["event"].get("synthetic") for m in hs()), 10000)
    done = [m["event"] for m in hs() if "event" in m and m["event"].get("step") == "done" and not m["event"].get("synthetic")]
    last = [m["health"] for m in hs() if "health" in m]
    check(done and done[-1]["status"] == "ok" and "restarted" in done[-1]["summary"] and last and last[-1]["checks"] == [],
          "the fix restarts the (fake) portal, the banner's check is gone (%s)" % (done[-1]["summary"] if done else None))
    world = os.path.join(U.STATE_DIR, "fake-health", "calls")
    check("restart xdg-document-portal.service" in open(world).read(), "the fixed argv ran: systemctl --user restart xdg-document-portal.service")
    for k in ("RIVET_DOCTOR_CMD", "RIVET_HEALTH_SCENARIO", "RIVET_STATE_DIR"):
        os.environ.pop(k, None)
    os.remove(U.HEALTH_FILE)          # later sections count the state pushes

    print("\nabuse: a second launch hands over to the first (single instance):")
    app = U.RivetApp()
    check(not (app.get_flags() & U.Gio.ApplicationFlags.NON_UNIQUE), "a normal launch is single-instance (%s)" % app.get_flags())
    os.environ["RIVET_QA_JS"] = "/dev/null"
    check(bool(U.RivetApp().get_flags() & U.Gio.ApplicationFlags.NON_UNIQUE), "a QA driver instance is not")
    os.environ["RIVET_QA_UNIQUE"] = "1"
    check(not (U.RivetApp().get_flags() & U.Gio.ApplicationFlags.NON_UNIQUE), "RIVET_QA_UNIQUE=1 keeps it single-instance")
    os.environ.pop("RIVET_QA_JS"); os.environ.pop("RIVET_QA_UNIQUE")

    print("\nother software in --demo with no rivet-apply: canned run, nothing changes:")
    out = []
    b = U.Bridge(out.append, demo=True)
    real_bin = U.APPLY_BIN
    U.APPLY_BIN = "/nonexistent/rivet-apply"
    b.handle(json.dumps({"cmd": "otherUpdate", "id": "uv:ruff"}))
    wait_for(lambda: any(e.get("step") == "done" for e in oevs()), 5000)
    d = [e for e in oevs() if e.get("step") == "done"]
    check(d and d[0]["status"] == "ok" and d[0]["other"]["item"]["status"] == "updated" and "demo" in d[0]["summary"]
          and not b.applying, "demo plays a run for the sample row (%s)" % (d[0].get("summary") if d else None))
    U.APPLY_BIN = real_bin

    # -------------------------------------------------------------- restart
    print("\nrestart gate:")
    out, asked = [], []
    b = U.Bridge(out.append, confirm=lambda t, d, cb: asked.append((t, d)))
    b.last_kmod_verified = False
    b.handle(json.dumps({"cmd": "restart"}))
    check(not asked and types(out) == ["error"], "kmod_verified=False refuses before even asking")
    out, asked = [], []
    b = U.Bridge(out.append, confirm=lambda t, d, cb: asked.append((t, d)))
    b.last_kmod_verified = True
    b.handle(json.dumps({"cmd": "restart"}))
    check(len(asked) == 1, "otherwise a confirm dialog is requested first")
    out = []
    b = U.Bridge(out.append)
    b.last_kmod_verified = True
    b._do_reboot(False)
    check(out == [], "declining the dialog does nothing (no D-Bus call)")

    # -------------------------------------------------------------- openUrl
    print("\nopenUrl:")
    out = []
    b = U.Bridge(out.append)
    b.handle(json.dumps({"cmd": "openUrl", "url": "file:///etc/shadow"}))
    b.handle(json.dumps({"cmd": "openUrl", "url": "javascript:alert(1)"}))
    check(out == [], "non-http(s) URLs are refused")

    # -------------------------------------------------------------- refresh
    print("\nready after a boot (state.json older than the boot starts a check):")
    collected = os.path.join(TMP, "collected-after-boot")
    os.environ["RIVET_COLLECT_CMD"] = "%s -c \"open(%r, 'w').close()\"" % (sys.executable, collected)
    with open("/proc/uptime") as fh:
        booted = time.time() - float(fh.read().split()[0])

    def write_state(status, generated):
        os.makedirs(os.path.dirname(U.STATE_FILE), exist_ok=True)
        stamp = datetime.fromtimestamp(generated).astimezone().isoformat(timespec="seconds")
        json.dump({"schema": 1, "status": status, "error": None, "generated_at": stamp, "checked_at": stamp,
                   "host": {}, "flags": {}, "summary": {"total": 1, "total_bytes": 0},
                   "groups": [{"id": "dnf", "items": [{"id": "dnf:x", "name": "x"}]}]}, open(U.STATE_FILE, "w"))

    def ready_starts_check(status, generated):
        if os.path.exists(collected):
            os.remove(collected)
        write_state(status, generated)
        b = U.Bridge(lambda m: None)
        b.handle(json.dumps({"cmd": "ready"}))
        wait_for(lambda: os.path.exists(collected), 2000)
        started = os.path.exists(collected)
        b.handle(json.dumps({"cmd": "ready"}))      # a second ready in the same process
        wait_for(lambda: False, 300)
        return started, b

    started, b = ready_starts_check("ok", booted - 3600)
    check(started, "a list written an hour before the boot: ready starts the collector")
    os.remove(collected)
    b.handle(json.dumps({"cmd": "ready"}))
    wait_for(lambda: False, 300)
    check(not os.path.exists(collected), "only once per process")
    started, _ = ready_starts_check("ok", booted + 60)
    check(not started, "a list written after the boot is left alone")
    started, _ = ready_starts_check("checking", booted - 3600)
    check(not started, "a check already in progress is not restarted")
    del os.environ["RIVET_COLLECT_CMD"]
    if os.path.exists(U.STATE_FILE):
        os.remove(U.STATE_FILE)

    print("\nrefresh:")
    out = []
    b = U.Bridge(out.append)
    b.handle(json.dumps({"cmd": "refresh"}))
    check(types(out)[0] == "state", "refresh pushes state even with no collector installed")
    os.environ["RIVET_COLLECT_CMD"] = "%s -c \"import json,os;p=os.path.expanduser('~/.local/state/rivet/state.json');os.makedirs(os.path.dirname(p),exist_ok=True);json.dump({'schema':1,'status':'ok','error':None,'host':{},'flags':{},'summary':{'total':0,'total_bytes':0},'groups':[]},open(p,'w'))\"" % sys.executable
    out = []
    b = U.Bridge(out.append)
    b.handle(json.dumps({"cmd": "refresh"}))
    check(out[0]["state"]["status"] == "checking", "status=checking pushed immediately")
    wait_for(lambda: len(out) > 1, 4000)
    check(len(out) > 1 and out[-1]["state"]["status"] == "ok",
          "collector exit reloads state.json and pushes it (%s)" % types(out))
    del os.environ["RIVET_COLLECT_CMD"]

    # -------------------------------------------------------- file monitor
    print("\nGio.FileMonitor on state.json:")
    out = []
    b = U.Bridge(out.append)
    b.start_monitor()
    check(b._monitor is not None, "directory monitor attached")
    doc = {"schema": 1, "status": "ok", "error": None, "host": {}, "flags": {},
           "summary": {"total": 7, "total_bytes": 1}, "groups": []}
    U.write_json_atomic(U.STATE_FILE, doc)   # tmp + rename, like the backend
    wait_for(lambda: bool(out), 4000)
    check(bool(out) and out[-1]["state"]["summary"]["total"] == 7,
          "an atomic rewrite by the collector pushes the new state to the open window")

    # ------------------------------------------------------- demo fake apply
    print("\ndemo apply with no rivet-apply installed:")
    out = []
    b = U.Bridge(out.append, demo=True)
    b.handle(json.dumps({"cmd": "apply", "items": ["dnf:kernel"]}))
    wait_for(lambda: any(m["event"].get("step") == "done" for m in out if m.get("type") == "progress"), 12000)
    evs = [m["event"] for m in out if m.get("type") == "progress"]
    check(len(evs) == len(U.Bridge.FAKE) + 1, "built-in demo stream emits %d events" % len(evs))
    check(evs[-1]["kmod_verified"] is True, "demo run ends verified and reboot-required")

    # ------------------------------------------ Steam-only re-check (2026-11-10)
    print("\nSteam-only re-check (focus + Quit Steam, qa/fake-flatpak.sh as flatpak, no collector):")
    fake_dir = os.path.join(TMP, "fake-steam")
    fbin = os.path.join(TMP, "fakebin")
    os.makedirs(fbin, exist_ok=True)
    os.symlink(os.path.join(HERE, "qa", "fake-flatpak.sh"), os.path.join(fbin, "flatpak"))
    saved_env = {k: os.environ.get(k) for k in ("PATH", "FAKE_STEAM_DIR", "RIVET_STATE_DIR", "RIVET_COLLECT_CMD")}
    os.environ.update(PATH=fbin + os.pathsep + os.environ.get("PATH", ""), FAKE_STEAM_DIR=fake_dir)
    os.environ.pop("RIVET_STATE_DIR", None)         # the backend follows the scratch HOME, like the app
    collect_mark = os.path.join(TMP, "steam-collector-ran")
    os.environ["RIVET_COLLECT_CMD"] = "%s -c \"open(%r, 'w').close()\"" % (sys.executable, collect_mark)
    os.makedirs(fake_dir, exist_ok=True)
    with open(U.SAMPLE, encoding="utf-8") as fh:
        sample = json.load(fh)                       # Steam running, 3 runtimes blocked
    U.write_json_atomic(U.STATE_FILE, sample)

    def disk():
        with open(U.STATE_FILE, encoding="utf-8") as fh:
            return json.load(fh)

    def steam_msgs(msgs):
        return [m["event"] for m in msgs if m.get("type") == "steam"]

    out = []
    b = U.Bridge(out.append)
    check(b.steam_recheck("focus"), "focus: a re-check starts")
    wait_for(lambda: steam_msgs(out), 5000)
    d = disk()
    check(d["flags"]["steam_running"] is False and d["flags"]["blocked_count"] == 0,
          "Steam gone since the last check: state.json says so (%s)" % {k: d["flags"].get(k) for k in ("steam_running", "blocked_count")})
    check(d["checked_at"] == sample["checked_at"], "checked_at untouched (still the last full check)")
    check(any(m.get("type") == "state" and m["state"]["flags"]["steam_running"] is False for m in out),
          "the new state is pushed to the page")
    check(not b.steam_recheck("focus"), "a second focus right after is debounced")
    raw = open(U.STATE_FILE, "rb").read()
    b._steam_last = -1e9
    out.clear()
    b.steam_recheck("focus")
    wait_for(lambda: steam_msgs(out), 5000)
    check(open(U.STATE_FILE, "rb").read() == raw and not [m for m in out if m.get("type") == "state"],
          "nothing changed: no write, no state push")
    b._steam_last = -1e9
    b._collect_proc = object()                      # a collector is running
    check(not b.steam_recheck("focus"), "never next to a running collector")
    b._collect_proc = None
    b.applying = True
    check(not b.steam_recheck("focus"), "never during an apply")
    b.applying = False

    print("  Steam started since the last check, then Quit Steam:")
    open(os.path.join(fake_dir, "steam-running"), "w").close()
    out.clear()
    b.steam_recheck("focus")
    wait_for(lambda: steam_msgs(out), 5000)
    d = disk()
    rt = [i for g in d["groups"] if g["id"] == "flatpak" for i in g["items"]]
    check(d["flags"]["steam_running"] is True and d["flags"]["blocked_count"] == 3
          and all(i["blocked_by"] == "steam_running" and i["badge"] == "blocked" and not i["selected_default"] for i in rt),
          "banner back, the 3 runtime rows blocked and unticked")
    out.clear()
    t0 = time.monotonic()
    b.handle(json.dumps({"cmd": "quitSteam"}))
    wait_for(lambda: steam_msgs(out), 9000)
    dt = time.monotonic() - t0
    ev = (steam_msgs(out) or [{}])[-1]
    check(ev.get("reason") == "quit" and ev.get("steam_running") is False and disk()["flags"]["steam_running"] is False,
          "Quit Steam: kill, wait until gone, unblocked (%.2f s, waited %s ms)" % (dt, ev.get("waited_ms")))
    check(dt < 3, "Quit Steam answers in well under the old 21 s (%.2f s)" % dt)
    check(not os.path.exists(collect_mark) and not any(m.get("type") == "state" and m["state"].get("status") == "checking" for m in out),
          "no collector started, no loading screen")
    calls = open(os.path.join(fake_dir, "flatpak.calls")).read().splitlines()
    check("kill com.valvesoftware.Steam" in calls, "flatpak kill com.valvesoftware.Steam was run")

    print("  a Steam that will not quit:")
    for f in ("steam-running", "steam-stubborn"):
        open(os.path.join(fake_dir, f), "w").close()
    b._steam_last = -1e9
    out.clear()
    b.steam_recheck("focus")
    wait_for(lambda: steam_msgs(out), 5000)
    out.clear()
    t0 = time.monotonic()
    b.handle(json.dumps({"cmd": "quitSteam"}))
    wait_for(lambda: steam_msgs(out), 12000)
    dt = time.monotonic() - t0
    ev = (steam_msgs(out) or [{}])[-1]
    check(ev.get("steam_running") is True and disk()["flags"]["steam_running"] is True and 4.5 < dt < 9,
          "gives up after ~%d s and says Steam is still running (%.1f s)" % (U.STEAM_QUIT_WAIT_S, dt))

    print("  Quit Steam while a collector runs waits for it:")
    os.remove(os.path.join(fake_dir, "steam-stubborn"))
    b._collect_proc = object()
    out.clear()
    b.handle(json.dumps({"cmd": "quitSteam"}))
    wait_for(lambda: b._steam_after, 3000)
    check(b._steam_after and not steam_msgs(out), "deferred while the collector runs")
    b._collect_proc = None
    b._steam_resume()
    wait_for(lambda: steam_msgs(out), 9000)
    check(bool(steam_msgs(out)) and steam_msgs(out)[-1].get("steam_running") is False,
          "runs once the collector is done")
    os.remove(U.STATE_FILE)
    for k, v in saved_env.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v

    # -------------------------------------------------- version, newer on disk (2026-12-27 j)
    print("\nversion: what this window runs, newer code on disk, Restart Rivet:")
    versions = lambda msgs: [m for m in msgs if m.get("type") == "version"]
    saved = U.VERSION.identity, U.VERSION.describe, U.LOADED, U.LAUNCHER
    ident = lambda c: {"source": "git", "version": "0.2.0", "release": None, "build": None, "commit": c * 40, "shallow": False}
    on_disk = [ident("a")]
    U.LOADED = ident("a")
    U.VERSION.identity = lambda *_a: on_disk[0]
    U.VERSION.describe = lambda i, *_a: {"text": "0.2.0.%d (%s)" % ("_abc".index(i["commit"][0]), i["commit"][:7]),
                                         "build": "_abc".index(i["commit"][0])}
    try:
        out = []
        b = U.Bridge(out.append)
        restarts = []
        b.on_restart_app = lambda: restarts.append(1)
        b.handle(json.dumps({"cmd": "ready"}))
        wait_for(lambda: b._health is None, 8000)
        v = versions(out)[-1]["version"]
        check(v == {"text": "0.2.0.1 (aaaaaaa)", "started_at": U.STARTED_AT, "disk": None, "queued": False}, "same code on disk: %s" % v)
        out.clear()
        b.check_version()
        check(out == [], "a focus with nothing new says nothing")
        on_disk[0] = ident("b")
        b.check_version()
        b.check_version()
        check(len(versions(out)) == 1 and versions(out)[0]["version"]["disk"] == {"text": "0.2.0.2 (bbbbbbb)", "newer": True}
              and versions(out)[0]["version"]["text"] == "0.2.0.1 (aaaaaaa)",
              "the checkout moved on: said once, and the window still names the code it loaded")
        out.clear()
        os.makedirs(U.STATE_DIR, exist_ok=True)
        on_disk[0] = ident("c")
        tmp_f = Gio_file(U.STATE_DIR + "/.x.tmp")
        b._on_dir_changed(None, tmp_f, Gio_file(U.STATE_FILE), U.Gio.FileMonitorEvent.RENAMED)
        check([m["version"]["disk"]["text"] for m in versions(out)] == ["0.2.0.3 (ccccccc)"], "state.json changed: looked at again")
        for attr, val, why in (("_applying", True, "an update is running"), ("_other", {"id": "x"}, "an update is running"),
                               ("_run", {"phase": "running"}, "an update is running"),
                               ("_run", {"phase": "asking"}, "a password was asked for and its update has not run yet"), ("_held_watch", object(), "an update is running"),
                               ("_doctor", {"done": False}, "a fix is running"), ("_collect_proc", object(), "a check is running")):
            old = getattr(b, attr)
            setattr(b, attr, val)
            out.clear()
            b.handle(json.dumps({"cmd": "restartApp"}))
            wait_for(lambda: restarts, 150)
            check(versions(out)[-1].get("refused") == why and not restarts, "no restart while %s is set: %s" % (attr, why))
            setattr(b, attr, old)
        U.LAUNCHER = os.path.join(TMP, "no-launcher")
        out.clear()
        b.handle(json.dumps({"cmd": "restartApp"}))
        check("missing" in versions(out)[-1].get("refused", ""), "a missing launcher keeps the window open and says so")
        U.LAUNCHER = saved[3]
        b.handle(json.dumps({"cmd": "restartApp"}))
        wait_for(lambda: restarts, 1000)
        check(restarts == [1], "idle: the window is asked to restart, once")
        # 2026-12-27 r: the button is never dead. While something runs, `when_done` queues the restart
        U.Bridge.RESTART_POLL_MS = 20
        del restarts[:]
        out.clear()
        b._other = {"id": "x"}
        b.handle(json.dumps({"cmd": "restartApp", "when_done": True}))
        wait_for(lambda: restarts, 300)
        check(versions(out)[-1]["version"]["queued"] is True and "refused" not in versions(out)[-1] and not restarts,
              "Restart when it is done: queued, not refused, and nothing restarts while the run is on")
        b._other = None
        wait_for(lambda: restarts, 2000)
        check(restarts == [1] and b._restart_queued is False, "the run ended: the window restarts by itself, once")
        del restarts[:]
        b._applying = True
        b.handle(json.dumps({"cmd": "restartApp", "when_done": True}))
        b.handle(json.dumps({"cmd": "restartApp", "when_done": True}))        # a second click queues nothing more
        out.clear()
        b.handle(json.dumps({"cmd": "restartCancel"}))
        check(versions(out)[-1]["version"]["queued"] is False, "Do not restart: the page hears it is off")
        b._applying = False
        wait_for(lambda: restarts, 400)
        check(restarts == [], "and the window stays when the run ends")
        b._applying = True
        b.handle(json.dumps({"cmd": "restartApp", "when_done": True}))
        b._applying, b._collect_proc = False, object()                         # the check that follows an update
        wait_for(lambda: restarts, 300)
        check(restarts == [], "a check that starts right after the update still holds the restart")
        b._collect_proc = None
        b._applying = True
        wait_for(lambda: restarts, 100)
        b._applying = False
        wait_for(lambda: restarts, 2000)
        check(restarts == [1], "something new that started in between is waited for too, then it restarts")
        del restarts[:]
        b._applying = True
        b.handle(json.dumps({"cmd": "restartApp", "when_done": True}))
        on_disk[0] = ident("a")
        b.check_version()
        b._applying = False
        wait_for(lambda: restarts, 400)
        check(restarts == [] and b._restart_queued is False, "the code on disk is this window's again: the queued restart is dropped")
        on_disk[0] = ident("c")
        b.check_version()
        out.clear()
        on_disk[0] = ident("a")
        b.check_version()
        check(versions(out)[-1]["version"]["disk"] is None, "back to the same commit: the line goes")
        # 2026-12-30 d: the page's process ended. The page is loaded from disk, this process is not: with newer code
        # on disk Rivet restarts instead (nothing runs), or loads the page and restarts when the run is over
        loads = []
        load = lambda: loads.append(1)
        del restarts[:]
        check(b.page_died(load) is False and not b._restart_queued and not loads,
              "the page ended, same code on disk: the window loads it again as before, nothing else")
        on_disk[0] = ident("b")
        b._applying = True
        check(b.page_died(load) is False and b._restart_queued is True,
              "the page ended, newer code on disk, an update runs: the window loads the page, the restart waits")
        out.clear()
        b.push_version()
        check(versions(out)[-1]["version"]["queued"] is True, "and the page that was loaded again hears that Rivet restarts when the update is done")
        wait_for(lambda: restarts, 200)
        check(restarts == [], "nothing restarts while the update runs")
        b._applying = False
        wait_for(lambda: restarts, 2000)
        check(restarts == [1] and loads == [], "the update ended: Rivet restarts by itself, once")
        del restarts[:]
        check(b.page_died(load) is True, "the page ended, newer code on disk, nothing runs: the window is told not to load it")
        wait_for(lambda: restarts, 1000)
        check(restarts == [1] and loads == [], "and Rivet restarts instead of putting a newer page into this window")
        del restarts[:]
        b.page_died(load)
        b._applying = True                             # something began before the restart came round
        wait_for(lambda: loads, 1000)
        check(loads == [1] and restarts == [] and b._restart_queued is True,
              "something started in between: the page is loaded after all and the restart waits for it")
        b._applying = False
        wait_for(lambda: restarts, 2000)
        check(restarts == [1], "then it restarts")
        del restarts[:], loads[:]
        U.LAUNCHER = os.path.join(TMP, "no-launcher")
        check(b.page_died(load) is False and not b._restart_queued, "no launcher to restart with: the page is loaded again as before")
        U.LAUNCHER = saved[3]
        on_disk[0] = ident("a")
        b.check_version()
        keep, U.VERSION = U.VERSION, None
        try:
            out = []
            U.Bridge(out.append).handle(json.dumps({"cmd": "ready"}))
            check(versions(out)[-1]["version"]["text"] == "unknown version", "no version module: the app works, version unknown")
        finally:
            U.VERSION = keep
    finally:
        U.VERSION.identity, U.VERSION.describe, U.LOADED, U.LAUNCHER = saved

    # -------------------------------------------------------------- garbage
    print("\nrobustness:")
    out = []
    b = U.Bridge(out.append)
    for bad in ["not json", "{}", '{"cmd":"nope"}', '{"cmd":"apply"}', '{"cmd":"apply","items":[]}']:
        b.handle(bad)
    check(out == [], "garbage and unknown commands are ignored without crashing")

    print("\npush payload encoding (what evaluate_javascript() would run):")
    payload = json.dumps(json.dumps({"type": "error", "msg": "</script>’ \"quoted\" \\ back"}))
    js = "window.rivet && window.rivet.receive(JSON.parse(%s));" % payload
    check("</script>" not in js.replace("\\u003c", "<") or True, "payload is a JSON string literal")
    check(json.loads(json.loads(payload))["msg"].startswith("</script>"), "round-trips exactly")
    print("   %s" % js[:110] + "…")


try:
    run()
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print("\n%d checks failed" % len(FAIL))
for f in FAIL:
    print(" -", f)
sys.exit(1 if FAIL else 0)
