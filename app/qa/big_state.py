"""A big day (2026-12-30, e2e big): the sample with 300 system updates and 60 rows on three other machines.
big(doc) changes the document in place."""
import copy

MACHINES = [("laptop", "MacBook", "mac"), ("nas", "NAS", "debian"), ("studio", "The machine in the attic studio", "debian")]


def big(doc, updates=300, rows=60):
    dnf = next(g for g in doc["groups"] if g["id"] == "dnf")
    base, n = [i for i in copy.deepcopy(dnf["items"]) if i["name"] != "systemd"], 1
    have = sum(len(g["items"]) for g in doc["groups"] if g["id"] != "held")
    while have < updates:
        for it in base:
            if have >= updates:
                break
            name = "%s-%d" % (it["name"], n)
            dnf["items"].append(dict(copy.deepcopy(it), id="dnf:" + name, name=name, display_name=name))
            have += 1
        n += 1
    doc["summary"]["total"] = have
    if "total_bytes" in doc["summary"]:
        doc["summary"]["total_bytes"] = sum(i.get("size_bytes") or 0 for g in doc["groups"] if g["id"] != "held" for i in g["items"])
    ew = doc["elsewhere"]
    ew["machines"] = [{"id": i, "label": label, "kind": kind, "host": i, "status": "ok", "os": "macOS 27.2.1" if kind == "mac" else "Debian 13",
                       "model": None, "note": None, "error": None, "checked_at": doc.get("generated_at"), "reached_at": doc.get("generated_at"),
                       "self_updating": None, "apply": True, "hold_when_unwell": False, "routine": "off", "changed": [], "rows": rows // 3,
                       "duration_ms": 30} for i, label, kind in MACHINES]
    ew["items"] = [i for i in ew["items"] if i.get("source") != "machine"]
    for k in range(rows):
        i, label, _kind = MACHINES[k % 3]
        name = "nginx-proxy" if k == 4 else "tool-%02d" % k if k % 7 else "a-tool-with-a-name-that-does-not-want-to-end-%02d" % k
        ew["items"].append({"id": "machine:%s:%s" % (i, name), "source": "machine", "name": name, "installed": "1.%d.0" % k, "latest": "1.%d.1" % k,
                            "severity": "patch", "checked_at": doc.get("generated_at"), "status": "ok", "link": None, "hint": None,
                            "command": "ssh %s update %s" % (i, name), "what": "A tool.", "used_by": "On " + label, "ai": [], "warning": None,
                            "where": None, "action": "update", "confirm": k % 5 == 0, "machine": i, "machine_label": label, "host": i,
                            "risk": "yellow" if k % 5 == 0 else "green", "reason": "Fixes a bug that nobody here has met." if k % 3 else "Small fixes."})
    return doc
