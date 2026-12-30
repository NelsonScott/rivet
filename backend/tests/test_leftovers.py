#!/usr/bin/env python3
"""What needs a package, the leftovers row, removing them and putting them back (2026-12-30).

    python3 backend/tests/test_leftovers.py

Everything runs on fixtures/fake_leftovers.Box: no rpm, no dnf, no D-Bus, nothing is removed. What runs and which
services are on is the box's too; were a test to look at this PC's own, Base's guard would fail it.
"""
import datetime as dt
import importlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BACKEND = Path(__file__).resolve().parent.parent
os.environ.setdefault("RIVET_STATE_DIR", tempfile.mkdtemp(prefix="rivet-test-"))
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "fixtures"))

import common  # noqa: E402
import in_use  # noqa: E402
import leftovers as L  # noqa: E402
import leftovers_apply as LA  # noqa: E402
import rpm_facts as F  # noqa: E402
from fake_leftovers import LEFT, Box, collect_fixture  # noqa: E402


def not_this_pc(*_a, **_k):
    raise AssertionError("a test looked at what runs on this PC")


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="rivet-left-"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        import rivet_apply
        self.A = importlib.reload(rivet_apply)
        for p in (mock.patch.object(common, "STATE_DIR", self.dir), mock.patch.object(common, "STATE_PATH", self.dir / "state.json"),
                  mock.patch.object(F, "gather", F.gather), mock.patch.object(F, "stamp", F.stamp),
                  mock.patch.object(L, "PROTECTED_CONF", [str(self.dir / "dnf.conf")]), mock.patch.object(L, "PROTECTED_DIR", str(self.dir / "protected.d/*.conf")),
                  mock.patch.object(L, "VERSIONLOCK", self.dir / "versionlock.toml"), mock.patch.object(L, "ROOT", self.dir),
                  *(mock.patch.object(in_use, f, not_this_pc) for f in ("running", "units", "wallpapers")), mock.patch.dict(os.environ)):
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("RIVET_RPM_FACTS", None)
        self.box = Box()
        self.box.install(self.A)

    def go(self):
        return set(L.split(self.box.facts())[0])

    def why(self, na):
        return L.split(self.box.facts())[1].get(na)

    def section(self):
        return L.section(self.box.facts())

    def state(self):
        return {"groups": [], "leftovers": L.section(self.box.facts())}

    def run_plan(self, ids=(L.REMOVE_ID,), state=None, **kw):
        state = state or self.state()
        (self.dir / "state.json").write_text(json.dumps(state))
        buf = io.StringIO()
        em = self.A.Emitter(buf)
        rc = self.A.run_real(em, list(ids), resolve_only=kw.get("resolve_only", False), state=state)
        em.logfh.close()
        self.events = [json.loads(ln) for ln in buf.getvalue().splitlines()]
        return rc, self.events[-1]


class WhatNeedsIt(Base):
    def line(self, na):
        return L.needs_of(na, self.box.facts(), self.go())["line"]

    def test_kmodtool(self):
        n = L.needs_of("kmodtool.noarch", self.box.facts(), self.go())
        self.assertEqual(n["line"], "Needed by akmod-nvidia and akmods.")
        self.assertEqual((n["by"], n["by_count"], n["came"], n["leftover"], n["what"]),
                         (["akmod-nvidia", "akmods"], 2, "dependency", False, "Tool for building kmod packages"))

    def test_lines(self):
        self.assertEqual(self.line("curl.x86_64"), "Needed by gh, git-core, cmake, dracut-network and 2 more.")     # what you chose first
        self.assertEqual(self.line("htop.x86_64"), "You installed it. No other package needs it.")
        self.assertEqual(self.line("gnome-software.x86_64"), "It is part of Fedora's base. No other package needs it.")
        self.assertEqual(self.line("kernel.x86_64"), "It is part of Fedora's base. No other package needs it.")     # not "you installed it"
        self.assertEqual(self.line("qpdf-libs.x86_64"), "Nothing needs it any more.")
        self.assertEqual(self.line("glibmm2.4.x86_64"), "Nothing needs it any more. Only other leftovers use it (atkmm, gtkmm3.0 and pangomm).")
        self.box.doc["packages"]["fwupd.x86_64"]["recommended_by"] = ["gh.x86_64"]
        self.box.doc["packages"]["fwupd.x86_64"]["needed_by"] = []
        self.assertIn("It came with gh, which works better", self.line("fwupd.x86_64"))

    def test_the_rows_get_it(self):
        items = collect_fixture()["dnf"] + [{"source": "flatpak", "name": "x"}, {"source": "dnf", "op": "release", "name": "fedora-release", "ref": ""},
                                            {"source": "dnf", "name": "never-heard-of", "ref": "never-heard-of-1.x86_64"}]
        self.assertEqual(L.put_needs(items, self.box.facts()), 5)
        by = {i["name"]: i.get("needs") for i in items}
        self.assertTrue(by["subversion"]["leftover"])
        self.assertFalse(by["kmodtool"]["leftover"])
        self.assertIsNone(by["never-heard-of"])

    def test_no_database_no_line(self):
        items = collect_fixture()["dnf"]
        self.assertEqual(L.put_needs(items, None), 0)
        self.assertNotIn("needs", items[0])


class ItStays(Base):
    """One test per rule: a package on dnf's own unneeded list that Rivet does not offer."""

    def test_all_35_without_a_rule(self):
        s = L.section(self.box.facts())
        self.assertEqual((s["status"], s["count"], len(s["members"]), s["summary"]), ("ok", 35, 35, "35 packages nothing needs any more (86 MB)"))
        self.assertEqual(s["members"][0]["name"], "mercurial")
        self.assertEqual({m["name"]: m["used_by"] for m in s["members"]}["libserf"], ["subversion-libs"])

    def stays(self, name, says, **kw):
        na = self.box.add_leftover(name, **kw)
        self.assertNotIn(na, self.go(), name)
        self.assertIn(says, self.why(na))
        self.assertEqual(len(self.go()), 35, name)

    def test_the_kernel_and_its_modules(self):
        for n in ("kernel", "kernel-core", "kernel-modules-extra", "kmod-nvidia-7.2.5-200.fc44.x86_64", "kmod-v4l2loopback", "akmod-wl", "akmods", "kmodtool", "dkms"):
            self.stays(n, "kernel")

    def test_nvidia(self):
        for n in ("xorg-x11-drv-nvidia-libs", "nvidia-settings", "libva-nvidia-driver", "cuda-toolkit-12-8"):
            self.stays(n, "NVIDIA")

    def test_what_starts_this_pc(self):
        for n in ("grub2-efi-x64", "shim-x64", "dracut-live", "efibootmgr", "plymouth-scripts", "linux-firmware", "iwlwifi-mvm-firmware", "microcode_ctl"):
            self.stays(n, "starting this PC")

    def test_what_fedora_is_built_on(self):
        for n in ("systemd-container", "glibc-gconv-extra", "glibc-langpack-en", "dbus-daemon", "polkit-libs", "cryptsetup-libs"):
            self.stays(n, "Fedora itself")

    def test_the_package_tools(self):
        for n in ("dnf5-plugins", "libdnf5-cli", "rpm-libs"):
            self.stays(n, "installs and removes")

    def test_what_rivet_runs_on(self):
        """Run from a checkout, no package requires these: dnf would call them leftovers."""
        spec = next((BACKEND.parent / "packaging").glob("**/*.spec")).read_text()
        own = [m.split()[0] for m in re.findall(r"(?m)^Requires:\s+(.+)$", spec) if not m.startswith("%")]
        self.assertGreater(len(own), 8)
        for n in own:
            self.assertIsNotNone(L.family(n), n)

    def test_the_network_ssh_and_python(self):
        for n in ("NetworkManager-wifi", "openssh-clients", "avahi-tools", "wpa_supplicant", "python3-libs", "tailscale"):
            self.stays(n, "stands on it")

    def test_what_dnf_protects(self):
        (self.dir / "protected.d").mkdir()
        (self.dir / "protected.d/sudo.conf").write_text("# a comment\nsudo\nmy-*\n")
        (self.dir / "extra.conf").write_text("from-a-glob\n")
        (self.dir / "dnf.conf").write_text(f"[main]\nprotected_packages = one, two\n   glob:{self.dir}/extra.conf\nbest=False\n")
        for n in ("sudo", "my-thing", "one", "two", "from-a-glob"):
            self.stays(n, "protects")

    def test_what_you_installed_or_fedora_brought(self):
        self.stays("thing", "you installed it", reason="User")
        self.stays("thing2", "part of Fedora", reason="Group")

    def test_an_unknown_reason(self):
        for n, r in enumerate(("", "External User", "Something New")):
            self.stays(f"odd{n}", "does not know why", reason=r)

    def test_held_at_a_version_and_what_it_needs(self):
        (self.dir / "versionlock.toml").write_text('version = "1.0"\n[[packages]]\nname = "gtkmm3.0"\n')
        self.assertEqual(self.why("gtkmm3.0.x86_64"), "it is held at its version")
        self.assertEqual(self.why("glibmm2.4.x86_64"), "gtkmm3.0 uses it and stays")
        self.assertRegex(self.why("libsigc++20.x86_64"), "^(glibmm2.4|cairomm) uses it and stays$")
        self.assertIn("flashrom.x86_64", self.go())

    def test_several_versions(self):
        self.stays("twice", "several versions", evrs=("0:1-1", "0:2-1"))

    def test_what_could_not_be_put_back(self):
        self.box.doc["extras"] = ["linux-atm-libs.x86_64"]
        self.assertIn("could not be put back", self.why("linux-atm-libs.x86_64"))
        self.assertEqual(len(self.go()), 34)

    def test_not_in_the_database(self):
        self.box.doc["unneeded"].append("ghost.x86_64")
        self.assertIn("does not know it", self.why("ghost.x86_64"))

    def test_something_that_stays_uses_it(self):
        self.box.doc["packages"]["qpdf-libs.x86_64"]["needed_by"] = ["gh.x86_64"]
        self.box.doc["packages"]["libjcat.x86_64"]["recommended_by"] = ["fwupd.x86_64"]
        self.assertEqual(self.why("qpdf-libs.x86_64"), "gh uses it")
        self.assertEqual(self.why("libjcat.x86_64"), "fwupd uses it")

    def test_it_uses_a_leftover_that_stays(self):
        """dnf would take the kept part along with its user, so the user stays too."""
        self.box.doc["extras"] = ["libserf.x86_64"]
        self.assertEqual(self.why("subversion-libs.x86_64"), "it uses libserf, which stays")
        self.assertEqual(self.why("subversion.x86_64"), "it uses subversion-libs, which stays")

    def test_kept(self):
        ok, msg = L.keep("evince-libs.x86_64", facts=self.box.facts())
        self.assertTrue(ok, msg)
        s = L.section(self.box.facts())
        self.assertEqual([k["name"] for k in s["kept"]], ["evince-libs"])
        self.assertNotIn("evince-djvu", [m["name"] for m in s["members"]])
        self.assertTrue(L.keep("evince-libs.x86_64", False, facts=self.box.facts())[0])
        self.assertEqual(L.section(self.box.facts())["count"], 35)

    def test_keep_refuses_what_is_not_a_leftover(self):
        for na in ("bash.x86_64", "../x", "", "--off", "a b.x86_64"):
            self.assertFalse(L.keep(na, facts=self.box.facts())[0], na)
        self.assertFalse(L.kept_path().exists())

    def test_anything_unreadable_means_not_this_time(self):
        def unknown(says):
            s = L.section(self.box.facts())
            self.assertEqual((s["status"], s["count"], s["members"]), ("unknown", 0, []))
            self.assertIn(says, s["why"])
        L.kept_path().write_text("[broken")
        unknown("what you want to keep")
        self.assertFalse(L.keep("evince-libs.x86_64", facts=self.box.facts())[0])
        self.assertEqual(L.kept_path().read_text(), "[broken")          # never written over
        L.kept_path().unlink()
        (self.dir / "versionlock.toml").write_text("not toml [")
        unknown("held at a version")
        (self.dir / "versionlock.toml").unlink()
        (self.dir / "dnf.conf").write_bytes(b"\xff\xfe")
        unknown("protected")
        (self.dir / "dnf.conf").unlink()
        for key, says in (("unneeded", "nothing needs"), ("extras", "put back")):
            was, self.box.doc[key] = self.box.doc[key], None
            unknown(says)
            self.box.doc[key] = was
        self.box.unreadable = True
        unknown("rpm database")


    # -- rule A: in use right now
    APTX, FREE = "pipewire-codec-aptx.x86_64", "libfreeaptx.x86_64"

    def test_a_program_has_it_loaded(self):
        """The Bluetooth codec of 2026-12-30: opened by its path, so no package says it needs it."""
        self.box.runs("wireplumber", self.APTX)
        self.assertEqual(self.why(self.APTX), "wireplumber is using it right now")
        self.assertEqual(self.why(self.FREE), "pipewire-codec-aptx uses it and stays")
        s = self.section()
        self.assertEqual((s["count"], [x["name"] for x in s["stays"]]), (33, ["libfreeaptx", "pipewire-codec-aptx"]))
        self.box.runs("pipewire", self.APTX)
        self.box.runs("pipewire", self.APTX)
        self.assertEqual(self.why(self.APTX), "pipewire and wireplumber are using it right now")

    def test_a_running_file_an_update_replaced(self):
        f = self.box.doc["files"][self.APTX]
        self.box.runs("wireplumber", self.APTX, f[-1] + " (deleted)")
        self.assertIn("wireplumber", self.why(self.APTX))
        self.box.doc["machine"]["running"].pop()
        f.append("/usr/lib64/libaptx.so.1.2.4")
        f.append("/usr/lib64/libaptx.so.1")
        self.box.runs("wireplumber", self.APTX, "/usr/lib64/libaptx.so.1.2.3 (deleted)")      # the old version's own name
        self.assertIn("wireplumber", self.why(self.APTX))
        self.box.doc["machine"]["running"][-1][1] = ["/usr/lib64/libaptx.so.2.0 (deleted)", "/usr/lib64/libaptx.so.1.2.3"]
        self.assertIsNone(self.why(self.APTX))

    def test_real_paths_are_compared(self):
        (self.dir / "usr/lib64").mkdir(parents=True)
        (self.dir / "usr/lib64/x.so.1.2").write_text("")
        (self.dir / "usr/lib64/x.so.1").symlink_to("x.so.1.2")
        (self.dir / "lib64").symlink_to("usr/lib64")
        self.box.doc["files"][self.APTX] = [f"{self.dir}/lib64/x.so.1"]                       # rpm: the short way, a link
        self.box.runs("wireplumber", self.APTX, f"{self.dir}/usr/lib64/x.so.1.2")             # /proc: the file itself
        self.assertIn("wireplumber", self.why(self.APTX))

    def test_the_wallpaper(self):
        self.box.wallpaper("f44-backgrounds-base.noarch")
        self.assertEqual(self.why("f44-backgrounds-base.noarch"), "your wallpaper is one of its pictures")
        self.assertEqual(self.why("f44-backgrounds-gnome.noarch"), "it uses f44-backgrounds-base, which stays")

    # -- rule B: a service of it is on
    def test_a_service_that_is_on(self):
        for unit, state, says in (("svnserve.service", {"enabled": True}, "its service svnserve is switched on"),
                                  ("svnserve.service", {"active": True}, "its service svnserve is running"),
                                  ("svn@.service", {"enabled": True}, "its service svn is switched on"),
                                  ("svn.timer", {"active": True}, "its timer svn is switched on"),
                                  ("svn.socket", {"enabled": True, "active": True}, "its socket svn is switched on"),
                                  ("svnserve.service", {}, None)):
            for scope in ("system", "user"):
                self.box = Box()
                self.box.unit("subversion.x86_64", unit, scope, **state)
                self.assertEqual(self.why("subversion.x86_64"), says, unit)
                self.assertEqual("subversion.x86_64" in self.go(), says is None)

    # -- rule C: a program
    PROGRAMS = ["flashrom", "libjcat", "mercurial", "nm-connection-editor", "subversion", "vpnc"]

    def test_a_program_stays_until_its_owner_says_so(self):
        self.box.programs()
        s = self.section()
        self.assertEqual(sorted(p["name"] for p in s["programs"]), self.PROGRAMS)
        self.assertEqual({p["name"]: p["starts"] for p in s["programs"]}["mercurial"], ["hg", "hg-ssh"])
        self.assertEqual(self.why("mercurial.x86_64"), "you may be starting it yourself (hg and hg-ssh)")
        self.assertEqual(self.why("subversion.x86_64"), "you may be starting it yourself (svn, svnadmin, svndumpfilter and 6 more)")
        self.assertEqual(self.why("subversion-libs.x86_64"), "subversion uses it and stays")
        self.assertEqual({x["name"] for x in s["stays"]} & set(self.PROGRAMS), set())          # listed once
        self.assertEqual((s["count"], len(s["members"])), (len(self.go()), len(self.go())))
        self.assertEqual(s["size_bytes"], sum(m["size_bytes"] for m in s["members"]))
        was = s["count"]

        ok, msg = L.choose("subversion.x86_64", facts=self.box.facts())
        self.assertTrue(ok, msg)
        s = self.section()
        self.assertEqual(s["count"], was + 3)                                                  # subversion-libs and libserf come along
        self.assertTrue({m["name"]: m.get("chosen") for m in s["members"]}["subversion"])
        self.assertNotIn("subversion", [p["name"] for p in s["programs"]])
        self.assertTrue(L.choose("subversion.x86_64", False, facts=self.box.facts())[0])
        self.assertEqual(self.section()["count"], was)

    def test_a_launcher_is_a_program_too(self):
        na, desktop = "gspell.x86_64", "/usr/share/applications/org.example.Spell.desktop"
        self.box.doc["files"][na].append(desktop)
        self.assertEqual(self.why(na), "you may be starting it yourself (org.example.Spell)")   # its file cannot be read
        self.box.doc["files"][na].append("/usr/sbin/spell")
        self.assertEqual(self.why(na), "you may be starting it yourself (spell)")
        (self.dir / desktop.lstrip("/")).parent.mkdir(parents=True)
        (self.dir / desktop.lstrip("/")).write_text("[Desktop Entry]\nName[de]=Rechtschreibung\nName=Spelling\n[Desktop Action x]\nName=Other\n")
        self.assertEqual(self.why(na), "you may be starting it yourself (Spelling)")

    def test_what_is_no_program(self):
        self.box.doc["files"]["gspell.x86_64"] += ["/usr/lib64/gspell/bin/helper", "/usr/share/doc/gspell/bin/x", "/usr/libexec/gspell", "/usr/bin/x/y",
                                                   "/usr/share/applications/sub/x.desktop"]
        self.assertIn("gspell.x86_64", self.go())

    def test_the_order_of_the_rules(self):
        """In use and a service that is on come before "a program", and before "Remove it too"."""
        self.box.programs()
        for na in ("vpnc.x86_64", "mercurial.x86_64", "flashrom.x86_64"):
            self.assertTrue(L.choose(na, facts=self.box.facts())[0])
        self.assertLessEqual({"vpnc.x86_64", "mercurial.x86_64", "flashrom.x86_64"}, self.go())
        self.box.runs("hg", "mercurial.x86_64", "/usr/bin/hg")
        self.box.unit("vpnc.x86_64", "vpnc@.service", enabled=True)
        self.box.runs("svnserve", "subversion.x86_64", "/usr/bin/svnserve")                     # not chosen
        s = self.section()
        self.assertEqual({x["name"]: (x["why"], x.get("chosen")) for x in s["stays"] if x["name"] in self.PROGRAMS},
                         {"mercurial": ("hg is using it right now", True), "vpnc": ("its service vpnc is switched on", True),
                          "subversion": ("svnserve is using it right now", None)})
        self.assertEqual([p["name"] for p in s["programs"]], ["nm-connection-editor", "libjcat"])
        ok, msg = L.choose("mercurial.x86_64", facts=self.box.facts())
        self.assertEqual((ok, msg), (True, "mercurial stays for now: hg is using it right now."))
        self.assertTrue(L.keep("mercurial.x86_64", facts=self.box.facts())[0])                  # Keep it beats all, and is the newer answer
        self.assertEqual(self.why("mercurial.x86_64"), "you keep it")
        self.assertNotIn("mercurial.x86_64", L.load_chosen())

    def test_a_broken_answer_never_widens_the_removal(self):
        self.box.programs()
        n = len(self.go())
        for text in ("{broken", "[]", '{"mercurial.x86_64": true}'):
            L.chosen_path().write_text(text)
            s = self.section()
            self.assertEqual((s["status"], s["count"], len(s["programs"])), ("ok", n, 6), text)
            self.assertFalse(L.choose("mercurial.x86_64", facts=self.box.facts())[0])
            self.assertEqual(L.chosen_path().read_text(), text)                                # never written over

    def test_choose_refuses_what_is_not_such_a_program(self):
        self.box.programs()
        self.box.unit("vpnc.x86_64", "vpnc.service", active=True)
        for na in ("bash.x86_64", "gspell.x86_64", "vpnc.x86_64", "../x", "", "--off", "a b.x86_64"):
            self.assertFalse(L.choose(na, facts=self.box.facts())[0], na)
        self.assertFalse(L.chosen_path().exists())

    def test_what_runs_cannot_be_read(self):
        for key, says in (("running", "running programs"), ("units", "which services")):
            self.box = Box()
            self.box.unit("vpnc.x86_64", "vpnc.service")
            self.box.doc["machine"][key] = None
            s = self.section()
            self.assertEqual((s["status"], s["count"], s["members"]), ("unknown", 0, []))
            self.assertIn(says, s["why"])
        self.box = Box()
        self.box.doc["files"]["vpnc.x86_64"] = None
        self.assertIn("cannot see which files", self.why("vpnc.x86_64"))
        self.box.doc["files"] = None
        self.assertIn("files of the leftovers", self.section()["why"])

    def test_the_line_on_an_update_of_a_program(self):
        self.box.programs()
        items = collect_fixture()["dnf"]
        L.put_needs(items, self.box.facts())
        n = {i["name"]: i["needs"] for i in items}
        self.assertEqual((n["subversion"]["line"], n["subversion"]["leftover"]),
                         ("No package needs it. You may be starting it yourself (svn, svnadmin, svndumpfilter and 6 more).", False))
        self.assertEqual(n["subversion-libs"]["line"], "Needed by subversion.")
        (self.dir / "state.json").write_text(json.dumps({"groups": [{"id": "dnf", "items": items}]}))

        def on_disk():                       # an answer changes the row of its update at once, not at the next check
            n = next(i for i in json.loads((self.dir / "state.json").read_text())["groups"][0]["items"] if i["name"] == "subversion")["needs"]
            return n["line"], n["leftover"]
        L.choose("subversion.x86_64", facts=self.box.facts())
        self.assertEqual(on_disk(), ("Nothing needs it any more.", True))
        L.keep("subversion.x86_64", facts=self.box.facts())
        self.assertEqual(on_disk(), ("It came with something else. No other package needs it now.", False))


class InUse(unittest.TestCase):
    """in_use.py's own reading, on a made-up /proc and with fake answers of systemctl and gsettings."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="rivet-inuse-"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.asked, self.answers = [], {}

        def run(cmd, timeout=0, **_kw):
            self.asked.append(cmd)
            rc, out = self.answers.get((cmd[0], "--user" in cmd), (127, ""))
            return mock.Mock(returncode=rc, stdout=out, stderr="boom" if rc else "")
        for p in (mock.patch.object(in_use, "PROC", self.dir / "proc"), mock.patch.object(common, "run", run),
                  mock.patch.object(in_use, "LINK_DIRS", {"system": [str(self.dir / "sys")], "user": [str(self.dir / "user")]})):
            p.start()
            self.addCleanup(p.stop)
        self.proc(1, "systemd", None, None)
        self.proc(7, "bash", "/usr/bin/bash", ["/usr/lib64/libc.so.6"])

    def proc(self, pid, comm, exe, maps, root="/", mounts="mnt:[1]"):
        d = self.dir / "proc" / str(pid)
        d.mkdir(parents=True)
        (d / "comm").write_text(comm + "\n")
        if exe:
            (d / "exe").symlink_to(exe)
        if maps is not None:
            (d / "maps").write_text("".join(f"7f00-7f01 r-xp 00000000 00:2a 1234                       {m}\n" for m in maps) + "7ff0-7ff1 rw-p 00000000 00:00 0  [stack]\n7ff2-7ff3 rw-p 0 00:00 0\n")
        (d / "root").symlink_to(root)
        (d / "ns").mkdir()
        (d / "ns/mnt").symlink_to(mounts)
        if not (self.dir / "proc/self").exists():
            (self.dir / "proc/self").symlink_to(str(pid))

    def test_exe_maps_and_what_cannot_be_read(self):
        self.proc(8, "wireplumber", "/usr/bin/wireplumber", ["/usr/lib64/spa/libaptx.so", "/usr/lib64/spa/with a space.so (deleted)"])
        self.assertEqual(in_use.look({"a.x86_64": ["/usr/lib64/spa/libaptx.so"], "b.x86_64": ["/usr/bin/wireplumber"], "c.x86_64": ["/usr/bin/other"],
                                      "d.x86_64": ["/usr/lib64/spa/with a space.so"], "e.x86_64": ["/usr/bin/systemd"]}),
                         {k: "wireplumber is using it right now" for k in ("a.x86_64", "b.x86_64", "d.x86_64")})
        self.assertFalse([c for c in self.asked if c[0] == "systemctl"])          # no unit among them: not asked

    def test_a_container_has_its_own_files(self):
        self.proc(9, "svn", "/usr/bin/svn", ["/usr/lib64/libsvn.so"], root=str(self.dir), mounts="mnt:[2]")
        self.assertEqual(in_use.look({"a.x86_64": ["/usr/bin/svn"]}), {})
        self.proc(10, "browser", "/usr/bin/b", ["/usr/lib64/b.so"], root=str(self.dir))       # its sandbox: another root, this PC's files
        self.proc(11, "hardened", "/usr/bin/h", ["/usr/lib64/h.so"], mounts="mnt:[3]")
        self.assertEqual(in_use.look({"b.x86_64": ["/usr/lib64/b.so"], "h.x86_64": ["/usr/lib64/h.so"]}),
                         {"b.x86_64": "browser is using it right now", "h.x86_64": "hardened is using it right now"})

    def test_nothing_readable_is_unknown(self):
        for pid in ("7", "1"):
            shutil.rmtree(self.dir / "proc" / pid)
            with self.assertRaises(in_use.Unknown):
                in_use.look({"a.x86_64": ["/x"]})
        shutil.rmtree(self.dir / "proc")
        with self.assertRaises(in_use.Unknown):
            in_use.look({"a.x86_64": ["/x"]})

    def show(self, *units):
        return 0, "\n".join(f"Id={i}\nNames={n or i}\nActiveState={a}\nUnitFileState={e}\n" for i, n, a, e in units)

    def test_one_question_for_all_units(self):
        self.answers[("systemctl", False)] = self.show(("a.service", "", "inactive", "enabled"), ("b.socket", "", "listening", "disabled"), ("c.service", "", "inactive", "static"),
                                                       ("real.service", "real.service alias.service", "active", "disabled"), ("t@one.service", "", "activating", "disabled"))
        self.answers[("systemctl", True)] = self.show(("u.timer", "", "inactive", "enabled-runtime"))
        d = "/usr/lib/systemd/system/"
        got = in_use.look({"a.x86_64": [d + "a.service"], "b.x86_64": ["/lib/systemd/system/b.socket"], "c.x86_64": [d + "c.service", d + "x.wants/a.service"],
                           "l.x86_64": [d + "alias.service"], "t.x86_64": [d + "t@.service"], "u.x86_64": ["/usr/lib/systemd/user/u.timer"]})
        self.assertEqual(got, {"a.x86_64": "its service a is switched on", "b.x86_64": "its socket b is switched on", "l.x86_64": "its service alias is running",
                               "t.x86_64": "its service t is running", "u.x86_64": "its timer u is switched on"})
        asked = [c for c in self.asked if c[0] == "systemctl"]
        self.assertEqual(sorted(len(c) for c in asked), [len(in_use.UNITS_CMD["user"]) + 1, len(in_use.UNITS_CMD["system"]) + 5])
        self.assertTrue(any("t@*.service" in c for c in asked))

    def test_an_instance_that_is_switched_on_and_not_loaded(self):
        self.answers[("systemctl", False)] = 0, ""
        files = {"vpnc.x86_64": ["/usr/lib/systemd/system/vpnc@.service"]}
        self.assertEqual(in_use.look(files), {})
        (self.dir / "sys/multi-user.target.wants").mkdir(parents=True)
        (self.dir / "sys/multi-user.target.wants/vpnc@home.service").symlink_to("/nowhere")
        self.assertEqual(in_use.look(files), {"vpnc.x86_64": "its service vpnc is switched on"})

    def test_systemctl_fails(self):
        files = {"a.x86_64": ["/usr/lib/systemd/system/a.service"]}
        for answer in ((1, ""), (127, ""), (124, "Id=a.service\n"), (0, "")):
            self.answers[("systemctl", False)] = answer
            with self.assertRaises(in_use.Unknown):
                in_use.look(files)

    def test_wallpaper(self):
        files = {"w.noarch": ["/usr/share/backgrounds/a b.jxl"]}
        self.answers[("gsettings", False)] = (0, "org.gnome.desktop.background picture-options 'zoom'\norg.gnome.desktop.background picture-uri-dark 'file:///usr/share/backgrounds/a%20b.jxl'\n")
        self.assertEqual(in_use.look(files), {"w.noarch": "your wallpaper is one of its pictures"})
        for answer in ((127, ""), (1, ""), (0, "org.gnome.desktop.background picture-uri ''\n")):
            self.answers[("gsettings", False)] = answer
            self.assertEqual(in_use.look(files), {})


class Remove(Base):
    def test_35_go(self):
        rc, done = self.run_plan()
        r = done["results"]["leftovers"]
        self.assertEqual((rc, done["status"], r["planned"], r["done"], r["failed"]), (0, "ok", 35, 35, []))
        self.assertEqual(done["summary"], "Removed 35 packages nothing needed (86 MB). You can put them back for 30 days.")
        self.assertFalse(done["reboot_required"])
        mode, specs = self.box.transactions[0]
        self.assertEqual((len(self.box.transactions), mode, len(specs), self.box.sessions), (1, "Remove", 35, [False]))
        self.assertIn("texlive-lib-12:20260301-114.fc45.x86_64", specs)         # exact versions, never a bare name
        self.assertIn("perl-AutoLoader-5.74-527.fc45.noarch", specs)
        self.assertTrue(any(e["msg"] == "Removing 35 packages…" for e in self.events))
        self.assertEqual({e["step"] for e in self.events}, {"leftovers", "done"})
        after = json.loads((self.dir / "state.json").read_text())["leftovers"]      # the row is right at once
        self.assertEqual((after["count"], after["undo"]["count"]), (0, 35))

    def refused(self, says):
        rc, done = self.run_plan()
        self.assertEqual((rc, done["status"], self.box.transactions), (1, "fail", []))
        self.assertIn(says, done["summary"])
        self.assertIn("No leftover was removed", done["summary"])
        self.assertEqual(len(self.box.doc["unneeded"]), 35)
        self.assertFalse(L.removed_path().exists())

    def test_one_more_than_planned_is_refused(self):
        self.box.also_remove = ["fwupd"]
        self.refused("dnf would also remove fwupd.")

    def test_one_less_than_planned_is_refused(self):
        self.box.leaves = ["flashrom"]
        self.refused("dnf would not remove flashrom.")

    def test_anything_but_a_removal_is_refused(self):
        for action in ("Install", "Upgrade", "Downgrade", "Reinstall", "Replaced", "Reason Change"):
            self.box.also = [(action, "surprise")]
            self.refused(f"dnf would also {action.lower()} surprise")

    def test_a_group_in_the_transaction_is_refused(self):
        with mock.patch("fake_leftovers.BoxDaemon.resolve", lambda d: ([("Group", "Remove", "User", {}, {"groupid": "core"})], 0)):
            self.refused("dnf would also change Group")

    def test_dnf_cannot_work_it_out(self):
        with mock.patch("fake_leftovers.BoxDaemon.resolve", lambda d: ([], 2)):
            self.refused("dnf could not work it out")

    def test_needed_again_after_the_update(self):
        state = self.state()
        self.box.needed_again("qpdf-libs.x86_64", "papers.x86_64")
        rc, done = self.run_plan(state=state)
        r = done["results"]["leftovers"]
        self.assertEqual((rc, r["done"], [s["name"] for s in r["stayed"]]), (0, 34, ["qpdf-libs"]))
        self.assertIn("qpdf-libs stays: something needs it again.", done["summary"])
        self.assertIn("qpdf-libs.x86_64", self.box.doc["packages"])

    def test_a_new_leftover_nobody_saw_is_not_taken(self):
        state = self.state()
        na = self.box.add_leftover("brand-new")
        self.run_plan(state=state)
        self.assertIn(na, self.box.doc["packages"])

    def test_half_way(self):
        self.box.stop_after = 3
        rc, done = self.run_plan()
        r = done["results"]["leftovers"]
        self.assertEqual((rc, done["status"], r["done"], len(r["failed"])), (0, "warn", 3, 32))
        self.assertIn("Removed 3 packages", done["summary"])
        self.assertIn("Not removed: ", done["summary"])
        self.assertEqual(len(L.load_removed()), 3)

    def test_cancelled(self):
        self.box.says_no = "Not authorized: org.rpm.dnf.v0.rpm.execute_transaction"
        rc, done = self.run_plan()
        self.assertEqual((rc, done["status"]), (1, "fail"))
        self.assertEqual(done["summary"], "The administrator password prompt was cancelled or denied. No leftover was removed.")
        self.assertIsNone(L.undo_offer(set(self.box.doc["packages"])))
        self.assertTrue(L.removed_path().exists())          # written before the question, and still no "Put them back"
        self.assertIsNone(self.section()["undo"])
        self.assertEqual(self.section()["count"], 35)

    def test_started_between_the_look_and_the_removal(self):
        state = self.state()
        self.box.runs("wireplumber", "pipewire-codec-aptx.x86_64")
        rc, done = self.run_plan(state=state)
        r = done["results"]["leftovers"]
        self.assertEqual((rc, r["done"], [s["name"] for s in r["stayed"]]), (0, 33, ["pipewire-codec-aptx", "libfreeaptx"]))
        self.assertIn("pipewire-codec-aptx stays: wireplumber is using it right now. libfreeaptx stays: pipewire-codec-aptx uses it and stays.", done["summary"])

    def test_many_stay(self):
        state = self.state()
        self.box.runs("evince", "libsigc++20.x86_64")
        _rc, done = self.run_plan(state=state)
        self.assertIn(" libsigc++20 stays: evince is using it right now. 5 more stay: ", done["summary"])

    def test_the_answer_cannot_be_dropped_afterwards(self):
        with mock.patch.object(L, "forget_chosen", side_effect=OSError("No space left on device")):
            rc, done = self.run_plan()
        self.assertEqual((rc, done["status"], done["results"]["leftovers"]["done"]), (0, "ok", 35))

    def test_a_chosen_program_goes_and_comes_back(self):
        self.box.programs()
        L.choose("subversion.x86_64", facts=self.box.facts())
        n = len(self.go())
        _rc, done = self.run_plan()
        self.assertEqual(done["results"]["leftovers"]["done"], n)
        self.assertNotIn("subversion.x86_64", self.box.doc["packages"])
        self.assertIn("mercurial.x86_64", self.box.doc["packages"])
        self.assertEqual(L.load_chosen(), {})                # gone: the answer was for this once
        self.assertIn("subversion", self.section()["undo"]["names"])
        _rc, done = self.run_plan((L.UNDO_ID,))
        self.assertIn("subversion.x86_64", self.box.doc["packages"])
        self.assertEqual(done["status"], "ok")

    def test_a_script_that_failed_is_not_a_failed_removal(self):
        self.box.complains = "scriptlet failed for vpnc"
        rc, done = self.run_plan()
        self.assertEqual((rc, done["status"], done["results"]["leftovers"]["done"]), (0, "warn", 35))

    def test_unreadable(self):
        state = self.state()
        self.box.unreadable = True
        rc, done = self.run_plan(state=state)
        self.assertEqual((rc, self.box.transactions), (1, []))
        self.assertIn("The rpm database could not be read. No leftover was removed.", done["summary"])

    def test_nothing_to_remove(self):
        rc, done = self.run_plan(state={"groups": []})
        self.assertEqual((rc, self.box.transactions), (1, []))

    def test_remembered_before_it_runs(self):
        """A process killed in the middle must not lose what can be put back."""
        seen = []
        self.box.on_transaction = lambda d: seen.append(len(L.load_removed()))
        self.run_plan()
        self.assertEqual(seen, [35])

    def test_nothing_runs_when_it_cannot_be_remembered(self):
        with mock.patch.object(L, "remember_removed", side_effect=OSError("No space left on device")):
            rc, done = self.run_plan()
        self.assertEqual((rc, self.box.transactions), (1, []))

    def test_resolve_only(self):
        rc, done = self.run_plan(resolve_only=True)
        self.assertEqual((rc, self.box.transactions, L.removed_path().exists()), (0, [], False))
        self.assertIn("exactly 35 packages", done["results"]["leftovers"]["msg"])


class InARun(Base):
    ITEMS = collect_fixture()["dnf"]

    def both(self, ids=("dnf:curl", L.REMOVE_ID), **more):
        state = dict(self.state(), groups=[{"id": "dnf", "items": self.ITEMS + more.get("items", [])}])
        return self.run_plan(ids, state=state)

    def test_after_the_update_in_its_own_transaction(self):
        rc, done = self.both((L.REMOVE_ID, "dnf:curl"))          # whatever the order in the plan
        self.assertEqual([m for m, _s in self.box.transactions], ["Upgrade", "Remove"])
        self.assertEqual((rc, done["status"]), (0, "ok"))
        self.assertIn("Applied 1 package(s), 35 leftover(s) removed. Removed 35 packages", done["summary"])

    def test_the_updated_version_is_what_goes(self):
        self.both(("dnf:subversion", "dnf:subversion-libs", L.REMOVE_ID))
        self.assertIn("subversion-1.15.0-3.fc45.x86_64", self.box.transactions[1][1])

    def test_not_after_a_failed_update(self):
        with mock.patch("fake_leftovers.Box.update", lambda *a: None):         # curl never lands
            rc, done = self.both()
        self.assertEqual([m for m, _s in self.box.transactions], ["Upgrade"])
        self.assertEqual((rc, done["results"]["leftovers"]["status"]), (1, "skip"))
        self.assertIn("did not all go through", done["results"]["leftovers"]["msg"])

    def test_not_with_a_new_fedora(self):
        rel = {"id": "release:46", "source": "dnf", "op": "release", "name": "fedora-release", "to": "46", "display_name": "Fedora 46", "release": {"version": 46}}
        with mock.patch.object(self.A, "apply_release", lambda em, it, resolve_only: {
                "version": 46, "downloaded": True, "status": "ok", "size": None, "nvidia": False, "cause": None}):
            _rc, done = self.both((L.REMOVE_ID, "release:46"), items=[rel])
        self.assertEqual((self.box.transactions, done["results"]["leftovers"]["status"]), ([], "skip"))

    def test_not_while_a_held_build_is_on_trial(self):
        p = self.dir / "holds.json"
        for text, n in ((json.dumps({"holds": {"r": {"pending_trial": {"stage": "x"}}}}), 0), ("{broken", 0), (json.dumps({"holds": {"r": {}}}), 1)):
            p.write_text(text)
            self.box.transactions.clear()
            self.run_plan()
            self.assertEqual(len(self.box.transactions), n, text)

    def test_leftovers_that_would_not_go_do_not_fail_the_update(self):
        self.box.also_remove = ["fwupd"]
        rc, done = self.both()
        self.assertEqual((rc, done["status"]), (0, "warn"))
        self.assertIn("dnf would also remove fwupd", done["cause"])

    def test_a_bug_here_keeps_the_updates_result(self):
        with mock.patch.object(LA, "remove", side_effect=KeyError("x")):
            rc, done = self.both()
        self.assertEqual((rc, done["status"], done["results"]["dnf"]["installed"]), (0, "warn", 1))


class PutBack(Base):
    def setUp(self):
        super().setUp()
        self.run_plan()
        self.box.transactions.clear()
        self.box.sessions.clear()

    def test_all_of_them(self):
        rc, done = self.run_plan((L.UNDO_ID,))
        self.assertEqual((rc, done["status"], done["summary"]), (0, "ok", "Put 35 packages back."))
        self.assertEqual((self.box.transactions[0][0], self.box.sessions), ("Install", [True]))
        s = L.section(self.box.facts())
        self.assertIsNone(s["undo"])
        self.assertEqual(s["count"], 0)

    def test_what_no_repository_has(self):
        self.box.not_offered = ["vpnc"]
        rc, done = self.run_plan((L.UNDO_ID,))
        self.assertEqual((rc, done["status"]), (0, "warn"))
        self.assertIn("Put 34 packages back. Not put back: vpnc (no repository has it any more).", done["summary"])

    def test_something_new_comes_along(self):
        self.box.also = [("Install", "newdep")]
        _rc, done = self.run_plan((L.UNDO_ID,))
        self.assertIn("newdep came along", done["summary"])

    def test_never_at_the_cost_of_something_else(self):
        for action in ("Remove", "Replaced", "Upgrade", "Downgrade"):
            self.box.also = [(action, "bash")]
            rc, done = self.run_plan((L.UNDO_ID,))
            self.assertEqual((rc, self.box.transactions), (1, []), action)
            self.assertIn("Nothing was put back", done["summary"])

    def test_cancelled(self):
        self.box.says_no = "Not authorized"
        rc, done = self.run_plan((L.UNDO_ID,))
        self.assertEqual(rc, 1)
        self.assertIn("cancelled or denied. Nothing was put back.", done["summary"])

    def test_30_days(self):
        doc = json.loads(L.removed_path().read_text())
        for n, r in enumerate(doc["packages"]):
            r["at"] = (dt.datetime.now().astimezone() - dt.timedelta(days=31 if n else 29)).isoformat()
        L.removed_path().write_text(json.dumps(doc))
        self.assertEqual(L.undo_offer(set())["count"], 1)
        L.removed_path().write_text("{broken")
        self.assertIsNone(L.undo_offer(set()))

    def test_already_back(self):
        self.assertEqual(L.undo_offer({"mercurial.x86_64"})["count"], 34)


class Facts(Base):
    """rpm_facts.py itself, with fake children."""

    def setUp(self):
        super().setUp()
        importlib.reload(F)
        self.addCleanup(importlib.reload, F)
        self.calls = []
        self.answers = {"scan": (0, json.dumps({"a.x86_64": {"name": "a", "arch": "x86_64"}})), "--unneeded": (0, "a.x86_64\n\n"), "--extras": (0, ""), "--files": (0, json.dumps({"a.x86_64": ["/usr/lib64/a.so"]}))}

        def run(cmd, timeout=0, **_kw):
            key = next(k for k in self.answers if any(k in c for c in cmd))
            self.calls.append(key)
            rc, out = self.answers[key]
            return mock.Mock(returncode=rc, stdout=out, stderr="boom" if rc else "")
        toml = self.dir / "packages.toml"
        toml.write_text('version = "1.0"\n[packages]\n"a.x86_64" = {reason = "Weak Dependency"}\n')
        db = self.dir / "rpmdb.sqlite"
        db.write_text("1")
        for p in (mock.patch.object(common, "run", run), mock.patch.object(F, "REASONS", toml), mock.patch.object(F, "RPMDB", [db])):
            p.start()
            self.addCleanup(p.stop)
        self.db = db

    def test_kept_until_the_database_changes(self):
        f = F.read()
        self.assertEqual((f["packages"]["a.x86_64"]["reason"], f["unneeded"], f["extras"]), ("Weak Dependency", ["a.x86_64"], []))
        self.assertEqual(f["files"], {"a.x86_64": ["/usr/lib64/a.so"]})
        self.assertNotIn("machine", json.loads(F.cache_path().read_text()))        # what runs is never kept
        F.read()
        self.assertEqual(len(self.calls), 4)
        F.read(fresh=True)
        self.assertEqual(len(self.calls), 8)
        self.db.write_text("22")
        F.read()
        self.assertEqual(len(self.calls), 12)

    def test_a_broken_answer_is_not_kept(self):
        good, self.answers["--files"] = self.answers["--files"], (1, "")
        self.assertIsNone(F.read()["files"])
        self.assertFalse(F.cache_path().exists())
        self.answers["--files"] = good
        self.answers["--extras"] = (124, "")
        self.assertIsNone(F.read()["extras"])
        self.assertFalse(F.cache_path().exists())
        self.answers["scan"] = (1, "")
        self.assertIsNone(F.read())
        self.answers["scan"] = (0, "{half")
        self.assertIsNone(F.read())

    def test_no_reasons_file(self):
        F.REASONS.write_text("= broken")
        self.assertEqual(F.read()["packages"]["a.x86_64"]["reason"], "")

    def test_a_broken_cache_is_read_again(self):
        F.read()
        F.cache_path().write_text("[1")
        self.assertIsNotNone(F.read())
        self.assertEqual(len(self.calls), 8)

    def test_an_answer_of_the_version_before(self):
        F.read()
        F.cache_path().write_text(F.cache_path().read_text().replace('"version": 2', '"version": 1'))
        F.read()
        self.assertEqual(len(self.calls), 8)

    def test_rich_requirements(self):
        for req, want in (("libc.so.6()(64bit)", ["libc.so.6()(64bit)"]), ("(a or b)", ["a", "b"]), ("(a >= 1.2 if b)", ["a"]),
                          ("((a >= 1) if b)", ["a"]), ("(a if (b or c))", ["a"]), ("(a if b else c)", ["a", "c"]),
                          ("(libx.so.1()(64bit) or liby.so.1()(64bit))", ["libx.so.1()(64bit)", "liby.so.1()(64bit)"]), ("(a(x86-64) = 1 with a < 2)", ["a(x86-64)", "a"])):
            self.assertEqual(F.requirement_names(req), want, req)


class Collect(Base):
    """The real rivet-collect on the box: the list is complete with and without the facts."""

    def collect(self):
        import rivet_collect
        C = importlib.reload(rivet_collect)
        fx = self.dir / "fixture.json"
        fx.write_text(json.dumps(collect_fixture()))
        os.environ.update(RIVET_RPM_FACTS=str(self.dir / "box.json"), RIVET_NO_NOTIFY="1")
        with mock.patch.object(C, "STATE_PATH", self.dir / "state.json"), mock.patch.object(C, "LAST_SET_PATH", self.dir / "last.json"), \
                mock.patch.object(C.Interrupt, "install", lambda s: None):
            self.assertEqual(C.main(["--quiet", "--no-llm", "--fixture", str(fx)]), 0)
        return json.loads((self.dir / "state.json").read_text())

    def setUp(self):
        super().setUp()
        importlib.reload(F)
        self.box.path = self.dir / "box.json"
        self.box.save()

    def test_rows_and_the_leftovers(self):
        doc = self.collect()
        rows = {i["name"]: i for i in doc["groups"][0]["items"]}
        self.assertEqual(rows["kmodtool"]["needs"]["line"], "Needed by akmod-nvidia and akmods.")
        self.assertEqual((doc["leftovers"]["count"], doc["summary"]["total"]), (35, 5))         # in no count

    def test_unreadable_the_list_still_shows(self):
        (self.dir / "box.json").write_text("{broken")
        doc = self.collect()
        self.assertEqual((doc["status"], len(doc["groups"][0]["items"]), doc["leftovers"]["status"]), ("ok", 5, "unknown"))
        self.assertNotIn("needs", doc["groups"][0]["items"][0])

    def test_slow_the_list_goes_out_first(self):
        import threading
        gate, seen = threading.Event(), []
        real = L.put_needs

        def slow(*_a, **_k):
            gate.wait(10)
            return self.box.facts()

        def put(items, facts, ans=None):
            seen.append(json.loads((self.dir / "state.json").read_text()))
            return real(items, facts, ans)
        with mock.patch.object(F, "read", slow), mock.patch.object(L, "put_needs", put):
            threading.Timer(1.0, gate.set).start()
            doc = self.collect()
        self.assertEqual((seen[0]["status"], len(seen[0]["groups"][0]["items"])), ("ok", 5))       # on disk before the facts came
        self.assertNotIn("needs", seen[0]["groups"][0]["items"][0])
        self.assertEqual(doc["leftovers"]["count"], 35)


class TheDaemon(unittest.TestCase):
    def test_what_is_sent(self):
        """The two calls dnf5daemon gets, and that a removal opens a session without repositories."""
        try:
            import dnf5daemon as D
        except (ImportError, ValueError):
            self.skipTest("no PyGObject")
        d, sent = D.DnfDaemon.__new__(D.DnfDaemon), []
        d.session = None
        d._subscribe = lambda: None
        d._call = lambda iface, method, params, reply, **kw: sent.append((method, params.unpack())) or ("/s",)
        d.open(available=False)
        d.remove(["a-1-1.x86_64"])
        d.install(["a.x86_64"])
        self.assertEqual(sent, [("open_session", ({"load_system_repo": True, "load_available_repos": False},)),
                                ("remove", (["a-1-1.x86_64"], {})), ("install", (["a.x86_64"], {"skip_unavailable": True}))])


class TheBox(unittest.TestCase):
    def test_35(self):
        self.assertEqual(len(LEFT), 35)


if __name__ == "__main__":
    unittest.main()
