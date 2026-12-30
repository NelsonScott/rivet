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
import machines_apple as MAP  # noqa: E402
import machines_macos as MM  # noqa: E402
import machines_apply as MA  # noqa: E402
import machines_left as ML  # noqa: E402
import machines_remove as MR  # noqa: E402
import other_fix  # noqa: E402
from common import CONFIG_DIR, STATE_DIR, STATE_PATH  # noqa: E402

FAKE = str(BACKEND / "fixtures" / "fake_ssh.py")
FEED = {"Version": "1.90.6", "MacZipsVersion": "1.90.8"}
BREW, TS, APT = "machine:laptop:brew", "machine:laptop:tailscale", "machine:nas:apt"
MACOS = "machine:laptop:su-macos"
FAKE_KEYS = ("FAKE_SSH_BREW", "FAKE_SSH_TS_AUTO", "FAKE_SSH_TS", "FAKE_SSH_DOWN", "FAKE_SSH_BACK", "FAKE_SSH_APT", "FAKE_SSH_AFTER", "FAKE_SSH_UP",
             "FAKE_SSH_STATE", "FAKE_SSH_LOG", "RIVET_SSH_BIN", "RIVET_MACHINES_FILE", "RIVET_MACHINE_LINK_S")


def whole(row: dict) -> str:
    """Everything the collector says about a row: the long text (2026-12-27 r: `reason` is the short sentence)."""
    return row.get("detail") or row["reason"]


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
        for f in ("health.json", "state.json", "machines-left.json", "machines-tailscale.json", "machines-kept.json", "machines-routine.json"):
            (STATE_DIR / f).unlink(missing_ok=True)
        self.keep, self.keep_link = MA.CHECK_TIMEOUT_S, (MA.LINK_WAIT_S, MA.LINK_STEPS_S)
        # With every module in ONE process (the way CI runs them) the folders this process uses were fixed by the
        # first module that imported the backend, while the environment holds what the last one wrote. A rivet-apply
        # started from here must read the folders this process writes (2026-12-30: CI was red for three days on it).
        self.keep_dirs = {k: os.environ.get(k) for k in ("RIVET_STATE_DIR", "RIVET_CONFIG_DIR")}
        os.environ.update(RIVET_STATE_DIR=str(STATE_DIR), RIVET_CONFIG_DIR=str(CONFIG_DIR))
        MA.LINK_WAIT_S = 0                          # a machine that is down is not waited for (TheLinkIsNotBackYet does)
        os.environ["RIVET_MACHINE_LINK_S"] = "0"    # nor by a rivet-apply these tests start
        MA._answered.clear()
        MA._silent.clear()

    def tearDown(self):
        MA.CHECK_TIMEOUT_S = self.keep
        MA.LINK_WAIT_S, MA.LINK_STEPS_S = self.keep_link
        for k, v in self.keep_dirs.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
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
                         {BREW: "copy", TS: None, MACOS: None, "machine:laptop:su-command-line-tools-for-xcode": None,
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

    def test_on_two_rows_get_update_and_nothing_else(self):
        rows = self.collect()
        self.assertEqual({k: r["action"] for k, r in rows.items()},
                         {BREW: "update", TS: "turn_on", MACOS: "restart_update",          # TS (f): a setting, test_machines_tailscale
                          "machine:laptop:su-command-line-tools-for-xcode": "update", APT: "update"})      # k
        b = rows[BREW]
        self.assertTrue(b["confirm"])                       # yellow: ffmpeg 7 -> 9
        self.assertEqual(b["does"], ["brew upgrade -- ffmpeg gh jq ripgrep aom x265 libpng openssl@3",
                                     "brew upgrade --cask -- maccy"])
        self.assertFalse(rows[APT]["confirm"])              # no kernel, libc or the like among them
        self.assertEqual(rows[APT]["does"], ["sudo -n env DEBIAN_FRONTEND=noninteractive apt-get install "
                                             "--only-upgrade -y -- docker-ce syncthing"])
        self.assertEqual((rows[MACOS]["manual"], rows[MACOS]["confirm"]), (None, True))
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

    def test_stuck_members_are_never_named(self):
        ms = self.members("jq", "gh") + [dict(self.members("icu4c@77")[0], stuck="Homebrew no longer offers it")] \
            + [dict(self.members("rar", cask=True)[0], stuck="Homebrew did not upgrade it and gave no reason")]
        p = MA.plan(self.row(members=ms, count=4))
        self.assertEqual((p["names"], p["does"]), (["jq", "gh"], ["brew upgrade -- jq gh"]))
        with self.assertRaisesRegex(EA.Refused, r"what is left could not be updated from here\.$"):
            MA.plan(self.row(members=ms[2:], count=2))
        ms[3]["stuck"] = "its installer asks for the Mac's password"      # 2026-12-27 g: only this is worth going there
        with self.assertRaisesRegex(EA.Refused, r"what is left could not be updated from here; it needs you at Box"):
            MA.plan(self.row(members=ms[2:], count=2))
        core = [dict(self.members("libc6", core=True)[0], stuck="x")] + self.members("curl")
        p = MA.plan(self.row("apt", members=core))
        self.assertEqual((p["names"], p["ask"]), (["curl"], False))               # the stuck core package does not make it ask

    def test_why_a_package_was_left_in_plain_words(self):
        real = ["Error: icu4c@77 has been disabled because it is a versioned formula! It was disabled on 2026-10-30.",
                "==> Running installer for session-manager-plugin with `sudo` (which may request your password)...",
                "sudo: a terminal is required to read the password; either use the -S option to read from standard input",
                "sudo: a password is required",
                "Warning: Reverting upgrade for Cask session-manager-plugin",
                "Error: session-manager-plugin: Failure while executing; `/usr/bin/sudo -u root -E -- /usr/sbin/installer -pkg x.pkg` exited with 1.",
                "==> Upgrading node", "Error: node 25 did not build"]
        self.assertEqual(MA.why_left(real, "icu4c@77", "brew"), "Homebrew no longer offers it")
        self.assertEqual(MA.why_left(real, "session-manager-plugin", "brew"), "its installer asks for the Mac's password")
        self.assertEqual(MA.why_left(real, "rar", "brew"), "Homebrew did not upgrade it and gave no reason")
        self.assertEqual(MA.why_left(real, "node", "brew"), "node 25 did not build")
        self.assertEqual(MA.why_left(real, "icu4c", "brew"), "Homebrew did not upgrade it and gave no reason")   # a whole name, not a prefix
        self.assertEqual(MA.why_left([], "curl", "apt"), "apt did not upgrade it and gave no reason")

    def test_a_tailscale_that_updates_itself_is_never_planned(self):
        self.assertEqual(MA.THINGS, ("brew", "apt"))
        for facts in ({}, {"self_installs": True}, {"self_installs": None}, {"severity": "major"}, {"can_update": True, "action": "update"}):
            with self.assertRaisesRegex(EA.Refused, r"^Tailscale: the Mac app has no update command; "
                                                    r"it updates from its own menu at Box\.$"):
                MA.plan(self.row("tailscale", name="Tailscale", **facts))
        rows = [self.row("tailscale")]
        MA.offer(rows, {"apply": True, "kind": "mac"})
        self.assertNotIn("can_update", rows[0])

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
                             ("softwareupdate", "Apple's updates"), ("restart", "does not restart"),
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
        src = (BACKEND / "machines_apply.py").read_text()
        for gone in ("TAILSCALE_", "update --yes", "nohup", "POLL_S ="):       # 2026-12-27 c: removed, not switched off
            self.assertNotIn(gone, src)


class Refusals(Base):
    """Exit 2, result refused, and not one ssh session opened."""

    def test_rows_that_stay_with_the_person_at_the_machine(self):
        self.collect()
        self.refused(MACOS, r"needs the password of MacBook; press Install and restart in Rivet's window")
        self.refused("machine:laptop:su-command-line-tools-for-xcode", r"needs the password of MacBook")      # 2026-12-27 k
        # 2026-12-27 c: also when a tampered state.json gives the Tailscale row an Update button
        self.tamper(TS, action="update", can_update=True, does=["x"], command="ssh laptop Tailscale update --yes")
        self.refused(TS, r"has no Update button", confirmed=True)
        self.tamper(TS, self_installs=True)
        self.refused(TS, r"^Tailscale: the Mac app has no update command; it updates from its own menu at MacBook\.$")
        for thing, words in (("restart", "does not restart"), ("self-update", "repair"),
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

    def test_remove_does_not_exist_and_fix_it_only_for_homebrew(self):
        self.collect()
        em = Em()
        self.assertEqual(EA.run(em, BREW, self.state(), remove=True), 2)
        self.assertEqual(self.traffic(), [])
        self.tamper(BREW, last_run={"result": "failed", "note": "x"})
        self.assertIsNone(other_fix.refusal(self.row(BREW), BREW))
        self.assertRegex(other_fix.refusal(self.row(APT), APT), "it needs you at NAS")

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
        self.assertIn("MacBook $ brew upgrade -- ffmpeg gh", em.events[0]["log"])        # shown by its name; ssh still gets the alias
        self.assertNotIn("laptop $", json.dumps(em.events))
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
        self.assertRegex(em.final["summary"], r"Updated 8 of 9 packages on MacBook\. Not updated: "
                                              r"ffmpeg \(ffmpeg 9\.1_1 did not build\)\. Checked: 2 services still running")
        self.assertEqual(len(self.writes()), 2)                          # the app was still tried after the failure
        row = self.row(BREW)                                              # the row is what the Mac says now
        self.assertEqual((row["status"], row["count"], [p["name"] for p in row["members"]]), ("ok", 1, ["ffmpeg"]))
        # 2026-12-27 e: and it is not offered again at this version
        self.assertEqual((row["action"], row["manual"], row["members"][0]["stuck"]),
                         (None, "Could not be updated", "ffmpeg 9.1_1 did not build"))      # g: being there would not help
        self.assertNotIn("does", row)
        self.assertEqual(row["last_run"]["result"], "partial")

    def test_an_app_macos_will_not_let_ssh_replace(self):
        os.environ["FAKE_SSH_BREW"] = "cask"
        self.collect()
        rc, em = self.apply(BREW)
        self.assertEqual((rc, em.final["other"]["result"], em.final["other"]["left"]), (1, "partial", ["maccy"]))
        self.assertRegex(em.final["summary"], r"Updated 8 of 9 .* needs you at MacBook: maccy \(.*Operation not permitted\)")
        self.assertNotIn("does", self.row(BREW))                         # 2026-12-27 e: not offered again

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
        os.environ["FAKE_SSH_DOWN"] = "laptop"              # the laptop is off the network
        rc, em = self.apply(BREW)
        self.assertEqual((rc, em.final["other"]["result"]), (1, "failed"))
        self.assertRegex(em.final["summary"], r"could not reach MacBook over ssh \(connect to host laptop port 22: "
                                              r"Operation timed out\); nothing was changed")
        self.assertEqual(self.writes(), [])
        self.assertEqual(self.row(BREW)["action"], "update")

    def test_what_the_update_left_off_is_put_right_and_the_rest_is_said(self):
        os.environ["FAKE_SSH_AFTER"] = "service,link,missing"
        self.collect()
        rc, em = self.apply(BREW)
        o = em.final["other"]
        self.assertEqual((rc, em.final["status"], o["result"]), (0, "ok", "updated"))
        ac = self.row(BREW)["after_check"]
        self.assertEqual(ac["ok"], False)
        self.assertEqual(ac["problems"], ["ffmpeg has broken library links"])       # Rivet has no step for this one
        self.assertEqual((o["fixed"], o["not_fixed"]), (["installed x265", "restarted postgresql@17"], ac["problems"]))
        self.assertTrue(em.final["summary"].startswith("Updated 9 packages on MacBook, then installed x265 and restarted "
                                                       "postgresql@17, but ffmpeg has broken library links."), em.final["summary"])
        row = self.row(BREW)
        self.assertEqual((row["status"], row["last_run"]["note"]), ("updated", em.final["summary"].split(" Checked:")[0]))
        self.assertEqual(self.writes()[2:], ["APPLY fix-install x265", "APPLY fix-restart postgresql@17"])

    def test_installed_but_not_linked_is_linked(self):
        # the first real run (2026-12-27): two packages were poured and left unlinked because files
        # that were not Homebrew's sat in bin/. They leave the outdated list, so only brew's words say it.
        os.environ["FAKE_SSH_AFTER"] = "unlinked"
        self.collect()
        rc, em = self.apply(BREW)
        ac = self.row(BREW)["after_check"]
        # 2026-12-27 s: linked in the same run; the after-check itself still names it (test_machines_fix.InTheUpdate)
        self.assertEqual((rc, em.final["other"]["result"], ac["ok"], ac["problems"]), (0, "updated", True, []))
        self.assertIn(", then linked gh (/opt/homebrew/bin/gh was in the way, now in ~/moved-by-rivet/", em.final["summary"])
        self.assertEqual(self.writes()[2:], ["APPLY fix-link gh"])

    def test_which_package_a_line_is_about_is_the_whole_name(self):
        names = ["node", "node_exporter", "python@3.14", "numpy"]
        said = ["==> Upgrading node_exporter", "1.11.1 -> 1.13.1", "==> Pouring node_exporter--1.13.1.arm64_x.bottle.tar.gz",
                "==> Upgrading numpy", "==> Pouring numpy--2.5.5.arm64_x.bottle.tar.gz",
                "Error: The `brew link` step did not complete successfully", "Could not symlink bin/f2py",
                "Target /opt/homebrew/bin/f2py", "already exists. You may want to remove it:",
                "==> Upgrading node", "==> Pouring node--26.15.1.arm64_x.bottle.tar.gz"]
        self.assertEqual(MA.unlinked(said, names), {"numpy": "/opt/homebrew/bin/f2py"})
        self.assertEqual(MA._named("node_exporter--1.13.1.arm64_x.bottle.tar.gz", names), "node_exporter")
        self.assertEqual(MA._named("node", names), "node")
        self.assertIsNone(MA._named("downloads", names))
        self.assertEqual(MA.reasons(["==> Upgrading node_exporter", "Error: no bottle"], names), {"node_exporter": "no bottle"})

    def test_an_upgraded_service_still_on_the_old_version_is_restarted(self):
        os.environ["FAKE_SSH_AFTER"] = "oldservice"
        self.collect()
        rc, em = self.apply(BREW)
        ac = self.row(BREW)["after_check"]
        self.assertEqual((rc, ac["ok"], ac["problems"]), (0, True, []))
        self.assertEqual((ac["notes"], em.final["other"]["fixed"]), ([], ["restarted jq"]))       # 2026-12-27 s
        self.assertIn("3 services still running", em.final["summary"])
        self.assertEqual(self.writes()[2:], ["APPLY fix-restart jq"])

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


class Stuck(Base):
    """2026-12-27 e: what could not be updated is remembered (machines-left.json) and not offered again."""

    def left(self) -> dict:
        return json.loads(ML.PATH.read_text()) if ML.PATH.exists() else {}

    def test_the_three_packages_of_the_first_real_run(self):
        os.environ["FAKE_SSH_BREW"] = "disabled,sudo"
        self.collect()
        rc, em = self.apply(BREW)
        o = em.final["other"]
        self.assertEqual((rc, o["result"], sorted(o["left"]), len(o["updated"])), (1, "partial", ["maccy", "openssl@3"], 7))
        said = em.said()
        self.assertIn("Error: openssl@3 has been disabled because it is a versioned formula! It was disabled on 2026-10-30.", said)
        self.assertIn("sudo: a password is required", said)
        self.assertIn("Updated 7 of 9 packages on MacBook. Not updated: openssl@3 (Homebrew no longer offers it). "
                      "Not updated, needs the password of MacBook: maccy.", em.final["summary"])
        mine = self.left()["laptop"]["brew"]
        self.assertEqual({k: v["why"] for k, v in mine.items()},
                         {"openssl@3": "Homebrew no longer offers it", "maccy": "its installer asks for the Mac's password"})
        row = self.row(BREW)
        self.assertEqual((row["status"], row["action"], row["manual"], row["command"], row["risk"], row["count"], row["stuck_count"]),
                         ("ok", "update", None, "ssh laptop /opt/homebrew/bin/brew upgrade", "green", 2, 1))
        # 2026-12-27 h: the one that only wants the password is offered (Rivet asks for it), the disabled one is not
        self.assertEqual(whole(row), "1 behind: 1 app. 1 more could not be updated: openssl@3 (Homebrew no longer offers it). "
                                        "maccy needs the password of MacBook; Rivet asks for it.")
        self.assertEqual((row["does"], row["password"]), (["brew upgrade --cask -- maccy"], {"names": ["maccy"], "only": True}))
        # an hour later the collector builds the row again: it still knows
        again = self.collect()[BREW]
        self.assertEqual((again["action"], again["manual"], whole(again)), ("update", None, whole(row)))
        self.assertEqual([(p.get("password"), p.get("stuck")) for p in again["members"]],
                         [(True, None), (None, "Homebrew no longer offers it")])
        self.refused(BREW, r"what is left needs the password of MacBook; press Update in Rivet's window")
        # with "apply" off nothing asks for a password: it needs you there, as before
        off = self.collect(apply=False)[BREW]
        self.assertEqual((off["action"], off["manual"], off["stuck_count"]), (None, "Needs you at MacBook", 2))
        self.assertNotIn("password", off)

    def test_only_a_package_nobody_can_update_shows_no_words_for_a_button(self):
        """Homebrew dropped openssl@3: going to the Mac would not help, and the reason says it already."""
        self.world.write_text(json.dumps({"brew_done": ["ffmpeg", "gh", "jq", "ripgrep", "aom", "x265", "libpng", "maccy"]}))
        latest = self.collect()[BREW]["members"][0]["latest"]
        ML.record("laptop", "brew", {"openssl@3": (latest, ML.DISABLED)}, [])
        row = self.collect()[BREW]
        self.assertEqual((row["action"], row["manual"], row["stuck_count"], row["summary"]), (None, None, 1, "1 package"))
        self.assertEqual(whole(row), "1 package Rivet could not update from here: openssl@3 (Homebrew no longer offers it).")

    def test_a_cask_brew_says_nothing_about(self):
        os.environ["FAKE_SSH_BREW"] = "silentcask"
        self.collect()
        rc, em = self.apply(BREW)
        self.assertEqual((rc, em.final["other"]["result"], em.final["other"]["left"]), (1, "partial", ["maccy"]))
        about = [e["log"] for e in em.events if e["log"] and "maccy" in e["log"]]
        self.assertEqual(len(about), 1)                           # only the command Rivet shows; brew itself said nothing
        self.assertIn("brew upgrade --cask -- maccy", about[0])
        self.assertIn("Not updated: maccy. Checked:", em.final["summary"])
        self.assertEqual(self.left()["laptop"]["brew"]["maccy"]["why"], "Homebrew did not upgrade it and gave no reason")
        row = self.row(BREW)
        self.assertEqual((row["action"], whole(row)), (None, "1 package Rivet could not update from here: maccy."))

    def test_the_only_package_behind_is_silent_and_is_still_remembered(self):
        os.environ["FAKE_SSH_BREW"] = "silentcask"
        self.world.write_text(json.dumps({"brew_done": ["ffmpeg", "gh", "jq", "ripgrep", "aom", "x265", "libpng", "openssl@3"]}))
        self.assertEqual(self.collect()[BREW]["count"], 1)
        rc, em = self.apply(BREW)
        self.assertEqual((rc, em.final["other"]["result"]), (1, "failed"))          # brew exited 0 and nothing went in
        self.assertEqual(list(self.left()["laptop"]["brew"]), ["maccy"])
        self.assertEqual(self.row(BREW)["action"], None)

    def test_a_failure_that_is_not_the_packages_fault_is_not_remembered(self):
        os.environ["FAKE_SSH_BREW"] = "fail"                                        # another brew holds the lock
        self.collect()
        rc, em = self.apply(BREW)
        self.assertEqual((rc, em.final["other"]["result"]), (1, "failed"))
        self.assertEqual(self.left(), {})
        self.assertEqual((self.row(BREW)["action"], self.row(BREW)["count"]), ("update", 9))

    def test_the_rest_is_still_offered_and_the_stuck_ones_are_not_tried_again(self):
        os.environ["FAKE_SSH_BREW"] = "partial"                                     # ffmpeg 7 -> 9 does not build
        self.collect()
        self.apply(BREW)
        self.world.unlink()                                                          # a new day: all nine behind again
        os.environ["FAKE_SSH_BREW"] = "ok"
        row = self.collect()[BREW]
        self.assertEqual((row["action"], row["count"], row["stuck_count"], row["summary"]),
                         ("update", 9, 1, "9 packages"))
        self.assertEqual(row["does"], ["brew upgrade -- gh jq ripgrep aom x265 libpng openssl@3", "brew upgrade --cask -- maccy"])
        self.assertEqual((row["members"][-1]["name"], row["members"][-1]["stuck"]), ("ffmpeg", "ffmpeg 9.1_1 did not build"))
        # the major jump is among the stuck ones: it no longer makes the row yellow, or ask
        self.assertEqual((row["risk"], row["confirm"]), ("green", False))
        self.assertRegex(whole(row), r"^8 behind: 3 you installed, 4 dependencies, 1 app\. "
                                        r"1 more could not be updated: ffmpeg \(ffmpeg 9\.1_1 did not build\)\.$")
        rc, em = self.apply(BREW, confirmed=False)
        self.assertEqual((rc, em.final["other"]["result"]), (0, "updated"), em.final)   # not partial: ffmpeg was not attempted
        self.assertEqual(self.writes(), ["APPLY brew formula gh jq ripgrep aom x265 libpng openssl@3", "APPLY brew cask maccy"])
        self.assertRegex(em.final["summary"], r"^Updated 8 packages on MacBook\. Checked:")
        after = self.row(BREW)                                                       # the row stays, with what needs you
        self.assertEqual((after["status"], after["action"], after["manual"], after["count"], after["last_run"]["result"]),
                         ("ok", None, "Could not be updated", 1, "updated"))
        self.assertTrue(after["after_check"]["ok"])
        self.assertEqual(list(self.left()["laptop"]["brew"]), ["ffmpeg"])

    def test_a_new_version_a_month_or_being_done_is_a_new_chance(self):
        row = self.collect()[BREW]
        latest = {p["name"]: p["latest"] for p in row["members"]}
        now = time.time()
        iso = lambda t: M._dt.datetime.fromtimestamp(t).astimezone().isoformat()     # noqa: E731
        ML.PATH.write_text(json.dumps({"laptop": {"brew": {
            "maccy": {"latest": "0.0.1", "why": "an older version", "at": iso(now)},               # the version moved on
            "gh": {"latest": latest["gh"], "why": "too long ago", "at": iso(now - 31 * 86400)},    # over a month
            "jq": {"latest": latest["jq"], "why": "still true", "at": iso(now - 29 * 86400)},
            "gone": {"latest": "1", "why": "no longer behind", "at": iso(now)}}},
            "other-box": {"apt": {"curl": {"latest": "8", "why": "not this machine", "at": iso(now)}}}}))
        row = self.collect()[BREW]
        self.assertEqual({p["name"]: p["stuck"] for p in row["members"] if p.get("stuck")}, {"jq": "still true"})
        self.assertEqual(self.left(), {"laptop": {"brew": {"jq": {"latest": latest["jq"], "why": "still true", "at": iso(now - 29 * 86400)}}},
                                       "other-box": {"apt": {"curl": {"latest": "8", "why": "not this machine", "at": iso(now)}}}})
        self.assertNotIn("jq", " ".join(row["does"]))
        # the owner did it at the Mac: the entry goes when the package is no longer behind
        self.world.write_text(json.dumps({"brew_done": ["jq"]}))
        self.collect()
        self.assertNotIn("laptop", self.left())

    def test_a_missing_or_broken_file_is_no_file(self):
        for junk in ("{not json", "[]", json.dumps({"laptop": "x"}), json.dumps({"laptop": {"brew": {"jq": "x", "gh": {"latest": 3}}}}),
                     json.dumps({"laptop": {"dnf": {"jq": {"latest": "1", "why": "w", "at": "2026-12-27T10:00:00+00:00"}}}})):
            ML.PATH.write_text(junk)
            row = self.collect()[BREW]
            self.assertEqual((row["action"], row["count"], row["stuck_count"]), ("update", 9, 0), junk)
        ML.PATH.write_text("{not json")
        os.environ["FAKE_SSH_BREW"] = "silentcask"
        rc, em = self.apply(BREW)
        self.assertEqual(em.final["other"]["result"], "partial")
        self.assertEqual(list(self.left()["laptop"]["brew"]), ["maccy"])           # written over, well formed
        ML.PATH.write_text(json.dumps({"laptop": {"brew": {"maccy": {"latest": "1", "why": "w", "at": "not a date"}}}}))
        self.assertEqual(self.collect()[BREW]["stuck_count"], 0)

    def test_the_file_cannot_add_a_package_or_turn_anything_on(self):
        self.collect(apply=False)
        ML.PATH.write_text(json.dumps({"laptop": {"brew": {"evil; reboot": {"latest": "1", "why": "w", "at": "2026-12-27T10:00:00+00:00"}}}}))
        row = self.collect(apply=False)[BREW]
        self.assertEqual((row["action"], row["stuck_count"], row["count"]), ("copy", 0, 9))
        self.assertNotIn("evil", json.dumps(row))

    def test_apt_remembers_the_package_dpkg_could_not_configure(self):
        os.environ["FAKE_SSH_APT"] = "dpkg"
        self.collect()
        rc, em = self.apply(APT)
        self.assertEqual((rc, em.final["other"]["result"], em.final["other"]["left"]), (1, "partial", ["docker-ce"]))
        e = self.left()["nas"]["apt"]["docker-ce"]
        self.assertRegex(e["why"], r"dpkg: error processing package docker-ce")
        row = self.row(APT)
        self.assertEqual((row["action"], row["manual"], row["command"], row["members"][0]["stuck"]),
                         (None, "Needs you at NAS", None, e["why"]))
        self.assertRegex(whole(row), r"^1 package Rivet could not update from here: docker-ce \(dpkg: error processing")
        self.assertEqual(self.collect()[APT]["action"], None)
        self.refused(APT, r"what is left could not be updated from here; it needs you at NAS")

    def test_apt_offers_the_rest_and_says_how_many_need_you(self):
        os.environ["FAKE_SSH_APT"] = "dpkg"
        self.collect()
        self.apply(APT)
        self.world.unlink()                                 # a new day: both behind again, same versions
        os.environ["FAKE_SSH_APT"] = "ok"
        row = self.collect()[APT]
        self.assertEqual((row["action"], row["count"], row["stuck_count"], row["summary"]),
                         ("update", 2, 1, "2 packages, 1 of them needs you at NAS"))
        self.assertEqual(row["does"], ["sudo -n env DEBIAN_FRONTEND=noninteractive apt-get install --only-upgrade -y -- syncthing"])
        self.assertRegex(whole(row), r" 1 more needs you at NAS: docker-ce \(dpkg: error processing")
        rc, em = self.apply(APT)
        self.assertEqual((rc, em.final["other"]["result"], self.writes()), (0, "updated", ["APPLY apt syncthing"]))
        self.assertEqual((self.row(APT)["status"], self.row(APT)["manual"]), ("ok", "Needs you at NAS"))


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
        self.assertRegex(em.final["summary"], r"NAS asks for a password .* Nothing was installed\. Press Update again and Rivet asks for the password of NAS")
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


class TheLinkIsNotBackYet(Base):
    """2026-12-30, machines_apply.wait_for_link: a system update on this PC can restart what the other
    machine is reached over, and its row starts right after. Before the first thing of a run the
    machine is asked whether it answers; "ssh could not connect" is waited for, nothing else is."""

    REACH = re.compile(r"""-- laptop sh -c ' printf "@@RIVET begin\\n" ' rivet$""")

    def reaches(self) -> list[int]:
        return [n for n, ln in enumerate(self.traffic()) if self.REACH.search(ln)]

    def waiting(self, em) -> list[dict]:
        return [e for e in em.events if "does not answer yet" in (e["msg"] or "")]

    def away(self, back=None, wait=5.0, **world):
        self.collect()
        if world:
            self.world.write_text(json.dumps(dict(json.loads(self.world.read_text()) if self.world.exists() else {}, **world)))
        os.environ["FAKE_SSH_DOWN"] = "laptop"
        if back is not None:
            os.environ["FAKE_SSH_BACK"] = str(back)
        MA.LINK_WAIT_S, MA.LINK_STEPS_S = wait, (0.02,)

    def test_the_default_is_about_a_minute(self):
        import subprocess
        env = {k: v for k, v in os.environ.items() if k != "RIVET_MACHINE_LINK_S"}
        out = subprocess.run([sys.executable, "-c", "import machines_apply as A; print(A.LINK_WAIT_S, A.LINK_STEPS_S)"],
                             cwd=BACKEND, env=env, capture_output=True, text=True, timeout=60).stdout.strip()
        self.assertEqual(out, "60.0 (3, 6, 12)")
        self.assertLess(MA.POLL_TIMEOUT_S, 30)

    def test_a_machine_that_answers_is_asked_once_and_nothing_is_said(self):
        self.collect()
        rc, em = self.apply(BREW)
        self.assertEqual((rc, em.final["other"]["result"]), (0, "updated"))
        self.assertEqual(self.reaches(), [0])                           # the first thing sent, and only once
        self.assertEqual(self.waiting(em), [])
        self.assertEqual(em.events[0]["msg"][:8], "Updating")

    def test_a_link_that_comes_back_is_waited_for_and_the_update_runs(self):
        self.away(back=2)
        rc, em = self.apply(BREW)
        self.assertEqual((rc, em.final["status"], em.final["other"]["result"]), (0, "ok", "updated"), em.final)
        self.assertEqual(self.reaches(), [0, 1, 2])                     # two in vain, the third answered
        said = self.waiting(em)
        self.assertEqual(len(said), 1)                                  # said once, not once a try
        self.assertEqual(said[0]["msg"], "MacBook does not answer yet. Trying again for up to a minute…")
        self.assertEqual(said[0]["log"], "connect to host laptop port 22: Operation timed out")
        self.assertIs(em.events[0], said[0])
        log = self.traffic()
        self.assertTrue(self.writes())
        self.assertGreater(min(n for n, ln in enumerate(log) if ln.startswith("APPLY ")), 2)
        self.assertNotIn("after_check", [k for k, v in self.row(BREW).items() if v is None])

    def came_back_after(self, how):
        self.away(back=f"1:{how}")
        rc, em = self.apply(BREW)
        self.assertEqual((rc, em.final["other"]["result"]), (0, "updated"), em.final)
        self.assertEqual((self.reaches(), len(self.waiting(em))), ([0, 1], 1))
        return self.waiting(em)[0]["log"]

    def test_a_name_that_cannot_be_looked_up_yet_is_waited_for(self):
        self.assertIn("Temporary failure in name resolution", self.came_back_after("dns"))

    def test_a_refused_connection_is_waited_for(self):
        self.assertIn("Connection refused", self.came_back_after("refused"))

    def test_the_words_that_are_waited_for_and_the_ones_that_are_not(self):
        for line in ("ssh: connect to host mac port 22: Connection timed out",
                     "ssh: connect to host mac port 22: Operation timed out",
                     "Connection timed out during banner exchange",
                     "ssh: connect to host 203.0.113.9 port 22: No route to host",
                     "ssh: connect to host mac port 22: Network is unreachable",
                     "ssh: Could not resolve hostname mac: Name or service not known",
                     "ssh: Could not resolve hostname mac: Temporary failure in name resolution",
                     "ssh: connect to host mac port 22: Connection refused",
                     "ssh: connect to host mac port 22: Host is down"):
            self.assertTrue(MA.NOT_YET_RE.search(line), line)
            self.assertEqual(M.classify(255, line, {}, "mac", 5)[0], "unreachable", line)
        for line in ("me@mac: Permission denied (publickey,password).", "Host key verification failed.",
                     "WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!", "Connection closed by 203.0.113.7 port 22",
                     "Connection reset by 203.0.113.7 port 22", "client_loop: send disconnect: Broken pipe",
                     "kex_exchange_identification: read: Connection reset by peer", "Timeout, server mac not responding.", ""):
            self.assertFalse(MA.NOT_YET_RE.search(line), line)

    def test_a_connection_that_was_open_and_then_cut_is_not_waited_for(self):
        self.away(back="1:closed")
        rc, em = self.apply(BREW)
        self.assertEqual((self.reaches(), self.waiting(em)), ([0], []))
        self.assertEqual(em.final["other"]["result"], "updated")        # the run went on and said the rest itself

    def test_a_refused_key_is_not_waited_for(self):
        self.collect()
        self.world.write_text(json.dumps({"mac_away": 1, "keyless": True}))     # one "Permission denied", then it answers
        MA.LINK_WAIT_S, MA.LINK_STEPS_S = 5.0, (0.02,)
        rc, em = self.apply(BREW)
        self.assertEqual((self.reaches(), self.waiting(em)), ([0], []))

    def test_a_machine_that_stays_away_ends_as_it_always_did_after_a_bounded_wait(self):
        self.away(wait=0.3)
        t0 = time.monotonic()
        rc, em = self.apply(BREW)
        self.assertLess(time.monotonic() - t0, 20)
        self.assertEqual((rc, em.final["other"]["result"]), (1, "failed"))
        self.assertRegex(em.final["summary"], r"could not reach MacBook over ssh \(connect to host laptop port 22: "
                                              r"Operation timed out\); nothing was changed")
        self.assertEqual(self.writes(), [])
        self.assertEqual(len(self.waiting(em)), 1)
        tries = len(self.reaches())
        self.assertTrue(2 <= tries <= 40, tries)
        self.assertEqual(self.row(BREW)["action"], "update")
        rc, em = self.apply(BREW)                                       # the next row of the same run does not wait again
        self.assertEqual((rc, len(self.reaches()), self.waiting(em)), (1, tries, []))

    def test_one_that_answered_is_not_asked_again_by_the_same_run(self):
        self.collect()
        self.apply(BREW)
        n = len(self.reaches())
        self.world.unlink()
        self.collect()
        MA._silent.clear()
        rc, em = self.apply(BREW)
        self.assertEqual((rc, len(self.reaches())), (0, 0))             # collect() emptied the log; no new question
        self.assertEqual(n, 1)

    def test_no_wait_at_all_when_it_is_switched_off(self):
        self.away(wait=0)
        rc, em = self.apply(BREW)
        self.assertEqual((rc, self.reaches(), self.waiting(em)), (1, [0], []))

    def test_the_tailscale_switch_stays_one_ssh_session(self):
        os.environ["FAKE_SSH_TS"] = "off"
        rows = self.collect()
        if rows.get(TS, {}).get("action") != "turn_on":
            self.skipTest("no switch row in this fixture")
        rc, em = self.apply(TS)
        self.assertEqual(self.reaches(), [])

    def test_a_refusal_still_opens_no_ssh_session(self):
        self.collect()
        self.tamper(BREW, action="copy")
        self.refused(BREW, r"no Update button")

    def test_the_wait_only_ever_sends_the_one_printf(self):
        import inspect
        src = inspect.getsource(MA.wait_for_link)
        self.assertEqual(src.count("ssh_argv("), 1)
        self.assertIn("ssh_argv(ssh, host, REACH_SCRIPT, [])", src)
        self.assertNotIn("remote(", src)
        self.assertNotIn("MP.", src)                                    # the password is not its business


class WriteCommands(unittest.TestCase):
    """The complete list of things the apply scripts may start on another machine. A new command
    in a script fails here until it is added on purpose."""

    WRITES = {
        '"$B" upgrade --cask -- "$@" 2>&1 </dev/null',
        '"$B" upgrade -- "$@" 2>&1 </dev/null',
        '"$B" uninstall --cask -- "$1" 2>&1 </dev/null',            # machines_remove (2026-12-27 g)
        '"$B" uninstall --formula -- "$1" 2>&1 </dev/null',
        'sudo -n true 2>/dev/null',
        'sudo -n env DEBIAN_FRONTEND=noninteractive apt-get install --only-upgrade -y -- "$@" 2>&1 </dev/null',
        # machines_apple (2026-12-27 k): one update, by its label
        'sudo -n softwareupdate --install "$1" --agree-to-license 2>&1 </dev/null',
        # machines_macos (k, part 2): macOS itself, the one thing here that restarts another machine
        'sudo -n softwareupdate --install "$1" --restart --agree-to-license --user "SUB" --stdinpass 2>&1',
        'sudo -n softwareupdate --install "$1" --restart --agree-to-license 2>&1 </dev/null',
        'caffeinate -is -w $$ >/dev/null 2>&1 </dev/null',          # keeps it awake while this runs
        # 2026-12-27 f: the one setting, as the user
        'defaults write io.tailscale.ipn.macsys SUAutomaticallyUpdate -bool true 2>&1 </dev/null',
    }
    # programs that change nothing, and for the ones that could, the only first arguments allowed
    READS = {"export": None, "printf": None, "echo": None, "[": None, "exit": None, "shift": None, "head": None,
             "tail": None, "command": ("-v",), "systemctl": ("--failed",), "defaults": ("read",), "softwareupdate": ("--history",),
             "pmset": ("-g",), "ps": ("-axo",), "sysctl": ("-n",), "uname": ("-m",), "id": ("-un",), "grep": None,
             '"$SUDO_ASKPASS"': None,
             '"$B"': ("services", "missing", "linkage", "info")}
    READ_ONLY = ("brew-check", "apt-check", "brew-look", "history", "reach")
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
        for key, script in {**MA.SCRIPTS, **MR.SCRIPTS, **MAP.SCRIPTS, **MM.SCRIPTS}.items():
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
        self.assertEqual(sorted(MA.SCRIPTS), ["apt", "apt-check", "brew", "brew-check", "reach", "tailscale-auto"])
        self.assertEqual(MA.REACH_SCRIPT.strip(), 'printf "@@RIVET begin\\n"')     # the whole of it
        self.assertEqual(sorted(MR.SCRIPTS), ["brew-look", "brew-remove"])
        self.assertEqual(sorted(MAP.SCRIPTS), ["history", "install"])
        self.assertEqual(sorted(MM.SCRIPTS), ["restart"])

    def test_nothing_can_restart_or_shut_down_or_remove(self):
        for key, script in MA.SCRIPTS.items():
            self.assertNotRegex(script, r"\b(reboot|shutdown|halt|poweroff|restart|kexec|launchctl|softwareupdate|"
                                        r"rm|mv|dd|kill|pkill|killall|autoremove|purge|uninstall|dist-upgrade|"
                                        r"full-upgrade|curl|wget|eval|bash)\b", key)
            files = re.findall(r"(?<![0-9&])>\s*(\S+)", script.replace("2>&1", "").replace("2>/dev/null", ""))
            self.assertEqual([f for f in files if f != "/dev/null"], [], key)
            if key != "tailscale-auto":
                self.assertNotRegex(script, r"(?i)tailscale", key)                # 2026-12-27 c
            self.assertNotRegex(script, r"nohup|Tailscale", key)
        self.assertEqual(len(re.findall(r"\bsudo\b", "".join(MA.SCRIPTS.values()))), 2)
        self.assertNotRegex("".join(v for k, v in MA.SCRIPTS.items() if k != "apt"), r"\bsudo\b")

    def test_the_pin_itself_catches_an_addition(self):
        for bad in ('"$B" cleanup\n', "sudo reboot\n", 'if true; then "$B" uninstall x; fi\n', "X=$(sudo -n id)\n",
                    'echo hi | sudo tee /etc/x\n', 'systemctl restart docker\n', '"$T" down\n',
                    "defaults write io.tailscale.ipn.macsys SUAutomaticallyUpdate -bool false\n",
                    "defaults delete io.tailscale.ipn.macsys\n"):
            hits = [w for w in self.segments(bad)
                    if not (w[0] in self.READS and (self.READS[w[0]] is None or (w[1] if len(w) > 1 else "") in self.READS[w[0]]))
                    and " ".join(w) not in self.WRITES]
            self.assertTrue(hits, bad)

    def test_brew_cannot_wait_for_a_key_or_a_password(self):
        for key in ("brew", "brew-check"):
            for word in ("HOMEBREW_NO_AUTO_UPDATE=1", "HOMEBREW_NO_ENV_HINTS=1", "NONINTERACTIVE=1"):
                self.assertIn(word, MA.SCRIPTS[key], key)
        self.assertEqual(MA.BREW_SCRIPT.count("</dev/null"), 2)
        # brew's monthly cleanup, which an upgrade can start, would remove packages the row never named
        self.assertIn("HOMEBREW_NO_AUTOREMOVE=1", MA.BREW_SCRIPT)

    def test_the_read_scripts_are_not_this_files_business(self):
        self.assertFalse(set(MA.SCRIPTS.values()) & set(M.SCRIPTS.values()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
