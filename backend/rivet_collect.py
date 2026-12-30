#!/usr/bin/env python3
"""rivet-collect — gather pending updates, triage them, write state.json.

    rivet-collect [--no-llm] [--quiet] [--notify] [--force-triage] [--fixture FILE]
                   [--no-elsewhere] [--fresh]

Notifications are OPT-IN: nothing is shown unless --notify is passed (the
systemd unit passes it) AND the pending set changed AND settings.notify is
true. RIVET_NO_NOTIFY=1 in the environment mutes it unconditionally, which is
what QA runs use so a test can never pop a window over a full-screen game.

Writes ~/.local/state/rivet/state.json atomically: first a stub with
status "checking", then the full document. Exit 0 even when nothing is pending.

SIGTERM / SIGINT / SIGHUP mid-run (systemd TimeoutStartSec, logout, Ctrl-C) write
`status: "error", error: "interrupted"` over the stub, carrying the previous groups,
and exit 128+signal (143 for SIGTERM). Every write of state.json is tmp + fsync +
rename, so a reader never sees a half-written document.

Elsewhere (2026-10-31, read-only): npm/pipx/uv/cargo/Home Assistant/podman/GNOME
extension/AppImage staleness runs on its own thread from the start (10 s per source),
lands as the top-level `elsewhere` object and never touches the groups, the counts or
the notification. If it is somehow still running when dnf/Flatpak/fwupd are done, the
document is written with the previous `elsewhere` first and again once it finishes.

The list never waits for the model (2026-12-24): with AI triage on, state.json is written as
soon as the sources answered, new rows with their rule-based colour and line, and written
again when the model answers. A model that fails, hangs or is killed leaves the first list.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import platform
import signal
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app_version  # noqa: E402
import elsewhere as elsewhere_mod  # noqa: E402
import holds  # noqa: E402
import leftovers  # noqa: E402
import notify  # noqa: E402
import release as release_mod  # noqa: E402
import rpm_facts  # noqa: E402
import rules  # noqa: E402
import sources  # noqa: E402
import triage as triage_mod  # noqa: E402
from common import (  # noqa: E402
    LAST_SET_PATH,
    SCHEMA,
    STATE_PATH,
    ensure_dirs,
    kill_children,
    load_settings,
    log,
    now_iso,
    state_lock,
    run,
    write_json_atomic,
)

GROUPS = [
    ("dnf", "System", "dnf"),
    ("flatpak", "Apps & runtimes", "Flatpak"),
    ("fwupd", "Firmware", "fwupd"),
]

ITEM_KEYS = [
    "id", "source", "name", "display_name", "from", "to", "size_bytes", "ref",
    "risk", "badge", "verdict", "reasoning", "notes_excerpt", "notes_url",
    "advisory", "requires_reboot", "blocked_by", "selected_default",
]


def host_facts() -> dict:
    os_name = "Fedora"
    try:
        for line in Path("/etc/os-release").read_text().splitlines():
            if line.startswith("PRETTY_NAME="):
                os_name = line.split("=", 1)[1].strip().strip('"')
                break
    except Exception:
        pass
    sb = None
    cp = run(["mokutil", "--sb-state"], timeout=15)
    if cp.returncode == 0 and cp.stdout.strip():
        sb = "enabled" in cp.stdout.lower()
    if sb is None:
        try:
            for p in Path("/sys/firmware/efi/efivars").glob("SecureBoot-*"):
                sb = p.read_bytes()[-1] == 1
                break
        except Exception:
            pass
    return {
        "os": os_name,
        "kernel_running": platform.release(),
        "secure_boot": sb,
    }


def carry_doc(prev: dict | None, *, status: str, error: str | None, host: dict) -> dict:
    """A document that carries the previous groups/flags/summary (the app keeps its list
    on screen) under a new status: the `checking` stub, or an `error` on failure."""
    base = prev or {}
    doc = {
        "schema": SCHEMA,
        "generated_at": now_iso(),
        "checked_at": base.get("checked_at"),
        "status": status,
        "error": error,
        "host": host,
        "flags": base.get("flags")
        or {
            "steam_running": False, "kernel_pending": False,
            "akmod_nvidia_pending": False, "reboot_required": False,
            "blocked_count": 0, "security_count": 0,
        },
        "summary": base.get("summary") or {"total": 0, "total_bytes": 0},
        "groups": base.get("groups") or [
            {"id": g, "title": t, "subtitle": s, "items": []} for g, t, s in GROUPS
        ],
    }
    for key in ("elsewhere", "leftovers"):
        if base.get(key):
            doc[key] = base[key]
    return doc


def on_disk(fallback: dict | None) -> dict | None:
    """What state.json holds at this moment, or `fallback` when it cannot be read. For a document that
    carries the list on: a copy read a moment ago may miss a row a run has corrected since."""
    cur = read_prev()
    return cur if isinstance(cur, dict) else fallback


def write_checking(prev: dict | None, host: dict | None = None) -> None:
    """Stub document so the app/extension can show a spinner immediately."""
    host = host or host_facts()
    with state_lock():
        write_json_atomic(STATE_PATH, carry_doc(on_disk(prev), status="checking", error=None, host=host))


def _later(stamp, since: str) -> bool:
    try:
        return _dt.datetime.fromisoformat(str(stamp)) > _dt.datetime.fromisoformat(since)
    except (TypeError, ValueError):
        return False


def keep_newer_runs(ours: dict | None, disk: dict | None, since: str) -> int:
    """Other software rows that a run finished AFTER this check began keep the run's version.

    A check reads each machine and tool at some moment after `since`. An update that ended later knows
    more about its own row than this check does (it read the version back), and until 2026-12-30 an hourly
    check that was under way when the update started wrote "still behind" over "updated", for up to an
    hour. `last_run.at` is the run's stamp (elsewhere_apply.updated_row). A row this check no longer has
    stays gone: then it was read after the run. Edits `ours` in place, counts again, returns how many."""
    if not isinstance(ours, dict) or not isinstance(disk, dict):
        return 0
    newer = {i.get("id"): i for i in disk.get("items") or []
             if isinstance(i, dict) and _later((i.get("last_run") or {}).get("at"), since)}
    items, kept = ours.get("items") or [], set()
    for n, it in enumerate(items):
        if isinstance(it, dict) and it.get("id") in newer:
            items[n] = newer[it["id"]]
            kept.add(it.get("source"))
    if not kept:
        return 0
    ours["counts"] = {
        "stale": sum(1 for i in items if i.get("status") == "ok"),
        "failed": sum(1 for i in items if i.get("status") == "failed"),
        "cant_check": sum(1 for i in items if i.get("status") == "cant_check"),
    }
    for s in ours.get("sources") or []:
        if isinstance(s, dict) and s.get("id") in kept:
            s["stale"] = sum(1 for i in items if i.get("source") == s["id"] and i.get("status") == "ok")
    return len([1 for i in items if isinstance(i, dict) and newer.get(i.get("id")) is i])


def write_list(doc: dict, *, began: str, late: bool, quiet: bool = True) -> None:
    """The finished list goes to disk, under the lock and after a look at what is there (review of
    2026-12-30: this was the one write of the whole file that took no lock and looked at nothing).
    `late`: Other software is still being read, so its part is what is on disk NOW, not the copy from
    when this check began."""
    with state_lock():
        disk = read_prev()
        there = disk.get("elsewhere") if isinstance(disk, dict) else None
        if isinstance(there, dict):
            if late:
                doc["elsewhere"] = there
            else:
                kept = keep_newer_runs(doc.get("elsewhere"), there, began)
                if kept:
                    log(f"{kept} Other software row(s) were updated while this check ran: the run's result stays",
                        quiet=quiet)
        write_json_atomic(STATE_PATH, doc)


class Interrupt:
    """SIGTERM / SIGINT / SIGHUP while the `checking` stub is on disk.

    A signal never reaches the `except` in main(), so until 2026-10-04 the stub stayed on
    disk forever after a systemd timeout or a logout. The handler takes the children down
    (a hand-run collector must not orphan a dnf5), writes `status: "error", error:
    "interrupted"` atomically with the previous groups, and leaves through os._exit with
    128+signal (143 for SIGTERM): the worker threads may be blocked in a child wait, and a
    SystemExit would hang on the executor's shutdown. Disarmed once the final document
    is on disk, so a late signal can no longer replace a good result.

    The kernel may hand a signal for the process to ANY of its threads. Python then only notes
    it, and this handler runs when the MAIN thread next executes Python code. While the main
    thread waits for a worker (`future.result()`) that is when the worker is done: a collector
    told to stop sat out a hung dnf5, up to its 180 s (2026-12-30: 3 stopped collectors in 100
    under load). So `install` also starts a thread on the wake-up pipe, which gets a byte
    whichever thread took the signal, and that thread passes the signal on to the main thread:
    that interrupts the wait, and the handler runs where it always ran. It passes it on AGAIN
    every 50 ms until the handler has started: a signal that lands in the moment between the
    main thread's last look and its going to sleep interrupts nothing (seen once in 384)."""

    SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)

    def __init__(self, prev: dict | None, host: dict, *, quiet: bool):
        self.prev, self.host, self.quiet = prev, host, quiet
        self.armed = True
        self._once = threading.Lock()

    def install(self) -> None:
        for sig in self.SIGNALS:
            signal.signal(sig, self)
        try:
            r, w = os.pipe()
            os.set_blocking(w, False)
            signal.set_wakeup_fd(w, warn_on_full_buffer=False)
        except (OSError, ValueError):       # not the main thread, no fd left: as before this thread existed
            return
        threading.Thread(target=self._pass_on, args=(r, threading.main_thread().ident),
                         name="interrupt", daemon=True).start()

    def _pass_on(self, r: int, main: int) -> None:
        ours = {int(s) for s in self.SIGNALS}
        while True:
            try:
                data = os.read(r, 64)
            except OSError:
                return
            if not data:
                return
            nums = [num for num in data if num in ours]
            if not nums:
                continue
            while not self._once.locked():      # until the handler runs; it ends the process
                try:
                    signal.pthread_kill(main, nums[0])
                except (OSError, ValueError):
                    return
                time.sleep(0.05)
            return

    def __call__(self, signum, _frame) -> None:
        if not self._once.acquire(blocking=False):
            return                          # the passed-on copy, while the first one is already at work
        name = signal.Signals(signum).name
        try:
            kill_children()
        except Exception:
            pass
        if self.armed:
            try:
                # no lock here: the thread this handler interrupts may hold it
                write_json_atomic(STATE_PATH, carry_doc(on_disk(self.prev), status="error",
                                                        error="interrupted", host=self.host))
            except Exception:
                pass
        log(f"collect interrupted by {name}: state.json set to status=error, error=interrupted",
            quiet=self.quiet)
        os._exit(128 + signum)


def read_prev() -> dict | None:
    try:
        return json.loads(STATE_PATH.read_text())
    except Exception:
        return None


def put_verdict(row: dict, v: dict) -> bool:
    """One verdict onto one row; True when the row changed. The model may raise a colour,
    never lower it."""
    new = {"verdict": v["verdict"], "reasoning": v.get("reasoning", ""),
           "risk": rules.raise_risk(row["risk"], v.get("risk_raise"))}
    changed = any(row.get(k) != val for k, val in new.items())
    row.update(new)
    return changed


def update_state(doc: dict, change) -> dict:
    """Write state.json again after the list went out. The file is read back first: while the
    model was thinking, the Steam re-check or an Other-software run may have corrected a row,
    and that must survive. `change(doc)` edits it in place and says whether to write.

    Another check may also have started (Check now, an update that just finished): then the
    file is no longer this run's list, and it is left alone. Returns this run's document."""
    with state_lock():
        disk = read_prev()
        if (not isinstance(disk, dict) or disk.get("status") != "ok"
                or disk.get("checked_at") != doc["checked_at"]):
            change(doc)
            log("state.json now belongs to another check; not written again", quiet=True)
            return doc
        if change(disk):
            disk["generated_at"] = now_iso()
            write_json_atomic(STATE_PATH, disk)
        return disk


def ask_model(doc: dict, items: list[dict], todo: list[dict], *, quiet: bool, force: bool) -> dict:
    """Second half of a check with new updates: the model's verdicts for `todo`, put on the
    list that is already on disk. Never raises: the first list is complete without it."""
    try:
        verdicts = triage_mod.triage(todo, quiet=quiet, force=force)
        for it in items:                     # the notification below reads these
            if it["id"] in verdicts:
                put_verdict(it, verdicts[it["id"]])
        versions = {i["id"]: i.get("to") for i in todo}

        def change(d: dict) -> bool:
            rows = [r for g in d["groups"] if g["id"] != HELD_GROUP[0] for r in g["items"]
                    if r["id"] in verdicts and r.get("to") == versions[r["id"]]]
            return any([put_verdict(r, verdicts[r["id"]]) for r in rows])

        return update_state(doc, change)
    except Exception as exc:  # noqa: BLE001
        log(f"triage: {type(exc).__name__}: {exc}; the list stays as written", quiet=quiet)
        return doc


def load_fixture(path: str) -> dict:
    """QA hook: inject raw source output so the rules can be exercised
    deterministically even when the real box has nothing pending."""
    return json.loads(Path(path).read_text())


def collect_all(fixture: dict | None, *, quiet: bool):
    """(dnf items, flatpak items, fwupd items, steam running). A newer Fedora release
    (release.py, 2026-11-03) is the LAST dnf item: one row, never ticked by default."""
    if fixture is not None:
        rel = release_mod.check(fixture=fixture["release"]) if isinstance(fixture.get("release"), dict) else None
        return (
            list(fixture.get("dnf", [])) + ([release_mod.item(rel)] if rel else []),
            fixture.get("flatpak", []),
            fixture.get("fwupd", []),
            bool(fixture.get("steam_running", False)),
        )
    with ThreadPoolExecutor(max_workers=5) as ex:
        f_dnf = ex.submit(sources.collect_dnf)
        f_fp = ex.submit(sources.collect_flatpak)
        f_fw = ex.submit(sources.collect_fwupd)
        f_st = ex.submit(sources.steam_running)
        f_rel = ex.submit(release_mod.check) if os.environ.get("RIVET_NO_RELEASE") != "1" else None
        dnf_i = f_dnf.result()
        rel = f_rel.result() if f_rel is not None else None
        if rel:
            log(f"release: Fedora {rel['version']} is out (this is {rel['current']}); "
                f"{len(rel['missing_repos'])} of {rel['checked_repos']} repos missing it"
                + (", already downloaded" if rel["downloaded"] else ""), quiet=quiet)
            dnf_i = dnf_i + [release_mod.item(rel)]
        return dnf_i, f_fp.result(), f_fw.result(), f_st.result()


# Optional item keys (contract amendment 2026-09-21): written only when set.
# `release` (2026-11-03): the facts behind the newer-Fedora row (release.py).
# `needs` (2026-12-30): who needs an installed package and what it is (leftovers.py).
# `scope` on every Flatpak row and `scopes` (2026-12-29): the installation(s) the update is for.
OPTIONAL_ITEM_KEYS = ["op", "scope", "scopes", "origin", "release", "build", "needs"]
# Group `held` (contract amendment 2026-09-21b): refs pinned with `flatpak mask`.
HELD_GROUP = ("held", "Held back", "pinned")
HELD_ITEM_KEYS = ["held", "hold_state", "hold_reason", "held_since", "good_version",
                  "bad_versions", "verify_label", "trial"]


def strip_private(item: dict) -> dict:
    out = {k: item.get(k) for k in ITEM_KEYS}
    for k in OPTIONAL_ITEM_KEYS:
        if item.get(k) is not None:
            out[k] = item[k]
    if item.get("held"):
        for k in HELD_ITEM_KEYS:
            if k in item:
                out[k] = item[k]
        out["selected_default"] = False
    out["size_bytes"] = int(out.get("size_bytes") or 0)
    out["notes_excerpt"] = (out.get("notes_excerpt") or "")[:600]
    return out


class FactsRun:
    """rpm_facts.read() beside dnf: 0.1 s from the kept answer, 2 to 14 s on the first check after something was
    installed (the box's speed). The list never waits for it: GRACE_S after everything else is read it goes out
    without, and the rows get their "needed by" when it lands (2026-12-30, the rule of triage)."""

    GRACE_S = 0.2
    JOIN_S = 2 * rpm_facts.TIMEOUT_S + 10

    def __init__(self):
        self.facts: dict | None = None
        self.thread = threading.Thread(target=self._run, name="rpm-facts", daemon=True)
        self.thread.start()

    def _run(self) -> None:
        self.facts = rpm_facts.read()

    def ready(self) -> bool:
        self.thread.join(self.GRACE_S)
        return not self.thread.is_alive()

    def wait(self) -> dict | None:
        self.thread.join(self.JOIN_S)
        return self.facts


def put_facts(doc: dict, facts: dict | None, ans=None) -> bool:
    """`needs` on the dnf rows and the `leftovers` row. Never raises: the list is complete without them.
    `ans`: leftovers.work_out(facts), when it was asked before (it looks at what runs, so not under the lock)."""
    try:
        ans = ans or leftovers.work_out(facts)
        for g in doc.get("groups") or []:
            if g.get("id") == "dnf":
                leftovers.put_needs(g.get("items") or [], facts, ans)
        doc["leftovers"] = leftovers.section(facts, ans)
        return True
    except Exception as exc:  # noqa: BLE001
        log(f"leftovers: {type(exc).__name__}: {exc}", quiet=True)
        return False


class ElsewhereRun:
    """The Elsewhere collectors on a background thread, started before dnf so a slow
    registry never holds up (or is held up by) the package check."""

    # the longest collector deadline + slack: the most a final join can wait
    JOIN_S = max(r[3] for r in elsewhere_mod.REGISTRY) + 5

    def __init__(self, prev: dict | None, *, quiet: bool):
        self.prev = (prev or {}).get("elsewhere")
        self.quiet = quiet
        self.doc: dict | None = None
        self.thread = threading.Thread(target=self._run, name="elsewhere", daemon=True)

    def _run(self) -> None:
        try:
            self.doc = elsewhere_mod.collect(self.prev)
            c = self.doc["counts"]
            log(f"elsewhere: stale={c['stale']} failed={c['failed']} cant_check={c['cant_check']} "
                f"({self.doc['duration_ms']} ms; "
                + ", ".join(f"{s['id']}={s['status']}" for s in self.doc["sources"]) + ")",
                quiet=self.quiet)
        except Exception as exc:  # noqa: BLE001 - never take the dnf result down with it
            log(f"elsewhere failed: {type(exc).__name__}: {exc}", quiet=False)

    def start(self) -> "ElsewhereRun":
        self.thread.start()
        return self

    def ready(self) -> bool:
        return not self.thread.is_alive()

    def wait(self) -> dict | None:
        self.thread.join(self.JOIN_S)
        return self.doc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="rivet-collect", description=__doc__)
    app_version.add_argument(ap)
    ap.add_argument("--no-llm", action="store_true", help="skip the triage model entirely")
    ap.add_argument("--quiet", action="store_true", help="no stderr chatter (for systemd)")
    ap.add_argument("--force-triage", action="store_true", help="ignore the verdict cache")
    ap.add_argument("--fixture", metavar="FILE", help="QA: read raw source data from FILE")
    ap.add_argument(
        "--notify",
        action="store_true",
        help="allow a desktop notification when the pending set changed (opt-in; "
             "the systemd unit passes this). RIVET_NO_NOTIFY=1 overrides it.",
    )
    ap.add_argument("--fresh", action="store_true",
                    help="someone asked for this check (the app passes it): sources that refresh a "
                         "remote list once a day do it now (Other machines: Homebrew's list)")
    ap.add_argument("--no-elsewhere", action="store_true",
                    help="skip the read-only Elsewhere sources (also RIVET_NO_ELSEWHERE=1)")
    args = ap.parse_args(argv)
    if args.fresh:
        os.environ["RIVET_FRESH"] = "1"      # read by backend/machines.py through Ctx.env

    t0 = time.monotonic()
    ensure_dirs()
    prev = read_prev()
    settings = load_settings()
    # Claude Code runs only when the user opted in (settings ai_triage, default off)
    use_ai = settings.get("ai_triage") is True and not args.no_llm
    host = host_facts()
    guard = Interrupt(prev, host, quiet=args.quiet)
    guard.install()
    began = now_iso()                # nothing has been read yet: a run that ends after this knows more (keep_newer_runs)

    try:
        write_checking(prev, host)
        fixture = load_fixture(args.fixture) if args.fixture else None
        # Elsewhere: never with a fixture (QA must not touch the network; a fixture may
        # carry a ready-made "elsewhere" object instead), never when switched off.
        ew = None
        if (fixture is None and not args.no_elsewhere
                and os.environ.get("RIVET_NO_ELSEWHERE") != "1"):
            ew = ElsewhereRun(prev, quiet=args.quiet).start()
        # with a fixture only a made-up rpm database is read (RIVET_RPM_FACTS), never this PC's own
        facts_run = (FactsRun() if (fixture is None or os.environ.get("RIVET_RPM_FACTS")) and os.environ.get("RIVET_NO_LEFTOVERS") != "1"
                     else None)
        dnf_i, fp_i, fw_i, steam = collect_all(fixture, quiet=args.quiet)
        # Held-back refs are shown, never offered: not counted, not selected, not triaged,
        # not part of the pending set that drives the notification.
        held = [i for i in fp_i if i.get("held")]
        fp_i = [i for i in fp_i if not i.get("held")]
        items = dnf_i + fp_i + fw_i
        log(
            f"collected dnf={len(dnf_i)} flatpak={len(fp_i)} fwupd={len(fw_i)} held={len(held)} "
            f"steam_running={steam} ({time.monotonic()-t0:.1f}s)",
            quiet=args.quiet,
        )

        flags = rules.apply_rules(items, steam_running=steam)
        flags["held_count"] = len(held)
        flags["held_candidates"] = sum(1 for i in held if i.get("hold_state") == "candidate")

        # What is known without asking: the model's earlier answers, else the rules' own words.
        # `todo` goes to the model after the list is on disk (ask_model).
        verdicts, todo = {}, []
        if use_ai:
            # the newer-Fedora row has no notes to read and its own fixed words: not the model's
            verdicts, todo = triage_mod.cached([i for i in items if not release_mod.is_release(i)],
                                               force=args.force_triage)
        for it in items:
            put_verdict(it, verdicts.get(it["id"]) or triage_mod.deterministic(it))

        groups = [
            {
                "id": gid,
                "title": title,
                "subtitle": sub,
                "items": [strip_private(i) for i in items if i["source"] == gid],
            }
            for gid, title, sub in GROUPS
        ]
        groups.append({"id": HELD_GROUP[0], "title": HELD_GROUP[1], "subtitle": HELD_GROUP[2],
                       "items": [strip_private(i) for i in held]})

        if fixture is None and sources.REMOTE_ERRORS:
            # 2026-11-01: a Flatpak remote that could not be read is said, never "up to date"
            flags["flatpak_remote_errors"] = list(sources.REMOTE_ERRORS)
        elif fixture is not None and fixture.get("flatpak_remote_errors"):
            flags["flatpak_remote_errors"] = fixture["flatpak_remote_errors"]
        doc = {
            "schema": SCHEMA,
            "generated_at": now_iso(),
            "checked_at": now_iso(),
            "status": "ok",
            "error": None,
            "host": host,
            "flags": flags,
            "summary": {
                "total": len(items),
                "total_bytes": sum(int(i.get("size_bytes") or 0) for i in items),
            },
            "groups": groups,
        }
        # What needs each package, and the leftovers: top-level and additive too, in no count.
        facts_late = facts_run is not None and not facts_run.ready()
        if facts_run is not None and not facts_late:
            put_facts(doc, facts_run.facts)
        elif facts_late and (prev or {}).get("leftovers"):
            doc["leftovers"] = prev["leftovers"]
        # Elsewhere is additive and top-level: not a group, not counted, not notified.
        late = False
        if fixture is not None and isinstance(fixture.get("elsewhere"), dict):
            doc["elsewhere"] = fixture["elsewhere"]
        elif ew is not None and ew.ready() and ew.doc:
            doc["elsewhere"] = ew.doc
        elif ew is not None:
            late = True
            if (prev or {}).get("elsewhere"):
                doc["elsewhere"] = prev["elsewhere"]      # last run's, until this one lands
        write_list(doc, began=began, late=late, quiet=args.quiet)
        guard.armed = False          # the result is on disk; a late signal must not replace it
        log(f"list written ({time.monotonic()-t0:.1f}s)"
            + (f"; {len(todo)} rows still to be read by the model" if todo else ""), quiet=args.quiet)
        # Health checks (2026-11-01, backend/health.py): a stat and a systemctl call each, their
        # own file (health.json), never a reason to fail the run; not with a fixture (QA).
        if fixture is None and os.environ.get("RIVET_NO_HEALTH") != "1":
            try:
                import health
                hdoc = health.run_checks()
                health.save(hdoc)
                if hdoc["checks"]:
                    log("health: " + ", ".join(c["id"] for c in hdoc["checks"]), quiet=args.quiet)
            except Exception as exc:  # noqa: BLE001
                log(f"health: {type(exc).__name__}: {exc}", quiet=args.quiet)
        if facts_late:
            facts = facts_run.wait()
            try:
                ans = leftovers.work_out(facts)
            except Exception:  # noqa: BLE001 - put_facts meets it again and says it
                ans = None
            doc = update_state(doc, lambda d: put_facts(d, facts, ans))
            log(f"needed-by and leftovers came after the list ({time.monotonic()-t0:.1f}s)", quiet=args.quiet)
        if todo:
            doc = ask_model(doc, items, todo, quiet=args.quiet, force=args.force_triage)

        def put_elsewhere(new: dict):
            def change(d: dict) -> bool:
                keep_newer_runs(new, d.get("elsewhere"), began)
                d["elsewhere"] = new
                return True
            return change

        if late and ew.wait():
            doc = update_state(doc, put_elsewhere(ew.doc))
            log("elsewhere finished after the main check; state.json written again", quiet=args.quiet)
        # Home Assistant core (2026-11-10, ha_core.py): read the release notes of a pending core
        # update and judge them against what this Home Assistant uses, once per (installed ->
        # latest), AFTER the result is on disk, inside the same budget as the layer below. The
        # notes are read whatever the AI setting; claude -p only when the user opted in (never
        # with --no-llm or a fixture: no fixture run gets here). Never fails the run.
        if ew is not None and isinstance(doc.get("elsewhere"), dict):
            try:
                import ha_core
                budget = min(ha_core.BUDGET_S, 950 - (time.monotonic() - t0))
                if budget >= 15 and ha_core.investigate(doc["elsewhere"].get("items") or [], use_ai=use_ai,
                                                        budget=budget, log=lambda m: log(m, quiet=args.quiet)):
                    doc = update_state(doc, put_elsewhere(doc["elsewhere"]))
            except Exception as exc:  # noqa: BLE001
                log(f"ha-core: {type(exc).__name__}: {exc}", quiet=args.quiet)
        # Other software: the "what it is / used by" lines nothing else could fill come from
        # `claude -p`, once per name (know-cache.json), AFTER the result is on disk, with a
        # hard budget. A failure leaves the line empty; it never fails the run.
        if ew is not None and isinstance(doc.get("elsewhere"), dict) and use_ai:
            try:
                import know
                # stay inside the unit's TimeoutStartSec (1015 s): the AI pass gets what is left
                budget = min(know.AI_BUDGET_S, 950 - (time.monotonic() - t0))
                if budget >= 15 and know.fill_ai(doc["elsewhere"].get("items") or [], budget=budget,
                                                 log=lambda m: log(m, quiet=args.quiet)):
                    doc = update_state(doc, put_elsewhere(doc["elsewhere"]))
            except Exception as exc:  # noqa: BLE001
                log(f"know: {type(exc).__name__}: {exc}", quiet=args.quiet)

        # notify only when the pending SET changed (compare item ids)
        ids = sorted(i["id"] for i in items)
        try:
            last = json.loads(LAST_SET_PATH.read_text()).get("ids")
        except Exception:
            last = None
        changed = last is None or sorted(last) != ids
        write_json_atomic(LAST_SET_PATH, {"ids": ids, "at": now_iso()})

        muted = os.environ.get("RIVET_NO_NOTIFY") == "1"
        may_notify = args.notify and not muted and settings.get("notify", True)
        # A newer build of something pinned: say so once per version, whatever else changed.
        for h in held:
            if h.get("hold_state") != "candidate":
                continue
            _key, hold = holds.find(holds.load(), h["ref"])
            if hold is None or hold.get("notified_candidate") == h["to"]:
                continue
            title, body = holds.candidate_notification(h)
            if may_notify and notify.send(title, body, quiet=args.quiet):
                holds.mark_notified(h["ref"], h["to"])
                log(f"notified: {title} — {body}", quiet=args.quiet)
            else:
                log(f"held candidate {h['display_name']} {h['to']}: not notified "
                    f"(--notify={args.notify}, muted={muted})", quiet=args.quiet)

        if changed and items and may_notify:
            title, body = notify.build_body(items, flags)
            ok = notify.send(title, body, quiet=args.quiet)
            log(f"notified: {title} — {body} (ok={ok})", quiet=args.quiet)
        else:
            log(
                f"no notification (changed={changed}, items={len(items)}, "
                f"--notify={args.notify}, muted={muted}, "
                f"settings.notify={settings.get('notify', True)})",
                quiet=args.quiet,
            )

        log(
            f"done: {len(items)} pending, status=ok in {time.monotonic()-t0:.1f}s",
            quiet=args.quiet,
        )
        return 0

    except Exception as exc:  # never leave a half-written / stale-checking state
        import traceback

        log("collect failed:\n" + traceback.format_exc(), quiet=False)
        try:
            with state_lock():
                write_json_atomic(STATE_PATH, carry_doc(on_disk(prev), status="error",
                                                        error=f"{type(exc).__name__}: {exc}"[:500], host=host))
            guard.armed = False
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    sys.exit(main())
