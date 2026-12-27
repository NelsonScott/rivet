#!/usr/bin/env python3
"""The version Rivet states (backend/app_version.py, 2026-12-27 j): a checkout, a worktree, a shallow
clone, a broken repository, no git at all, an RPM. Scratch repositories only.

    python3 backend/tests/test_app_version.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

import app_version as V  # noqa: E402

ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
ENV.update(GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
           GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")


def git(root, *args) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True, env=ENV).stdout.strip()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rivet-version-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.root = self.tree(self.tmp / "rivet")

    def tree(self, root: Path) -> Path:
        (root / "data").mkdir(parents=True)
        (root / V.METAINFO).write_text('<releases>\n<release version="1.4.0" date="x"/>\n<release version="1.3.0"/>\n</releases>')
        return root

    def text(self, root=None) -> str:
        root = str(root or self.root)
        return V.describe(V.identity(root), root)["text"]

    def commit(self, n=1) -> str:
        for _ in range(n):
            git(self.root, "commit", "-q", "--allow-empty", "-m", "x")
        return git(self.root, "rev-parse", "HEAD")


@unittest.skipUnless(shutil.which("git"), "git not available")
class Checkout(Base):
    def setUp(self):
        super().setUp()
        git(self.root, "init", "-q", "-b", "main")
        self.sha = self.commit(3)

    def test_version_count_commit(self):
        self.assertEqual(self.text(), f"1.4.0.3 ({self.sha[:7]})")

    def test_reading_it_starts_no_process(self):
        with mock.patch.object(V.subprocess, "run", side_effect=AssertionError("a process")):
            self.assertEqual(V.identity(str(self.root))["commit"], self.sha)
            git_packed = V.identity(str(self.root))
        git(self.root, "pack-refs", "--all")
        self.assertFalse((self.root / ".git/refs/heads/main").exists())
        with mock.patch.object(V.subprocess, "run", side_effect=AssertionError("a process")):
            self.assertEqual(V.identity(str(self.root)), git_packed)

    def test_names_the_loaded_commit_after_the_checkout_moved(self):
        loaded = V.identity(str(self.root))
        self.assertFalse(V.moved(loaded, V.identity(str(self.root))))
        new = self.commit(2)
        now = V.identity(str(self.root))
        self.assertTrue(V.moved(loaded, now))
        self.assertEqual(V.describe(loaded, str(self.root)), {"text": f"1.4.0.3 ({self.sha[:7]})", "build": 3})
        self.assertEqual(V.describe(now, str(self.root)), {"text": f"1.4.0.5 ({new[:7]})", "build": 5})

    def test_detached_head_and_worktree(self):
        git(self.root, "branch", "side")
        wt = self.tmp / "wt"
        git(self.root, "worktree", "add", "-q", str(wt), "side")
        self.tree(self.tmp / "x")
        shutil.copytree(self.tmp / "x" / "data", wt / "data")
        self.assertEqual(self.text(wt), f"1.4.0.3 ({self.sha[:7]})")
        git(self.root, "checkout", "-q", "--detach")
        self.assertEqual(self.text(), f"1.4.0.3 ({self.sha[:7]})")

    def test_shallow_clone_has_no_false_count(self):
        clone = self.tmp / "clone"
        subprocess.run(["git", "clone", "-q", "--depth", "1", f"file://{self.root}", str(clone)], check=True, capture_output=True, env=ENV)
        shutil.copytree(self.root / "data", clone / "data")
        self.assertEqual(self.text(clone), f"1.4.0 ({self.sha[:7]})")

    def test_git_not_installed_or_hanging(self):
        for exc in (FileNotFoundError("git"), subprocess.TimeoutExpired("git", 1)):
            with mock.patch.object(V.subprocess, "run", side_effect=exc):
                self.assertEqual(self.text(), f"1.4.0 ({self.sha[:7]})")

    def test_broken_repository(self):
        loaded = V.identity(str(self.root))
        (self.root / ".git/HEAD").write_bytes(b"\xff\xfe nonsense")
        self.assertEqual(self.text(), "1.4.0")
        self.assertFalse(V.moved(loaded, V.identity(str(self.root))), "unreadable is not newer")

    def test_git_dir_in_the_environment_is_ignored(self):
        with mock.patch.dict(os.environ, {"GIT_DIR": str(self.tmp / "elsewhere")}):
            self.assertEqual(self.text(), f"1.4.0.3 ({self.sha[:7]})")

    def test_every_cli_prints_the_same_line(self):
        # this source tree itself, whatever it is here: a checkout, CI's shallow clone, an RPM build
        want = V.line()
        self.assertRegex(want, r"^Rivet \d+\.\d+\.\d+")
        for cmd in ([str(BACKEND.parent / "app" / "rivet-updater")], *([sys.executable, str(BACKEND / f"rivet_{n}.py")]
                                                                      for n in ("collect", "apply", "doctor"))):
            cp = subprocess.run([*cmd, "--version"], capture_output=True, text=True, timeout=30)
            self.assertEqual((cp.returncode, cp.stdout.strip()), (0, want), cmd)


class Package(Base):
    def bake(self, build="", version="1.5.0", release="1.fc44"):
        (self.root / V.BAKED).write_text(json.dumps({"version": version, "release": release, "build": build}))
        return V.identity(str(self.root))

    def test_with_and_without_a_build_number(self):
        self.bake("73 0c969e0")
        self.assertEqual(self.text(), "1.5.0.73 (0c969e0)")
        self.bake()
        self.assertEqual(self.text(), "1.5.0-1.fc44")

    def test_upgrade_is_noticed_half_an_upgrade_is_not(self):
        loaded = self.bake("73 0c969e0")
        self.assertFalse(V.moved(loaded, self.bake("73 0c969e0")))
        self.assertTrue(V.moved(loaded, self.bake("80 1234567")))
        self.assertTrue(V.moved(self.bake(), self.bake(release="2.fc44")))
        (self.root / V.BAKED).write_text('{"version": "1.')
        self.assertFalse(V.moved(loaded, V.identity(str(self.root))))
        (self.root / V.BAKED).unlink()
        self.assertFalse(V.moved(loaded, V.identity(str(self.root))))

    def test_plain_tarball_and_nothing_at_all(self):
        self.assertEqual(self.text(), "1.4.0")
        self.assertEqual(self.text(self.tmp / "nowhere"), V.UNKNOWN)
        none = V.identity(str(self.tmp / "nowhere"))
        self.assertFalse(V.moved(none, self.bake()))

    def test_spec_and_metainfo_agree(self):
        repo = BACKEND.parent
        spec = (repo / "packaging/rpm/rivet-updater.spec").read_text()
        self.assertIn(f"\nVersion:        {V.identity(str(repo))['version']}\n", spec)
        self.assertIn(V.BAKED, spec)


if __name__ == "__main__":
    unittest.main()
