#!/usr/bin/env python3
"""Fix it on another machine's Homebrew row (backend/machines_fix.py, 2026-12-27 i).

The runs go through the real subprocess path with fixtures/fake_ssh.py as ssh. The scripts
themselves are run too (class TheLinkScript): by a real sh, in a scratch prefix, with a stub brew.

    python3 backend/tests/test_machines_fix.py
"""
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_machines_apply as T  # noqa: E402  (sets the scratch state and config dirs)

import machines_apply as MA  # noqa: E402
import machines as M  # noqa: E402
import machines_fix as MF  # noqa: E402
import machines_password as MP  # noqa: E402
import other_fix as OF  # noqa: E402

BREW, APT, BACKEND, SCRATCH = T.BREW, T.APT, T.BACKEND, T.SCRATCH
KEYS = ("FAKE_SSH_OLD", "FAKE_SSH_REMOVE", "FAKE_SSH_FIX", "RIVET_CLAUDE_BIN", "RIVET_FIX_CANNED", "RIVET_FIX_SESSION", "RIVET_FIX_TOOL_CMD", "FAKE_SSH_PASSWORD", "FAKE_SSH_SUDO")
PW = "c4nary-fix-pw"


class Base(T.Base):
    def setUp(self):
        super().setUp()
        for k in KEYS:
            os.environ.pop(k, None)
        import rivet_doctor as D
        self.D, self.cands, self.which = D, D.CLAUDE_CANDIDATES, D.shutil.which
        self.no_claude()

    def tearDown(self):
        self.D.CLAUDE_CANDIDATES = self.cands
        MP.forget()
        for k in KEYS:
            os.environ.pop(k, None)
        super().tearDown()

    def no_claude(self):
        self.D.CLAUDE_CANDIDATES = [str(SCRATCH / "no-claude-here")]
        self.D.shutil = type("S", (), {"which": staticmethod(lambda n: None if n == "claude" else self.which(n))})

    def broken(self, after, brew="ok", **laptop):
        """A real (fake) update that ends with something off. Since 2026-12-27 s an update runs Rivet's
        own steps itself (class InTheUpdate); here they are left out, as when they could not be sent."""
        os.environ.update(FAKE_SSH_AFTER=after, FAKE_SSH_BREW=brew)
        self.collect(**laptop)
        with mock.patch.object(MF, "after_update", lambda _em, _ssh, _m, ac: (ac, [])):
            _rc, em = self.apply(BREW)
        MF.EA.STATE_PATH.parent.joinpath("logs").mkdir(exist_ok=True)
        with open(OF.LOG_DIR / "apply.log", "w") as fh:         # what rivet-apply's own Emitter writes
            for ev in em.events + [{"step": "done", "other": {"id": BREW}}]:
                fh.write(json.dumps(ev) + "\n")
        self.log.write_text("")
        return self.row(BREW)

    def fix(self, rid=BREW, **env):
        os.environ.update(env)
        em = T.Em()
        rc = OF.run(em, rid, self.state())
        return rc, em

    def fix_with(self, pw, rid=BREW, **env):
        """The same click with a password, as `rivet-apply --other-fix ID --password-stdin` holds it."""
        MP.hold(pw)
        return self.fix(rid, FAKE_SSH_PASSWORD=PW, **env)

    def check(self, **env):
        """The next hourly check: the real collector, given the list as it is now."""
        os.environ.update(env)
        doc = self.state()
        ctx = T.Ctx(deadline=time.monotonic() + 30, env=dict(os.environ), prev=doc["elsewhere"])
        doc["elsewhere"] = T.E.collect(doc["elsewhere"], registry=[("machine", "Other machines", lambda _c: M.collect(ctx, self.cfg), 45, 0)])
        MF.STATE_PATH.write_text(json.dumps(doc))
        return next((i for i in doc["elsewhere"]["items"] if i["id"] == BREW), None)

    def done(self, em):
        return em.final["other"]["result"], em.final["summary"]


class Steps(Base):
    def test_a_service_is_restarted_and_the_row_is_clean(self):
        row = self.broken("service")
        self.assertEqual((row["can_fix"], row["after_check"]["fix"]["restart"]), ("steps", ["postgresql@17"]))
        rc, em = self.fix()
        self.assertEqual((rc, *self.done(em)), (0, "fixed", "Fixed: restarted postgresql@17."))
        self.assertEqual(self.writes(), ["APPLY fix-restart postgresql@17"])
        row = self.row(BREW)
        self.assertNotIn("can_fix", row)
        self.assertTrue(row["after_check"]["ok"])
        self.assertEqual((row["status"], row["last_run"]["result"], row["last_run"]["note"]),
                         ("updated", "fixed", "Fixed: restarted postgresql@17"))
        self.assertRegex(OF.refusal(row, BREW), "nothing Rivet could fix")

    def test_a_restart_that_does_not_help(self):
        self.broken("service")
        rc, em = self.fix(FAKE_SSH_FIX="stubborn")
        self.assertEqual((rc, self.done(em)[0]), (1, "not_fixed"))
        self.assertTrue(em.final["summary"].startswith(
            "Not fixed: the Homebrew service postgresql@17 does not stay up after a restart (it says error)"), em.final["summary"])
        self.assertNotIn("Done", em.final["summary"])
        self.assertEqual(self.writes(), ["APPLY fix-restart postgresql@17"])          # once
        self.assertEqual(self.row(BREW)["can_fix"], "steps")

    def test_a_service_still_on_the_old_version(self):
        row = self.broken("oldservice")
        self.assertEqual((row["after_check"]["ok"], row["can_fix"]), (True, "steps"))
        rc, em = self.fix()
        self.assertEqual((rc, *self.done(em)), (0, "fixed", "Fixed: restarted jq."))
        self.assertEqual(self.row(BREW)["after_check"]["notes"], [])

    def test_a_service_that_was_stopped_before_is_never_started(self):
        self.broken("service,oldservice")
        self.fix()
        self.assertNotIn("dnsmasq", " ".join(self.writes()))
        row = self.row(BREW)
        row["after_check"]["fix"] = {"restart": ["dnsmasq"], "ran": ["syncthing"], "missing": []}
        self.tamper(BREW, **row)
        self.log.write_text("")
        self.fix()
        self.assertEqual(self.writes(), [])                    # not in `ran`: not Rivet's to start

    def test_a_stray_file_is_moved_and_the_line_says_where(self):
        self.broken("unlinked")
        rc, em = self.fix()
        self.assertEqual((rc, *self.done(em)), (0, "fixed", "Fixed: linked gh (/opt/homebrew/bin/gh was in the way, now in "
                                                "~/moved-by-rivet/2026-12-27-154205 on MacBook)."))
        self.assertEqual(self.writes(), ["APPLY fix-link gh"])
        self.assertNotIn("can_fix", self.row(BREW))

    def test_a_file_of_another_package_is_left_alone_and_not_asked_again(self):
        self.broken("unlinked")
        rc, em = self.fix(FAKE_SSH_FIX="keg")
        self.assertEqual((rc, self.done(em)[0]), (1, "not_fixed"))
        self.assertIn("/opt/homebrew/bin/gh belongs to github-tools, another Homebrew package, so Rivet left it alone",
                      em.final["summary"])
        row = self.row(BREW)
        self.assertNotIn("can_fix", row)                       # a button that cannot work is not shown
        self.assertFalse(row["after_check"]["ok"])

    def test_a_link_that_fails_says_so_and_nothing_stays_moved(self):
        self.broken("unlinked")
        rc, em = self.fix(FAKE_SSH_FIX="nolink")
        self.assertRegex(em.final["summary"], r"^Not fixed: gh is installed but not in use: Homebrew has not linked it; "
                                              r"linking it did not work \(Could not symlink share/man/man1/gh\.1\)")
        self.assertNotIn("moved", em.final["summary"])

    def test_a_missing_dependency_is_installed(self):
        self.broken("missing")
        rc, em = self.fix()
        self.assertEqual((rc, *self.done(em)), (0, "fixed", "Fixed: installed x265."))
        self.assertEqual(self.writes(), ["APPLY fix-install x265"])

    def test_everything_at_once_in_the_order_that_helps(self):
        self.broken("missing,unlinked,service,oldservice")
        rc, em = self.fix()
        self.assertEqual(rc, 0, em.final)
        self.assertEqual(self.writes(), ["APPLY fix-install x265", "APPLY fix-link gh", "APPLY fix-restart jq postgresql@17"])
        self.assertEqual(len(self.row(BREW)["after_check"]["did"]), 3)

    def test_one_fixed_one_not(self):
        self.broken("missing,service")
        rc, em = self.fix(FAKE_SSH_FIX="noinstall")
        self.assertRegex(em.final["summary"], r"^Not fixed: Homebrew now reports a missing dependency \(ffmpeg: x265\); installing "
                         r"it did not work \(x265: no bottle available!\).*Done: restarted postgresql@17\.$")
        self.assertEqual(self.row(BREW)["after_check"]["fix"].get("restart"), None)
        rc, em = self.fix(FAKE_SSH_FIX="")                     # the next click: its own line, the details keep both
        ac = self.row(BREW)["after_check"]
        self.assertEqual((rc, em.final["summary"], ac["earlier"], ac["did"]),
                         (0, "Fixed: installed x265.", ["restarted postgresql@17"], ["installed x265"]))

    def test_put_right_by_hand_in_the_meantime(self):
        self.broken("service")
        self.world.write_text(json.dumps(dict(json.loads(self.world.read_text()), fixed=["restart postgresql@17"])))
        rc, em = self.fix()
        self.assertEqual((rc, self.writes()), (0, []))
        self.assertRegex(em.final["summary"], "nothing had to be changed")

    def test_unreachable_before_and_in_the_middle(self):
        self.broken("missing,service")
        rc, em = self.fix(FAKE_SSH_DOWN="laptop")
        self.assertRegex(em.final["summary"], r"^Not fixed: could not reach MacBook over ssh .*nothing was changed\.$")
        self.assertEqual((rc, self.writes(), self.row(BREW)["can_fix"]), (1, [], "steps"))
        os.environ["FAKE_SSH_DOWN"] = ""
        rc, em = self.fix(FAKE_SSH_FIX="gone")                 # it takes the install, then sleeps
        self.assertRegex(em.final["summary"], r"^Not fixed: the connection to MacBook was lost\. Done before that: installed x265; "
                                              r"Rivet could not check it\.$")
        row = self.row(BREW)
        self.assertEqual((rc, row["can_fix"], row["after_check"]["ok"]), (1, "steps", False))
        self.world.write_text(json.dumps(dict(json.loads(self.world.read_text()), gone=False)))
        rc, em = self.fix(FAKE_SSH_FIX="")                     # awake again: the rest
        self.assertEqual((rc, *self.done(em)), (0, "fixed", "Fixed: restarted postgresql@17."))

    def test_the_link_lost_during_a_restart_claims_nothing(self):
        self.broken("service")
        rc, em = self.fix(FAKE_SSH_FIX="drop")
        self.assertEqual((rc, *self.done(em)), (1, "not_fixed", "Not fixed: the connection to MacBook was lost."))


class InTheUpdate(Base):
    """2026-12-27 s: Rivet's own steps are part of the update that made them necessary."""

    def update(self, after, brew="ok", pw=None, **env):
        os.environ.update(env, FAKE_SSH_AFTER=after, FAKE_SSH_BREW=brew)
        self.collect()
        if pw:
            MP.hold(pw)
        rc, em = self.apply(BREW)
        return rc, em, self.row(BREW), [w for w in self.writes() if w.startswith("APPLY fix")]

    def test_everything_rivet_can_do_in_the_order_that_helps(self):
        rc, em, row, sent = self.update("service,unlinked,missing,oldservice")
        self.assertEqual(sent, ["APPLY fix-install x265", "APPLY fix-link gh", "APPLY fix-restart jq postgresql@17"])
        o = em.final["other"]
        self.assertEqual((rc, o["result"], len(o["fixed"]), o["not_fixed"], row["after_check"]["ok"]), (0, "updated", 3, [], True))
        self.assertNotIn("can_fix", row)
        self.assertEqual(row["after_check"]["did"], o["fixed"])
        self.assertRegex(row["last_run"]["note"], r"^Updated 9 packages on MacBook, then installed x265, linked gh .* and restarted jq, postgresql@17\.$")
        self.assertTrue(all(e["step"] == MA.STEP for e in em.events))       # one run to whoever reads the stream
        self.assertIsNone(self.check())                        # and the next check has nothing to say

    def test_what_did_not_help_stays_with_its_button(self):
        for story, after, button in (("stubborn", "service", "steps"), ("nolink", "unlinked", "steps"), ("keg", "unlinked", None),
                                     ("noinstall", "missing", "steps"), ("password", "missing", "steps"), ("root", "service,rootservice", None)):
            with self.subTest(story):
                self.tearDown(), self.setUp()
                rc, em, row, sent = self.update(after, FAKE_SSH_FIX=story)
                o = em.final["other"]
                self.assertEqual((rc, o["result"], o["fixed"], row["after_check"]["ok"]), (0, "updated", [], False), em.final)
                self.assertEqual((o["not_fixed"], row.get("can_fix")), (row["after_check"]["problems"], button))
                self.assertLessEqual(len(sent), 1)
                self.assertNotIn(", then", em.final["summary"])
                again = self.check()["after_check"]["problems"]     # the look's own words; what was tried is this run's story
                self.assertEqual([x[:20] for x in again], [x[:20] for x in o["not_fixed"]])

    def test_a_root_service_is_not_even_tried(self):
        *_x, sent = self.update("service,rootservice", FAKE_SSH_FIX="root")
        self.assertEqual(sent, [])

    def test_a_typed_password_is_not_used_for_a_step_nobody_asked_about(self):
        rc, em, row, sent = self.update("missing", pw=PW, FAKE_SSH_FIX="password", FAKE_SSH_PASSWORD=PW)
        self.assertEqual((rc, row["can_fix"], len(row["after_check"]["problems"])), (0, "steps", 1), em.final)
        i = self.log.read_text().index("fix-install")
        self.assertNotIn("PASSWORD", self.log.read_text()[i:])
        self.assertNotIn(PW, json.dumps([em.events, em.final, self.state()]))

    def test_lost_on_the_way_claims_nothing(self):
        for story in ("drop", "gone"):
            with self.subTest(story):
                self.tearDown(), self.setUp()
                rc, em, row, sent = self.update("service,missing", FAKE_SSH_FIX=story)
                self.assertEqual((rc, em.final["other"]["fixed"], row["after_check"]["ok"]), (0, [], False), em.final)
                self.assertEqual(len(row["after_check"]["problems"]), 2)
                self.assertIn("what Rivet tried to put right", " ".join(row["after_check"]["not_checked"]))

    def test_a_partial_update_puts_right_too(self):
        rc, em, row, sent = self.update("service", brew="partial")
        o = em.final["other"]
        self.assertEqual((o["fixed"], o["not_fixed"], sent), (["restarted postgresql@17"], [], ["APPLY fix-restart postgresql@17"]))
        self.assertIn("then restarted postgresql@17", row["last_run"]["note"])
        self.assertEqual([p["name"] for p in row["members"]], ["ffmpeg"])

    def test_nothing_off_sends_nothing_and_claude_is_never_asked(self):
        with mock.patch.object(MF, "claude", side_effect=AssertionError("Claude in an update"), create=True), \
                mock.patch.object(OF, "run", side_effect=AssertionError("Fix it in an update")):
            rc, em, row, sent = self.update("link")
            self.assertEqual((rc, sent, row["after_check"]["problems"]), (0, [], ["ffmpeg has broken library links"]))
            self.assertEqual(row["last_run"]["note"], "Updated 9 packages on MacBook, but ffmpeg has broken library links.")


class Safety(Base):
    def refused(self, rid, pattern):
        self.log.write_text("")
        rc, em = self.fix(rid)
        self.assertEqual((rc, self.done(em)[0]), (2, "refused"), em.final)
        self.assertRegex(em.final["summary"], pattern)
        self.assertEqual(self.traffic(), [], "nothing may be sent")

    def test_refusals_send_nothing(self):
        self.broken("service,unit")
        self.apply(APT)
        self.assertNotIn("can_fix", self.row(APT))
        self.refused(APT, "needs root there, so it needs you at NAS")
        self.refused(T.MACOS, "never installs macOS or restarts MacBook")
        self.refused(self.add_row("restart", last_run={"result": "failed"}), "needs you at MacBook")
        self.config(apply=False)
        self.refused(BREW, "switched off for MacBook")
        self.config(hold_when_unwell=True)
        (MA.STATE_DIR / "health.json").write_text(json.dumps({"checks": [{"id": "x", "title": "x"}]}))
        self.refused(BREW, "Not now: this PC reported a problem")
        (MA.STATE_DIR / "health.json").unlink()
        self.config()
        self.tamper(BREW, host="elsewhere")
        self.refused(BREW, "machines.json says laptop")

    def test_a_row_with_nothing_wrong(self):
        self.broken("")
        self.assertNotIn("can_fix", self.row(BREW))
        self.refused(BREW, "nothing Rivet could fix")

    def test_a_root_service_needs_you_there_and_no_password_helps(self):
        self.broken("service")
        rc, em = self.fix(FAKE_SSH_FIX="root")
        self.assertEqual((rc, self.done(em)[0], self.writes()), (1, "needs_you", []))
        self.assertNotIn("needs_password", em.final["other"])
        run = self.row(BREW)["last_run"]
        self.assertNotIn("needs_password", run)
        self.assertEqual((run["result"], run["note"]), ("needs_you", "The Homebrew service postgresql@17 is not running any more "
                         "(it says error); it runs as root there, so it needs you at MacBook"))
        self.assertNotIn("can_fix", self.row(BREW))            # nothing a click could do

    def test_a_root_service_seen_right_after_the_update_has_no_button(self):
        row = self.broken("service,rootservice")
        self.assertNotIn("can_fix", row)
        self.assertEqual(row["after_check"]["fix"]["by_hand"], ["postgresql@17"])
        self.assertIn("so it needs you at MacBook", row["after_check"]["problems"][0])
        self.refused(BREW, "nothing Rivet could fix")

    def test_an_install_that_asks_for_the_password(self):
        self.broken("missing")
        rc, em = self.fix(FAKE_SSH_FIX="password")
        self.assertEqual((rc, em.final["other"].get("needs_password"), self.done(em)[0]), (1, True, "needs_you"), em.final)
        self.assertEqual(self.done(em)[1], "x265 on MacBook needs the password of MacBook.")
        self.assertEqual(self.row(BREW)["after_check"]["fix"]["password"], ["x265"])
        self.log.write_text("")
        rc, em = self.fix()                                    # without it the same step is not tried again
        self.assertEqual((rc, em.final["other"]["needs_password"], self.traffic()), (1, True, []))

    def test_with_the_password_the_install_goes_in(self):
        self.broken("missing,service")
        rc, em = self.fix(FAKE_SSH_FIX="password")
        self.assertEqual(self.done(em), ("needs_you", "x265 on MacBook needs the password of MacBook. Done: restarted postgresql@17."))
        self.log.write_text("")
        rc, em = self.fix_with(PW)
        self.assertEqual((rc, *self.done(em)), (0, "fixed", "Fixed: installed x265."))
        self.assertEqual([x for x in self.traffic() if x.startswith(("APPLY", "PASSWORD"))], ["PASSWORD check right", "APPLY fix-install x265"])
        self.assertNotIn("can_fix", self.row(BREW))
        self.assertFalse(MP.held())                            # forgotten once the steps are done
        for f in [MF.STATE_PATH, self.log, self.world, *OF.LOG_DIR.glob("*")]:
            self.assertNotIn(PW, f.read_text(), f)
        self.assertNotIn(PW, json.dumps(em.events + [em.final]))

    def test_only_an_install_ever_gets_the_password(self):
        self.broken("service,unlinked")
        seen, real = [], MA.remote

        def spy(em, ssh, host, script, args, timeout, *, plain=False):
            seen.append((next(k for k, s in MF.SCRIPTS.items() if s == script), plain))
            return real(em, ssh, host, script, args, timeout, plain=plain)
        MA.remote = spy
        try:
            self.assertEqual(self.fix_with(PW)[0], 0)
        finally:
            MA.remote = real
        self.assertEqual(seen, [("fix-link", True), ("fix-restart", True)])

    def test_a_wrong_password_is_not_a_lost_connection(self):
        self.broken("missing")
        self.fix(FAKE_SSH_FIX="password")
        for sudo, pw, text, again in (("ok", "nope", "Wrong password for MacBook; nothing was changed.", True),
                                      ("denied", PW, "The user Rivet logs in as on MacBook is not allowed to install software there; "
                                       "nothing was changed.", False)):
            self.log.write_text("")
            rc, em = self.fix_with(pw, FAKE_SSH_SUDO=sudo)
            self.assertEqual((rc, *self.done(em), em.final["other"].get("needs_password", False)), (1, "needs_you", text, again))
            self.assertEqual(self.writes(), [])
            self.assertEqual(self.row(BREW)["can_fix"], "steps")

    def test_a_step_that_ends_77_reads_the_same(self):
        """remote() itself refuses the password (it was right a moment ago): said as that, not as a lost link."""
        self.broken("missing")
        self.fix(FAKE_SSH_FIX="password")
        self.log.write_text("")
        real = MA.check_password
        answers = [(MP.OK, ""), (MP.WRONG, "")]
        MA.check_password = lambda *_a: answers.pop(0)
        try:
            rc, em = self.fix_with(PW)
        finally:
            MA.check_password = real
        self.assertEqual((*self.done(em), em.final["other"]["needs_password"]),
                         ("needs_you", "Wrong password for MacBook; nothing was changed.", True))
        self.assertNotIn("connection", em.final["summary"])
        self.assertEqual(self.writes(), [])

    def test_the_link_lost_while_the_password_is_checked(self):
        self.broken("missing")
        self.fix(FAKE_SSH_FIX="password")
        rc, em = self.fix_with(PW, FAKE_SSH_SUDO="lostcheck")
        self.assertEqual((rc, self.done(em)[0]), (1, "not_fixed"))
        self.assertIn("did not answer while the password was checked", self.done(em)[1])

    def test_a_package_left_out_for_the_password_goes_in_with_it(self):
        self.broken("service", brew="sudo")
        rc, em = self.fix_with(PW)
        self.assertEqual((rc, *self.done(em)), (0, "fixed", "Fixed: restarted postgresql@17; maccy went in with the password."))
        self.assertEqual(self.writes(), ["APPLY fix-restart postgresql@17", "APPLY brew cask maccy"])
        self.assertEqual(sum(1 for e in em.events if e["step"] == "done"), 0)          # one ending: em.final

    def test_only_a_password_is_missing_nothing_is_sent(self):
        row = self.broken("", brew="sudo")
        self.assertEqual((row["last_run"]["result"], row.get("can_fix")), ("partial", None))
        rc, em = self.fix()
        self.assertEqual((rc, self.done(em)[0], em.final["other"]["needs_password"], self.traffic()), (1, "needs_you", True, []))

    def test_packages_nobody_can_upgrade_offer_no_button(self):
        self.assertNotIn("can_fix", self.broken("", brew="disabled,sudo"))

    def test_an_odd_name_is_never_sent(self):
        self.broken("service")
        ac = self.row(BREW)["after_check"]
        ac["fix"] = {"restart": ["x; reboot"], "link": ["--force"], "ran": ["x; reboot"], "missing": [], "install": ["$(id)"]}
        self.tamper(BREW, after_check=ac)
        self.fix()
        self.assertEqual(self.writes(), [])


CLAUDE = r'''#!%s
import json, os, subprocess, sys
a = sys.argv[1:]
cmds = [x[5:-1] for x in a[a.index("--allowedTools") + 1].split(",")]
said = {}
for verb in %r:
    c = next(c for c in cmds if " --fix-tool %%s " %% verb in c)
    cp = subprocess.run(c, shell=True, capture_output=True, text=True)
    said.setdefault(verb, []).append([cp.returncode, cp.stdout + cp.stderr])
open(%r, "w").write(json.dumps({"said": said, "prompt": a[-1], "cmds": cmds, "argv": a[:-1]}))
ans = %r
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": json.dumps(ans), "structured_output": ans}))
'''


class WithClaude(Base):
    """What the steps leave goes to a (fake) claude that really runs the tools it was given."""

    def claude(self, verbs, fixed, result, **fake):
        seen, exe, ssh = self.dir / "seen.json", self.dir / "claude", self.dir / "ssh"
        exe.write_text(CLAUDE % (sys.executable, verbs, str(seen), {"fixed": fixed, "result": result, "cause": "c", "actions": verbs}))
        # claude's environment is clean: the fake world travels inside the ssh stand-in
        env = {k: v for k, v in dict(os.environ, **fake).items() if k.startswith("FAKE_SSH_")}
        ssh.write_text("#!/bin/sh\n" + "".join(f"export {k}={shlex.quote(v)}\n" for k, v in env.items()) + f'exec {sys.executable} {T.FAKE} "$@"\n')
        for f in (exe, ssh):
            f.chmod(0o755)
        self.D.CLAUDE_CANDIDATES = [str(exe)]
        os.environ.update(RIVET_SSH_BIN=str(ssh), RIVET_FIX_TOOL_CMD=f"{sys.executable} {BACKEND / 'rivet_apply.py'}", **fake)
        rc, em = self.fix()
        return rc, em, json.loads(seen.read_text()) if seen.exists() else None

    def test_a_package_that_did_not_go_in_is_retried_once(self):
        row = self.broken("", brew="partial")
        self.assertEqual(row["can_fix"], "claude")
        rc, em, seen = self.claude(["state", "logs", "retry", "retry", "state"], True, "Fixed: ffmpeg went in on the second try",
                                   FAKE_SSH_BREW="ok")
        self.assertEqual((rc, *self.done(em)), (0, "fixed", "Fixed: ffmpeg went in on the second try."), seen)
        self.assertEqual(self.writes(), ["APPLY brew formula ffmpeg"])
        self.assertEqual([r[0] for r in seen["said"]["retry"]], [0, 3])                # refused the second time
        self.assertIn("ffmpeg 9.1_1 did not build", seen["said"]["state"][0][1])
        self.assertIn("ffmpeg 9.1_1 did not build", seen["said"]["logs"][0][1])
        self.assertNotIn("can_fix", self.row(BREW))

    def test_fixed_is_what_the_machine_says_not_claude(self):
        self.broken("service")
        rc, em, seen = self.claude(["state", "restart-services"], True, "Fixed: it runs again", FAKE_SSH_FIX="stubborn")
        self.assertEqual((rc, self.done(em)[0]), (1, "not_fixed"))
        self.assertRegex(em.final["summary"], r"^Not fixed: the Homebrew service postgresql@17")
        self.assertIn("RIVET", json.dumps(seen["argv"]).upper())

    def test_claudes_reason_is_the_line_when_it_could_not(self):
        self.broken("service")
        rc, em, seen = self.claude(["logs"], False, "Not fixed: postgresql@17 cannot start, its data is from version 16",
                                   FAKE_SSH_FIX="stubborn")
        self.assertEqual((rc, *self.done(em)), (1, "not_fixed", "Not fixed: postgresql@17 cannot start, its data is from version 16."))
        self.assertIn("database files are incompatible with server", seen["prompt"])

    def test_claude_is_not_asked_when_the_steps_were_enough(self):
        self.broken("service")
        rc, em, seen = self.claude(["state"], True, "Fixed: x")
        self.assertEqual((rc, seen), (0, None))

    def test_claude_is_not_asked_when_only_the_password_is_missing(self):
        self.broken("missing,service")
        os.environ["FAKE_SSH_FIX"] = "password"
        rc, em, seen = self.claude(["state"], True, "Fixed: x")
        self.assertEqual((rc, self.done(em)[0], seen), (1, "needs_you", None))

    def test_broken_links_only_claude_can_look_into(self):
        self.assertEqual(self.broken("link")["can_fix"], "claude")
        rc, em = self.fix()                                     # and without Claude Code it says so
        self.assertRegex(em.final["summary"], r"^Not fixed: ffmpeg has broken library links \(with Claude Code installed, Fix it can look further\)")

    def test_a_claude_that_dies_leaves_what_rivet_did(self):
        self.broken("missing,link")
        exe = self.dir / "claude"
        exe.write_text("#!/bin/sh\necho 'Please run /login'\nexit 1\n")
        exe.chmod(0o755)
        self.D.CLAUDE_CANDIDATES = [str(exe)]
        rc, em = self.fix()
        self.assertEqual(rc, 1)
        self.assertRegex(em.final["summary"], r"^Not fixed: ffmpeg has broken library links \(Claude Code is not logged in .*Done: installed x265\.$")

    def test_the_budget_is_exact_commands(self):
        self.assertEqual(OF.verbs_for(self.broken("service")), ["state", "logs", "restart-services", "link", "install-missing"])
        self.world.unlink()
        self.assertEqual(OF.verbs_for(self.broken("", brew="partial"))[2], "retry")
        self.assertTrue(set(MF.VERBS) <= set(OF.MUTATING))

    def test_the_dry_run_passes_and_sends_nothing(self):
        self.collect()
        em = T.Em()
        self.D.CLAUDE_CANDIDATES = [str(BACKEND / "rivet_apply.py")]                   # any file: it is never run
        rc = OF.run(em, BREW, self.state(), dry=True)
        self.assertEqual((rc, em.final["other"]["result"], self.traffic()), (0, "dry_run", []), em.final)


class ItStays(Base):
    """A problem is never hidden while it is there (2026-12-27 i, second part): the next checks keep it."""

    def test_the_next_check_keeps_the_problem_and_its_button(self):
        self.broken("service")
        self.log.write_text("")
        for _ in range(3):
            row = self.check()
            self.assertEqual((row["status"], row["can_fix"], row["action"]), ("updated", "steps", None))
            self.assertIn("postgresql@17 is not running any more (it says error)", row["after_check"]["problems"][0])
        self.assertEqual(self.writes(), [])                    # a check only looks
        rc, em = self.fix()
        self.assertEqual((rc, self.done(em)[0]), (0, "fixed"))
        self.assertIsNone(self.check())                        # clean and nothing behind: no row

    def test_put_right_at_the_machine_it_goes_by_itself(self):
        self.broken("service,unlinked,missing,link")
        self.assertEqual(len(self.check()["after_check"]["problems"]), 4)
        row = self.check(FAKE_SSH_AFTER="unlinked")
        self.assertEqual((len(row["after_check"]["problems"]), row["after_check"]["fix"]["link"]), (1, ["gh"]))
        self.assertIsNone(self.check(FAKE_SSH_AFTER=""))

    def test_a_silent_machine_keeps_it_without_a_button(self):
        self.broken("service")
        for _ in range(2):
            row = self.check(FAKE_SSH_DOWN="laptop")
            self.assertIn("postgresql@17", row["after_check"]["problems"][0])
            self.assertTrue(row["as_of"])
            self.assertNotIn("can_fix", row)
        self.assertRegex(OF.refusal(row, BREW), "did not answer at the last check")
        row = self.check(FAKE_SSH_DOWN="")
        self.assertEqual(row["can_fix"], "steps")
        self.assertNotIn("as_of", row)
        self.check(FAKE_SSH_DOWN="laptop")                     # longer than old rows are kept: still there
        doc = self.state()
        for i in doc["elsewhere"]["items"]:
            i["as_of"] = i["checked_at"] = "2026-11-01T09:00:00-05:00"
        MF.STATE_PATH.write_text(json.dumps(doc))
        self.assertIn("postgresql@17", self.check()["after_check"]["problems"][0])

    def test_a_look_that_is_cut_off_calls_nothing_right(self):
        self.broken("service")
        os.environ["FAKE_SSH_AFTER"] = ""
        self.assertIn("postgresql@17", self.check(FAKE_SSH_FIX="nolook")["after_check"]["problems"][0])
        self.assertIsNone(self.check(FAKE_SSH_FIX=""))

    def test_a_row_with_new_packages_carries_it_too(self):
        self.broken("service")
        world = json.loads(self.world.read_text())
        world["brew_done"].remove("jq")
        self.world.write_text(json.dumps(world))
        row = self.check()
        self.assertEqual((row["status"], row["action"], row["count"], row["can_fix"]), ("ok", "update", 1, "steps"))
        # updating the rest does not lose it either: the service did not run before THIS update
        os.environ["FAKE_SSH_BREW"] = "ok"
        self.apply(BREW)
        row = self.row(BREW)
        self.assertEqual((row["can_fix"], row["after_check"]["ok"], len(row["after_check"]["problems"])), ("steps", False, 1))

    def test_an_update_that_fails_keeps_it(self):
        self.broken("service")
        world = json.loads(self.world.read_text())
        world["brew_done"].remove("jq")
        self.world.write_text(json.dumps(world))
        self.check()
        os.environ["FAKE_SSH_BREW"] = "fail"
        self.apply(BREW)
        self.assertIn("postgresql@17", self.row(BREW)["after_check"]["problems"][0])
        self.assertEqual(self.row(BREW)["can_fix"], "steps")

    def test_a_service_on_the_old_version_until_it_is_restarted(self):
        self.broken("oldservice")
        ac = self.row(BREW)["after_check"]
        ac["fix"]["since"] = MF._dt.datetime.fromtimestamp(time.time() - 3600).astimezone().isoformat()
        self.tamper(BREW, after_check=ac)
        row = self.check()
        self.assertEqual((row["can_fix"], row["after_check"]["ok"], len(row["after_check"]["notes"])), ("steps", True, 1))
        self.assertIsNone(self.check(FAKE_SSH_FIX="byhand"))   # its process is younger than the update

    def test_a_service_that_was_uninstalled_is_no_problem(self):
        self.broken("service")
        self.assertIsNone(self.check(FAKE_SSH_FIX="removed"))

    def test_a_root_service_stays_without_a_button(self):
        self.broken("service,rootservice")
        row = self.check(FAKE_SSH_FIX="root")
        self.assertNotIn("can_fix", row)
        self.assertIn("needs you at MacBook", row["after_check"]["problems"][0])
        self.assertIsNone(self.check(FAKE_SSH_AFTER=""))

    def test_where_a_file_went_is_still_there(self):
        self.broken("service,unlinked")
        self.fix(FAKE_SSH_FIX="stubborn")
        self.assertIn("moved-by-rivet", self.check()["after_check"]["did"][0])

    def test_switched_off_it_is_shown_and_not_offered(self):
        self.broken("service")
        self.config(apply=False)
        row = self.check()
        self.assertIn("postgresql@17", row["after_check"]["problems"][0])
        self.assertNotIn("can_fix", row)

    def dead(self, *stories, remove="ok", after="service"):
        """An update that left a service down, and then only packages that can only be removed."""
        self.broken(after)
        return self.check(FAKE_SSH_OLD=",".join((*stories, "only")), FAKE_SSH_REMOVE=remove)

    def remove(self, package="cask:rar"):
        em = T.Em()
        return MF.EA.run(em, BREW, self.state(), remove=True, package=package, confirmed=True), em

    def test_a_row_that_would_be_hidden_stays_for_its_problem(self):
        for apply, stories in ((True, ("needed",)), (False, ("leftover", "rar"))):
            with self.subTest(apply=apply):
                self.tearDown(), self.setUp()
                self.broken("service")
                self.config(apply=apply)
                for _ in range(2):
                    row = self.check(FAKE_SSH_OLD=",".join((*stories, "only")))
                    self.assertIn("postgresql@17 is not running", row["after_check"]["problems"][0])
                    self.assertEqual((row["status"], row.get("can_fix"), row["members"]), ("updated", "steps" if apply else None, []))
                self.assertIsNone(self.check(FAKE_SSH_AFTER=""))       # gone, and with it the row

    def test_a_clean_up_row_that_is_hidden_later_drops_its_words(self):
        row = self.dead("leftover")
        self.assertEqual((row["badge"], row["button"], row["can_fix"]), ("cleanup", "Clean up", "steps"))
        row = self.check(FAKE_SSH_OLD="")                      # somebody removed them there
        self.assertEqual((row["status"], row["can_fix"]), ("updated", "steps"))
        self.assertFalse({"badge", "summary", "button", "stuck_count"} & set(row), row)

    def test_clean_up_and_remove_keep_it(self):
        for name in ("clean up", "remove"):
            with self.subTest(name):
                self.tearDown(), self.setUp()
                self.dead("leftover" if name == "clean up" else "rar")
                rc = self.apply(BREW)[0] if name == "clean up" else self.remove()[0]
                row = self.row(BREW)
                self.assertEqual((rc, row["status"], row["badge"], row["can_fix"]), (0, "updated", "done", "steps"))
                self.assertIn("postgresql@17 is not running", row["after_check"]["problems"][0])
                self.assertEqual(self.check()["can_fix"], "steps")
                self.assertEqual(self.done(self.fix()[1])[0], "fixed")
                self.assertIsNone(self.check())

    def test_a_remove_that_fails_keeps_it_and_adds_no_other_fix(self):
        for story in ("error", "password"):
            with self.subTest(story):
                self.tearDown(), self.setUp()
                self.dead("rar", remove=story)
                self.assertEqual(self.remove()[0], 1)
                row = self.row(BREW)
                self.assertEqual((row["status"], row["can_fix"], len(row["after_check"]["problems"])), ("ok", "steps", 1))
                self.assertNotIn("last_run", self.check())     # its line was about the Remove, not about the problem

    def test_what_can_only_be_removed_is_never_for_claude(self):
        self.broken("")
        for story, go in (("rar", self.remove), ("leftover", lambda: self.apply(BREW))):
            self.check(FAKE_SSH_OLD=story + ",only", FAKE_SSH_REMOVE="error")
            self.assertEqual(go()[0], 1)
            self.assertNotIn("can_fix", self.row(BREW), story)
        row = {"id": BREW, "source": "machine", "status": "ok", "last_run": {"result": "failed"}, "members": [{"name": "jq"}]}
        self.assertEqual(MF.retriable(row), ["jq"])
        self.assertEqual(MF.retriable(dict(row, last_run={"result": "failed", "package": "cask:rar"})), [])
        for extra in ({"disabled": "x"}, {"leftover": True}, {"stuck": MA.DISABLED}, {"stuck": "Homebrew disabled it"}):
            self.assertEqual(MF.retriable(dict(row, members=[dict(name="jq", **extra)])), [], extra)

    def test_a_clean_update_costs_no_extra_look(self):
        self.broken("")
        self.assertIsNone(self.check())
        self.assertEqual(sum(1 for x in self.traffic() if " laptop " in x and "-G" not in x), 1)

    def test_a_debian_unit_stays_until_it_no_longer_fails(self):
        os.environ.update(FAKE_SSH_AFTER="unit")
        self.collect()
        self.apply(APT)
        get = lambda: next((i for i in self.state()["elsewhere"]["items"] if i["id"] == APT), None)      # noqa: E731
        self.check()
        self.assertEqual((get()["status"], get()["after_check"]["problems"]), ("updated", ["the unit docker.service failed after the update"]))
        self.assertNotIn("can_fix", get())
        self.check(FAKE_SSH_UP="")
        self.assertEqual(len(get()["after_check"]["problems"]), 1)
        self.check(FAKE_SSH_UP="nas", FAKE_SSH_AFTER="")
        self.assertIsNone(get())

    def test_ages(self):
        self.assertEqual([MF._age(x) for x in ("14-22:53:32", "01:02:03", "00:07", "?")], [1292012, 3723, 7, None])


class TheLinkScript(unittest.TestCase):
    """LINK_SCRIPT run for real: sh, a scratch Homebrew prefix, and a stub brew that links the way
    Homebrew does (its dry run lists `path` or `path -> target`; a link over a file fails)."""

    BREW = r'''#!/bin/bash
P=%s
case "$1" in
  --prefix) echo "$P"; exit;;
  link) ;;
  *) echo "unexpected: $*" >&2; exit 9;;
esac
echo "$*" >> "$P/calls"
shopt -s nullglob
dry=; for a in "$@"; do [ "$a" = --dry-run ] && dry=1; done
f="${@: -1}"; k=$(echo "$P"/Cellar/"$f"/*)
[ -n "$dry" ] && echo "Would remove:"
for s in "$k"/bin/* "$k"/share/*; do
  d="$P/${s#"$k"/}"
  if [ -n "$dry" ]; then
    if [ -L "$d" ]; then echo "$d -> $(readlink -f "$d")"; elif [ -e "$d" ]; then echo "$d"; fi
  else
    if [ -e "$d" ]; then echo "Error: Could not symlink ${s#"$k"/}"; exit 1; fi
    [ -e "$P/refuse" ] && { echo "Error: nope"; exit 1; }
    ln -sf "$s" "$d"
  fi
done
[ -n "$dry" ] || echo "Linking... done"
'''

    def setUp(self):
        self.d = Path(tempfile.mkdtemp(dir=SCRATCH))
        self.p, self.home = self.d / "homebrew", self.d / "home me"          # a space, on purpose
        for x in ("bin", "share", "Cellar/gh/2.83.1/bin", "Cellar/gh/2.83.1/share", "Cellar/other/1/bin"):
            (self.p / x).mkdir(parents=True)
        self.home.mkdir()
        (self.p / "Cellar/gh/2.83.1/bin/gh").write_text("new gh")
        (self.p / "Cellar/gh/2.83.1/share/gh.1").write_text("new man")
        (self.p / "Cellar/other/1/bin/gh").write_text("other gh")
        self.tools = self.d / "tools"
        self.tools.mkdir()
        (self.tools / "brew").write_text(self.BREW % shlex.quote(str(self.p)))
        (self.tools / "brew").chmod(0o755)

    def run_it(self, *args):
        out = []
        for sh in ("bash", "dash"):
            if out or not T.MA.shutil.which(sh):
                continue
            line = MA.ssh_argv("ssh", "h", MF.LINK_SCRIPT, list(args))[-1]             # quoted as it travels
            cp = subprocess.run([sh, "-c", line], capture_output=True, text=True,
                                env={"PATH": f"{self.tools}:/usr/bin:/bin", "HOME": str(self.home)})
            out.append((cp.returncode, cp.stdout, cp.stderr))
        return out[0]

    def moved(self):
        return sorted(str(x.relative_to(self.home)) for x in self.home.rglob("*") if x.is_file() or x.is_symlink())

    def test_strays_are_kept_and_the_link_is_made(self):
        (self.p / "bin/gh").write_text("old stand-alone gh")
        (self.p / "share/gh.1").symlink_to(self.d / "tools/brew")                      # a link to nothing of Homebrew's
        rc, out, err = self.run_it("gh")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual((self.p / "bin/gh").resolve(), (self.p / "Cellar/gh/2.83.1/bin/gh").resolve())
        self.assertEqual([re.sub(r"\d{4}-\d\d-\d\d-\d{6}", "D", x) for x in self.moved()],
                         ["moved-by-rivet/D/bin/gh", "moved-by-rivet/D/share/gh.1"])
        self.assertEqual((self.home / self.moved()[0]).read_text(), "old stand-alone gh")
        self.assertEqual(out.count("@@RIVET moved "), 2)

    def test_another_packages_file_stops_it_before_anything_moves(self):
        (self.p / "bin/gh").symlink_to("../Cellar/other/1/bin/gh")
        (self.p / "share/gh.1").write_text("stray")
        rc, out, _ = self.run_it("gh")
        self.assertEqual(rc, 3)
        self.assertIn(f"@@RIVET owned {self.p}/bin/gh=../Cellar/other/1/bin/gh", out)
        self.assertEqual((self.moved(), (self.p / "share/gh.1").read_text()), ([], "stray"))
        self.assertEqual((self.p / "calls").read_text(), "link --overwrite --dry-run -- gh\n")

    def test_an_app_or_a_folder_in_the_way_stops_it_too(self):
        app = self.d / "Tool.app/Contents"
        app.mkdir(parents=True)
        (app / "gh").write_text("x")
        (self.p / "bin/gh").symlink_to(app / "gh")
        self.assertEqual(self.run_it("gh")[0], 3)
        (self.p / "bin/gh").unlink()
        (self.p / "bin/gh").mkdir()
        self.assertEqual((self.run_it("gh")[0], self.moved()), (3, []))

    def test_a_link_that_still_fails_puts_the_files_back(self):
        (self.p / "bin/gh").write_text("old stand-alone gh")
        (self.p / "refuse").write_text("")
        rc, out, _ = self.run_it("gh")
        self.assertEqual(rc, 1)
        self.assertEqual(((self.p / "bin/gh").read_text(), self.moved()), ("old stand-alone gh", []))
        self.assertIn(f"@@RIVET back {self.p}/bin/gh", out)

    def test_nothing_in_the_way(self):
        rc, out, _ = self.run_it("gh")
        self.assertEqual((rc, self.moved(), "@@RIVET moved" in out), (0, [], False))
        self.assertFalse((self.home / "moved-by-rivet").exists())

    def test_every_script_parses_in_every_sh(self):
        for key, script in MF.SCRIPTS.items():
            for sh in ("bash", "dash"):
                if T.MA.shutil.which(sh):
                    self.assertEqual(subprocess.run([sh, "-n", "-c", script], capture_output=True).returncode, 0, (key, sh))


class WriteCommands(unittest.TestCase):
    """The complete list of what Fix it may start on another machine (as test_machines_apply's
    WriteCommands does for updates). A new command fails here until it is added on purpose."""

    WRITES = {'"$B" services restart "$n" 2>&1 </dev/null', '"$B" install --formula -- "$@" 2>&1 </dev/null',
              '"$B" link -- "$f" 2>&1 </dev/null', 'mkdir -p "$D/SUB"', 'mv -n "$p" "$D/$r"', 'mv -n "$D/$r" "$p"'}
    READS = {"export": None, "printf": None, "echo": None, "[": None, "exit": None, "tail": None, "ps": ("-axo",), "sleep": None, "set": ("-f",),
             "readlink": None, "dirname": None, "date": ("+%Y-%m-%d-%H%M%S",), "continue": None, "break": None, "command": ("-v",)}
    BREW_READS = ('"$B" --prefix', '"$B" services info --all --json', '"$B" services list --json', '"$B" missing', '"$B" linkage --test',
                  '"$B" link --overwrite --dry-run -- "$f"')

    def writes(self, script):
        reader = T.WriteCommands()
        reader.KEYWORDS = T.WriteCommands.KEYWORDS + ("elif",)
        out = set()
        for words in reader.segments(script.replace("${x%% -> *}", "PATH")):
            line = " ".join(words)
            if words[0] in self.READS and (self.READS[words[0]] is None or words[1] in self.READS[words[0]]):
                continue
            if not line.startswith(self.BREW_READS):
                out.add(line)
        return out

    def test_the_complete_list(self):
        got = {k: self.writes(s) for k, s in MF.SCRIPTS.items()}
        self.assertEqual(set().union(*got.values()), self.WRITES)
        self.assertEqual((got["fix-look"], got["fix-logs"]), (set(), set()))
        for key, s in MF.SCRIPTS.items():
            self.assertNotIn("'", s, key)
            self.assertIn("HOMEBREW_NO_INSTALLED_DEPENDENTS_CHECK=1", s)               # an install upgrades nothing else
            self.assertIn("HOMEBREW_NO_AUTOREMOVE=1", s)                               # ... and removes nothing

    def test_never_these(self):
        for key, s in MF.SCRIPTS.items():
            self.assertNotRegex(s, r"\b(rm|sudo|uninstall|remove|unlink|cleanup|autoremove|reinstall|reboot|shutdown|halt|launchctl|"
                                   r"softwareupdate|kill|dd|curl|wget|eval|force)\b", key)
            self.assertEqual(s.count("--overwrite"), s.count("--overwrite --dry-run"), key)
            files = re.findall(r"(?<![0-9&-])>\s*(\S+)", s.replace("2>&1", "").replace("2>/dev/null", "").replace("%% -> *", ""))
            self.assertEqual([f for f in files if f != "/dev/null"], [], key)

    def test_the_pin_catches_an_addition(self):
        for bad in ('"$B" uninstall x\n', "sudo reboot\n", 'mv "$p" /tmp\n', '"$B" link --overwrite -- "$f"\n', 'rm "$p"\n'):
            self.assertTrue(self.writes(bad) - self.WRITES, bad)


if __name__ == "__main__":
    unittest.main(verbosity=2)
