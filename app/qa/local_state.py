"""e2e other-local (2026-12-29): the scratch HOME with one local action, and a small Home Assistant.

    HOME=<scratch> RIVET_STATE_DIR=<scratch>/... python3 app/qa/local_state.py

Writes ~/lamp/ (fixtures/local-action.sh, one story per run, what the plug runs now), the config, and
state.json = the sample with the button on the smart plug's firmware row, put there by the real
local_actions.offer. fake-apply.py imports fake_ha() for the check after a run."""
import json
import os
import shutil
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / ".." / ".." / "backend"))
ENTITY = "update.smart_plug_firmware"
DIR = Path.home() / "lamp"


def fake_ha():
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            now = (DIR / "world").read_text()
            states = [{"entity_id": ENTITY, "state": "off" if now == "1.0.10" else "on", "attributes": {
                "friendly_name": "Smart Plug Firmware", "installed_version": now, "latest_version": "1.0.10",
                "device_class": "firmware", "supported_features": 0}}]
            body = json.dumps(states).encode()
            self.send_response(200 if self.path == "/api/states" else 404)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    os.environ.update(HA_URL="http://127.0.0.1:%d" % srv.server_port, HA_TOKEN="fake-token")
    return srv


def main():
    DIR.mkdir(parents=True)
    script = DIR / "plug-firmware.sh"
    shutil.copy(HERE / ".." / ".." / "backend" / "fixtures" / "local-action.sh", script)
    script.chmod(0o755)
    (DIR / "story").write_text("needsyou\nbehind\nfail\nok\n")
    (DIR / "world").write_text("1.0.08")
    (DIR / "slow").write_text("1.2")
    import local_actions
    local_actions.PATH.parent.mkdir(parents=True, exist_ok=True)
    local_actions.PATH.write_text(json.dumps([{
        "match": {"entity_id": ENTITY}, "label": "Update with my script", "script": str(script), "minutes": 5,
        "before": "Plug something in and leave it switched on for about 5 minutes.",
        "says": "Only the maker's app can install this; your script does it."}]))
    doc = json.loads((HERE / ".." / "ui" / "sample-state.json").read_text())
    local_actions.offer(doc["elsewhere"]["items"])
    state = Path(os.environ["RIVET_STATE_DIR"], "state.json")
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps(doc))


if __name__ == "__main__":
    main()
