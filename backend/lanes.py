"""Which ticked row runs where (2026-12-30, CONTRACT.md "Side by side").

"Update now" is one run made of lanes. Lanes run side by side; inside a lane one thing at a time:

    pc            this PC: the system update (dnf, Flatpak, firmware) first, then its other rows
    m:<machine>   one per other machine
    ha            Home Assistant: everything it installs, then firmware, supervisor, core, HA OS
    local         the owner's own scripts (local_actions.py): starts when every other lane is over

One exception (2026-12-30 b): a system update that replaces something in SHAKES pulls the ground from
under the other lanes. On such a day machines and Home Assistant wait until it is over (`waits`).

Pure: no process, no file, no GTK. app/rivet_app.py loads it by path and does the running; the rules
of what may be ticked live here too, so there is one copy of them on this side of the bridge.
"""
from __future__ import annotations

PC, HA, LOCAL = "pc", "ha", "local"
SYSTEM = "_system"                  # the system update's place in the pc lane: never a row id

# What the Home Assistant lane runs at its end, in this order: each one takes something away for a
# while, and HA OS takes the whole VM down.
HA_LAST = {"firmware": 1, "supervisor": 2, "core": 3, "os": 4}

# Packages whose update disturbs what the other lanes stand on, and what they do, as the page says it
# ("they replace X, which ..."). A name, or a prefix ending in *.
SHAKES = (
    # its scriptlet restarts tailscaled, and the other machines are often reached over it
    ("tailscale", "restarts the connection other machines can be reached over"),
    # restarted after the transaction: every ssh and Home Assistant connection may drop
    ("NetworkManager*", "can restart the network"),
    ("wpa_supplicant", "keeps the Wi-Fi connected"),
    # reloads or restarts the packet filter, open connections with it
    ("firewalld*", "restarts the firewall"),
    ("nftables", "can reload the firewall"),
    ("iptables*", "can reload the firewall"),
    # systemd-resolved and systemd-networkd are restarted: names stop resolving for a moment
    ("systemd", "restarts system services such as the name lookup"),
    ("systemd-*", "restarts system services such as the name lookup"),
    # the ssh program and its libraries are what every machine row runs through
    ("openssh*", "is how Rivet reaches the other machines"),
    # every row starts a new rivet-apply: python3 must not be half replaced at that moment
    ("python3", "is what Rivet runs on"),
    ("python3-libs", "is what Rivet runs on"),
    # python3 and ssh load these when they start
    ("glibc*", "is used by every program Rivet starts"),
    ("openssl-libs", "secures the connections to them"),
    # how laptop.local and homeassistant.local are found
    ("avahi*", "finds machines by their .local name"),
    ("nss-mdns", "finds machines by their .local name"),
    # Rivet's own files, rivet-apply among them
    ("rivet-updater", "is Rivet itself"),
)


def shakes(names):
    """The first of these package names that is in SHAKES, with what it does: (name, words), or None."""
    for name in names:
        for pat, does in SHAKES:
            if name == pat or (pat.endswith("*") and name.startswith(pat[:-1])):
                return name, does
    return None


def package_names(items, groups=()):
    """The dnf packages a system update replaces: those of its item ids ("dnf:NAME"), then the ones that come
    along although nobody ticked them. Packages of one build go together (openssl brings openssl-libs), and in
    state.json they are the rows with the very same new version."""
    rows = {i.get("id"): i for g in groups or [] if isinstance(g, dict) for i in g.get("items") or [] if isinstance(i, dict)}
    ids = [i for i in map(str, items) if i.startswith("dnf:")]
    builds = {str(rows[i].get("to")) for i in ids if i in rows and rows[i].get("to")}
    along = [i for i, r in rows.items() if str(i).startswith("dnf:") and i not in ids and str(r.get("to")) in builds]
    return [str((rows.get(i) or {}).get("name") or i[4:]) for i in ids + along]


def is_machine(it) -> bool:
    return bool(it) and it.get("source") == "machine"


def is_local(it) -> bool:
    return bool(it) and it.get("source") != "machine" and it.get("status") == "ok" and it.get("action") == "local"


def is_core(it) -> bool:
    return bool(it) and it.get("source") == "ha" and it.get("kind") == "core"


def tickable(it) -> bool:
    if is_local(it):                 # 2026-12-29: firmware included, its script is the owner's own
        return True
    return bool(it) and (it.get("status") == "ok" and it.get("action") in ("update", "ha_install")
                         and it.get("button") != "Clean up")


def ha_last(it) -> int:
    return HA_LAST.get(it.get("kind"), 0) if it and it.get("source") == "ha" and it.get("action") == "ha_install" else 0


def lane_of(it, rid: str = "") -> str:
    """The lane of a row. A row that is gone (`it` None) is placed by its id, so its refusal is said there."""
    if is_local(it):
        return LOCAL
    rid = str((it or {}).get("id") or rid)
    source = (it or {}).get("source") or rid.partition(":")[0]
    if source == "ha":
        return HA
    if source == "machine":
        return "m:" + str((it or {}).get("machine") or (rid.split(":") + ["", ""])[1])
    return PC


def _label(lane: str, it) -> str:
    if lane == HA:
        return "Home Assistant"
    if lane.startswith("m:"):
        return str((it or {}).get("machine_label") or lane[2:] or "Other machine")
    return "This PC"


def plan(rows: dict, ids: list, *, system: bool = False, allowed=tickable, one: bool = False, packages=()) -> list[dict]:
    """[{id, kind, label, ids, queue, refused}] in the order pc, machines, ha, local.

    `rows` {id: row of state.json}, `ids` in the order they were ticked. `queue` is what runs, in order
    (SYSTEM first in the pc lane); a row `allowed` says no to is in `refused` and never in a queue.
    `packages`: the names the system update replaces; with one of SHAKES among them every machine and Home
    Assistant get `waits`, one sentence saying why they start only when the system update is over.
    `one`: everything in a single lane ("Update the safe ones": one group, one after the other)."""
    lanes: dict[str, dict] = {}

    def lane(key, it):
        if key not in lanes:
            lanes[key] = {"id": key, "kind": "machine" if key.startswith("m:") else key, "label": _label(key, it),
                          "ids": [], "queue": [], "refused": [], "waits": None}
        return lanes[key]
    if system:
        lane(PC, None)["queue"].append(SYSTEM)
    for rid in ids:
        it = rows.get(rid)
        ln = next(iter(lanes.values())) if one and lanes else lane(lane_of(it, rid), it)
        ln["queue" if allowed(it) else "refused"].append(rid)
    for ln in lanes.values():
        ln["queue"].sort(key=lambda rid: ha_last(rows.get(rid)))          # stable: otherwise the ticked order
        ln["ids"] = ln["refused"] + [rid for rid in ln["queue"] if rid != SYSTEM]
    why = shakes(packages) if system else None
    for ln in lanes.values():
        if why and ln["kind"] in ("machine", HA):
            ln["waits"] = "This starts when the system updates are over: they replace %s, which %s." % why
    rank = {"pc": 0, "machine": 1, "ha": 2, "local": 3}
    return sorted(lanes.values(), key=lambda ln: rank[ln["kind"]])
