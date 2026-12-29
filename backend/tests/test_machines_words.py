#!/usr/bin/env python3
"""The one short sentence of an Other-machines row (backend/machines_words.py, 2026-12-27 r).

Against the same canned ssh answers as test_machines: `reason` is short, `detail` keeps every word
the collector had, and nothing but those two fields (and `self_handled` on macOS) moves.

    python3 backend/tests/test_machines_words.py
"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_machines as T  # noqa: E402  (sets the scratch state and config dirs, the canned answers)

import machines_words as W  # noqa: E402

MAC, PI = T.MAC, T.PI


class Homebrew(unittest.TestCase):
    def test_a_major_jump_is_named_and_the_rest_is_routine(self):
        rows, _, _ = T.one(MAC, T.mac_out())
        b = rows["brew"]
        self.assertEqual(b["reason"], "ffmpeg jumps from 7 to 9. The other 3 are routine.")
        self.assertIn("1 major jump among the ones you installed (ffmpeg 7 → 9)", b["detail"])
        self.assertIn("4 behind: 2 you installed, 1 dependency, 1 app.", b["detail"])

    def test_no_jump_counts_what_is_behind(self):
        doc = json.loads(T.BREW)
        doc["formulae"], doc["casks"] = doc["formulae"][1:3], []
        rows, _, _ = T.one(MAC, T.mac_out(brew=json.dumps(doc)))
        self.assertEqual(rows["brew"]["reason"], "1 you installed, 1 dependency, all routine.")
        self.assertEqual(rows["brew"]["detail"], "2 behind: 1 you installed, 1 dependency.")

    def test_one_package_is_its_name(self):
        row = {"id": "machine:laptop:brew", "members": [{"name": "maccy", "cask": True, "leaf": True, "severity": "minor"}]}
        self.assertEqual(W.brew(row, ""), "maccy, an app.")
        row["members"][0].update(cask=False, name="jq")
        self.assertEqual(W.brew(row, ""), "jq.")

    def test_an_old_list_is_the_sentence(self):
        rows, _, _ = T.one(MAC, T.mac_out(list_age=60))
        self.assertEqual(rows["brew"]["reason"], "Homebrew's list is from 60 days ago: more may be behind.")
        self.assertTrue(rows["brew"]["detail"].startswith("Homebrew last refreshed its own list 60 days ago"))

    def test_what_is_not_live_is_not_counted(self):
        ms = [{"name": "maccy", "cask": True, "leaf": True, "severity": "minor"},
              {"name": "openssl@3", "stuck": "Homebrew disabled it", "severity": "minor"},
              {"name": "icu4c@77", "leftover": True}, {"name": "rar", "disabled": "it fails Gatekeeper", "cask": True},
              {"name": "old", "disabled": "x", "kept": True}]
        self.assertEqual(W.brew({"members": ms}, ""), "maccy, an app.")
        self.assertEqual(W.brew({"members": ms[1:]}, ""), "1 leftover nothing uses.")
        self.assertEqual(W.brew({"members": [ms[1], ms[3], ms[4]]}, ""), "Homebrew no longer offers rar.")
        self.assertEqual(W.brew({"members": [ms[1]]}, ""), "Could not be updated: openssl@3.")
        self.assertIsNone(W.brew({"members": [ms[4]]}, ""))

    def test_two_jumps(self):
        ms = [{"name": n, "leaf": True, "severity": "major", "installed": "1.0", "latest": "2.0"} for n in ("a", "b")]
        self.assertEqual(W.brew({"members": ms + [{"name": "c", "severity": "patch"}]}, ""),
                         "a and b jump a major version. The other one is routine.")


class Apt(unittest.TestCase):
    def test_what_the_nightly_run_left(self):
        rows, _, _ = T.one(PI, T.deb_out(apt=T.APT_THIRD, lists_h=9, run_h=6))
        a = rows["apt"]
        self.assertEqual(a["reason"], "grafana. The nightly run left it out.")
        self.assertIn("left this one", a["detail"])

    def test_it_installs_itself(self):
        rows, _, _ = T.one(PI, T.deb_out(apt=T.APT_PLAIN, lists_h=2, run_h=6))
        a = rows["apt"]
        self.assertEqual((a["self_handled"], a["reason"]), (True, "Installs itself at the next nightly run."))
        self.assertIn("installs these itself at its next nightly run", a["detail"])

    def test_security_the_run_did_not_take(self):
        rows, _, _ = T.one(PI, T.deb_out(apt=T.APT_SEC, lists_h=9, run_h=6))
        self.assertEqual(rows["apt"]["risk"], "red")
        self.assertEqual(rows["apt"]["reason"], "1 security update: libssl3t64. The nightly run did not take it.")

    def test_a_box_that_does_not_patch_itself(self):
        rows, _, _ = T.one(PI, T.deb_out(apt=T.APT_PLAIN, timer="disabled"))
        self.assertEqual(rows["apt"]["reason"], "Nothing installs these by itself on Pi.")


class TheRest(unittest.TestCase):
    def test_apple_rows_keep_the_fact_and_lose_the_errand(self):
        rows, entry, _ = T.one(MAC, T.mac_out())
        o, c = rows["su-macos"], rows["su-command-line-tools-for-xcode"]
        self.assertEqual((o["reason"], o["self_handled"]), ("Installing it restarts the Mac.", True))
        self.assertIn("by itself overnight", o["detail"])
        self.assertEqual(c["reason"], "No restart.")
        self.assertIn("password", c["detail"])
        self.assertNotIn("self_handled", c)

    def test_an_apple_row_rivet_may_install_does_not_talk_about_the_password(self):
        # the wording of the rows once Rivet installs them (the key on the button says it asks)
        row = {"source": "machine", "status": "ok", "id": "machine:laptop:su-command-line-tools-for-xcode", "action": "update",
               "password": {"names": ["Command Line Tools for Xcode"], "only": True},
               "reason": "No restart. Rivet asks for the password of MacBook."}
        W.finish(MAC, [row])
        self.assertEqual(row["reason"], "No restart.")
        self.assertEqual(row["detail"], "No restart. Rivet asks for the password of MacBook.")

    def test_a_row_patched_after_a_run_is_said_short_too(self):
        # whatever patches state.json goes through elsewhere_apply.patch_state: the same sentence as the collector's
        import tempfile
        import elsewhere_apply as EA
        long = "No restart. Rivet asks for the password of MacBook."
        row = {"source": "machine", "status": "ok", "id": "machine:laptop:su-command-line-tools-for-xcode",
               "machine_label": "MacBook", "action": "update", "reason": long}
        path = Path(tempfile.mkdtemp()) / "state.json"
        path.write_text(json.dumps({"elsewhere": {"items": [dict(row, reason="old")], "sources": []}}))
        EA.patch_state(row, path)
        got = json.loads(path.read_text())["elsewhere"]["items"][0]
        self.assertEqual((got["reason"], got["detail"]), ("No restart.", long))
        EA.patch_state(got, path)                           # a second patch moves nothing
        self.assertEqual(json.loads(path.read_text())["elsewhere"]["items"][0], got)

    def test_macos_itself_with_a_button_is_one_sentence(self):
        long = "Installing it restarts the Mac. macOS also installs it by itself, but Apple spreads that over weeks."
        row = {"source": "machine", "status": "ok", "id": "machine:laptop:su-macos", "action": "restart_update", "reason": long}
        W.finish(MAC, [row])
        self.assertEqual((row["reason"], row["detail"]), ("Installing it restarts the Mac.", long))

    def test_whole_again_puts_the_long_text_back(self):
        row = {"reason": "short.", "detail": "the long one."}
        self.assertEqual(W.whole_again(row), {"reason": "the long one."})
        self.assertEqual(W.whole_again({"reason": "only"}), {"reason": "only"})

    def test_macos_that_waits_for_you_is_not_self_handled(self):
        rows, _, _ = T.one(MAC, T.mac_out(auto="0"))
        self.assertNotIn("self_handled", rows["su-macos"])

    def test_tailscale(self):
        rows, _, _ = T.one(MAC, T.mac_out())
        t = rows["tailscale"]
        self.assertEqual(t["reason"], "Automatic updates are off. Turn them on at MacBook.")
        self.assertIn("The Mac app has no update command", t["detail"])
        self.assertEqual(W.tailscale({"self_installs": True, "behind_days": 15}, "MacBook"), "Set to update itself, but has not for 15 days.")
        self.assertEqual(W.tailscale({"self_installs": False, "can_update": True}, "MacBook"), "Automatic updates are off on this Mac.")

    def test_a_restart_that_waits(self):
        rows, _, _ = T.one(PI, T.deb_out(running="6.18.34+rpt-rpi-v8"))
        r = rows["restart"]
        self.assertEqual(r["reason"], "Kernel 6.18.65 waits for a restart.")
        self.assertIn("6.18.34 is still running", r["detail"])

    def test_rows_it_does_not_know_are_left_alone(self):
        row = {"id": "machine:laptop:su-new-thing", "source": "machine", "status": "ok", "reason": "Rivet installs it. It asks first."}
        failed = {"id": "machine:laptop:_host", "source": "machine", "status": "failed", "reason": ""}
        old = {"id": "machine:laptop:brew", "source": "machine", "status": "ok", "as_of": "2026-12-26T10:00:00", "reason": "x", "members": [{"name": "jq"}]}
        W.finish(MAC, [row, failed, old, None, "junk"])
        self.assertEqual((row["reason"], "detail" in row, "detail" in failed, old["reason"]), ("Rivet installs it. It asks first.", False, False, "x"))

    def test_a_second_pass_changes_nothing(self):
        rows, entry, _ = T.one(MAC, T.mac_out())
        before = json.dumps(rows, sort_keys=True)
        W.finish(MAC, list(rows.values()), entry)
        self.assertEqual(json.dumps(rows, sort_keys=True), before)

    def test_only_wording_moves(self):
        """Colour, action, counts and members are as the collector made them."""
        import machines as M
        real = W.finish
        try:
            W.finish = lambda *a, **k: None
            plain, _, _ = T.one(MAC, T.mac_out())
        finally:
            W.finish = real
        rows, _, _ = T.one(MAC, T.mac_out())
        for key, row in rows.items():
            a = {k: v for k, v in row.items() if k not in ("reason", "detail", "self_handled", "checked_at")}
            b = {k: v for k, v in plain[key].items() if k not in ("reason", "checked_at")}
            self.assertEqual(a, b, key)
            self.assertEqual(row.get("detail") or row["reason"], plain[key]["reason"], key)
        self.assertTrue(M)

    def test_both(self):
        self.assertEqual([W.both(x) for x in (["a"], ["a", "b"], ["a", "b", "c"], ["a", "b", "c", "d"], [])],
                         ["a", "a and b", "a, b and c", "a, b, c and 1 more", ""])


if __name__ == "__main__":
    unittest.main()
