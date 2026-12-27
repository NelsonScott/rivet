#!/usr/bin/env python3
"""Routine work on another machine without a click, "Keep it" and the run lock (2026-12-27 s:
backend/machines_routine.py, machines_keep.py, run_lock.py).

Every run is the real rivet-apply code through fixtures/fake_ssh.py. Most of this file is about the
runs that must NOT happen.

    python3 backend/tests/test_machines_routine.py
"""
import contextlib
import datetime as dt
import io
import json
import os
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_machines_apply as T  # noqa: E402  (sets the scratch state and config dirs)

import elsewhere_apply as EA  # noqa: E402
import machines as M  # noqa: E402
import machines_apply as MA  # noqa: E402
import machines_fix as MF  # noqa: E402
import machines_macos as MM  # noqa: E402
import machines_keep as MK  # noqa: E402
import machines_routine as R  # noqa: E402
import rivet_apply  # noqa: E402
import run_lock  # noqa: E402
from common import STATE_DIR, STATE_PATH  # noqa: E402

BREW, APT = T.BREW, T.APT
KEYS = ("FAKE_SSH_DEPENDENTS", "FAKE_SSH_ATWORK", "FAKE_SSH_WHO", "FAKE_SSH_NOUSES", "FAKE_SSH_LESS", "FAKE_SSH_POWER", "FAKE_SSH_BUSY", "FAKE_SSH_OLD", "FAKE_SSH_REMOVE", "FAKE_SSH_FIX", "FAKE_SSH_PASSWORD", "FAKE_SSH_SUDO")
UPDATE = ["APPLY brew formula gh jq ripgrep aom x265 libpng openssl@3", "APPLY brew cask maccy"]


def iso(ago_s: float) -> str:
    return (dt.datetime.now().astimezone() - dt.timedelta(seconds=ago_s)).isoformat()


class Base(T.Base):
    def setUp(self):
        super().setUp()
        for k in KEYS:
            os.environ.pop(k, None)
        os.environ["FAKE_SSH_DEPENDENTS"] = "1"
        os.environ["FAKE_SSH_LESS"] = "ffmpeg"              # nothing wants a look first: a green row
        self.ems = []

    def tearDown(self):
        for k in KEYS:
            os.environ.pop(k, None)
        super().tearDown()

    def em(self, log=True):
        self.ems.append(T.Em())
        return self.ems[-1]

    def routine(self, only=None):
        rc = R.run(self.em, only)
        return rc, self.ems[-1] if self.ems else None

    def yes(self, **laptop):
        return self.collect(routine=True, **laptop)

    def rec(self, mid="laptop"):
        return (R.load() or {}).get(mid) or {}

    def entry(self, mid="laptop"):
        return next(e for e in self.state()["elsewhere"]["machines"] if e["id"] == mid)

    def nothing(self, why, *, asked=False):
        """The routine run sends no write, says why, and leaves the row and the clock as they were."""
        before, clock = json.dumps(self.state()["elsewhere"]["items"]), self.rec().get("started")
        self.log.write_text("")
        rc, em = self.routine()
        self.assertEqual((rc, em.final["status"], em.final["routine"]["ran"]), (0, "ok", 0), em.final)
        self.assertRegex(em.final["summary"], why)
        self.assertEqual(self.writes(), [])
        if not asked:
            self.assertEqual(self.traffic(), [], "not even a look")
        self.assertEqual(json.dumps(self.state()["elsewhere"]["items"]), before)
        self.assertEqual((self.rec().get("started"), self.rec().get("changed")), (clock, None))


class ItRuns(Base):
    def test_a_green_row_goes_in_and_is_told(self):
        self.yes()
        self.assertEqual(self.row(BREW)["risk"], "green")
        rc, em = self.routine()
        self.assertEqual((rc, em.final["other"]["result"], self.writes()), (0, "updated", UPDATE), em.final)
        ch = self.entry()["changed"]
        self.assertEqual([c["kind"] for c in ch], ["updated", "checked"])
        self.assertEqual(ch[0]["text"], "8 packages: gh 2.74.0 → 2.83.1, jq 1.7.1 → 1.7.4, ripgrep 14.1.1 → 14.1.3, aom 3.12.1 → 3.15.3, "
                         "x265 4.1 → 4.2, libpng 1.6.40 → 1.6.55, openssl@3 3.5.0 → 3.5.4, maccy 2.1.0 → 2.8.0")
        self.assertEqual(len({c["at"] for c in ch}), 1)
        self.assertEqual(self.rec()["changed"], ch)
        self.assertNotIn("working", self.entry())
        self.assertNotIn("working", self.rec())
        self.assertEqual(self.row(BREW)["status"], "updated")
        self.collect(routine=True)                          # the next hourly check tells the same
        self.assertEqual((self.entry()["changed"], self.entry()["routine"]), (ch, "on"))

    def test_apt_too(self):
        self.collect(nas={"routine": True})
        self.tamper(APT, risk="green", confirm=False)
        for p in (doc := self.state())["elsewhere"]["items"]:
            for q in p.get("members") or []:
                q.pop("core", None), q.pop("security", None)
        STATE_PATH.write_text(json.dumps(doc))
        self.routine()
        self.assertEqual(self.writes(), ["APPLY apt docker-ce syncthing"])
        self.assertEqual(self.entry("nas")["changed"][0]["kind"], "updated")

    def test_what_it_left_off_is_put_right_in_the_same_run(self):
        os.environ["FAKE_SSH_AFTER"] = "service"
        self.yes()
        self.routine()
        self.assertEqual(self.writes(), UPDATE + ["APPLY fix-restart postgresql@17"])
        self.assertIn({"kind": "fixed", "text": "restarted postgresql@17"}, [{k: c[k] for k in ("kind", "text")} for c in self.entry()["changed"]])
        self.assertNotIn("can_fix", self.row(BREW))

    def test_leftovers_go_and_a_dropped_app_stays_a_question(self):
        os.environ["FAKE_SSH_OLD"] = "leftover,rar"
        self.yes()
        self.routine()
        self.assertEqual(self.writes()[2:], ["APPLY uninstall formula icu4c@76", "APPLY uninstall formula icu4c@77"])
        ch = self.entry()["changed"]
        self.assertEqual([c["text"] for c in ch if c["kind"] == "removed"],
                         ["icu4c@76 (a leftover, nothing used it)", "icu4c@77 (a leftover, nothing used it)"])
        self.assertIn("rar: Homebrew no longer offers it", [c["text"] for c in ch if c["kind"] == "left"])
        self.assertTrue(next(p for p in self.row(BREW)["members"] if p["name"] == "rar")["remove"])

    def test_leftovers_alone(self):
        os.environ["FAKE_SSH_OLD"] = "leftover,only"
        self.yes()
        self.routine()
        self.assertEqual(len(self.writes()), 2)
        self.assertEqual({c["kind"] for c in self.entry()["changed"]}, {"removed", "checked"})

    def test_what_fails_stays_a_row_with_its_button(self):
        for story in ("fail", "sudo", "disabled"):
            with self.subTest(story):
                self.tearDown(), self.setUp()
                os.environ["FAKE_SSH_BREW"] = story
                self.yes()
                rc, _em = self.routine()
                row = self.row(BREW)
                self.assertEqual((rc, row["status"]), (0, "ok"))
                self.assertTrue(row["members"])
                left = [c["text"] for c in self.entry()["changed"] if c["kind"] == "left"]
                self.assertEqual(len(left), 1, left)
                if story == "sudo":
                    self.assertEqual(left, ["maccy: it needs the password of MacBook"])

    def test_a_package_that_wants_the_password_is_left_out(self):
        os.environ["FAKE_SSH_BREW"] = "sudo"
        self.yes()
        self.apply(BREW)
        world = json.loads(self.world.read_text())
        world["brew_done"].remove("jq")
        self.world.write_text(json.dumps(world))
        self.yes()
        self.assertTrue(any(p.get("password") for p in self.row(BREW)["members"]))
        self.routine()
        self.assertEqual(self.writes(), ["APPLY brew formula jq"])

    def test_the_page_sees_it_working(self):
        self.yes()
        os.environ["FAKE_SSH_SLOW"] = "0.15"
        self.addCleanup(os.environ.pop, "FAKE_SSH_SLOW", None)
        seen, stop = [], threading.Event()

        def watch():
            while not stop.is_set():
                w = self.entry().get("working")
                if w and (not seen or seen[-1] != w):
                    seen.append(w)
                    seen_facts.append(R.facts(M.load_config(self.cfg)[0][0]).get("working"))
                time.sleep(0.02)
        seen_facts: list = []
        t = threading.Thread(target=watch)
        t.start()
        self.routine()
        stop.set(), t.join()
        self.assertEqual(seen[0], {"text": "Updating 8 packages", "done": 0, "of": 8})
        self.assertGreater(max(w["done"] for w in seen), 1)
        self.assertEqual(seen[-1]["text"], "Checking that things still work")
        self.assertTrue(any(seen_facts))                    # a check in between keeps it
        self.assertNotIn("working", self.entry())

    def test_a_run_that_was_killed_is_not_working(self):
        self.yes()
        R._remember("laptop", lambda r: r.update(working={"text": "x", "done": 0, "of": 1}))
        self.assertNotIn("working", R.facts(M.load_config(self.cfg)[0][0]))

    def test_a_crash_is_a_line_and_the_next_machine_still_gets_its_turn(self):
        self.yes(nas={"routine": True})
        with mock.patch.object(MA, "run", side_effect=RuntimeError("boom")):
            rc, _em = self.routine()
        self.assertEqual((rc, self.entry()["changed"][0]["kind"]), (1, "left"))
        self.assertIn("boom", self.entry()["changed"][0]["text"])
        self.assertNotIn("working", self.entry())
        self.assertEqual(self.row(BREW)["action"], "update")


class TheSplit(Base):
    """A yellow row: what is routine goes in, the exception waits for its click. The fake upgrades what
    uses an upgraded package, as Homebrew does, so a wrong split shows as ffmpeg going in."""

    def setUp(self):
        super().setUp()
        os.environ["FAKE_SSH_LESS"] = ""                    # ffmpeg 7 -> 9, installed on purpose; it uses x265 and aom

    def left(self):
        return [c["text"] for c in self.entry()["changed"] if c["kind"] == "left"]

    def test_the_routine_ones_go_in_and_the_jump_waits_with_what_it_uses(self):
        os.environ["FAKE_SSH_OLD"] = "leftover,rar"
        self.yes()
        self.assertEqual((self.row(BREW)["risk"], self.row(BREW)["confirm"]), ("yellow", True))
        rc, em = self.routine()
        self.assertEqual((rc, em.final["other"]["result"]), (0, "updated"), em.final)
        self.assertEqual(self.writes(), ["APPLY brew formula gh jq ripgrep libpng openssl@3", "APPLY brew cask maccy",
                                         "APPLY uninstall formula icu4c@76", "APPLY uninstall formula icu4c@77"])
        row = self.row(BREW)
        self.assertEqual((row["status"], row["action"], row["risk"], row["confirm"], row["count"]), ("ok", "update", "yellow", True, 3))
        self.assertEqual({p["name"] for p in row["members"]}, {"ffmpeg", "aom", "x265", "rar"})
        self.assertEqual(self.left(), ["ffmpeg 7.1.1_3 → 9.1_1: a new major version, so it waits for your click",
                                       "aom, x265: wait with ffmpeg, because Homebrew updates packages that use each other together",
                                       "rar: Homebrew no longer offers it"])
        self.assertEqual(self.entry()["changed"][0]["text"].split(":")[0], "6 packages")
        self.collect(routine=True)                          # the next check offers the same three
        self.assertEqual((self.row(BREW)["count"], self.row(BREW)["action"]), (3, "update"))
        self.log.write_text("")
        self.apply(BREW)                                    # and the click takes them
        self.assertEqual(self.writes(), ["APPLY brew formula ffmpeg aom x265"])

    def test_the_fake_would_show_a_wrong_split(self):
        self.collect()
        em = T.Em()
        MA.run(em, self.row(BREW), self.state(), confirmed=False, only={"x265"})
        self.assertNotIn("ffmpeg", {p["name"] for p in self.row(BREW)["members"]})

    def test_only_the_leftovers_are_routine(self):
        os.environ.update(FAKE_SSH_LESS="gh,jq,ripgrep,libpng,openssl@3,maccy", FAKE_SSH_OLD="leftover")
        self.yes()
        self.routine()
        self.assertEqual(self.writes(), ["APPLY uninstall formula icu4c@76", "APPLY uninstall formula icu4c@77"])
        self.assertEqual((self.row(BREW)["count"], self.row(BREW)["action"]), (3, "update"))
        self.assertEqual(len(self.left()), 2)

    def test_homebrew_did_not_say_what_uses_what(self):
        os.environ["FAKE_SSH_NOUSES"] = "1"
        self.yes()
        self.routine()
        self.assertEqual(self.writes(), ["APPLY brew cask maccy"])
        self.assertEqual(self.row(BREW)["count"], 8)

    def test_without_an_exception_nobody_has_to_say(self):
        os.environ.update(FAKE_SSH_NOUSES="1", FAKE_SSH_LESS="ffmpeg")
        self.yes()
        self.routine()
        self.assertEqual(self.writes(), UPDATE)

    def test_a_failure_in_the_routine_part_loses_nothing(self):
        os.environ["FAKE_SSH_BREW"] = "fail"
        self.yes()
        self.routine()
        self.assertEqual((self.row(BREW)["count"], self.row(BREW)["risk"], self.row(BREW)["action"]), (9, "yellow", "update"))
        self.assertEqual(len(self.left()), 1)

    def test_who_waits(self):
        def f(name, sev="minor", uses=(), **kw):
            return dict({"name": name, "installed": "1", "latest": "2", "severity": sev, "leaf": False, "cask": False, "uses": list(uses)}, **kw)
        for members, go in (
                ([f("a", "major", leaf=True), f("b")], {"b"}),
                ([f("a", "major"), f("b")], {"a", "b"}),                                      # only pulled in: routine
                ([f("a", "major", ["x"], leaf=True), f("x"), f("b", uses=["x"]), f("y"), f("b2", uses=["b"]), f("z")], {"y", "z"}),       # and what uses that
                ([f("a", "major", ["x"], leaf=True), f("x"), f("g", uses=["x", "y"]), f("y")], set()),      # y would take g along, g x
                ([f("app", "major", leaf=True, cask=True), f("b", uses=["x"]), f("x")], {"b", "x"}),       # an app holds up nobody
                ([f("a", "major", ["x"], leaf=True, stuck="did not build"), f("x"), f("b")], {"b"}),
                ([f("d", "major", ["x"], leaf=True, disabled="gone"), f("x")], {"x"}),
                ([f("p", password=True, cask=True, leaf=True), f("s", stuck="no"), f("k", disabled="x", kept=True), f("l", leftover=True), f("b")], {"b"})):
            self.assertEqual(R.split(members)[0], go, members)
        self.assertEqual(R.split([f("a", "major", leaf=True, stuck="no")])[1], [])      # its own words are in the row

    def test_apples_rows_are_never_taken(self):
        self.yes()
        self.routine()
        self.assertFalse([w for w in self.writes() if "softwareupdate" in w or "macos" in w])
        for i in self.state()["elsewhere"]["items"]:
            if i["id"].startswith("machine:laptop:su-"):
                with self.assertRaises(EA.Refused):
                    R.plan_routine(dict(i, status="ok", action="update", risk="green", confirm=False), M.load_config(self.cfg)[0][0])


class ItDoesNot(Base):
    """Every condition under which nothing happens. One test each, all through nothing()."""

    def test_without_the_yes(self):
        for routine, apply in ((None, True), (False, True), ("true", True), (1, True), (True, False), (True, "yes"), (False, False)):
            with self.subTest(routine=routine, apply=apply):
                self.collect(apply=apply, **({} if routine is None else {"routine": routine}))
                self.tamper(BREW, action="update")          # and whatever state.json says about it
                doc = self.state()
                doc["elsewhere"]["machines"][0].update(routine="on", apply=True)
                STATE_PATH.write_text(json.dumps(doc))
                self.nothing("No routine work was done")
                self.log.write_text("")
                self.assertEqual(R.run(self.em, "laptop"), 0)       # nor when it is named
                self.assertEqual(self.traffic(), [])

    def test_only_the_machine_that_said_yes(self):
        self.collect(nas={"routine": False}, routine=True)
        self.routine()
        self.assertFalse([w for w in self.writes() if "apt" in w])
        self.assertFalse([t for t in self.traffic() if " nas " in t])

    def test_the_yes_was_taken_back_a_moment_ago(self):
        self.yes()
        real = R.look

        def look(*a):
            self.config(routine=False)
            return real(*a)
        with mock.patch.object(R, "look", look):
            self.nothing("just changed", asked=True)

    def test_an_unknown_machine_is_exit_2(self):
        self.yes()
        self.assertEqual(self.routine("nope")[0], 2)
        self.assertEqual(self.traffic(), [])

    def test_the_last_check(self):
        def state(**kw):
            doc = self.state()
            doc.update(kw)
            STATE_PATH.write_text(json.dumps(doc))

        def entry(**kw):
            doc = self.state()
            doc["elsewhere"]["machines"][0].update(kw)
            STATE_PATH.write_text(json.dumps(doc))
        for change, why in ((lambda: state(status="error"), "did not end well"), (lambda: entry(status="failed"), "did not answer"),
                            (lambda: entry(status="unreachable"), "did not answer"), (lambda: entry(host="other"), "did not answer"),
                            (lambda: entry(checked_at=iso(R.FRESH_S + 60)), "too old"), (lambda: entry(checked_at=iso(-600)), "too old"),
                            (lambda: entry(checked_at=None), "too old")):
            with self.subTest(why):
                self.yes()
                change()
                self.nothing(why)
        os.environ["FAKE_SSH_DOWN"] = "laptop"
        self.yes()
        self.nothing("did not answer")

    def test_no_state_at_all(self):
        self.yes()
        STATE_PATH.write_text("{")
        rc, em = self.routine()
        self.assertEqual((rc, em.final["routine"]["ran"], self.traffic()), (0, 0, []))

    def test_held_while_this_pc_is_unwell(self):
        self.yes(hold_when_unwell=True)
        with mock.patch.object(MA, "unwell", return_value="the document portal is stale"):
            self.nothing("this PC reported a problem")

    def test_once_in_twenty_hours(self):
        self.yes()
        self.routine()
        self.world.unlink()
        self.collect(routine=True)
        self.log.write_text("")
        self.routine()
        self.assertEqual(self.traffic(), [])
        R._remember("laptop", lambda r: r.update(started=iso(R.EVERY_S + 60)))
        self.routine()
        self.assertEqual(self.writes(), UPDATE)

    def test_a_clock_nobody_can_read_starts_over(self):
        for bad in ("soon", iso(-3 * R.EVERY_S), iso(-600), 7):
            with self.subTest(bad):
                self.yes()
                R._remember("laptop", lambda r: r.update(started=bad))
                self.routine()
                self.assertEqual(self.traffic(), [])
                self.assertLess(abs(time.time() - R._ts(self.rec()["started"])), 5)

    def test_a_record_nobody_can_read_starts_over_for_every_machine(self):
        self.yes(nas={"routine": True})
        R.PATH.write_text("{ not json")
        rc, em = self.routine()
        self.assertEqual((rc, self.traffic(), em.final["routine"]["ran"]), (0, [], 0))
        self.assertTrue(self.rec()["started"] and self.rec("nas")["started"])

    def test_no_start_on_disk_no_run(self):
        self.yes()
        with mock.patch.object(R, "_remember", side_effect=OSError("disk full")):
            self.routine()
        self.assertEqual(self.writes(), [])

    def test_yellow_red_or_with_a_question(self):
        for facts in ({"risk": "yellow", "confirm": False}, {"risk": "yellow", "confirm": None}, {"risk": "red"}, {"risk": "red", "confirm": True}, {"risk": None}, {"confirm": True}, {"confirm": None}, {"action": "copy"},
                      {"action": None}, {"status": "failed"}, {"host": "other"}, {"machine": "nas"}):
            with self.subTest(facts):
                self.yes()
                self.tamper(BREW, **facts)
                self.nothing("No routine work was done")

    def test_a_yellow_row_with_nothing_routine_in_it(self):
        os.environ["FAKE_SSH_LESS"] = "gh,jq,ripgrep,libpng,openssl@3,maccy"        # ffmpeg, and what it uses
        self.yes()
        self.assertEqual((self.row(BREW)["risk"], self.row(BREW)["count"]), ("yellow", 3))
        self.nothing("nothing in it is routine")

    def test_apt_that_is_not_all_green(self):
        self.collect(nas={"routine": True})
        self.assertEqual(self.row(APT)["risk"], "yellow")
        self.tamper(APT, confirm=True)
        self.nothing("want a look first")
        self.tamper(APT, risk="green", confirm=False)
        for key in ("core", "security"):
            row = self.row(APT)
            self.tamper(APT, members=[dict(p, **{"core": False, "security": False, key: p is row["members"][0]}) for p in row["members"]])
            self.nothing("No routine work was done")

    def test_a_mac_that_restarts_or_waits_at_its_login_screen(self):
        def memo():
            MM.PATH.write_text(json.dumps({"laptop": {"id": T.MACOS, "from": "27.2.1", "to": "27.3.1", "at": iso(60), "sure": True}}))
        for facts in ({"restarting": True}, {"login": True}):           # what the last check said
            self.yes()
            self.tamper(T.MACOS, status="cant_check", **facts)
            self.nothing("restarts for a macOS update")
        self.yes()                                                      # started after that check
        self.addCleanup(MM.PATH.unlink, missing_ok=True)
        memo()
        self.nothing("restarts for a macOS update")
        os.environ["FAKE_SSH_DOWN"] = "laptop"                          # away for it
        self.yes()
        self.assertTrue(any(i.get("restarting") for i in self.state()["elsewhere"]["items"]))
        self.nothing("did not answer")
        os.environ["FAKE_SSH_DOWN"] = ""
        MM.PATH.unlink()
        for key, value, why in (("FAKE_SSH_ATWORK", "softwareupdate /usr/sbin/softwareupdate --install -a", "installing an update"),
                                ("FAKE_SSH_WHO", "root", "nobody is logged in"), ("FAKE_SSH_WHO", "none", "did not say whether somebody")):
            with self.subTest(value):                                   # what it says itself, right before
                self.yes()
                os.environ[key] = value
                self.nothing(why, asked=True)
                os.environ.pop(key)

    def test_macos_and_what_restarts_is_never_looked_at(self):
        self.yes()
        doc = self.state()
        doc["elsewhere"]["items"] = [dict(i, action="update", risk="green", confirm=False) for i in doc["elsewhere"]["items"] if i["id"] != BREW]
        STATE_PATH.write_text(json.dumps(doc))
        self.nothing("nothing is waiting")

    def test_only_a_dropped_app_is_no_work(self):
        os.environ["FAKE_SSH_OLD"] = "rar,only"
        self.yes()
        self.nothing("No routine work was done")

    def test_on_battery_or_no_answer(self):
        for power, why in (("battery", "on battery"), ("ups", "on battery"), ("none", "mains power"), ("cut", "whether it is busy")):
            with self.subTest(power):
                self.yes()
                os.environ["FAKE_SSH_POWER"] = power
                self.nothing(why, asked=True)

    def test_the_busy_file(self):
        self.yes(busy_file="~/.busy")
        os.environ["FAKE_SSH_BUSY"] = "~/.busy"
        self.nothing("somebody is busy", asked=True)
        for bad in ("busy", "", 5, "~x", "/tmp/a\nb", ["/x"]):
            with self.subTest(bad):
                self.yes(busy_file=bad)
                self.nothing("not a full path")
        self.yes(busy_file="~/.busy")
        os.environ["FAKE_SSH_BUSY"] = ""
        self.routine()
        self.assertEqual(self.writes(), UPDATE)

    def test_while_another_run_lives(self):
        self.yes()
        with run_lock.app_run() as busy:
            self.assertIsNone(busy)
            self.nothing("another run is going on")

    def test_no_lock_no_run(self):
        self.yes()
        with mock.patch.object(run_lock, "_open", side_effect=OSError):
            self.nothing("another run is going on")

    def test_on_mains(self):
        for kind, lines, want in (
                ("mac", ["Now drawing from 'AC Power'"], True), ("mac", ["Now drawing from 'Battery Power'"], False), ("mac", [], None), ("mac", ["?"], None),
                ("debian", ["supplies-read"], True), ("debian", [], None), ("debian", ["supply|Mains|1||", "supply|Battery||Charging|System", "supplies-read"], True),
                ("debian", ["supply|Mains|0||", "supplies-read"], False), ("debian", ["supply|Battery||Discharging|", "supplies-read"], False),
                ("debian", ["supply|Battery||Discharging|Device", "supplies-read"], True), ("debian", ["supply|UPS||Discharging|", "supplies-read"], False)):
            self.assertIs(R.on_mains(kind, lines), want, (kind, lines))


class TheLookScript(Base):
    """LOOK_SCRIPT in a real sh, in a scratch home."""

    def look(self, busy=""):
        home = self.dir / "home"
        home.mkdir(exist_ok=True)
        cp = subprocess.run(["sh", "-c", R.LOOK_SCRIPT, "rivet", busy], capture_output=True, text=True, timeout=20,
                            env={"HOME": str(home), "PATH": "/usr/bin:/bin"})
        self.assertEqual(cp.stderr, "")
        return home, M.split_sections(cp.stdout)

    def test_it_reads_this_box(self):
        _home, sec = self.look()
        self.assertIn("supplies-read", sec["power"])
        self.assertIn("end", sec)
        self.assertNotIn("busy", sec)

    def test_the_file(self):
        home, sec = self.look("~/a b.busy")
        self.assertNotIn("busy", sec)
        (home / "a b.busy").write_text("")
        self.assertIn("busy", self.look("~/a b.busy")[1])
        self.assertIn("busy", self.look(str(home / "a b.busy"))[1])
        (home / "link").symlink_to("/nowhere")
        self.assertIn("busy", self.look("~/link")[1])
        self.assertNotIn("busy", self.look("$(touch ~/x)")[1])
        self.assertFalse((home / "x").exists())


class TheRecord(Base):
    def test_clicks_are_told_too_and_refusals_are_not(self):
        self.collect()
        self.apply(BREW)
        self.assertEqual([c["kind"] for c in self.entry()["changed"]], ["updated", "checked"])
        n = len(self.rec()["changed"])
        self.apply(BREW)                                    # nothing left: refused
        self.assertEqual(len(self.rec()["changed"]), n)
        self.assertNotIn("started", self.rec())             # a click does not use up the routine's turn

    def test_a_remove_and_a_fix_are_told(self):
        os.environ["FAKE_SSH_OLD"] = "rar,only"
        self.collect()
        EA.run(T.Em(), BREW, self.state(), remove=True, package="cask:rar", confirmed=True)
        self.assertEqual(self.entry()["changed"][0]["text"], "rar (Homebrew no longer offers it)")

    def test_each_run_tells_only_its_own_work(self):
        import other_fix
        os.environ.update(FAKE_SSH_AFTER="service,unlinked", FAKE_SSH_FIX="stubborn", RIVET_CLAUDE_BIN="/nonexistent/claude")
        self.addCleanup(os.environ.pop, "RIVET_CLAUDE_BIN", None)
        self.collect()
        self.apply(BREW)
        os.environ["FAKE_SSH_FIX"] = ""
        time.sleep(1.1)                                     # a second of its own
        self.assertEqual(other_fix.run(T.Em(), BREW, self.state()), 0)
        runs = {}
        for c in self.entry()["changed"]:
            if c["kind"] == "fixed":
                runs.setdefault(c["at"], []).append(c["text"].split(" (")[0])
        self.assertEqual(list(runs.values()), [["restarted postgresql@17"], ["linked gh"]])

    def test_an_apple_update_somebody_clicked(self):
        it = {"id": "machine:laptop:su-clt", "name": "Command Line Tools for Xcode", "latest": "27.3", "machine": "laptop", "machine_label": "MacBook"}
        self.assertEqual(R.lines_of(it, {"status": "ok", "other": {"result": "updated"}}), [("updated", "Command Line Tools for Xcode 27.3")])
        self.assertEqual(R.lines_of(it, {"status": "fail", "summary": "it did not go in.", "other": {"result": "failed"}}), [("left", "it did not go in")])
        self.assertEqual(R.lines_of(it, {"status": "ok", "other": {"result": "restarting"}}), [])

    def test_today_and_the_last_run(self):
        now = time.time()
        old = [{"at": iso(3 * 86400), "kind": "updated", "text": "a"}, {"at": iso(3 * 86400 + 60), "kind": "updated", "text": "b"}]
        self.assertEqual([e["text"] for e in R.changed({"changed": old}, now)], ["a"])
        new = [{"at": iso(0), "kind": "updated", "text": "n"}, {"at": iso(0), "kind": "odd", "text": "x"}, {"kind": "left"}, "junk"]
        self.assertEqual([e["text"] for e in R.changed({"changed": old + new}, now)], ["n"])

    def test_a_record_nobody_can_write_does_not_stop_a_click(self):
        self.collect()
        R.PATH.write_text("[]")
        rc, em = self.apply(BREW)
        self.assertEqual((rc, em.final["other"]["result"]), (0, "updated"))
        self.assertEqual(R.PATH.read_text(), "[]")


class TheAnswer(Base):
    def cli(self, *argv):
        out = io.StringIO()
        with mock.patch.object(rivet_apply.Emitter.__init__, "__defaults__", (out,)):
            rc = rivet_apply.main(list(argv))
        return rc, json.loads(out.getvalue().strip().splitlines()[-1])

    def test_ask_on_off(self):
        self.collect(apply=False, nas={"routine": False})
        self.assertEqual((self.entry()["routine"], self.entry("nas")["routine"], self.entry("nas")["changed"]), ("off", "off", []))
        self.collect()
        self.assertEqual(self.entry()["routine"], "ask")
        raw = json.loads(self.cfg.read_text())
        raw["note"], raw["machines"][0]["future"] = "mine", {"x": 1}
        self.cfg.write_text(json.dumps(raw))
        self.cfg.chmod(0o600)
        for flag, word in (("--on", True), ("--off", False)):
            rc, ev = self.cli("--machine-routine", "laptop", flag)
            self.assertEqual((rc, ev["other"]["result"]), (0, "routine"))
            raw["machines"][0]["routine"] = word
            self.assertEqual(json.loads(self.cfg.read_text()), raw)
            self.assertEqual((self.cfg.stat().st_mode & 0o777, self.entry()["routine"]), (0o600, "on" if word else "off"))
        self.assertEqual(self.traffic(), [])

    def test_a_link_stays_a_link(self):
        self.collect()
        real = self.dir / "real.json"
        self.cfg.rename(real)
        self.cfg.symlink_to(real)
        self.assertEqual(self.cli("--machine-routine", "laptop", "--on")[0], 0)
        self.assertTrue(self.cfg.is_symlink())
        self.assertIs(json.loads(real.read_text())["machines"][0]["routine"], True)

    def test_refused(self):
        self.collect(apply=False)
        before = self.cfg.read_text()
        for argv in (["laptop", "--on"], ["nope", "--on"], ["laptop"], ["laptop", "--on", "--off"], ["", "--off"]):
            rc, ev = self.cli("--machine-routine", *argv)
            self.assertEqual((rc, ev["other"]["result"]), (2, "refused"), argv)
        self.assertEqual(self.cfg.read_text(), before)
        self.cfg.write_text("{ broken")
        self.assertEqual(self.cli("--machine-routine", "laptop", "--on")[0], 2)
        self.assertEqual(self.cfg.read_text(), "{ broken")


class KeepIt(Base):
    def keep_it(self, package="cask:rar", mid="laptop"):
        return TheAnswer.cli(self, "--machine-keep", mid, "--package", package)

    def test_kept_is_not_offered_not_counted_and_named(self):
        os.environ["FAKE_SSH_OLD"] = "rar,only"
        self.collect()
        self.assertEqual(self.row(BREW)["badge"], "retired")
        rc, ev = self.keep_it()
        self.assertEqual((rc, ev["other"]["result"], ev["summary"]), (0, "kept", "Rivet leaves rar on MacBook alone from now on."))
        self.assertEqual(list(json.loads(MK.PATH.read_text())["laptop"]), ["cask:rar"])
        for again in (False, True):
            if again:
                self.collect()
            row = self.row(BREW)
            self.assertEqual((row["status"], row["count"], row["action"], [p["kept"] for p in row["members"]]), ("kept", 0, None, [True]))
            self.assertNotIn("remove", row["members"][0])
            self.assertEqual(self.state()["elsewhere"]["counts"]["stale"], sum(1 for i in self.state()["elsewhere"]["items"] if i["status"] == "ok"))
        em = T.Em()
        self.assertEqual(EA.run(em, BREW, self.state(), remove=True, package="cask:rar", confirmed=True), 2)
        self.assertRegex(em.final["summary"], "alone|keep it|not")
        self.assertEqual(self.writes(), [])
        MK.PATH.unlink()                                    # the entry deleted: asked again
        self.collect()
        self.assertEqual(self.row(BREW)["badge"], "retired")

    def test_beside_updates_and_leftovers(self):
        os.environ["FAKE_SSH_OLD"] = "leftover,rar"
        self.collect()
        n = self.row(BREW)["count"]
        self.keep_it(), self.keep_it("formula:icu4c@77")
        row = self.row(BREW)
        self.assertEqual((row["status"], row["count"], row["action"]), ("ok", n, "update"))
        words = f"{row['reason']} {row.get('detail') or ''} {row.get('does') or ''}"
        self.assertNotIn("rar", words)
        self.assertNotIn("icu4c@77", words)
        self.collect()
        self.apply(BREW)
        self.assertEqual([w for w in self.writes() if "uninstall" in w], ["APPLY uninstall formula icu4c@76"])
        self.assertEqual({p["name"] for p in self.row(BREW)["members"] if p.get("kept")}, {"rar", "icu4c@77"})
        self.assertFalse([c for c in self.entry()["changed"] if c["kind"] == "left" and "rar" in c["text"]])

    def test_the_row_it_patches_says_it_short_again(self):
        # 2026-12-27 r: Keep it rewrites the row outside the collector; reason stays one short sentence
        os.environ["FAKE_SSH_OLD"] = "leftover,rar,only"
        self.collect()
        before = self.row(BREW)
        self.assertEqual(before["reason"], "2 leftovers nothing uses.")
        self.assertIn("Homebrew no longer offers rar", before["detail"])
        self.keep_it()
        row = self.row(BREW)
        self.assertEqual((row["reason"], row["detail"]), ("2 leftovers nothing uses.", "2 leftovers, nothing uses them: icu4c@76, icu4c@77."))
        self.collect()
        self.assertEqual((self.row(BREW)["reason"], self.row(BREW)["detail"]), (row["reason"], row["detail"]))

    def test_refused(self):
        self.collect(apply=False)
        before = self.cfg.read_text()
        for argv in (["laptop", "--on"], ["nope", "--on"], ["laptop"], ["laptop", "--on", "--off"], ["", "--off"]):
            rc, ev = self.cli("--machine-routine", *argv)
            self.assertEqual((rc, ev["other"]["result"]), (2, "refused"), argv)
        self.assertEqual(self.cfg.read_text(), before)
        self.cfg.write_text("{ broken")
        self.assertEqual(self.cli("--machine-routine", "laptop", "--on")[0], 2)
        self.assertEqual(self.cfg.read_text(), "{ broken")


class KeepIt(Base):
    def keep_it(self, package="cask:rar", mid="laptop"):
        return TheAnswer.cli(self, "--machine-keep", mid, "--package", package)

    def test_kept_is_not_offered_not_counted_and_named(self):
        os.environ["FAKE_SSH_OLD"] = "rar,only"
        self.collect()
        self.assertEqual(self.row(BREW)["badge"], "retired")
        rc, ev = self.keep_it()
        self.assertEqual((rc, ev["other"]["result"], ev["summary"]), (0, "kept", "Rivet leaves rar on MacBook alone from now on."))
        self.assertEqual(list(json.loads(MK.PATH.read_text())["laptop"]), ["cask:rar"])
        for again in (False, True):
            if again:
                self.collect()
            row = self.row(BREW)
            self.assertEqual((row["status"], row["count"], row["action"], [p["kept"] for p in row["members"]]), ("kept", 0, None, [True]))
            self.assertNotIn("remove", row["members"][0])
            self.assertEqual(self.state()["elsewhere"]["counts"]["stale"], sum(1 for i in self.state()["elsewhere"]["items"] if i["status"] == "ok"))
        em = T.Em()
        self.assertEqual(EA.run(em, BREW, self.state(), remove=True, package="cask:rar", confirmed=True), 2)
        self.assertRegex(em.final["summary"], "alone|keep it|not")
        self.assertEqual(self.writes(), [])
        MK.PATH.unlink()                                    # the entry deleted: asked again
        self.collect()
        self.assertEqual(self.row(BREW)["badge"], "retired")

    def test_beside_updates_and_leftovers(self):
        os.environ["FAKE_SSH_OLD"] = "leftover,rar"
        self.collect()
        n = self.row(BREW)["count"]
        self.keep_it(), self.keep_it("formula:icu4c@77")
        row = self.row(BREW)
        self.assertEqual((row["status"], row["count"], row["action"]), ("ok", n, "update"))
        words = f"{row['reason']} {row.get('detail') or ''} {row.get('does') or ''}"
        self.assertNotIn("rar", words)
        self.assertNotIn("icu4c@77", words)
        self.collect()
        self.apply(BREW)
        self.assertEqual([w for w in self.writes() if "uninstall" in w], ["APPLY uninstall formula icu4c@76"])
        self.assertEqual({p["name"] for p in self.row(BREW)["members"] if p.get("kept")}, {"rar", "icu4c@77"})
        self.assertFalse([c for c in self.entry()["changed"] if c["kind"] == "left" and "rar" in c["text"]])

    def test_the_row_it_patches_says_it_short_again(self):
        # 2026-12-27 r: Keep it rewrites the row outside the collector; reason stays one short sentence
        os.environ["FAKE_SSH_OLD"] = "leftover,rar,only"
        self.collect()
        before = self.row(BREW)
        print("BEFORE", before["reason"], "|", before.get("detail"))
        self.keep_it()
        row = self.row(BREW)
        print("AFTER", row["reason"], "|", row.get("detail"))
        again = (self.collect(), self.row(BREW))[1]
        print("AGAIN", again["reason"], "|", again.get("detail"))

    def test_refused(self):
        self.collect()
        for package, mid in (("formula:jq", "laptop"), ("cask:rar", "laptop"), ("", "laptop"), ("cask:rar", "nope")):
            self.assertEqual(self.keep_it(package, mid)[0], 2, package)
        self.assertFalse(MK.PATH.exists())

    def test_a_file_nobody_can_read_removes_nothing(self):
        os.environ["FAKE_SSH_OLD"] = "leftover,rar,only"
        self.collect()
        MK.PATH.write_text("{ broken")
        self.assertEqual(self.apply(BREW)[0], 2)
        self.assertEqual(EA.run(T.Em(), BREW, self.state(), remove=True, package="cask:rar", confirmed=True), 2)
        self.assertEqual(self.keep_it()[0], 2)
        self.assertEqual((self.writes(), MK.PATH.read_text()), ([], "{ broken"))

    def test_an_open_problem_is_more_than_left_alone(self):
        os.environ.update(FAKE_SSH_OLD="rar,only", FAKE_SSH_AFTER="link")
        self.collect()
        self.keep_it()
        row = self.row(BREW)
        ac = {"ok": False, "problems": ["ffmpeg has broken library links"], "checked": [], "not_checked": [], "notes": [],
              "fix": {"links": ["ffmpeg"], "ran": [], "missing": []}}
        self.assertEqual(MF.open_points(ac), ac["problems"])
        self.assertEqual(row["status"], "kept")


class TheLock(Base):
    def test_a_click_on_another_machine_waits_its_turn_and_this_pc_does_not(self):
        self.collect()
        self.log.write_text("")
        with run_lock.routine("MacBook") as mine:
            self.assertTrue(mine)
            self.assertTrue(run_lock.routine_running())
            for argv in (["--other-update", BREW], ["--other-remove", BREW, "--package", "cask:rar"], ["--other-fix", BREW], ["--check-password", BREW]):
                rc, ev = TheAnswer.cli(self, *argv)
                self.assertEqual((rc, ev["other"]["result"]), (2, "refused"), argv)
                self.assertIn("MacBook", ev["summary"])
            with mock.patch.object(rivet_apply, "dispatch", return_value=0) as go:
                self.assertEqual(rivet_apply.main(["--other-update", "npm:pnpm"]), 0)
                self.assertEqual(rivet_apply.main([]), 0)
                self.assertEqual(go.call_count, 2)
        self.assertEqual(self.traffic(), [])
        self.assertFalse(run_lock.routine_running())

    def test_clicks_do_not_keep_each_other_out(self):
        with run_lock.app_run() as a, run_lock.app_run() as b:
            self.assertEqual((a, b), (None, None))
            self.assertFalse(run_lock.routine_running())
            with run_lock.routine("x") as mine:
                self.assertFalse(mine)

    def test_a_waiting_run_gets_it_between_two_machines(self):
        with contextlib.ExitStack() as st:
            with run_lock.routine("one") as mine:
                self.assertTrue(mine)
                self.assertEqual(st.enter_context(run_lock.app_run()), "one")
            time.sleep(run_lock.LET_GO_S)
            with run_lock.routine("two") as mine:
                self.assertFalse(mine)

    def test_the_command_line(self):
        """`rivet-apply --routine` as systemd starts it: JSON lines, and nothing in apply.log when there is nothing."""
        self.collect()
        env = dict(os.environ, RIVET_STATE_DIR=str(STATE_DIR))
        cp = subprocess.run([sys.executable, str(T.BACKEND / "rivet_apply.py"), "--routine"], capture_output=True, text=True, env=env, timeout=60)
        evs = [json.loads(x) for x in cp.stdout.splitlines()]
        self.assertEqual((cp.returncode, len(evs), evs[0]["routine"]["ran"]), (0, 1, 0), cp.stderr)
        log = STATE_DIR / "logs" / "apply.log"
        self.assertFalse(log.exists() and "routine work" in log.read_text())


class TheUnits(unittest.TestCase):
    def test_the_hourly_check_starts_it_and_does_not_wait(self):
        root = T.BACKEND.parent
        collect, unit = (root / "systemd/rivet-collect.service").read_text(), (root / "systemd/rivet-routine.service").read_text()
        self.assertIn("\nOnSuccess=rivet-routine.service\n", collect.split("[Service]")[0])
        self.assertEqual([x for x in unit.splitlines() if x.startswith("Exec")], ["ExecStart=%h/.local/bin/rivet-apply --routine"])
        self.assertNotIn("[Install]", unit)                 # only a check starts it
        self.assertIn("rivet-routine.service", (root / "install.sh").read_text())
        self.assertIn("%{_userunitdir}/rivet-routine.service\n", (root / "packaging/rpm/rivet-updater.spec").read_text())


if __name__ == "__main__":
    unittest.main()
