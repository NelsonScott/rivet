#!/usr/bin/env python3
"""Stand-in for rivet-collect: after a pause, write sample-state.json as the new state.

RIVET_FAKE_SCENARIO=held: the `held` group comes from the REAL collector run against the fake
flatpak world (backend/fixtures/fake_held.py), so the row follows what try / keep / rollback
did. Once 3.16.30 has been marked bad, "Flathub" publishes 3.16.31.
RIVET_FAKE_SCENARIO=release (2026-11-03): the sample plus the newer-Fedora row, built by the
REAL backend/release.py + rules from a canned check (Fedora 45 out, one repo without it).
RIVET_FAKE_SCENARIO=machines (2026-12-27): the sample plus Other machines, read by the REAL
backend/machines.py through backend/fixtures/fake_ssh.py (a Mac, a Pi that patches itself, a NAS
that answered an hour ago and is off now, a box that refuses the key). No ssh, no network.
RIVET_FAKE_SCENARIO=machines-apply (2026-12-27 b): the same machines with `"apply": true` on the Mac,
the Pi and the NAS (which answers, and is `hold_when_unwell`); this Mac's Tailscale is set to
install its own updates (the read-only scenario's is not). The config and the fake machines'
state live in the scratch state dir, where qa/fake-apply.py finds them for the REAL rivet-apply.
RIVET_FAKE_SCENARIO=machines-tailscale (2026-12-27 f): the same, but this Mac's Tailscale does not
update itself yet. From the third check on it has been behind for 15 days (machines-tailscale.json aged).
RIVET_FAKE_SCENARIO=machines-apple (2026-12-27 k): the Mac with Apple's own updates waiting, "apply" on.
RIVET_FAKE_SCENARIO=machines-password (2026-12-27 h): the same, after a first run: on the Mac one app whose
installer wants the password and one disabled formula are left, and the NAS wants a password for apt.
RIVET_FAKE_SCENARIO=machines-fix (2026-12-27 i): machines-apply, where the Mac still has what the update
left off until Fix it puts it right (a check in between must keep showing it).
RIVET_FAKE_SCENARIO=machines-routine (2026-12-27 s): a Mac with "apply": true and no answer about routine
work, yellow for one new major version (ffmpeg), with an app Homebrew dropped. After every check the REAL `rivet-apply --routine` starts
on its own (qa/fake-apply.py), as rivet-routine.service does; the answer stays in the scratch config.
RIVET_FAKE_SCENARIO=leftovers (2026-12-30): the REAL rivet-collect on the made-up PC of fake_leftovers.py (box.json in
the scratch state dir, where qa/fake-apply.py changes it): pending updates that went in are gone, so are leftovers.
RIVET_FAKE_SCENARIO=lanes (2026-12-30): machines-apply and haos in one state.json, for a run on all of them at once.
"""
import json, os, subprocess, sys, time
here = os.path.dirname(os.path.abspath(__file__))
_end = time.time() + float(os.environ.get("QA_COLLECT_S") or 1.5)      # e2e window-result: long, until its script has seen enough
while time.time() < _end and not os.path.exists(os.path.join(os.environ.get("RIVET_STATE_DIR") or "/nonexistent", "collect-enough")):
    time.sleep(min(0.1, max(0, _end - time.time())))
doc = json.load(open(os.path.join(here, "..", "ui", "sample-state.json")))
doc["status"] = "ok"
p = os.path.join(os.environ.get("RIVET_STATE_DIR") or os.path.expanduser("~/.local/state/rivet"), "state.json")
os.makedirs(os.path.dirname(p), exist_ok=True)
with open(os.path.join(os.path.dirname(p), "fake-collect.calls"), "a") as _fh:   # qa-e2e "steam" counts these
    _fh.write(" ".join(sys.argv) + "\n")

if os.environ.get("RIVET_FAKE_SCENARIO") == "leftovers":
    backend, sd = os.path.join(here, "..", "..", "backend"), os.path.dirname(p)
    sys.path[:0] = [backend, os.path.join(backend, "fixtures")]
    import fake_leftovers
    box = fake_leftovers.Box(os.path.join(sd, "box.json"))
    if not box.path.exists():
        box.programs()
    box.save()
    json.dump(fake_leftovers.collect_fixture(box), open(os.path.join(sd, "fixture.json"), "w"))
    env = dict(os.environ, RIVET_RPM_FACTS=os.path.join(sd, "box.json"), RIVET_NO_NOTIFY="1", RIVET_NO_HEALTH="1", RIVET_NO_RELEASE="1")
    os.execve(sys.executable, [sys.executable, os.path.join(backend, "rivet_collect.py"), "--no-llm", "--quiet", "--fixture", os.path.join(sd, "fixture.json")], env)

if os.environ.get("RIVET_FAKE_SCENARIO") == "big":        # 2026-12-30: 300 updates, 60 rows on three machines; a check drops what was updated
    sys.path.insert(0, here)
    import big_state
    was = {i["id"]: i for i in ((json.load(open(p)).get("elsewhere") or {}).get("items") or [])} if os.path.exists(p) else {}
    big_state.big(doc)
    doc["elsewhere"]["items"] = [i for i in doc["elsewhere"]["items"] if (was.get(i["id"]) or {}).get("status") != "updated"]

if os.environ.get("RIVET_FAKE_SCENARIO") == "release":
    sys.path.insert(0, os.path.join(here, "..", "..", "backend"))
    import release, rules, triage
    row = release.item(release.check(fixture={"version": 45, "current": 44, "checked_repos": 14,
                                              "missing_repos": ["copr:copr.fedorainfracloud.org:someone:tool"]}))
    rules.apply_rules([row], steam_running=False)
    d = triage.deterministic(row)
    row["verdict"], row["reasoning"] = d["verdict"], d["reasoning"]
    dnf = next(g for g in doc["groups"] if g["id"] == "dnf")
    dnf["items"].append(row)
    doc["summary"]["total"] += 1
    doc["flags"]["reboot_required"] = True
    doc["host"]["os"] = "Fedora Linux 44 (Workstation Edition)"

if os.environ.get("RIVET_FAKE_SCENARIO") in ("machines", "machines-apply", "machines-tailscale", "machines-password", "machines-remove", "machines-fix", "machines-apple", "machines-routine", "lanes"):
    import datetime, tempfile
    password = os.environ["RIVET_FAKE_SCENARIO"] == "machines-password"
    applying = os.environ["RIVET_FAKE_SCENARIO"] != "machines"
    tailscale = os.environ["RIVET_FAKE_SCENARIO"] == "machines-tailscale"
    if os.environ["RIVET_FAKE_SCENARIO"] == "machines-remove":       # 2026-12-27 g: only old packages are left
        os.environ["FAKE_SSH_OLD"] = "leftover,rar,only"
    backend = os.path.join(here, "..", "..", "backend")
    sys.path.insert(0, backend)
    import elsewhere, machines
    on = {"apply": True} if applying else {}
    cfg = os.path.join(os.path.dirname(p), "qa-machines.json") if applying else \
        os.path.join(tempfile.mkdtemp(prefix="rivet-qa-machines-"), "machines.json")
    if not (os.environ["RIVET_FAKE_SCENARIO"] == "machines-routine" and os.path.exists(cfg)):      # the answer is in it
        json.dump({"machines": [dict({"host": "laptop", "label": "MacBook", "kind": "mac"}, **on),
                                dict({"host": "pi@raspberrypi.local", "label": "Pi", "kind": "debian", "id": "pi"}, **on),
                                dict({"host": "nas", "label": "NAS", "kind": "debian"}, **on, **({"hold_when_unwell": True} if applying and not password else {})),
                                {"host": "backup@vault", "label": "Backup box", "kind": "debian"}]}, open(cfg, "w"))
    routine = os.environ["RIVET_FAKE_SCENARIO"] == "machines-routine"
    if routine:
        os.environ.update(FAKE_SSH_OLD="rar")
    if applying:                                         # what rivet-apply "upgraded" shows in the next read
        os.environ["FAKE_SSH_TS_AUTO"] = "" if tailscale else "1"     # does this Mac's Tailscale install its own updates
        memory = os.path.join(os.path.dirname(p), "machines-tailscale.json")
        if tailscale and os.path.exists(memory) and len(open(os.path.join(os.path.dirname(p), "fake-collect.calls")).readlines()) >= 3:
            aged = json.load(open(memory))
            aged["laptop"]["since"] = (datetime.datetime.now().astimezone() - datetime.timedelta(days=15, hours=1)).isoformat()
            json.dump(aged, open(memory, "w"))
        os.environ["FAKE_SSH_STATE"] = os.path.join(os.path.dirname(p), "fake-ssh-world.json")
    if password and not os.path.exists(os.environ["FAKE_SSH_STATE"]):    # what the first run left behind
        import machines_left
        json.dump({"brew_done": ["ffmpeg", "gh", "jq", "ripgrep", "aom", "libpng", "x265"]}, open(os.environ["FAKE_SSH_STATE"], "w"))
        machines_left.record("laptop", "brew", {"maccy": ("2.8.0", machines_left.PASSWORD), "openssl@3": ("3.5.4", "Homebrew no longer offers it")}, [])
        machines_left.record("nas", "apt", {"docker-ce": ("5:29.1.3-1~debian.13~trixie", machines_left.APT_PASSWORD),
                                            "syncthing": ("2.0.12", machines_left.APT_PASSWORD)}, [])

    class Ctx(elsewhere.Ctx):
        def http_json(self, url, **kw):                 # Tailscale's release feed, canned
            return {"Version": "1.90.6", "MacZipsVersion": "1.90.8"}

    def read(prev, up):
        os.environ["FAKE_SSH_UP"] = up
        env = dict(os.environ, RIVET_SSH_BIN=os.path.join(backend, "fixtures", "fake_ssh.py"))
        return machines.collect(Ctx(deadline=time.monotonic() + 30, env=env, prev=prev), cfg)

    prev = None
    if applying and os.path.exists(p):                   # as the real collector: what an update left off stays (2026-12-27 i)
        prev = json.load(open(p)).get("elsewhere")
        prev = prev if (prev or {}).get("machines") else None
    if os.environ["RIVET_FAKE_SCENARIO"] == "machines-fix":
        os.environ["FAKE_SSH_AFTER"] = "service,unlinked,missing"
    first = read(prev, "nas")                            # an hour ago the NAS answered
    ago = (datetime.datetime.now().astimezone() - datetime.timedelta(hours=1)).replace(microsecond=0).isoformat()
    for it in ([] if applying else first["items"]):
        it["checked_at"] = ago
    for m in ([] if applying else first["machines"]):
        m["reached_at"] = m["reached_at"] and ago
    r = first if applying else read({"machines": first["machines"], "items": first["items"]}, "")     # now it is off
    ew = doc["elsewhere"]
    ew["items"] = [i for i in ew["items"] if i.get("source") != "machine"] + [elsewhere.decide_action(i) for i in r["items"]]
    ew["machines"] = r["machines"]
    ew["checked_at"] = datetime.datetime.now().astimezone().isoformat()      # as the real collector: a new time per check (the page drops run results on it)
    ew["sources"].append({"id": "machine", "title": "Other machines", "status": r["status"], "checked": r["checked"],
                          "stale": sum(1 for i in r["items"] if i["status"] == "ok"), "error": None, "hint": None,
                          "checked_at": ew.get("checked_at"), "duration_ms": 0, "v": elsewhere.ROW_VERSION})
    ew["counts"] = {k: sum(1 for i in ew["items"] if i["status"] == v)
                    for k, v in (("stale", "ok"), ("failed", "failed"), ("cant_check", "cant_check"))}

if os.environ.get("RIVET_FAKE_SCENARIO") in ("hacore", "hacore-none"):
    # 2026-11-10: the Home Assistant core row investigated by the REAL backend/ha_core.py: canned
    # release notes and a fake Home Assistant from backend/fixtures/fake_ha.py on 127.0.0.1, and
    # qa/fake-claude.py as claude (core-touches: MQTT is in use -> red; core-none: nothing in use is
    # touched -> a yellow monthly release). Nothing leaves this machine.
    backend = os.path.join(here, "..", "..", "backend")
    sys.path[:0] = [backend, os.path.join(backend, "fixtures")]
    none = os.environ["RIVET_FAKE_SCENARIO"] == "hacore-none"
    os.environ.update(RIVET_CLAUDE_BIN=os.path.join(here, "fake-claude.py"),
                      FAKE_CLAUDE_MODE="core-none" if none else "core-touches")
    import fake_ha
    srv = fake_ha.FakeHA(components=fake_ha.COMPONENTS_NONE if none else None).start()
    import elsewhere, ha_core
    ha_core.GH_RELEASES, ha_core.SITE_OVERRIDE = srv.url + "/gh/", srv.url
    items = doc["elsewhere"]["items"]
    row = next(i for i in items if i["id"] == "ha:update.home_assistant_core_update")
    for k in ("core_check", "risk"):
        row.pop(k, None)
    row["ai"] = []
    ha_core.investigate([row], use_ai=True, ctx=elsewhere.Ctx(env=srv.env()),
                        log=lambda m: print(m, file=sys.stderr))
    elsewhere.decide_action(row)
    srv.stop()

if os.environ.get("QA_LANES_TAILSCALE"):
    # 2026-12-30 b, e2e other-lanes-after: a system update that restarts what the other machines are reached over
    dnf = next(g for g in doc["groups"] if g["id"] == "dnf")
    dnf["items"].insert(0, dict(next(i for i in dnf["items"] if i["name"] == "openssl"), id="dnf:tailscale", name="tailscale", display_name="tailscale",
                                ref="tailscale-1.92.0-1.x86_64", to="1.92.0-1", verdict="Restarts the VPN.", badge=None, risk="yellow", advisory=None))
    dnf["items"][0]["from"] = "1.90.8-1"
    doc["summary"]["total"] += 1

if os.environ.get("RIVET_FAKE_SCENARIO") in ("haos", "lanes"):
    # 2026-12-29: the Home Assistant OS row as the REAL collect_ha makes it from a fake Home Assistant
    backend = os.path.join(here, "..", "..", "backend")
    sys.path[:0] = [backend, os.path.join(backend, "fixtures")]
    import elsewhere, fake_ha
    srv = fake_ha.FakeHA(kind="os").start()
    (row,) = elsewhere.collect_ha(elsewhere.Ctx(env=srv.env()))["items"]
    srv.stop()
    items = doc["elsewhere"]["items"]
    at = next(n for n, i in enumerate(items) if i["id"] == row["id"])
    items[at] = elsewhere.decide_action(dict(row, what=items[at]["what"]))

if os.environ.get("RIVET_FAKE_SCENARIO") == "held":
    backend = os.path.join(here, "..", "..", "backend")
    sys.path.insert(0, os.path.join(backend, "fixtures"))
    from fake_held import C31, REF, World, hold_entry
    state_dir = os.path.dirname(p)
    verify = dict(hold_entry()["verify"], alive_seconds=6, quick_exit_seconds=1)
    w = World(root=os.path.join(state_dir, "fake-world"), state_dir=state_dir, verify=verify)
    hold = w.holds()["holds"].get(REF) or {}
    if "3.16.30" in (hold.get("bad_versions") or []):
        world = w.read()
        world["remote"][REF] = {"version": "3.16.31", "commit": C31}
        w.write(world)
    # the real rivet_collect.py with the fake tools on PATH, in a scratch state dir so its
    # own state.json never reaches the app (only the merged document below does)
    import shutil
    scratch = os.path.join(state_dir, "collect-scratch")
    os.makedirs(scratch, exist_ok=True)
    shutil.copy(os.path.join(state_dir, "holds.json"), scratch)
    cp = subprocess.run([sys.executable, os.path.join(backend, "rivet_collect.py"), "--no-llm", "--quiet"],
                        env=dict(w.env, RIVET_STATE_DIR=scratch), capture_output=True, text=True, timeout=120)
    assert cp.returncode == 0, cp.stderr
    real = json.load(open(os.path.join(scratch, "state.json")))
    held = next(g for g in real["groups"] if g["id"] == "held")
    mock = next(g for g in doc["groups"] if g["id"] == "held")
    mock["items"] = held["items"] + [i for i in mock["items"] if i["hold_state"] == "known_bad"]
    doc["flags"].update(held_count=len(mock["items"]),
                        held_candidates=sum(1 for i in mock["items"] if i["hold_state"] == "candidate"))

tmp = p + ".tmp"
json.dump(doc, open(tmp, "w")); os.replace(tmp, p)

if os.environ.get("RIVET_FAKE_SCENARIO") == "machines-routine":      # systemd's OnSuccess=
    subprocess.Popen([sys.executable, os.path.join(here, "fake-apply.py"), "--routine"], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
