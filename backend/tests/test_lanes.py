"""Side by side (2026-12-30): which ticked row runs where, and what several rivet-apply at once may not break.
The running itself (bridge, page) is in app/selftest.py "side by side" and e2e `other-lanes`."""
import ast
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_TMP = tempfile.TemporaryDirectory()
os.environ.setdefault("RIVET_STATE_DIR", _TMP.name)
os.environ.setdefault("RIVET_CONFIG_DIR", os.path.join(_TMP.name, "config"))
BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
import common  # noqa: E402
import lanes  # noqa: E402
import other_fix  # noqa: E402


def row(rid, **k):
    src = rid.partition(":")[0]
    d = {"id": rid, "source": src, "status": "ok", "action": "ha_install" if src == "ha" else "update"}
    if src == "machine":
        d.update(machine=rid.split(":")[1], machine_label=rid.split(":")[1].title())
    return dict(d, **k)


ROWS = {r["id"]: r for r in [
    row("npm:a"), row("uv:b"), row("machine:laptop:brew", confirm=True), row("machine:laptop:su-x"), row("machine:nas:apt"),
    row("ha:update.os", kind="os"), row("ha:update.core", kind="core"), row("ha:update.lamp", kind="firmware"),
    row("ha:update.sup", kind="supervisor"), row("ha:update.addon", kind="addon"), row("ha:update.integ", kind="integration"),
    row("npm:script", action="local"), row("ha:update.lamp2", kind="firmware", action="local"),
    row("npm:copy", action="copy"), row("machine:laptop:su-macos", action="restart_update"),
    row("machine:laptop:tailscale", action="turn_on"), row("machine:nas:old", button="Clean up")]}


def plan(ids, **k):
    return {ln["id"]: ln for ln in lanes.plan(ROWS, ids, **k)}


class ThePlan(unittest.TestCase):
    def test_each_place_has_one_lane_in_the_ticked_order(self):
        p = plan(["machine:nas:apt", "uv:b", "ha:update.addon", "machine:laptop:su-x", "npm:a", "machine:laptop:brew"], system=True)
        self.assertEqual(list(p), ["pc", "m:nas", "m:laptop", "ha"])
        self.assertEqual(p["pc"]["queue"], [lanes.SYSTEM, "uv:b", "npm:a"])
        self.assertEqual(p["m:laptop"]["queue"], ["machine:laptop:su-x", "machine:laptop:brew"])
        self.assertEqual((p["m:nas"]["label"], p["ha"]["label"], p["pc"]["label"]), ("Nas", "Home Assistant", "This PC"))

    def test_home_assistant_ends_with_firmware_supervisor_core_os(self):
        p = plan(["ha:update.os", "ha:update.core", "ha:update.integ", "ha:update.sup", "ha:update.lamp", "ha:update.addon"])
        self.assertEqual(p["ha"]["queue"], ["ha:update.integ", "ha:update.addon", "ha:update.lamp", "ha:update.sup",
                                            "ha:update.core", "ha:update.os"])

    def test_own_scripts_are_a_lane_of_their_own_and_the_last(self):
        p = plan(["npm:script", "ha:update.lamp2", "ha:update.core", "npm:a"])
        self.assertEqual(list(p), ["pc", "ha", "local"])
        self.assertEqual(p["local"]["queue"], ["npm:script", "ha:update.lamp2"])

    def test_what_may_not_be_ticked_is_refused_where_it_belongs(self):
        p = plan(["npm:copy", "npm:gone", "machine:laptop:su-macos", "machine:laptop:tailscale", "machine:nas:old", "machine:lost:apt", "ha:update.gone"])
        self.assertTrue(all(ln["queue"] == [] for ln in p.values()))
        self.assertEqual({k: ln["refused"] for k, ln in p.items()},
                         {"pc": ["npm:copy", "npm:gone"], "m:laptop": ["machine:laptop:su-macos", "machine:laptop:tailscale"],
                          "m:nas": ["machine:nas:old"], "m:lost": ["machine:lost:apt"], "ha": ["ha:update.gone"]})

    def waits(self, *names, system=True):
        ids = ["npm:a", "machine:laptop:brew", "machine:nas:apt", "ha:update.addon", "npm:script"]
        p = plan(ids, system=system, packages=lanes.package_names(["dnf:" + n for n in names]))
        self.assertEqual((p["pc"]["waits"], p["local"]["waits"]), (None, None))
        got = {p[k]["waits"] for k in ("m:laptop", "m:nas", "ha")}
        self.assertEqual(len(got), 1, "all of them or none")
        return got.pop()

    def test_an_ordinary_day_is_side_by_side(self):
        """Near misses too: only what is named waits."""
        self.assertIsNone(self.waits("kernel", "firefox", "tailscale-gnome", "python3-requests", "python3-devel", "openssl",
                                     "systemdgenie", "nftables-devel", "libssh", "mesa-libGL", "gnome-shell", "networkmanager"))
        self.assertIsNone(self.waits("glibc", system=False))
        self.assertIsNone(self.waits())

    def test_other_kinds_of_item_never_count(self):
        self.assertEqual(lanes.package_names(["flatpak:tailscale", "fwupd:systemd", "release:45", "dnf:nano"]), ["nano"])
        self.assertEqual(lanes.package_names(["dnf:x"], [{"items": [{"id": "dnf:x", "name": "tailscale"}]}, None]), ["tailscale"])

    def test_a_package_that_comes_along_counts(self):
        """openssl alone is ticked; openssl-libs is the same build, so dnf brings it."""
        r = lambda n, to: {"id": "dnf:" + n, "name": n, "to": to}
        groups = [{"items": [r("openssl", "3.5.2-1"), r("openssl-libs", "3.5.2-1"), r("tailscale", "1.90-1"), r("nano", "9-1")]}]
        self.assertEqual(lanes.package_names(["dnf:openssl"], groups), ["openssl", "openssl-libs"])
        self.assertEqual(lanes.package_names(["dnf:nano"], groups), ["nano"])

    def test_the_sentence_is_plain(self):
        self.assertEqual(self.waits("firefox", "tailscale"), "This starts when the system updates are over: they replace tailscale, "
                         "which restarts the connection other machines can be reached over.")


def _family(pattern, names):
    def test(self):
        for name in names:
            self.assertIn("replace %s, which " % name, self.waits("kernel", name) or "")
    test.__doc__ = "%s: machines and Home Assistant wait for the system update" % pattern
    return test


FAMILIES = {"tailscale": ["tailscale"], "NetworkManager*": ["NetworkManager", "NetworkManager-wifi", "NetworkManager-libnm"],
            "wpa_supplicant": ["wpa_supplicant"], "firewalld*": ["firewalld", "firewalld-filesystem"], "nftables": ["nftables"],
            "iptables*": ["iptables-nft", "iptables-libs"], "systemd": ["systemd"], "systemd-*": ["systemd-resolved", "systemd-networkd", "systemd-libs"],
            "openssh*": ["openssh", "openssh-clients"], "python3": ["python3"], "python3-libs": ["python3-libs"], "glibc*": ["glibc", "glibc-common"],
            "openssl-libs": ["openssl-libs"], "avahi*": ["avahi", "avahi-libs"], "nss-mdns": ["nss-mdns"], "rivet-updater": ["rivet-updater"]}
for _p, _n in FAMILIES.items():
    setattr(ThePlan, "test_waits_for_" + "".join(c if c.isalnum() else "_" for c in _p) + ("any" if _p.endswith("*") else ""), _family(_p, _n))


class TheList(unittest.TestCase):
    def test_every_family_has_its_test_and_its_words(self):
        self.assertEqual({p for p, _ in lanes.SHAKES}, set(FAMILIES))
        self.assertTrue(all(w and not w.endswith(".") for _, w in lanes.SHAKES))


class ThePlanGoesOn(unittest.TestCase):
    def test_only_the_system_update(self):
        self.assertEqual([(ln["id"], ln["queue"], ln["ids"]) for ln in lanes.plan({}, [], system=True)], [("pc", [lanes.SYSTEM], [])])

    def test_every_row_is_in_exactly_one_place(self):
        ids = list(ROWS)
        got = [r for ln in lanes.plan(ROWS, ids, system=True) for r in ln["queue"] + ln["refused"] if r != lanes.SYSTEM]
        self.assertEqual(sorted(got), sorted(ids))

    def test_the_safe_ones_stay_one_after_the_other(self):
        p = lanes.plan(ROWS, ["npm:a", "ha:update.addon", "uv:b"], one=True)
        self.assertEqual([ln["queue"] for ln in p], [["npm:a", "ha:update.addon", "uv:b"]])

    def test_the_module_only_plans(self):
        tree = ast.parse((BACKEND / "lanes.py").read_text())
        names = {n.name for x in ast.walk(tree) if isinstance(x, ast.Import) for n in x.names} | {
            x.module for x in ast.walk(tree) if isinstance(x, ast.ImportFrom)}
        self.assertEqual(names, {"__future__"})


def _run_all(codes, state):
    env = dict(os.environ, RIVET_STATE_DIR=str(state), RIVET_CONFIG_DIR=str(state / "config"), PYTHONPATH=str(BACKEND))
    ps = [subprocess.Popen([sys.executable, "-c", c], env=env, stderr=subprocess.PIPE, text=True) for c in codes]
    return [(p.wait(60), p.communicate()[1]) for p in ps]


class ThreeWriters(unittest.TestCase):
    """Three rivet-apply processes patch one state.json. Without the lock this loses rows every time."""
    N = 25

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)

    def test_state_json(self):
        items = [{"id": f"{w}:{i}", "source": "npm", "status": "ok", "n": 0} for w in "abc" for i in range(self.N)]
        path = self.dir / "state.json"
        path.write_text(json.dumps({"schema": 1, "status": "ok", "groups": [], "elsewhere": {"items": items}}))
        code = ("import elsewhere_apply as E, common\n"
                "for i in range(%d):\n"
                "    E.patch_state({'id': '%s:%%d' %% i, 'source': 'npm', 'status': 'updated', 'n': 1})\n")
        for rc, err in _run_all([code % (self.N, w) for w in "abc"], self.dir):
            self.assertEqual(rc, 0, err)
        got = json.loads(path.read_text())["elsewhere"]["items"]
        self.assertEqual([i["id"] for i in got if i.get("n") != 1], [], "a row another writer put back")
        self.assertEqual(len(got), 3 * self.N)

    def test_what_is_left_on_two_machines(self):
        code = ("import machines_left as L\n"
                "for i in range(%d):\n"
                "    L.record('%s', 'brew', {'pkg%%d' %% i: ('1.0', 'no')}, [])\n")
        for rc, err in _run_all([code % (self.N, m) for m in ("laptop", "nas", "mini")], self.dir):
            self.assertEqual(rc, 0, err)
        doc = json.loads((self.dir / "machines-left.json").read_text())
        self.assertEqual({m: len(doc[m]["brew"]) for m in ("laptop", "nas", "mini")}, dict.fromkeys(("laptop", "nas", "mini"), self.N))

    def test_nobody_takes_the_lock_twice(self):
        """state_lock is not re-entrant: a second one in the same call would wait out its 10 s."""
        for p in BACKEND.glob("*.py"):
            for w in ast.walk(ast.parse(p.read_text())):
                if isinstance(w, ast.With) and any("state_lock" in ast.dump(i) for i in w.items):
                    inner = [ast.unparse(c.func) for b in w.body for c in ast.walk(b) if isinstance(c, ast.Call)]
                    for bad in ("state_lock", "patch_state", "record", "ML.record", "ML.current", "forget", "recheck"):
                        self.assertNotIn(bad, inner, f"{p.name}:{w.lineno}")


class TheRunLock(unittest.TestCase):
    def test_the_routine_waits_for_all_of_them(self):
        """Several clicked runs share the lock; the routine needs it alone, and the other way round."""
        import run_lock
        with tempfile.TemporaryDirectory() as t:
            code = ("import run_lock, sys, contextlib\n"
                    "with run_lock.%s as got:\n"
                    "    print('yes' if got in (None, True) else 'no')\n    sys.stdout.flush()\n    sys.stdin.read()\n")
            env = dict(os.environ, RIVET_STATE_DIR=t, PYTHONPATH=str(BACKEND))

            def hold(what):
                p = subprocess.Popen([sys.executable, "-c", code % what], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
                return p, p.stdout.readline().strip()
            self.assertTrue(callable(getattr(run_lock, "app_run")))
            a, b, c = hold("app_run()"), hold("app_run()"), hold("app_run()")
            r = hold("routine('NAS')")
            for p, _ in (a, b, c, r):
                p.communicate("")
            r2 = hold("routine('NAS')")
            late = hold("app_run()")
            for p, _ in (r2, late):
                p.communicate("")
        self.assertEqual([x[1] for x in (a, b, c, r, r2, late)], ["yes", "yes", "yes", "no", "yes", "no"])


class TheLogs(unittest.TestCase):
    def test_a_lane_has_its_own_file_and_a_strict_name(self):
        old = os.environ.pop("RIVET_LANE", None)
        try:
            for lane, want in (("m-laptop", "apply-m-laptop.log"), ("ha", "apply-ha.log"), ("", "apply.log"),
                               ("../../x", "apply.log"), ("A b", "apply.log"), ("ha\n", "apply.log")):
                os.environ["RIVET_LANE"] = lane
                self.assertEqual(common.apply_log_name(), want, repr(lane))
        finally:
            os.environ.pop("RIVET_LANE", None)
            if old is not None:
                os.environ["RIVET_LANE"] = old

    def test_fix_it_finds_the_newest_run_of_the_row_in_any_of_them(self):
        def run(ts, what):
            return "".join(json.dumps(e) + "\n" for e in (
                {"ts": ts, "step": "other", "log": what}, {"ts": ts, "step": "done", "status": "fail", "other": {"id": "ha:x"}}))
        with tempfile.TemporaryDirectory() as t:
            old, other_fix.LOG_DIR = other_fix.LOG_DIR, Path(t)
            try:
                (Path(t) / "apply.log").write_text(run("2026-12-29T10:00:00-05:00", "old one"))
                (Path(t) / "apply-ha.log").write_text(run("2026-12-30T10:00:00-05:00", "new one"))
                self.assertIn("new one", "".join(other_fix.apply_excerpt("ha:x")))
                (Path(t) / "apply.log").write_text(run("2026-12-31T10:00:00-05:00", "newest"))
                self.assertIn("newest", "".join(other_fix.apply_excerpt("ha:x")))
                self.assertEqual(other_fix.apply_excerpt("ha:never"), [])
            finally:
                other_fix.LOG_DIR = old


if __name__ == "__main__":
    unittest.main()
