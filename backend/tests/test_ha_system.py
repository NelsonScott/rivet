#!/usr/bin/env python3
"""Home Assistant OS, the supervisor and device firmware, installed from their row (2026-12-29, CONTRACT.md).

Home Assistant is backend/fixtures/fake_ha.py on 127.0.0.1, which really closes its port while the
"VM" reboots. Nothing real is asked.
"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "fixtures"))
os.environ.setdefault("RIVET_STATE_DIR", tempfile.mkdtemp(prefix="rivet-hasystem-"))
os.environ.setdefault("RIVET_CONFIG_DIR", tempfile.mkdtemp(prefix="rivet-hasystem-cfg-"))

import elsewhere as E  # noqa: E402
import elsewhere_apply as EA  # noqa: E402
import fake_ha  # noqa: E402
import ha_after  # noqa: E402
import ha_system as S  # noqa: E402
import other_fix  # noqa: E402

CHECK, INSTALL = "/api/config/core/check_config", "/api/services/update/install"


class Em:
    def __init__(self):
        self.events = []

    def emit(self, step, status, pct=None, msg="", log=None, **extra):
        self.events.append(dict(step=step, status=status, pct=pct, msg=msg, log=log, **extra))

    def done(self, status, *a, **kw):
        self.events.append(dict(step="done", status=status, **kw))

    @property
    def last(self):
        return self.events[-1]

    def msgs(self):
        return [e.get("msg") or "" for e in self.events]


class Base(unittest.TestCase):
    def fake(self, kind, story="ok", **kw):
        """A fake Home Assistant and the row the REAL collector makes from it, already in state.json."""
        self.srv = fake_ha.FakeHA(story, kind=kind, down_s=kw.pop("down_s", 0.3), **kw).start()
        self.addCleanup(self.srv.stop)
        self.ctx = E.Ctx(env=self.srv.env())
        (self.it,) = E.collect_ha(self.ctx)["items"]
        E.decide_action(self.it)
        self.doc = {"schema": 1, "groups": [], "elsewhere": {"counts": {}, "sources": [{"id": "ha", "stale": 1}],
                                                             "items": [self.it]}}
        EA.STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        EA.STATE_PATH.write_text(json.dumps(self.doc))
        return self.it

    def patch(self, mod, **kw):
        for k, v in kw.items():
            self.addCleanup(setattr, mod, k, getattr(mod, k))
            setattr(mod, k, v)

    def setUp(self):
        self.patch(EA, HA_POLL_S=0.05)
        self.patch(S, TIMEOUT_S=dict.fromkeys(E.HA_SYSTEM, 5), BACK_OLD_S=0.3)
        self.patch(ha_after, SETTLE_S=0.4, SETTLE_POLL_S=0.05)

    def install(self, limit=None):
        if limit:
            self.patch(S, TIMEOUT_S=dict.fromkeys(E.HA_SYSTEM, limit))
        em = Em()
        return S.run(em, self.it, ctx=self.ctx), em

    def row(self):
        return json.loads(EA.STATE_PATH.read_text())["elsewhere"]["items"][0]

    def posts(self):
        return [r[1] for r in self.srv.calls("POST") if r[1] != "/api/template"]


class TheRow(Base):
    def test_what_home_assistant_can_install_gets_the_button_and_never_asks(self):
        for kind, risk in (("os", "yellow"), ("supervisor", "yellow"), ("firmware", None)):
            it = self.fake(kind)
            self.assertEqual((it["kind"], it["action"], it["confirm"], it.get("risk")), (kind, "ha_install", False, risk))
            self.assertTrue(it["reason"].startswith("Installing re"), it["reason"])
            self.assertEqual(it["ha_link"], self.srv.url + "/config/updates")
        self.assertIn("about 5 minutes without your automations", E.HA_SYSTEM_FACTS["os"]["reason"])

    def test_a_major_version_does_not_ask_either(self):
        it = self.fake("os", target="19.0")
        self.assertEqual((it["severity"], it["confirm"], it["risk"]), ("major", False, "yellow"))

    def test_without_the_install_feature_it_stays_open_and_is_refused(self):
        for kind in E.HA_SYSTEM:
            it = self.fake(kind, features=0)
            self.assertEqual((it["action"], it["installable"], it["link"]), ("open", False, self.srv.url + "/config/updates"))
            self.assertNotIn("reason", it)
            em = Em()
            self.assertEqual(EA.run(em, it["id"], self.doc), 2)
            self.assertEqual((em.last["other"]["result"], self.posts()), ("refused", []))


class TheOS(Base):
    def test_the_vm_reboots_and_comes_back_on_the_new_version(self):
        self.fake("os")
        rc, em = self.install()
        self.assertEqual((rc, em.last["status"], em.last["other"]["result"]), (0, "ok", "installed"), em.last)
        self.assertRegex(em.last["summary"], r"^Home Assistant Operating System is now 18\.4, and Home Assistant is running "
                                             r"again\. Checked after the restart: all 5 entities and \d+ integrations")
        self.assertEqual(self.posts(), [CHECK, INSTALL], "the configuration is checked before anything is installed")
        self.assertEqual(self.srv.calls("POST", INSTALL)[0][2],
                         {"entity_id": self.srv.eid, "version": "18.4", "backup": True})
        self.assertTrue(any("VM is rebooting, this is expected" in m for m in em.msgs()))
        self.assertEqual((self.row()["status"], self.row()["installed"], self.row()["action"]), ("updated", "18.4", None))
        self.assertFalse(EA.core_lock_path().exists(), "the lock goes with the run")

    def test_the_row_runs_through_other_update_without_confirmed(self):
        self.fake("os")
        for k, v in self.srv.env().items():
            self.addCleanup(lambda k=k, o=os.environ.get(k): os.environ.__setitem__(k, o) if o else os.environ.pop(k, None))
            os.environ[k] = v
        em = Em()
        self.assertEqual(EA.run(em, self.it["id"], self.doc), 0, em.last)
        self.assertEqual(self.row()["installed"], "18.4")

    def test_what_stopped_working_is_said(self):
        self.fake("os", "hurts")
        rc, em = self.install()
        self.assertEqual((rc, em.last["other"]["health"]["problems"]), (0, 3))
        self.assertIn("light.kitchen", self.row()["last_run"]["note"])

    def test_back_on_the_old_version_is_a_failure_that_says_so(self):
        self.fake("os", "rollback")
        rc, em = self.install()
        self.assertEqual((rc, em.last["other"]["result"]), (1, "failed"))
        self.assertIn("Home Assistant came back on HA OS 18.3, not 18.4: the update did not take", em.last["summary"])
        self.assertEqual((self.row()["status"], self.row()["action"]), ("ok", "ha_install"), "it can be tried again")
        self.assertEqual(other_fix.verbs_for(self.row()), ["state", "logs"], "Fix it never reboots the VM by itself")

    def test_never_back(self):
        self.fake("os", "never")
        t0 = time.monotonic()
        rc, em = self.install(limit=1)
        self.assertEqual(rc, 1)
        self.assertLess(time.monotonic() - t0, 10)
        self.assertIn("did not finish within 1 s: Home Assistant has not come back", em.last["summary"])
        self.assertTrue(em.last["other"]["unreachable"], "the rest of a batch is skipped")

    def test_nothing_happens(self):
        self.fake("os", "idle")
        rc, em = self.install(limit=1)
        self.assertEqual(rc, 1)
        self.assertIn("did not finish installing 18.4 within 1 s: it never went away, and still reports 18.3", em.last["summary"])

    def test_still_at_it_when_the_time_is_up(self):
        self.fake("os", "stuck")
        rc, em = self.install(limit=1)
        self.assertEqual(rc, 1)
        self.assertIn("it is still installing (40%), and may still finish", em.last["summary"])

    def test_a_broken_configuration_installs_nothing(self):
        self.fake("os", "invalid")
        rc, em = self.install()
        self.assertEqual((rc, self.posts()), (1, [CHECK]))
        self.assertIn("might not start again after the reboot", em.last["summary"])

    def test_no_backup_feature_sends_no_backup(self):
        self.fake("os", "nobackup")
        self.assertEqual(self.install()[0], 0)
        self.assertNotIn("backup", self.srv.calls("POST", INSTALL)[0][2])

    def test_already_there_and_not_reachable(self):
        self.fake("os")
        self.srv.version = "18.4"
        rc, em = self.install()
        self.assertEqual((rc, self.posts()), (0, []))
        self.assertIn("was already on 18.4", em.last["summary"])
        self.srv.stop()
        rc, em = self.install()
        self.assertEqual((rc, em.last["other"]["unreachable"]), (1, True))
        self.assertIn("nothing was installed", em.last["summary"])


class TheSmallOnes(Base):
    def test_the_supervisor_and_a_device_go_away_and_come_back(self):
        for kind, said in (("supervisor", "The Supervisor is restarting"), ("firmware", "The device is restarting")):
            it = self.fake(kind)
            rc, em = self.install()
            self.assertEqual((rc, self.posts()), (0, [INSTALL]), "no configuration check: Home Assistant stays up")
            self.assertEqual(self.srv.calls("POST", INSTALL)[0][2], {"entity_id": self.srv.eid}, "neither pin nor backup")
            self.assertTrue(any(said in m for m in em.msgs()), em.msgs())
            self.assertEqual(em.last["summary"], f"{it['name']} is now {it['latest']}.")
            self.assertEqual(self.row()["status"], "updated")

    def test_back_on_the_old_version(self):
        for kind in ("supervisor", "firmware"):
            it = self.fake(kind, "rollback")
            rc, em = self.install()
            self.assertEqual(rc, 1)
            self.assertIn(f"{it['name']} came back on {it['installed']}, not {it['latest']}", em.last["summary"])

    def test_it_never_reports_again(self):
        self.fake("supervisor", "never")
        rc, em = self.install(limit=1)
        self.assertEqual(rc, 1)
        self.assertIn("it went away and has not reported a version since", em.last["summary"])
        self.assertNotIn("unreachable", em.last["other"], "Home Assistant is there: other rows may go on")


class OneAtATime(Base):
    def test_the_lock_names_what_runs(self):
        self.fake("os")
        EA.core_lock_path().write_text(f"{os.getppid()} now Home Assistant Operating System\n")
        self.addCleanup(lambda: EA.core_lock_path().unlink(missing_ok=True))
        em = Em()
        self.assertEqual(EA.run(em, self.it["id"], self.doc), 2)
        self.assertIn("Home Assistant Operating System is being updated right now", em.last["summary"])
        with self.assertRaises(EA.Refused):
            self.install()
        self.assertEqual(self.posts(), [])


if __name__ == "__main__":
    unittest.main()
