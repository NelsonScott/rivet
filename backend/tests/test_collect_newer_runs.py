#!/usr/bin/env python3
"""A check must not write an older row over the one a run just finished.

    python3 backend/tests/test_collect_newer_runs.py

2026-12-30 (review of the side-by-side runs): the hourly check wrote the whole state.json without the lock
and without a look at what was there. A check that was under way when an update started read the tool
"still behind", the update finished and patched its row to "updated", and then the check's list landed on
top of it: the row looked open again until the next check, up to an hour. Nothing runs here but the two
functions and the real patch a run makes (elsewhere_apply.patch_state).
"""
import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
SCRATCH = Path(tempfile.mkdtemp(prefix="rivet-newer-test-"))
os.environ.setdefault("RIVET_STATE_DIR", str(SCRATCH / "state"))
os.environ.setdefault("RIVET_CONFIG_DIR", str(SCRATCH / "config"))

import elsewhere_apply as EA  # noqa: E402
import rivet_collect as RC  # noqa: E402


def iso(ago_s: float = 0.0) -> str:
    return (dt.datetime.now().astimezone() - dt.timedelta(seconds=ago_s)).replace(microsecond=0).isoformat()


def row(rid="uv:ruff", **more) -> dict:
    return dict({"id": rid, "source": "uv", "name": rid.split(":")[1], "status": "ok", "installed": "0.13.0",
                 "latest": "0.14.1", "action": "update"}, **more)


def doc(*rows, status="ok") -> dict:
    rows = list(rows)
    return {"schema": 1, "status": status, "error": None, "checked_at": iso(3600), "generated_at": iso(3600),
            "groups": [], "summary": {"total": 0, "total_bytes": 0},
            "elsewhere": {"items": rows, "sources": [{"id": "uv", "status": "ok", "stale": len(rows)},
                                                     {"id": "npm", "status": "ok", "stale": 7}],
                          "counts": {"stale": len(rows), "failed": 0, "cant_check": 0}}}


class Base(unittest.TestCase):
    def setUp(self):
        RC.STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        RC.STATE_PATH.write_text(json.dumps(doc(row(), row("uv:black"))))

    def the_run_finishes(self, rid="uv:ruff"):
        """What rivet-apply does when its update is in: the row, read back, patched under the lock."""
        EA.patch_state(EA.updated_row(row(rid), "0.14.1", result="updated", note=None))

    def disk(self) -> dict:
        return json.loads(RC.STATE_PATH.read_text())

    def rows(self) -> dict:
        return {i["id"]: i for i in self.disk()["elsewhere"]["items"]}


class TheList(Base):
    def test_a_row_updated_while_the_check_ran_keeps_the_runs_result(self):
        began = iso(60)                              # the check began a minute ago and read ruff as behind
        self.the_run_finishes()
        RC.write_list(doc(row(), row("uv:black")), began=began, late=False)
        rows, ew = self.rows(), self.disk()["elsewhere"]
        self.assertEqual((rows["uv:ruff"]["status"], rows["uv:ruff"]["installed"]), ("updated", "0.14.1"))
        self.assertEqual(rows["uv:ruff"]["last_run"]["result"], "updated")
        self.assertEqual(rows["uv:black"]["status"], "ok")                    # nobody touched it: the check's row
        self.assertEqual(ew["counts"], {"stale": 1, "failed": 0, "cant_check": 0})
        self.assertEqual({s["id"]: s["stale"] for s in ew["sources"]}, {"uv": 1, "npm": 7})

    def test_a_run_that_ended_before_the_check_began_gives_way(self):
        self.the_run_finishes()
        later = (dt.datetime.now().astimezone() + dt.timedelta(seconds=5)).replace(microsecond=0).isoformat()
        RC.write_list(doc(row(installed="0.14.1", latest="0.15.0")), began=later, late=False)
        self.assertEqual((self.rows()["uv:ruff"]["status"], self.rows()["uv:ruff"]["latest"]), ("ok", "0.15.0"))

    def test_a_row_the_check_no_longer_has_stays_gone(self):
        began = iso(60)
        self.the_run_finishes()
        RC.write_list(doc(row("uv:black")), began=began, late=False)          # read after the run: ruff is current
        self.assertEqual(set(self.rows()), {"uv:black"})

    def test_while_other_software_is_still_being_read_the_part_on_disk_stays(self):
        stale = doc(row(), row("uv:black"))          # the copy from when the check began
        self.the_run_finishes()
        RC.write_list(stale, began=iso(60), late=True)
        self.assertEqual(self.rows()["uv:ruff"]["status"], "updated")
        self.assertEqual(self.disk()["elsewhere"]["counts"]["stale"], 1)

    def test_nothing_on_disk_is_no_reason_to_fail(self):
        RC.STATE_PATH.write_text("{ not json")
        RC.write_list(doc(row()), began=iso(60), late=False)
        self.assertEqual(self.rows()["uv:ruff"]["status"], "ok")
        RC.STATE_PATH.write_text("[]")
        RC.write_list(doc(row()), began=iso(60), late=True)
        self.assertEqual(self.rows()["uv:ruff"]["status"], "ok")


class TheStub(Base):
    def test_the_checking_stub_carries_what_is_on_disk_now(self):
        prev = self.disk()                           # read when the check started
        self.the_run_finishes()                      # ... and a run ends before the stub is written
        RC.write_checking(prev, host={"os": "Fedora"})
        self.assertEqual((self.disk()["status"], self.rows()["uv:ruff"]["status"]), ("checking", "updated"))

    def test_without_a_readable_file_it_carries_the_copy_it_was_given(self):
        prev = self.disk()
        RC.STATE_PATH.unlink()
        RC.write_checking(prev, host={"os": "Fedora"})
        self.assertEqual((self.disk()["status"], set(self.rows())), ("checking", {"uv:ruff", "uv:black"}))


class TheRule(unittest.TestCase):
    def test_only_a_stamp_after_the_start_counts(self):
        ours = doc(row(), row("uv:black"))["elsewhere"]
        there = doc(row(status="updated", last_run={"at": iso(10), "result": "updated"}),
                    row("uv:black", status="updated", last_run={"at": iso(500), "result": "updated"}))["elsewhere"]
        self.assertEqual(RC.keep_newer_runs(ours, there, iso(60)), 1)
        self.assertEqual([i["status"] for i in ours["items"]], ["updated", "ok"])

    def test_odd_input_changes_nothing(self):
        ours = doc(row())["elsewhere"]
        for there in (None, [], {"items": None}, {"items": ["x", {"id": "uv:ruff"}]},
                      {"items": [row(status="updated", last_run={"at": "yesterday"})]},
                      {"items": [row(status="updated", last_run=None)]}):
            self.assertEqual(RC.keep_newer_runs(ours, there, iso(60)), 0, there)
        self.assertEqual(RC.keep_newer_runs(None, doc(row())["elsewhere"], iso(60)), 0)
        self.assertEqual(ours["items"][0]["status"], "ok")
        self.assertEqual(RC.keep_newer_runs(ours, doc(row(last_run={"at": iso(1)}))["elsewhere"], "not a time"), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
