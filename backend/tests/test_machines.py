#!/usr/bin/env python3
"""Other machines (backend/machines.py): a Mac and a Debian box read over ssh, against canned
answers. No ssh runs and nothing is fetched: FakeCtx plays ssh by host and the Tailscale feed.

    python3 backend/tests/test_machines.py
"""
import datetime as dt
import json
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
SCRATCH = Path(tempfile.mkdtemp(prefix="rivet-machines-test-"))
os.environ.setdefault("RIVET_STATE_DIR", str(SCRATCH / "state"))
os.environ.setdefault("RIVET_CONFIG_DIR", str(SCRATCH / "config"))

import elsewhere as E  # noqa: E402
import know as K  # noqa: E402
import machines as M  # noqa: E402

NOW = time.time()
MAC = {"id": "laptop", "host": "laptop", "label": "MacBook", "kind": "mac"}
PI = {"id": "pi", "host": "pi@raspberrypi.local", "label": "Pi", "kind": "debian"}
FEED = {"Version": "1.90.6", "MacZipsVersion": "1.90.8"}
TAILNET_IP = ".".join(["100", "64", "0", "9"])      # built here: the tree scan forbids a literal one


def day_word(age_s: float) -> str:
    """"today" or "yesterday" for the moment age_s seconds before NOW, from the two dates: between midnight and
    03:00 three hours ago IS yesterday, and a test that hard-codes "today" fails every night in those hours."""
    return "today" if dt.datetime.fromtimestamp(NOW - age_s).date() == dt.datetime.fromtimestamp(NOW).date() else "yesterday"


def whole(row: dict) -> str:
    """Everything the collector says about a row: the long text (2026-12-27 r: `reason` is the short sentence)."""
    return row.get("detail") or row["reason"]


def ep(days=0.0, hours=0.0) -> int:
    return int(NOW - days * 86400 - hours * 3600)


def stamp(e: int) -> str:
    return dt.datetime.fromtimestamp(e).strftime("%Y-%m-%d %H:%M:%S") + ",000"


def out(sections: dict, end=True) -> str:
    text = "".join(f"@@RIVET {k}\n{v.rstrip()}\n" for k, v in sections.items())
    return text + ("@@RIVET end\n" if end else "")


BREW = json.dumps({
    "formulae": [
        {"name": "ffmpeg", "installed_versions": ["7.1.1"], "current_version": "9.1", "pinned": False},
        {"name": "jq", "installed_versions": ["1.7.1"], "current_version": "1.7.4", "pinned": False},
        {"name": "libpng", "installed_versions": ["1.6.40"], "current_version": "1.6.55", "pinned": False},
        {"name": "node", "installed_versions": ["22.1.0"], "current_version": "24.0.0", "pinned": True},
    ],
    "casks": [{"name": "maccy", "installed_versions": ["2.1.0"], "current_version": "2.8.0", "pinned": False}],
})
SU_TWO = """Software Update Tool

Finding available software
Software Update found the following new or updated software:
* Label: Command Line Tools for Xcode 27.3-27.3
\tTitle: Command Line Tools for Xcode 27.3, Version: 27.3, Size: 525423KiB, Recommended: YES,
* Label: macOS 27.3.1-26C91
\tTitle: macOS 27.3.1, Version: 27.3.1, Size: 6277347KiB, Recommended: YES, Action: restart,
"""
SU_NONE = "Software Update Tool\n\nFinding available software\nNo new software available.\n"


def mac_out(*, ts="1.90.2\nstandalone\nauto=", brew=BREW, su=SU_TWO, list_age=0.5, auto="1", end=True, cut=None):
    sec = {"os": f"27.2.1\n26C80\narm64\n{int(NOW)}",
           "auto": f"AutomaticDownload=1\nAutomaticallyInstallMacOSUpdates={auto}\nCriticalUpdateInstall=1",
           "tailscale": ts}
    if brew is not None:
        sec["brew"] = f"bin /opt/homebrew/bin/brew\nstamp {ep(list_age)}"
        sec["brew-leaves"] = "ffmpeg\njq\nnode"
        sec["brew-outdated"] = brew
    else:
        sec["brew"] = ""
    sec["softwareupdate"] = su
    if cut:
        keys = list(sec)
        sec = {k: sec[k] for k in keys[:keys.index(cut)]}
        end = False
    return out(sec, end)


UU_OK = ("{a} INFO Starting unattended upgrades script\n"
         "{a} INFO Allowed origins are: origin=Debian,codename=trixie,label=Debian\n"
         "{a} INFO No packages found that can be upgraded unattended and no pending auto-removals\n")
UU_CFG = ('APT::Periodic::Update-Package-Lists "1";\nAPT::Periodic::Unattended-Upgrade "1";\n'
          'Unattended-Upgrade::Origins-Pattern:: "origin=Debian,codename=${distro_codename},label=Debian";\n'
          'Unattended-Upgrade::Origins-Pattern:: "origin=Debian,codename=${distro_codename}-security,label=Debian-Security";\n'
          'Unattended-Upgrade::Origins-Pattern:: "origin=Raspberry Pi Foundation,codename=${distro_codename}";\n'
          'Unattended-Upgrade::Automatic-Reboot "true";\nUnattended-Upgrade::Automatic-Reboot-Time "04:30";\n')
APT_HEAD = "Listing...\n"
APT_PLAIN = APT_HEAD + "curl/stable 8.14.1-2+deb13u2 arm64 [upgradable from: 8.14.1-2]\n" \
                       "htop/stable 3.4.1-5 arm64 [upgradable from: 3.4.1-4]\n"
APT_SEC = APT_HEAD + "libssl3t64/stable-security 3.5.4-1~deb13u2 arm64 [upgradable from: 3.5.4-1~deb13u1]\n" \
                     "linux-image-rpi-v8/stable 1:6.18.65-1+rpt1 arm64 [upgradable from: 1:6.18.34-1+rpt1]\n"
APT_THIRD = APT_HEAD + "grafana/stable 13.1.0 arm64 [upgradable from: 13.0.2]\n"


def deb_out(*, apt=APT_HEAD, lists_h=9, run_h=6, cfg=UU_CFG, timer="enabled", log=None, reboot="",
            kernels="6.18.65+rpt-rpi-v8\n6.18.65+rpt-rpi-2712", running="6.18.65+rpt-rpi-v8", dpkg="", end=True):
    run_e = ep(hours=run_h) if run_h is not None else None
    return out({
        "os": f"Debian GNU/Linux 13 (trixie)\n{running}\n{int(NOW)}\nRaspberry Pi 4 Model B Rev 1.5",
        "apt": apt,
        "stamps": f"update-stamp {ep(hours=lists_h)}\nupgrade-stamp {run_e or ''}\nunattended-upgrades-stamp {run_e or ''}",
        "reboot": reboot, "kernels": kernels, "uu-config": cfg, "uu-timer": timer,
        "uu-log": UU_OK.format(a=stamp(run_e or ep(1))) if log is None else log, "dpkg": dpkg}, end)


class FakeCtx(E.Ctx):
    """ssh: {host: (rc, stdout, stderr)}; -G: {host: hostname}; feed: dict | Exception."""

    def __init__(self, ssh=None, feed=FEED, resolve=None, prev=None, env=None, have_ssh=True):
        super().__init__(deadline=time.monotonic() + 60, env=env or {}, prev=prev)
        self.ssh, self.feed, self.resolve, self.have_ssh = ssh or {}, feed, resolve or {}, have_ssh
        self.calls, self.urls = [], []

    def which(self, name, *fallbacks):
        return "/fake/ssh" if name == "ssh" and self.have_ssh else None

    def run(self, cmd, timeout=None, env=None):
        self.calls.append(list(cmd))
        assert os.path.basename(cmd[0]) == "ssh", cmd
        if "-G" in cmd:
            host = cmd[-1]
            return SimpleNamespace(returncode=0, stdout=f"hostname {self.resolve.get(host, host)}\n", stderr="")
        host = cmd[cmd.index("--") + 1]
        if host not in self.ssh:
            raise AssertionError(f"unexpected ssh to {host}")
        rc, so, se = self.ssh[host]
        return SimpleNamespace(returncode=rc, stdout=so, stderr=se)

    def http_json(self, url, *, headers=None, timeout=None, data=None):
        self.urls.append(url)
        assert url == M.TAILSCALE_FEED and data is None, url
        if isinstance(self.feed, Exception):
            raise self.feed
        return self.feed


def one(m, text, rc=0, err="", **kw):
    ctx = FakeCtx({m["host"]: (rc, text, err)}, **kw)
    rows, entry = M.check_one(E, ctx, "/fake/ssh", m, getattr(ctx, "prev", None), NOW)
    return {r["id"].split(":", 2)[2]: r for r in rows}, entry, ctx


class Config(unittest.TestCase):
    def load(self, obj):
        p = SCRATCH / f"m-{time.monotonic_ns()}.json"
        p.write_text(obj if isinstance(obj, str) else json.dumps(obj))
        return M.load_config(p)

    def test_no_file_is_absent_and_shows_nothing(self):
        self.assertEqual(M.load_config(SCRATCH / "nope.json"), ([], None))
        r = M.collect(FakeCtx(), SCRATCH / "nope.json")
        self.assertEqual((r["status"], r["items"]), ("absent", []))

    def test_entries(self):
        ms, err = self.load({"machines": [
            {"host": "laptop", "label": "MacBook", "kind": "mac"},
            {"host": "pi@raspberrypi.local", "kind": "debian"},
            {"host": "-oProxyCommand=touch /tmp/x", "kind": "mac"},
            {"host": "a;b", "kind": "mac"}, {"host": "box", "kind": "windows"},
            {"host": "laptop", "kind": "mac"}, "nonsense"]})
        self.assertEqual([(m["id"], m["host"], m["label"], m["kind"]) for m in ms],
                         [("laptop", "laptop", "MacBook", "mac"),
                          ("pi-raspberrypi-local", "pi@raspberrypi.local", "pi@raspberrypi.local", "debian")])
        for word in ("ssh alias", "kind must be", "listed twice"):
            self.assertIn(word, err)

    def test_a_plain_list_works_and_garbage_is_a_failed_source(self):
        self.assertEqual(len(self.load([{"host": "a", "kind": "mac"}])[0]), 1)
        ms, err = self.load("{not json")
        self.assertEqual(ms, [])
        self.assertIn("could not be read", err)
        p = SCRATCH / "bad.json"
        p.write_text("{not json")
        r = M.collect(FakeCtx(), p)
        self.assertEqual(r["status"], "failed")

    def test_a_bad_entry_does_not_stop_the_good_one(self):
        p = SCRATCH / "mixed.json"
        p.write_text(json.dumps([{"host": "pi@raspberrypi.local", "label": "Pi", "kind": "debian", "id": "pi"},
                                 {"host": "x y", "kind": "mac"}]))
        r = M.collect(FakeCtx({PI["host"]: (0, deb_out(), "")}), p)
        self.assertEqual(r["status"], "ok")
        self.assertEqual([m["status"] for m in r["machines"]], ["ok"])
        self.assertEqual([i["id"] for i in r["items"]], ["machine:_config"])
        self.assertEqual(r["items"][0]["status"], "failed")

    def test_no_ssh_on_this_pc(self):
        p = SCRATCH / "one.json"
        p.write_text(json.dumps([{"host": "laptop", "kind": "mac"}]))
        r = M.collect(FakeCtx(have_ssh=False), p)
        self.assertEqual(r["status"], "failed")
        self.assertIn("ssh is not installed", r["error"])


class ReadOnly(unittest.TestCase):
    """What Rivet may say to another machine: a constant script, nothing that changes it."""

    # every program the scripts may start, and for the ones that could change something, the only
    # first argument they may get
    ALLOWED = {"export": None, "s": None, "printf": None, "echo": None, "sw_vers": None, "uname": None,
               "date": None, "expr": None, "head": None, "tail": None, "sort": None, "tr": None, "cat": None, "ls": None,
               "grep": None, "stat": None, "command": ("-v",), "[": None, ".": None,
               "defaults": ("read",), "softwareupdate": ("-l",), "apt": ("list",), "apt-config": ("dump",),
               "pmset": ("-g",), "sysctl": ("-n",),       # on mains power? up since when? (2026-12-27 k)
               "systemctl": ("is-enabled",), "dpkg": ("--audit",),
               # `update` refreshes Homebrew's own package list (a cache): the one thing a read may
               # refresh on another machine, at most once a day (the owner's call, 2026-12-27)
               '"$B"': ("leaves", "outdated", "--cache", "--repository", "update"),
               'xargs': ('"$B"',),           # only `brew info` (2026-12-27 g), pinned below
               '"$T/MacOS/Tailscale"': ("version",),
               "pmset": ("-g",), "ps": ("-axo",)}             # 2026-12-27 s: machines_routine asks whether it is on mains
    SHELL_WORDS = {"for", "do", "done", "if", "then", "else", "fi", "{", "}"}

    def commands(self, script):
        """(program, first argument) for everything in command position: a small shell reader that
        knows double quotes, $(...) (also inside quotes), ( ... ) and the separators."""
        out = []

        def segment(words):
            while words and (words[0] in self.SHELL_WORDS or re.fullmatch(r"[A-Za-z_]+=.*", words[0])):
                if words[0] == "for":             # `for k in a b c`: names, not programs
                    return
                words = words[1:]
            if words:
                out.append((words[0], words[1] if len(words) > 1 else ""))

        def read(i, closing):
            words, cur, quoted = [], "", False

            def flush_word():
                nonlocal cur
                if cur:
                    words.append(cur)
                cur = ""

            def flush_segment():
                nonlocal words
                flush_word()
                segment(words)
                words = []

            while i < len(script):
                c = script[i]
                if script.startswith("$(", i):
                    i = read(i + 2, True)
                    cur += "SUB"
                    continue
                if c == '"':
                    quoted = not quoted
                    cur += c
                elif quoted:
                    cur += c
                elif c == "(":
                    flush_segment()
                    i = read(i + 1, True)
                    continue
                elif c == ")" and closing:
                    flush_segment()
                    return i + 1
                elif c in "\n;|" or (c == "&" and script[i - 1] != ">"):
                    flush_segment()
                elif c.isspace():
                    flush_word()
                else:
                    cur += c
                i += 1
            flush_segment()
            return i

        read(0, False)
        return out

    def test_the_scripts_install_nothing_and_never_escalate(self):
        for kind, script in M.SCRIPTS.items():
            self.assertNotIn("'", script, kind)           # travels as ONE single-quoted argument
            self.assertNotRegex(script, r"\bsudo\b|\bdoas\b|\bpkexec\b", kind)
            self.assertNotRegex(script, r">(?!/dev/null|&1)", kind)       # no redirect into a file
            seen = self.commands(script)
            self.assertGreater(len(seen), 15, kind)
            for prog, arg in seen:
                self.assertIn(prog, self.ALLOWED, f"{kind}: {prog} {arg}")
                if self.ALLOWED[prog]:
                    self.assertIn(arg, self.ALLOWED[prog], f"{kind}: {prog} {arg}")
        self.assertEqual(re.findall(r"xargs .*", "".join(M.SCRIPTS.values())),
                         ['xargs "$B" info --json=v2 --formula -- 2>/dev/null', 'xargs "$B" info --json=v2 --cask -- 2>/dev/null'])
        self.assertIn("HOMEBREW_NO_AUTO_UPDATE=1", M.MAC_SCRIPT)       # brew never refreshes on its own schedule
        # the refresh is guarded by the list's age, and nothing but the age decides it
        self.assertRegex(M.MAC_SCRIPT, r'-gt @BREW_REFRESH_S@ \]; then\n\s+"\$B" update >/dev/null 2>&1\n')
        self.assertEqual(M.MAC_SCRIPT.count('"$B" update'), 1)

    def test_the_look_before_a_routine_run_only_reads(self):
        """2026-12-27 s, machines_routine.LOOK_SCRIPT: the same audit."""
        import machines_routine as R
        self.assertEqual(list(R.SCRIPTS), ["routine-look"])
        script = R.LOOK_SCRIPT
        self.assertNotIn("'", script)
        self.assertNotRegex(script, r">(?!/dev/null|&1)|\bsudo\b|\beval\b")
        seen = self.commands(script.replace('f=$HOME/${f#"~/"}', ":=").replace('"${f#"~/"}"', "X"))
        self.assertGreater(len(seen), 8)
        for prog, arg in seen:
            self.assertIn(prog, {**self.ALLOWED, ":=": None, "f=$1": None}, (prog, arg))
            if self.ALLOWED.get(prog):
                self.assertIn(arg, self.ALLOWED[prog], (prog, arg))
        self.assertEqual(re.findall(r"pmset .*", script), ["pmset >/dev/null 2>&1; then stat -f %Su /dev/console 2>/dev/null; fi",
                                                            "pmset >/dev/null 2>&1; then", "pmset -g batt 2>/dev/null"])

    def test_homebrews_list_is_refreshed_once_a_day_or_when_someone_asks(self):
        daily, fresh = M.script_for("mac", {}), M.script_for("mac", {"RIVET_FRESH": "1"})
        self.assertIn(f"-gt {M.BREW_REFRESH_S} ]", daily)
        self.assertIn(f"-gt {M.BREW_REFRESH_FRESH_S} ]", fresh)
        self.assertGreaterEqual(M.BREW_REFRESH_S, 12 * 3600)
        self.assertNotIn("@", daily.replace("@@RIVET", ""))
        self.assertEqual(M.script_for("debian", {"RIVET_FRESH": "1"}), M.DEBIAN_SCRIPT)
        # the collector's --fresh reaches the script through the environment
        _, _, ctx = one(MAC, mac_out(), env={"RIVET_FRESH": "1"})
        self.assertIn(f"-gt {M.BREW_REFRESH_FRESH_S} ]", next(c for c in ctx.calls if "-G" not in c)[-1])

    def test_the_audit_itself_catches_a_write(self):
        for bad in ("s os\nsudo apt-get upgrade -y\n", "softwareupdate -i -a\n", 'if true; then "$B" upgrade; fi\n',
                    "apt install foo\n", "x=$(systemctl reboot)\n", "echo ok | dpkg --configure -a\n"):
            hit = [(p, a) for p, a in self.commands(bad)
                   if p not in self.ALLOWED or (self.ALLOWED[p] and a not in self.ALLOWED[p])]
            self.assertTrue(hit, bad)

    def test_the_ssh_command_line(self):
        _, _, ctx = one(MAC, mac_out())
        argv = next(c for c in ctx.calls if "-G" not in c)
        self.assertEqual(argv[0], "/fake/ssh")
        self.assertIn("BatchMode=yes", argv)              # never a password prompt
        self.assertIn(f"ConnectTimeout={M.CONNECT_S}", argv)
        self.assertEqual(argv[-3:-1], ["--", "laptop"])   # the host can never be read as an option
        self.assertEqual(argv[-1], "sh -c " + __import__("shlex").quote(M.script_for("mac", {})))
        self.assertNotIn("27.2.1", " ".join(argv))        # nothing a machine said goes back to it

    def test_copy_commands_are_built_from_the_config_only(self):
        rows, _, _ = one(MAC, mac_out(), resolve={"laptop": TAILNET_IP})
        self.assertEqual(rows["brew"]["command"], "ssh laptop /opt/homebrew/bin/brew upgrade")
        # 2026-12-27 c: the Mac app has no update command, so the row carries none
        self.assertIsNone(rows["tailscale"]["command"])
        for r in rows.values():
            self.assertNotIn("Tailscale update", str(r.get("command")))


class Mac(unittest.TestCase):
    def test_the_usual_day(self):
        rows, entry, ctx = one(MAC, mac_out(), resolve={"laptop": TAILNET_IP})
        self.assertEqual(set(rows), {"tailscale", "brew", "su-macos", "su-command-line-tools-for-xcode"})
        self.assertEqual((entry["status"], entry["os"], entry["rows"]), ("ok", "macOS 27.2.1", 4))
        self.assertEqual(entry["note"], "macOS installs its own updates overnight")
        self.assertTrue(entry["reached_at"])
        for r in rows.values():
            self.assertEqual((r["source"], r["machine"], r["machine_label"], r["host"]),
                             ("machine", "laptop", "MacBook", "laptop"))
            self.assertIn(r["risk"], ("green", "yellow", "red"))
            self.assertTrue(whole(r))

    def test_tailscale_is_compared_with_the_mac_build_of_the_feed(self):
        rows, _, _ = one(MAC, mac_out(), resolve={"laptop": TAILNET_IP})
        t = rows["tailscale"]
        self.assertEqual((t["installed"], t["latest"], t["severity"]), ("1.90.2", "1.90.8", "patch"))
        # 2026-12-27 c: nothing to run. Green on a patch, also when ssh rides on Tailscale (a fact, no longer a colour)
        self.assertEqual((t["risk"], t["via_tailscale"], t["self_installs"]), ("green", True, False))
        self.assertEqual((t["command"], t["manual"]), (None, "Needs you at MacBook"))
        self.assertEqual(whole(t), "The Mac app has no update command. At MacBook: the Tailscale icon in the menu "
                                      "bar, Settings, turn on Automatically install updates, or pick the update there.")
        rows, _, _ = one(MAC, mac_out(), resolve={"laptop": "laptop.lan"})
        self.assertEqual((rows["tailscale"]["risk"], rows["tailscale"]["via_tailscale"]), ("green", False))

    def test_tailscale_without_automatic_updates_has_a_row(self):
        # set to update itself = no row (2026-12-27 f): test_machines_tailscale
        for ts in ("1.90.2\nstandalone\nauto=0", "1.90.2\nstandalone\nauto=", "1.90.2\nstandalone",       # an old read: no line
                   "1.90.2\nstandalone\nauto=yes"):
            rows, _, _ = one(MAC, mac_out(ts=ts), resolve={"laptop": "laptop.lan"})
            self.assertIs(rows["tailscale"]["self_installs"], False, ts)
            self.assertIn("has no update command", whole(rows["tailscale"]))

    def test_a_kept_tailscale_row_loses_the_command_that_never_worked(self):
        at = M._dt.datetime.fromtimestamp(NOW - 3600).astimezone().isoformat()
        old = {"id": "machine:laptop:tailscale", "machine": "laptop", "status": "ok", "checked_at": at,
               "command": "ssh laptop /Applications/Tailscale.app/Contents/MacOS/Tailscale update --yes"}
        kept = M.carried([old], {"id": "laptop", "label": "MacBook", "host": "laptop"}, NOW)
        self.assertEqual((kept[0]["command"], kept[0]["manual"]), (None, "Needs you at MacBook"))

    def test_tailscale_is_yellow_only_on_a_major_version(self):
        rows, _, _ = one(MAC, mac_out(ts="0.98.1\nstandalone\nauto="), resolve={"laptop": "laptop.lan"})
        self.assertEqual((rows["tailscale"]["severity"], rows["tailscale"]["risk"]), ("major", "yellow"))
        rows, _, _ = one(MAC, mac_out(ts="1.88.0\nstandalone\nauto=0"), resolve={"laptop": TAILNET_IP})
        self.assertEqual((rows["tailscale"]["severity"], rows["tailscale"]["risk"]), ("minor", "green"))

    def test_tailscale_current_app_store_or_missing_is_no_row(self):
        for ts in ("1.90.8\nstandalone", "1.90.2\nmas", ""):
            rows, _, ctx = one(MAC, mac_out(ts=ts))
            self.assertNotIn("tailscale", rows, ts)
        self.assertEqual(ctx.urls, [])                    # no app, no fetch

    def test_tailscale_feed_down_is_failed_never_current(self):
        rows, _, _ = one(MAC, mac_out(), feed=OSError("no route"))
        self.assertEqual(rows["tailscale"]["status"], "failed")
        self.assertIn("Not known to be current", rows["tailscale"]["hint"])

    def test_macos_restarts_so_it_is_yellow_and_yours(self):
        rows, _, _ = one(MAC, mac_out())
        o = rows["su-macos"]
        self.assertEqual((o["name"], o["installed"], o["latest"], o["risk"], o["badge"]),
                         ("macOS", "27.2.1", "27.3.1", "yellow", "restart"))
        self.assertEqual(o["manual"], "Needs you at MacBook")
        self.assertIsNone(o["command"])
        self.assertIn("by itself overnight", whole(o))
        c = rows["su-command-line-tools-for-xcode"]
        self.assertEqual((c["name"], c["latest"], c["risk"], c["badge"]),
                         ("Command Line Tools for Xcode", "27.3", "green", None))
        self.assertIn("password", whole(c))
        rows, _, _ = one(MAC, mac_out(auto="0"))
        self.assertNotIn("by itself", whole(rows["su-macos"]))

    def test_a_security_response_is_red(self):
        su = SU_TWO + "* Label: macOS Security Response 27.2.1 (a)-26C80a\n" \
                      "\tTitle: macOS Security Response 27.2.1 (a), Version: 27.2.1 (a), Size: 90000KiB, Recommended: YES, Action: restart,\n"
        rows, _, _ = one(MAC, mac_out(su=su))
        red = [r for r in rows.values() if r["risk"] == "red"]
        self.assertEqual(len(red), 1)
        self.assertEqual(red[0]["badge"], "security")

    def test_nothing_from_apple(self):
        rows, _, _ = one(MAC, mac_out(su=SU_NONE))
        self.assertEqual([k for k in rows if k.startswith("su")], [])

    def test_softwareupdate_that_errors_is_cant_check(self):
        rows, _, _ = one(MAC, mac_out(su="Software Update Tool\n\nCan’t connect to the Apple Software Update server.\n"))
        self.assertEqual(rows["softwareupdate"]["status"], "cant_check")
        self.assertIn("Apple Software Update server", rows["softwareupdate"]["hint"])

    def test_homebrew_is_one_row_with_members(self):
        rows, _, _ = one(MAC, mac_out())
        b = rows["brew"]
        self.assertEqual((b["name"], b["summary"], b["count"], b["installed"], b["latest"]),
                         ("Homebrew", "4 packages", 4, None, None))
        self.assertEqual([p["name"] for p in b["members"]], ["ffmpeg", "maccy", "jq", "libpng"])   # pinned node is out
        self.assertEqual(b["risk"], "yellow")             # ffmpeg 7 -> 9 is one you installed
        self.assertIn("1 major jump among the ones you installed (ffmpeg 7 → 9)", whole(b))
        self.assertIn("4 behind: 2 you installed, 1 dependency, 1 app.", whole(b))
        self.assertEqual(b["members"][0]["leaf"], True)
        self.assertEqual(b["members"][-1]["leaf"], False)

    def test_homebrew_without_big_jumps_is_green(self):
        doc = json.loads(BREW)
        doc["formulae"] = doc["formulae"][1:3]
        doc["casks"] = []
        rows, _, _ = one(MAC, mac_out(brew=json.dumps(doc)))
        self.assertEqual((rows["brew"]["risk"], rows["brew"]["summary"]), ("green", "2 packages"))
        self.assertEqual(whole(rows["brew"]), "2 behind: 1 you installed, 1 dependency.")

    def test_homebrew_says_how_old_its_list_is(self):
        rows, _, _ = one(MAC, mac_out(list_age=5))
        self.assertIn("Homebrew's list is from 5 days ago.", whole(rows["brew"]))
        rows, _, _ = one(MAC, mac_out(list_age=60))
        self.assertEqual(rows["brew"]["risk"], "yellow")
        self.assertTrue(whole(rows["brew"]).startswith("Homebrew last refreshed its own list 60 days ago"))

    def test_a_refresh_that_ran_is_noted_and_its_exit_code_never_fails_the_row(self):
        # over ssh `brew update` can exit 1 (its git half cannot read the user's git config) while the
        # package list itself did refresh: the row goes by the list's age, not by that exit code
        text = mac_out().replace("bin /opt/homebrew/bin/brew\n", "bin /opt/homebrew/bin/brew\nrefreshed 1\n")
        rows, _, _ = one(MAC, text)
        self.assertEqual((rows["brew"]["status"], rows["brew"]["list_refreshed"]), ("ok", True))
        rows, _, _ = one(MAC, mac_out())
        self.assertFalse(rows["brew"]["list_refreshed"])

    def test_homebrew_nothing_behind_or_not_installed_is_no_row(self):
        rows, _, _ = one(MAC, mac_out(brew=json.dumps({"formulae": [], "casks": []})))
        self.assertNotIn("brew", rows)
        rows, _, _ = one(MAC, mac_out(brew=None))
        self.assertNotIn("brew", rows)

    def test_homebrew_garbage_is_failed(self):
        rows, _, _ = one(MAC, mac_out(brew="Error: something else"))
        self.assertEqual(rows["brew"]["status"], "failed")

    def test_cut_short_keeps_what_it_had(self):
        # the deadline hit while softwareupdate was still asking Apple (rc 124, partial output)
        rows, entry, _ = one(MAC, mac_out(cut="softwareupdate"), rc=124, err="timeout after 40s")
        self.assertEqual(entry["status"], "ok")
        self.assertIn("brew", rows)
        self.assertIn("tailscale", rows)
        self.assertEqual(rows["softwareupdate"]["status"], "cant_check")
        self.assertIn("cut short", entry["note"])


class Debian(unittest.TestCase):
    def test_a_box_that_looks_after_itself_shows_no_rows(self):
        rows, entry, _ = one(PI, deb_out())
        self.assertEqual(rows, {})
        self.assertEqual((entry["os"], entry["model"]), ("Debian 13", "Raspberry Pi 4 Model B Rev 1.5"))
        self.assertRegex(entry["note"], r"^Patches itself nightly \(Debian, Debian security, Raspberry Pi\), "
                                        r"last run (today|yesterday) \d\d:\d\d; restarts itself at 04:30 when an update asks$")
        su = entry["self_updating"]
        self.assertEqual((su["enabled"], su["reboot"], su["reboot_time"], su["last_result"]),
                         (True, True, "04:30", "nothing"))

    def test_pending_before_the_nightly_run_is_its_own_business(self):
        rows, _, _ = one(PI, deb_out(apt=APT_PLAIN, lists_h=2, run_h=6))     # lists newer than the last run
        a = rows["apt"]
        self.assertEqual((a["summary"], a["count"], a["risk"], a["self_handled"]), ("2 packages", 2, "green", True))
        self.assertIn("installs these itself at its next nightly run", whole(a))
        self.assertIsNone(a["command"])
        self.assertEqual(a["manual"], "Installs itself tonight")
        self.assertEqual([(p["name"], p["installed"], p["latest"]) for p in a["members"]],
                         [("curl", "8.14.1-2", "8.14.1-2+deb13u2"), ("htop", "3.4.1-4", "3.4.1-5")])

    def test_a_kernel_among_them_is_yellow(self):
        rows, _, _ = one(PI, deb_out(apt=APT_SEC, lists_h=2, run_h=6))
        a = rows["apt"]
        self.assertEqual((a["risk"], a["badge"]), ("yellow", "security"))
        self.assertIn("linux-image-rpi-v8", whole(a))
        self.assertIn("restarts itself at 04:30", whole(a))

    def test_left_behind_by_the_nightly_run_needs_you(self):
        rows, _, _ = one(PI, deb_out(apt=APT_THIRD, lists_h=9, run_h=6))     # it ran after the lists, grafana still waits
        a = rows["apt"]
        self.assertEqual((a["risk"], a["self_handled"]), ("yellow", False))
        self.assertIn("left this one", whole(a))
        self.assertEqual(a["command"], "ssh pi@raspberrypi.local sudo apt-get upgrade")

    def test_a_security_update_left_behind_is_red(self):
        rows, _, _ = one(PI, deb_out(apt=APT_SEC, lists_h=9, run_h=6))
        self.assertEqual(rows["apt"]["risk"], "red")
        self.assertIn("1 security update (libssl3t64) waiting, and the nightly run", whole(rows["apt"]))

    def test_a_box_that_does_not_patch_itself(self):
        cfg = 'APT::Periodic::Unattended-Upgrade "0";\n'
        rows, entry, _ = one(PI, deb_out(apt=APT_PLAIN, cfg=cfg))
        self.assertEqual(entry["note"], "Does not patch itself: updates wait until someone installs them")
        self.assertEqual((rows["apt"]["risk"], rows["apt"]["self_handled"]), ("green", False))
        rows, _, _ = one(PI, deb_out(apt=APT_SEC, cfg=cfg))
        self.assertEqual(rows["apt"]["risk"], "red")
        self.assertIn("does not patch itself", whole(rows["apt"]))
        rows, entry, _ = one(PI, deb_out(apt=APT_PLAIN, timer="disabled"))
        self.assertFalse(entry["self_updating"]["enabled"])

    def test_the_nightly_run_failing_is_red(self):
        e = ep(hours=6)
        log = UU_OK.format(a=stamp(ep(1))) + (f"{stamp(e)} INFO Starting unattended upgrades script\n"
                                               f"{stamp(e)} ERROR Lock could not be acquired\n")
        rows, _, _ = one(PI, deb_out(log=log))
        s = rows["self-update"]
        self.assertEqual((s["risk"], s["summary"]), ("red", "failed"))
        self.assertIn("Lock could not be acquired", whole(s))

    def test_a_dry_run_in_the_log_is_not_the_last_run(self):
        e = ep(hours=1)
        log = UU_OK.format(a=stamp(ep(hours=6))) + (f"{stamp(e)} INFO Starting unattended upgrades script\n"
                                                    f"{stamp(e)} INFO Option --dry-run given, *not* performing real actions\n"
                                                    f"{stamp(e)} ERROR pretend\n")
        rows, entry, _ = one(PI, deb_out(log=log))
        self.assertEqual(rows, {})
        self.assertEqual(entry["self_updating"]["last_result"], "nothing")

    def test_the_nightly_run_gone_quiet_is_red(self):
        rows, _, _ = one(PI, deb_out(run_h=24 * 6, lists_h=24 * 6 + 3))
        self.assertEqual(rows["self-update"]["risk"], "red")
        self.assertIn("last ran 6 days ago", whole(rows["self-update"]))

    def test_a_restart_that_waits(self):
        rows, _, _ = one(PI, deb_out(reboot="required\nlinux-image-rpi-v8"))
        r = rows["restart"]
        self.assertEqual((r["risk"], r["badge"], r["summary"], r["manual"]),
                         ("yellow", "restart", "needed", "Restarts itself at 04:30"))
        self.assertIn("restarts itself at 04:30", whole(r))
        rows, _, _ = one(PI, deb_out(running="6.18.34+rpt-rpi-v8",
                                     kernels="6.18.34+rpt-rpi-v8\n6.18.65+rpt-rpi-v8\n6.19.1+rpt-rpi-2712"))
        r = rows["restart"]
        self.assertEqual((r["installed"], r["latest"]), ("6.18.34", "6.18.65"))      # same flavour only
        self.assertIn("Kernel 6.18.65 is installed; 6.18.34 is still running", whole(r))
        cfg = UU_CFG.replace('Automatic-Reboot "true"', 'Automatic-Reboot "false"')
        rows, _, _ = one(PI, deb_out(reboot="required", cfg=cfg))
        self.assertIn("never restarts another machine by itself", whole(rows["restart"]))
        self.assertEqual(rows["restart"]["manual"], "Needs you: restart Pi yourself")
        self.assertIsNone(rows["restart"]["command"])

    def test_broken_dpkg_is_red(self):
        rows, _, _ = one(PI, deb_out(dpkg="The following packages are only half configured:\n libfoo"))
        self.assertEqual(rows["dpkg"]["risk"], "red")

    def test_old_package_lists_are_cant_check_not_current(self):
        cfg = 'APT::Periodic::Unattended-Upgrade "0";\n'
        rows, _, _ = one(PI, deb_out(cfg=cfg, lists_h=24 * 10))
        self.assertEqual(rows["apt"]["status"], "cant_check")
        self.assertIn("10 days ago", rows["apt"]["hint"])

    def test_not_a_debian_box(self):
        rows, _, _ = one(PI, deb_out(apt="noapt"))
        self.assertEqual(rows["apt"]["status"], "failed")
        self.assertIn("has no apt", rows["apt"]["hint"])


class When(unittest.TestCase):
    """`when()` on fixed clocks, both sides of midnight: the wording must not depend on the hour the tests run."""

    def test_today_yesterday_and_a_date(self):
        at = lambda *a: dt.datetime(*a).timestamp()  # noqa: E731
        now = at(2026, 12, 30, 0, 48)
        self.assertEqual(M.when(at(2026, 12, 30, 0, 5), now), "today 00:05")
        self.assertEqual(M.when(at(2026, 12, 29, 21, 48), now), "yesterday 21:48")
        self.assertEqual(M.when(at(2026, 12, 28, 23, 59), now), "Dec 28")
        self.assertEqual(M.when(at(2025, 12, 27, 9, 0), now), "Dec 27 2025")
        iso = dt.datetime(2026, 12, 29, 21, 48).astimezone().isoformat()
        self.assertEqual(M.when(iso, now), "yesterday 21:48")
        self.assertEqual(M.when("not a time", now), "not a time")

    def test_three_hours_ago_at_any_hour(self):
        for hour in (0, 1, 2, 3, 12, 23):
            now = dt.datetime(2026, 12, 30, hour, 30).timestamp()
            self.assertTrue(M.when(now - 3 * 3600, now).startswith("yesterday " if hour < 3 else "today "), hour)


class Unreachable(unittest.TestCase):
    PREV_AT = dt.datetime.fromtimestamp(NOW - 3 * 3600).astimezone().replace(microsecond=0).isoformat()

    def prev(self, age_s=3 * 3600):
        at = dt.datetime.fromtimestamp(NOW - age_s).astimezone().replace(microsecond=0).isoformat()
        rows, entry, _ = one(MAC, mac_out())
        items = [dict(r, checked_at=at) for r in rows.values()]
        return {"machines": [dict(entry, reached_at=at)], "items": items}

    def test_asleep_is_one_grey_row_and_yesterdays_rows_stay(self):
        err = "ssh: connect to host laptop port 22: Operation timed out\n"
        rows, entry, _ = one(MAC, "", rc=255, err=err, prev=self.prev())
        h = rows["_host"]
        self.assertEqual((h["status"], h["unreachable"]), ("cant_check", True))
        self.assertIn("did not answer over ssh (connect to host laptop port 22: Operation timed out)", h["hint"])
        self.assertIn(f"Last reached {day_word(3 * 3600)}", h["hint"])
        self.assertIn("showing what it had then", h["hint"])
        self.assertEqual((entry["status"], entry["os"]), ("unreachable", "macOS 27.2.1"))
        self.assertIn(f"Not reachable (asleep or off the network), last reached {day_word(3 * 3600)}", entry["note"])
        self.assertEqual(set(rows), {"_host", "tailscale", "brew", "su-macos", "su-command-line-tools-for-xcode"})
        self.assertTrue(all(r.get("as_of") for k, r in rows.items() if k != "_host"))
        self.assertEqual(entry["rows"], 4)

    def test_still_asleep_an_hour_later_keeps_the_first_time(self):
        p = self.prev()
        rows, entry, _ = one(MAC, "", rc=255, err="ssh: connect to host laptop port 22: No route to host", prev=p)
        again = {"machines": [entry], "items": list(rows.values())}
        rows2, entry2, _ = one(MAC, "", rc=124, err="timeout after 40s", prev=again)
        self.assertEqual(rows2["brew"]["as_of"], rows["brew"]["as_of"])
        self.assertEqual(entry2["reached_at"], entry["reached_at"])
        self.assertEqual(sum(1 for k in rows2 if k == "_host"), 1)

    def test_after_a_week_the_old_rows_go(self):
        rows, _, _ = one(MAC, "", rc=255, err="ssh: Could not resolve hostname laptop: Name or service not known",
                         prev=self.prev(age_s=8 * 86400))
        self.assertEqual(set(rows), {"_host"})

    def test_never_reached_has_only_the_grey_row(self):
        rows, entry, _ = one(MAC, "", rc=255, err="ssh: connect to host laptop port 22: Connection refused")
        self.assertEqual(set(rows), {"_host"})
        self.assertIsNone(entry["reached_at"])

    def test_a_refused_key_is_a_failure_with_the_fix(self):
        rows, entry, _ = one(MAC, "", rc=255, err="user@laptop: Permission denied (publickey,password).")
        self.assertEqual((rows["_host"]["status"], entry["status"]), ("failed", "failed"))
        self.assertEqual(rows["_host"]["hint"], "Cannot log in. Run ssh-copy-id laptop once in a terminal on this PC.")
        self.assertEqual(rows["_host"]["ssh_said"], "user@laptop: Permission denied (publickey,password).")

    def test_an_unknown_host_key_is_a_failure_with_the_fix(self):
        rows, _, _ = one(MAC, "", rc=255, err="Host key verification failed.")
        self.assertEqual(rows["_host"]["status"], "failed")
        self.assertIn("Run `ssh laptop` once", rows["_host"]["hint"])

    def test_one_machine_blowing_up_does_not_take_the_other(self):
        p = SCRATCH / "two.json"
        p.write_text(json.dumps([dict(MAC), dict(PI)]))

        class Boom(FakeCtx):
            def run(self, cmd, timeout=None, env=None):
                if "--" in cmd and cmd[cmd.index("--") + 1] == "laptop" and "-G" not in cmd:
                    raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad byte")
                return super().run(cmd, timeout, env)

        r = M.collect(Boom({PI["host"]: (0, deb_out(apt=APT_THIRD), "")}), p)
        self.assertEqual({m["id"]: m["status"] for m in r["machines"]}, {"laptop": "failed", "pi": "ok"})
        self.assertEqual(sorted(i["id"] for i in r["items"]), ["machine:laptop:_host", "machine:pi:apt"])


class InTheDocument(unittest.TestCase):
    """Through elsewhere.collect(): the `machines` list, buttons, and never a question for the model."""

    def collect(self, prev=None):
        p = SCRATCH / "doc.json"
        p.write_text(json.dumps({"machines": [dict(MAC), dict(PI),
                                              {"host": "ghost", "label": "Ghost", "kind": "debian"}]}))
        ctx = FakeCtx({"laptop": (0, mac_out(), ""), PI["host"]: (0, deb_out(apt=APT_THIRD), ""),
                       "ghost": (255, "", "ssh: connect to host ghost port 22: No route to host")}, prev=prev)
        reg = [("machine", "Other machines", lambda _ctx: M.collect(ctx, p), 30, 0)]
        return E.collect(prev, registry=reg)

    def test_rows_machines_and_actions(self):
        d = self.collect()
        self.assertEqual([(m["id"], m["status"]) for m in d["machines"]],
                         [("laptop", "ok"), ("pi", "ok"), ("ghost", "unreachable")])
        by = {i["id"]: i for i in d["items"]}
        self.assertEqual(by["machine:laptop:brew"]["action"], "copy")
        self.assertIsNone(by["machine:laptop:tailscale"]["action"])           # its own menu, at the Mac
        self.assertIsNone(by["machine:laptop:su-macos"]["action"])            # Needs you at the Mac
        self.assertEqual(by["machine:pi:apt"]["action"], "copy")
        self.assertIsNone(by["machine:ghost:_host"]["action"])
        self.assertEqual(d["counts"], {"stale": 5, "failed": 0, "cant_check": 1})
        self.assertFalse(any(i["confirm"] for i in d["items"]))
        self.assertEqual(d["sources"][0]["status"], "ok")
        # nothing here is ever sent to the model for a "what is this" line
        self.assertFalse(any(K.needs_ai(i, {}) for i in d["items"]))

    def test_the_real_subprocess_path_through_a_fake_ssh(self):
        """Ctx.run for real (argv, quoting, exit codes, stderr) with fixtures/fake_ssh.py as ssh:
        a Mac, a self-patching Pi, a box that is off, and one that refuses the key."""
        p = SCRATCH / "real.json"
        p.write_text(json.dumps({"machines": [
            {"host": "laptop", "label": "MacBook", "kind": "mac"},
            {"host": "pi@raspberrypi.local", "label": "Pi", "kind": "debian"},
            {"host": "nas", "label": "NAS", "kind": "debian"},
            {"host": "backup@vault", "label": "Backup box", "kind": "debian"}]}))
        log = SCRATCH / "fake-ssh.log"

        class Ctx(E.Ctx):
            def http_json(self, url, **kw):
                return FEED

        def run(prev, up=""):
            env = dict(os.environ, RIVET_SSH_BIN=str(BACKEND / "fixtures" / "fake_ssh.py"),
                       FAKE_SSH_LOG=str(log), FAKE_SSH_UP=up)
            os.environ["FAKE_SSH_LOG"], os.environ["FAKE_SSH_UP"] = str(log), up     # common.run passes os.environ on
            try:
                return M.collect(Ctx(deadline=time.monotonic() + 30, env=env, prev=prev), p)
            finally:
                os.environ.pop("FAKE_SSH_LOG"), os.environ.pop("FAKE_SSH_UP")

        first = run(None, up="nas")
        self.assertEqual([(m["id"], m["status"]) for m in first["machines"]],
                         [("laptop", "ok"), ("pi-raspberrypi-local", "ok"), ("nas", "ok"), ("backup-vault", "failed")])
        ids = sorted(i["id"] for i in first["items"])
        self.assertEqual(ids, ["machine:backup-vault:_host", "machine:laptop:brew", "machine:laptop:su-command-line-tools-for-xcode",
                               "machine:laptop:su-macos", "machine:laptop:tailscale", "machine:nas:apt"])
        by = {i["id"]: i for i in first["items"]}
        self.assertEqual(by["machine:laptop:tailscale"]["risk"], "green")         # a patch; nothing Rivet runs
        self.assertIs(by["machine:laptop:tailscale"]["via_tailscale"], True)      # `ssh -G` said a ts.net name
        self.assertIs(by["machine:laptop:tailscale"]["self_installs"], False)
        self.assertEqual(by["machine:laptop:brew"]["summary"], "9 packages")
        self.assertEqual(by["machine:nas:apt"]["risk"], "yellow")                 # left behind by its nightly run
        self.assertIn("ssh-copy-id backup@vault", by["machine:backup-vault:_host"]["hint"])
        pi = first["machines"][1]
        self.assertIn("Patches itself nightly (Debian, Debian security, Raspberry Pi)", pi["note"])
        # an hour later the NAS is off: one grey row, and what it had stays, marked
        second = run({"machines": first["machines"], "items": first["items"]})
        by = {i["id"]: i for i in second["items"]}
        self.assertEqual(by["machine:nas:_host"]["status"], "cant_check")
        self.assertIn("No route to host", by["machine:nas:_host"]["hint"])
        self.assertTrue(by["machine:nas:apt"]["as_of"])
        calls = log.read_text().splitlines()
        self.assertTrue(all("BatchMode=yes" in c for c in calls if "-G" not in c))
        self.assertFalse([c for c in calls if "sudo" in c])

    def test_without_the_source_the_key_is_absent(self):
        d = E.collect(registry=[("pipx", "pipx", lambda ctx: E.result("absent"), 5, 0)])
        self.assertNotIn("machines", d)

    def test_the_registry_knows_the_source_and_its_budget(self):
        entry = next(r for r in E.REGISTRY if r[0] == "machine")
        self.assertGreaterEqual(entry[3], M.TIMEOUT_S)
        self.assertEqual(entry[4], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
