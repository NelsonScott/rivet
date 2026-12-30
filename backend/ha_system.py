"""Home Assistant OS, the supervisor and device firmware: update.install, then wait for them to come back.

Added 2026-12-29, CONTRACT.md "Home Assistant OS, the supervisor and firmware". Until then these rows
were Open only, because installing takes something away for a while. That is no reason to stop anyone
(CLAUDE.md, first principle): the row says what it costs, a tick or a click is the consent, and Rivet
does what a careful owner does around it:

  os          check_config first (the reboot starts Home Assistant again: a broken configuration
              would only show then), a backup, update.install, the VM reboots and the API is gone
              for minutes, then what worked before is compared with what works now (ha_after.py)
  supervisor  update.install; the supervisor restarts itself, Home Assistant stays up
  firmware    update.install; the device restarts, Home Assistant stays up

One rule decides: the entity's own `installed_version`, read back once Home Assistant is RUNNING, has
reached the version the row offered. It is not judged by an exit code, a silence, or the API being back.
"""
from __future__ import annotations

import os
import re
import time

import elsewhere as E
import elsewhere_apply as EA

_ALL = os.environ.get("RIVET_HA_SYSTEM_TIMEOUT_S")
# the whole wait after the install call. The supervisor's entity can be 5 minutes behind (Home Assistant
# asks the Supervisor that often), so its limit is well above that.
TIMEOUT_S = {"os": float(_ALL or 1200), "supervisor": float(_ALL or 900), "firmware": float(_ALL or 1200)}
# it went away, it is back, and it still reports the old version this long: that is the outcome
BACK_OLD_S = float(os.environ.get("RIVET_HA_BACK_OLD_S", "120"))


def run(em, it: dict, *, ctx: E.Ctx | None = None, sleep=time.sleep) -> int:
    kind, name = it.get("kind"), it.get("name")
    if it.get("source") != "ha" or kind not in E.HA_SYSTEM or it.get("action") != "ha_install":
        raise EA.Refused(f"{name}: Home Assistant only reports this one, it cannot install it.")
    eid, target = str(it.get("entity_id") or ""), str(it.get("latest") or "")
    if not re.match(r"^update\.[a-z0-9_]+$", eid):
        raise EA.Refused(f"refusing an odd entity id: {eid!r}")
    if not target:
        raise EA.Refused(f"{name}: no target version in the list (check again first).")
    other = EA.core_running()
    if other:
        raise EA.Refused(f"{EA.busy_line()} (rivet-apply {other}).")
    ctx = ctx or E.Ctx(env=os.environ)
    base, _token, auth = EA.ha_conn(ctx)
    EA._core_lock(True, str(name))
    try:
        return _run(em, it, ctx, base, auth, eid, target, sleep)
    finally:
        EA._core_lock(False)


def _attrs(ctx, base: str, auth: dict, eid: str) -> dict:
    """The entity's attributes; {} while it is unavailable, not set up yet, or cannot be read."""
    try:
        got = ctx.http_json(f"{base}/api/states/{eid}", headers=auth, timeout=10)
    except Exception:  # noqa: BLE001 - "not there yet" is an answer; the caller keeps waiting
        return {}
    a = got.get("attributes") if isinstance(got, dict) else None
    return a if isinstance(a, dict) else {}


def _run(em, it, ctx, base, auth, eid, target, sleep) -> int:
    kind, name, t_start = it["kind"], it["name"], time.monotonic()
    try:
        live = ctx.http_json(f"{base}/api/states/{eid}", headers=auth, timeout=10) or {}
    except Exception as exc:  # noqa: BLE001
        return EA._ha_fail(em, it, f"could not read it from Home Assistant at {base} ({E._why(exc)}); "
                           "nothing was installed", unreachable=E.unreachable(exc))
    la = (live.get("attributes") if isinstance(live, dict) else None) or {}
    if la.get("installed_version") and not la.get("in_progress") and not E.is_newer(la["installed_version"], target):
        return _ok(em, it, la["installed_version"], t_start, already=True)
    feats = int(la.get("supported_features") or 0)
    if la and not feats & E.HA_INSTALL:
        return EA._ha_fail(em, it, "Home Assistant no longer offers to install it; nothing was installed")
    before = None
    if kind == "os":
        em.emit(EA.STEP, "start", 0, "Checking Home Assistant's configuration first…",
                f"POST {base}/api/config/core/check_config")
        try:
            chk = ctx.http_json(f"{base}/api/config/core/check_config", headers=auth, data={}, timeout=90) or {}
        except Exception as exc:  # noqa: BLE001
            return EA._ha_fail(em, it, f"the configuration check did not answer ({E._why(exc)}); nothing was installed",
                               unreachable=E.unreachable(exc))
        if chk.get("result") != "valid":
            return EA._ha_fail(em, it, "Home Assistant's configuration does not check out, so it might not start again "
                               f"after the reboot ({str(chk.get('errors') or chk.get('result'))[:200]}); nothing was installed")
        import ha_after
        before = ha_after.snapshot(ctx, base, auth)
    else:
        em.emit(EA.STEP, "start", 0, f"Updating {name}…", None)
    data = {"entity_id": eid}
    if feats & E.HA_SPECIFIC_VERSION:
        data["version"] = target
    if feats & E.HA_BACKUP or (not la and it.get("backup")):
        data["backup"] = True
        em.emit(EA.STEP, "progress", None, f"Home Assistant takes a backup first, then installs {target}…", None)
    failed = EA.ask_install(em, it, ctx, base, auth, data, target)
    if failed is not None:
        return failed
    return _wait(em, it, ctx, base, auth, eid, target, sleep, t_start, before)


def _wait(em, it, ctx, base, auth, eid, target, sleep, t_start, before) -> int:
    kind, name, limit = it["kind"], it["name"], TIMEOUT_S[it["kind"]]
    who = "Home Assistant" if kind == "os" else str(name)         # what goes away and comes back
    gone = {"os": f"The Home Assistant VM is rebooting, this is expected. Rivet waits for it (up to {EA._dur(limit)})…",
            "supervisor": "The Supervisor is restarting, this is expected…",
            "firmware": "The device is restarting, this is expected…"}[kind]
    t0, last = time.monotonic(), None
    # what was seen, for the verdict: `progress` = installing at the last look (True or a percentage),
    # `began` = it was at some point, `have` = the last version read, `old_since` = back on the old one
    api_up, went_away, progress, began, have, old_since = True, False, None, False, it.get("installed"), None

    def say(msg: str) -> None:
        nonlocal last
        if msg != last:
            em.emit(EA.STEP, "progress", None, msg, None)
        last = msg

    while time.monotonic() - t0 < limit:
        sleep(EA.HA_POLL_S)
        try:
            cfg = ctx.http_json(f"{base}/api/config", headers=auth, timeout=10) or {}
        except E.HttpError as exc:
            if exc.status in (401, 403):
                return EA._ha_fail(em, it, f"Home Assistant refused the token while it came back ({exc})")
            cfg = None
        except Exception:  # noqa: BLE001 - refused / no route / no such name / timed out: it is away
            cfg = None
        if cfg is None:
            api_up, went_away, old_since, progress = False, True, None, None
            mins = int((time.monotonic() - t0) // 60)
            say(f"Still waiting for Home Assistant ({mins} min since the install started)…" if mins >= 2 else gone
                if kind == "os" else "Home Assistant does not answer right now. Rivet waits for it…")
            continue
        api_up = True
        if cfg.get("state") != "RUNNING":
            old_since = None
            say(f"Home Assistant answers again and is starting ({str(cfg.get('state') or 'not running yet').lower()})…")
            continue
        a = _attrs(ctx, base, auth, eid)
        now = a.get("installed_version")
        if now and not E.is_newer(now, target):
            health = None
            if kind == "os":
                import ha_after
                health = ha_after.settle_and_compare(ctx, base, auth, before, sleep=sleep,
                                                     emit=lambda m: em.emit(EA.STEP, "progress", 97, m, None))
            return _ok(em, it, now, t_start, health=health, checked=kind == "os")
        if a.get("in_progress"):
            pct = a.get("update_percentage")
            # still at it, so an API that was away for a moment was not the reboot
            progress, began, went_away = pct if isinstance(pct, (int, float)) else True, True, False
            old_since, have = None, now or have
            say(f"Home Assistant is installing {name} {target}…" + ("" if progress is True else f" {int(progress)}%"))
            continue
        progress = None
        if not now:
            went_away, old_since = True, None
            say(gone if kind != "os" else "Home Assistant is back, and is still reading the version of its system…")
            continue
        have = now
        if went_away:
            old_since = old_since or time.monotonic()
            say(f"{who} is back but still reports {now}. Rivet looks a little longer…")
            if time.monotonic() - old_since >= BACK_OLD_S:
                return EA._ha_fail(em, it, f"{who} came back on {'HA OS ' if kind == 'os' else ''}{now}, not {target}: "
                                   "the update did not take, and the old version is running")
    return _not_finished(em, it, target, limit, api_up=api_up, went_away=went_away, progress=progress,
                         began=began, have=have)


def _not_finished(em, it, target, limit, *, api_up, went_away, progress, began, have) -> int:
    took = EA._dur(limit)
    if not api_up:
        return EA._ha_fail(em, it, f"it did not finish within {took}: Home Assistant has not come back; open it "
                           "(or the VM console) to see what happened", unreachable=True)
    if progress is not None:
        seen = "it is still installing" + ("" if progress is True else f" ({int(progress)}%)") + ", and may still finish; check again later"
    elif went_away:
        seen = "it went away and has not reported a version since; check again later"
    else:
        seen = f"it {'began, then stopped' if began else 'never went away'}, and still reports {have}; see Settings › System › Logs in Home Assistant"
    return EA._ha_fail(em, it, f"it did not finish installing {target} within {took}: {seen}")


def _ok(em, it: dict, version, t_start: float, *, already: bool = False, health: dict | None = None,
        checked: bool = False) -> int:
    mins = int((time.monotonic() - t_start) // 60)
    msg = f"{it['name']} was already on {version}." if already else f"{it['name']} is now {version}" + (
        ", and Home Assistant is running again" if it["kind"] == "os" else "") + (f" ({mins} min)." if mins else ".")
    note = None
    if checked:
        import ha_after
        note = ha_after.line(health)
        msg += " " + note
    row = EA.updated_row(it, str(version), result="installed", note=note)
    em.emit(EA.STEP, "ok", 100, msg, None)
    EA.patch_state(row)
    other = {"id": it["id"], "result": "installed", "item": row}
    if checked:
        other["health"] = dict(health, problems=ha_after.problems(health)) if health else {"problems": None}
    em.done("ok", reboot_required=False, kmod_verified=None, summary=msg, other=other)
    return 0
