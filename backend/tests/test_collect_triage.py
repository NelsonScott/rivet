#!/usr/bin/env python3
"""The list never waits for the model (2026-12-24).

    python3 backend/tests/test_collect_triage.py

With AI triage on, rivet-collect writes state.json as soon as the sources answered and writes it
again when the model answers. Runs the REAL collector on a fixture, with
fixtures/fake_triage_claude.py as `claude`: it holds its answer until the test lets it go, so each
test looks at state.json while the model is still thinking."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
FAKE = BACKEND / "fixtures" / "fake_triage_claude.py"


def item(name: str, to: str = "1.1-1.fc44") -> dict:
    return {"id": f"dnf:{name}", "source": "dnf", "name": name, "display_name": name, "from": "1.0-1.fc44",
            "to": to, "size_bytes": 1000, "ref": f"{name}-{to}.x86_64", "advisory": None,
            "notes_excerpt": "", "notes_url": None}


def wait_for(pred, what, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for {what}")


class ListFirst(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="rivet-list-first-")
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        (self.d / "cfg").mkdir()
        (self.d / "cfg" / "settings.json").write_text('{"ai_triage": true}')
        self.path = self.d / "state" / "state.json"
        self.fixture(item("alpha"), item("beta"))

    def fixture(self, *items):
        (self.d / "fixture.json").write_text(json.dumps({"dnf": list(items), "flatpak": [], "fwupd": []}))

    def start(self, mode="ok", timeout_s=None):
        for f in ("asked", "answer"):
            (self.d / f).unlink(missing_ok=True)
        code = ("import sys, triage, rivet_collect\n"
                + (f"triage.CLAUDE_TIMEOUT = {timeout_s}\n" if timeout_s else "")
                + "sys.exit(rivet_collect.main(sys.argv[1:]))")
        p = subprocess.Popen(
            [sys.executable, "-c", code, "--fixture", str(self.d / "fixture.json"), "--quiet"],
            cwd=BACKEND, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env=dict(os.environ, RIVET_STATE_DIR=str(self.d / "state"), RIVET_CONFIG_DIR=str(self.d / "cfg"),
                     RIVET_CLAUDE_BIN=str(FAKE), FAKE_TRIAGE_DIR=str(self.d), FAKE_TRIAGE_MODE=mode,
                     RIVET_NO_NOTIFY="1", RIVET_NO_ELSEWHERE="1", RIVET_NO_RELEASE="1"))
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.communicate()))
        return p

    def asked(self):
        wait_for((self.d / "asked").exists, "the model to be asked")

    def finish(self, p, rc=0):
        (self.d / "answer").touch()
        _out, err = p.communicate(timeout=30)
        self.assertEqual(p.returncode, rc, err)

    def state(self):
        return json.loads(self.path.read_text())

    def rows(self, doc=None):
        return {i["name"]: i for g in (doc or self.state())["groups"] for i in g["items"]}

    def assert_first_list(self, doc):
        self.assertEqual((doc["status"], doc["error"], doc["summary"]["total"]), ("ok", None, 2))
        for r in self.rows(doc).values():
            self.assertEqual((r["risk"], r["verdict"]), ("green", "Routine package update."))
            self.assertTrue(r["reasoning"])

    def test_the_list_is_out_before_the_model_answers_and_updated_after(self):
        p = self.start()
        self.asked()
        first = self.state()
        self.assertIsNone(p.poll(), "the collector is still waiting for the model")
        self.assert_first_list(first)
        self.finish(p)
        last = self.state()
        self.assertEqual((last["status"], last["checked_at"]), ("ok", first["checked_at"]))
        for name, r in self.rows(last).items():
            self.assertEqual((r["risk"], r["verdict"]), ("yellow", f"Model: {name}"))
            # nothing but the model's words and colour moved
            was = self.rows(first)[name]
            self.assertEqual({k for k in r if r[k] != was[k]}, {"risk", "verdict", "reasoning"})

    def test_a_row_the_model_already_rated_has_its_words_in_the_first_list(self):
        self.finish(self.start())
        self.fixture(item("alpha"), item("beta"), item("gamma"))
        p = self.start()
        self.asked()
        r = self.rows()
        self.assertEqual((r["alpha"]["verdict"], r["alpha"]["risk"]), ("Model: alpha", "yellow"))
        self.assertEqual((r["gamma"]["verdict"], r["gamma"]["risk"]), ("Routine package update.", "green"))
        self.finish(p)
        self.assertEqual(self.rows()["gamma"]["verdict"], "Model: gamma")

    def test_nothing_new_asks_nobody(self):
        self.finish(self.start())
        self.finish(self.start())
        self.assertFalse((self.d / "asked").exists())
        self.assertEqual(self.rows()["alpha"]["verdict"], "Model: alpha")

    def test_a_model_that_fails_leaves_the_first_list(self):
        for mode in ("crash", "garbage", "list", "hang"):
            with self.subTest(mode):
                self.finish(self.start(mode, timeout_s=1))
                self.assertTrue((self.d / "asked").exists(), "the model was asked")
                self.assert_first_list(self.state())
                self.assertFalse((self.d / "state" / "triage-cache.json").exists()
                                 and json.loads((self.d / "state" / "triage-cache.json").read_text()),
                                 "a failure is not cached: the next check asks again")

    def test_killed_while_the_model_thinks_keeps_the_list_and_takes_the_model_down(self):
        p = self.start("hang")
        self.asked()
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=20)
        self.assertEqual(p.returncode, 143)
        self.assert_first_list(self.state())
        self.assertEqual([f.name for f in self.path.parent.iterdir() if f.name.endswith(".tmp")], [])
        pid = int((self.d / "asked").read_text())

        def gone():
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            return False
        wait_for(gone, "claude to go down with the collector", 5)

    def test_what_changed_on_disk_meanwhile_survives(self):
        p = self.start()
        self.asked()
        doc = self.state()
        doc["steam_checked_at"] = "now"                       # steam_check.py corrected a row
        self.rows(doc)["alpha"]["blocked_by"] = "steam_running"
        self.rows(doc)["beta"]["to"] = "9.9"                  # not the version the model was asked about
        self.path.write_text(json.dumps(doc))
        self.finish(p)
        last = self.state()
        r = self.rows(last)
        self.assertEqual(last["steam_checked_at"], "now")
        self.assertEqual((r["alpha"]["blocked_by"], r["alpha"]["verdict"]), ("steam_running", "Model: alpha"))
        self.assertEqual(r["beta"]["verdict"], "Routine package update.")

    def test_a_newer_check_is_never_overwritten(self):
        for change in ({"status": "checking"}, {"checked_at": "2030-01-01T00:00:00-05:00"}):
            with self.subTest(change):
                (self.d / "state" / "triage-cache.json").unlink(missing_ok=True)
                p = self.start()
                self.asked()
                theirs = dict(self.state(), **change)
                self.path.write_text(json.dumps(theirs))
                self.finish(p)
                self.assertEqual(self.state(), theirs)


if __name__ == "__main__":
    unittest.main(verbosity=2)
