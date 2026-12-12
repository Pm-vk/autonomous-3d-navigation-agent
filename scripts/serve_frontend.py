"""Local Navigator AI workspace. Live generation is opt-in."""
import argparse
import json
import os
import subprocess
import sys
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
CASES = {
    "a": ("result_A.json", "mock_result_A.json", "a"),
    "b": ("result_B.json", "mock_result_B.json", "b"),
    "clearance": ("result_B_clearance.json", "mock_result_B_clearance.json", "b"),
    "c": ("result_C.json", "mock_result_C.json", "c"),
}
lock = Lock()


def read(path):
    return json.loads(path.read_text())


def groups(paths):
    events = defaultdict(list)
    for path in paths:
        if path.exists():
            for line in path.read_text().splitlines():
                event = json.loads(line)
                events[event["request_id"]].append(event)
    return list(events.values())


class Handler(BaseHTTPRequestHandler):
    def send_data(self, data, content_type, status=200):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def data(self, payload, status=200):
        self.send_data(json.dumps(payload).encode(), "application/json", status)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/api/config":
            return self.data({"live": self.server.live})
        if path.startswith("/api/replay/"):
            parts = path.split("/")
            if len(parts) == 5 and parts[3] in {"recorded", "mock"} and parts[4] in CASES:
                real, mock, scene = CASES[parts[4]]
                demo = ROOT / "examples/mock_results"
                if parts[3] == "mock":
                    result = read(demo / mock)
                    trace = groups([demo / "mock_trace.jsonl"])
                else:
                    result = read(ROOT / "results" / real)
                    trace = [group for group in groups([ROOT / "logs/live_phase5.jsonl",
                                                        ROOT / "logs/live_phase5_flash_lite.jsonl"])
                             if group[-1].get("status") in {"ok", "partial", "infeasible", "not_found"}]
                return self.data({"scene": read(ROOT / f"datasets/case_{scene}.json"), "result": result,
                                  "events": trace[list(CASES).index(parts[4])]})
        assets = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
                  "/style.css": ("style.css", "text/css")}
        if path in assets:
            name, mime = assets[path]
            return self.send_data((ROOT / "frontend" / name).read_bytes(), mime + "; charset=utf-8")
        self.data({"error": "Resource unavailable."}, 404)

    def do_POST(self):
        if self.path != "/api/live" or not self.server.live:
            return self.data({"error": "Live mode is disabled."}, 403)
        if self.headers.get("Origin") != f"http://{self.headers.get('Host')}":
            return self.data({"error": "Use the local workspace to launch missions."}, 403)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 8192 or self.headers.get_content_type() != "application/json":
                raise ValueError
            payload = json.loads(self.rfile.read(size))
            _, _, case = CASES[payload["case"]]
            request = payload["request"]
            if not isinstance(request, str) or not request.strip() or len(request) > 4000:
                raise ValueError
        except (ValueError, TypeError, KeyError):
            return self.data({"error": "Select a scene and enter a valid mission."}, 400)
        if not lock.acquire(blocking=False):
            return self.data({"error": "A live mission is already running."}, 409)
        try:
            scene_path = ROOT / f"datasets/case_{case}.json"
            with TemporaryDirectory() as directory:
                output = Path(directory) / "result.json"
                session = Path(directory) / "session.json"
                subprocess.run([sys.executable, str(ROOT / "run.py"), "--scene", str(scene_path),
                                "--request", request, "--out", str(output), "--session", str(session)],
                               cwd=directory, env=self.server.live_environment,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=600,
                               check=True)
                result = read(output)
                scene = read(session)["effective_scene"] if session.exists() else read(scene_path)
                events = groups([Path(directory) / "logs/agent.jsonl"])[0]
            self.data({"scene": scene, "result": result, "events": events})
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            self.data({"error": "The local CLI did not produce a readable result."}, 502)
        finally:
            lock.release()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--enable-live", action="store_true")
    args = parser.parse_args()
    live_environment = None
    if args.enable_live:
        sys.path.insert(0, str(ROOT))
        from nav_agent.agent.provider import ProviderConfig, ProviderFailure
        from nav_agent.runtime.config import ConfigurationError, configured_provider, load_environment

        try:
            settings = load_environment(ROOT / ".env")
            if ProviderConfig.from_env(settings).kind not in {"openai", "gemini", "ollama"}:
                raise ConfigurationError("Use a live provider.")
            configured_provider(settings)
        except (ConfigurationError, ProviderFailure):
            parser.error("Live mode requires a valid live CLI provider configuration.")
        live_environment = {**os.environ, **settings, "PYTHONDONTWRITEBYTECODE": "1"}
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.live = args.enable_live
        server.live_environment = live_environment
        print(f"Navigator AI · http://127.0.0.1:{args.port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
