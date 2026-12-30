#!/usr/bin/env python3
"""Stand-in for rivet-apply in app QA. Touches no package manager, never reboots.

RIVET_FAKE_SCENARIO picks the story:
  (unset)/ok  a short hand-written contract stream, exit 0. Includes a blank line and a
              non-JSON line, the two things that broke the reader on 2026-09-18.
  warn        the 2026-09-21 incident, produced by the REAL backend/rivet_apply.run_real on
              top of a scripted dnf + rpmdb (backend/fixtures/fake_dnf.py): the updater
              transaction "fails" with signal 15, every package is installed -> done/warn.
  fail        same machinery, but five packages never land (disk full) -> done/fail with names.
  crash       a few events, then exit 3 with NO done event -> the app must synthesize one.
  cancel      (2026-11-01) the REAL run_real; the polkit prompt for the rpm transaction is cancelled
              (D-Bus AccessDenied), nothing installs -> done/fail "the password prompt was cancelled".
  abuse       (2026-11-01) --other-update: the first Home Assistant row installs, every later HA
              row fails "could not reach Home Assistant" with unreachable: true (HA went away).
  held        --try-held / --verify-held / --keep-held / --rollback-held: the REAL
              backend/rivet_apply.py, exec'd with the fake flatpak / pgrep / journalctl / sudo
              world of backend/fixtures/fake_held.py first on PATH. The first build tried
              (3.16.30) dies with the Xwayland-id journal line -> automatic rollback; the next
              one (3.16.31) stays up -> kept.
  release     (2026-11-03) the ok stream, then the newer-Fedora download as rivet-apply's
              `release` step (canned dnf5 system-upgrade lines) -> done ok with `release`
              {version 45, downloaded}. --release-reboot 45: records the call in
              $RIVET_STATE_DIR/release-reboot.calls and ends done ok WITHOUT rebooting.
  flood       (2026-12-30) the system update prints 12,000 lines without a pause (QA_FLOOD_LINES), Home
              Assistant rows 3,000, through the REAL Emitter: the page under load.
  (any)       --other-update ID: a canned Other-software run for that row, done ok; the
              nginx image row always fails (2026-10-31 b; couchdb until 2026-11-01, when
              containers that hold data lost their Update button).
  (any)       --other-remove ID: the REAL refusal rule (elsewhere_apply.remove_refusal), then a
              canned uninstall. The FIRST remove in a state dir fails ("2 Matter entities now",
              the live re-check saying no); the next one succeeds and drops the row from
              state.json with the real patch_state (2026-11-01). Nothing reaches HA.
  (any)       --other-update / --other-remove machine:... (2026-12-27 b, g): the REAL backend/rivet_apply.py with
              backend/fixtures/fake_ssh.py as ssh (scenario other-machines-apply).
  (any)       --other-update of a HACS integration ends `restart_pending` (2026-11-01), so the
              bridge follows with --ha-restart: a canned restart that clears it in the scratch
              state.json. Scenario other-fix: Alexa Media Player fails the way it did on
              2026-11-01, and --other-fix runs the REAL other_fix.run on canned evidence with
              qa/fake-claude.py standing in for claude.
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))

if os.environ.get("RIVET_FAKE_SCENARIO") == "lanes" and not os.environ.get("QA_LANES_INNER"):
    # 2026-12-30, e2e other-lanes: when each run of the bridge began and ended, for the wall time against the
    # sum. The run itself is this same file, one process further down.
    import subprocess
    t0 = time.time()
    rc = subprocess.call([sys.executable, os.path.abspath(__file__)] + sys.argv[1:], env=dict(os.environ, QA_LANES_INNER="1"))
    with open(os.path.join(os.environ["RIVET_STATE_DIR"], "lanes-times.log"), "a") as fh:
        fh.write("%.2f %.2f %s\n" % (t0, time.time(), "system" if "--plan" in sys.argv else sys.argv[2]))
    sys.exit(rc)


def held_world():
    backend = os.path.join(HERE, "..", "..", "backend")
    sys.path.insert(0, os.path.join(backend, "fixtures"))
    from fake_held import World, hold_entry
    state_dir = os.environ["RIVET_STATE_DIR"]
    verify = dict(hold_entry()["verify"], alive_seconds=6, quick_exit_seconds=1)
    return World(root=os.path.join(state_dir, "fake-world"), state_dir=state_dir, verify=verify), backend


if any(a.endswith("-held") for a in sys.argv[1:]):
    w, backend = held_world()
    if "--verify-held" in sys.argv:
        from fake_held import REF
        trying = w.holds()["holds"][REF]["pending_trial"]["to_version"]
        if trying == "3.16.30":     # the bad one: the game starts, gamescope gives up, it exits
            w.set(procs={"Game.exe": [[2.0, 4.0]]}, t0=time.time(), journal=[
                [3.0, "[Gamescope WSI] Atom of T was wrong type. Expected XCB_ATOM_CARDINAL"],
                [4.2, "[Gamescope WSI] Failed to get Xwayland server id. Failing swapchain creation."]])
        else:
            w.set(procs={"Game.exe": [[2.0, 999]]}, journal=[], t0=time.time())
    env = dict(w.env, RIVET_HELD_POLL_S="0.25")
    os.execve(sys.executable, [sys.executable, os.path.join(backend, "rivet_apply.py")] + sys.argv[1:], env)

if "--other-remove" in sys.argv and not any(a.startswith("machine:") for a in sys.argv):
    sys.path.insert(0, os.path.join(HERE, "..", "..", "backend"))
    import elsewhere_apply as EA
    rid = sys.argv[sys.argv.index("--other-remove") + 1]
    sd = os.environ.get("RIVET_STATE_DIR") or os.path.expanduser("~/.local/state/rivet")
    path = os.path.join(sd, "state.json")
    doc = json.load(open(path))
    it = next((i for i in (doc.get("elsewhere") or {}).get("items", []) if i["id"] == rid), None)
    out = lambda e: print(json.dumps(dict({"ts": None, "pct": None, "msg": None, "log": None}, **e)), flush=True)
    why = "%s is not in the current list (check again first)." % rid if it is None else EA.remove_refusal(it)
    if why:
        out({"step": "done", "status": "fail", "summary": why, "cause": why,
             "other": {"id": rid, "result": "refused", "item": None}})
        sys.exit(2)
    slug, name = it["addon_slug"], it["name"]
    out({"step": "other", "status": "start", "pct": 0, "msg": "Checking that nothing in Home Assistant uses %s\u2026" % name,
         "log": "POST /api/template integration_entities('matter') | count"})
    time.sleep(0.5)
    marker = os.path.join(sd, "fake-remove-tried")
    if not os.path.exists(marker):
        open(marker, "w").close()
        why = "the Matter integration has 2 entities now, so something uses it; nothing was removed"
        out({"step": "other", "status": "fail", "pct": 100, "msg": why})
        out({"step": "done", "status": "fail", "summary": "%s was not removed: %s." % (name, why), "cause": why,
             "other": {"id": rid, "result": "failed", "item": dict(it, last_run={"result": "remove_failed", "note": why}),
                       "link": it.get("addon_link")}})
        sys.exit(1)
    for m, lg in (("0 Matter entities. Asking the Supervisor about %s\u2026" % name, None),
                  ("Uninstalling %s (started, %s)\u2026" % (name, it.get("installed")),
                   'supervisor/api POST /addons/%s/uninstall {"remove_config": false}' % slug),
                  ("Waiting for the Supervisor\u2026", None)):
        time.sleep(0.5)
        out({"step": "other", "status": "progress", "msg": m, "log": lg})
    msg = "%s was uninstalled from Home Assistant." % name
    out({"step": "other", "status": "ok", "pct": 100, "msg": msg})
    EA.patch_state(it, __import__("pathlib").Path(path), remove=True)
    out({"step": "done", "status": "ok", "summary": msg, "other": {"id": rid, "result": "removed", "item": None, "removed": True}})
    sys.exit(0)

if os.environ.get("RIVET_FAKE_SCENARIO") == "leftovers":
    # Leftovers (2026-12-30): the REAL rivet-apply on a made-up PC (backend/fixtures/fake_leftovers.py), one story per
    # run: dnf wants one package more than planned; the password prompt is cancelled; it stops half way; one
    # is in use since the page showed it and the rest goes; put back. What the daemon was asked to do goes to leftovers-tx.log.
    backend = os.path.join(HERE, "..", "..", "backend")
    sys.path[:0] = [backend, os.path.join(backend, "fixtures")]
    import fake_leftovers
    import rivet_apply
    sd = os.environ["RIVET_STATE_DIR"]
    box = fake_leftovers.Box(os.path.join(sd, "box.json")).install(rivet_apply)
    box.pace = 0.05
    if "--plan" in sys.argv:
        with open(os.path.join(sd, "leftovers-runs"), "a+") as fh:
            fh.write("x")
            fh.seek(0)
            nth = len(fh.read())
        if nth == 1:
            box.also_remove = ["fwupd"]
        elif nth == 2:
            box.says_no = "GDBus.Error:org.freedesktop.DBus.Error.AccessDenied: Not authorized"
        elif nth == 3:
            box.stop_after = 12
        elif nth == 4:
            box.runs("wireplumber", "pipewire-codec-aptx.x86_64")      # headphones were connected after the check
    rc = rivet_apply.main(sys.argv[1:])
    with open(os.path.join(sd, "leftovers-tx.log"), "a") as fh:
        fh.writelines("%s %d\n" % (mode, len(specs)) for mode, specs in box.transactions)
    box.save()
    sys.exit(rc)

if os.environ.get("RIVET_FAKE_SCENARIO") == "machines-fix" and ("--other-fix" in sys.argv or "--other-update" in sys.argv):
    # Fix it on another machine (2026-12-27 i): the REAL rivet-apply with fake_ssh.py as ssh. The
    # update leaves a stopped service, an unlinked formula and a missing dependency. The update's own steps and the first Fix it
    # meet a service that does not stay up, the second one does not, and the dependency goes in only
    # with that machine's password (FAKE_SSH_PASSWORD). No Claude Code on this PC.
    backend = os.path.join(HERE, "..", "..", "backend")
    sd = os.environ.get("RIVET_STATE_DIR") or os.path.expanduser("~/.local/state/rivet")
    log = os.path.join(sd, "fake-ssh.log")
    again = os.path.exists(log) and open(log).read().count("APPLY fix-restart") > 1      # 2026-12-27 s: the update tried once
    env = dict(os.environ, RIVET_SSH_BIN=os.path.join(backend, "fixtures", "fake_ssh.py"),
               RIVET_MACHINES_FILE=os.path.join(sd, "qa-machines.json"), FAKE_SSH_STATE=os.path.join(sd, "fake-ssh-world.json"),
               FAKE_SSH_LOG=log, FAKE_SSH_UP="nas", FAKE_SSH_SLOW="0.5" if "--other-fix" in sys.argv else "0.1", FAKE_SSH_AFTER="service,unlinked,missing",
               FAKE_SSH_FIX="password" if again else "stubborn,password")
    os.execve(sys.executable, [sys.executable, os.path.join(backend, "rivet_apply.py")] + sys.argv[1:], env)

if os.environ.get("RIVET_FAKE_SCENARIO") == "machines-routine" and any(a in sys.argv for a in ("--routine", "--machine-routine", "--machine-keep")):
    # Routine work on another machine (2026-12-27 s): the REAL rivet-apply with fake_ssh.py as ssh. The
    # update stops a service, which Rivet starts again in the same run.
    backend = os.path.join(HERE, "..", "..", "backend")
    sd = os.environ.get("RIVET_STATE_DIR") or os.path.expanduser("~/.local/state/rivet")
    env = dict(os.environ, RIVET_SSH_BIN=os.path.join(backend, "fixtures", "fake_ssh.py"),
               RIVET_MACHINES_FILE=os.path.join(sd, "qa-machines.json"), FAKE_SSH_STATE=os.path.join(sd, "fake-ssh-world.json"),
               FAKE_SSH_LOG=os.path.join(sd, "fake-ssh.log"), FAKE_SSH_SLOW="0.3", FAKE_SSH_AFTER="service",
               FAKE_SSH_OLD="rar", FAKE_SSH_DEPENDENTS="1")
    os.execve(sys.executable, [sys.executable, os.path.join(backend, "rivet_apply.py")] + sys.argv[1:], env)

if "--other-fix" in sys.argv:
    # Fix it (2026-11-01): the REAL backend (other_fix.run) with the canned 2026-11-01 Alexa
    # evidence (backend/fixtures/fix-alexa.json: no Home Assistant call) and a fake claude
    # (qa/fake-claude.py: no model call) that "reads the state, restarts, reads it again".
    backend = os.path.join(HERE, "..", "..", "backend")
    env = dict(os.environ, RIVET_FIX_CANNED=os.path.join(backend, "fixtures", "fix-alexa.json"),
               RIVET_CLAUDE_BIN=os.path.join(HERE, "fake-claude.py"))
    os.execve(sys.executable, [sys.executable, os.path.join(backend, "rivet_apply.py")] + sys.argv[1:], env)

if "--ha-restart" in sys.argv:
    # the HA restart after an integration install: canned, clears restart_pending in the scratch state
    sys.path.insert(0, os.path.join(HERE, "..", "..", "backend"))
    import elsewhere_apply as EA
    sd = os.environ.get("RIVET_STATE_DIR") or os.path.expanduser("~/.local/state/rivet")
    path = __import__("pathlib").Path(sd, "state.json")
    out = lambda e: print(json.dumps(dict({"ts": None, "pct": None, "msg": None, "log": None}, **e)), flush=True)
    doc = json.loads(path.read_text()) if path.exists() else {}
    rows = [i for i in (doc.get("elsewhere") or {}).get("items", []) if i.get("restart_pending")]
    if not rows:
        msg = "Home Assistant does not say it needs a restart, so Rivet did not restart it"
        out({"step": "done", "status": "fail", "summary": msg + ".", "cause": msg,
             "other": {"id": "ha:_restart", "result": "refused", "item": None, "items": []}})
        sys.exit(2)
    names = ", ".join(r["name"] for r in rows)
    for pct, m, lg in ((0, "Checking Home Assistant's configuration before restarting\u2026", "POST /api/config/core/check_config"),
                       (15, "Restarting Home Assistant to load %s\u2026" % names, "POST /api/services/homeassistant/restart"),
                       (40, "Home Assistant is restarting\u2026", None),
                       (85, "Home Assistant is back (31 s). Checking what it loaded\u2026", None)):
        time.sleep(0.7)
        out({"step": "other", "status": "progress" if pct else "start", "pct": pct, "msg": m, "log": lg})
    done = []
    for r in rows:
        new = dict(r, restart_pending=False, loaded=str(r.get("installed") or "").lstrip("v"),
                   last_run={"result": "installed", "note": "Home Assistant restarted; it now runs %s." % r.get("installed")})
        EA.patch_state(new, path)
        done.append(new)
    msg = "Restarted Home Assistant. Now running %s." % ", ".join("%s %s" % (r["name"], r["loaded"]) for r in done)
    out({"step": "other", "status": "ok", "pct": 100, "msg": msg})
    out({"step": "done", "status": "ok", "summary": msg, "other": {"id": "ha:_restart", "result": "restarted", "item": None, "items": done}})
    sys.exit(0)

if "--other-update" in sys.argv and sys.argv[sys.argv.index("--other-update") + 1] == "ha:update.home_assistant_core_update":
    # Home Assistant core (2026-11-10): the REAL elsewhere_apply.run (check_config, backup, the
    # patient wait) against backend/fixtures/fake_ha.py on 127.0.0.1, which really goes away and
    # comes back: on the new version (scenario hacore and anything else) or on the old one
    # (hacore-none: the Supervisor rolled back). Its requests land in fake-ha-requests.json.
    backend = os.path.join(HERE, "..", "..", "backend")
    sys.path[:0] = [backend, os.path.join(backend, "fixtures")]
    import fake_ha
    story = "rollback" if os.environ.get("RIVET_FAKE_SCENARIO") == "hacore-none" else "ok"
    srv = fake_ha.FakeHA(story, down_s=4.0, progress_polls=2).start()
    os.environ.update(srv.env(), RIVET_HA_POLL_S="0.5")
    import rivet_apply
    rc = rivet_apply.main(sys.argv[1:])
    sd = os.environ.get("RIVET_STATE_DIR") or os.path.expanduser("~/.local/state/rivet")
    with open(os.path.join(sd, "fake-ha-requests.json"), "w") as fh:
        json.dump([[m, p] for m, p, _d in srv.requests], fh)
    srv.stop()
    sys.exit(rc)

if os.environ.get("RIVET_FAKE_SCENARIO") in ("haos", "lanes") and "--other-update" in sys.argv \
        and sys.argv[sys.argv.index("--other-update") + 1] == "ha:update.home_assistant_operating_system_update":
    # Home Assistant OS (2026-12-29): the REAL ha_system.py against fake_ha.py, whose "VM" reboots. The
    # first run comes back on the old version, the next one on the new. Requests: fake-ha-requests-<n>.json.
    backend = os.path.join(HERE, "..", "..", "backend")
    sys.path[:0] = [backend, os.path.join(backend, "fixtures")]
    import fake_ha
    sd = os.environ.get("RIVET_STATE_DIR") or os.path.expanduser("~/.local/state/rivet")
    first = not os.path.exists(os.path.join(sd, "fake-ha-requests-1.json"))
    lanes = os.environ["RIVET_FAKE_SCENARIO"] == "lanes"          # goes well at once, and takes its time
    srv = fake_ha.FakeHA("rollback" if first and not lanes else "ok", kind="os", down_s=14.0 if lanes else 4.0, progress_polls=2).start()
    os.environ.update(srv.env(), RIVET_HA_POLL_S="0.5", RIVET_HA_BACK_OLD_S="2")
    import rivet_apply
    rc = rivet_apply.main(sys.argv[1:])
    with open(os.path.join(sd, "fake-ha-requests-%d.json" % (1 if first else 2)), "w") as fh:
        json.dump([[m, p] for m, p, _d in srv.requests], fh)
    srv.stop()
    sys.exit(rc)

_mrow = [sys.argv[i + 1] for i, a in enumerate(sys.argv[:-1]) if a in ("--other-update", "--other-remove", "--check-password")]
if _mrow and _mrow[0].startswith("machine:") and os.environ.get("RIVET_FAKE_SCENARIO") != "big":     # big: canned, below
    # Another machine (2026-12-27 b): the REAL rivet-apply (machines_apply.py) with
    # backend/fixtures/fake_ssh.py as ssh; the config and the fake machines' state are the ones
    # qa/fake-collect.py (machines-apply) left in the scratch state dir. Stories (2026-12-27 e, the
    # lines of the first real run): Homebrew has disabled openssl@3 and the app's installer wants the
    # password, so Homebrew ends partial and both are remembered; a unit fails after apt on the NAS. Nothing leaves this process tree.
    backend = os.path.join(HERE, "..", "..", "backend")
    sd = os.environ.get("RIVET_STATE_DIR") or os.path.expanduser("~/.local/state/rivet")
    env = dict(os.environ, RIVET_SSH_BIN=os.path.join(backend, "fixtures", "fake_ssh.py"),
               RIVET_MACHINES_FILE=os.path.join(sd, "qa-machines.json"),
               FAKE_SSH_STATE=os.path.join(sd, "fake-ssh-world.json"), FAKE_SSH_LOG=os.path.join(sd, "fake-ssh.log"),
               FAKE_SSH_UP="nas", FAKE_SSH_SLOW="0.3", FAKE_SSH_BREW="disabled,sudo", FAKE_SSH_AFTER="unit")
    if os.environ.get("RIVET_FAKE_SCENARIO") == "machines-password":    # 2026-12-27 h: the right one is FAKE_SSH_PASSWORD
        env.update(FAKE_SSH_AFTER="", FAKE_SSH_APT="nosudo")
    if os.environ.get("RIVET_FAKE_SCENARIO") == "machines-apple":        # 2026-12-27 k
        env.update(FAKE_SSH_AFTER="", FAKE_SSH_BREW="ok", FAKE_SSH_MACOS="nologin")
    if os.environ.get("RIVET_FAKE_SCENARIO") == "machines-remove":       # 2026-12-27 g; the app asks for the password (h)
        env.update(FAKE_SSH_OLD="leftover,rar,only", FAKE_SSH_REMOVE="caskpassword")
    if os.environ.get("RIVET_FAKE_SCENARIO") == "lanes":                 # 2026-12-30: all goes well, about 20 s
        env.update(FAKE_SSH_AFTER="", FAKE_SSH_BREW="ok", FAKE_SSH_SLOW=os.environ.get("QA_LANES_SSH_SLOW", "0.95"))
        if os.environ.get("QA_LANES_TAILSCALE"):                          # 2026-12-30 c: that system update restarted the
            env.update(FAKE_SSH_DOWN="laptop", FAKE_SSH_BACK="2")         # connection: the Mac answers at the third try
    os.execve(sys.executable, [sys.executable, os.path.join(backend, "rivet_apply.py")] + sys.argv[1:], env)

if "--other-update" in sys.argv and os.environ.get("RIVET_FAKE_SCENARIO") == "other-local" \
        and sys.argv[sys.argv.index("--other-update") + 1] == "ha:update.smart_plug_firmware":
    # 2026-12-29: the REAL local_actions.run: the config, the script (fixtures/local-action.sh) and the version the
    # fake plug is on ("world") are the ones qa/local_state.py wrote; Home Assistant is a small stand-in
    sys.path[:0] = [HERE, os.path.join(HERE, "..", "..", "backend")]
    import local_state
    srv = local_state.fake_ha()
    import rivet_apply
    rc = rivet_apply.main(sys.argv[1:])
    srv.shutdown()
    sys.exit(rc)

if "--other-update" in sys.argv and os.environ.get("RIVET_FAKE_SCENARIO") == "other-hacs" \
        and sys.argv[sys.argv.index("--other-update") + 1] == "ha:update.alexa_media_player_update":
    # 2026-12-13: the REAL elsewhere_apply.run_ha against fake_ha.py's `hacs` story (HTTP 500 with
    # HACS's "accept the warning first" in the body) -> result needs_you, an Open HACS link
    backend = os.path.join(HERE, "..", "..", "backend")
    sys.path[:0] = [backend, os.path.join(backend, "fixtures")]
    import fake_ha
    srv = fake_ha.FakeHA("hacs").start()
    os.environ.update(srv.env(), RIVET_HA_POLL_S="0.5")
    import rivet_apply
    rc = rivet_apply.main(sys.argv[1:])
    sd = os.environ.get("RIVET_STATE_DIR") or os.path.expanduser("~/.local/state/rivet")
    with open(os.path.join(sd, "fake-ha-requests.json"), "w") as fh:
        json.dump([[m, p] for m, p, _d in srv.requests], fh)
    srv.stop()
    sys.exit(rc)

def flood(step, n, long=4000, **extra):
    """2026-12-30, e2e flood: n lines as fast as the reader takes them, one in eight `long` characters long,
    through the REAL Emitter (stdout and apply.log, as rivet-apply does it). Returns the Emitter."""
    sys.path.insert(0, os.path.join(HERE, "..", "..", "backend"))
    import rivet_apply
    em = rivet_apply.Emitter()
    enough = os.path.join(os.environ["RIVET_STATE_DIR"], "flood-enough")
    i, end = 0, time.time() + float(os.environ.get("QA_FLOOD_MAX_S") or 30)
    # after the first n (no pause at all) 5,000 lines a second, until the driver has made its clicks
    while i < n or (step == "install" and not os.path.exists(enough) and time.time() < end):
        i += 1
        em.emit(step, "progress", pct=min(99, i * 100 // n), msg="[%5d] Upgrade package-%d" % (i, i),
                log="flood %d %s" % (i, ("scriptlet output " * (long // 17)) if i % 8 == 0 else "package-%d-0:1.2.3-4.fc44.x86_64" % i), **extra)
        if i >= n and i % int(os.environ.get("QA_FLOOD_BATCH") or 500) == 0:
            time.sleep(0.1)
    with open(os.path.join(os.environ["RIVET_STATE_DIR"], "flood-lines"), "a") as fh:
        fh.write("%s %d\n" % (step, i))
    return em


if "--other-update" in sys.argv and os.environ.get("RIVET_FAKE_SCENARIO") == "flood" and sys.argv[sys.argv.index("--other-update") + 1].startswith("ha:"):
    flood("other", 3000)

if "--other-update" in sys.argv:
    # Other software's Update / Install in HA (2026-10-31 b): a canned stream for the row,
    # nothing runs. The nginx image row always fails (the driver checks the red path).
    rid = sys.argv[sys.argv.index("--other-update") + 1]
    sd = os.environ.get("RIVET_STATE_DIR") or os.path.expanduser("~/.local/state/rivet")
    try:
        doc = json.load(open(os.path.join(sd, "state.json")))
    except Exception:
        doc = json.load(open(os.path.join(HERE, "..", "ui", "sample-state.json")))
    it = next((i for i in (doc.get("elsewhere") or {}).get("items", []) if i["id"] == rid), None)
    out = lambda e: print(json.dumps(dict({"ts": None, "pct": None, "msg": None, "log": None}, **e)), flush=True)
    if it is None:
        out({"step": "done", "status": "fail", "summary": "%s is not in the current list." % rid,
             "other": {"id": rid, "result": "refused", "item": None}})
        sys.exit(2)
    ha = it["source"] == "ha"
    _slow = 0.1 if os.path.exists(os.path.join(sd, "big-go")) else float(os.environ.get("FAKE_APPLY_SLOW") or 1)     # 2026-12-27 r: e2e newer needs a run long enough to queue a restart behind
    out({"step": "other", "status": "start", "pct": 0, "msg": "Updating %s\u2026" % it["name"],
         "log": ("POST /api/services/update/install {\"entity_id\": \"%s\"}" % it.get("entity_id")) if ha
         else "$ " + (it.get("command") or "")})
    for line in (["Installing %s\u2026 35%%" % it["name"], "Installing %s\u2026 80%%" % it["name"]] if ha else
                 ["Trying to pull %s..." % it["name"], "Error: initializing source docker://%s: pinging container registry registry-1.docker.io: Get \"https://registry-1.docker.io/v2/\": dial tcp: lookup registry-1.docker.io: no such host" % it["name"]]
                 if "nginx" in rid else ["changed 1 package in 1s", "1 package is looking for funding"]):
        time.sleep(0.4 * _slow)
        out({"step": "other", "status": "progress", "msg": line[:200], "log": line})
    if os.environ.get("RIVET_FAKE_SCENARIO") == "big":
        # the ninth row waits for the page's script (big-more), the 26th too (big-go), printing meanwhile: on a busy PC the
        # run would otherwise be over before the script has looked at it
        with open(os.path.join(sd, "big-rows"), "a") as fh:
            fh.write("x")
            fh.flush()
            nth = os.fstat(fh.fileno()).st_size
        waits = [] if nth <= 8 else ["big-more", "big-go"] if nth <= 25 else ["big-go"]
        end = time.time() + 240
        while waits and time.time() < end and not any(os.path.exists(os.path.join(sd, w)) for w in waits):
            out({"step": "other", "status": "progress", "msg": "Still working", "log": "Still working"})
            time.sleep(0.5)
    time.sleep(0.4 * _slow)
    if os.environ.get("RIVET_FAKE_SCENARIO") == "abuse" and ha:
        # 2026-11-01 abuse pass: Home Assistant goes away after the first HA row of a run
        marker = os.path.join(sd, "fake-ha-gone")
        if os.path.exists(marker):
            sys.path.insert(0, os.path.join(HERE, "..", "..", "backend"))
            import elsewhere_apply as EA
            why = ("could not reach Home Assistant at http://homeassistant.local:8123 (connection refused); "
                   "nothing was installed")
            row = dict(it, last_run={"at": None, "result": "failed", "note": why})
            EA.patch_state(row, __import__("pathlib").Path(sd, "state.json"))
            out({"step": "other", "status": "fail", "pct": 100, "msg": why})
            out({"step": "done", "status": "fail", "summary": "%s: %s." % (it["name"], why), "cause": why,
                 "other": {"id": rid, "result": "failed", "item": row, "unreachable": True}})
            sys.exit(1)
        open(marker, "w").close()
    if os.environ.get("RIVET_FAKE_SCENARIO") == "other-fix" and "alexa_media_player" in rid:
        # the 2026-11-01 failure as it was, patched into the scratch state.json (Fix it reads it)
        sys.path.insert(0, os.path.join(HERE, "..", "..", "backend"))
        import elsewhere_apply as EA
        why = "Home Assistant stopped without installing it (still v5.18.0); see Settings \u203a System \u203a Logs"
        row = dict(it, last_run={"at": None, "result": "failed", "note": why})
        EA.patch_state(row, __import__("pathlib").Path(sd, "state.json"))
        out({"step": "other", "status": "fail", "pct": 100, "msg": why})
        out({"step": "done", "status": "fail", "summary": "%s: %s." % (it["name"], why), "cause": why,
             "other": {"id": rid, "result": "failed", "item": row}})
        sys.exit(1)
    if "nginx" in rid:
        why = "podman exited 125: Error: initializing source docker://%s: no such host" % it["name"]
        out({"step": "other", "status": "fail", "pct": 100, "msg": why})
        out({"step": "done", "status": "fail", "summary": "%s was not updated (%s)." % (it["name"], why), "cause": why,
             "other": {"id": rid, "result": "failed", "item": dict(it, last_run={"result": "failed", "note": why})}})
        sys.exit(1)
    row = dict(it, status="updated", installed=it.get("latest"), action=None, confirm=False)
    pending = ha and it.get("kind") == "integration"      # HACS: loads only after a core restart
    msg = ("%s %s is downloaded; Home Assistant restarts to load it." if pending else "%s is now %s.") % (it["name"], it.get("latest"))
    if pending:
        row["restart_pending"] = True
    p = __import__("pathlib").Path(sd, "state.json")
    if p.exists():                       # like the real rivet-apply: the row is patched on disk
        sys.path.insert(0, os.path.join(HERE, "..", "..", "backend"))
        import elsewhere_apply as EA
        EA.patch_state(row, p)
    out({"step": "other", "status": "ok", "pct": 100, "msg": msg})
    out({"step": "done", "status": "ok", "summary": msg,
         "other": {"id": rid, "result": "installed" if ha else "updated", "item": row, "restart_pending": pending}})
    sys.exit(0)

if "--verify-kmod" in sys.argv:
    # the app's re-check after a "nothing to run" diagnosis (2026-10-12): module fine
    kver = "7.2.9-201.fc44.x86_64"
    for e in [
        {"step": "verify", "status": "start", "pct": 0, "msg": "Verifying the NVIDIA module for %s\u2026" % kver, "log": None},
        {"step": "verify", "status": "progress", "pct": 50, "msg": "kmod-nvidia-%s: present" % kver, "log": None},
        {"step": "verify", "status": "progress", "pct": 90, "msg": "modinfo -k %s nvidia: ok" % kver, "log": None},
        {"step": "verify", "status": "ok", "pct": 100, "msg": "NVIDIA module verified for the new kernel.", "log": None},
        {"step": "done", "status": "ok", "pct": 100, "msg": None, "log": None, "reboot_required": True,
         "kmod_verified": True, "kver": kver,
         "summary": "The NVIDIA module is verified for %s. A reboot is needed to finish." % kver},
    ]:
        print(json.dumps(e), flush=True)
        time.sleep(0.1)
    sys.exit(0)

if "--release-reboot" in sys.argv:
    # the bridge's Restart now on a downloaded release: never reboots here, just says so
    v = sys.argv[sys.argv.index("--release-reboot") + 1]
    with open(os.path.join(os.environ.get("RIVET_STATE_DIR", "/tmp"), "release-reboot.calls"), "a") as fh:
        fh.write("--release-reboot %s\n" % v)
    for e in [
        {"step": "release", "status": "progress", "pct": None, "msg": "Asking for permission\u2026", "log": None},
        {"step": "release", "status": "start", "pct": None, "msg": "Restarting into the Fedora %s installer\u2026" % v,
         "log": "pkexec dnf5 system-upgrade reboot -y"},
        {"step": "done", "status": "ok", "pct": 100, "msg": None, "log": None, "reboot_required": True,
         "kmod_verified": None, "summary": "Restarting now to install Fedora %s." % v,
         "release": {"version": int(v), "downloaded": True, "rebooting": True}},
    ]:
        print(json.dumps(e), flush=True)
    sys.exit(0)

plan = json.load(open(sys.argv[sys.argv.index("--plan") + 1]))
scenario = os.environ.get("RIVET_FAKE_SCENARIO", "ok")
n = len(plan["items"])


def flooded():
    """The system update of e2e flood: 12,000 lines and more during Install, then all is well."""
    lines = int(os.environ.get("QA_FLOOD_LINES") or 12000)
    print(json.dumps({"step": "download", "status": "ok", "pct": 100, "msg": "Downloaded.", "log": None}), flush=True)
    em = flood("install", lines)
    em.emit("install", "ok", pct=100, msg="RPM transaction complete.")
    em.done("ok", reboot_required=False, kmod_verified=None, summary="Applied %d package(s)." % lines,
            results={"dnf": {"planned": lines, "installed": lines, "missing": [], "leftover": []}})
    return 0


def simple():
    evs = [
        {"step": "download", "status": "start", "pct": 0, "msg": "resolving", "log": "Resolving %d updates" % n},
        {"step": "download", "status": "ok", "pct": 100, "msg": "done", "log": "GPG ok"},
        {"step": "install", "status": "start", "pct": 0, "msg": "transaction", "log": "Running transaction"},
        "stray tool output, not json",
        "",
    ]
    if scenario == "crash":
        evs += [{"step": "install", "status": "progress", "pct": 41, "msg": "Upgrade mesa-dri-drivers-0:26.1.4-1.fc44.x86_64",
                 "log": "mesa-dri-drivers-0:26.1.4-1.fc44.x86_64"}]
    elif scenario == "kmodfail":
        # 2026-10-12 20:03: everything installed, verify raced depmod -> done fail, kmod_verified false
        kver = "7.2.9-201.fc44.x86_64"
        cause = ("The NVIDIA kernel module for the new kernel could not be verified \u2014 do not reboot "
                 "until it is.")
        evs += [
            {"step": "install", "status": "ok", "pct": 100, "msg": "RPM transaction complete.", "log": None,
             "verify": {"planned": n, "installed": n, "missing": [], "leftover": []}},
            {"step": "akmod", "status": "start", "pct": 0, "msg": "Waiting for the NVIDIA module to build for %s\u2026" % kver, "log": None},
            {"step": "akmod", "status": "ok", "pct": 100, "msg": "kmod-nvidia-%s is installed." % kver, "log": None},
            {"step": "verify", "status": "start", "pct": 0, "msg": "Verifying the NVIDIA module for %s\u2026" % kver, "log": None},
            {"step": "verify", "status": "progress", "pct": 50, "msg": "kmod-nvidia-%s: present" % kver, "log": None},
            {"step": "verify", "status": "progress", "pct": 90, "msg": "modinfo -k %s nvidia: FAILED" % kver, "log": None},
            {"step": "verify", "status": "fail", "pct": 100, "msg": "NVIDIA module NOT verified \u2014 do not reboot yet.", "log": None},
            {"step": "done", "status": "fail", "pct": 100, "log": None, "reboot_required": True, "kmod_verified": False,
             "msg": "Finished with errors: %d package(s). %s" % (n, cause),
             "summary": "Finished with errors: %d package(s). %s A reboot is needed to finish." % (n, cause),
             "cause": cause, "error": None, "warnings": [],
             "results": {"dnf": {"planned": n, "installed": n, "missing": [], "leftover": []}}},
        ]
    elif scenario == "release" and any(i.startswith("release:") for i in plan["items"]):
        # 2026-11-03: the newer Fedora in the plan, last, as rivet_apply.apply_release streams it
        v = next(i for i in plan["items"] if i.startswith("release:")).split(":", 1)[1]
        m = n - 1
        evs += [
            {"step": "install", "status": "ok", "pct": 100, "msg": "RPM transaction complete.", "log": None},
            {"step": "release", "status": "start", "pct": 0, "msg": "Downloading Fedora %s\u2026" % v, "log": None},
            {"step": "release", "status": "progress", "pct": None, "msg": "Leaving out 1 repo with no Fedora %s build yet: copr:copr.fedorainfracloud.org:someone:tool" % v, "log": None},
            {"step": "release", "status": "progress", "pct": None, "msg": "Asking for permission\u2026", "log": None},
            {"step": "release", "status": "progress", "pct": None, "msg": "dnf5 system-upgrade download \u2026",
             "log": "pkexec dnf5 system-upgrade download --releasever=%s -y --disable-repo=copr:copr.fedorainfracloud.org:someone:tool" % v},
            {"step": "release", "status": "progress", "pct": None, "msg": "Fedora %s is 3.1 GiB to download." % v,
             "log": "Total size of inbound packages is 3.1 GiB. Need to download 3.1 GiB."},
            {"step": "release", "status": "progress", "pct": 6, "msg": "[  120/1834] glibc-0:2.43-1.fc%s.x86_64" % v,
             "log": "[  120/1834] glibc-0:2.43-1.fc%s.x86_64  100%% | 12.4 MiB/s | 2.3 MiB | 00m00s" % v},
            {"step": "release", "status": "progress", "pct": 49, "msg": "[  900/1834] kernel-core-0:7.3.2-300.fc%s.x86_64" % v,
             "log": "[  900/1834] kernel-core-0:7.3.2-300.fc%s.x86_64  100%% | 30.1 MiB/s | 61.0 MiB | 00m02s" % v},
            {"step": "release", "status": "progress", "pct": 99, "msg": "[ 1834/1834] zlib-ng-compat-0:2.3.1-1.fc%s.x86_64" % v,
             "log": "[ 1834/1834] zlib-ng-compat-0:2.3.1-1.fc%s.x86_64  100%% | 1.1 MiB/s | 0.1 MiB | 00m00s" % v},
            {"step": "release", "status": "ok", "pct": 100, "msg": "Fedora %s is downloaded (3.1 GiB). Restart to install it." % v, "log": None},
            {"step": "done", "status": "ok", "pct": 100, "log": None, "reboot_required": True, "kmod_verified": None,
             "msg": "Applied %d package(s), Fedora %s downloaded. Restart to install Fedora %s." % (m, v, v),
             "summary": "Applied %d package(s), Fedora %s downloaded. Restart to install Fedora %s." % (m, v, v),
             "cause": None, "error": None, "warnings": [],
             "results": {"dnf": {"planned": m, "installed": m, "missing": [], "leftover": []},
                         "release": {"version": int(v), "downloaded": True, "status": "ok", "disabled_repos": ["copr:copr.fedorainfracloud.org:someone:tool"], "size": "3.1 GiB", "packages": 1834, "nvidia": True, "cause": None}},
             "release": {"version": int(v), "downloaded": True, "status": "ok", "size": "3.1 GiB", "nvidia": True}},
        ]
    elif scenario in ("lanes", "big"):
        # 2026-12-30: a kernel day of about 18 s, ending in a verified module and a restart to offer
        pk = ["kernel-core", "mesa-dri-drivers", "systemd", "glibc", "firefox", "selinux-policy"]
        evs += [{"step": "install", "status": "progress", "pct": 15 * (i + 1), "msg": "Upgrade " + x, "log": "Upgrade " + x} for i, x in enumerate(pk)]
        evs += [
            {"step": "install", "status": "ok", "pct": 100, "msg": "RPM transaction complete.", "log": None},
            {"step": "akmod", "status": "start", "pct": 0, "msg": "Waiting for the NVIDIA module to build\u2026", "log": None},
            {"step": "akmod", "status": "ok", "pct": 100, "msg": "The NVIDIA module is built.", "log": None},
            {"step": "verify", "status": "ok", "pct": 100, "msg": "The NVIDIA module is verified.", "log": None},
            {"step": "done", "status": "ok", "pct": 100, "msg": "Applied %d package(s)." % n, "log": None,
             "reboot_required": True, "kmod_verified": True, "summary": "Applied %d package(s)." % n},
        ]
    else:
        evs += [
            {"step": "install", "status": "ok", "pct": 100, "msg": "RPM transaction complete.", "log": None},
            {"step": "done", "status": "ok", "pct": 100, "msg": "Applied %d package(s)." % n, "log": None,
             "reboot_required": False, "kmod_verified": None, "summary": "Applied %d package(s)." % n},
        ]
    for e in evs:
        print(json.dumps(e) if isinstance(e, dict) else e, flush=True)
        end = time.time() + 240          # e2e big: the system update is not over before the page's script has looked at it
        while scenario == "big" and isinstance(e, dict) and e.get("pct") == 45 and time.time() < end \
                and not os.path.exists(os.path.join(os.environ["RIVET_STATE_DIR"], "big-go")):
            time.sleep(0.2)
        time.sleep(float(os.environ.get("QA_LANES_SYS", "1.2")) if scenario in ("lanes", "big") else 0.15)
    return 3 if scenario == "crash" else 1 if scenario == "kmodfail" else 0


def real_backend():
    backend = os.path.join(HERE, "..", "..", "backend")
    sys.path.insert(0, backend)
    sys.path.insert(0, os.path.join(backend, "fixtures"))
    import rivet_apply as A
    from fake_dnf import FakeWorld

    state = json.load(open(os.path.join(HERE, "..", "ui", "sample-state.json")))
    extra = json.load(open(os.path.join(backend, "fixtures", "state-selfupdate.json")))
    have = {i["id"] for g in state["groups"] for i in g["items"]}
    dnf = next(g for g in state["groups"] if g["id"] == "dnf")
    ids = list(plan["items"])
    for it in extra["groups"][0]["items"]:          # the updater rides along, as on 09-21
        if it["name"] in ("dnf5daemon-server", "libdnf5", "systemd") and it["id"] not in have:
            dnf["items"].append(it)
            ids.append(it["id"])
    for g in state["groups"]:
        for it in g["items"]:
            it["_scope"] = "user"
            it["blocked_by"] = None

    items = [i for i in dnf["items"] if i["id"] in ids]
    world = FakeWorld.from_items(items)
    world.pace = 0.04
    world.install(A)
    A.AKMOD_POLL_S = 0
    A.stream_cmd = lambda cmd, em, step, **kw: 0          # no flatpak, no fwupdmgr
    if scenario == "cancel":
        # 2026-11-01 abuse pass: the polkit dialog for the rpm transaction is cancelled
        world.raise_tx = {0: "GDBus.Error:org.freedesktop.DBus.Error.AccessDenied: Not authorized"}
        world.drop = {i["name"] for i in items}
        world.journal = {"self_restart": False, "error": None}
    elif scenario == "warn":
        world.fail_tx = {1}
        world.journal = {"self_restart": True, "error":
                         "WARNING [rpm] %transfiletriggerpostun(systemd-259.9-1.fc44.x86_64) "
                         "scriptlet failed, signal 15"}
    else:
        world.fail_tx = {0}
        world.drop = {i["name"] for i in items if i["name"].startswith("gstreamer1")}
        world.journal = {"self_restart": False, "error":
                         "ERROR [rpm] unpacking of archive failed on file "
                         "/usr/lib64/libgstreamer-1.0.so.0.2807.0: cpio: write failed - "
                         "No space left on device"}
    return A.run_real(A.Emitter(), ids, resolve_only=False, state=state)


if scenario == "flood":
    sys.exit(flooded())
sys.exit(real_backend() if scenario in ("warn", "fail", "cancel") else simple())
