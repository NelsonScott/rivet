#!/usr/bin/env python3
"""Which Rivet is this? The one place that works it out (2026-12-27 j).

    git checkout   <version from the metainfo>.<commit count> (<short commit>)   0.2.0.73 (0c969e0)
    RPM            the same when make-srpm.sh passed the build number on, else version-release
    anything else  the bare version, or "unknown version"

Two halves, because a running window must name the code it LOADED, not what is on disk by now:
  identity(root)  which code is there now. Two or three small file reads, no process (git is asked only
                  when its files cannot be read directly), so the app calls it at start and again on focus.
  describe(ident) that code in words. Counts the commits of the commit in `ident`, never of HEAD.
Neither ever raises: no git, a broken repository or a shallow clone only make the text shorter.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
METAINFO = os.path.join("data", "xyz.scottnelson.Rivet.metainfo.xml")
BAKED = "build.json"            # written by packaging/rpm/rivet-updater.spec next to backend/ and app/
GIT_TIMEOUT_S = 1.0             # it takes a few ms; a stuck disk must not hold up the window
UNKNOWN = "unknown version"
_SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


def _read(*parts) -> str | None:
    try:
        with open(os.path.join(*parts), encoding="utf-8") as fh:
            return fh.read()
    except (OSError, ValueError):
        return None


def _git(root: str, *args) -> str | None:
    # GIT_DIR and friends (set inside a git hook) would answer for some other repository
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        cp = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True,
                            stdin=subprocess.DEVNULL, timeout=GIT_TIMEOUT_S, env=env)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return cp.stdout.strip() if cp.returncode == 0 else None


def _git_dirs(root: str) -> tuple[str, str]:
    """(this checkout's git dir, the shared one): they differ in a worktree."""
    git = os.path.join(root, ".git")
    pointer = _read(git)                      # a worktree's .git is a file: "gitdir: <path>"
    if pointer and pointer.startswith("gitdir:"):
        git = os.path.join(root, pointer[len("gitdir:"):].strip())
    common = (_read(git, "commondir") or "").strip()
    return git, os.path.join(git, common) if common else git


def _head(root: str) -> tuple[str | None, bool]:
    """(full commit, shallow clone?) of the checkout, read from git's own files."""
    git, common = _git_dirs(root)
    shallow = os.path.exists(os.path.join(common, "shallow"))
    head = (_read(git, "HEAD") or "").strip()
    sha = head
    if head.startswith("ref:"):
        ref = head[4:].strip()
        sha = (_read(git, ref) or _read(common, ref) or "").strip()
        if not sha:
            for line in (_read(common, "packed-refs") or "").splitlines():
                if line.endswith(" " + ref):
                    sha = line.split(" ", 1)[0]
    if not _SHA.fullmatch(sha):               # e.g. the reftable format: let git answer
        sha = _git(root, "rev-parse", "--verify", "HEAD") or ""
    return (sha if _SHA.fullmatch(sha) else None), shallow


def identity(root: str = ROOT) -> dict:
    """{source: git|package|none, version, release, build, commit, shallow} of the code on disk now."""
    ident = {"source": "none", "version": None, "release": None, "build": None, "commit": None, "shallow": False}
    try:
        m = re.search(r'<release version="([^"]+)"', _read(root, METAINFO) or "")
        ident["version"] = m.group(1) if m else None
        if os.path.exists(os.path.join(root, ".git")):
            ident["commit"], ident["shallow"] = _head(root)
            if ident["commit"]:
                ident["source"] = "git"
            return ident
        baked = json.loads(_read(root, BAKED) or "null")
        if isinstance(baked, dict) and baked.get("version"):
            build = re.fullmatch(r"(\d+) ([0-9a-f]{7,64})", str(baked.get("build") or "").strip())
            ident.update(source="package", version=str(baked["version"]), release=str(baked.get("release") or "") or None,
                         build=int(build.group(1)) if build else None, commit=build.group(2) if build else None)
    except Exception:  # noqa: BLE001 - a version line is never worth a failed start
        pass
    return ident


def build_number(ident: dict, root: str = ROOT) -> int | None:
    """Commits up to the commit in `ident`; None when nobody can say (shallow clone, no git)."""
    if ident["source"] != "git":
        return ident["build"]
    if ident["shallow"]:
        return None                           # it would count only the part that was cloned
    n = _git(root, "rev-list", "--count", ident["commit"])
    return int(n) if n and n.isdigit() else None


def describe(ident: dict, root: str = ROOT) -> dict:
    """{text, build}: the version as people read it, and its build number when there is one."""
    build = build_number(ident, root)
    text = ident["version"] or UNKNOWN
    if build is not None and ident["version"]:
        text += ".%d" % build
    elif ident["source"] == "package" and ident["release"]:
        text += "-" + ident["release"]
    if ident["commit"]:
        text += " (%s)" % ident["commit"][:7]
    return {"text": text, "build": build}


def moved(loaded: dict, now: dict) -> bool:
    """Is the code on disk another one than `loaded`? Only when both are known for certain: half an
    upgrade, or a repository that cannot be read just now, is not news."""
    if loaded["source"] == "none" or loaded["source"] != now["source"]:
        return False
    keys = ("commit",) if loaded["source"] == "git" else ("version", "release", "build", "commit")
    return any(loaded[k] != now[k] for k in keys)


def line(root: str = ROOT) -> str:
    return "Rivet " + describe(identity(root), root)["text"]


class _Show(argparse.Action):
    def __call__(self, parser, *_a):
        print(line())
        parser.exit()


def add_argument(parser: argparse.ArgumentParser) -> None:
    """--version, worked out only when somebody asks for it."""
    parser.add_argument("--version", action=_Show, nargs=0, help="print Rivet's version and exit")


if __name__ == "__main__":
    print(line())
    sys.exit(0)
