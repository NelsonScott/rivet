#!/usr/bin/env python3
"""Stands in for `claude -p` when rivet-collect asks it to rate new updates (triage.py).

Works in $FAKE_TRIAGE_DIR: touches `asked` (its pid inside) when called, then waits for the file
`answer` before it speaks (or $FAKE_TRIAGE_SLEEP seconds). $FAKE_TRIAGE_MODE: ok (default: every
row gets "Model: <package>" and is raised to yellow) | crash | garbage | list (JSON, wrong shape) |
hang (never answers)."""
import json
import os
import sys
import time
from pathlib import Path

d = Path(os.environ["FAKE_TRIAGE_DIR"])
mode = os.environ.get("FAKE_TRIAGE_MODE", "ok")
text = sys.stdin.read()
(d / "asked.tmp").write_text(str(os.getpid()))
os.replace(d / "asked.tmp", d / "asked")
if mode == "hang":
    time.sleep(60)
if mode == "crash":
    sys.exit("claude: Segmentation fault")
if mode == "garbage":
    print("<html>502 Bad Gateway</html>")
    sys.exit(0)
if "FAKE_TRIAGE_SLEEP" in os.environ:
    time.sleep(float(os.environ["FAKE_TRIAGE_SLEEP"]))
elif mode == "ok":
    while not (d / "answer").exists():
        time.sleep(0.02)
clusters = json.loads(text.split("\nCLUSTERS:\n", 1)[1])["clusters"]
results = [{"key": c["key"], "verdict": f"Model: {c['package']}", "reasoning": "The model read the notes.",
            "risk_raise": "yellow"} for c in clusters]
print(json.dumps({"type": "result", "is_error": False,
                  "result": json.dumps(results if mode == "list" else {"results": results})}))
