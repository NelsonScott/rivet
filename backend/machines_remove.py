"""Homebrew packages on another machine that can only be removed, and removing them.

Added 2026-12-27 (g); see CONTRACT.md "Other machines", "What can only be removed". After the first
real run the row kept saying "needs you at <label>" for packages nobody can update, there or here.
Two kinds, told apart from what Homebrew itself says (three read-only lines of the read script):

    leftover    behind or disabled, installed as a dependency, and nothing installed uses it.
                Removed as part of the row's Update ("Clean up" when that is all there is).
    disabled    Homebrew no longer offers it, and it is yours (a cask, or a formula you installed).
                Its own Remove, one package at a time, after a confirmation.

Rules of this file:
- Homebrew decides whether something may go: a plain `brew uninstall`, never with --force or
  --ignore-dependencies, one package per session. HOMEBREW_NO_AUTOREMOVE=1, because `brew
  uninstall` otherwise goes on to remove every other unneeded formula too.
- The list may be hours old, so every package is looked at again right before: still installed as a
  dependency (leftover), still disabled. No readable answer means it is not touched. A package
  that runs as a Homebrew service is in use, whatever `brew leaves` says.
- What Homebrew says afterwards decides, not the exit code; then the same after-check as an update.
- Only on a machine with "apply": true. Remove is never in a batch or the safe set.
- A step that stops on the machine's password ends `needs_you` with `needs_password: true`. The app
  asks for it and starts the same run again; every uninstall of that run then has the password
  (machines_apply.remote), which was tried once before anything was sent.
"""
from __future__ import annotations

import json
import os
import re
import shutil

import elsewhere_apply as EA
import machines as M
import machines_left as ML
import machines_password as MP
from common import now_iso
from elsewhere_apply import Refused

REMOVE_TIMEOUT_S = float(os.environ.get("RIVET_BREW_REMOVE_TIMEOUT_S", "300"))       # one package
LOOK_TIMEOUT_S = 40
LEFT = "brew-remove"                    # its own shelf in machines-left.json

# Constant text, no single quotes, the names as "$@", like the scripts of machines_apply.
_BREW = r"""
export LC_ALL=C HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_ANALYTICS=1 HOMEBREW_NO_ENV_HINTS=1 NONINTERACTIVE=1 HOMEBREW_NO_AUTOREMOVE=1
printf "@@RIVET begin\n"
B=$(command -v brew 2>/dev/null)
for p in /opt/homebrew/bin/brew /usr/local/bin/brew; do
  if [ -z "$B" ] && [ -x "$p" ]; then B=$p; fi
done
if [ -z "$B" ]; then echo "Homebrew is not installed here."; exit 127; fi
kind=$1; shift
"""
REMOVE_SCRIPT = _BREW + r"""
if [ "$kind" = cask ]; then "$B" uninstall --cask -- "$1" 2>&1 </dev/null; else "$B" uninstall --formula -- "$1" 2>&1 </dev/null; fi
"""
# read-only: what Homebrew knows about these packages now (installed or not, disabled or not)
LOOK_SCRIPT = _BREW + r"""
printf "@@RIVET info\n"
if [ "$kind" = cask ]; then "$B" info --json=v2 --cask -- "$@" 2>/dev/null </dev/null; else "$B" info --json=v2 --formula -- "$@" 2>/dev/null </dev/null; fi
printf "@@RIVET end\n"
"""
SCRIPTS = {"brew-remove": REMOVE_SCRIPT, "brew-look": LOOK_SCRIPT}

# Homebrew's own words for its reason codes (its deprecate_disable.rb); any other reason is a sentence already
WHY = {
    "does_not_build": "it does not build", "no_license": "it has no license",
    "repo_archived": "its project is archived", "repo_removed": "its project was taken down",
    "unmaintained": "nobody maintains it any more", "unreachable": "its download is no longer reachable",
    "unsupported": "its makers no longer support it", "deprecated_upstream": "its makers retired it",
    "versioned_formula": "it is an old version kept beside the current one",
    "checksum_mismatch": "its download no longer matches its checksum",
    "discontinued": "its makers discontinued it", "moved_to_mas": "it is only in the Mac App Store now",
    "no_longer_available": "its makers no longer offer it",
    "no_longer_meets_criteria": "it no longer meets Homebrew's rules",
    "fails_gatekeeper_check": "it does not pass the macOS Gatekeeper check",
}


def short(name) -> str:
    return str(name).split("/")[-1]


# --------------------------------------------------------------------------- reading
def parse_info(lines: list | None) -> dict | None:
    """`brew info --json=v2` -> {short name: {installed, disabled, dependency, pinned}}; None = no answer.
    `disabled` is the reason in words (or None); `dependency` is True only when every installed
    version says it was not asked for (an old install that does not say counts as asked for)."""
    raw = "\n".join(lines or []).strip()
    try:
        doc = json.loads(raw[raw.index("{"):])
    except ValueError:
        return None
    out = {}
    for kind in ("formulae", "casks"):
        for p in doc.get(kind) or [] if isinstance(doc, dict) else []:
            if not isinstance(p, dict):
                continue
            cask = kind == "casks"
            name = p.get("token") if cask else p.get("name")
            kegs = [] if cask else [k for k in p.get("installed") or [] if isinstance(k, dict)]
            why = str(p.get("disable_reason") or "").strip()
            out[short(name)] = {
                "installed": (p.get("installed") or None) if cask else (str(kegs[-1].get("version")) if kegs else None),
                "disabled": (WHY.get(why) or (f"it {why.rstrip('.!')}"[:160] if why else "it gives no reason"))
                if p.get("disabled") is True else None,
                "dependency": bool(kegs) and all(k.get("installed_on_request") is False for k in kegs),
                "pinned": p.get("pinned") is True}
            deps = kegs[-1].get("runtime_dependencies") if kegs else None       # 2026-12-27 s: all of them, not only the direct ones
            if isinstance(deps, list) and all(isinstance(d, dict) and isinstance(d.get("full_name"), str) for d in deps):
                out[short(name)]["uses"] = {short(d["full_name"]) for d in deps}
    return out


def mark(E, members: list, sec: dict) -> None:
    """The collector's side (machines.rows_brew): tag the outdated packages with `disabled` (why
    Homebrew no longer offers it) and `leftover`, and add the disabled leftovers that are not
    behind. Sections that are missing or unreadable tag nothing: the row is as it was before."""
    unused = {short(x.strip()) for x in sec.get("brew-unused") or [] if x.strip()}
    formulae = parse_info(sec.get("brew-info")) or {}
    casks = parse_info(sec.get("brew-info-casks")) or {}
    seen = set()
    for p in members:
        n = short(p["name"])
        i = (casks if p["cask"] else formulae).get(n) or {}
        if i.get("disabled"):
            p["disabled"] = i["disabled"]
        if p["cask"]:
            continue
        seen.add(n)
        if n in unused:
            p["leaf"] = False                    # nothing uses it, but nobody asked for it either
            if i.get("dependency") and not i.get("pinned"):
                p["leftover"] = True
    for p in members:                               # 2026-12-27 s: which of the other packages here it runs on; no `uses` = not known
        uses = None if p["cask"] else (formulae.get(short(p["name"])) or {}).get("uses")
        if uses is not None:
            p["uses"] = sorted(q["name"] for q in members if not q["cask"] and q is not p and short(q["name"]) in uses)
    for n in sorted(unused - seen):
        i = formulae.get(n) or {}
        if i.get("disabled") and i["dependency"] and not i["pinned"]:
            members.append(dict(M.member(E, n, i["installed"], i["installed"], cask=False, leaf=False),
                                disabled=i["disabled"], leftover=True))


def removable(p) -> bool:
    """May this member have its own Remove: disabled, and yours."""
    return isinstance(p, dict) and isinstance(p.get("disabled"), str) and bool(p["disabled"]) \
        and p.get("leftover") is not True and p.get("kept") is not True and (p.get("cask") is True or p.get("leaf") is True)


def key_of(p: dict) -> str:
    return f"{'cask' if p.get('cask') else 'formula'}:{p.get('name')}"


def shown(kind: str, name: str) -> str:
    return f"brew uninstall --{kind} -- {name}"


def offer(it: dict) -> None:
    """Mark the members that get a Remove (called by machines_apply.offer: apply is on, it answered)."""
    import machines_apply as MA
    for p in it.get("members") or []:
        p.pop("remove", None)
        if removable(p) and MA.NAME_RE.match(str(p.get("name"))):
            p["remove"] = shown("cask" if p.get("cask") else "formula", p["name"])


def leftovers_words(left: list) -> str:
    return (f"{M.plural(len(left), 'leftover')}, nothing uses {'it' if len(left) == 1 else 'them'}: "
            f"{M.names([p['name'] for p in left])}.")


def disabled_words(dead: list) -> str:
    return "Homebrew no longer offers " + M.names([f"{p['name']} ({p['disabled']})" for p in dead], 3) + "."


# --------------------------------------------------------------------------- one package
USED = re.compile(r"required by (.+?), which (?:is|are) currently installed", re.S)
FIXED = re.compile(r"has multiple installed versions|is pinned", re.I)
# said by the machine when a step wants root and nobody can type (the word itself stays out of this file)
WANTS_PASSWORD = re.compile(r"a password is required|a terminal is required to read the password", re.I)
PASSWORD = "removing it asks for the Mac's password"
SERVICE = "it runs as a Homebrew service"


def look(ssh: str, m: dict, kind: str, names: list[str]) -> dict | None:
    import machines_apply as MA
    sec = MA.ask(ssh, m, LOOK_SCRIPT, [kind, *names], LOOK_TIMEOUT_S)
    return parse_info(sec.get("info")) if sec and "end" in sec else None


def why_kept(lines: list, name: str) -> str:
    """One plain reason for a package that is still there after `brew uninstall`."""
    text = "\n".join(lines)
    used = USED.search(text)
    if used:
        return f"{' '.join(used.group(1).split())[:80]} still uses it"
    # with the password at hand (it was right) such a line is not a question any more: say what Homebrew said
    if WANTS_PASSWORD.search(text) and not MP.held():
        return PASSWORD
    first = next((re.sub(r"^Error: ", "", ln) for ln in lines if ln.startswith("Error: ")), None)
    return first[:140].rstrip(".") if first else "Homebrew did not remove it and gave no reason"


def remove_all(em, ssh: str, m: dict, kind: str, names: list[str], services: dict | None, fit) -> dict:
    """Uninstall `names`, one session each, and ask Homebrew afterwards what is still there.
    `fit(info)` -> why a package must not be touched after all, or None. ->
    {removed: [..], kept: {name: why}, password: bool, lost: why the answer is not known, or None}"""
    import machines_apply as MA
    out = {"removed": [], "kept": {}, "password": False, "lost": None, "unasked": False}
    now = look(ssh, m, kind, names)
    if now is None:
        return dict(out, unasked=True, kept={n: "Rivet could not confirm first that it can go" for n in names})
    tried, said = [], {}
    for n in names:
        i = now.get(short(n))
        if i is None:
            out["kept"][n] = "Rivet could not confirm first that it can go"
        elif not i["installed"]:
            out["removed"].append(n)                    # somebody was faster
        elif services is None and kind == "formula":
            out["kept"][n] = "Rivet could not tell whether it runs as a service"
        elif (services or {}).get(short(n)) == "started":
            out["kept"][n] = SERVICE
        elif fit(i):
            out["kept"][n] = fit(i)
        else:
            em.emit(MA.STEP, "progress", None, f"Removing {n} from {m['label']}…", f"{m['label']} $ {shown(kind, n)}")
            res = MA.remote(em, ssh, m["host"], REMOVE_SCRIPT, [kind, n], REMOVE_TIMEOUT_S)
            if not res["began"]:
                out["kept"][n] = MA.not_sent(res, m, REMOVE_TIMEOUT_S)
                out["lost"] = None if not tried else out["kept"][n]
                break
            tried.append(n)
            said[n] = res["lines"]
            if res["rc"] in (124, 255):
                out["lost"] = MA.how_it_ended("brew", res, REMOVE_TIMEOUT_S, m["label"])
                break
    for n in names:
        if n not in out["removed"] and n not in out["kept"] and n not in tried:
            out["kept"][n] = "not tried"
    if tried:
        after = look(ssh, m, kind, tried)
        if after is None or any(short(n) not in after for n in tried):
            out["lost"] = out["lost"] or f"{m['label']} did not answer afterwards"
            return out
        cut, out["lost"] = out["lost"], None            # Homebrew's own answer settles it
        for n in tried:
            if not after[short(n)]["installed"]:
                out["removed"].append(n)
            else:
                out["kept"][n] = cut if cut and n == tried[-1] else why_kept(said[n], n)
        out["password"] = PASSWORD in out["kept"].values()
    return out


# --------------------------------------------------------------------------- leftovers (part of Update)
def not_a_leftover(i: dict) -> str | None:
    return None if i["dependency"] and not i["pinned"] else "it is not a leftover any more"


def clean_up(em, ssh: str, m: dict, latest: dict, services: dict | None) -> dict:
    """The leftovers of an Update; `latest` = {name: the version the list offers}. What Homebrew
    refuses for a lasting reason is remembered, so it is not offered again at this version."""
    r = remove_all(em, ssh, m, "formula", list(latest), services, not_a_leftover)
    if not r["lost"]:
        ML.record(m["id"], LEFT, {n: (latest[n], why) for n, why in r["kept"].items()
                                  if why.endswith("still uses it") or why == SERVICE or FIXED.search(why)}, r["removed"])
    return r


def kept_words(kept: dict) -> str:
    return "Not removed: " + ", ".join(f"{n} ({why})" for n, why in kept.items())


def closed_row(it: dict, summary: str, result: str, note: str | None, ac: dict | None) -> dict:
    """The row once nothing is left in it that Rivet offers."""
    row = EA.updated_row(it, None, result="updated", note=note)
    row["last_run"]["result"] = result
    for k in ("can_update", "ask", "does", "button", "badge", "manual", "password"):
        row.pop(k, None)
    row.update(command=None, action=None, summary=summary, members=[p for p in it.get("members") or [] if p.get("kept")], count=0, stuck_count=0, installed=None,
               latest=None, badge="done", after_check=ac)
    return row


def finish(em, it: dict, m: dict, ssh: str, r: dict, before: dict, *, what: str, closed: str, result: str, own_steps: bool = False,
           **extra) -> int:
    """After a removal: read the machine again, the after-check, the row and the done event.
    `what`: "Removed rar from MacBook" (used when something went). `own_steps`: it was an Update (Clean up),
    so what it left off is put right in the same run (2026-12-27 s)."""
    import machines_apply as MA
    import machines_fix
    label = m["label"]
    if r["lost"]:
        return MA._fail(em, it, f"{r['lost']}, so Rivet could not confirm what was removed. Check again", **extra)
    kept = r["kept"]
    if r["unasked"]:
        return MA._fail(em, it, f"{label} did not say what it has installed, so nothing was removed. Check again", **extra)
    if r["password"]:
        extra["needs_password"] = True
    em.emit(MA.STEP, "progress", 90, f"Reading {label} again to see what it says now…", None)
    ac, fixed = MA.brew_after(ssh, m, before, []) if r["removed"] else None, []
    if ac and own_steps:
        ac, fixed = machines_fix.after_update(em, ssh, m, ac)
    ac = machines_fix.with_earlier(ssh, m, it, ac)      # 2026-12-27 i: a problem from an earlier update stays
    status, sec, why = MA.reread(ssh, m)
    rows = MA.brew_rows(m, sec) if status == "ok" else None
    fresh = next((x for x in rows or [] if x.get("id") == it["id"] and x.get("status") == "ok"), None)
    if rows is None and not r["removed"]:
        fresh = dict(it)
    elif rows is None:                                  # it went, but the list is the old one: take it out of that
        gone = {short(n) for n in r["removed"]}
        fresh = dict(it, members=[p for p in it.get("members") or [] if short(p.get("name")) not in gone])
        fresh = fresh if fresh["members"] else None
        for k in ("can_update", "ask", "does", "button", "password"):
            (fresh or {}).pop(k, None)
        if fresh:
            fresh.update(action=None, command=None, manual="Check again")
    elif fresh is not None:
        fresh = MA._fresh(it, [fresh], m)
    if r["removed"]:
        msg = what + MA.then(fixed) + (f", but {ac['problems'][0]}" if not ac["ok"] else "") + "."
        msg += f" {kept_words(kept)}." if kept else ""
        msg = f"{msg} {MA.check_line(ac)}".strip()
        end = "needs_you" if r["password"] else result
    else:
        msg = f"nothing was removed from {label}. {kept_words(kept)}"
        # Homebrew kept it because something uses it: that is an answer, not a failure
        end = "needs_you" if r["password"] else \
            "partial" if all(w.endswith("still uses it") or w == SERVICE for w in kept.values()) else "failed"
    note = msg if kept or (ac and not ac["ok"]) else None
    row = fresh if fresh is not None else closed_row(it, closed if r["removed"] else "nothing removed", end, note, ac)
    if r["removed"] and own_steps and note is None:
        note = what + MA.then(fixed) + "."
    if ac:
        extra.update(fixed=fixed, not_fixed=machines_fix.open_points(ac))
    row["last_run"] = dict({"at": now_iso(), "result": end, "note": note},
                           **{k: v for k, v in extra.items() if k in ("needs_password", "package")})
    if ac:
        row["after_check"] = ac
        extra["after_check"] = ac
    machines_fix.mark(row)                              # ... with its Fix it
    ok = end in ("updated", "removed")
    em.emit(MA.STEP, "ok" if ok else "fail", 100, msg, None)
    EA.patch_state(row)
    text = msg if msg.endswith(".") else msg + "."
    em.done("ok" if ok else "fail", reboot_required=False, kmod_verified=None,
            summary=text[0].upper() + text[1:], cause=None if ok else msg,
            other={"id": it["id"], "result": end, "item": row, "removed": r["removed"], "left": list(kept), "not_removed": kept, **extra})
    return 0 if ok else 1


def run_clean_up(em, it: dict, m: dict, latest: dict, ssh: str) -> int:
    """Update on a row that holds nothing but leftovers."""
    import machines_apply as MA
    names, label = list(latest), m["label"]
    n = M.plural(len(names), "leftover")
    em.emit(MA.STEP, "start", 0, f"Removing {n} from {label}…",
            "\n".join(f"{label} $ {shown('formula', x)}" for x in names))
    em.emit(MA.STEP, "progress", 2, f"Noting what runs on {label} now, to compare afterwards…", None)
    before = MA.brew_before(ssh, m)
    r = clean_up(em, ssh, m, latest, before["services"])
    gone = r["removed"]
    count = n if len(gone) == len(names) else f"{len(gone)} of {n}"
    return finish(em, it, m, ssh, r, before, what=f"Removed {count} from {label}: {', '.join(gone)}",
                  closed=f"{M.plural(len(gone), 'leftover')} removed", result="updated", own_steps=True)


# --------------------------------------------------------------------------- Remove (one disabled package)
def plan_remove(it: dict, package) -> tuple[str, str, dict]:
    """(kind, name, member) of the package Remove may take away, or Refused. `package` = "cask:rar"."""
    import machines_apply as MA
    label, name = it.get("machine_label") or "that machine", it.get("name") or it.get("id")
    if it.get("source") != "machine" or MA.thing_of(it) != "brew":
        raise Refused(f"{name}: only Homebrew packages can be removed from another machine.")
    if it.get("status") != "ok" or it.get("as_of"):
        raise Refused(f"{name} on {label} is not a current list. Check again first.")
    kind, _, pkg = str(package or "").partition(":")
    if kind not in ("cask", "formula") or not MA.NAME_RE.match(pkg):
        raise Refused(f"{name} on {label}: Remove needs the package it is for.")
    p = next((p for p in it.get("members") or [] if isinstance(p, dict) and key_of(p) == package), None)
    if p is None:
        raise Refused(f"{pkg} is not in the list of {label} (any more). Check again first.")
    import machines_keep
    if machines_keep.is_kept(it.get("machine"), p):         # 2026-12-27 s
        raise Refused(machines_keep.UNREADABLE + "." if machines_keep.load() is None else
                      f"{pkg}: you chose to keep it on {label}, so Rivet does not remove it.")
    if not removable(p):
        raise Refused(f"{pkg}: Rivet only removes a package of yours that Homebrew no longer offers.")
    return kind, pkg, p


def run(em, it: dict, state: dict | None, package, *, confirmed: bool = False) -> int:
    """rivet-apply --other-remove machine:<id>:brew --package cask:<name> --confirmed"""
    import machines_apply as MA
    kind, name, _p = plan_remove(it, package)
    m = MA.machine_for(it)
    if m["kind"] != "mac":
        raise Refused(f"{name}: {m['label']} is a {m['kind']} machine in machines.json. Check again first.")
    if m.get("hold_when_unwell") is True and MA.unwell(state):
        raise Refused(MA.held_sentence(m["label"]) + ".")
    if not confirmed:
        raise Refused(f"{name} is removed from {m['label']} only after you confirm it.")
    ssh = os.environ.get("RIVET_SSH_BIN") or shutil.which("ssh")
    if not ssh:
        raise Refused("ssh is not installed on this PC.")
    stopped = MA.password_stop(em, it, m, ssh, package=package)
    if stopped is not None:
        return stopped
    label = m["label"]
    em.emit(MA.STEP, "start", 0, f"Removing {name} from {label}…", f"{label} $ {shown(kind, name)}")
    em.emit(MA.STEP, "progress", 2, f"Noting what runs on {label} now, to compare afterwards…", None)
    before = MA.brew_before(ssh, m)
    r = remove_all(em, ssh, m, kind, [name], before["services"],
                   lambda i: None if i["disabled"] else "Homebrew offers it again, so it can be updated")
    return finish(em, it, m, ssh, r, before, what=f"Removed {name} from {label}", closed=f"{name} removed",
                  result="removed", package=package)
