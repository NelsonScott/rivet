#!/usr/bin/env python3
"""Tailscale on a Mac (backend/machines_tailscale.py, 2026-12-27 f): no row while it updates itself,
a yellow one after 14 days, and the one button that turns its automatic updates on. Everything goes
through fixtures/fake_ssh.py; no ssh runs and no setting on any machine is touched.

    python3 backend/tests/test_machines_tailscale.py
"""
import datetime as dt
import json
import os
import re
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_machines_apply as T  # noqa: E402  (sets the scratch state and config dirs first)

import elsewhere as E  # noqa: E402
import machines as M  # noqa: E402
import machines_apply as MA  # noqa: E402
import machines_tailscale as MT  # noqa: E402

TS, BREW = T.TS, T.BREW
DAY = 86400


def whole(row: dict) -> str:
    """Everything the collector says about a row: the long text (2026-12-27 r: `reason` is the short sentence)."""
    return row.get("detail") or row["reason"]


class Base(T.Base):
    def rows(self, prev=None, **laptop) -> dict:
        """One check by the real collector; the machine list and the counts are kept on self."""
        self.config(**laptop)
        ctx = T.Ctx(deadline=time.monotonic() + 30, env=dict(os.environ), prev=prev)
        self.ew = E.collect(prev, registry=[("machine", "Other machines", lambda _c: M.collect(ctx, self.cfg), 45, 0)])
        T.STATE_PATH.write_text(json.dumps({"schema": 1, "status": "ok", "elsewhere": self.ew}))
        self.log.write_text("")
        return {i["id"]: i for i in self.ew["items"]}

    def age(self, days: float, **facts):
        doc = json.loads(MT.PATH.read_text())
        doc["laptop"].update(since=(dt.datetime.now().astimezone() - dt.timedelta(days=days)).isoformat(), **facts)
        MT.PATH.write_text(json.dumps(doc))

    def memory(self) -> dict:
        return json.loads(MT.PATH.read_text()) if MT.PATH.exists() else {}


class ItUpdatesItself(Base):
    def setUp(self):
        super().setUp()
        os.environ["FAKE_SSH_TS_AUTO"] = "1"

    def test_no_row_and_counted_nowhere(self):
        for apply in (True, False):
            rows = self.rows(apply=apply)
            self.assertNotIn(TS, rows)
            mac = next(m for m in self.ew["machines"] if m["id"] == "laptop")
            self.assertEqual((mac["status"], mac["error"], mac["rows"]), ("ok", None, 3))
            self.assertEqual(self.ew["counts"], {"stale": 4, "failed": 0, "cant_check": 0})     # 3 there, apt on the NAS
            self.assertEqual(self.ew["sources"][0]["stale"], 4)
        self.assertEqual(set(self.memory()), {"laptop"})
        self.assertEqual(self.memory()["laptop"]["installed"], "1.90.2")

    def test_the_clock_survives_checks_and_ends_after_14_days(self):
        self.rows()
        since = self.memory()["laptop"]["since"]
        self.rows()
        self.assertEqual(self.memory()["laptop"]["since"], since)
        self.age(13.9)
        self.assertNotIn(TS, self.rows())
        self.age(15.1)
        t = self.rows()[TS]
        self.assertEqual((t["risk"], t["behind_days"], t["action"], t["manual"]), ("yellow", 15, None, "Needs you at MacBook"))
        self.assertEqual(whole(t), "MacBook is set to update Tailscale by itself and has not for 15 days. "
                                      "Its menu there has the update.")
        self.assertNotIn("can_update", t)
        self.assertEqual(self.ew["counts"]["stale"], 5)
        self.refused(TS, "it updates from its own menu at MacBook")

    def test_a_newer_version_does_not_restart_the_clock(self):
        self.rows()
        self.age(20)
        keep = dict(T.FEED)
        try:
            T.FEED["MacZipsVersion"] = "1.92.0"
            self.assertEqual(self.rows()[TS]["behind_days"], 20)
        finally:
            T.FEED.update(keep)

    def test_being_current_clears_it_and_so_does_an_update_that_went_in(self):
        self.rows()
        self.age(20)
        os.environ["FAKE_SSH_TS"] = "current"
        self.assertNotIn(TS, self.rows())
        self.assertEqual(self.memory(), {})
        os.environ["FAKE_SSH_TS"] = ""
        self.assertNotIn(TS, self.rows())                   # behind again: a new 14 days
        self.age(20, installed="1.88.0")                    # it did install 1.90.2 since: the updater works
        self.assertNotIn(TS, self.rows())
        self.assertEqual(self.memory()["laptop"]["installed"], "1.90.2")

    def test_a_broken_memory_means_since_now(self):
        future = (dt.datetime.now().astimezone() + dt.timedelta(days=9)).isoformat()
        for bad in ("{nope", "[]", "null", '{"laptop": 7}', '{"laptop": {}}', '{"laptop": {"since": 5, "installed": "1.90.2"}}',
                    '{"laptop": {"since": "soon", "installed": "1.90.2"}}',
                    json.dumps({"laptop": {"since": future, "installed": "1.90.2"}})):
            MT.PATH.write_text(bad)
            self.assertNotIn(TS, self.rows(), bad)
            age = time.time() - dt.datetime.fromisoformat(self.memory()["laptop"]["since"]).timestamp()
            self.assertTrue(0 <= age < 60, bad)

    def test_the_feed_being_down_keeps_the_clock(self):
        self.rows()
        before = self.memory()
        real = T.Ctx.http_json
        try:
            T.Ctx.http_json = lambda *_a, **_k: (_ for _ in ()).throw(OSError("no route"))
            self.assertEqual(self.rows()[TS]["status"], "failed")
        finally:
            T.Ctx.http_json = real
        self.assertEqual(self.memory(), before)

    def test_a_mac_that_is_asleep(self):
        self.rows()
        self.age(15.1)
        self.rows()
        os.environ["FAKE_SSH_DOWN"] = "laptop"
        kept = self.rows(prev=self.ew)[TS]                  # overdue then: still worth saying
        self.assertTrue(kept["as_of"])
        self.assertIsNone(kept["action"])
        prev = json.loads(json.dumps(self.ew))              # a row written before 2026-12-27 f
        next(i for i in prev["items"] if i["id"] == TS).pop("behind_days")
        self.assertNotIn(TS, self.rows(prev=prev))

    def test_two_macs_do_not_lose_each_others_clock(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=8) as ex:
            list(ex.map(lambda n: MT.behind_days(f"m{n}", "1.0", time.time()), range(24)))
        self.assertEqual(len(self.memory()), 24)


class AppStore(Base):
    def test_no_row_whatever_the_setting_says(self):
        os.environ["FAKE_SSH_TS"] = "mas"
        for auto in ("", "1"):
            os.environ["FAKE_SSH_TS_AUTO"] = auto
            self.assertNotIn(TS, self.rows())


class TurnItOn(Base):
    def test_apply_off_is_the_row_as_before(self):
        t = self.rows(apply=False)[TS]
        self.assertEqual((t["action"], t["manual"], t["risk"], t["self_installs"]), (None, "Needs you at MacBook", "green", False))
        self.assertIn("The Mac app has no update command. At MacBook:", whole(t))
        for k in ("button", "does", "can_update"):
            self.assertNotIn(k, t)
        self.refused(TS, "switched off for MacBook")
        self.assertEqual(self.memory(), {})                 # nothing to wait for

    def test_one_button_one_command(self):
        t = self.rows()[TS]
        self.assertEqual((t["action"], t["button"], t["confirm"], t["manual"], t["command"]),
                         ("turn_on", "Turn on", False, None, None))
        self.assertEqual(t["does"], ["defaults write io.tailscale.ipn.macsys SUAutomaticallyUpdate -bool true"])
        self.assertIn(t["does"][0] + " 2>&1", MT.AUTO_ON_SCRIPT)
        self.assertEqual(MT.AUTO_ON_SCRIPT.count("defaults write"), 1)

    def test_it_is_on_the_row_goes_and_rule_one_applies(self):
        self.rows()
        MT.PATH.write_text(json.dumps({"laptop": {"since": "2026-01-01T00:00:00+00:00", "installed": "1.90.2"}}))
        rc, em = self.apply(TS, confirmed=False)            # one click: nothing to confirm
        self.assertEqual((rc, em.final["summary"]), (0, "Tailscale now updates itself on MacBook."))
        self.assertEqual(em.final["other"], {"id": TS, "result": "turned_on", "item": None, "removed": True})
        self.assertEqual(self.writes(), ["APPLY tailscale-auto"])
        self.assertEqual(len([ln for ln in self.traffic() if not ln.startswith("APPLY")]), 1)      # one ssh session
        doc = self.state()["elsewhere"]
        self.assertNotIn(TS, [i["id"] for i in doc["items"]])
        self.assertEqual(doc["counts"]["stale"], 4)
        self.assertNotIn(TS, self.rows())                   # the next check: its 14 days start now
        self.assertEqual(set(self.memory()), {"laptop"})
        self.age(15)
        self.assertEqual(self.rows()[TS]["risk"], "yellow")

    def fails(self, pattern):
        rc, em = self.apply(TS)
        self.assertEqual((rc, em.final["other"]["result"]), (1, "failed"))
        self.assertRegex(em.final["summary"], pattern)
        row = self.row(TS)
        self.assertEqual((row["action"], row["last_run"]["result"]), ("turn_on", "failed"))        # it can be tried again
        return em

    def test_the_read_back_says_no(self):
        self.rows()
        os.environ["FAKE_SSH_TS"] = "nostick"
        self.fails(r"the setting did not stick: MacBook still says Tailscale does not update itself\.$")
        os.environ["FAKE_SSH_TS"] = "denied"
        self.fails(r"did not stick: .* \(Could not write domain io\.tailscale\.ipn\.macsys; exiting\)\.$")

    def test_the_link_drops_before_and_after_the_write(self):
        self.rows()
        os.environ["FAKE_SSH_DOWN"] = "laptop"
        self.fails(r"could not reach MacBook over ssh .*; nothing was changed")
        self.assertEqual(self.writes(), [])
        os.environ.pop("FAKE_SSH_DOWN")
        os.environ["FAKE_SSH_TS"] = "cut"
        em = self.fails(r"was lost before Rivet could read the setting back")
        self.assertNotIn("nothing was changed", em.final["summary"])

    def test_refused_for_anything_but_that_row_on_a_mac_with_apply_on(self):
        self.rows()
        self.config(apply=False)
        self.refused(TS, "switched off for MacBook")
        self.config(kind="debian")
        self.refused(TS, "is a debian machine")
        self.config(host="other", id="laptop")
        self.refused(TS, "Check again first")
        self.config()
        for facts, words in (({"action": "update"}, "no Update button"), ({"action": None}, "no Update button"),
                             ({"as_of": "2026-12-27T10:00:00+00:00"}, "did not answer"), ({"as_of": None, "status": "failed"}, "nothing to update")):
            self.tamper(TS, **facts)
            self.refused(TS, words)
        self.config(hold_when_unwell=True)
        self.tamper(TS, action="turn_on", status="ok")
        (T.STATE_DIR / "health.json").write_text(json.dumps({"checks": [{"id": "x"}]}))
        self.refused(TS, "Not now: this PC reported a problem")
        # no other row can get the action
        rows = [r for r in self.ew["items"] if r["id"] != TS]
        self.assertFalse([r["id"] for r in rows if r["action"] == "turn_on"])

    def test_a_debian_box_is_never_offered_it(self):
        row = dict(self.rows()[TS], machine="nas")
        MA.offer([row], {"apply": True, "kind": "debian"})
        self.assertNotIn("can_update", row)

    def test_asleep_afterwards_the_row_has_no_button(self):
        self.rows()
        os.environ["FAKE_SSH_DOWN"] = "laptop"
        t = self.rows(prev=self.ew)[TS]
        self.assertEqual((t["action"], t["manual"]), (None, "Needs you at MacBook"))
        self.assertNotIn("button", t)

    def test_the_script_escalates_nothing(self):
        self.assertNotRegex(MT.AUTO_ON_SCRIPT, r"sudo|\$[@1-9]|launchctl|kill|'")
        self.assertEqual(re.findall(r"defaults (\w+) (\S+) (\S+)", MT.AUTO_ON_SCRIPT),
                         [(w, "io.tailscale.ipn.macsys", "SUAutomaticallyUpdate") for w in ("write", "read")])


if __name__ == "__main__":
    unittest.main(verbosity=2)
