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
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_machines_apply as T  # noqa: E402  (sets the scratch state and config dirs)

import machines_apply as MA  # noqa: E402
import machines_fix as MF  # noqa: E402
import other_fix as OF  # noqa: E402

BREW, APT, BACKEND, SCRATCH = T.BREW, T.APT, T.BACKEND, T.SCRATCH
KEYS = ("FAKE_SSH_FIX", "RIVET_CLAUDE_BIN", "RIVET_FIX_CANNED", "RIVET_FIX_SESSION", "RIVET_FIX_TOOL_CMD")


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
        for k in KEYS:
            os.environ.pop(k, None)
        super().tearDown()

    def no_claude(self):
        self.D.CLAUDE_CANDIDATES = [str(SCRATCH / "no-claude-here")]
        self.D.shutil = type("S", (), {"which": staticmethod(lambda n: None if n == "claude" else self.which(n))})

    def broken(self, after, brew="ok", **laptop):
        """A real (fake) update that ends with something off."""
        os.environ.update(FAKE_SSH_AFTER=after, FAKE_SSH_BREW=brew)
        self.collect(**laptop)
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
        self.refused(T.MACOS, "never installs macOS or restarts another machine; it needs you at MacBook")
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

    def test_a_root_service_needs_the_password(self):
        self.broken("service")
        rc, em = self.fix(FAKE_SSH_FIX="root")
        self.assertEqual((rc, self.done(em)[0], em.final["other"]["needs_password"]), (1, "needs_you", True))
        self.assertEqual(self.writes(), [])
        run = self.row(BREW)["last_run"]
        self.assertEqual((run["result"], run["needs_password"], run["note"]),
                         ("needs_you", True, "postgresql@17 on MacBook needs the password of MacBook"))
        self.assertNotIn("can_fix", self.row(BREW))

    def test_an_install_that_asks_for_the_password(self):
        self.broken("missing")
        rc, em = self.fix(FAKE_SSH_FIX="password")
        self.assertEqual((rc, em.final["other"].get("needs_password"), self.done(em)[0]), (1, True, "needs_you"), em.final)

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
    READS = {"export": None, "printf": None, "echo": None, "[": None, "exit": None, "tail": None, "sleep": None, "set": ("-f",),
             "readlink": None, "dirname": None, "date": ("+%Y-%m-%d-%H%M%S",), "continue": None, "break": None, "command": ("-v",)}
    BREW_READS = ('"$B" --prefix', '"$B" services list --json', '"$B" missing', '"$B" linkage --test',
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
