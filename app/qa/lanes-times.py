#!/usr/bin/env python3
"""qa-e2e.sh other-lanes: did every row run once, and how long did it take next to one after the other?
Reads "start end what" lines, one per rivet-apply the bridge started (qa/fake-apply.py writes them)."""
import sys

WANT = {"This PC": ["system", "uv:ruff"], "MacBook": ["machine:laptop:brew"],
        "Home Assistant": ["ha:update.samba_share_update", "ha:update.home_assistant_operating_system_update"]}
runs = [(float(a), float(b), c) for a, b, c in (ln.split() for ln in open(sys.argv[1]))]
ok = sorted(r[2] for r in runs) == sorted(x for v in WANT.values() for x in v)
print("other-lanes: runs started: %s%s" % (", ".join(r[2] for r in sorted(runs)), "" if ok else "  <- NOT each row once"))
total = 0
for place, ids in WANT.items():
    mine = [r for r in runs if r[2] in ids]
    took = sum(b - a for a, b, _ in mine)
    total += took
    print("other-lanes: %-15s %5.1f s" % (place, took))
    order = [r[2] for r in sorted(mine)]
    if order != ids or any(y[0] < x[1] - 0.05 for x, y in zip(sorted(mine), sorted(mine)[1:])):
        ok = False
        print("other-lanes: %s did not run one after the other in its order: %s" % (place, order))
wall = max(b for _, b, _ in runs) - min(a for a, _, _ in runs)
print("other-lanes: ONE AFTER THE OTHER %.1f s, SIDE BY SIDE %.1f s" % (total, wall))
sys.exit(0 if ok and total > 45 and wall < total / 2 else 1)
