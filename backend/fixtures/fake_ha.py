"""A fake Home Assistant on 127.0.0.1 for the HA core feature (2026-11-10): backend tests and app QA.

It answers the read-only calls the core check makes (/api/config, config entries, the update
entity) and plays one install story, really going away (the listening socket is closed, so a
client gets "connection refused") and coming back, like a core update does:

  ok        install accepted -> in progress for a moment -> down -> 502 once -> STARTING -> RUNNING
            on the target version
  rollback  the same, but it comes back on the OLD version (the Supervisor rolled back)
  never     it goes down and never comes back
  invalid   check_config says the configuration is invalid (nothing may be installed)
  nobackup  like ok, but the entity has no BACKUP feature
  idle      install accepted, nothing ever happens (never goes down, never moves)
  hacs      (2026-12-13) a HACS integration's update.install answers HTTP 500 with HACS's
            "accept the warning first" message in the body, as Home Assistant does
  stuck     (2026-12-29) install accepted, in progress for ever

`kind` (2026-12-29) picks which update entity it has and what an install does to it: "core" and "os"
take the whole API down (an OS update reboots the VM; the core version stays the same), "supervisor"
and "firmware" only make their own entity `unavailable` for a while. The stories are the same.

The same server stands in for GitHub's releases API (/gh/<tag>) and the release posts (/blog/...)
from backend/fixtures/ha_core/, so ha_core.fetch_notes reads canned text over real HTTP.
Point Rivet at it with HA_URL / HA_TOKEN, RIVET_HA_RELEASES_API=<url>/gh/, RIVET_HA_SITE=<url>.
"""
from __future__ import annotations

import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent / "ha_core"
HACS_SAID = "Open the Marketplace and read the warning first, installing and updating work once it is accepted"
HACS_ENTITY = "update.alexa_media_player_update"
TOKEN = "fake-token"
# made-up but realistic: what a small Home Assistant loads (platform entries like "mqtt.sensor")
COMPONENTS = ["homeassistant", "http", "api", "frontend", "automation", "script", "template", "recorder",
              "backup", "sun", "met", "zha", "sensor", "mqtt", "mqtt.sensor", "light", "zha.light"]
COMPONENTS_NONE = ["homeassistant", "http", "api", "frontend", "recorder", "backup", "sun", "met", "zha",
                   "sensor", "light", "zha.light"]
# kind -> entity id, title, installed, target, supported_features (as a real Home Assistant has them)
KINDS = {
    "core": ("update.home_assistant_core_update", "Home Assistant Core", "2026.10.4", "2026.11.1", 31),
    "os": ("update.home_assistant_operating_system_update", "Home Assistant Operating System", "18.3", "18.4", 27),
    "supervisor": ("update.home_assistant_supervisor_update", "Home Assistant Supervisor", "2026.12.3", "2026.12.4", 5),
    "firmware": ("update.desk_lamp_firmware", None, "1.0.8", "1.0.10", 5),
}
POSTS = {"2026.11": "/blog/2026/11/04/release-202611/", "2026.10": "/blog/2026/10/07/release-202610/"}
PATCH_NOTES = {
    "2026.11.1": ["- Fix MQTT discovery of lights ([@a] - [#10]) ([mqtt docs])",
                  "- Bump zigpy to 1.2.3 ([@b] - [#11]) ([zha docs]) (dependency)"],
    "2026.11.2": ["- Remove the deprecated `household` option of Sonos ([@c] - [#12]) ([sonos docs]) (breaking-change)",
                  "- Fix Met.no rounding ([@d] - [#13]) ([met docs])"],
    "2026.10.1": ["- Fix ZHA groups ([@e] - [#14]) ([zha docs])"],
}


class FakeHA:
    def __init__(self, story: str = "ok", *, kind: str = "core", installed: str | None = None, target: str | None = None,
                 components: list[str] | None = None, down_s: float = 0.8, progress_polls: int = 1,
                 features: int | None = None):
        self.kind = kind
        self.eid, self.title, frm, to, feats = KINDS[kind]
        self.story, self.installed, self.target = story, installed or frm, target or to
        self.version = self.installed
        self.components = list(COMPONENTS if components is None else components)
        self.down_s, self.progress_left = down_s, progress_polls
        self.features = features if features is not None else (feats & ~8 if story == "nobackup" else feats)
        self.phase = "up"                 # up | progress | down | bad_gateway | starting | away (the entity only)
        self.requests: list[tuple[str, str, object]] = []
        self.port = 0
        self.srv = None
        self.lock = threading.Lock()

    # ---------------------------------------------------------------- lifecycle
    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> "FakeHA":
        self._serve()
        return self

    def _serve(self) -> None:
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                fake._handle(self, "GET")

            def do_POST(self):
                fake._handle(self, "POST")

        self.srv = ThreadingHTTPServer(("127.0.0.1", self.port), H)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def _down(self) -> None:
        srv, self.srv = self.srv, None
        if srv:
            srv.shutdown()
            srv.server_close()          # the port is closed now: connection refused

    def stop(self) -> None:
        self._down()

    def _go_down_then_back(self) -> None:
        time.sleep(0.15)                 # the install call has its answer (or its dropped connection)
        if self.kind in ("supervisor", "firmware"):       # Home Assistant stays up, the entity goes away
            with self.lock:
                self.phase = "away"
            if self.story != "never":
                time.sleep(self.down_s)
                with self.lock:
                    self.phase = "up"
                    self.version = self.installed if self.story == "rollback" else self.target
            return
        with self.lock:
            self.phase = "down"
        self._down()
        if self.story == "never":
            return
        time.sleep(self.down_s)
        with self.lock:
            self.phase = "bad_gateway"
            self.version = self.installed if self.story == "rollback" else self.target
        self._serve()

    # ---------------------------------------------------------------- answers
    def entity(self) -> dict:
        with self.lock:
            busy = self.phase == "progress"
            if self.phase == "away":
                return {"entity_id": self.eid, "state": "unavailable", "attributes": {"friendly_name": self.title or "Desk Lamp Firmware"}}
            return {"entity_id": self.eid, "state": "on" if self.version != self.target else "off",
                    "attributes": {"title": self.title, "installed_version": self.version,
                                   "friendly_name": self.title or "Desk Lamp Firmware",
                                   **({"device_class": "firmware"} if self.kind == "firmware" else {}),
                                   "latest_version": self.target, "in_progress": busy,
                                   "update_percentage": 40 if busy else None,
                                   "supported_features": self.features,
                                   "release_url": "https://www.home-assistant.io/latest-release-notes/"}}

    def _json(self, h, code: int, obj) -> None:
        body = json.dumps(obj).encode()
        h.send_response(code)
        h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", str(len(body)))
        h.end_headers()
        h.wfile.write(body)

    def _text(self, h, code: int, text: str, ctype: str = "text/html") -> None:
        body = text.encode()
        h.send_response(code)
        h.send_header("Content-Type", ctype)
        h.send_header("Content-Length", str(len(body)))
        h.end_headers()
        h.wfile.write(body)

    def _handle(self, h, method: str) -> None:
        path = h.path.split("?", 1)[0]
        data = None
        if method == "POST":
            n = int(h.headers.get("Content-Length") or 0)
            raw = h.rfile.read(n) if n else b""
            try:
                data = json.loads(raw or b"null")
            except ValueError:
                data = raw.decode("utf-8", "replace")
        self.requests.append((method, path, data))
        # canned notes: GitHub releases and the release posts (no token needed)
        if path.startswith("/gh/"):
            return self._gh(h, path[len("/gh/"):])
        if path.startswith("/blog/"):
            month = next((m for m, p in POSTS.items() if p == path), None)
            f = HERE / f"blog-{month.replace('.', '')}.html" if month else None
            if f and f.is_file():
                return self._text(h, 200, f.read_text())
            return self._text(h, 404, "not found")
        if h.headers.get("Authorization") != f"Bearer {TOKEN}":
            return self._json(h, 401, {"message": "unauthorized"})
        with self.lock:
            phase = self.phase
        if phase == "bad_gateway":
            with self.lock:
                self.phase = "starting"
            return self._json(h, 502, {"message": "Bad Gateway"})
        if path == "/api/config":
            with self.lock:
                state = "STARTING" if self.phase == "starting" else "RUNNING"
                if self.phase == "starting":
                    self.phase = "up"
                if self.phase == "progress":
                    self.progress_left -= 1
                    if self.progress_left < 0 and self.story != "stuck":
                        threading.Thread(target=self._go_down_then_back, daemon=True).start()
                        self.progress_left = 10 ** 6
            return self._json(h, 200, {"version": self.version if self.kind == "core" else "2026.12.3", "state": state, "components": self.components,
                                       "safe_mode": False, "recovery_mode": False})
        if path == "/api/config/config_entries/entry":
            doms = sorted({c.split(".")[0] for c in self.components if c not in ("homeassistant", "http", "api")})
            hurt = self.story == "hurts" and self.version == self.target       # the update broke one integration
            return self._json(h, 200, [{"entry_id": str(i), "domain": d, "title": "",
                                        "state": "setup_retry" if hurt and d == doms[0] else "loaded",
                                        "reason": "Host is unreachable" if hurt and d == doms[0] else None}
                                       for i, d in enumerate(doms)])
        if path == f"/api/states/{HACS_ENTITY}":
            return self._json(h, 200, {"entity_id": HACS_ENTITY, "state": "on", "attributes": {
                "installed_version": "v5.15.7", "latest_version": "v5.18.0", "in_progress": False,
                "supported_features": 23}})
        if path == f"/api/states/{self.eid}":
            return self._json(h, 200, self.entity())
        if path == "/api/states":
            hurt = self.story == "hurts" and self.version == self.target
            rows = [self.entity(), {"entity_id": "sun.sun", "state": "above_horizon", "attributes": {}},
                    {"entity_id": "light.kitchen", "state": "unavailable" if hurt else "on", "attributes": {}},
                    {"entity_id": "sensor.always_dead", "state": "unavailable", "attributes": {}}]
            if not hurt:
                rows.append({"entity_id": "switch.fan", "state": "off", "attributes": {}})
            return self._json(h, 200, rows)
        if path == "/api/config/core/check_config" and method == "POST":
            if self.story == "invalid":
                return self._json(h, 200, {"result": "invalid", "errors": "Integration error: mqtt - Integration 'mqtt' not found."})
            return self._json(h, 200, {"result": "valid", "errors": None})
        if path == "/api/services/update/install" and method == "POST":
            if self.story == "hacs":
                return self._json(h, 500, {"message": HACS_SAID})
            if self.story == "idle":
                return self._json(h, 200, [])
            with self.lock:
                self.phase = "progress"
            if self.progress_left <= 0 and self.story != "stuck":
                threading.Thread(target=self._go_down_then_back, daemon=True).start()
            return self._json(h, 200, [])
        return self._json(h, 404, {"message": f"no fake for {method} {path}"})

    def _gh(self, h, tag: str) -> None:
        m = re.fullmatch(r"(\d{4})\.(\d{1,2})\.(\d+)", tag)
        if not m:
            return self._json(h, 404, {"message": "Not Found"})
        month = f"{m.group(1)}.{int(m.group(2))}"
        if m.group(3) == "0":
            if month not in POSTS:
                return self._json(h, 404, {"message": "Not Found"})
            return self._json(h, 200, {"tag_name": tag, "html_url": f"https://github.com/home-assistant/core/releases/tag/{tag}",
                                       "body": "https://www.home-assistant.io" + POSTS[month]})
        lines = PATCH_NOTES.get(tag)
        if lines is None:
            return self._json(h, 404, {"message": "Not Found"})
        return self._json(h, 200, {"tag_name": tag, "html_url": f"https://github.com/home-assistant/core/releases/tag/{tag}",
                                   "body": "\n".join(lines)})

    # ---------------------------------------------------------------- for assertions
    def calls(self, method: str | None = None, path: str | None = None) -> list:
        return [r for r in self.requests if (method is None or r[0] == method) and (path is None or r[1] == path)]

    def env(self) -> dict:
        return {"HA_URL": self.url, "HA_TOKEN": TOKEN, "RIVET_HA_RELEASES_API": self.url + "/gh/",
                "RIVET_HA_SITE": self.url}
