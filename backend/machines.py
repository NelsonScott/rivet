"""Other machines: what is stale on the other boxes you own, read over ssh.

Added 2026-12-27; see CONTRACT.md "Other machines". A source of Other software
(`elsewhere.REGISTRY` id `machine`): every machine in `~/.config/rivet/machines.json` is
asked ONE fixed, read-only script in ONE ssh session, and the answer becomes a few rows
in the usual row shape plus one entry in `elsewhere.machines`.

    {"machines": [{"host": "laptop", "label": "MacBook", "kind": "mac"},
                  {"host": "pi@raspberrypi.local", "label": "Pi", "kind": "debian"}]}

    kind mac      Tailscale.app against Tailscale's stable feed, `softwareupdate -l`,
                  `brew outdated` (one row for all of Homebrew)
    kind debian   `apt list --upgradable` (one row), a pending restart, and whether
                  unattended-upgrades is doing its job

Rules of this file:
- Reading never changes what is installed on the other machine: no root, no `apt update`,
  no install. The ONE thing it refreshes there is Homebrew's own package list (`brew update`, a
  cache), and only when that list is older than BREW_REFRESH_S (about once a day; ten minutes
  when someone asked for the check from the app, `rivet-collect --fresh`): without it the
  list only moves when somebody runs brew by hand, and the row goes quietly stale (the owner's
  call, 2026-12-27). The scripts below are constants; nothing a machine says is ever put on a
  command line.
- Key-based ssh only (BatchMode): a machine that would ask for a password is a failed row.
- A machine that does not answer (asleep, lid closed, off the network) is not a failure:
  one grey "unreachable" row, and its rows from the last time it answered stay, marked
  with that time (`as_of`), for a week.
- Every row carries `risk` (green | yellow | red) and `reason`, decided here, in code.
- Changing another machine is a separate file (machines_apply.py, 2026-12-27 b) and OFF unless
  the machine's entry says `"apply": true`; this file only notes the switch and asks that file
  which rows may get an Update button.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import shlex
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from common import CONFIG_DIR, now_iso

CONFIG_PATH = CONFIG_DIR / "machines.json"
KINDS = ("mac", "debian")
MAX_MACHINES = 12
HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(@[A-Za-z0-9][A-Za-z0-9._-]*)?$")
BUSY_RE = re.compile(r"^(~/|/)[^\x00-\x1f\x7f]{1,300}\Z")          # an absolute path, or one in the home folder
CONNECT_S = 5                       # ssh ConnectTimeout
DEADLINE_S = {"mac": 40.0, "debian": 20.0}       # softwareupdate asks Apple: slow some days
TIMEOUT_S = max(DEADLINE_S.values()) + 5         # the source's deadline in elsewhere.REGISTRY
CARRY_S = 7 * 86400                 # an unreachable machine keeps its last rows this long
MEMBERS_MAX = 400
BREW_REFRESH_S = 20 * 3600          # Homebrew's own list is refreshed when older than this ...
BREW_REFRESH_FRESH_S = 600          # ... or than this on a check someone asked for (--fresh)
TAILSCALE_FEED = "https://pkgs.tailscale.com/stable/?mode=json"
MARK = "@@RIVET "

# One session, fixed text, no single quotes (it travels as one quoted argument), fast things
# first: when the deadline cuts it short, the sections already printed still count.
MAC_SCRIPT = r"""
export LC_ALL=C HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_ANALYTICS=1 HOMEBREW_NO_ENV_HINTS=1
s() { printf "@@RIVET %s\n" "$1"; }
s os
sw_vers -productVersion 2>/dev/null; sw_vers -buildVersion 2>/dev/null; uname -m; date +%s
s auto
for k in AutomaticDownload AutomaticallyInstallMacOSUpdates CriticalUpdateInstall; do
  printf "%s=" $k; defaults read /Library/Preferences/com.apple.SoftwareUpdate $k 2>/dev/null || echo
done
s power
pmset -g batt 2>/dev/null | head -n 1; sysctl -n kern.boottime 2>/dev/null; stat -f %Su /dev/console 2>/dev/null
s tailscale
T=/Applications/Tailscale.app/Contents
if [ -x "$T/MacOS/Tailscale" ]; then
  "$T/MacOS/Tailscale" version 2>/dev/null | head -n 1
  if [ -e "$T/_MASReceipt" ]; then echo mas; else echo standalone; fi
  printf "auto="; defaults read io.tailscale.ipn.macsys SUAutomaticallyUpdate 2>/dev/null || echo
fi
s brew
B=$(command -v brew 2>/dev/null)
for p in /opt/homebrew/bin/brew /usr/local/bin/brew; do
  if [ -z "$B" ] && [ -x "$p" ]; then B=$p; fi
done
if [ -n "$B" ]; then
  echo "bin $B"
  C=$("$B" --cache); R=$("$B" --repository)
  L=$(stat -f %m "$C"/api/* "$R/.git/FETCH_HEAD" 2>/dev/null | sort -n | tail -n 1)
  A=$(expr "$(date +%s)" - "${L:-0}")
  if [ "$A" -gt @BREW_REFRESH_S@ ]; then
    "$B" update >/dev/null 2>&1
    echo "refreshed $?"
  fi
  echo "stamp $(stat -f %m "$C"/api/* "$R/.git/FETCH_HEAD" 2>/dev/null | sort -n | tail -n 1)"
  s brew-leaves
  "$B" leaves 2>/dev/null
  s brew-outdated
  "$B" outdated --json=v2 2>/dev/null
  s brew-unused
  "$B" leaves -p 2>/dev/null
  s brew-info
  ( "$B" outdated --formula -q 2>/dev/null; "$B" leaves -p 2>/dev/null ) | sort -u | xargs "$B" info --json=v2 --formula -- 2>/dev/null
  s brew-info-casks
  "$B" outdated --cask -q 2>/dev/null | xargs "$B" info --json=v2 --cask -- 2>/dev/null
fi
s softwareupdate
softwareupdate -l 2>&1
s end
"""

DEBIAN_SCRIPT = r"""
export LC_ALL=C
s() { printf "@@RIVET %s\n" "$1"; }
s os
( . /etc/os-release 2>/dev/null; echo "$PRETTY_NAME" ); uname -r; date +%s
tr -d "\000" < /proc/device-tree/model 2>/dev/null; echo
s apt
if command -v apt-get >/dev/null 2>&1; then apt list --upgradable 2>/dev/null; else echo noapt; fi
s stamps
for f in update-stamp upgrade-stamp unattended-upgrades-stamp; do
  echo "$f $(stat -c %Y /var/lib/apt/periodic/$f 2>/dev/null)"
done
s reboot
if [ -e /var/run/reboot-required ]; then echo required; cat /var/run/reboot-required.pkgs 2>/dev/null; fi
s kernels
ls /lib/modules 2>/dev/null
s uu-config
apt-config dump 2>/dev/null | grep -E "^(APT::Periodic::(Unattended-Upgrade|Update-Package-Lists)|Unattended-Upgrade::(Origins-Pattern::|Allowed-Origins::|Automatic-Reboot|Automatic-Reboot-Time)) "
s uu-timer
systemctl is-enabled apt-daily-upgrade.timer 2>/dev/null
s uu-log
grep -E " (INFO|WARNING|ERROR) " /var/log/unattended-upgrades/unattended-upgrades.log 2>/dev/null | tail -n 60
s dpkg
dpkg --audit 2>/dev/null | head -n 20
s end
"""
SCRIPTS = {"mac": MAC_SCRIPT, "debian": DEBIAN_SCRIPT}


def script_for(kind: str, env=None) -> str:
    """The read script of a kind, with its one number filled in (never anything a machine said)."""
    fresh = (os.environ if env is None else env).get("RIVET_FRESH") == "1"
    return SCRIPTS[kind].replace("@BREW_REFRESH_S@", str(BREW_REFRESH_FRESH_S if fresh else BREW_REFRESH_S))


# --------------------------------------------------------------------------- config
def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")[:40] or "machine"


def config_path(env=None) -> Path:
    p = (os.environ if env is None else env).get("RIVET_MACHINES_FILE")
    return Path(p) if p else CONFIG_PATH


def load_config(path: Path) -> tuple[list[dict], str | None]:
    """-> (machines, error). No file = ([], None): the source is absent and shows nothing.
    An entry Rivet cannot use is dropped and named in the error; the others still run."""
    try:
        raw = json.loads(Path(path).read_text())
    except FileNotFoundError:
        return [], None
    except (OSError, ValueError) as exc:
        return [], f"{path.name} could not be read ({type(exc).__name__}: {exc})"[:200]
    entries = raw.get("machines") if isinstance(raw, dict) else raw
    if not isinstance(entries, list):
        return [], f"{path.name} must hold a list of machines"
    out, bad, seen = [], [], set()
    for e in entries[:MAX_MACHINES]:
        host = str((e or {}).get("host") or "").strip() if isinstance(e, dict) else ""
        kind = str((e or {}).get("kind") or "").strip().lower() if isinstance(e, dict) else ""
        if not HOST_RE.match(host) or len(host) > 253:
            bad.append(f"{host or '?'}: host must be an ssh alias or user@host")
            continue
        if kind not in KINDS:
            bad.append(f"{host}: kind must be one of {', '.join(KINDS)}")
            continue
        mid = slug(e.get("id") or host)
        if mid in seen:
            bad.append(f"{host}: listed twice")
            continue
        seen.add(mid)
        out.append({"id": mid, "host": host, "kind": kind,
                    "label": str(e.get("label") or host).strip()[:40] or host,
                    # the switches are the JSON boolean true and nothing else ("yes", 1 = off)
                    "apply": e.get("apply") is True,
                    "hold_when_unwell": e.get("hold_when_unwell") is True,
                    # 2026-12-27 s: the stored yes; None = never answered (only the JSON booleans are an answer)
                    "routine": e["routine"] if isinstance(e.get("routine"), bool) else None,
                    # a file that says "not now" on that machine; False = named in a way Rivet cannot check
                    "busy_file": None if e.get("busy_file") is None else
                    e["busy_file"] if isinstance(e["busy_file"], str) and BUSY_RE.match(e["busy_file"]) else False})
    return out, ("; ".join(bad)[:300] if bad else None)


# --------------------------------------------------------------------------- small helpers
def when(ts, now: float | None = None) -> str:
    """An epoch (or ISO time) as people say it: "today 06:55", "yesterday 06:55", "Dec 24"."""
    if isinstance(ts, str):
        try:
            ts = _dt.datetime.fromisoformat(ts).timestamp()
        except ValueError:
            return ts
    d = _dt.datetime.fromtimestamp(float(ts))
    today = _dt.datetime.fromtimestamp(now if now is not None else time.time()).date()
    days = (today - d.date()).days
    if days == 0:
        return f"today {d:%H:%M}"
    if days == 1:
        return f"yesterday {d:%H:%M}"
    return f"{d:%b} {d.day}" + (f" {d.year}" if d.year != today.year else "")


def days_ago(n: float) -> str:
    n = int(n)
    return "today" if n <= 0 else "1 day ago" if n == 1 else f"{n} days ago"


def plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def names(items: list, n: int = 3) -> str:
    items = list(items)
    if len(items) <= n:
        return ", ".join(items)
    return ", ".join(items[:n]) + f" and {len(items) - n} more"


def mark_stuck(m: dict, thing: str, members: list, now: float) -> tuple[list, list]:
    """2026-12-27 e: tag the members Rivet already failed to update at this very version
    (machines_left) with `stuck: "<why>"` -> (the ones still worth offering, the stuck ones)."""
    import machines_left
    stuck = machines_left.current(m["id"], thing, {p["name"]: p["latest"] for p in members}, now)
    for p in members:
        if stuck.get(p["name"]) in machines_left.PASSWORDS and m.get("apply") is True:
            p["password"] = True            # 2026-12-27 h: Rivet asks for the password and does it
        elif p["name"] in stuck:
            p["stuck"] = stuck[p["name"]]
    return [p for p in members if not p.get("stuck")], [p for p in members if p.get("stuck")]


def password_note(m: dict, live: list) -> str:
    """" session-manager-plugin needs the password of MacBook; Rivet asks for it." (2026-12-27 h)"""
    ask = [p["name"] for p in live if p.get("password")]
    if not ask:
        return ""
    return f" {names(ask)} {'needs' if len(ask) == 1 else 'need'} the password of {m['label']}; Rivet asks for it."


def stuck_list(held: list, n: int = 6) -> str:
    """"rar, session-manager-plugin (its installer asks for the Mac's password)": the reason in
    brackets, except when the tool gave none."""
    return names([p["name"] + ("" if "gave no reason" in p["stuck"] else f" ({p['stuck']})") for p in held], n)


def split_sections(text: str) -> dict:
    """The script's output -> {section: [lines]}. `end` present = it ran to the end."""
    out: dict = {}
    cur = None
    for line in (text or "").splitlines():
        if line.startswith(MARK):
            cur = line[len(MARK):].strip()
            out[cur] = []
        elif cur is not None:
            out[cur].append(line.rstrip("\r"))
    return out


def _int(v) -> int | None:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def mrow(E, m: dict, thing: str, name: str, installed, latest, *, risk: str, reason: str,
         **facts) -> dict:
    """A machine row: the usual Other-software row + machine, risk and reason."""
    facts.setdefault("used_by", f"On {m['label']}")
    return E.row("machine", name, installed, latest, key=f"{m['id']}:{thing}", machine=m["id"],
                 machine_label=m["label"], host=m["host"], risk=risk, reason=reason, **facts)


def member(E, name, installed, latest, **facts) -> dict:
    return {"name": name, "installed": installed, "latest": latest,
            "severity": E.severity(installed, latest), **facts}


# --------------------------------------------------------------------------- ssh
SSH_OPTS = ["-T", "-o", "BatchMode=yes", "-o", f"ConnectTimeout={CONNECT_S}",
            "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=2",
            "-o", "ClearAllForwardings=yes", "-o", "PermitLocalCommand=no"]
UNREACHABLE_RE = re.compile(
    r"timed out|no route to host|network is unreachable|could not resolve hostname|"
    r"name or service not known|connection refused|host is down|connection closed by|"
    r"connection reset|broken pipe|temporary failure in name resolution", re.I)


def ssh_bin(ctx) -> str | None:
    return ctx.env.get("RIVET_SSH_BIN") or ctx.which("ssh")


NO_LOGIN = "Cannot log in."             # the cure follows at once: the row shows one line, cut off at its end


def ssh_argv(ssh: str, host: str, script: str) -> list[str]:
    return [ssh, *SSH_OPTS, "--", host, "sh -c " + shlex.quote(script)]


def ssh_said(err: str) -> str:
    """ssh's own last line, shown in the open row."""
    last = next((line.strip() for line in reversed((err or "").splitlines()) if line.strip()), "")
    return re.sub(r"^ssh: ", "", last)[:160]


def classify(rc: int, err: str, sections: dict, host: str, deadline: float) -> tuple[str, str | None]:
    """-> (status, reason): ok | unreachable | failed."""
    if "os" in sections and sections["os"]:
        return "ok", None                   # it answered; a cut-off tail is handled per section
    last = ssh_said(err)
    if rc == 124:
        return "unreachable", f"no answer in {deadline:.0f} s"
    if re.search(r"host key verification failed|remote host identification has changed", err or "", re.I):
        return "failed", (f"ssh does not know (or no longer trusts) this machine's host key. "
                          f"Run `ssh {host}` once in a terminal and accept it.")
    if re.search(r"permission denied", err or "", re.I):
        return "failed", f"{NO_LOGIN} Run ssh-copy-id {host} once in a terminal on this PC."
    if UNREACHABLE_RE.search(err or ""):
        return "unreachable", last
    if rc == 127 and not err:
        return "failed", "ssh is not installed on this PC."
    return "failed", (last or f"ssh ended with exit code {rc} and said nothing")


def via_tailscale(ctx, ssh: str, host: str) -> bool:
    """Does ssh reach this host over Tailscale (a carrier-grade NAT address, which is what a
    tailnet hands out, or a ts.net name)?
    `ssh -G` only reads the local config; nothing is connected."""
    try:
        cp = ctx.run([ssh, "-G", "--", host], timeout=5)
    except Exception:  # noqa: BLE001
        return False
    m = re.search(r"^hostname (\S+)$", cp.stdout or "", re.M)
    name = (m.group(1) if m else host.split("@")[-1]).lower()
    if name.endswith(".ts.net"):
        return True
    q = name.split(".")
    return len(q) == 4 and all(p.isdigit() for p in q) and q[0] == "100" and 64 <= int(q[1]) <= 127


# --------------------------------------------------------------------------- mac
SU_LABEL = re.compile(r"^\* Label: (.+)$")
SU_FIELD = re.compile(r"(Title|Version|Size|Recommended|Action): ([^,]*),")


def parse_softwareupdate(lines: list) -> list[dict] | None:
    """`softwareupdate -l` -> [{label, title, version, restart, kib}]; None = it never got to
    an answer (cut off, or an error instead of a list)."""
    text = "\n".join(lines)
    out, cur = [], None
    for line in lines:
        m = SU_LABEL.match(line.strip())
        if m:
            cur = {"label": m.group(1).strip(), "title": m.group(1).strip(), "version": None,
                   "restart": False, "kib": None}
            out.append(cur)
            continue
        if cur is not None and "Title:" in line:
            f = dict(SU_FIELD.findall(line.strip() + ","))
            cur["title"] = (f.get("Title") or cur["title"]).strip()
            cur["version"] = (f.get("Version") or "").strip() or None
            cur["restart"] = (f.get("Action") or "").strip().lower() == "restart"
            cur["kib"] = _int((f.get("Size") or "").replace("KiB", "").replace("K", ""))
            cur = None
    if out or re.search(r"No new software available", text):
        return out
    return None


def mac_auto(lines: list) -> dict:
    d = dict(line.split("=", 1) for line in lines if "=" in line)
    return {"download": d.get("AutomaticDownload", "").strip() == "1",
            "install": d.get("AutomaticallyInstallMacOSUpdates", "").strip() == "1"}


def rows_mac(E, ctx, m: dict, sec: dict, *, tailnet: bool, now: float) -> tuple[list, dict]:
    import machines_macos
    import machines_tailscale
    os_l = sec.get("os") or []
    osver = os_l[0].strip() if os_l else None
    remote_now = _int(os_l[3]) if len(os_l) > 3 else None
    auto = mac_auto(sec.get("auto") or [])
    rows: list = []
    info = {"os": f"macOS {osver}" if osver else "macOS",
            "self_updating": {"enabled": auto["install"], "what": "macOS"},
            "note": ("macOS installs its own updates overnight" if auto["install"]
                     else "macOS waits for you to install its updates")}

    # --- Tailscale (the standalone app; the App Store build is the App Store's to update: no row).
    # The Mac app has no update command; whether it gets a row at all, and what the row says, is
    # machines_tailscale (2026-12-27 f): no row while the app updates itself ("auto=1").
    ts = [x.strip() for x in (sec.get("tailscale") or []) if x.strip()]
    ts_auto = next((x[5:].strip() for x in ts[2:] if x.startswith("auto=")), "") == "1"
    if len(ts) >= 2 and ts[1] == "standalone" and E.vtuple(ts[0]):
        cur = ts[0]
        try:
            feed = ctx.http_json(TAILSCALE_FEED, timeout=ctx.left(8))
            latest = str(feed.get("MacZipsVersion") or feed.get("Version") or "")
            if not E.vtuple(latest):
                raise ValueError("no version in the feed")
        except Exception as exc:  # noqa: BLE001
            rows.append(mrow(E, m, "tailscale", "Tailscale", cur, None, status="failed", risk="yellow",
                             reason="", what="Mesh VPN client.",
                             hint=f"Could not read Tailscale's release feed ({E._why(exc)}). "
                                  f"Not known to be current."))
        else:
            r = (machines_tailscale.row(E, m, cur, latest, auto=ts_auto, tailnet=tailnet, now=now)
                 if E.is_newer(cur, latest) else machines_tailscale.forget(m["id"]))
            if r:
                rows.append(r)

    # --- Homebrew: ONE row, the packages are its members
    brew = dict(line.split(" ", 1) for line in (sec.get("brew") or []) if " " in line)
    if brew.get("bin"):
        rows.extend(rows_brew(E, m, brew, sec, remote_now or now))

    # --- macOS and Apple's other updates
    if "softwareupdate" in sec:
        ups = parse_softwareupdate(sec["softwareupdate"])
        if ups is None:
            said = next((x.strip() for x in sec["softwareupdate"] if x.strip()
                         and not re.match(r"Software Update Tool|Finding available", x.strip())), "")
            rows.append(mrow(E, m, "softwareupdate", "macOS updates", osver, None, status="cant_check",
                             risk="yellow", reason="", what="Apple's Software Update.",
                             hint=("softwareupdate did not finish in time. Not known to be current."
                                   if "end" not in sec else
                                   f"softwareupdate gave no list ({said[:120] or 'no output'}).")))
        for u in ups or []:
            r = row_softwareupdate(E, m, u, osver, auto)
            r["apple"].update(auto=auto["install"], battery=machines_macos.power(sec)["battery"])
            if any(x["id"] == r["id"] for x in rows):       # two versions on offer: one row each (2026-12-27 k)
                r["id"] += "-" + slug(u["version"] or u["label"])
            rows.append(r)
    elif "end" not in sec:
        rows.append(mrow(E, m, "softwareupdate", "macOS updates", osver, None, status="cant_check",
                         risk="yellow", reason="", what="Apple's Software Update.",
                         hint="The check was cut short before it asked Apple. Not known to be current."))
    return rows, info


def row_softwareupdate(E, m: dict, u: dict, osver: str | None, auto: dict) -> dict:
    title, ver = u["title"], u["version"]
    name = title[: -len(ver)].strip() if ver and title.endswith(ver) else title
    is_os = name.lower().startswith("macos")
    security = bool(re.search(r"security", title, re.I))
    if security:
        risk = "red"
        why = "A security fix from Apple." + (" It restarts the Mac." if u["restart"] else "")
    elif u["restart"]:
        risk, why = "yellow", "Installing it restarts the Mac."
    else:
        risk, why = "green", "No restart."
    head = why                          # 2026-12-27 k: what machines_apple says it with when Rivet may install it
    if is_os and auto["install"]:
        why += " macOS is set to install it by itself overnight; or do it at the Mac."
    else:
        why += " It asks for the Mac's password, so it is done at the Mac (System Settings, Software Update)."
    return mrow(E, m, "su-" + slug(name), name, osver if is_os else None, ver or title, risk=risk,
                reason=why, sev=(E.severity(osver, ver) if is_os else "unknown"),
                badge="security" if security else "restart" if u["restart"] else None,
                what=("The operating system." if is_os else "From Apple's Software Update."),
                manual=f"Needs you at {m['label']}", restart=u["restart"],
                apple={"label": u["label"], "title": title, "restart": u["restart"], "os": is_os, "why": head},
                size_bytes=(u["kib"] or 0) * 1024 or None)


def brew_behind(sec: dict) -> dict:
    """{package: its newest version} from `brew outdated`, whatever the row makes of it (2026-12-27 g)."""
    raw = "\n".join(sec.get("brew-outdated") or []).strip()
    try:
        doc = json.loads(raw[raw.index("{"):]) if raw else {}
    except ValueError:
        return {}
    return {str(p.get("name")): p.get("current_version") for k in ("formulae", "casks") for p in doc.get(k) or []
            if isinstance(p, dict) and not p.get("pinned")}


def rows_brew(E, m: dict, brew: dict, sec: dict, now: float) -> list:
    raw = "\n".join(sec.get("brew-outdated") or []).strip()
    what = "The Homebrew package manager: command-line tools and apps installed with brew."
    if "brew-outdated" not in sec:
        return [mrow(E, m, "brew", "Homebrew", None, None, status="cant_check", risk="yellow", reason="",
                     what=what, hint="The check was cut short before Homebrew answered.")]
    try:
        doc = json.loads(raw[raw.index("{"):]) if raw else {}
    except ValueError:
        return [mrow(E, m, "brew", "Homebrew", None, None, status="failed", risk="yellow", reason="",
                     what=what, hint="`brew outdated` did not return a list Rivet can read.")]
    leaves = {x.strip() for x in (sec.get("brew-leaves") or []) if x.strip()}
    members = []
    for kind in ("formulae", "casks"):
        for p in doc.get(kind) or []:
            if not isinstance(p, dict) or p.get("pinned"):
                continue
            inst = (p.get("installed_versions") or [None])[-1]
            cask = kind == "casks"
            members.append(member(E, str(p.get("name")), inst, p.get("current_version"), cask=cask,
                                  leaf=cask or str(p.get("name")) in leaves
                                  or str(p.get("name")).split("/")[-1] in leaves))
    # 2026-12-27 g (machines_remove): `dead` = Homebrew no longer offers it, `gone` = leftovers Update
    # removes. Neither is work to do, so neither is in the count, the colour or "needs you".
    import machines_left
    import machines_remove as MR
    MR.mark(E, members, sec)
    import machines_keep
    machines_keep.mark(m["id"], members)    # 2026-12-27 s: "Keep it": never asked about again, not counted
    dead = [p for p in members if p.get("disabled") and not p.get("leftover") and not p.get("kept")]
    gone, _kept = mark_stuck(m, MR.LEFT, [p for p in members if p.get("leftover") and not p.get("kept")], now)
    gone.sort(key=lambda p: p["name"])
    act = m.get("apply") is True
    offers = act and (gone or any(MR.removable(p) for p in dead))
    everything, members = members, [p for p in members if not p.get("disabled") and not p.get("leftover")]
    if not members and not offers:
        if act and any(p.get("kept") for p in everything):      # only to be named as left alone
            return [machines_keep.close(mrow(E, m, "brew", "Homebrew", None, None, risk="green", reason="", what=what,
                                             members=[p for p in everything if p.get("kept")]))]
        return []                           # nothing here anybody could do something about
    rank = {"major": 0, "minor": 1, "patch": 2, "unknown": 3}
    # 2026-12-27 e: what Rivet could not update at this version is listed last, never offered and
    # never counted towards the colour
    live, held = mark_stuck(m, "brew", members, now)
    members.sort(key=lambda p: (bool(p.get("stuck")), not p["leaf"], rank[p["severity"]], p["name"]))
    held = [p for p in members if p.get("stuck")]         # in the order the list shows them
    n = len(members)
    casks = sum(1 for p in live if p["cask"])
    mine = sum(1 for p in live if p["leaf"] and not p["cask"])
    deps = len(live) - casks - mine
    majors = [p for p in live if p["leaf"] and p["severity"] == "major"]
    parts = [f"{mine} you installed" if mine else "", plural(deps, "dependency", "dependencies") if deps else "",
             plural(casks, "app") if casks else ""]
    why = f"{len(live)} behind: " + ", ".join(x for x in parts if x) + "."
    here = [p for p in held if machines_left.at_machine(p["stuck"], "brew")]        # g: being there helps
    rest = [p for p in held if p not in here]
    if live:
        if here:
            why += f" {len(here)} more {'needs' if len(here) == 1 else 'need'} you at {m['label']}: {stuck_list(here)}."
        if rest:
            why += f" {len(rest)} more could not be updated: {stuck_list(rest)}."
    elif held:
        why = f"{plural(n, 'package')} Rivet could not update from here: {stuck_list(held)}."
    why += password_note(m, live)
    risk = "green"
    if majors:
        risk = "yellow"
        why = (f"{plural(len(majors), 'major jump')} among the ones you installed "
               f"({names([p['name'] + ' ' + str(p['installed']).split('.')[0] + ' → ' + str(p['latest']).split('.')[0] for p in majors], 2)}). "
               + why)
    more = ([MR.leftovers_words(gone) + (f" Update removes {'it' if len(gone) == 1 else 'them'}." if live and act else "")]
            if gone else []) + ([MR.disabled_words(dead)] if dead else [])
    why = " ".join(([why] if n else []) + more)
    stamp = _int(brew.get("stamp"))
    age = (now - stamp) / 86400 if stamp else None
    refreshed = brew.get("refreshed")           # brew update's exit code, when this check ran it
    if age is not None and age >= 14:
        risk = "yellow"
        why = f"Homebrew last refreshed its own list {days_ago(age)}, so more may be behind. " + why
    elif age is not None and age >= 2:
        why += f" Homebrew's list is from {days_ago(age)}."
    worst = min((p["severity"] for p in live if p["leaf"]), key=lambda s: rank[s], default="unknown")
    # only a count: the reason says which of them are left over, stuck or no longer offered
    summary = plural(n, "package") if n else f"{len(gone)} to clean up" if gone else f"{len(dead)} no longer offered"
    shown = {id(p): i for i, p in enumerate([p for p in members if not p.get("stuck")] + gone + held + dead)}
    everything = sorted(everything, key=lambda p: (shown.get(id(p), len(shown)), p["name"]))
    return [mrow(E, m, "brew", "Homebrew", None, None, risk=risk, reason=why, sev=worst, what=what,
                 summary=summary, count=n, members=everything[:MEMBERS_MAX], stuck_count=len(held),
                 manual=(f"Needs you at {m['label']}" if here else "Could not be updated")
                 if held and not live and not (act and gone)
                 and any(p["stuck"] != machines_left.DISABLED for p in held) else None,
                 badge=None if n else "cleanup" if gone else "retired",
                 command=f"ssh {m['host']} {brew['bin']} upgrade" if live else None,
                 list_refreshed=refreshed is not None,
                 list_at=(_dt.datetime.fromtimestamp(stamp).astimezone().replace(microsecond=0).isoformat()
                          if stamp else None))]


# --------------------------------------------------------------------------- debian
APT_LINE = re.compile(r"^(\S+?)/(\S+)\s+(\S+)\s+(\S+)(?:\s+\[upgradable from: ([^\]]+)\])?")
# packages that mean a restart, or that everything else stands on
CORE_RE = re.compile(r"^(linux-image|linux-headers|raspi-firmware|rpi-eeprom|raspberrypi-kernel|"
                     r"raspberrypi-bootloader|firmware-|libc6$|libc-bin$|systemd|openssl$|libssl|"
                     r"openssh-server$|grub|initramfs-tools|dbus)")
KERNEL_DIR = re.compile(r"^(\d+(?:\.\d+)+)(.*)$")
UU_TIME = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)")
STALE_RUN_DAYS = 3
STALE_LIST_DAYS = 3


def parse_apt(lines: list) -> list[dict]:
    out = []
    for line in lines:
        m = APT_LINE.match(line.strip())
        if not m or line.startswith("Listing"):
            continue
        name, suite, new, _arch, old = m.groups()
        out.append({"name": name, "suite": suite, "latest": new, "installed": old,
                    "security": "security" in suite.lower()})
    return out


def parse_uu_config(lines: list) -> dict:
    cfg = {"enabled": False, "origins": [], "reboot": False, "reboot_time": None}
    for line in lines:
        m = re.match(r'^(\S+)\s+"(.*)";\s*$', line.strip())
        if not m:
            continue
        key, val = m.groups()
        if key == "APT::Periodic::Unattended-Upgrade":
            cfg["enabled"] = val.strip() not in ("", "0")
        elif key in ("Unattended-Upgrade::Origins-Pattern::", "Unattended-Upgrade::Allowed-Origins::"):
            cfg["origins"].append(val)
        elif key == "Unattended-Upgrade::Automatic-Reboot":
            cfg["reboot"] = val.strip().lower() == "true"
        elif key == "Unattended-Upgrade::Automatic-Reboot-Time":
            cfg["reboot_time"] = val.strip() or None
    return cfg


def origin_labels(origins: list) -> list[str]:
    """Unattended-Upgrade origin patterns as short names: Debian, Debian security, Raspberry Pi."""
    out = []
    for o in origins:
        m = re.search(r"origin=([^,]+)", o) or re.match(r"^([^:,]+)", o)
        lab = (m.group(1).strip() if m else o).replace("${distro_id}", "the distribution")
        lab = re.sub(r"\s+Foundation$", "", lab)
        if "security" in o.lower():
            lab += " security"
        if lab and lab not in out:
            out.append(lab)
    return out


def parse_uu_log(lines: list) -> dict:
    """The last REAL run in the log (a --dry-run block is someone testing): when, and how it ended."""
    blocks, cur = [], None
    for line in lines:
        if "Starting unattended upgrades script" in line:
            cur = []
            blocks.append(cur)
        if cur is not None:
            cur.append(line)
        elif blocks == [] and UU_TIME.match(line):
            cur = [line]                      # the tail began in the middle of a run
            blocks.append(cur)
    real = [b for b in blocks if not any("--dry-run given" in x for x in b)]
    if not real:
        return {"at": None, "result": None, "line": None}
    b = real[-1]
    m = UU_TIME.match(b[-1]) or UU_TIME.match(b[0])
    at = None
    if m:
        try:
            at = _dt.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").timestamp()
        except ValueError:
            at = None
    err = next((x for x in b if " ERROR " in x), None)
    if err:
        return {"at": at, "result": "error", "line": err.split(" ERROR ", 1)[1].strip()[:200]}
    if any("All upgrades installed" in x for x in b):
        return {"at": at, "result": "installed", "line": "All upgrades installed"}
    if any("No packages found that can be upgraded unattended" in x for x in b):
        return {"at": at, "result": "nothing", "line": "Nothing to upgrade"}
    return {"at": at, "result": "unknown", "line": None}


def newer_kernel(running: str, dirs: list) -> str | None:
    """A /lib/modules entry of the running kernel's flavour with a higher version, if any."""
    m = KERNEL_DIR.match(running or "")
    if not m:
        return None
    ver, flavour = m.groups()
    cur = tuple(int(x) for x in ver.split("."))
    best = None
    for d in dirs:
        k = KERNEL_DIR.match(d.strip())
        if not k or k.group(2) != flavour:
            continue
        t = tuple(int(x) for x in k.group(1).split("."))
        if t > cur and (best is None or t > best[0]):
            best = (t, d.strip())
    return best[1] if best else None


def rows_debian(E, m: dict, sec: dict, *, now: float) -> tuple[list, dict]:
    os_l = sec.get("os") or []
    pretty = (os_l[0].strip() if os_l else "") or "Debian"
    pretty = re.sub(r"\s*\([^)]*\)$", "", pretty).replace("GNU/Linux ", "")
    running = os_l[1].strip() if len(os_l) > 1 else ""
    rnow = (_int(os_l[2]) if len(os_l) > 2 else None) or now
    model = (os_l[3].strip() if len(os_l) > 3 else "") or None
    label = m["label"]
    rows: list = []

    cfg = parse_uu_config(sec.get("uu-config") or [])
    timer = " ".join(sec.get("uu-timer") or []).strip()
    self_upd = cfg["enabled"] and timer not in ("disabled", "masked")
    log = parse_uu_log(sec.get("uu-log") or [])
    stamps = dict((line.split(" ", 1) + [""])[:2] for line in (sec.get("stamps") or []))
    lists_at = _int(stamps.get("update-stamp"))
    run_at = _int(stamps.get("upgrade-stamp")) or (int(log["at"]) if log["at"] else None)
    origins = origin_labels(cfg["origins"])
    reboot_note = (f"restarts itself at {cfg['reboot_time'] or 'once'} when an update asks"
                   if cfg["reboot"] else "never restarts by itself")
    if self_upd:
        note = "Patches itself nightly" + (f" ({', '.join(origins)})" if origins else "")
        note += f", last run {when(run_at, now)}" if run_at else ", no run seen yet"
        note += "; " + reboot_note
    else:
        note = "Does not patch itself: updates wait until someone installs them"
    info = {"os": pretty, "model": model, "note": note,
            "self_updating": {"enabled": self_upd, "origins": origins, "reboot": cfg["reboot"],
                              "reboot_time": cfg["reboot_time"],
                              "last_run": (_dt.datetime.fromtimestamp(run_at).astimezone()
                                           .replace(microsecond=0).isoformat() if run_at else None),
                              "last_result": log["result"]}}

    apt_l = sec.get("apt")
    if apt_l is None:
        rows.append(mrow(E, m, "apt", "apt packages", None, None, status="cant_check", risk="yellow",
                         reason="", what="Debian packages.", hint="The check was cut short before apt answered."))
        return rows, info
    if any(x.strip() == "noapt" for x in apt_l):
        rows.append(mrow(E, m, "apt", "apt packages", None, None, status="failed", risk="yellow", reason="",
                         what="Debian packages.",
                         hint=f"{label} has no apt. Its kind in machines.json is debian; is that right?"))
        return rows, info

    # the nightly run itself: broken or silent is the red case, whatever is pending
    run_age = (rnow - run_at) / 86400 if run_at else None
    if self_upd and log["result"] == "error":
        rows.append(mrow(E, m, "self-update", "Nightly self-update", None, None, risk="red", sev="unknown",
                         summary="failed", what="unattended-upgrades: the job that patches this machine.",
                         reason=f"Its last run ({when(log['at'], now) if log['at'] else 'time unknown'}) "
                                f"ended with an error: {log['line']}"))
    elif self_upd and run_age is not None and run_age > STALE_RUN_DAYS:
        rows.append(mrow(E, m, "self-update", "Nightly self-update", None, None, risk="red", sev="unknown",
                         summary="not running", what="unattended-upgrades: the job that patches this machine.",
                         reason=f"It is switched on but last ran {days_ago(run_age)} ({when(run_at, now)})."))

    broken = [x.strip() for x in (sec.get("dpkg") or []) if x.strip()]
    if broken:
        rows.append(mrow(E, m, "dpkg", "dpkg", None, None, risk="red", sev="unknown", summary="needs repair",
                         what="The package database.",
                         reason=f"dpkg reports half-installed packages: {broken[0][:140]}",
                         command=f"ssh {m['host']} sudo dpkg --configure -a"))

    pkgs = parse_apt(apt_l)
    list_age = (rnow - lists_at) / 86400 if lists_at else None
    if pkgs:
        left = bool(self_upd and run_at and lists_at and run_at > lists_at)
        handled = self_upd and not left
        # 2026-12-27 e: what Rivet could not update at this version: not offered, not in the colour
        every = pkgs
        act, held = mark_stuck(m, "apt", every, now)
        pkgs = every if handled or not act else act        # what the colour and the reason are about
        sec_n = [p["name"] for p in pkgs if p["security"]]
        core = [p["name"] for p in pkgs if CORE_RE.match(p["name"])]
        n = plural(len(every), "package")
        if sec_n and (left or not self_upd):
            risk = "red"
            why = (f"{plural(len(sec_n), 'security update')} ({names(sec_n)}) "
                   + (f"waiting, and the nightly run ({when(run_at, now)}) did not take "
                      f"{'it' if len(sec_n) == 1 else 'them'}." if left
                      else f"waiting, and {label} does not patch itself."))
        elif left:
            risk = "yellow"
            why = (f"The nightly run ({when(run_at, now)}) left {'this one' if len(pkgs) == 1 else 'these'}: "
                   f"from a source it does not cover, or held back.")
        elif not self_upd:
            risk = "yellow" if core else "green"
            why = (f"Nothing installs these by itself on {label}."
                   + (f" Includes {names(core)}: expect a restart." if core else ""))
        else:
            risk = "yellow" if core else "green"
            why = (f"{label} installs {'it' if len(pkgs) == 1 else 'these'} itself at its next nightly run."
                   + (f" Includes {names(core)}; it {reboot_note}." if core else ""))
        only_stuck = bool(held) and not act and not handled
        if only_stuck:
            risk, why, sec_n = "green", f"{n} Rivet could not update from here: {stuck_list(held)}.", []
        elif held and not handled:
            why += f" {len(held)} more {'needs' if len(held) == 1 else 'need'} you at {label}: {stuck_list(held)}."
            n += f", {len(held)} of them {'needs' if len(held) == 1 else 'need'} you at {label}"
        why += "" if handled else password_note(m, act)
        members = sorted((dict(member(E, p["name"], p["installed"], p["latest"], security=p["security"],
                                      core=bool(CORE_RE.match(p["name"])), suite=p["suite"]),
                               **({"stuck": p["stuck"]} if p.get("stuck") else {}),
                               **({"password": True} if p.get("password") else {})) for p in every),
                         key=lambda p: (bool(p.get("stuck")), not p["security"], not p["core"], p["name"]))
        rows.append(mrow(E, m, "apt", "apt packages", None, None, risk=risk, reason=why, sev="unknown",
                         summary=n, count=len(every), members=members[:MEMBERS_MAX],
                         badge="security" if sec_n else None, self_handled=handled,
                         stuck_count=len(held),
                         manual=("Installs itself tonight" if handled else f"Needs you at {label}" if only_stuck else None),
                         what="Debian packages with a newer version in the configured sources.",
                         command=None if handled or only_stuck else f"ssh {m['host']} sudo apt-get upgrade"))
    elif list_age is not None and list_age > STALE_LIST_DAYS:
        rows.append(mrow(E, m, "apt", "apt packages", None, None, status="cant_check", risk="yellow",
                         reason="", what="Debian packages.",
                         hint=f"apt's package lists were last refreshed {days_ago(list_age)}, "
                              f"so nothing newer is known. Not known to be current."))

    # a restart that is waiting: the flag file, or a newer kernel than the one running
    flagged = any(x.strip() == "required" for x in (sec.get("reboot") or []))
    newer = newer_kernel(running, sec.get("kernels") or [])
    if flagged or newer:
        ver = lambda k: (KERNEL_DIR.match(k).group(1) if KERNEL_DIR.match(k or "") else k)  # noqa: E731
        why = (f"Kernel {ver(newer)} is installed; {ver(running)} is still running until a restart."
               if newer else "An installed update asked for a restart.")
        why += (f" {label} {reboot_note}." if self_upd and cfg["reboot"]
                else " Rivet never restarts another machine by itself.")
        rows.append(mrow(E, m, "restart", "Restart", ver(running) if newer else None, ver(newer) if newer else None,
                         risk="yellow", reason=why, sev="unknown", badge="restart",
                         summary=None if newer else "needed", what="A restart to load what is already installed.",
                         manual=(f"Restarts itself at {cfg['reboot_time']}" if cfg["reboot_time"] else "Restarts itself")
                         if (self_upd and cfg["reboot"]) else f"Needs you: restart {label} yourself",
                         restart=True))
    return rows, info


# --------------------------------------------------------------------------- one machine
def carried(prev_rows: list, m: dict, now: float) -> list:
    """The rows this machine had the last time it answered, marked with that time."""
    import machines_apple
    import machines_tailscale
    out = []
    for it in prev_rows:
        if it.get("machine") != m["id"] or str(it.get("id", "")).endswith(":_host") \
                or it.get("status") not in ("ok", "updated", "kept"):
            continue
        as_of = it.get("as_of") or it.get("checked_at")
        try:
            age = now - _dt.datetime.fromisoformat(as_of).timestamp()
        except (TypeError, ValueError):
            continue
        if age > CARRY_S or it.get("status") == "updated":
            continue
        old = {k: v for k, v in it.items() if k not in ("can_update", "ask", "does", "button", "password")}   # no Update on old news
        if str(it.get("id", "")).endswith(":tailscale"):
            if machines_tailscale.outdated_news(it):
                continue                        # kept from before 2026-12-27 f: it updates itself
            # no button on old news, and a row from before 2026-12-27 c had a Copy command macOS never had
            old.update(command=None, manual=f"Needs you at {m['label']}")
        machines_apple.old_news(old, m)
        out.append(dict(old, as_of=as_of, machine_label=m["label"], host=m["host"]))
    return out


def check_one(E, ctx, ssh: str, m: dict, prev: dict | None, now: float | None = None) -> tuple[list, dict]:
    """One machine -> (rows, its entry in elsewhere.machines). Never raises."""
    import machines_macos
    now = time.time() if now is None else now
    t0 = time.monotonic()
    deadline = min(DEADLINE_S[m["kind"]], ctx.left(DEADLINE_S[m["kind"]]))
    before = next((x for x in (prev or {}).get("machines") or [] if x.get("id") == m["id"]), {})
    entry = {"id": m["id"], "label": m["label"], "kind": m["kind"], "host": m["host"],
             "status": "ok", "os": before.get("os"), "model": before.get("model"), "note": None,
             "error": None, "checked_at": now_iso(), "reached_at": before.get("reached_at"),
             "self_updating": before.get("self_updating"),
             "apply": m.get("apply") is True, "hold_when_unwell": m.get("hold_when_unwell") is True}
    import machines_routine                 # 2026-12-27 s: the stored yes, and what Rivet did there
    entry.update(machines_routine.facts(m, now))
    try:
        cp = ctx.run(ssh_argv(ssh, m["host"], script_for(m["kind"], ctx.env)), timeout=deadline)
        sec = split_sections(cp.stdout or "")
        status, why = classify(cp.returncode, cp.stderr or "", sec, m["host"], deadline)
        away = machines_macos.away(m, status, why, now)         # 2026-12-27 k: it restarts because Rivet asked it to
        status = "unreachable" if away else status
        if status == "ok":
            if m["kind"] == "mac":
                rows, info = rows_mac(E, ctx, m, sec, tailnet=via_tailscale(ctx, ssh, m["host"]), now=now)
            else:
                rows, info = rows_debian(E, m, sec, now=now)
            machines_macos.back(E, m, rows, info, sec, now)
            entry.update(info, reached_at=now_iso())
            if m.get("apply") is True:
                import machines_apply
                machines_apply.offer(rows, m)
            if "end" not in sec:
                entry["note"] = (entry.get("note") or "") + "; the check was cut short"
        elif status == "unreachable":
            rows = carried((prev or {}).get("items") or [], m, now)
            last = (f" Last reached {when(entry['reached_at'], now)}"
                    + (f"; showing what it had then." if rows else ".")) if entry["reached_at"] else ""
            entry.update(status="unreachable", error=why,
                         note=("Not reachable (asleep or off the network)"
                               + (f", last reached {when(entry['reached_at'], now)}" if entry["reached_at"] else "")))
            rows.insert(0, mrow(E, m, "_host", m["label"], None, None, status="cant_check", risk="yellow",
                                reason="", unreachable=True, what=None,
                                hint=f"{m['label']} did not answer over ssh ({why}): asleep, lid closed or "
                                     f"off the network.{last}"))
            if away:
                machines_macos.say_away(rows, entry, away)
        else:
            rows = [mrow(E, m, "_host", m["label"], None, None, status="failed", risk="yellow", reason="",
                         what=None, ssh_said=ssh_said(cp.stderr) or None,
                         hint=why if why.startswith(NO_LOGIN) else f"{m['label']} could not be checked: {why}")]
            entry.update(status="failed", error=why, note="Could not be checked")
    except Exception as exc:  # noqa: BLE001 - one machine never takes the others down
        why = f"{type(exc).__name__}: {exc}"[:200]
        rows = [mrow(E, m, "_host", m["label"], None, None, status="failed", risk="yellow", reason="",
                     what=None, hint=f"{m['label']} could not be checked: {why}")]
        entry.update(status="failed", error=why, note="Could not be checked")
    import machines_fix                     # 2026-12-27 i: what an update left off stays until a look says it is right
    rows = machines_fix.still_open(ctx, ssh, m, prev, rows, entry["status"] == "ok")
    import machines_words                   # 2026-12-27 r: one short sentence in `reason`, the rest in `detail`
    machines_words.finish(m, rows, entry)
    entry["rows"] = sum(1 for r in rows if r.get("status") == "ok")
    entry["duration_ms"] = int((time.monotonic() - t0) * 1000)
    return rows, entry


# --------------------------------------------------------------------------- the source
def collect(ctx, path: Path | None = None) -> dict:
    """The `machine` source of elsewhere.REGISTRY -> result(...) + `machines`."""
    import elsewhere as E
    machines, cfg_err = load_config(path or config_path(ctx.env))
    if not machines and not cfg_err:
        return E.result("absent")
    if not machines:
        return E.result("failed", error=f"Other machines: {cfg_err}")
    ssh = ssh_bin(ctx)
    if not ssh:
        return E.result("failed", checked=len(machines),
                        error="Other machines are configured but ssh is not installed on this PC.")
    prev = getattr(ctx, "prev", None)
    with ThreadPoolExecutor(max_workers=len(machines)) as ex:
        done = list(ex.map(lambda m: check_one(E, ctx, ssh, m, prev), machines))
    items = [r for rows, _ in done for r in rows]
    if cfg_err:
        items.append(E.row("machine", "machines.json", None, None, status="failed", key="_config",
                           hint=f"Skipped an entry of machines.json: {cfg_err}"))
    out = E.result(checked=len(machines), items=items)
    out["machines"] = [e for _, e in done]
    return out
