#!/usr/bin/env python3
"""macOS itself on another Mac: Install and restart (backend/machines_macos.py, 2026-12-27 k, part 2).

Against fixtures/fake_ssh.py, and the shell text against stand-ins for every Mac program it starts.
Nothing here can reach a real Mac, and nothing here proves what a real one does after the click.

    python3 backend/tests/test_machines_macos.py
"""
import datetime
import json
import os
import re
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_machines_apple as A  # noqa: E402 - first: it sets the scratch dirs
import elsewhere as E  # noqa: E402
import elsewhere_apply as EA  # noqa: E402
import machines as M  # noqa: E402
import machines_apple as MAP  # noqa: E402
import machines_apply as MA  # noqa: E402
import machines_macos as MM  # noqa: E402
import machines_password as MP  # noqa: E402

T, MACOS, CANARY, LABEL = A.T, A.MACOS, A.CANARY, "macOS 27.3.1-26C91"
HOST = "machine:laptop:_host"
BACK = "It is usually back in about 10 minutes"


class Base(A.Base):
    KEYS = A.Base.KEYS + ("FAKE_SSH_MACOS", "FAKE_SSH_AWAY")

    def setUp(self):
        super().setUp()
        MM.PATH.unlink(missing_ok=True)

    def go(self, story="ok", *, away=1, password=CANARY, confirmed=True):
        os.environ.update(FAKE_SSH_MACOS=story, FAKE_SSH_AWAY=str(away))
        self.collect()
        return self.rivet_apply("--other-update", MACOS, *(["--confirmed"] if confirmed else []), password=password)

    def age(self, minutes):
        doc = json.loads(MM.PATH.read_text())
        doc["laptop"]["at"] = (datetime.datetime.now().astimezone() - datetime.timedelta(minutes=minutes)).isoformat()
        MM.PATH.write_text(json.dumps(doc))

    def failed(self, story, words, result="failed", memo=False):
        rc, evs, done = self.go(story)
        self.assertEqual((rc, done["status"], done["other"]["result"]), (1, "fail", result), done)
        self.assertIn(words, done["summary"])
        self.assertEqual(MM.PATH.exists() and "laptop" in json.loads(MM.PATH.read_text()), memo)
        self.assertEqual((self.row(MACOS)["status"], self.row(MACOS)["action"]), ("ok", "restart_update"))
        self.assert_no_trace()
        return done


class TheRow(Base):
    def test_one_button_that_always_asks(self):
        row = self.collect()[MACOS]
        self.assertEqual((row["action"], row["button"], row["confirm"], row["manual"], row["command"]),
                         ("restart_update", "Install and restart", True, None, None))
        self.assertEqual(row["password"], {"names": ["macOS 27.3.1"], "only": True})
        self.assertEqual(row["does"], [f'softwareupdate --install "{LABEL}" --restart --agree-to-license --user "$(id -un)" --stdinpass'])
        self.assertEqual(row.get("detail") or row["reason"], "Installing it restarts the Mac. macOS also installs it by itself, but Apple spreads that over weeks.")

    def test_apply_off_and_on_battery(self):
        row = self.collect(apply=False)[MACOS]
        self.assertEqual((row["action"], row["manual"]), (None, "Needs you at MacBook"))
        os.environ["FAKE_SSH_MACOS"] = "battery"
        row = self.collect()[MACOS]
        self.assertEqual((row["action"], row["manual"], row.get("password")), (None, "Plug in MacBook first", None))
        with self.assertRaisesRegex(EA.Refused, "runs on battery"):
            MA.plan(row, password=True)
        self.assertEqual(self.collect()[A.CLT]["action"], "update")              # the small ones do not care

    def test_only_macos_itself_within_its_version(self):
        base = {"id": MACOS, "source": "machine", "name": "macOS", "machine_label": "MacBook", "status": "ok", "risk": "yellow",
                "installed": "27.2.1", "latest": "27.3.1", "apple": {"label": LABEL, "restart": True, "os": True}}
        self.assertEqual(MA.plan(base, password=True)["thing"], "macos")
        apple = base["apple"]
        for facts, words in (({"latest": "28.0"}, "never from Rivet, when they restart it"),                 # a new major version
                             ({"installed": None}, "never from Rivet"),
                             ({"apple": dict(apple, os=False)}, "never from Rivet"), ({"apple": dict(apple, os=1)}, "never from Rivet"),
                             ({"apple": dict(apple, restart=None)}, "never from Rivet"),
                             ({"apple": dict(apple, label="--all")}, "odd update label"),
                             ({"apple": dict(apple, battery=True)}, "runs on battery"),
                             ({"as_of": "2026-12-27T10:00:00+00:00"}, "did not answer"), ({"status": "cant_check"}, "nothing to update")):
            with self.assertRaisesRegex(EA.Refused, words, msg=facts):
                MA.plan(dict(base, **facts), password=True)
        with self.assertRaisesRegex(EA.Refused, "needs the password of MacBook; press Install and restart"):
            MA.plan(base)

    def test_a_debian_box_can_not_get_it(self):
        self.collect()
        doc = json.loads(T.EA.STATE_PATH.read_text())
        for it in doc["elsewhere"]["items"]:
            if it["id"] == MACOS:
                it.update(machine="pi", host="pi@raspberrypi.local", id="machine:pi:su-macos")
        T.EA.STATE_PATH.write_text(json.dumps(doc))
        rc, evs, done = self.rivet_apply("--other-update", "machine:pi:su-macos", "--confirmed")
        self.assertEqual((rc, done["other"]["result"], self.writes()), (2, "refused", []), done)

    def test_nothing_without_the_confirmation_or_the_password(self):
        for kw, words in (({"confirmed": False}, "only after you confirm it"), ({"password": None}, "needs the password of MacBook")):
            self.log.write_text("")
            rc, evs, done = self.go(**kw)
            self.assertEqual((rc, done["other"]["result"], self.writes(), self.attempts()), (2, "refused", [], []), done)
            self.assertIn(words, done["summary"])


class Runs(Base):
    def test_it_ends_restarting_not_failed_and_not_updated(self):
        for story in ("ok", "exit0"):
            with self.subTest(story=story):
                self.world.unlink(missing_ok=True)
                MM.PATH.unlink(missing_ok=True)
                self.log.write_text("")
                rc, evs, done = self.go(story)
                self.assertEqual((rc, done["status"], done["other"]["result"], done["reboot_required"]), (0, "ok", "restarting", False), done)
                self.assertTrue(done["summary"].startswith(f"MacBook is restarting to install macOS 27.3.1. {BACK}"))
                self.assertEqual((self.attempts(), self.writes()), (["right"], [f"APPLY macos-restart {LABEL}"]))
                row = self.row(MACOS)
                self.assertEqual((row["status"], row["restarting"], row["action"]), ("cant_check", True, None))
                memo = json.loads(MM.PATH.read_text())["laptop"]
                self.assertEqual({k: memo[k] for k in ("from", "to", "build", "boot", "sure")},
                                 {"from": "27.2.1", "to": "27.3.1", "build": "26C91", "boot": 1766700000, "sure": True})
                self.assert_no_trace()

    def test_the_lines_say_which_half_it_is_in(self):
        _, evs, _ = self.go()
        said = [e["msg"] for e in evs if re.search(r"macOS 27\.3\.1: \d+%", e.get("msg") or "")]
        self.assertEqual(said[:4], ["Downloading macOS 27.3.1: 0%", "Downloading macOS 27.3.1: 20%", "Downloading macOS 27.3.1: 45%",
                                    "Preparing macOS 27.3.1: 60%. The restart follows by itself"])

    def test_it_does_not_start(self):
        for story, words in (("busy", "already installing something or about to restart; nothing was changed"),
                             ("rejected", "did not take the password for macOS 27.3.1 (Failed to authenticate: Password rejected (3))")):
            with self.subTest(story=story):
                self.failed(story, words, "needs_you")
        self.collect()                                          # plugged in at the check, pulled out before the click
        os.environ["FAKE_SSH_MACOS"] = "battery"
        rc, evs, done = self.rivet_apply("--other-update", MACOS, "--confirmed")
        self.assertEqual((rc, done["other"]["result"]), (1, "needs_you"))
        self.assertIn("MacBook runs on battery. Plug it in and try again; nothing was changed", done["summary"])

    def test_it_does_not_go_in(self):
        for story, words in (("gone", "Apple no longer offers macOS 27.3.1"),
                             ("quiet", "macOS 27.3.1 was not installed on MacBook: softwareupdate finished. It does not restart"),
                             ("fail", "not enough free space")):
            with self.subTest(story=story):
                self.failed(story, words)

    def test_the_link_drops_half_way(self):
        self.failed("dropped", "If it goes on, MacBook restarts by itself; the next check says", memo=True)
        self.assertEqual(self.collect()[MACOS]["action"], "restart_update")         # it answers, nothing came of it
        self.assertNotIn("laptop", json.loads(MM.PATH.read_text()))
        self.failed("dropped", "If it goes on", memo=True)
        os.environ["FAKE_SSH_DOWN"] = "laptop"
        self.assertIn("MacBook is probably restarting", self.collect()[HOST]["hint"])

    def test_a_wrong_password(self):
        rc, evs, done = self.go(password="n0t-the-one")
        self.assertEqual((rc, done["other"]["password"], self.writes()), (1, "wrong", []))
        self.assert_no_trace("n0t-the-one")


class Afterwards(Base):
    def entry(self):
        return next(m for m in json.loads(T.EA.STATE_PATH.read_text())["elsewhere"]["machines"] if m["id"] == "laptop")

    def test_away_then_back(self):
        self.go()
        rows = self.collect()
        self.assertNotIn(MACOS, rows)
        self.assertEqual((rows[HOST]["status"], rows[HOST]["restarting"]), ("cant_check", True))
        self.assertEqual(rows[HOST]["hint"], f"MacBook is restarting to install macOS 27.3.1. {BACK}.")
        rows = self.collect()
        row = rows[MACOS]
        self.assertEqual((row["status"], row["installed"], row["action"], row["after_check"]["ok"]), ("updated", "27.3.1", None, True))
        self.assertNotIn(HOST, rows)
        self.assertNotIn(MACOS, self.collect())                             # said once
        self.assertEqual(json.loads(MM.PATH.read_text()), {})

    def test_back_and_nobody_logged_in(self):
        self.go("nologin", away=0)
        ac = self.collect()[MACOS]["after_check"]
        self.assertEqual(ac["problems"], ["nobody is logged in at MacBook yet, so what starts with the login there is off"])

    def test_it_waits_at_its_login_screen(self):
        words = "MacBook restarted for macOS 27.3.1 and probably waits at its login screen. Log in there once."
        self.go("keyless", away=1)                                          # a refused key says so at once
        row = self.collect()[HOST]
        self.assertEqual((row["hint"], row["status"], row["login"]), (words, "cant_check", True))
        self.world.unlink()
        MM.PATH.unlink()
        self.go(away=9)                                                     # no answer at all: after the usual time
        self.age(44)
        self.assertTrue(self.collect()[HOST]["restarting"])
        self.age(46)
        self.assertEqual(self.collect()[HOST]["hint"], words)
        self.age(8 * 1440)                                                  # a week later it is just a Mac that is off
        self.assertIn("did not answer over ssh", self.collect()[HOST]["hint"])

    def test_restarted_on_the_old_version(self):
        self.go("same", away=0)
        row = self.collect()[MACOS]
        self.assertEqual((row["action"], row["last_run"]["result"]), ("restart_update", "failed"))
        self.assertEqual(row["last_run"]["note"], "MacBook restarted but is still on macOS 27.2.1; the update did not go in.")

    def test_it_did_not_restart(self):
        self.go("noreboot")
        row = self.collect()[MACOS]
        self.assertEqual((row["status"], row["restarting"], row["action"]), ("cant_check", True, None))
        self.assertIn("is about to restart", row["hint"])
        self.age(46)
        row = self.collect()[MACOS]
        self.assertEqual((row["action"], row["last_run"]["note"][:28]), ("restart_update", "MacBook did not restart. An "))

    def test_the_memo_is_only_advice(self):
        for text in ("", "[]", '{"laptop": 3}', '{"laptop": {"at": "x"}}', '{"laptop": {"at": "2026-12-27T10:00:00+00:00"}}'):
            MM.PATH.write_text(text)
            self.assertEqual(self.collect()[MACOS]["action"], "restart_update", text)
        self.assertNotIn("softwareupdate", (Base.go(self), MM.PATH.read_text())[1])

    def test_another_failure_long_after_is_a_failure(self):
        self.go()
        m = {"id": "laptop", "label": "MacBook", "kind": "mac"}
        now = time.time()
        self.assertIn("is restarting", MM.away(m, "failed", "ssh does not know this machine's host key", now))
        self.assertIsNone(MM.away(m, "failed", "ssh does not know this machine's host key", now + 3000))
        self.assertIsNone(MM.away(m, "ok", None, now))
        self.assertIsNone(MM.away(dict(m, id="other"), "unreachable", "x", now))


FAKES = {"pmset": 'printf "%s\\n" "Now drawing from \'$POWER Power\'" " -InternalBattery-0"', "ps": 'cat "$FAKE_DIR/ps"',
         "sysctl": 'echo "{ sec = 1766700000, usec = 1 } Sat Dec 26"', "caffeinate": 'echo "$*" > "$FAKE_DIR/caffeinate"', "uname": 'echo "$ARCH"'}


class FixIt(Base):
    def test_it_is_not_offered_on_one(self):
        import machines_fix
        row = {"id": T.BREW, "source": "machine", "status": "ok", "can_fix": "steps", "after_check": {"fix": {"restart": ["ollama"]}}}
        self.assertEqual(machines_fix.mark(dict(row))["can_fix"], "steps")
        for facts in ({"action": "restart_update"}, {"restarting": True}, {"login": True}):
            self.assertNotIn("can_fix", machines_fix.mark(dict(row, **facts)), facts)

    def test_it_never_touches_a_row_that_restarts_a_mac(self):
        """Whatever else such a row says about itself, `--other-fix` ends refused and sends nothing."""
        failed = {"last_run": {"at": EA.now_iso(), "result": "failed", "note": "x"}, "can_fix": "steps",
                  "after_check": {"ok": False, "problems": ["x"], "fix": {"restart": ["ollama"], "ran": ["ollama"]}}}
        for facts, words in (({}, "never installs macOS or restarts MacBook"), ({"restarting": True, "status": "cant_check", "action": None}, "is away for a macOS update"),
                             ({"id": T.BREW, "restarting": True}, "is away for a macOS update"), ({"id": T.BREW, "action": "restart_update"}, "never installs macOS")):
            self.collect()
            doc = json.loads(T.EA.STATE_PATH.read_text())
            items = [i for i in doc["elsewhere"]["items"] if i["id"] not in (MACOS, facts.get("id"))]
            row = dict(next(i for i in doc["elsewhere"]["items"] if i["id"] == MACOS), **failed, **facts)
            doc["elsewhere"]["items"] = items + [row]
            T.EA.STATE_PATH.write_text(json.dumps(doc))
            self.log.write_text("")
            for password in (CANARY, None):
                rc, evs, done = self.rivet_apply("--other-fix", row["id"], password=password)
                self.assertEqual((rc, done["other"]["result"], self.traffic()), (2, "refused", []), done)
                self.assertIn(words, done["summary"])


class RealShell(A.RealShell):
    """The script itself in every /bin/sh, up to what softwareupdate is started with."""

    def setUp(self):
        super().setUp()
        for name, body in FAKES.items():
            self.tool(name, "#!/bin/sh\n" + body + "\n")
        (self.d / "ps").write_text("launchd /sbin/launchd\nsh sh -c x softwareupdate --install y --restart\nsoftwareupdated /x/softwareupdated\n"
                                   "softwareupdate softwareupdate -l\n")
        self.env.update(POWER="AC", ARCH="arm64")

    test_an_update_without_a_restart = None

    def test_the_owner_password_goes_in_by_stdin_without_a_newline(self):
        me = os.popen("id -un").read().strip()
        for shell in self.SHELLS:
            with self.subTest(shell=shell):
                rc, out, calls = self.sh(shell, MP.wrap(MM.RESTART_SCRIPT), LABEL, SU_EXIT="4")
                self.assertEqual((rc, len(calls)), (4, 1), out)
                argv, stdin, env = calls[0]
                self.assertEqual(argv, ["--install", LABEL, "--restart", "--agree-to-license", "--user", me, "--stdinpass"])
                self.assertEqual(stdin, CANARY)
                self.assertNotIn("c4nary", json.dumps(env) + out)
                self.assertEqual(MM.boot_of(out), 1766700000)
                rc, out, calls = self.sh(shell, MP.wrap(MM.RESTART_SCRIPT), LABEL, ARCH="x86_64")
                self.assertEqual((calls[0][0], calls[0][1]), (["--install", LABEL, "--restart", "--agree-to-license"], ""))

    def test_what_stops_it_before_anything_starts(self):
        for shell in self.SHELLS:
            rc, out, calls = self.sh(shell, MP.wrap(MM.RESTART_SCRIPT), LABEL, POWER="Battery")
            self.assertEqual((rc, calls, "@@RIVET battery" in out), (75, [], True), out)
            rc, out, calls = self.sh(shell, MP.wrap(MM.RESTART_SCRIPT), LABEL, password="wrong")
            self.assertEqual((rc, calls, "@@RIVET nosudo" in out), (77, [], True), out)
        for busy in ("startosinstall   /Applications/Install macOS.app/Contents/Resources/startosinstall --x", "shutdown  shutdown -r +5",
                     "softwareupdate   /usr/sbin/softwareupdate -i -a", "softwareupdate   softwareupdate --download x", "Installer Progre /x"):
            (self.d / "ps").write_text("launchd /sbin/launchd\n" + busy + "\n")
            rc, out, calls = self.sh(self.SHELLS[0], MP.wrap(MM.RESTART_SCRIPT), LABEL)
            self.assertEqual((rc, calls, "@@RIVET busy" in out), (75, [], True), busy)


class Pins(unittest.TestCase):
    def test_the_one_restart(self):
        """Every way another machine could be restarted, over every script Rivet can send: one script, one flag."""
        import machines_fix as MF
        import machines_remove as MR
        every = {**M.SCRIPTS, **MA.SCRIPTS, **MR.SCRIPTS, **MAP.SCRIPTS, **MP.SCRIPTS, **MF.SCRIPTS}
        for key, script in every.items():
            script = script.replace("s reboot\n", "").replace("/var/run/reboot-required", "")     # reading that one is due
            self.assertNotRegex(script, r"--restart|\breboot\b|\bshutdown\b|\bhalt\b|authrestart|--stdinpass", key)
        s = MM.RESTART_SCRIPT
        self.assertEqual(list(MM.SCRIPTS), ["restart"])
        self.assertNotRegex(s, r"--force|--all|--recommended|authrestart|reboot|halt|osascript|nohup|launchctl|\bat\b|sleep")
        self.assertEqual(len(re.findall(r'softwareupdate --install "\$1" --restart ', s)), 2)
        self.assertLess(s.index("AC Power"), s.index("--install \"$1\""))
        self.assertLess(s.index("@@RIVET busy"), s.index("--install \"$1\""))

    def test_the_password_is_never_an_argument_or_exported(self):
        self.assertEqual(re.findall(r".*\$P\b.*", MM.RESTART_SCRIPT), ['  printf "%s" "$P" | sudo -n softwareupdate --install "$1" --restart '
                                                                     '--agree-to-license --user "$(id -un)" --stdinpass 2>&1'])
        self.assertNotRegex(MM.RESTART_SCRIPT, r"export P\b|set -a")

    def test_nothing_escalates_or_starts_on_this_pc(self):
        code = (A.BACKEND / "machines_macos.py").read_text().replace(MM.RESTART_SCRIPT, "")
        self.assertNotRegex(code, r"\bsudo -|\bpkexec\b|root_prefix|LineStream|sh_run|subprocess|os\.system|Popen")

    def test_never_ticked_never_a_plain_update(self):
        row = E.decide_action({"id": MACOS, "source": "machine", "status": "ok", "can_update": True, "ask": True, "apple": {"restart": True}})
        self.assertEqual((row["action"], row["confirm"]), ("restart_update", True))


if __name__ == "__main__":
    unittest.main(verbosity=2)
