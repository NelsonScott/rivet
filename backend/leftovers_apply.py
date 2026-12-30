"""Remove the leftovers of this PC, and put them back (2026-12-30, CONTRACT.md "Leftovers").

A plan carries `leftovers:dnf` (remove) or `leftovers:undo` (put back) beside its other ids; rivet_apply.run_real
calls run() after this PC's system updates. Both are one transaction of dnf5daemon, whose own polkit action asks,
exactly like an update. Nothing here starts a process as root, and nothing is ever forced:

  remove    the list is worked out again (the update before it may have changed it, a program may have started):
            only what the page showed AND nothing needs or uses now. dnf's resolved transaction must remove exactly those packages at exactly those
            versions and do nothing else, or nothing runs.
  put back  an install of the names Rivet removed; anything that would remove, replace or change an installed
            package stops it.

What happened is read from the rpm database afterwards, package by package, whatever dnf said.
"""
from __future__ import annotations

import re

import common
import holds
import leftovers as L
import rpm_facts
from common import now_iso

STEP = "leftovers"


def why_not(state_ok: bool, has_release: bool) -> str | None:
    """Reasons this run leaves the leftovers alone, whatever they are."""
    if not state_ok:
        return "the updates before it did not all go through"
    if has_release:
        return "a new Fedora is downloaded in this run"
    p = holds.path()
    if p.exists():
        try:
            doc = holds._parse(p.read_text())
            waiting = any(h.get("pending_trial") for h in (doc.get("holds") or {}).values())
        except (OSError, ValueError, AttributeError):
            return "the list of held-back things cannot be read"
        if waiting:
            return "a held-back build is on trial and may still be rolled back"
    return None


class _Tap:
    """The daemon's events, all under this one step, in the words of a removal."""

    def __init__(self, em, verb):
        self.em, self.verb = em, verb

    def __call__(self, step, status, pct=None, msg="", log=None, **_extra):
        msg = re.sub(r"^Installing (\d+) packages", lambda m: f"{self.verb} {L.packages(int(m.group(1)))}", msg or "")
        self.em.emit(STEP, "progress", pct if step == "install" else None, msg, log)


def _nevra(r: dict) -> str:
    return f"{r['name']}-{r['evr'].removeprefix('0:')}.{r['arch']}"


def _key(r: dict) -> tuple:
    return r["name"], r["evr"], r["arch"]


def _cancelled(error: str | None) -> bool:
    return bool(re.search(r"not authori[sz]ed|authorization|authentication|dismissed", (error or "").lower()))


def _transaction(em, verb: str, prepare, check, *, resolve_only: bool, available: bool, comment: str) -> dict:
    """open -> prepare(daemon) -> resolve -> check(entries, pkgs) -> do_transaction.
    {"ran", "refused": why | None, "errors": [...]}: what landed is the caller's to find out."""
    import rivet_apply as A
    res = {"ran": False, "refused": None, "errors": []}
    try:
        daemon = A.make_daemon(_Tap(em, verb))
    except Exception as exc:  # noqa: BLE001
        res["errors"].append(f"cannot reach dnf5daemon: {exc}")
        return res
    try:
        daemon.open(available=available)
        prepare(daemon)
        entries, code = daemon.resolve()
        probs = daemon.problems()
        pkgs = [A.tx_pkg(e) for e in entries]
        res["refused"] = check(entries, pkgs)
        if code > 1 or (probs and code != 0 and res["refused"]):
            res["refused"] = f"dnf could not work it out ({probs[0][:200] if probs else f'code {code}'})"
        if res["refused"] or resolve_only:
            return res
        res["ran"] = True
        if not daemon.do_transaction(comment=comment):
            res["errors"].append("dnf reported that the transaction failed")
    except Exception as exc:  # noqa: BLE001 - DnfError, or anything the bus throws
        res["errors"].append(str(exc))
    finally:
        res["errors"] = list(dict.fromkeys(list(getattr(daemon, "errors", [])) + res["errors"]))
        try:
            daemon.close()
        except Exception:  # noqa: BLE001
            pass
    return res


def _other_things(entries: list, pkgs: list, allowed: str) -> list[str]:
    """What of a resolved transaction is not a plain `allowed` ("remove" | "install") of a package."""
    return [f"{str(e[1]).lower()} {p['name']}" if p else f"change {e[0]}" for e, p in zip(entries, pkgs)
            if not p or p["action"] != allowed or str(e[0]).lower() != "package"]


def _result(kind: str, **more) -> dict:
    return {"kind": kind, "status": "ok", "planned": 0, "done": 0, "size_bytes": 0, "failed": [], "stayed": [], "extra": [],
            "msg": "", "cause": None, "error": None, **more}


def _end(em, res: dict, status: str, msg: str, *, cause: str | None = None, error: str | None = None) -> dict:
    """status: ok | warn (part of it) | fail (nothing of it) | skip (not tried)."""
    res.update(status=status, msg=msg, cause=cause or (msg if status in ("warn", "fail") else None), error=error)
    em.emit(STEP, {"warn": "ok"}.get(status, status), 100, msg, None, **({"warning": msg} if status == "warn" else {}),
            **({"error": error} if error else {}))
    return res


def _stop_words(r: dict, nothing: str) -> str:
    if r["refused"]:
        return f"{nothing.rstrip(chr(46))}: {r['refused']}."
    err = r["errors"][0] if r["errors"] else None
    if _cancelled(err):
        return f"The administrator password prompt was cancelled or denied. {nothing}"
    return f"dnf could not do it{f' ({err.rstrip(chr(46))[:200]})' if err else ''}. {nothing}"


def remove(em, state: dict, *, resolve_only: bool = False) -> dict:
    import rivet_apply as A
    shown = [m["id"] for m in ((state.get("leftovers") or {}).get("members") or []) if isinstance(m, dict) and m.get("id")]
    res = _result("remove", planned=len(shown))
    nothing = "No leftover was removed."
    em.emit(STEP, "start", 0, "Looking again at what nothing needs…", None)
    if not shown:
        return _end(em, res, "fail", f"There is no leftover in the current list. {nothing}")
    facts = rpm_facts.read(fresh=True)
    try:
        go, stays = L.split(facts)
    except L.Unknown as exc:
        return _end(em, res, "fail", f"{str(exc)[:1].upper()}{str(exc)[1:]}. {nothing}")
    pkgs, now = facts["packages"], set(go)
    rows = [{"name": pkgs[na]["name"], "arch": pkgs[na]["arch"], "evr": pkgs[na]["evrs"][0], "size_bytes": pkgs[na]["size"],
             "summary": pkgs[na].get("summary") or ""} for na in shown if na in now]
    # the reasons of their own first (a program that runs), then what stays because of those: the order of `stays`
    order = {na: n for n, na in enumerate(stays)}
    res["stayed"] = [{"name": pkgs[na]["name"], "why": stays.get(na) or "something needs it again"}
                     for na in sorted(shown, key=lambda na: order.get(na, -1)) if na not in now and na in pkgs]
    # what the page showed could still pull a package along that it did not show: dnf's answer below decides
    stayed = _stayed_words(res["stayed"])
    if not rows:
        return _end(em, res, "skip", f"{nothing}{stayed or ' They are gone already.'}")
    want = {_key(r) for r in rows}

    def check(entries, tx):
        other = _other_things(entries, tx, "remove")
        got = {_key(p) for p in tx if p}
        more, less = sorted(n for n, _e, _a in got - want), sorted(n for n, _e, _a in want - got)
        if other:
            return f"dnf would also {L.and_list(other[:3], len(other))}"
        if more:
            return f"dnf would also remove {L.and_list(more[:4], len(more))}"
        if less:
            return f"dnf would not remove {L.and_list(less[:4], len(less))}"
        return None
    em.emit(STEP, "progress", None, f"Asking dnf what removing {L.packages(len(rows))} would do…", " ".join(_nevra(r) for r in rows))
    # Written before the transaction: were this process killed in the middle, what is gone can still be put back.
    # Only packages that are not installed are ever offered, so a name too many here does nothing.
    r = _transaction(em, "Removing", lambda d: d.remove([_nevra(x) for x in rows]),
                     lambda e, p: check(e, p) or (None if resolve_only else L.remember_removed([dict(x, at=now_iso()) for x in rows])),
                     resolve_only=resolve_only, available=False, comment="Rivet (leftovers)")
    if resolve_only and not r["refused"] and not r["errors"]:
        return _end(em, res, "skip", f"--resolve-only: dnf would remove exactly {L.packages(len(rows))}.{stayed}")
    if not r["ran"]:
        return _end(em, res, "fail", _stop_words(r, nothing) + stayed, error=(r["errors"] or [None])[0])
    snap = A.rpmdb_snapshot()
    if not snap:
        return _end(em, res, "fail", "The rpm database cannot be read, so Rivet does not know which leftovers are gone. Check again later.",
                    error=(r["errors"] or [None])[0])
    gone = [x for x in rows if not any(a == x["arch"] for _e, a in snap.get(x["name"], ()))]
    try:
        L.forget_chosen({f"{x['name']}.{x['arch']}" for x in gone})
    except OSError as exc:                  # they are gone all the same, and that is what the result is about
        common.log(f"leftovers: {L.chosen_path().name} could not be written ({exc})", quiet=True)
    res["failed"] = [x["name"] for x in rows if x not in gone]
    res["done"], res["size_bytes"] = len(gone), sum(x["size_bytes"] for x in gone)
    if res["failed"]:
        L.forget_removed({f"{x['name']}.{x['arch']}" for x in rows if x not in gone})
    err = r["errors"][0] if r["errors"] else None
    if not gone:
        return _end(em, res, "fail", _stop_words(r, nothing) + stayed, error=err)
    said = f"Removed {L.packages(len(gone))} nothing needed ({L.size(res['size_bytes'])}). "
    back = f"You can put {'it' if len(gone) == 1 else 'them'} back for {L.UNDO_DAYS} days."
    if res["failed"]:
        return _end(em, res, "warn", said + f"Not removed: {L.and_list(res['failed'][:6], len(res['failed']))}"
                    + (f" ({err.rstrip('.')[:160]})" if err else "") + f". {back}{stayed}", error=err)
    if err:                                 # every package is gone: a cleanup script complained, and that is all
        return _end(em, res, "warn", said + f"dnf reported a problem on the way ({err.rstrip('.')[:160]}). {back}{stayed}", error=err)
    return _end(em, res, "ok", said + back + stayed)


def _stayed_words(stayed: list[dict]) -> str:
    if not stayed:
        return ""
    said = f" {stayed[0]['name']} stays: {stayed[0]['why']}."
    rest = stayed[1:]
    if len(rest) == 1:
        return said + f" {rest[0]['name']} stays: {rest[0]['why']}."
    return said + (f" {len(rest)} more stay: {L.and_list([s['name'] for s in rest[:4]], len(rest))}." if rest else "")


def put_back(em, state: dict, *, resolve_only: bool = False) -> dict:
    """An install of the names. The version may be newer, and dnf then counts them as installed by you: they are
    not offered as leftovers again."""
    import rivet_apply as A
    nothing = "Nothing was put back."
    em.emit(STEP, "start", 0, "Looking at what was removed…", None)
    snap = A.rpmdb_snapshot()
    if not snap:
        return _end(em, _result("undo"), "fail", f"The rpm database cannot be read. {nothing}")

    def there(r, s):
        return any(a == r["arch"] for _e, a in s.get(r["name"], ()))
    rows = [r for r in L.load_removed() if not there(r, snap)]
    res = _result("undo", planned=len(rows))
    if not rows:
        return _end(em, res, "fail", f"There is nothing to put back (Rivet remembers for {L.UNDO_DAYS} days). {nothing}")
    want = {(r["name"], r["arch"]) for r in rows}
    absent: list[str] = []

    def check(entries, tx):
        other = _other_things(entries, tx, "install")
        if other:
            return f"dnf would also {L.and_list(other[:3], len(other))}"
        got = {(p["name"], p["arch"]) for p in tx}
        absent.extend(sorted(n for n, _a in want - got))
        res["extra"] = sorted(n for n, _a in got - want)
        return None if got & want else "dnf offers none of them any more"
    em.emit(STEP, "progress", None, f"Asking dnf for {L.packages(len(rows))}…", " ".join(f"{n}.{a}" for n, a in sorted(want)))
    r = _transaction(em, "Installing", lambda d: d.install([f"{n}.{a}" for n, a in sorted(want)]), check,
                     resolve_only=resolve_only, available=True, comment="Rivet (put leftovers back)")
    if resolve_only and not r["refused"] and not r["errors"]:
        return _end(em, res, "skip", f"--resolve-only: dnf would put back {L.packages(len(rows) - len(absent))}.")
    after = A.rpmdb_snapshot() if r["ran"] else snap
    back = [x for x in rows if there(x, after)]
    res["failed"] = [x["name"] for x in rows if x not in back]
    res["done"], res["size_bytes"] = len(back), sum(int(x.get("size_bytes") or 0) for x in back)
    err = r["errors"][0] if r["errors"] else None
    if not back:
        return _end(em, res, "fail", _stop_words(r, nothing), error=err)
    said = f"Put {L.packages(len(back))} back." + (f" {L.and_list(res['extra'][:4], len(res['extra']))} came along." if res["extra"] else "")
    if res["failed"]:
        gone = [n for n in res["failed"] if n in absent]
        why = " (no repository has " + ("it" if len(gone) == 1 else "them") + " any more)" if gone == res["failed"] else f" ({err.rstrip('.')[:160]})" if err else ""
        return _end(em, res, "warn", said + f" Not put back: {L.and_list(res['failed'][:6], len(res['failed']))}{why}.", error=err)
    return _end(em, res, "warn" if err else "ok", said + (f" dnf reported a problem on the way ({err.rstrip('.')[:160]})." if err else ""), error=err)


def run(em, plan_id: str, state: dict, *, ok: bool, has_release: bool, resolve_only: bool = False) -> dict:
    """The leftovers part of a plan. Never raises. state.json gets the new list, so the page does not wait for the
    next check to stop offering what is gone."""
    undo = plan_id == L.UNDO_ID
    why = why_not(ok, has_release)
    if why:
        res = _result("undo" if undo else "remove")
        return _end(em, res, "skip", f"The leftovers were left alone: {why}.")
    try:
        res = (put_back if undo else remove)(em, state, resolve_only=resolve_only)
    except Exception as exc:  # noqa: BLE001 - a bug here must not take the finished updates' result with it
        common.log(f"leftovers: {type(exc).__name__}: {exc}", quiet=True)
        return _end(em, _result("undo" if undo else "remove"), "fail", f"Rivet hit an error of its own with the leftovers ({type(exc).__name__}). Check again.",
                    error=str(exc))
    if not resolve_only and res["done"]:
        try:
            L.patch_state(L.section(rpm_facts.read()))
        except Exception as exc:  # noqa: BLE001
            common.log(f"leftovers: the list could not be renewed ({exc})", quiet=True)
    return res
