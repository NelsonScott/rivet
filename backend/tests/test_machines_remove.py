#!/usr/bin/env python3
"""Homebrew packages that can only be removed (backend/machines_remove.py), against
fixtures/fake_ssh.py only: leftovers (part of Update) and Remove on a package Homebrew dropped.

    python3 backend/tests/test_machines_remove.py
"""
import json
import os
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_machines_apply as T  # noqa: E402  (sets the scratch state and config dirs)

import elsewhere as E  # noqa: E402
import elsewhere_apply as EA  # noqa: E402
import machines as M  # noqa: E402
import machines_apply as MA  # noqa: E402
import machines_left as ML  # noqa: E402
import machines_remove as MR  # noqa: E402

BREW = T.BREW
GATE = "it does not pass the macOS Gatekeeper check"
OLDV = "it is an old version kept beside the current one"


def whole(row: dict) -> str:
    """Everything the collector says about a row: the long text (2026-12-27 r: `reason` is the short sentence)."""
    return row.get("detail") or row["reason"]


class Base(T.Base):
    def setUp(self):
        super().setUp()
        self.clear()

    def tearDown(self):
        self.clear()
        super().tearDown()

    def clear(self):
        for k in ("FAKE_SSH_OLD", "FAKE_SSH_REMOVE"):
            os.environ.pop(k, None)

    def old(self, *stories, remove="ok"):
        os.environ.update(FAKE_SSH_OLD=",".join(stories), FAKE_SSH_REMOVE=remove)

    def remove(self, package="cask:rar", confirmed=True):
        em = T.Em()
        return EA.run(em, BREW, self.state(), remove=True, package=package, confirmed=confirmed), em

    def left(self):
        return json.loads(ML.PATH.read_text()) if ML.PATH.exists() else {}

    def names(self, row):
        return [p["name"] for p in row["members"]]


class Reading(Base):
    def test_only_leftovers_is_one_green_row_with_one_button(self):
        self.old("leftover", "only")
        row = self.collect()[BREW]
        self.assertEqual((row["action"], row["confirm"], row["button"], row["risk"], row["badge"]),
                         ("update", False, "Clean up", "green", "cleanup"))
        self.assertEqual((row["count"], row["summary"], row["manual"], row["command"]), (0, "2 to clean up", None, None))
        self.assertEqual(whole(row), "2 leftovers, nothing uses them: icu4c@76, icu4c@77.")
        self.assertEqual(row["does"], ["brew uninstall --formula -- icu4c@76", "brew uninstall --formula -- icu4c@77"])
        for p in row["members"]:
            self.assertEqual((p["leftover"], p["disabled"], p["leaf"]), (True, OLDV, False))
            self.assertNotIn("remove", p)

    def test_a_disabled_app_gets_remove_and_is_not_work(self):
        self.old("rar", "only")
        row = self.collect()[BREW]
        self.assertEqual((row["action"], row["manual"], row["count"], row["risk"], row["badge"]), (None, None, 0, "green", "retired"))
        self.assertEqual((row["summary"], whole(row)), ("1 no longer offered", f"Homebrew no longer offers rar ({GATE})."))
        self.assertEqual(row["members"][0]["remove"], "brew uninstall --cask -- rar")
        self.assertNotIn("can_update", row)
        self.assertNotRegex(json.dumps(row), "needs you|Needs you")

    def test_beside_real_updates(self):
        self.old("leftover", "rar", "formula", "needed")
        row = self.collect()[BREW]
        self.assertEqual((row["count"], row["summary"]), (9, "9 packages"))
        self.assertNotIn("button", row)
        self.assertEqual(row["does"], ["brew upgrade -- ffmpeg gh jq ripgrep aom x265 libpng openssl@3", "brew upgrade --cask -- maccy",
                                       "brew uninstall --formula -- icu4c@76", "brew uninstall --formula -- icu4c@77"])
        self.assertIn("9 behind: 4 you installed, 4 dependencies, 1 app. 2 leftovers, nothing uses them: icu4c@76, icu4c@77. "
                      "Update removes them. Homebrew no longer offers", whole(row))
        self.assertEqual(self.names(row)[9:11], ["icu4c@76", "icu4c@77"])
        # python@3.9 is disabled too, but ffmpeg uses it: no Remove
        self.assertEqual({p["name"] for p in row["members"] if p.get("remove")}, {"rar", "youtube-dl"})

    def test_a_row_nobody_can_do_anything_about_is_not_shown(self):
        self.old("needed", "only")
        self.assertNotIn(BREW, self.collect())
        self.old("leftover", "rar", "only")
        self.assertNotIn(BREW, self.collect(apply=False))         # and with apply off Rivet offers nothing here

    def test_apply_off_offers_no_removal(self):
        self.old("leftover", "rar")
        row = self.collect(apply=False)[BREW]
        self.assertEqual(row["action"], "copy")
        self.assertFalse([p for p in row["members"] if "remove" in p])
        self.assertNotIn("Update removes", whole(row))

    def test_no_answer_about_the_packages_changes_nothing(self):
        self.old("leftover", "rar", "noinfo", "only")
        row = self.collect()[BREW]
        self.assertEqual((row["count"], self.names(row)), (2, ["rar", "icu4c@77"]))
        self.assertFalse([p for p in row["members"] if p.get("disabled") or p.get("leftover") or p.get("remove")])
        self.assertFalse([p for p in row["members"] if p["name"] == "icu4c@77" and p["leaf"]])       # not "you installed it"

    def test_the_old_note_about_a_disabled_package_does_not_hide_the_clean_up(self):
        self.old("leftover", "rar", "only")
        at = M.now_iso()
        ML.PATH.write_text(json.dumps({"laptop": {"brew": {"icu4c@77": {"latest": "77.1_1", "why": "Homebrew disabled it", "at": at},
                                                           "rar": {"latest": "7.23", "why": "Homebrew did not upgrade it and gave no reason", "at": at}}}}))
        row = self.collect()[BREW]
        self.assertEqual((row["button"], row["stuck_count"], self.left()), ("Clean up", 0, {}))

    def test_info_as_homebrew_prints_it(self):
        doc = {"formulae": [
            {"name": "a", "installed": [{"version": "1", "installed_on_request": False}], "disabled": True, "disable_reason": "is a fork nobody wants!"},
            {"name": "b", "installed": [{"version": "1", "installed_on_request": False}, {"version": "2", "installed_on_request": True}]},
            {"name": "c", "installed": [{"version": "1", "installed_on_request": None}], "disabled": True},
            {"name": "d", "installed": []}, "junk"], "casks": [{"token": "rar", "installed": "6.12", "disabled": True, "disable_reason": "fails_gatekeeper_check"}]}
        i = MR.parse_info(["Warning: something"] + json.dumps(doc, indent=2).splitlines())
        self.assertEqual((i["a"]["dependency"], i["a"]["disabled"]), (True, "it is a fork nobody wants"))
        self.assertEqual((i["b"]["dependency"], i["b"]["disabled"]), (False, None))      # one version was asked for
        self.assertFalse(i["c"]["dependency"])                                          # an old install that does not say
        self.assertIsNone(i["d"]["installed"])
        self.assertEqual((i["rar"]["disabled"], i["rar"]["installed"]), (GATE, "6.12"))
        for junk in (None, [], ["Error: no"], ["{broken"]):
            self.assertIsNone(MR.parse_info(junk))


class CleanUp(Base):
    def test_both_go_one_command_each(self):
        self.old("leftover", "only")
        self.collect()
        rc, em = self.apply(BREW, confirmed=False)
        o = em.final["other"]
        self.assertEqual((rc, em.final["status"], o["result"], o["removed"]), (0, "ok", "updated", ["icu4c@76", "icu4c@77"]), em.final)
        self.assertEqual(self.writes(), ["APPLY uninstall formula icu4c@76", "APPLY uninstall formula icu4c@77"])
        self.assertEqual(em.final["summary"], "Removed 2 leftovers from MacBook: icu4c@76, icu4c@77. "
                         "Checked: 2 services still running, nothing missing.")
        row = self.row(BREW)
        self.assertEqual((row["status"], row["action"], row["summary"], row["members"]), ("updated", None, "2 leftovers removed", []))
        self.assertNotIn(BREW, self.collect())

    def test_together_with_the_upgrades_and_after_them(self):
        self.old("leftover")
        self.collect()
        rc, em = self.apply(BREW)
        self.assertEqual((rc, em.final["other"]["result"]), (0, "updated"), em.final)
        self.assertEqual([w.split()[1] for w in self.writes()], ["brew", "brew", "uninstall", "uninstall"])
        self.assertTrue(em.final["summary"].startswith("Updated 9 packages on MacBook and removed 2 leftovers (icu4c@76, icu4c@77). Checked:"))
        self.assertEqual(self.row(BREW)["summary"], "9 packages updated, 2 removed")

    def test_an_upgrade_that_fails_and_a_leftover_that_goes(self):
        self.old("leftover")
        os.environ["FAKE_SSH_BREW"] = "partial"
        self.collect()
        rc, em = self.apply(BREW)
        self.assertEqual((rc, em.final["other"]["result"]), (1, "partial"))
        self.assertIn("Updated 8 of 9 packages on MacBook. Removed 2 leftovers (icu4c@76, icu4c@77). Not updated: ffmpeg", em.final["summary"])

    def test_homebrew_refuses_because_something_uses_it_after_all(self):
        self.old("leftover", "only", remove="used")
        self.collect()
        rc, em = self.apply(BREW)
        self.assertEqual((rc, em.final["other"]["result"], em.final["other"]["removed"]), (0, "updated", ["icu4c@76"]))
        self.assertIn("Removed 1 of 2 leftovers from MacBook: icu4c@76. Not removed: icu4c@77 (ffmpeg still uses it).", em.final["summary"])
        self.assertEqual(self.left()["laptop"]["brew-remove"]["icu4c@77"]["why"], "ffmpeg still uses it")
        self.assertNotIn(BREW, self.collect())                    # not offered again at this version
        for w in self.writes():
            self.assertNotIn("force", w)

    def test_refused_beside_an_upgrade_is_a_note_not_a_failure(self):
        self.old("leftover", remove="used")
        self.collect()
        rc, em = self.apply(BREW)
        self.assertEqual((rc, em.final["other"]["result"]), (0, "updated"))
        self.assertIn("Not removed: icu4c@77 (ffmpeg still uses it).", em.final["summary"])

    def test_the_password_ends_needs_you(self):
        self.old("leftover", "only", remove="password")
        self.collect()
        rc, em = self.apply(BREW)
        o = em.final["other"]
        self.assertEqual((rc, o["result"], o["needs_password"], o["removed"]), (1, "needs_you", True, []))
        self.assertIn("removing it asks for the Mac's password", em.final["summary"])
        row = self.row(BREW)
        self.assertEqual((row["last_run"]["needs_password"], row["last_run"]["result"], row["action"]), (True, "needs_you", "update"))
        self.assertEqual(self.left(), {})                         # still offered: the password can solve it
        self.old("leftover", remove="password")
        self.collect()
        rc, em = self.apply(BREW)
        o = em.final["other"]
        self.assertEqual((rc, o["result"], o["needs_password"]), (1, "needs_you", True))
        self.assertTrue(self.row(BREW)["last_run"]["needs_password"])
        self.assertIn("Updated 9 packages on MacBook", em.final["summary"])

    def test_the_link_is_lost_half_way(self):
        self.old("leftover", "only", remove="drop")
        self.collect()
        rc, em = self.apply(BREW)
        self.assertEqual((rc, em.final["other"]["result"]), (1, "failed"))
        self.assertRegex(em.final["summary"], r"the connection to MacBook was lost while brew ran \(it may still be running there\), so Rivet could not confirm what was removed\. Check again\.$")
        self.assertEqual(len(self.writes()), 1)                   # the second one was not tried
        self.assertEqual(self.left(), {})
        self.assertEqual(self.row(BREW)["last_run"]["result"], "failed")

    def test_not_reachable_at_all_removes_nothing(self):
        self.old("leftover", "only")
        self.collect()
        os.environ["FAKE_SSH_DOWN"] = "laptop"
        rc, em = self.apply(BREW)
        self.assertEqual((rc, self.writes(), em.final["other"]["result"]), (1, [], "failed"))
        self.assertIn("so nothing was removed", em.final["summary"])
        self.assertEqual(self.row(BREW)["action"], "update")

    def test_what_is_in_use_by_now_is_not_touched(self):
        for story, why in (("asked", "not a leftover any more"), ("service", MR.SERVICE)):
            self.old("leftover", "only", remove=story)
            self.collect()
            _rc, em = self.apply(BREW)
            self.assertNotIn("APPLY uninstall formula icu4c@77", self.writes(), story)
            self.assertIn(why, em.final["summary"])
            for f in (self.world, ML.PATH):
                f.unlink(missing_ok=True)

    def test_services_that_cannot_be_read_stop_it(self):
        self.old("leftover", "only")
        os.environ["FAKE_SSH_AFTER"] = "noservices"
        self.collect()
        rc, em = self.apply(BREW)
        self.assertEqual((rc, self.writes()), (1, []))
        self.assertIn("could not tell whether it runs as a service", em.final["summary"])

    def test_a_problem_afterwards_is_put_right_and_no_package_comes_back(self):
        self.old("leftover", "only")
        os.environ["FAKE_SSH_AFTER"] = "service,missing"
        self.collect()
        rc, em = self.apply(BREW)
        ac = self.row(BREW)["after_check"]
        # 2026-12-27 s: a Clean up is an Update, so its own steps run here too; no package comes back
        self.assertEqual((rc, ac["ok"], em.final["other"]["fixed"]), (0, True, ["installed x265", "restarted postgresql@17"]))
        self.assertIn(", then installed x265 and restarted postgresql@17.", em.final["summary"])
        self.assertEqual(self.writes()[2:], ["APPLY fix-install x265", "APPLY fix-restart postgresql@17"])

    def test_odd_names_never_reach_a_command_line(self):
        self.old("leftover", "only")
        for bad in ("--force", "a;b", "$(reboot)"):
            self.collect()
            self.tamper(BREW, members=[{"name": bad, "leftover": True, "disabled": "x", "latest": "1"}])
            self.refused(BREW, "refusing an odd package name")


class Remove(Base):
    def test_a_disabled_app_goes(self):
        self.old("rar", "only")
        self.collect()
        rc, em = self.remove()
        o = em.final["other"]
        self.assertEqual((rc, o["result"], o["removed"], o["package"]), (0, "removed", ["rar"], "cask:rar"), em.final)
        self.assertEqual(self.writes(), ["APPLY uninstall cask rar"])
        self.assertEqual(em.final["summary"], "Removed rar from MacBook. Checked: 2 services still running, nothing missing.")
        row = self.row(BREW)
        self.assertEqual((row["status"], row["summary"], row["badge"], row["last_run"]["result"]), ("updated", "rar removed", "done", "removed"))

    def test_the_rest_of_the_row_stays(self):
        self.old("rar", "formula")
        self.collect()
        self.assertEqual(self.remove("formula:youtube-dl")[0], 0)
        row = self.row(BREW)
        self.assertEqual((row["status"], row["action"], row["count"], row["summary"]), ("ok", "update", 9, "9 packages"))
        self.assertEqual([p["name"] for p in row["members"] if p.get("remove")], ["rar"])

    def test_refusals_send_nothing(self):
        self.old("rar", "leftover", "needed")
        self.collect()

        def no(pattern, package="cask:rar", confirmed=True):
            rc, em = self.remove(package, confirmed)
            self.assertEqual((rc, em.final["other"]["result"], self.traffic()), (2, "refused", []), package)
            self.assertRegex(em.final["summary"], pattern)
        no("only after you confirm it", confirmed=False)
        no("only removes a package of yours", "cask:maccy")                  # still offered
        no("only removes a package of yours", "formula:jq")
        no("only removes a package of yours", "formula:icu4c@77")            # a leftover: Update's business
        no("only removes a package of yours", "formula:python@3.9")          # something uses it
        no("is not in the list", "formula:rar")
        no("is not in the list", "cask:firefox")
        for bad in (None, "", "rar", "cask:", "cask:--force", "cask:a;b", "tap:x"):
            no("needs the package it is for", bad)
        self.tamper(BREW, as_of="2026-12-27T08:00:00+00:00")
        no("not a current list")
        self.collect()
        self.config(apply=False)
        no("switched off for MacBook")
        self.config(hold_when_unwell=True)
        (T.STATE_DIR / "health.json").write_text(json.dumps({"checks": [{"id": "x", "title": "x"}]}))
        no("Not now: this PC reported a problem")

    def test_offered_again_by_now_is_kept(self):
        self.old("rar", "only", remove="asked")
        self.collect()
        rc, em = self.remove()
        self.assertEqual((rc, self.writes()), (1, []))
        self.assertIn("Homebrew offers it again", em.final["summary"])

    def test_password_error_and_lost_link(self):
        for story, result, words in (("password", "needs_you", "asks for the Mac's password"),
                                     ("error", "failed", "Directory not empty"), ("drop", "failed", "could not confirm")):
            self.old("rar", "only", remove=story)
            self.world.unlink(missing_ok=True)
            self.collect()
            rc, em = self.remove()
            o = em.final["other"]
            self.assertEqual((rc, o["result"], o.get("needs_password", False)), (1, result, story == "password"), story)
            self.assertIn(words, em.final["summary"])
            lr = self.row(BREW)["last_run"]
            self.assertEqual((lr["result"], lr.get("needs_password", False), lr["package"]), (result, story == "password", "cask:rar"))


class Scripts(unittest.TestCase):
    def test_homebrew_decides_and_nothing_else_goes_with_it(self):
        for key, s in MR.SCRIPTS.items():
            self.assertNotIn("'", s)
            self.assertNotRegex(s, r"--force|--ignore-dependencies|--zap|\b(sudo|rm|mv|autoremove|cleanup|reboot|restart|eval)\b", key)
            for word in ("HOMEBREW_NO_AUTOREMOVE=1", "HOMEBREW_NO_AUTO_UPDATE=1", "NONINTERACTIVE=1"):
                self.assertIn(word, s, key)
        self.assertEqual(len(re.findall("uninstall", MR.REMOVE_SCRIPT)), 2)
        self.assertNotIn("uninstall", MR.LOOK_SCRIPT)

    def test_where_being_at_the_machine_helps(self):
        for why, thing, want in (("its installer asks for the Mac's password", "brew", True), ("mv: Operation not permitted", "brew", True),
                                 (MA.DISABLED, "brew", False), ("Homebrew disabled it", "brew", False), (ML.no_reason("brew"), "brew", False),
                                 ("ffmpeg 9 did not build", "brew", False), ("dpkg: error", "apt", True), (None, "brew", False)):
            self.assertIs(ML.at_machine(why, thing), want, why)


if __name__ == "__main__":
    unittest.main(verbosity=2)
