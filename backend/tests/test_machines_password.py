#!/usr/bin/env python3
"""The password of another machine (backend/machines_password.py, 2026-12-27 h).

Two kinds of run, neither near a real machine or a real root command:
- the REAL rivet-apply as a subprocess, the password on its stdin, fixtures/fake_ssh.py as ssh; then every
  file it could have written, its output and its command line are searched for the canary password;
- the REAL shell text of the scripts in sh / bash / dash, with a stand-in `sudo` and `brew` first on PATH.

    python3 backend/tests/test_machines_password.py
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
SCRATCH = Path(tempfile.mkdtemp(prefix="rivet-machines-password-test-"))
os.environ["RIVET_STATE_DIR"] = str(SCRATCH / "state")
os.environ["RIVET_CONFIG_DIR"] = str(SCRATCH / "config")
(SCRATCH / "state").mkdir()

import test_machines_apply as T  # noqa: E402 - its Base: config, collect, rows, the fake's log
import machines_apply as MA  # noqa: E402
import machines_left as ML  # noqa: E402
import machines_password as MP  # noqa: E402
import machines_remove as MR  # noqa: E402
from common import LOG_DIR, STATE_DIR  # noqa: E402

# awkward on purpose: spaces, both quotes, a dollar, a backslash, a percent, a letter outside ASCII
CANARY = "c4nary  'pw' \"$HOME\" \\n %s `id` é!"
BREW, APT = T.BREW, T.APT


def whole(row: dict) -> str:
    """Everything the collector says about a row: the long text (2026-12-27 r: `reason` is the short sentence)."""
    return row.get("detail") or row["reason"]


class Base(T.Base):
    KEYS = ("FAKE_SSH_PASSWORD", "FAKE_SSH_SUDO")

    def setUp(self):
        super().setUp()
        for k in self.KEYS:
            os.environ.pop(k, None)
        os.environ["FAKE_SSH_PASSWORD"] = CANARY
        shutil.rmtree(LOG_DIR, ignore_errors=True)
        MP.forget()

    def tearDown(self):
        for k in self.KEYS:
            os.environ.pop(k, None)
        MP.forget()
        super().tearDown()

    def stuck_on_password(self, stories="disabled,sudo"):
        """The Mac after the first real run: one cask that wants the password (and one disabled formula)."""
        os.environ["FAKE_SSH_BREW"] = stories
        self.collect()
        rc, em = self.apply(BREW)
        self.assertEqual(em.final["other"]["result"], "partial")
        self.log.write_text("")
        return em

    def rivet_apply(self, *args, password=CANARY):
        """The real CLI, the password on stdin -> (exit code, events, the done event)."""
        argv = [sys.executable, str(BACKEND / "rivet_apply.py"), *args, *(["--password-stdin"] if password is not None else [])]
        self.assertFalse([a for a in argv if CANARY in a])
        cp = subprocess.run(argv, input=(password + "\n").encode() if password is not None else b"",
                            capture_output=True, timeout=60)
        self.out = (cp.stdout + cp.stderr).decode()
        evs = [json.loads(ln) for ln in cp.stdout.decode().splitlines() if ln.startswith("{")]
        return cp.returncode, evs, evs[-1]

    def attempts(self) -> list[str]:
        return [ln.split()[-1] for ln in self.log.read_text().splitlines() if ln.startswith("PASSWORD ")]

    def assert_no_trace(self, *words):
        """The password (or any telling part of it) is in no file under the scratch dirs and not in the output."""
        needles = [w for w in (CANARY, "c4nary", json.dumps(CANARY)[1:-1], *words)]
        seen = 0
        for root in (SCRATCH, T.SCRATCH, STATE_DIR):
            for f in Path(root).rglob("*"):
                if f.is_file():
                    seen += 1
                    text = f.read_bytes().decode("utf-8", "replace")
                    for n in needles:
                        self.assertNotIn(n, text, f)
        self.assertGreater(seen, 3)
        self.assertTrue((LOG_DIR / "apply.log").stat().st_size)          # the log exists, so it was really searched
        for n in needles:
            self.assertNotIn(n, self.out)


class TheRow(Base):
    def test_it_is_offered_again_with_the_password(self):
        em = self.stuck_on_password()
        self.assertIs(em.final["other"]["needs_password"], True)
        row = self.row(BREW)
        self.assertIs(row["last_run"]["needs_password"], True)
        self.assertEqual((row["action"], row["confirm"], row["manual"], row["password"]),
                         ("update", False, None, {"names": ["maccy"], "only": True}))
        self.assertEqual(ML.load()["laptop"]["brew"]["maccy"]["why"], ML.PASSWORD)       # remembered, not hidden

    def test_with_others_behind_the_row_says_which_one_asks(self):
        self.stuck_on_password()
        self.world.unlink()                                     # a new day: everything is behind again
        row = self.collect()[BREW]
        self.assertEqual(row["password"], {"names": ["maccy"], "only": False})
        self.assertIn("maccy needs the password of MacBook; Rivet asks for it.", whole(row))
        self.assertIn("brew upgrade --cask -- maccy", row["does"])
        # without the password the rest still goes in, and maccy is not even tried
        rc, em = self.apply(BREW)
        self.assertEqual((rc, em.final["other"]["result"]), (0, "updated"), em.final)
        self.assertEqual(self.writes(), ["APPLY brew formula ffmpeg gh jq ripgrep aom x265 libpng"])
        self.assertEqual((self.row(BREW)["status"], self.row(BREW)["password"]["names"]), ("ok", ["maccy"]))

    def test_an_unreachable_machine_keeps_no_password_mark(self):
        import machines as M
        self.stuck_on_password()
        old = M.carried([dict(self.row(BREW), checked_at=T.EA.now_iso())], {"id": "laptop", "label": "MacBook", "host": "laptop"}, time.time())
        self.assertEqual(len(old), 1)
        self.assertNotIn("password", old[0])


class Runs(Base):
    def test_the_right_password(self):
        self.stuck_on_password()
        rc, evs, done = self.rivet_apply("--other-update", BREW)
        self.assertEqual((rc, done["status"], done["other"]["result"]), (0, "ok", "updated"), done)
        self.assertRegex(done["summary"], r"^Updated 1 package on MacBook\. Checked: ")
        self.assertEqual(self.attempts(), ["right"])                      # checked once, then used
        self.assertEqual(self.writes(), ["APPLY brew cask maccy"])
        row = self.row(BREW)                                              # openssl@3 (disabled) is all that is left
        self.assertEqual((row["status"], row["action"], [p["name"] for p in row["members"]]), ("ok", None, ["openssl@3"]))
        self.assertNotIn("password", row)
        self.assertEqual(list(ML.load()["laptop"]["brew"]), ["openssl@3"])
        self.assert_no_trace()

    def test_a_link_that_is_not_back_yet_is_waited_for_before_the_password_is_tried(self):
        """2026-12-30 (machines_apply.wait_for_link): a system update here had just restarted the connection.
        Without the wait the check came back `lost`, the password was forgotten and the row failed: a
        second click and a second box. Now the machine is asked first, and the password is tried once it answers."""
        self.stuck_on_password()
        os.environ.update(FAKE_SSH_DOWN="laptop", FAKE_SSH_BACK="1", RIVET_MACHINE_LINK_S="30")
        rc, evs, done = self.rivet_apply("--other-update", BREW)
        self.assertEqual((rc, done["status"], done["other"]["result"]), (0, "ok", "updated"), done)
        self.assertEqual(self.attempts(), ["right"])                      # once, and only after it answered
        self.assertEqual(self.writes(), ["APPLY brew cask maccy"])
        msgs = [e.get("msg") or "" for e in evs]
        wait = [n for n, x in enumerate(msgs) if "does not answer yet" in x]
        check = [n for n, x in enumerate(msgs) if x.startswith("Checking the password")]
        self.assertEqual((len(wait), len(check)), (1, 1), msgs)
        self.assertLess(wait[0], check[0])
        self.assertNotIn("password", self.row(BREW))
        self.assert_no_trace()

    def test_a_wrong_password_changes_nothing_and_is_tried_once(self):
        self.stuck_on_password()
        rc, evs, done = self.rivet_apply("--other-update", BREW, password="n0t-the-one")
        self.assertEqual((rc, done["other"]["result"], done["other"]["password"], done["other"]["needs_password"]),
                         (1, "needs_you", "wrong", True))
        self.assertRegex(done["summary"], r"Wrong password for MacBook; nothing was changed\.$")
        self.assertEqual((self.attempts(), self.writes()), (["wrong"], []))
        self.assertEqual(self.row(BREW)["action"], "update")
        self.assert_no_trace("n0t-the-one")

    def test_a_user_who_may_not_become_root_there(self):
        self.stuck_on_password()
        os.environ["FAKE_SSH_SUDO"] = "denied"
        rc, evs, done = self.rivet_apply("--other-update", BREW)
        self.assertEqual((rc, done["other"]["result"], done["other"]["password"]), (1, "needs_you", "denied"))
        self.assertNotIn("needs_password", done["other"])                 # another password would not help
        self.assertIn("The user Rivet logs in as on MacBook is not allowed to install software there; nothing was changed", done["summary"])
        self.assertEqual((self.attempts(), self.writes()), (["denied"], []))
        self.assert_no_trace()

    def test_the_link_drops_while_the_password_is_checked(self):
        self.stuck_on_password()
        os.environ["FAKE_SSH_SUDO"] = "lostcheck"
        rc, evs, done = self.rivet_apply("--other-update", BREW)
        self.assertEqual((rc, done["other"]["result"], done["other"]["password"]), (1, "failed", "lost"))
        self.assertRegex(done["summary"], r"MacBook did not answer while the password was checked \(.*\); nothing was changed\.$")
        self.assertEqual(self.writes(), [])
        self.assert_no_trace()

    def test_the_link_drops_after_the_step_got_the_password(self):
        self.stuck_on_password()
        os.environ["FAKE_SSH_SUDO"] = "lost"
        rc, evs, done = self.rivet_apply("--other-update", BREW)
        self.assertEqual((rc, done["other"]["result"]), (1, "failed"))
        self.assertIn("the connection to MacBook was lost while brew ran (it may still be running there)", done["summary"])
        self.assertEqual(self.writes(), ["APPLY brew cask maccy"])
        self.assertEqual(self.row(BREW)["password"]["names"], ["maccy"])  # nothing new was learned: still offered
        self.assert_no_trace()

    def test_the_machine_is_off(self):
        self.stuck_on_password()
        os.environ["FAKE_SSH_DOWN"] = "laptop"
        rc, evs, done = self.rivet_apply("--other-update", BREW)
        self.assertEqual((rc, done["other"]["password"]), (1, "lost"))
        self.assertIn("Operation timed out", done["summary"])
        self.assert_no_trace()

    def test_an_installer_that_fails_for_its_own_reason_is_not_the_password_again(self):
        self.stuck_on_password("sudo")
        self.world.unlink()
        self.collect()
        os.environ["FAKE_SSH_SUDO"] = "installer"
        rc, evs, done = self.rivet_apply("--other-update", BREW, "--confirmed")
        self.assertEqual((rc, done["other"]["result"], done["other"]["left"]), (1, "partial", ["maccy"]))
        self.assertNotIn("needs_password", done["other"])
        self.assertIn("Not updated: maccy (maccy: Failure while executing", done["summary"])
        self.assertNotIn("password", self.row(BREW))
        self.assert_no_trace()

    def test_a_tool_that_prints_the_password_back(self):
        self.stuck_on_password()
        os.environ["FAKE_SSH_SUDO"] = "echo"
        rc, evs, done = self.rivet_apply("--other-update", BREW)
        self.assertEqual(rc, 0, done)
        self.assertIn("installer: debug: got [hidden] from the helper", self.out)
        self.assert_no_trace()

    def test_only_the_step_that_needs_it_gets_it(self):
        """Formulae never need root: with the password at hand their script still travels without it."""
        self.stuck_on_password()
        self.world.unlink()
        self.collect()
        got = []
        real = MA.LineStream

        def spy(argv, **kw):
            got.append((argv[-1], kw.get("stdin_text")))
            return real(argv, **kw)
        MA.LineStream = spy
        try:
            MP.hold(CANARY)
            rc, em = self.apply(BREW)
        finally:
            MA.LineStream = real
        self.assertEqual(rc, 0, em.final)
        self.assertEqual([("SUDO_ASKPASS" in cmd, pw) for cmd, pw in got], [(False, None), (True, CANARY + "\n")])
        self.assertIn("rivet formula ffmpeg", got[0][0])

    def test_apt_on_a_box_that_wants_a_password(self):
        os.environ["FAKE_SSH_APT"] = "nosudo"
        self.collect()
        self.assertNotIn("password", self.row(APT))                       # nobody knows yet
        rc, em = self.apply(APT)
        self.assertEqual((em.final["other"]["result"], em.final["other"]["needs_password"]), ("needs_you", True))
        self.assertEqual(self.row(APT)["password"], {"names": ["docker-ce", "syncthing"], "only": True})
        row = self.collect()[APT]                                          # the next check still knows
        self.assertEqual((row["action"], row["password"]["only"]), ("update", True))
        self.assertIn("syncthing, docker-ce need the password of NAS; Rivet asks for it.", whole(row))
        rc, evs, done = self.rivet_apply("--other-update", APT)
        self.assertEqual((rc, done["other"]["result"], self.attempts(), self.writes()),
                         (0, "updated", ["right"], ["APPLY apt docker-ce syncthing"]), done)
        self.assert_no_trace()

    def test_nothing_is_sent_without_apply(self):
        self.stuck_on_password()
        self.config(apply=False)
        for args in (("--other-update", BREW), ("--check-password", BREW)):
            rc, evs, done = self.rivet_apply(*args)
            self.assertEqual(rc, 2, done)
            self.assertIn("switched off for MacBook", done["summary"])
            self.assertEqual(self.traffic(), [])
        self.assert_no_trace()

    def test_an_empty_line_is_no_password(self):
        self.stuck_on_password()
        for pw in ("", "x" * 5000):
            rc, evs, done = self.rivet_apply("--other-update", BREW, password=pw)
            self.assertEqual((rc, done["other"]["result"], done["summary"]), (2, "refused", "No password was given; nothing was changed."))
        self.assertEqual(self.traffic(), [])


class CheckOnly(Base):
    """`--check-password`: what the password box asks before it closes."""

    def test_every_answer(self):
        self.stuck_on_password()
        before = (STATE_DIR / "state.json").read_text()
        for story, pw, want, rc_want in (("ok", CANARY, "ok", 0), ("ok", "nope-nope", "wrong", 1), ("denied", CANARY, "denied", 1),
                                         ("lostcheck", CANARY, "lost", 1)):
            os.environ["FAKE_SSH_SUDO"] = story
            rc, evs, done = self.rivet_apply("--check-password", BREW, password=pw)
            self.assertEqual((rc, done["other"]["password"], len(evs)), (rc_want, want, 1), done)
        self.assertEqual(self.attempts(), ["right", "wrong", "denied"])
        self.assertEqual(self.writes(), [])
        self.assertEqual((STATE_DIR / "state.json").read_text(), before)   # the row is not touched
        self.assert_no_trace("nope-nope")

    def test_only_a_machine_row(self):
        self.stuck_on_password()
        rc, evs, done = self.rivet_apply("--check-password", "npm:x")
        self.assertEqual(rc, 2)
        self.assertEqual(self.traffic(), [])


class TurnOn(Base):
    """Tailscale's "Turn on" (machines_tailscale.py) never has to do with a password."""
    TS = T.TS

    def test_the_row_is_never_marked_and_the_run_never_gets_one(self):
        self.stuck_on_password()                                # the same Mac does have a row that asks
        self.assertEqual(self.row(BREW)["password"]["names"], ["maccy"])
        it = self.row(self.TS)
        self.assertEqual((it["action"], it.get("password"), it.get("confirm")), ("turn_on", None, False))
        rc, evs, done = self.rivet_apply("--other-update", self.TS)          # one is handed over all the same
        self.assertEqual((rc, done["other"]["result"]), (0, "turned_on"))
        self.assertEqual(self.attempts(), [])                   # not tried there, not sent
        self.assert_no_trace()

    def test_there_is_nothing_to_check(self):
        self.collect()
        rc, evs, done = self.rivet_apply("--check-password", self.TS)
        self.assertEqual((rc, done["other"]["password"], self.attempts()), (2, "failed", []))
        self.assertIn("needs no password", done["summary"])


class OtherSteps(Base):
    """The seam for the other files that change a machine: they call machines_apply.remote()."""

    def test_remote_checks_first_and_never_runs_with_a_wrong_one(self):
        self.config()
        MP.hold("n0t-the-one")
        res = MA.remote(T.Em(), T.FAKE, "laptop", MA.BREW_SCRIPT, ["cask", "maccy"], 20)
        self.assertEqual((res["began"], res["rc"]), (False, 77))
        self.assertEqual(MA.not_sent(res, {"label": "MacBook", "host": "laptop"}, 20),
                         "MacBook did not take the command (wrong password); nothing was changed")
        self.assertEqual((self.attempts(), self.writes(), MP.held()), (["wrong"], [], False))

    def test_the_password_is_per_host(self):
        MP.hold(CANARY)
        self.assertEqual(MA.check_password(T.FAKE, "laptop")[0], MP.OK)
        self.assertTrue(MP.checked("laptop"))
        self.assertFalse(MP.checked("nas"))
        MP.forget()
        self.assertFalse(MP.checked("laptop"))


class Removing(Base):
    """A Remove or a Clean up that stops on the machine's password, and the same run again with it (2026-12-27 g + h)."""
    REMOVE = ("--other-remove", BREW, "--package", "cask:rar", "--confirmed")
    KEYS = (*Base.KEYS, "FAKE_SSH_OLD", "FAKE_SSH_REMOVE")

    def old(self, *stories):
        os.environ.update(FAKE_SSH_OLD=",".join(stories), FAKE_SSH_REMOVE="password")
        self.collect()

    def test_remove_with_the_right_password(self):
        self.old("rar", "only")
        rc, evs, done = self.rivet_apply(*self.REMOVE, password=None)
        o = done["other"]
        self.assertEqual((rc, o["result"], o["needs_password"], o["package"]), (1, "needs_you", True, "cask:rar"), done)
        self.assertEqual(self.attempts(), [])
        self.log.write_text("")
        rc, evs, done = self.rivet_apply(*self.REMOVE)                      # what the bridge starts after the box
        self.assertEqual((rc, done["other"]["result"], done["other"]["removed"]), (0, "removed", ["rar"]), done)
        self.assertRegex(done["summary"], r"^Removed rar from MacBook\. Checked: ")
        self.assertEqual((self.attempts(), self.writes()), (["right"], ["APPLY uninstall cask rar"]))
        self.assertNotIn("needs_password", self.row(BREW)["last_run"])
        self.assert_no_trace()

    def test_remove_with_a_wrong_password(self):
        self.old("rar", "only")
        rc, evs, done = self.rivet_apply(*self.REMOVE, password="n0t-the-one")
        o = done["other"]
        self.assertEqual((rc, o["result"], o["password"], o["needs_password"], o["package"]),
                         (1, "needs_you", "wrong", True, "cask:rar"), done)
        self.assertRegex(done["summary"], r"Wrong password for MacBook; nothing was changed\.$")
        self.assertEqual((self.attempts(), self.writes()), (["wrong"], []))
        row = self.row(BREW)
        self.assertEqual((row["last_run"]["needs_password"], row["last_run"]["package"]), (True, "cask:rar"))
        self.assertEqual([p["name"] for p in row["members"] if p.get("remove")], ["rar"])      # still offered
        self.assert_no_trace("n0t-the-one")

    def test_clean_up_with_the_right_and_the_wrong_password(self):
        self.old("leftover", "only")
        rc, evs, done = self.rivet_apply("--other-update", BREW, password=None)
        self.assertEqual((rc, done["other"]["result"], done["other"]["needs_password"]), (1, "needs_you", True))
        self.log.write_text("")
        rc, evs, done = self.rivet_apply("--other-update", BREW, password="n0t-the-one")
        self.assertEqual((rc, done["summary"], self.writes()), (1, "Homebrew on MacBook: Wrong password for MacBook; nothing was changed.", []))
        self.assertEqual(self.row(BREW)["button"], "Clean up")
        self.log.write_text("")
        rc, evs, done = self.rivet_apply("--other-update", BREW)
        self.assertEqual((rc, done["other"]["result"], done["other"]["removed"]), (0, "updated", ["icu4c@76", "icu4c@77"]), done)
        self.assertEqual((self.attempts(), len(self.writes())), (["right"], 2))         # checked once for both
        self.assert_no_trace("n0t-the-one")

    def test_an_app_that_asks_beside_leftovers(self):
        """One password for both; without it the leftovers still go and the app is left out."""
        os.environ["FAKE_SSH_BREW"] = "sudo"
        ML.record("laptop", "brew", {"maccy": ("2.8.0", ML.PASSWORD)}, [])
        self.old("leftover")
        row = self.row(BREW)
        self.assertEqual(row["password"], {"names": ["maccy"], "only": False})
        self.assertNotIn("button", row)
        rc, evs, done = self.rivet_apply("--other-update", BREW, "--confirmed")
        self.assertEqual((rc, done["other"]["result"], self.attempts()), (0, "updated", ["right"]), done)
        self.assertEqual([w.split()[1:4] for w in self.writes()],
                         [["brew", "formula", "ffmpeg"], ["brew", "cask", "maccy"], ["uninstall", "formula", "icu4c@76"], ["uninstall", "formula", "icu4c@77"]])
        self.assert_no_trace()

    def test_only_an_app_that_asks_and_leftovers(self):
        os.environ["FAKE_SSH_BREW"] = "sudo"
        self.old("leftover")
        os.environ["FAKE_SSH_REMOVE"] = "used"                  # icu4c@77 stays, maccy asks
        self.apply(BREW)
        os.environ["FAKE_SSH_REMOVE"] = "ok"
        ML.PATH.write_text(json.dumps({"laptop": {"brew": ML.load()["laptop"]["brew"]}}))
        row = self.collect()[BREW]
        self.assertEqual((row["password"], row.get("button")), ({"names": ["maccy"], "only": False}, None))
        self.log.write_text("")
        rc, evs, done = self.rivet_apply("--other-update", BREW, password=None)         # "Update the rest"
        self.assertEqual((rc, self.writes()), (0, ["APPLY uninstall formula icu4c@77"]), done)
        self.assertEqual(self.row(BREW)["password"], {"names": ["maccy"], "only": True})

    def test_other_endings_with_the_password(self):
        for story, rc_want, words in (("lost", 1, "was lost while brew ran"), ("installer", 1, "Failure while executing"),
                                      ("echo", 0, "Removed rar"), ("denied", 1, "nothing was changed")):
            with self.subTest(story=story):
                self.world.unlink(missing_ok=True)
                self.old("rar", "only")
                os.environ["FAKE_SSH_SUDO"] = story
                rc, evs, done = self.rivet_apply(*self.REMOVE)
                self.assertEqual(rc, rc_want, done)
                self.assertIn(words, done["summary"])
                self.assertNotIn("needs_password", done["other"])            # it was right: asking again would not help
                self.assert_no_trace()


FAKE_SUDO = """#!{py}
import os, subprocess, sys
a, d = sys.argv[1:], os.environ["FAKE_DIR"]
right = open(d + "/right").read()
ask = "-A" in a
n = "-n" in a
opts = [x for x in a if x in ("-S", "-k", "-A", "-n", "-E")]
if ask:
    cp = subprocess.run([os.environ["SUDO_ASKPASS"]], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    pw = cp.stdout.split("\\n")[0]
elif "-S" in a:
    pw = sys.stdin.readline().rstrip("\\n")
else:
    sys.exit("sudo: a password is required")
open(d + "/calls", "a").write(("askpass" if ask else "stdin") + " " + ("right" if pw == right else "wrong") + "\\n")
if pw != right:
    sys.exit("Sorry, try again.\\nsudo: no password was provided\\nsudo: 1 incorrect password attempt")
if os.path.exists(d + "/denied"):
    sys.exit("me is not in the sudoers file.")
"""
FAKE_BREW = """#!/bin/sh
echo "==> brew $*"
umask
sudo -u root -A -E -- installer -pkg one
sudo -u root -A -E -- pkgutil --forget two
ls -ld "$(dirname "$SUDO_ASKPASS")" | cut -c1-10
ls -l "$(dirname "$SUDO_ASKPASS")" | sed 1d | cut -c1-10
cat "$SUDO_ASKPASS"
env
head -c 5 </dev/stdin | wc -c
exit ${BREW_EXIT:-3}
"""


class RealShell(unittest.TestCase):
    """The scripts themselves, in every /bin/sh Rivet can meet (macOS: bash 3.2 as sh; Debian: dash)."""
    SHELLS = [s for s in (["sh"], ["bash", "--posix"], ["dash"]) if shutil.which(s[0])]

    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="rivet-password-shell-"))      # holds the fake sudo's own copy: not searched
        self.addCleanup(shutil.rmtree, self.d, True)
        (self.d / "bin").mkdir()
        (self.d / "tmp").mkdir()
        (self.d / "right").write_text(CANARY)
        for name, text in (("sudo", FAKE_SUDO.replace("{py}", sys.executable)), ("brew", FAKE_BREW)):
            f = self.d / "bin" / name
            f.write_text(text)
            f.chmod(0o755)
        self.env = {"PATH": f"{self.d / 'bin'}:/usr/bin:/bin", "FAKE_DIR": str(self.d), "TMPDIR": str(self.d / "tmp"),
                    "HOME": str(self.d)}

    def sh(self, shell, script, *args, password=CANARY, **env):
        return subprocess.run([*shell, "-c", script, "rivet", *args], input=(password + "\n").encode(),
                              capture_output=True, timeout=20, env=dict(self.env, **env))

    def calls(self):
        f = self.d / "calls"
        out = f.read_text().split("\n")[:-1] if f.exists() else []
        f.unlink(missing_ok=True)
        return out

    def left(self, token):
        """What still runs with `token` in its command line (the writer is a copy of its shell, so it carries the shell's).
        Waits up to 3 s for a shell that is on its way out, and ends what stays so a failing test leaves nothing itself."""
        end = time.time() + 3
        while True:
            pids = []
            for p in Path("/proc").iterdir():
                if p.name.isdigit() and int(p.name) != os.getpid():
                    try:
                        if token.encode() in (p / "cmdline").read_bytes():
                            pids.append(int(p.name))
                    except OSError:
                        pass
            if not pids or time.time() > end:
                break
            time.sleep(0.05)
        for pid in pids:
            try:
                os.kill(pid, 9)
            except OSError:
                pass
        return pids

    def test_a_step_gets_the_password_through_the_helper_and_nothing_is_left(self):
        for shell in self.SHELLS:
            with self.subTest(shell=shell):
                cp = self.sh(shell, MP.wrap(MA.BREW_SCRIPT), "cask", "maccy")
                out = cp.stdout.decode()
                self.assertEqual(cp.returncode, 3, out + cp.stderr.decode())          # brew's own exit code comes through
                self.assertIn("==> brew upgrade --cask -- maccy", out)
                self.assertEqual(self.calls(), ["askpass right", "askpass right"])     # asked for each root command
                self.assertIn("drwx------", out)                                       # the folder
                self.assertIn("prw-------", out)                                       # the pipe: no data on disk
                self.assertIn("-rwx------", out)                                       # the helper
                self.assertNotIn("c4nary", out)                                        # not in the helper, not in the environment
                self.assertRegex(out, r"(?m)^\s*0$")                                   # nothing of it left on stdin
                self.assertRegex(out, r"(?m)^0?022$")                                  # brew's umask is its own
                self.assertEqual(list((self.d / "tmp").iterdir()), [])                 # the folder is gone

    def test_a_removal_with_the_password(self):
        for shell in self.SHELLS:
            with self.subTest(shell=shell):
                cp = self.sh(shell, MP.wrap(MR.REMOVE_SCRIPT), "cask", "rar")
                out = cp.stdout.decode()
                self.assertEqual((cp.returncode, self.calls()), (3, ["askpass right", "askpass right"]), out + cp.stderr.decode())
                self.assertIn("==> brew uninstall --cask -- rar", out)
                self.assertIn("HOMEBREW_NO_AUTOREMOVE=1", out)
                self.assertNotIn("c4nary", out)
                self.assertEqual(list((self.d / "tmp").iterdir()), [])

    def test_apt_with_the_password(self):
        apt = self.d / "bin" / "apt-get"
        apt.write_text("#!/bin/sh\n")
        apt.chmod(0o755)
        for shell in self.SHELLS:
            with self.subTest(shell=shell):
                cp = self.sh(shell, MP.wrap(MA.APT_SCRIPT), "curl")
                self.assertEqual((cp.returncode, self.calls()), (0, ["askpass right", "askpass right"]), cp.stderr)
                self.assertNotIn(b"nosudo", cp.stdout)
                self.assertEqual(list((self.d / "tmp").iterdir()), [])

    def test_the_folder_goes_when_the_script_is_stopped(self):
        slow = MP.PREPARE + "echo up\nsleep 5 >/dev/null & wait $!\n"
        for shell in self.SHELLS:
            for sig in (1, 15):                     # INT is ignored from birth in anything started in the background
                with self.subTest(shell=shell, sig=sig):
                    token = f"rivet-stopped-{os.getpid()}-{shell[0]}-{sig}"
                    p = subprocess.Popen([*shell, "-c", slow, token], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=self.env)
                    p.stdin.write((CANARY + "\n").encode())
                    p.stdin.close()
                    self.assertEqual(p.stdout.readline(), b"up\n")
                    self.assertEqual(len(list((self.d / "tmp").iterdir())), 1)
                    p.send_signal(sig)
                    p.stdout.read()
                    p.stdout.close()
                    self.assertEqual(p.wait(10), 128 + sig)
                    self.assertEqual(list((self.d / "tmp").iterdir()), [])
                    self.assertEqual(self.left(token), [])      # the writer too: its output is /dev/null, the pipe above does not show it

    def test_a_step_that_ends_at_once_leaves_no_shell_behind(self):
        """2027-01-01: the writer was stopped once, before the folder went. A shell that has only just been started
        and has not reset its traps yet loses that TERM, finds the FIFO still there and waits in open() for good,
        with the password in its memory: 72 of 200 such runs under dash, and ten of them on the PC after one night of tests."""
        for shell in self.SHELLS:
            with self.subTest(shell=shell):
                token = f"rivet-at-once-{os.getpid()}-{shell[0]}"
                for _ in range(40):
                    cp = subprocess.run([*shell, "-c", MP.PREPARE + "exit 0\n", token], input=(CANARY + "\n").encode(),
                                        capture_output=True, timeout=20, env=self.env)
                    self.assertEqual(cp.returncode, 0, cp.stderr)
                self.assertEqual(self.left(token), [])
                self.assertEqual(list((self.d / "tmp").iterdir()), [])

    def test_the_check_is_one_attempt(self):
        for shell in self.SHELLS:
            for pw, deny, mark, rc, call in ((CANARY, False, "pw-ok", 0, "stdin right"), ("nope", False, "pw-wrong", 77, "stdin wrong"),
                                             (CANARY, True, "pw-denied", 77, "stdin right")):
                with self.subTest(shell=shell, mark=mark):
                    (self.d / "denied").touch() if deny else (self.d / "denied").unlink(missing_ok=True)
                    cp = self.sh(shell, MP.CHECK_SCRIPT, password=pw)
                    self.assertEqual((cp.stdout.decode(), cp.returncode, self.calls()),
                                     (f"@@RIVET begin\n@@RIVET {mark}\n", rc, [call]), cp.stderr)
                    self.assertEqual(list((self.d / "tmp").iterdir()), [])


class Pins(unittest.TestCase):
    """Every line of the two scripts that starts something. A new one fails here until it is added on purpose."""

    def test_the_check_runs_one_harmless_root_command(self):
        lines = [ln.strip() for ln in MP.CHECK_SCRIPT.splitlines() if re.search(r"\bsudo\b", ln) and "not" not in ln]
        self.assertEqual(lines, ['O=$(printf "%s\\n" "$RIVET_PW" | sudo -S -k -p "" true 2>&1 >/dev/null); R=$?'])

    def test_the_complete_text_in_front_of_a_step(self):
        lines = [ln for ln in MP.PREPARE.strip().splitlines()]
        self.assertEqual(lines, [
            "export LC_ALL=C", "IFS= read -r RIVET_PW", "exec </dev/null",
            'RIVET_D=$(mktemp -d "${TMPDIR:-/tmp}/rivet.XXXXXXXX") || { echo "no private folder could be made here"; exit 78; }',
            "RIVET_W=",
            'rivet_clean() { if [ -n "$RIVET_W" ]; then kill "$RIVET_W" 2>/dev/null; fi; rm -rf "$RIVET_D"; '
            'if [ -n "$RIVET_W" ]; then kill "$RIVET_W" 2>/dev/null; fi; }',      # twice: see the new-shell note above PREPARE
            "trap rivet_clean EXIT", 'trap "exit 129" HUP', 'trap "exit 130" INT', 'trap "exit 143" TERM',
            'mkfifo -m 600 "$RIVET_D/p" || { echo "no private pipe could be made here"; exit 78; }',
            'printf "%s\\n" "#!/bin/sh" "IFS= read -r p < \\"\\${0%/*}/p\\" && printf \\"%s\\\\n\\" \\"\\$p\\"" > "$RIVET_D/askpass"',
            'chmod 700 "$RIVET_D/askpass"',
            '( trap - EXIT HUP INT TERM; trap "" PIPE; while [ -p "$RIVET_D/p" ]; do printf "%s\\n" "$RIVET_PW" > "$RIVET_D/p"; done ) >/dev/null 2>&1 &',
            "RIVET_W=$!", "unset RIVET_PW", 'export SUDO_ASKPASS="$RIVET_D/askpass"'])

    def test_a_step_changes_in_one_word_only(self):
        """With the password a step runs exactly what it runs without it; `-n` (never ask) becomes `-A` (ask the helper)."""
        for key in ("brew", "apt"):
            s = MA.SCRIPTS[key]
            self.assertEqual(MP.wrap(s), MP.PREPARE + s.replace("sudo -n ", "sudo -A "), key)
        self.assertEqual(MP.wrap(MA.BREW_SCRIPT), MP.PREPARE + MA.BREW_SCRIPT)      # brew calls it itself
        self.assertEqual(MP.wrap(MR.REMOVE_SCRIPT), MP.PREPARE + MR.REMOVE_SCRIPT)
        self.assertEqual(re.findall(r"sudo -\w \S+", MP.wrap(MA.APT_SCRIPT)), ["sudo -A true", "sudo -A env"])

    def test_no_single_quotes_and_the_password_is_never_exported(self):
        for key, s in MP.SCRIPTS.items():
            self.assertNotIn("'", s, key)
            self.assertNotRegex(s, r"export[^\n]*RIVET_PW", key)
            self.assertIn("unset RIVET_PW", s, key)
            self.assertNotRegex(s, r"\b(reboot|shutdown|curl|wget|eval|nohup)\b", key)

    def test_this_file_starts_nothing_but_ssh_on_this_pc(self):
        src = (BACKEND / "machines_password.py").read_text()
        self.assertEqual(re.findall(r"(?:LineStream|subprocess\.\w+|sh_run|os\.\w+)\((.{0,12})", src), ["argv, timeou"])
        code = "\n".join(ln.split("#", 1)[0] for ln in src.split('"""', 2)[2].splitlines())
        for s in MP.SCRIPTS.values():
            code = code.replace(s, "")
        self.assertEqual([ln.strip() for ln in code.splitlines() if re.search(r"\bsudo\b|pkexec", ln)],
                         ['return PREPARE + script.replace("sudo -n ", "sudo -A ")'])
        self.assertNotRegex(code, r"open\(|write_|\blog\b|print\(")                 # it writes no file and no log
        # and the password only ever leaves rivet-apply as a child's stdin
        used = {p.name: p.read_text().count("MP.line()") for p in BACKEND.glob("*.py")}
        self.assertEqual({k: v for k, v in used.items() if v}, {"machines_apply.py": 1})


if __name__ == "__main__":
    unittest.main(verbosity=2)
