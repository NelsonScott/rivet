"""A made-up PC for the leftovers (2026-12-30): its rpm database, dnf's two lists and the daemon, in one JSON file.

    box = Box()                     # 35 packages nothing needs, and what an NVIDIA PC has around them
    box.install(rivet_apply)        # make_daemon, rpmdb_snapshot and rpm_facts.gather now see only this box
    box.also_remove = ["fwupd"]     # dnf's answer to a removal has one package more than was asked
    box.also = [("Install", "x")]   # ... or something that is no removal at all
    box.stop_after = 3              # the transaction dies after three packages
    box.says_no = "Not authorized"  # the polkit question is cancelled
    box.needed_again("evince-libs.x86_64", "papers.x86_64")
    box.programs()                  # six of the 35 have commands (mercurial: hg, hg-ssh)
    box.runs("wireplumber", "pipewire-codec-aptx.x86_64")       # a process has its file loaded
    box.unit("vpnc.x86_64", "vpnc@.service", enabled=True)      # it ships that unit, and it is switched on
    box.wallpaper("f44-backgrounds-base.noarch")

What runs, which units are on and the wallpaper are the box's own too (`machine`, for in_use.look): with a box,
nothing of this PC's /proc, systemd or settings is read. The file is what RIVET_RPM_FACTS wants, so the real rivet-collect reads the same box (e2e `leftovers`). Nothing
here talks to D-Bus, rpm, dnf or polkit. Used by backend/tests/test_leftovers.py, app/qa/fake-apply.py, app/selftest.py.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

# (name, arch, version, bytes, what it is, who uses it): what a real Fedora had left over after an upgrade
LEFT = [
    ("mercurial", "x86_64", "7.2.6-1.fc45", 35002409, "Mercurial -- a distributed SCM", []),
    ("f44-backgrounds-base", "noarch", "44.0.0-2.fc45", 9812857, "Base images for Fedora Linux 44 default background", ["f44-backgrounds-gnome"]),
    ("flashrom", "x86_64", "1.6.0-6.fc45", 7280129, "Simple program for reading/writing flash chips content", []),
    ("gtkmm3.0", "x86_64", "3.24.11-3.fc45", 5371881, "C++ interface for the GTK+ library", []),
    ("subversion", "x86_64", "1.15.0-2.fc45", 5362191, "A Modern Concurrent Version Control System", []),
    ("nm-connection-editor", "x86_64", "1.36.0-8.fc45", 5007377, "A network connection configuration editor for NetworkManager", []),
    ("subversion-libs", "x86_64", "1.15.0-2.fc45", 4673988, "Libraries for Subversion Version Control system", ["subversion"]),
    ("qpdf-libs", "x86_64", "12.4.2-1.fc45", 3201915, "QPDF library for transforming PDF files", []),
    ("glibmm2.4", "x86_64", "2.66.10-1.fc45", 3011949, "C++ interface for the GLib library", ["gtkmm3.0", "pangomm", "atkmm"]),
    ("graphviz-libs", "x86_64", "15.1.1-2.fc45", 1343918, "Graphviz libraries", []),
    ("evince-libs", "x86_64", "48.1-11.fc45", 1221203, "Libraries for the evince document viewer", ["evince-djvu"]),
    ("texlive-lib", "x86_64", "12:20260301-114.fc45", 1208332, "Shared libraries needed for TeX-related programs", []),
    ("libbabeltrace", "x86_64", "1.5.11-22.fc45", 531285, "Common Trace Format Babel Tower", []),
    ("atkmm", "x86_64", "2.28.5-3.fc45", 382685, "C++ interface for the ATK library", ["gtkmm3.0"]),
    ("gspell", "x86_64", "1.14.6-1.fc45", 369571, "Spell-checking library for GTK+", ["evince-libs"]),
    ("pangomm", "x86_64", "2.46.5-1.fc45", 257394, "C++ interface for Pango", ["gtkmm3.0"]),
    ("vpnc", "x86_64", "0.5.3^20241114.git11e15a1-5.fc45", 235492, "IPSec VPN client compatible with Cisco equipment", []),
    ("libjcat", "x86_64", "0.2.6-1.fc45", 218740, "Library for reading Jcat files", []),
    ("cairomm", "x86_64", "1.14.6-1.fc45", 208039, "C++ API for the cairo graphics library", ["gtkmm3.0", "pangomm"]),
    ("libserf", "x86_64", "1.3.10-15.fc45", 150404, "High-Performance Asynchronous HTTP Client Library", ["subversion-libs"]),
    ("drpm", "x86_64", "0.5.3-4.fc45", 134463, "A library for making, reading and applying deltarpm packages", []),
    ("poppler-cpp", "x86_64", "26.08.0-2.fc45", 133300, "Pure C++ wrapper for poppler", []),
    ("sudo-python-plugin", "x86_64", "1.9.17-19.p2.fc45", 106484, "Python plugin for sudo", []),
    ("libjaylink", "x86_64", "0.5.0-1.fc45", 103798, "Library for SEGGER J-Link devices", []),
    ("libsigc++20", "x86_64", "2.12.2-3.fc45", 94836, "Typesafe signal framework for C++", ["glibmm2.4", "cairomm"]),
    ("libspectre", "x86_64", "0.2.12-12.fc45", 91550, "A library for rendering PostScript(TM) documents", ["evince-libs"]),
    ("libftdi", "x86_64", "1.5-27.fc45", 91334, "Library to program and control the FTDI USB controller", ["flashrom"]),
    ("linux-atm-libs", "x86_64", "2.5.1-46.fc44", 74487, "Linux ATM API library", []),
    ("perl-IPC-System-Simple", "noarch", "1.30-18.fc45", 73374, "Run commands simply, with detailed diagnostics", []),
    ("evince-djvu", "x86_64", "48.1-11.fc45", 60025, "Evince backend for djvu documents", []),
    ("perl-Params-Util", "x86_64", "1.102-22.fc45", 59814, "Simple standalone param-checking functions", []),
    ("libfreeaptx", "x86_64", "0.2.2-4.fc45", 54408, "Open Source implementation of Audio Processing Technology", ["pipewire-codec-aptx"]),
    ("pipewire-codec-aptx", "x86_64", "1.6.11-1.fc45", 54202, "PipeWire Bluetooth aptX codec plugin", []),
    ("perl-AutoLoader", "noarch", "5.74-527.fc45", 21076, "Load subroutines only on demand", []),
    ("f44-backgrounds-gnome", "noarch", "44.0.0-2.fc45", 706, "Fedora Linux 44 default wallpaper for Gnome", []),
]
# (name, arch, version, bytes, what it is, who needs it, dnf's reason)
AROUND = [
    ("kernel", "x86_64", "7.3.11-300.fc45", 0, "The Linux kernel", [], "User"),
    ("akmods", "noarch", "0.6.2-14.fc45", 60000, "Automatic kmods build and install tool", ["akmod-nvidia"], "Dependency"),
    ("akmod-nvidia", "x86_64", "3:620.85.02-1.fc45", 60000, "Akmod package for nvidia kernel module(s)", [], "User"),
    ("kmodtool", "noarch", "1.2.1-2.fc45", 28130, "Tool for building kmod packages", ["akmods", "akmod-nvidia"], "Dependency"),
    ("curl", "x86_64", "8.18.0-9.fc45", 700000, "A utility for getting files from remote servers", ["git-core", "rpm-build", "dracut-network", "cmake", "fwupd", "gh"], "Dependency"),
    ("fwupd", "x86_64", "2.1.8-1.fc45", 9000000, "Firmware update daemon", ["gnome-software"], "Dependency"),
    ("git-core", "x86_64", "2.53.0-1.fc45", 26000000, "Core package of git with minimal functionality", [], "User"),
    ("gh", "x86_64", "2.90.0-1.fc45", 50000000, "GitHub's official command line tool", [], "User"),
    ("gnome-software", "x86_64", "50.2-1.fc45", 9000000, "A software center for GNOME", [], "Group"),
    ("htop", "x86_64", "3.5.0-1.fc45", 400000, "Interactive process viewer", [], "User"),
]
# what an update would bring, for the list (rivet-collect --fixture)
PENDING = [("kmodtool", "noarch", "1.2.1-3.fc45", 18000), ("curl", "x86_64", "8.18.0-10.fc45", 245961), ("htop", "x86_64", "3.5.1-1.fc45", 210000),
           ("subversion", "x86_64", "1.15.0-3.fc45", 1100000), ("subversion-libs", "x86_64", "1.15.0-3.fc45", 1500000)]
# what a person can start in six of them, and the units two of them bring (the same Fedora)
PROGRAMS = {"mercurial": ["hg", "hg-ssh"], "flashrom": ["flashrom"], "nm-connection-editor": ["nm-connection-editor"], "libjcat": ["jcat-tool"],
            "subversion": ["svn", "svnadmin", "svndumpfilter", "svnfsfs", "svnlook", "svnrdump", "svnserve", "svnsync", "svnversion"],
            "vpnc": ["cisco-decrypt", "vpnc", "vpnc-disconnect"]}


def _files(name: str) -> list[str]:
    return [f"/usr/share/doc/{name}", f"/usr/share/doc/{name}/README", f"/usr/lib64/rivet-box/{name}.so.1"]


def _evr(v: str) -> str:
    return v if ":" in v else "0:" + v


def default_doc() -> dict:
    arch = {n: a for n, a, *_ in LEFT + AROUND}
    pkgs = {}
    for row in [(*r, "Dependency") for r in LEFT] + AROUND:
        name, a, v, size, what, users, reason = row
        pkgs[f"{name}.{a}"] = {"name": name, "arch": a, "evrs": [_evr(v)], "summary": what, "size": size, "reason": reason,
                               "needed_by": sorted(f"{u}.{arch.get(u, 'x86_64')}" for u in users), "recommended_by": []}
    left = [f"{n}.{a}" for n, a, *_ in LEFT]
    return {"packages": pkgs, "unneeded": left, "extras": [], "removed": {}, "files": {na: _files(na.rsplit(".", 1)[0]) for na in left},
            "machine": {"running": [["gnome-shell", ["/usr/bin/gnome-shell", "/usr/lib64/libc.so.6"]]], "units": {"system": {}, "user": {}}, "wallpapers": []}}


class Box:
    def __init__(self, path: str | Path | None = None, doc: dict | None = None):
        self.path = Path(path) if path else None
        self.doc = doc or (json.loads(self.path.read_text()) if self.path and self.path.exists() else default_doc())
        self.also_remove: list[str] = []
        self.also: list[tuple[str, str]] = []
        self.leaves: list[str] = []            # names dnf would not remove although asked
        self.stop_after: int | None = None
        self.says_no: str | None = None
        self.complains: str | None = None      # everything lands, and a script failed
        self.not_offered: list[str] = []       # names no repository has when they are put back
        self.unreadable = False
        self.on_transaction = None
        self.transactions: list[tuple[str, list[str]]] = []
        self.sessions: list[bool] = []         # `available` of every session opened
        self.pace = 0.0

    def save(self):
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.doc))

    # -- what the backend sees
    def facts(self):
        return None if self.unreadable else json.loads(json.dumps({k: self.doc[k] for k in ("packages", "unneeded", "extras", "files", "machine")}))

    def snapshot(self):
        snap: dict = {}
        for p in ({} if self.unreadable else self.doc["packages"]).values():
            snap.setdefault(p["name"], set()).update((e, p["arch"]) for e in p["evrs"])
        return snap

    def install(self, apply_mod=None):
        import rpm_facts
        rpm_facts.gather = self.facts
        rpm_facts.stamp = lambda: None
        if apply_mod is not None:
            apply_mod.make_daemon = lambda on_event: BoxDaemon(self, on_event)
            apply_mod.rpmdb_snapshot = self.snapshot
        return self

    # -- stories
    def needed_again(self, na: str, by: str):
        self.doc["packages"][na]["needed_by"].append(by)
        self.doc["packages"].setdefault(by, {"name": by.rsplit(".", 1)[0], "arch": by.rsplit(".", 1)[1], "evrs": ["0:1-1"], "summary": "",
                                             "size": 1, "needed_by": [], "recommended_by": [], "reason": "User"})
        self.doc["unneeded"].remove(na)

    def add_leftover(self, name, arch="x86_64", reason="Dependency", evrs=("0:1-1",)):
        na = f"{name}.{arch}"
        self.doc["packages"][na] = {"name": name, "arch": arch, "evrs": list(evrs), "summary": "", "size": 1000, "needed_by": [],
                                    "recommended_by": [], "reason": reason}
        self.doc["unneeded"].append(na)
        self.doc["files"][na] = _files(name)
        return na

    def programs(self):
        for name, cmds in PROGRAMS.items():
            self.doc["files"][f"{name}.x86_64"] += [f"/usr/bin/{c}" for c in cmds]
        return self

    def runs(self, comm: str, na: str, file: str | None = None):
        """A process has a file of it loaded (or `file`)."""
        self.doc["machine"]["running"].append([comm, [file or self.doc["files"][na][-1]]])

    def unit(self, na: str, unit: str, scope: str = "system", **state):
        self.doc["files"][na].append(f"/usr/lib/systemd/{scope}/{unit}")
        self.doc["machine"]["units"][scope][unit] = state

    def wallpaper(self, na: str):
        self.doc["files"][na].append(f"/usr/share/backgrounds/{na}.jxl")
        self.doc["machine"]["wallpapers"] = [f"/usr/share/backgrounds/{na}.jxl"]

    # -- what a transaction does
    def drop(self, na: str):
        p = self.doc["packages"].pop(na, None)
        if p:
            self.doc["removed"][na] = p
        self.doc["unneeded"] = [x for x in self.doc["unneeded"] if x != na]
        for q in self.doc["packages"].values():
            q["needed_by"] = [x for x in q["needed_by"] if x != na]

    def add(self, na: str):
        p = self.doc["removed"].pop(na, None) or {"name": na.rsplit(".", 1)[0], "arch": na.rsplit(".", 1)[1], "evrs": ["0:1-1"], "summary": "",
                                                  "size": 1, "needed_by": [], "recommended_by": []}
        self.doc["packages"][na] = dict(p, reason="User")

    def update(self, name: str, evr: str):
        for p in self.doc["packages"].values():
            if p["name"] == name:
                p["evrs"] = [_evr(evr)]


class BoxDaemon:
    """dnf5daemon.DnfDaemon as leftovers_apply (and an update of the box's packages) uses it."""

    def __init__(self, box: Box, on_event):
        self.b, self.on_event, self.errors, self.mode, self.specs = box, on_event, [], None, []

    def open(self, *, available=True):
        self.b.sessions.append(available)
        return "/fake/session"

    def close(self):
        pass

    def expire_cache(self):
        return True

    def problems(self):
        return []

    def remove(self, specs):
        self.mode, self.specs = "Remove", list(specs)

    def install(self, specs):
        self.mode, self.specs = "Install", list(specs)

    def upgrade(self, specs):
        self.mode, self.specs = "Upgrade", list(specs)

    def _entry(self, action, name, arch, evr):
        epoch, _, vr = _evr(evr).partition(":")
        v, _, r = vr.rpartition("-")
        return ("Package", action, "User", {}, {"name": name, "epoch": epoch, "version": v, "release": r, "arch": arch, "full_nevra": f"{name}-{epoch}:{v}-{r}.{arch}"})

    def _picked(self):
        """The packages the specs mean: a removal names each one with its exact version."""
        pkgs = self.b.doc["packages"]
        if self.mode == "Remove":
            exact = {f"{p['name']}-{e.removeprefix('0:')}.{p['arch']}": na for na, p in pkgs.items() for e in p["evrs"]}
            return [exact[s] for s in self.specs if s in exact and pkgs[exact[s]]["name"] not in self.b.leaves]
        return [s for s in self.specs if s not in pkgs and s.rsplit(".", 1)[0] not in self.b.not_offered]

    def resolve(self):
        pkgs, out = self.b.doc["packages"], []
        if self.mode == "Upgrade":
            for name, arch, to, _size in PENDING:
                if name in self.specs:
                    out += [self._entry("Upgrade", name, arch, to), self._entry("Replaced", name, arch, pkgs[f"{name}.{arch}"]["evrs"][0])]
        for na in self._picked() if self.mode != "Upgrade" else []:
            p = pkgs.get(na) or self.b.doc["removed"].get(na) or {"name": na.rsplit(".", 1)[0], "arch": na.rsplit(".", 1)[1], "evrs": ["0:1-1"]}
            out.append(self._entry(self.mode, p["name"], p["arch"], p["evrs"][0]))
        for name in self.b.also_remove if self.mode == "Remove" else []:
            out.append(self._entry("Remove", name, "x86_64", "1-1"))
        for action, name in self.b.also if self.mode != "Upgrade" else []:
            out.append(self._entry(action, name, "x86_64", "1-1"))
        return out, 0

    def do_transaction(self, *, comment="Rivet", timeout_s=7200):
        import time
        self.b.transactions.append((self.mode, list(self.specs)))
        if self.b.on_transaction:
            self.b.on_transaction(self)
        if self.b.says_no and self.mode != "Upgrade":
            self.errors.append(self.b.says_no)
            raise RuntimeError(self.b.says_no)
        if self.mode == "Upgrade":
            for name, _arch, to, _size in PENDING:
                if name in self.specs:
                    self.b.update(name, to)
                    self.on_event("install", "progress", 50, name, name)
            self.b.save()
            return True
        todo = self._picked() + [f"{n}.x86_64" for a, n in self.b.also if a == "Install" and self.mode == "Install"]
        self.on_event("install", "start", 0, f"Installing {len(todo)} packages…", None)
        for n, na in enumerate(todo, 1):
            if self.b.stop_after is not None and n > self.b.stop_after:
                self.errors.append("scriptlet failed for " + na)
                self.b.save()
                return False
            (self.b.drop if self.mode == "Remove" else self.b.add)(na)
            self.on_event("install", "progress", int(100 * n / len(todo)), f"{self.mode} {na}", na)
            time.sleep(self.b.pace)
        self.b.save()
        if self.b.complains:
            self.errors.append(self.b.complains)
        return True


def collect_fixture(box: Box | None = None) -> dict:
    """Raw source output for `rivet-collect --fixture`: the pending updates of the box (with a box: those not in yet)."""
    have = {n: v for n, _a, v, *_ in LEFT + AROUND}
    items = [{"id": f"dnf:{n}", "source": "dnf", "name": n, "display_name": n, "from": have[n], "to": to, "size_bytes": size, "ref": f"{n}-{to}.{a}",
              "advisory": None, "notes_excerpt": "", "notes_url": None} for n, a, to, size in PENDING
             if box is None or _evr(have[n]) in (box.doc["packages"].get(f"{n}.{a}") or {"evrs": []})["evrs"]]
    return {"dnf": items, "flatpak": [], "fwupd": [], "steam_running": False}


if __name__ == "__main__":            # fake_leftovers.py BOX.json FIXTURE.json: the two files a real rivet-collect needs
    Box(sys.argv[1]).save()
    Path(sys.argv[2]).write_text(json.dumps(collect_fixture()))
