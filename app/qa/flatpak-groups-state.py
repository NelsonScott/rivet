#!/usr/bin/env python3
"""Write sample-state.json plus the Flatpak rows that group (2026-12-07) to $1: NVIDIA driver
runtimes (GL + GL32, three driver versions, one of them installed twice: user + system), a
runtime with its .Locale extension and its twin, and an SDK with its .Locale. Steam is "not
running", so nothing is blocked. qa-e2e.sh scenario "flatpak-groups" (qa/driver-flatpak.js)."""
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
doc = json.load(open(os.path.join(here, "..", "ui", "sample-state.json")))
fp = next(g for g in doc["groups"] if g["id"] == "flatpak")
for it in fp["items"]:
    if it.get("blocked_by"):
        it["blocked_by"] = None
        it["badge"] = None
doc["flags"]["steam_running"] = False
doc["flags"]["blocked_count"] = 0


def row(name, branch, frm, to, size, risk, verdict, display=None):
    ref = "runtime/%s/x86_64/%s" % (name, branch)
    return {"id": "flatpak:" + ref, "source": "flatpak", "name": name, "display_name": display or name,
            "from": frm, "to": to, "size_bytes": size, "ref": ref, "risk": risk, "badge": None,
            "verdict": verdict, "reasoning": "QA fixture.", "notes_url": None, "advisory": None,
            "requires_reboot": False, "blocked_by": None, "selected_default": True}


GL = "Refreshes Flatpak 64-bit NVIDIA GL libraries; matters if the version matching your host driver is among them."
GL32 = "Refreshes Flatpak 32-bit NVIDIA GL libraries, relevant to 32-bit games if you run Steam as a Flatpak."
extra = []
for tag, twin in (("615-71-09", False), ("620-70-06", True), ("620-73-04", False)):
    extra.append(row("org.freedesktop.Platform.GL.nvidia-" + tag, "1.4", "ab41d2506342", "(latest)", 344000000, "yellow", GL, "nvidia-" + tag))
    if twin:
        extra.append(dict(extra[-1]))
    extra.append(row("org.freedesktop.Platform.GL32.nvidia-" + tag, "1.4", "d08ba54a3118", "(latest)", 245000000, "yellow", GL32, "nvidia-" + tag))
plat = row("org.gnome.Platform", "51", "b0baa6512906", "(latest)", 434700000, "yellow",
           "Refreshes the GNOME 51 Flatpak runtime used by sandboxed apps.", "GNOME Application Platform version 51")
extra += [plat, dict(plat),
          row("org.gnome.Platform.Locale", "51", "(installed)", "51", 392000000, "yellow", "Locale data for the GNOME 51 Flatpak runtime."),
          row("org.gnome.Platform", "50", "4337a389125f", "(latest)", 421100000, "yellow",
              "Updates the GNOME 50 Flatpak runtime.", "GNOME Application Platform version 50"),
          row("org.gnome.Sdk", "51", "eca8ba87f729", "(latest)", 878400000, "green",
              "Refreshes the GNOME 51 Flatpak SDK.", "GNOME Software Development Kit version 51"),
          row("org.gnome.Sdk.Locale", "51", "(installed)", "51", 409000000, "green", "Locale data for the GNOME 51 SDK.")]
fp["items"] += extra
doc["summary"]["total"] = sum(len(g["items"]) for g in doc["groups"] if g["id"] != "held")
out = sys.argv[1]
os.makedirs(os.path.dirname(out), exist_ok=True)
json.dump(doc, open(out, "w"), indent=1)
print("flatpak-groups state: %d flatpak rows -> %s" % (len(fp["items"]), out))
