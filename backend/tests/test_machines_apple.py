#!/usr/bin/env python3
"""Apple's own updates on another Mac (backend/machines_apple.py, 2026-12-27 k).

Against fixtures/fake_ssh.py (the real rivet-apply, the password on its stdin) and, for the shell text,
against a stand-in `sudo` and `softwareupdate` first on PATH. Nothing here can reach a real Mac.

    python3 backend/tests/test_machines_apple.py
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(BACKEND), str(Path(__file__).resolve().parent)]
SCRATCH = Path(tempfile.mkdtemp(prefix="rivet-machines-apple-test-"))
os.environ["RIVET_STATE_DIR"] = str(SCRATCH / "state")
os.environ["RIVET_CONFIG_DIR"] = str(SCRATCH / "config")
(SCRATCH / "state").mkdir()

import test_machines_password as P  # noqa: E402 - its Base: the CLI with a password, the canary search
import elsewhere_apply as EA  # noqa: E402
import machines as M  # noqa: E402
import machines_apple as MAP  # noqa: E402
import machines_apply as MA  # noqa: E402
import machines_password as MP  # noqa: E402

T = P.T

CLT, MACOS = "machine:laptop:su-command-line-tools-for-xcode", T.MACOS
LABEL = "Command Line Tools for Xcode 27.3-27.3"
CANARY = P.CANARY


class Base(P.Base):
    KEYS = P.Base.KEYS + ("FAKE_SSH_SU",)

    def run_clt(self, story="ok", password=CANARY, *extra):
        os.environ["FAKE_SSH_SU"] = story
        self.collect()
        return self.rivet_apply("--other-update", CLT, *extra, password=password)


class TheRow(Base):
    def test_it_has_a_button_and_asks_for_the_password(self):
        row = self.collect()[CLT]
        self.assertEqual((row["action"], row["confirm"], row["manual"], row["command"], row["risk"]), ("update", False, None, None, "green"))
        self.assertEqual(row["password"], {"names": ["Command Line Tools for Xcode"], "only": True})
        self.assertEqual(row["does"], [f'softwareupdate --install "{LABEL}" --agree-to-license'])
        self.assertEqual((row["reason"], row["detail"]), ("No restart.", "No restart. Rivet asks for the password of MacBook."))   # r: the key on the button says it

    def test_with_apply_off_nothing_changes(self):
        row = self.collect(apply=False)[CLT]
        self.assertEqual((row["action"], row["manual"]), (None, "Needs you at MacBook"))
        self.assertNotIn("password", row)
        self.assertNotIn("does", row)
        self.assertIn("so it is done at the Mac", row.get("detail") or row["reason"])

    def test_kept_from_an_earlier_check_it_waits(self):
        self.collect()
        row = dict(self.row(CLT), checked_at=EA.now_iso())
        old = M.carried([row], {"id": "laptop", "label": "MacBook", "host": "laptop"}, time.time())[0]
        self.assertEqual((old["manual"], old.get("can_update"), old.get("password")), ("Waits for MacBook", None, None))

    def test_two_versions_are_two_rows(self):
        import test_machines as TM
        su = TM.SU_TWO + ("* Label: Command Line Tools for Xcode 26.6-26.6\n\tTitle: Command Line Tools for Xcode 26.6, "
                          "Version: 26.6, Size: 100KiB, Recommended: YES, \n")
        rows, _, _ = TM.one(TM.MAC, TM.mac_out(su=su))
        self.assertEqual(rows["su-command-line-tools-for-xcode"]["apple"]["label"], LABEL)
        self.assertEqual(rows["su-command-line-tools-for-xcode-26-6"]["apple"]["label"], "Command Line Tools for Xcode 26.6-26.6")


class Plan(unittest.TestCase):
    def row(self, label=LABEL, **facts):
        return dict({"id": CLT, "source": "machine", "name": "Command Line Tools for Xcode", "machine_label": "MacBook", "status": "ok",
                     "risk": "green", "latest": "27.3", "apple": {"label": label, "restart": False}}, **facts)

    def test_the_label_is_the_only_word_that_travels(self):
        for good in (LABEL, "Safari27.3GoldenGateAuto-27.3", "Command Line Tools (macOS High Sierra version 10.13) for Xcode-10.1"):
            self.assertEqual(MA.plan(self.row(good), password=True)["does"], [MAP.shown(good)])
        for bad in ("--all", "-a", "", "a;b", "$(id)", "`id`", 'a"b', "a'b", "a\nb", "a|b", "a&b", "a>b", "a\\b", "a/b", "x" * 200, "x\n", "é", 7, None):
            with self.assertRaisesRegex(EA.Refused, "odd update label", msg=repr(bad)):
                MA.plan(self.row(bad), password=True)

    def test_refusals(self):
        for facts, words in (({"apple": {"label": LABEL, "restart": True}}, "never from Rivet, when they restart it"),
                             ({"apple": {"label": LABEL}}, "never from Rivet"), ({"apple": None}, "never from Rivet"),
                             ({"apple": {"label": LABEL, "restart": 0}}, "never from Rivet"),
                             ({"status": "updated"}, "nothing to update"), ({"as_of": "2026-12-27T10:00:00+00:00"}, "did not answer")):
            with self.assertRaisesRegex(EA.Refused, words, msg=facts):
                MA.plan(self.row(**facts), password=True)
        with self.assertRaisesRegex(EA.Refused, r"needs the password of MacBook; press Update in Rivet's window"):
            MA.plan(self.row())
        self.assertTrue(MA.plan(self.row(risk="red"), password=True)["ask"])


class Runs(Base):
    def test_it_goes_in(self):
        rc, evs, done = self.run_clt()
        self.assertEqual((rc, done["status"], done["other"]["result"]), (0, "ok", "updated"), done)
        self.assertEqual(done["summary"], "Updated Command Line Tools for Xcode to 27.3 on MacBook. "
                                          "Checked: its install history has it, Apple no longer lists it.")
        self.assertEqual((self.attempts(), self.writes()), (["right"], [f"APPLY softwareupdate {LABEL}"]))
        row = self.row(CLT)
        self.assertEqual((row["status"], row["installed"], row["action"]), ("updated", "27.3", None))
        for k in ("can_update", "does", "password"):
            self.assertNotIn(k, row)
        self.assertNotIn(CLT, self.collect())                   # the next check: gone
        self.assert_no_trace()

    def test_the_progress_is_said_once_per_percent(self):
        _, evs, _ = self.run_clt()
        said = [(e["msg"], e["pct"]) for e in evs if (e.get("msg") or "").endswith("%")]
        self.assertEqual(said, [(f"Downloading Command Line Tools for Xcode: {n}%", n) for n in (0, 20, 61, 100)])

    def test_softwareupdate_says_it_failed(self):
        rc, evs, done = self.run_clt("fail")
        self.assertEqual((rc, done["other"]["result"]), (1, "failed"))
        self.assertIn("Command Line Tools for Xcode 27.3 was not installed on MacBook: softwareupdate exited 1 "
                      "(Error: Command Line Tools for Xcode 27.3 failed to install: not enough free space)", done["summary"])
        self.assertEqual((self.row(CLT)["action"], self.row(CLT)["status"]), ("update", "ok"))        # it can be tried again

    def test_exit_0_is_not_the_proof(self):
        for story, words in (("quiet", "was not installed on MacBook: softwareupdate finished"),
                             ("gone", "Apple no longer offers Command Line Tools for Xcode 27.3, so nothing was installed")):
            with self.subTest(story=story):
                rc, evs, done = self.run_clt(story)
                self.assertEqual((rc, done["other"]["result"]), (1, "failed"))
                self.assertIn(words, done["summary"])

    def test_the_link_drops(self):
        rc, evs, done = self.run_clt("dropped")
        self.assertEqual(rc, 1)
        self.assertIn("the connection to MacBook was lost while softwareupdate ran (it may still be running there)", done["summary"])
        rc, evs, done = self.run_clt("lost")                    # it went in all the same: the Mac's history says so
        self.assertEqual((rc, done["other"]["result"]), (0, "updated"), done)

    def test_no_list_afterwards(self):
        rc, evs, done = self.run_clt("nolist")
        self.assertEqual((rc, done["summary"]), (0, "Updated Command Line Tools for Xcode to 27.3 on MacBook. "
                                                    "Checked: its install history has it."))

    def test_a_wrong_password_a_user_who_may_not_and_none(self):
        rc, evs, done = self.run_clt(password="n0t-the-one")
        self.assertEqual((rc, done["other"]["password"], done["other"]["needs_password"], self.writes()), (1, "wrong", True, []))
        self.assertIn("Wrong password for MacBook; nothing was changed", done["summary"])
        os.environ["FAKE_SSH_SUDO"] = "denied"
        rc, evs, done = self.run_clt()
        self.assertEqual((rc, done["other"]["password"], self.writes()), (1, "denied", []))
        self.log.write_text("")
        rc, evs, done = self.rivet_apply("--other-update", CLT, password=None)
        self.assertEqual((rc, done["other"]["result"], self.traffic()), (2, "refused", []))
        self.assert_no_trace("n0t-the-one")

    def test_a_tool_that_prints_the_password_back(self):
        self.run_clt("echo")
        self.assertIn("debug: [hidden]", self.out)
        self.assert_no_trace()

    def test_never_without_apply(self):
        self.collect()
        self.config(apply=False)
        rc, evs, done = self.rivet_apply("--other-update", CLT)
        self.assertEqual((rc, done["other"]["result"], self.traffic()), (2, "refused", []))
        self.assertIn("switched off for MacBook", done["summary"])


FAKE_SUDO = """#!{py}
import os, subprocess, sys
a, d = sys.argv[1:], os.environ["FAKE_DIR"]
if a[0] != "-A":
    sys.exit("sudo: a password is required")
pw = subprocess.run([os.environ["SUDO_ASKPASS"]], capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout.split("\\n")[0]
if pw != open(d + "/right").read():
    sys.exit("sudo: 1 incorrect password attempt")
os.execvp(a[1], a[1:])
"""
FAKE_SU = """#!{py}
import json, os, sys
with open(os.environ["FAKE_DIR"] + "/su", "a") as fh:
    fh.write(json.dumps([sys.argv[1:], sys.stdin.read(), {k: v for k, v in os.environ.items() if k != "FAKE_DIR"}]) + "\\n")
print("Done.")
sys.exit(int(os.environ.get("SU_EXIT", "0")))
"""


class RealShell(unittest.TestCase):
    """The scripts themselves, in every /bin/sh Rivet can meet, up to what softwareupdate is started with."""
    SHELLS = P.RealShell.SHELLS

    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="rivet-apple-shell-"))
        self.addCleanup(shutil.rmtree, self.d, True)
        (self.d / "bin").mkdir()
        (self.d / "tmp").mkdir()
        (self.d / "right").write_text(CANARY)
        self.tool("sudo", FAKE_SUDO)
        self.tool("softwareupdate", FAKE_SU)
        self.env = {"PATH": f"{self.d / 'bin'}:/usr/bin:/bin", "FAKE_DIR": str(self.d), "TMPDIR": str(self.d / "tmp"), "HOME": str(self.d)}

    def tool(self, name, text):
        f = self.d / "bin" / name
        f.write_text(text.replace("{py}", sys.executable))
        f.chmod(0o755)

    def sh(self, shell, script, *args, password=CANARY, **env):
        cp = subprocess.run([*shell, "-c", script, "rivet", *args], input=(password + "\n").encode(), capture_output=True,
                            timeout=20, env=dict(self.env, **env))
        f = self.d / "su"
        calls = [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []
        f.unlink(missing_ok=True)
        self.assertEqual(list((self.d / "tmp").iterdir()), [], "nothing is left behind")
        return cp.returncode, cp.stdout.decode(), calls

    def test_an_update_without_a_restart(self):
        for shell in self.SHELLS:
            with self.subTest(shell=shell):
                rc, out, calls = self.sh(shell, MP.wrap(MAP.INSTALL_SCRIPT), LABEL, SU_EXIT="3")
                self.assertEqual((rc, len(calls)), (3, 1), out)                       # its own exit code comes through
                argv, stdin, env = calls[0]
                self.assertEqual((argv, stdin), (["--install", LABEL, "--agree-to-license"], ""))
                self.assertNotIn("c4nary", json.dumps(env) + out)
                rc, out, calls = self.sh(shell, MP.wrap(MAP.INSTALL_SCRIPT), LABEL, password="wrong")
                self.assertEqual((rc, calls), (77, []), out)
                self.assertIn("@@RIVET nosudo", out)


class Pins(unittest.TestCase):
    """What this file may start there (the complete list of write lines is test_machines_apply.WriteCommands)."""

    def test_an_update_without_a_restart_can_not_restart(self):
        self.assertNotRegex(MAP.INSTALL_SCRIPT, r"restart|-R\b|--all|-a\b|--force|reboot|shutdown|stdinpass|--user")
        self.assertEqual(MAP.INSTALL_SCRIPT.count("$1"), 1)
        self.assertIn('"$1"', MAP.INSTALL_SCRIPT)
        self.assertEqual(re.findall(r"^.*softwareupdate --.*$", MAP.HISTORY_SCRIPT, re.M), ["softwareupdate --history 2>/dev/null </dev/null"])

    def test_nothing_escalates_or_starts_on_this_pc(self):
        code = (BACKEND / "machines_apple.py").read_text()
        for script in MAP.SCRIPTS.values():
            code = code.replace(script, "")
        self.assertNotRegex(code, r"\bsudo\b|\bpkexec\b|\bdoas\b|root_prefix|\bsu -")
        self.assertNotRegex(code, r"LineStream|sh_run|subprocess|os\.system|Popen")


if __name__ == "__main__":
    unittest.main(verbosity=2)
