#!/usr/bin/env python3
"""Updating another machine (backend/machines_apply.py), against fixtures/fake_ssh.py only.

Every run here goes through the real subprocess path (rivet-apply's own code, the real argv and
quoting) with RIVET_SSH_BIN pointing at the fake, which keeps a small state file so that "after
the upgrade" really reads differently. No ssh runs and no machine is touched.

    python3 backend/tests/test_machines_apply.py
"""
import json
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
SCRATCH = Path(tempfile.mkdtemp(prefix="rivet-machines-apply-test-"))
os.environ["RIVET_STATE_DIR"] = str(SCRATCH / "state")
os.environ["RIVET_CONFIG_DIR"] = str(SCRATCH / "config")
(SCRATCH / "state").mkdir()

import elsewhere as E  # noqa: E402
import elsewhere_apply as EA  # noqa: E402
import machines as M  # noqa: E402
import machines_apply as MA  # noqa: E402
import other_fix  # noqa: E402
from common import STATE_DIR, STATE_PATH  # noqa: E402

FAKE = str(BACKEND / "fixtures" / "fake_ssh.py")
FEED = {"Version": "1.90.6", "MacZipsVersion": "1.90.8"}
BREW, TS, APT = "machine:laptop:brew", "machine:laptop:tailscale", "machine:nas:apt"
MACOS = "machine:laptop:su-macos"
FAKE_KEYS = ("FAKE_SSH_BREW", "FAKE_SSH_TS", "FAKE_SSH_TS_DOWN_S", "FAKE_SSH_APT", "FAKE_SSH_AFTER", "FAKE_SSH_UP",
             "FAKE_SSH_STATE", "FAKE_SSH_LOG", "RIVET_SSH_BIN", "RIVET_MACHINES_FILE")


class Em:
    """rivet-apply's Emitter, kept in a list."""

    def __init__(self):
        self.events, self.final = [], None

    def emit(self, step, status, pct=None, msg="", log=None, **extra):
        self.events.append({"step": step, "status": status, "msg": msg, "log": log})

    def done(self, status, **kw):
        self.final = dict(kw, status=status)

    def said(self) -> str:
        return "\n".join(f"{e['msg'] or ''} {e['log'] or ''}" for e in self.events)


class Ctx(E.Ctx):
    def http_json(self, url, **kw):                 # Tailscale's release feed, canned
        return FEED


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=SCRATCH))
        self.cfg, self.log, self.world = self.dir / "machines.json", self.dir / "ssh.log", self.dir / "world.json"
        for k in FAKE_KEYS:
            os.environ.pop(k, None)
        os.environ.update(RIVET_SSH_BIN=FAKE, RIVET_MACHINES_FILE=str(self.cfg), FAKE_SSH_STATE=str(self.world),
                          FAKE_SSH_LOG=str(self.log), FAKE_SSH_UP="nas")
        for f in ("health.json", "state.json"):
            (STATE_DIR / f).unlink(missing_ok=True)
        self.keep = (MA.POLL_S, MA.TAILSCALE_TIMEOUT_S, MA.CHECK_TIMEOUT_S)
        MA.POLL_S, MA.TAILSCALE_TIMEOUT_S = 0.2, 3.0

    def tearDown(self):
        MA.POLL_S, MA.TAILSCALE_TIMEOUT_S, MA.CHECK_TIMEOUT_S = self.keep
        for k in FAKE_KEYS:
            os.environ.pop(k, None)

    def config(self, **laptop):
        nas = laptop.pop("nas", {})
        self.cfg.write_text(json.dumps({"machines": [
            dict({"host": "laptop", "label": "MacBook", "kind": "mac", "apply": True}, **laptop),
            dict({"host": "nas", "label": "NAS", "kind": "debian", "apply": True}, **nas)]}))

    def collect(self, **laptop) -> dict:
        """The real collector through the fake ssh -> state.json in the scratch state dir."""
        self.config(**laptop)
        ctx = Ctx(deadline=time.monotonic() + 30, env=dict(os.environ))
        reg = [("machine", "Other machines", lambda _c: M.collect(ctx, self.cfg), 45, 0)]
        ew = E.collect(None, registry=reg)
        STATE_PATH.write_text(json.dumps({"schema": 1, "status": "ok", "elsewhere": ew}))
        self.log.write_text("")                     # what follows is the apply's own traffic
        return {i["id"]: i for i in ew["items"]}

    def state(self) -> dict:
        return json.loads(STATE_PATH.read_text())

    def row(self, rid) -> dict:
        return next(i for i in self.state()["elsewhere"]["items"] if i["id"] == rid)

    def tamper(self, rid, **facts):
        doc = self.state()
        for i in doc["elsewhere"]["items"]:
            if i["id"] == rid:
                i.update(facts)
        STATE_PATH.write_text(json.dumps(doc))

    def add_row(self, thing, **facts):
        doc = self.state()
        doc["elsewhere"]["items"].append(dict(
            {"id": f"machine:laptop:{thing}", "source": "machine", "name": thing, "machine": "laptop",
             "machine_label": "MacBook", "host": "laptop", "status": "ok", "action": "update", "confirm": False,
             "risk": "yellow", "installed": None, "latest": None, "severity": "unknown"}, **facts))
        STATE_PATH.write_text(json.dumps(doc))
        return f"machine:laptop:{thing}"

    def apply(self, rid, confirmed=True, **kw):
        em = Em()
        rc = EA.run(em, rid, self.state(), confirmed=confirmed, **kw)
        return rc, em

    def writes(self) -> list[str]:
        return [ln for ln in self.log.read_text().splitlines() if ln.startswith("APPLY ")] if self.log.exists() else []

    def traffic(self) -> list[str]:
        return [ln for ln in self.log.read_text().splitlines() if ln.strip()] if self.log.exists() else []

    def refused(self, rid, pattern, **kw):
        rc, em = self.apply(rid, **kw)
        self.assertEqual((rc, em.final["other"]["result"], em.final["status"]), (2, "refused", "fail"), em.final)
        self.assertRegex(em.final["summary"], pattern)
        self.assertEqual(self.traffic(), [], "a refusal must not open one ssh session")
        self.assertEqual(em.events, [])
        return em


class TheSwitch(Base):
    def test_off_by_default_everything_is_as_before(self):
        rows = self.collect(apply=False, nas={"apply": False})
        self.assertEqual({k: r["action"] for k, r in rows.items()},
                         {BREW: "copy", TS: "copy", MACOS: None, "machine:laptop:su-command-line-tools-for-xcode": None,
                          APT: "copy"})
        for r in rows.values():
            self.assertFalse(r["confirm"])
            for k in ("can_update", "does", "ask"):
                self.assertNotIn(k, r)
        ms = {m["id"]: m for m in self.state()["elsewhere"]["machines"]}
        self.assertEqual((ms["laptop"]["apply"], ms["laptop"]["hold_when_unwell"]), (False, False))

    def test_only_the_boolean_true_turns_it_on(self):
        for val in ("yes", "true", 1, "on", None, [True], {"x": 1}):
            self.cfg.write_text(json.dumps([{"host": "laptop", "kind": "mac", "apply": val, "hold_when_unwell": val}]))
            m = M.load_config(self.cfg)[0][0]
            self.assertEqual((m["apply"], m["hold_when_unwell"]), (False, False), val)
        self.cfg.write_text(json.dumps([{"host": "laptop", "kind": "mac", "apply": True, "hold_when_unwell": True}]))
        m = M.load_config(self.cfg)[0][0]
        self.assertEqual((m["apply"], m["hold_when_unwell"]), (True, True))

    def test_on_three_rows_get_update_and_nothing_else(self):
        rows = self.collect()
        self.assertEqual({k: r["action"] for k, r in rows.items()},
                         {BREW: "update", TS: "update", MACOS: None,
                          "machine:laptop:su-command-line-tools-for-xcode": None, APT: "update"})
        b = rows[BREW]
        self.assertTrue(b["confirm"])                       # yellow: ffmpeg 7 -> 9
        self.assertEqual(b["does"], ["brew upgrade -- ffmpeg gh jq ripgrep aom x265 libpng openssl@3",
                                     "brew upgrade --cask -- maccy"])
        self.assertTrue(rows[TS]["confirm"])                # ssh rides on Tailscale
        self.assertEqual(rows[TS]["does"], ["/Applications/Tailscale.app/Contents/MacOS/Tailscale update --yes"])
        self.assertFalse(rows[APT]["confirm"])              # no kernel, libc or the like among them
        self.assertEqual(rows[APT]["does"], ["sudo -n env DEBIAN_FRONTEND=noninteractive apt-get install "
                                             "--only-upgrade -y -- docker-ce syncthing"])
        self.assertEqual(rows[MACOS]["manual"], "Needs you at MacBook")
        ms = {m["id"]: m for m in self.state()["elsewhere"]["machines"]}
        self.assertTrue(ms["laptop"]["apply"])

    def test_one_machine_on_does_not_turn_the_other_on(self):
        rows = self.collect(nas={"apply": False})
        self.assertEqual((rows[BREW]["action"], rows[APT]["action"]), ("update", "copy"))

    def test_a_machine_that_did_not_answer_offers_nothing(self):
        first = self.collect()
        os.environ["FAKE_SSH_UP"] = ""                      # the NAS is off at the next check
        ctx = Ctx(deadline=time.monotonic() + 30, env=dict(os.environ), prev=self.state()["elsewhere"])
        r = M.collect(ctx, self.cfg)
        old = next(E.decide_action(i) for i in r["items"] if i["id"] == APT)
        self.assertTrue(old["as_of"])
        self.assertEqual((old["action"], old["confirm"]), ("copy", False))
        self.assertNotIn("can_update", old)
        self.assertEqual(first[APT]["action"], "update")


class WhichRows(unittest.TestCase):
    """plan(): the one function both the collector's mark and the run are built from."""

    def row(self, thing="brew", **facts):
        base = {"id": f"machine:m:{thing}", "source": "machine", "name": thing, "machine": "m", "machine_label": "Box",
                "host": "box", "status": "ok", "risk": "green", "installed": "1.0", "latest": "1.1", "severity": "minor"}
        return dict(base, **facts)

    def members(self, *names, **facts):
        return [dict({"name": n, "installed": "1", "latest": "2"}, **facts) for n in names]

    def test_homebrew_asks_only_when_yellow(self):
        p = MA.plan(self.row(members=self.members("jq", "gh") + self.members("maccy", cask=True), count=3))
        self.assertEqual((p["ask"], p["runs"]), (False, [("formula", ["jq", "gh"]), ("cask", ["maccy"])]))
        self.assertTrue(MA.plan(self.row(risk="yellow", members=self.members("jq")))["ask"])
        p = MA.plan(self.row(members=self.members("maccy", cask=True)))
        self.assertEqual(p["does"], ["brew upgrade --cask -- maccy"])

    def test_tailscale_asks_when_ssh_rides_on_it_or_on_a_major(self):
        self.assertTrue(MA.plan(self.row("tailscale", via_tailscale=True))["ask"])
        self.assertFalse(MA.plan(self.row("tailscale", via_tailscale=False))["ask"])
        self.assertTrue(MA.plan(self.row("tailscale", via_tailscale=False, severity="major"))["ask"])
        self.assertTrue(MA.plan(self.row("tailscale"))["ask"])            # not known = ask
        with self.assertRaises(EA.Refused):
            MA.plan(self.row("tailscale", latest=None))
        with self.assertRaises(EA.Refused):
            MA.plan(self.row("tailscale", installed="1.2", latest="1.1"))

    def test_apt_asks_for_a_core_package_and_leaves_a_self_patching_box_alone(self):
        self.assertFalse(MA.plan(self.row("apt", members=self.members("curl")))["ask"])
        self.assertTrue(MA.plan(self.row("apt", members=self.members("curl") + self.members("libc6", core=True)))["ask"])
        with self.assertRaisesRegex(EA.Refused, "installs these itself"):
            MA.plan(self.row("apt", self_handled=True, members=self.members("curl")))

    def test_names_that_could_be_read_as_anything_else_are_refused(self):
        for bad in ("-rf", "--cask", "a b", "a;b", "$(reboot)", "`id`", "a|b", "a&b", "a>b", "a'b", 'a"b', "a\nb",
                    "", "x" * 200, "é", "a\\b", "a*", "~root", 7, None):
            with self.assertRaises(EA.Refused, msg=repr(bad)):
                MA.plan(self.row(members=[{"name": bad}]))
            with self.assertRaises(EA.Refused, msg=repr(bad)):
                MA.plan(self.row("apt", members=[{"name": bad}]))
        for good in ("openssl@3", "homebrew/cask/maccy", "libstdc++6", "python3.13", "libc6:i386", "g++-14"):
            MA.plan(self.row(members=self.members(good)))

    def test_a_list_rivet_cannot_show_in_full_is_not_run(self):
        with self.assertRaisesRegex(EA.Refused, "only runs what it can show"):
            MA.plan(self.row(members=self.members("a", "b"), count=600))
        with self.assertRaises(EA.Refused):
            MA.plan(self.row(members=[]))

    def test_never(self):
        for thing, words in (("su-macos", "Apple's updates"), ("su-command-line-tools-for-xcode", "Apple's updates"),
                             ("softwareupdate", "Apple's updates"), ("restart", "never restarts another machine"),
                             ("self-update", "a repair"), ("dpkg", "a repair"), ("_host", "nothing here"),
                             ("_config", "nothing here"), ("anything-else", "nothing here")):
            with self.assertRaisesRegex(EA.Refused, words, msg=thing):
                MA.plan(self.row(thing, members=self.members("x"), action="update"))
        with self.assertRaises(EA.Refused):
            MA.plan(self.row(status="cant_check", members=self.members("x")))
        with self.assertRaisesRegex(EA.Refused, "did not answer at the last check"):
            MA.plan(self.row(as_of="2026-12-27T10:00:00+00:00", members=self.members("x")))
        with self.assertRaises(EA.Refused):
            MA.plan(dict(self.row(members=self.members("x")), source="npm"))

    def test_offer_marks_only_what_the_kind_of_machine_can_have(self):
        rows = [self.row("apt", members=self.members("curl")), self.row(members=self.members("jq")),
                self.row("restart"), self.row("su-macos")]
        MA.offer(rows, {"apply": True, "kind": "debian"})
        self.assertEqual([r.get("can_update") for r in rows], [True, None, None, None])
        MA.offer(rows, {"apply": False, "kind": "debian"})
        self.assertEqual([r.get("can_update") for r in rows], [True, None, None, None])     # off: not even looked at
        fresh = [self.row("apt", members=self.members("curl"))]
        MA.offer(fresh, {"kind": "debian"})
        self.assertNotIn("can_update", fresh[0])

    def test_the_caps(self):
        self.assertEqual((MA.BREW_TIMEOUT_S, MA.APT_TIMEOUT_S, MA.CHECK_TIMEOUT_S), (1800, 1200, 120))
        self.assertEqual(os.environ.get("RIVET_TAILSCALE_TIMEOUT_S"), None)
        src = (BACKEND / "machines_apply.py").read_text()
        self.assertIn('TAILSCALE_TIMEOUT_S = float(os.environ.get("RIVET_TAILSCALE_TIMEOUT_S", "300"))', src)
        self.assertIn('POLL_S = float(os.environ.get("RIVET_MACHINE_POLL_S", "5"))', src)


class Refusals(Base):
    """Exit 2, result refused, and not one ssh session opened."""

    def test_rows_that_stay_with_the_person_at_the_machine(self):
        self.collect()
        self.refused(MACOS, r"Apple's updates are installed at MacBook, never from Rivet")
        self.refused("machine:laptop:su-command-line-tools-for-xcode", r"never from Rivet")
        for thing, words in (("restart", "never restarts another machine"), ("self-update", "repair"),
                             ("dpkg", "repair"), ("_host", "nothing here")):
            self.refused(self.add_row(thing, members=[{"name": "x"}], command="ssh laptop sudo reboot"), words)

    def test_a_row_that_is_not_there(self):
        self.collect()
        self.refused("machine:laptop:nope", "not in the current list")

    def test_apply_off_in_the_config_even_when_the_list_says_update(self):
        self.collect()
        self.config(apply=False)
        self.refused(BREW, r'switched off for MacBook \(its entry in machines.json needs "apply": true\)')
        self.config(apply="yes")
        self.refused(BREW, "switched off for MacBook")

    def test_a_machine_that_left_the_config(self):
        self.collect()
        self.cfg.write_text(json.dumps([{"host": "nas", "kind": "debian", "apply": True}]))
        self.refused(BREW, "MacBook is not in machines.json")
        self.cfg.unlink()
        self.refused(BREW, "is not in machines.json")

    def test_the_host_comes_from_the_config_and_must_match(self):
        self.collect()
        self.tamper(BREW, host="elsewhere.example")
        self.refused(BREW, "machines.json says laptop, the list says elsewhere.example")

    def test_the_kind_must_match_too(self):
        self.collect()
        self.cfg.write_text(json.dumps([{"host": "laptop", "label": "MacBook", "kind": "debian", "apply": True}]))
        self.refused(BREW, "is a debian machine in machines.json")

    def test_old_news_and_rows_without_a_button(self):
        self.collect()
        self.tamper(BREW, as_of="2026-12-27T08:00:00+00:00")
        self.refused(BREW, "did not answer at the last check")
        self.collect()
        self.tamper(BREW, action="copy")
        self.refused(BREW, "has no Update button")
        self.tamper(APT, self_handled=True)
        self.refused(APT, "installs these itself")

    def test_a_row_that_asks_first_needs_the_confirmation(self):
        self.collect()
        self.refused(BREW, "only after you confirm it in its row", confirmed=False)
        self.refused(TS, "only after you confirm it in its row", confirmed=False)

    def test_tampered_names_never_reach_a_command_line(self):
        for bad in ("-y", "jq; reboot", "$(reboot)", "jq reboot"):
            self.collect()
            self.tamper(BREW, members=[{"name": bad}], count=1)
            self.refused(BREW, "refusing an odd package name")
            self.tamper(APT, members=[{"name": bad}], count=1)
            self.refused(APT, "refusing an odd package name")

    def test_held_while_this_pc_is_unwell(self):
        sentence = r"^Not now: this PC reported a problem, and MacBook is set to be left alone until that is cleared\.$"
        self.collect(hold_when_unwell=True)
        rc, em = self.apply(BREW)                           # this PC is fine: it runs
        self.assertEqual(rc, 0, em.final)
        self.world.unlink()                                 # a new day: the same packages are behind again
        self.collect(hold_when_unwell=True)
        (STATE_DIR / "health.json").write_text(json.dumps({"checks": [{"id": "doc-portal", "title": "Flatpak apps may not start"}]}))
        self.refused(BREW, sentence)
        self.refused(TS, sentence)
        (STATE_DIR / "health.json").write_text(json.dumps({"checked_at": None, "checks": []}))
        doc = self.state()
        doc["status"] = "error"
        STATE_PATH.write_text(json.dumps(doc))
        self.refused(BREW, sentence)
        self.config()                                       # the same PC, a machine that is not held
        self.assertEqual(self.apply(BREW)[0], 0)

    def test_the_hold_is_per_machine(self):
        self.collect(hold_when_unwell=True)
        (STATE_DIR / "health.json").write_text(json.dumps({"checks": [{"id": "x", "title": "x"}]}))
        rc, em = self.apply(APT)
        self.assertEqual((rc, em.final["other"]["result"]), (0, "updated"))

    def test_remove_and_fix_it_do_not_exist_for_a_machine(self):
        self.collect()
        em = Em()
        self.assertEqual(EA.run(em, BREW, self.state(), remove=True), 2)
        self.assertEqual(self.traffic(), [])
        self.tamper(BREW, last_run={"result": "failed", "note": "x"})
        self.assertRegex(other_fix.refusal(self.row(BREW), BREW), "Fix it does not work on another machine")

    def test_no_ssh_on_this_pc(self):
        self.collect()
        os.environ["RIVET_SSH_BIN"] = ""
        keep, MA.shutil.which = MA.shutil.which, lambda _n: None
        try:
            self.refused(BREW, "ssh is not installed on this PC")
        finally:
            MA.shutil.which = keep


class CommandLine(unittest.TestCase):
    def test_names_are_separate_quoted_arguments_of_a_constant_script(self):
        argv = MA.ssh_argv("/usr/bin/ssh", "laptop", MA.BREW_SCRIPT, ["formula", "openssl@3", "jq"])
        self.assertEqual(argv[:2], ["/usr/bin/ssh", "-T"])
        self.assertIn("BatchMode=yes", argv)
        self.assertEqual(argv[-3:-1], ["--", "laptop"])
        import shlex
        self.assertEqual(shlex.split(argv[-1]), ["sh", "-c", MA.BREW_SCRIPT, "rivet", "formula", "openssl@3", "jq"])
        self.assertEqual(argv[-1], "sh -c " + shlex.quote(MA.BREW_SCRIPT) + " rivet formula openssl@3 jq")


class Homebrew(Base):
    def test_all_of_it_upgrades(self):
        self.collect()
        rc, em = self.apply(BREW)
        o = em.final["other"]
        self.assertEqual((rc, em.final["status"], o["result"]), (0, "ok", "updated"), em.final)
        self.assertEqual(self.writes(), ["APPLY brew formula ffmpeg gh jq ripgrep aom x265 libpng openssl@3",
                                         "APPLY brew cask maccy"])
        self.assertEqual(em.final["summary"], "Updated 9 packages on MacBook. "
                         "Checked: 2 services still running, nothing missing, no broken links.")
        self.assertIn("==> Upgrading ffmpeg", em.said())                 # the remote output streams
        self.assertNotIn("@@RIVET", em.said())
        self.assertIn("laptop $ brew upgrade -- ffmpeg gh", em.events[0]["log"])
        row = self.row(BREW)
        self.assertEqual((row["status"], row["action"], row["summary"], row["members"]),
                         ("updated", None, "9 packages updated", []))
        self.assertEqual(row["after_check"]["ok"], True)
        self.assertEqual(row["last_run"]["result"], "updated")
        self.assertEqual(self.state()["elsewhere"]["counts"]["stale"], 4)

    def test_one_formula_fails_the_rest_count(self):
        os.environ["FAKE_SSH_BREW"] = "partial"
        self.collect()
        rc, em = self.apply(BREW)
        o = em.final["other"]
        self.assertEqual((rc, o["result"], o["left"]), (1, "partial", ["ffmpeg"]))
        self.assertEqual(len(o["updated"]), 8)
        self.assertRegex(em.final["summary"], r"Updated 8 of 9 packages on MacBook\. Not updated, needs you at MacBook: "
                                              r"ffmpeg \(ffmpeg 9\.1_1 did not build\)\. Checked: 2 services still running")
        self.assertEqual(len(self.writes()), 2)                          # the app was still tried after the failure
        row = self.row(BREW)                                              # the row is what the Mac says now
        self.assertEqual((row["status"], row["action"], row["count"], [p["name"] for p in row["members"]]),
                         ("ok", "update", 1, ["ffmpeg"]))
        self.assertEqual(row["does"], ["brew upgrade -- ffmpeg"])
        self.assertEqual(row["last_run"]["result"], "partial")

    def test_an_app_macos_will_not_let_ssh_replace(self):
        os.environ["FAKE_SSH_BREW"] = "cask"
        self.collect()
        rc, em = self.apply(BREW)
        self.assertEqual((rc, em.final["other"]["result"], em.final["other"]["left"]), (1, "partial", ["maccy"]))
        self.assertRegex(em.final["summary"], r"Updated 8 of 9 .* needs you at MacBook: maccy \(.*Operation not permitted\)")
        self.assertEqual(self.row(BREW)["does"], ["brew upgrade --cask -- maccy"])

    def test_git_cannot_read_its_config_over_ssh(self):
        os.environ["FAKE_SSH_BREW"] = "git"
        self.collect()
        rc, em = self.apply(BREW)
        self.assertEqual((em.final["other"]["result"], em.final["other"]["left"]), ("partial", ["gh"]))
        self.assertRegex(em.final["summary"], r"needs you at MacBook: gh \(fatal: unable to access")

    def test_nothing_upgrades(self):
        os.environ["FAKE_SSH_BREW"] = "fail"
        self.collect()
        rc, em = self.apply(BREW)
        self.assertEqual((rc, em.final["other"]["result"]), (1, "failed"))
        self.assertRegex(em.final["summary"], r"nothing was updated on MacBook: brew exited 1")
        row = self.row(BREW)
        self.assertEqual((row["status"], row["action"], row["count"], row["last_run"]["result"]), ("ok", "update", 9, "failed"))
        self.assertNotIn("after_check", row)

    def test_unreachable_before_anything_was_sent(self):
        self.collect()
        self.world.write_text(json.dumps({"ts_started": time.time()}))
        os.environ["FAKE_SSH_TS"] = "never"                 # the laptop is off the network
        rc, em = self.apply(BREW)
        self.assertEqual((rc, em.final["other"]["result"]), (1, "failed"))
        self.assertRegex(em.final["summary"], r"could not reach MacBook over ssh \(connect to host laptop port 22: "
                                              r"Operation timed out\); nothing was changed")
        self.assertEqual(self.writes(), [])
        self.assertEqual(self.row(BREW)["action"], "update")

    def test_a_service_that_stopped_is_said_not_repaired(self):
        os.environ["FAKE_SSH_AFTER"] = "service,link,missing"
        self.collect()
        rc, em = self.apply(BREW)
        o = em.final["other"]
        self.assertEqual((rc, em.final["status"], o["result"]), (0, "ok", "updated"))
        ac = self.row(BREW)["after_check"]
        self.assertEqual(ac["ok"], False)
        self.assertEqual(ac["problems"], ["the Homebrew service postgresql@17 is not running any more (it says error)",
                                          "Homebrew now reports a missing dependency (ffmpeg: x265)",
                                          "ffmpeg has broken library links"])
        self.assertTrue(em.final["summary"].startswith(
            "Updated 9 packages on MacBook, but the Homebrew service postgresql@17 is not running any more "
            "(it says error) (and 2 more, in the details)."))
        self.assertEqual(self.row(BREW)["status"], "updated")
        self.assertEqual(len(self.writes()), 2)             # the two upgrades, and nothing after them

    def test_a_check_that_takes_too_long_is_not_a_pass(self):
        os.environ["FAKE_SSH_AFTER"] = "slow"
        MA.CHECK_TIMEOUT_S = 2
        self.collect()
        rc, em = self.apply(BREW)
        ac = self.row(BREW)["after_check"]
        self.assertEqual((rc, ac["ok"], ac["problems"]), (0, True, []))
        self.assertEqual(ac["not_checked"], ["broken links (took too long)"])
        self.assertNotIn("no broken links", ac["checked"])
        self.assertIn("Not checked: broken links (took too long).", em.final["summary"])

    def test_services_that_could_not_be_read_are_not_a_pass(self):
        os.environ["FAKE_SSH_AFTER"] = "noservices"
        self.collect()
        _rc, em = self.apply(BREW)
        ac = self.row(BREW)["after_check"]
        self.assertEqual(ac["not_checked"], ["services (they could not be read before the upgrade)"])
        self.assertFalse([c for c in ac["checked"] if "service" in c])


class Tailscale(Base):
    def test_the_link_drops_and_comes_back_on_the_new_version(self):
        os.environ["FAKE_SSH_TS_DOWN_S"] = "1"
        self.collect()
        rc, em = self.apply(TS)
        self.assertEqual((rc, em.final["other"]["result"]), (0, "updated"), em.final)
        self.assertEqual(self.writes(), ["APPLY tailscale"])
        self.assertIn("MacBook is unreachable while Tailscale restarts. This is expected", em.said())
        self.assertEqual(em.final["summary"], "Tailscale on MacBook is now 1.90.8. Checked: version 1.90.8, "
                         "Tailscale says Running, MacBook answers on laptop again.")
        row = self.row(TS)
        self.assertEqual((row["status"], row["installed"], row["action"], row["after_check"]["ok"]),
                         ("updated", "1.90.8", None, True))

    def test_it_never_comes_back(self):
        os.environ["FAKE_SSH_TS"] = "never"
        MA.TAILSCALE_TIMEOUT_S = 1.5
        self.collect()
        rc, em = self.apply(TS)
        o = em.final["other"]
        self.assertEqual((rc, o["result"], o["out_of_reach"]), (1, "failed", True))
        self.assertRegex(em.final["summary"], r"has not answered since the Tailscale update started .*"
                                              r"It is out of reach: needs you at the Mac")
        self.assertEqual(self.row(TS)["last_run"]["result"], "failed")

    def test_back_but_still_on_the_old_version(self):
        os.environ["FAKE_SSH_TS"] = "stuck"
        MA.TAILSCALE_TIMEOUT_S = 1.0
        self.collect()
        rc, em = self.apply(TS)
        self.assertEqual((rc, em.final["other"]["result"]), (1, "failed"))
        self.assertRegex(em.final["summary"], r"still reports 1\.90\.2, wanted 1\.90\.8.*its log ends: Verifying the download")
        self.assertNotIn("out_of_reach", em.final["other"])

    def test_back_on_the_new_version_but_not_running(self):
        os.environ.update(FAKE_SSH_TS="stopped", FAKE_SSH_TS_DOWN_S="0.3")
        MA.TAILSCALE_TIMEOUT_S = 1.5
        self.collect()
        rc, em = self.apply(TS)
        self.assertEqual((rc, em.final["other"]["result"]), (0, "updated"))
        ac = self.row(TS)["after_check"]
        self.assertEqual(ac["ok"], False)
        self.assertRegex(ac["problems"][0], r"^Tailscale says Stopped, not Running")
        self.assertRegex(em.final["summary"], r"^Tailscale on MacBook is now 1\.90\.8, but Tailscale says Stopped")
        self.assertEqual(self.writes(), ["APPLY tailscale"])             # no second attempt, no restart

    def test_unreachable_before_it_starts(self):
        self.collect()
        self.world.write_text(json.dumps({"ts_started": time.time()}))
        os.environ["FAKE_SSH_TS"] = "never"
        rc, em = self.apply(TS)
        self.assertRegex(em.final["summary"], "could not reach MacBook over ssh .*nothing was changed")
        self.assertEqual(self.writes(), [])


class Apt(Base):
    def test_ok(self):
        self.collect()
        rc, em = self.apply(APT)
        self.assertEqual((rc, em.final["other"]["result"]), (0, "updated"), em.final)
        self.assertEqual(self.writes(), ["APPLY apt docker-ce syncthing"])
        self.assertEqual(em.final["summary"], "Updated 2 packages on NAS. Checked: the package database is consistent, "
                         "no unit failed that was not failing before.")
        self.assertEqual(self.row(APT)["summary"], "2 packages updated")
        self.assertIn("Setting up syncthing", em.said())

    def test_no_passwordless_sudo_needs_you(self):
        os.environ["FAKE_SSH_APT"] = "nosudo"
        self.collect()
        rc, em = self.apply(APT)
        self.assertEqual((rc, em.final["other"]["result"]), (1, "needs_you"))
        self.assertRegex(em.final["summary"], r"NAS asks for a password .* Nothing was installed\. Run it at the machine, as root")
        self.assertFalse(json.loads(self.world.read_text() or "{}").get("apt_done") if self.world.exists() else False)
        row = self.row(APT)
        self.assertEqual((row["status"], row["action"], row["last_run"]["result"]), ("ok", "update", "needs_you"))

    def test_a_dpkg_error_names_what_is_left(self):
        os.environ["FAKE_SSH_APT"] = "dpkg"
        self.collect()
        rc, em = self.apply(APT)
        o = em.final["other"]
        self.assertEqual((rc, o["result"], o["left"]), (1, "partial", ["docker-ce"]))
        self.assertRegex(em.final["summary"], r"Updated 1 of 2 packages on NAS, but dpkg reports half-installed packages "
                                              r"\(.*docker-ce\)\. Not updated, needs you at NAS: docker-ce")
        row = self.row(APT)
        self.assertEqual(([p["name"] for p in row["members"]], row["after_check"]["ok"]), (["docker-ce"], False))

    def test_a_unit_that_fails_after_the_update(self):
        os.environ["FAKE_SSH_AFTER"] = "unit,reboot"
        self.collect()
        rc, em = self.apply(APT)
        self.assertEqual((rc, em.final["other"]["result"]), (0, "updated"))
        ac = self.row(APT)["after_check"]
        self.assertEqual(ac["problems"], ["the unit docker.service failed after the update"])   # smartd failed before too
        self.assertEqual(ac["notes"], ["A restart is waiting on NAS; Rivet does not restart another machine"])
        self.assertRegex(em.final["summary"], r"^Updated 2 packages on NAS, but the unit docker\.service failed after the update\.")
        self.assertEqual(self.writes(), ["APPLY apt docker-ce syncthing"])   # said, never repaired or restarted

    def test_unreachable_before_anything_was_sent(self):
        self.collect()
        os.environ["FAKE_SSH_UP"] = ""
        rc, em = self.apply(APT)
        self.assertRegex(em.final["summary"], r"could not reach NAS over ssh \(connect to host nas port 22: No route to host\); "
                                              r"nothing was changed")
        self.assertEqual(self.writes(), [])


class WriteCommands(unittest.TestCase):
    """The complete list of things the apply scripts may start on another machine. A new command
    in a script fails here until it is added on purpose."""

    WRITES = {
        '"$B" upgrade --cask -- "$@" 2>&1 </dev/null',
        '"$B" upgrade -- "$@" 2>&1 </dev/null',
        'nohup "$T" update --yes >"$L" 2>&1 </dev/null',
        'sudo -n true 2>/dev/null',
        'sudo -n env DEBIAN_FRONTEND=noninteractive apt-get install --only-upgrade -y -- "$@" 2>&1 </dev/null',
    }
    # programs that change nothing, and for the ones that could, the only first arguments allowed
    READS = {"export": None, "printf": None, "echo": None, "[": None, "exit": None, "shift": None, "head": None,
             "tail": None, "command": ("-v",), "systemctl": ("--failed",),
             '"$B"': ("services", "missing", "linkage"), '"$T"': ("version", "status")}
    READ_ONLY = ("brew-check", "tailscale-poll", "apt-check")
    KEYWORDS = ("if", "then", "else", "fi", "do", "done", "!")

    def segments(self, script: str) -> list[list[str]]:
        text = script
        inner = re.findall(r"\$\(([^()]*)\)", text)
        text = re.sub(r"\$\([^()]*\)", "SUB", text)
        out = []
        for chunk in re.split(r"\n|;|\|\||&&|\||(?<![>&])&(?![0-9>])", text) + inner:
            words = chunk.split()
            while words and (words[0] in self.KEYWORDS or re.fullmatch(r"[A-Za-z_]+=\S*", words[0])):
                words = words[1:]
            if words and words[0] == "for":
                continue
            if words:
                out.append(words)
        return out

    def test_the_complete_list_of_write_commands(self):
        seen = set()
        for key, script in MA.SCRIPTS.items():
            self.assertNotIn("'", script, key)                       # travels as ONE single-quoted argument
            self.assertTrue(script.lstrip().startswith(('printf "@@RIVET begin', "export LC_ALL=C")), key)
            self.assertIn('printf "@@RIVET begin\\n"', script, key)
            for words in self.segments(script):
                prog, arg, line = words[0], (words[1] if len(words) > 1 else ""), " ".join(words)
                if prog in self.READS and (self.READS[prog] is None or arg in self.READS[prog]):
                    continue
                self.assertIn(line, self.WRITES, f"{key}: {line}")
                self.assertNotIn(key, self.READ_ONLY, f"{key} is a check and must not write: {line}")
                seen.add(line)
        self.assertEqual(seen, self.WRITES)

    def test_nothing_can_restart_or_shut_down_or_remove(self):
        for key, script in MA.SCRIPTS.items():
            self.assertNotRegex(script, r"\b(reboot|shutdown|halt|poweroff|restart|kexec|launchctl|softwareupdate|"
                                        r"rm|mv|dd|kill|pkill|killall|autoremove|purge|uninstall|dist-upgrade|"
                                        r"full-upgrade|curl|wget|eval|bash)\b", key)
            files = re.findall(r"(?<![0-9&])>\s*(\S+)", script.replace("2>&1", "").replace("2>/dev/null", ""))
            self.assertEqual([f for f in files if f != "/dev/null"], ['"$L"'] if key == "tailscale-start" else [], key)
        self.assertEqual(len(re.findall(r"\bsudo\b", "".join(MA.SCRIPTS.values()))), 2)
        self.assertNotRegex("".join(v for k, v in MA.SCRIPTS.items() if k != "apt"), r"\bsudo\b")

    def test_the_pin_itself_catches_an_addition(self):
        for bad in ('"$B" cleanup\n', "sudo reboot\n", 'if true; then "$B" uninstall x; fi\n', "X=$(sudo -n id)\n",
                    'echo hi | sudo tee /etc/x\n', 'systemctl restart docker\n', '"$T" down\n'):
            hits = [w for w in self.segments(bad)
                    if not (w[0] in self.READS and (self.READS[w[0]] is None or (w[1] if len(w) > 1 else "") in self.READS[w[0]]))
                    and " ".join(w) not in self.WRITES]
            self.assertTrue(hits, bad)

    def test_brew_cannot_wait_for_a_key_or_a_password(self):
        for key in ("brew", "brew-check"):
            for word in ("HOMEBREW_NO_AUTO_UPDATE=1", "HOMEBREW_NO_ENV_HINTS=1", "NONINTERACTIVE=1"):
                self.assertIn(word, MA.SCRIPTS[key], key)
        self.assertEqual(MA.BREW_SCRIPT.count("</dev/null"), 2)

    def test_the_read_scripts_are_not_this_files_business(self):
        self.assertFalse(set(MA.SCRIPTS.values()) & set(M.SCRIPTS.values()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
