#!/usr/bin/env python3
"""Local actions (backend/local_actions.py, 2026-12-29): your own script behind a row Rivet cannot
update. The script is fixtures/local-action.sh in a scratch folder; the "device" is a file next to it,
read by a stand-in for the Home Assistant collector. Nothing outside the scratch folder is touched.

    python3 backend/tests/test_local_actions.py
"""
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
SCRATCH = Path(tempfile.mkdtemp(prefix="rivet-local-test-"))
os.environ["RIVET_STATE_DIR"] = str(SCRATCH / "state")
os.environ["RIVET_CONFIG_DIR"] = str(SCRATCH / "config")
(SCRATCH / "state").mkdir()

import common  # noqa: E402
import elsewhere as E  # noqa: E402
import elsewhere_apply as EA  # noqa: E402
import local_actions as LA  # noqa: E402
import other_fix  # noqa: E402
import rivet_apply  # noqa: E402

ENTITY = "update.desk_lamp_firmware"
ROW = "ha:" + ENTITY
BEFORE = "Plug the lamp in and leave it on for about 5 minutes."


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=SCRATCH))
        self.script = self.dir / "lamp.sh"
        shutil.copy(BACKEND / "fixtures" / "local-action.sh", self.script)
        self.script.chmod(0o755)
        self.state = self.dir / "state.json"
        self.put("world", "1.0.8")
        self.check_status = "ok"
        self.extra = []
        for p in (mock.patch.object(LA, "PATH", self.dir / "local-actions.json"),
                  mock.patch.object(EA, "STATE_PATH", self.state),
                  mock.patch.object(common, "GROUP_GRACE_S", 3.0),
                  mock.patch.object(E, "REGISTRY", [("ha", "Home Assistant", self.collect_ha, 5, 0)])):
            p.start()
            self.addCleanup(p.stop)

    def put(self, name, text):
        (self.dir / name).write_text(text)

    def get(self, name):
        p = self.dir / name
        return p.read_text() if p.exists() else None

    def config(self, *entries, **over):
        LA.PATH.write_text(json.dumps(list(entries) or [dict({
            "match": {"entity_id": ENTITY}, "label": "Update with my script", "script": str(self.script)}, **over)]))

    # the collector: what fixtures/local-action.sh left in "world"
    def collect_ha(self, _ctx):
        if self.check_status != "ok":
            return E.result("failed", error="Could not reach Home Assistant (connection refused).")
        v = self.get("world")
        items = [] if v == "1.0.10" else [self.lamp(v)]
        return E.result(items=items + [dict(i) for i in self.extra])

    @staticmethod
    def lamp(v="1.0.8", **over):
        return E.row("ha", "Desk Lamp Firmware", v, "1.0.10", key=ENTITY, link="http://ha.example/config/updates",
                     **dict({"kind": "firmware", "entity_id": ENTITY, "installable": False}, **over))

    def check(self) -> dict:
        ew = E.collect(registry=E.REGISTRY)
        self.state.write_text(json.dumps({"schema": 1, "status": "ok", "elsewhere": ew}))
        return {i["id"]: i for i in ew["items"]}

    def apply(self, rid=ROW, confirmed=False, **row):
        doc = json.loads(self.state.read_text())
        for i in doc["elsewhere"]["items"]:
            if i["id"] == rid:
                i.update(row)
        self.state.write_text(json.dumps(doc))
        out = io.StringIO()
        em = rivet_apply.Emitter(out)
        self.addCleanup(em.logfh.close)
        self.rc = EA.run(em, rid, doc, confirmed=confirmed)
        self.events = [json.loads(ln) for ln in out.getvalue().splitlines()]
        return self.events[-1]

    def on_disk(self):
        return next((i for i in json.loads(self.state.read_text())["elsewhere"]["items"] if i["id"] == ROW), None)


class TheRow(Base):
    def test_no_file_no_local_action(self):
        r = self.check()[ROW]
        self.assertEqual(r["action"], "open")
        self.assertNotIn("local", r)

    def test_a_matching_row_gets_the_button(self):
        self.config(before=BEFORE, minutes=5, says="Only the vendor's tool can.")
        r = self.check()[ROW]
        self.assertEqual((r["action"], r["button"], r["confirm"]), ("local", "Update with my script", False))
        self.assertEqual({k: r["local"][k] for k in ("before", "minutes", "says")},
                         {"before": BEFORE, "minutes": 5, "says": "Only the vendor's tool can."})

    def test_the_ways_to_match(self):
        for m, hit in ((ROW, True), ({"id": ROW}, True), ({"entity_id": ENTITY}, True),
                       ({"source": "ha", "name": "Desk Lamp Firmware"}, True),
                       ({"entity_id": ENTITY, "source": "npm"}, False), ({"name": "Desk Lamp Firmware"}, False),
                       ({"source": "ha"}, False), ({}, False), ({"entity": ENTITY}, False), (ENTITY, False), (7, False)):
            self.config(match=m)
            self.assertEqual(self.check()[ROW]["action"], "local" if hit else "open", m)

    def test_never_over_a_row_rivet_can_run(self):
        addon = self.lamp(kind="addon", installable=True)
        self.extra = [dict(addon, id="ha:update.addon", entity_id="update.addon"),
                      dict(E.row("npm", "pnpm", "9.1.0", "9.2.0", command="npm i -g pnpm"))]
        self.config({"match": "ha:update.addon", "script": str(self.script)}, {"match": "npm:pnpm", "script": str(self.script)})
        rows = self.check()
        self.assertEqual((rows["ha:update.addon"]["action"], rows["npm:pnpm"]["action"]), ("ha_install", "update"))

    def test_not_for_another_machine_or_a_container_with_data(self):
        self.assertFalse(LA.eligible({"status": "ok", "source": "machine", "action": "copy"}))
        self.assertFalse(LA.eligible({"status": "ok", "source": "podman", "action": None, "stateful": True}))
        self.assertFalse(LA.eligible({"status": "failed", "source": "ha", "action": "open"}))
        self.assertTrue(LA.eligible({"status": "ok", "source": "gnome-ext", "action": "open"}))

    def test_a_broken_file_is_no_local_actions(self):
        good = {"match": ROW, "script": str(self.script)}
        for text in ("", "{", "null", "7", '{"match": "x"}', json.dumps([1, None, [], {}, {"match": ROW}, {"script": "/x"}]),
                     json.dumps([dict(good, script=7)]), json.dumps([dict(good, before=["a"])]), "\xff"):
            LA.PATH.write_bytes(text.encode("latin-1"))
            self.assertEqual(self.check()[ROW]["action"], "open", text)
        LA.PATH.write_text(json.dumps([None, {"match": 3}, good]))      # one bad entry does not lose the others
        r = self.check()[ROW]
        self.assertEqual((r["action"], r["button"], r["local"]["minutes"]), ("local", "Update", 15))
        for m in (0, -1, True, "5", 1e9, None):
            self.config(minutes=m)
            self.assertEqual(self.check()[ROW]["local"]["minutes"], 15, m)

    def test_a_script_that_must_not_run_is_not_offered(self):
        self.config()
        self.script.chmod(0o775)
        self.assertEqual(self.check()[ROW]["action"], "open")
        self.script.unlink()
        self.assertEqual(self.check()[ROW]["action"], "open")

    def test_a_reused_row_loses_a_local_action_that_is_gone(self):
        self.config()
        r = self.check()[ROW]
        LA.PATH.unlink()
        E.decide_action(r)
        LA.offer([r])
        self.assertEqual((r["action"], "local" in r, "button" in r), ("open", False, False))


class TheRun(Base):
    def setUp(self):
        super().setUp()
        self.config()
        self.check()

    def test_done_and_the_row_is_gone(self):
        ev = self.apply()
        self.assertEqual((self.rc, ev["status"], ev["other"]["result"]), (0, "ok", "updated"))
        self.assertEqual(ev["summary"], "Desk Lamp Firmware is now 1.0.10.")
        self.assertEqual((self.on_disk()["status"], self.on_disk()["installed"], self.on_disk()["action"]), ("updated", "1.0.10", None))
        self.assertEqual(self.get("calls"), f"0|{ROW}|Desk Lamp Firmware|1.0.8|1.0.10\n")      # no arguments
        lines = [e for e in self.events if e["status"] == "progress"]
        self.assertIn("Installing 1.0.10 40%", [e["log"] for e in lines])                      # colours taken out
        self.assertIn(40, [e["pct"] for e in lines])

    def test_an_even_newer_version_since_is_still_updated(self):
        self.put("story", "behind")
        self.put("world", "1.0.11")                     # past the one that was asked for, and not the newest
        self.assertEqual(self.apply()["other"]["result"], "updated")

    def test_done_but_still_behind(self):
        self.put("story", "behind")
        ev = self.apply()
        self.assertEqual((self.rc, ev["status"], ev["other"]["result"]), (1, "fail", "failed"))
        self.assertEqual(ev["summary"], "The script finished, but Desk Lamp Firmware is still at 1.0.8.")
        self.assertEqual((self.on_disk()["action"], self.on_disk()["last_run"]["result"]), ("local", "failed"))

    def test_done_but_the_check_does_not_answer(self):
        self.check_status = "failed"
        ev = self.apply()
        self.assertEqual(ev["other"]["result"], "failed")
        self.assertEqual(ev["summary"], "The script finished, but Desk Lamp Firmware could not be checked: "
                                        "Could not reach Home Assistant (connection refused).")

    def test_75_is_needs_you_with_its_last_line(self):
        self.put("story", "needsyou")
        ev = self.apply()
        self.assertEqual((self.rc, ev["other"]["result"]), (1, "needs_you"))
        self.assertEqual(ev["summary"], "Desk Lamp Firmware: The lamp has no power. Plug it in, then try again.")
        self.assertEqual(self.on_disk()["last_run"]["note"], "The lamp has no power. Plug it in, then try again.")
        self.assertEqual((self.on_disk()["status"], self.on_disk()["action"]), ("ok", "local"))     # it can be tried again

    def test_anything_else_is_failed_with_the_last_lines(self):
        self.put("story", "fail")
        ev = self.apply()
        self.assertEqual((self.rc, ev["other"]["result"]), (1, "failed"))
        self.assertEqual(ev["summary"], "The script for Desk Lamp Firmware failed (exit 3: no answer from the lamp).")
        self.assertEqual(ev["cause"].splitlines()[-2:], ["step one", "no answer from the lamp"])
        self.assertIn("own script", other_fix.refusal(self.on_disk(), ROW))      # Claude is not sent after it

    def test_the_deadline_ends_the_whole_group(self):
        self.put("story", "hang")
        self.config(minutes=0.02)
        t0 = time.monotonic()
        ev = self.apply()
        self.assertLess(time.monotonic() - t0, 8)
        self.assertEqual(ev["other"]["result"], "failed")
        self.assertIn("did not finish in 0.02 minutes and was stopped", ev["summary"])
        self.assertEqual(self.get("cleaned"), "stopped\n")              # TERM first: it could put things back
        time.sleep(0.2)
        child = int(self.get("child"))
        alive = os.path.exists(f"/proc/{child}") and "\nState:\tZ" not in Path(f"/proc/{child}/status").read_text()
        self.assertFalse(alive, "the script's own child outlived it")

    def test_a_small_environment(self):
        self.put("story", "env")
        with mock.patch.dict(os.environ, {"HA_TOKEN": "s3cret", "SOME_KEY": "x", "LD_PRELOAD": ""}):
            self.apply()
        got = {ln.split("=", 1)[0] for ln in self.get("env").splitlines()}
        self.assertLessEqual(got - {"PWD", "SHLVL", "_", "OLDPWD"}, set(LA.KEEP_ENV) | {"RIVET_ROW_ID", "RIVET_ROW_NAME", "RIVET_FROM", "RIVET_TO"})


class Refusals(Base):
    def setUp(self):
        super().setUp()
        self.config()
        self.check()

    def refused(self, words, **kw):
        ev = self.apply(**kw)
        self.assertEqual((self.rc, ev["other"]["result"]), (2, "refused"), ev)
        self.assertIn(words, ev["summary"])
        self.assertIsNone(self.get("calls"), "the script ran")

    def test_the_script_is_gone(self):
        self.script.unlink()
        self.refused("is not there")

    def test_others_can_write_it(self):
        for mode in (0o775, 0o757):
            self.script.chmod(mode)
            self.refused("can be changed by others")

    def test_not_executable(self):
        self.script.chmod(0o644)
        self.refused("is not executable")

    def test_a_link_a_folder_and_someone_elses(self):
        link = self.dir / "link.sh"
        link.symlink_to(self.script)
        for p, why in ((link, "not a regular file"), (self.dir, "not a regular file"), ("/usr/bin/env", None)):
            self.config(script=str(p))
            self.refused(why or ("belongs to another user" if os.getuid() else "Not started"))

    def test_a_relative_path(self):
        self.config(script="lamp.sh")
        self.refused("is not an absolute path")
        self.config(script="~/lamp.sh")
        self.refused("is not an absolute path")

    def test_the_entry_is_gone(self):
        LA.PATH.unlink()
        self.refused("no local action")

    def test_a_row_rivet_can_run_whatever_state_json_says(self):
        self.refused("has no local action", kind="addon", installable=True)

    def test_the_path_in_state_json_is_never_used(self):
        evil = self.dir / "evil.sh"
        evil.write_text(f"#!/bin/sh\ntouch {self.dir}/evil-ran\n")
        evil.chmod(0o755)
        self.apply(local={"script": str(evil), "before": None, "minutes": 1}, command=str(evil))
        self.assertIsNone(self.get("evil-ran"))
        self.assertTrue(self.get("calls"))

    def test_before_needs_the_answer(self):
        self.config(before=BEFORE)                      # also when state.json does not know the question yet
        self.refused(BEFORE)
        self.assertEqual(self.apply(confirmed=True)["other"]["result"], "updated")


if __name__ == "__main__":
    unittest.main(verbosity=2)
