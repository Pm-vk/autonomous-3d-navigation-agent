"""Local Navigator AI workspace. Live generation is opt-in."""
import argparse
import errno
import re
import signal
import json
from importlib.util import find_spec
import os
import subprocess
import sys
from collections import defaultdict
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, Lock, Thread
from time import monotonic, sleep
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
CASES = {
    "a": ("result_A.json", "mock_result_A.json", "a"),
    "b": ("result_B.json", "mock_result_B.json", "b"),
    "clearance": ("result_B_clearance.json", "mock_result_B_clearance.json", "b"),
    "c": ("result_C.json", "mock_result_C.json", "c"),
}
TOKEN = re.compile(r"[a-f0-9]{32}")
MAX_BODY_BYTES = 8192
BODY_TIMEOUT = 5.0
MAX_LOG_BYTES = 2 * 1024 * 1024


class LocalServer(ThreadingHTTPServer):
    """Keep HTTP concurrency bounded independently of the single mission worker."""

    def __init__(self, address, handler):
        self.connections = BoundedSemaphore(16)
        super().__init__(address, handler)

    def process_request(self, request, address):
        if not self.connections.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.connections.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.connections.release()


class Workspace:
    def __init__(self, directory, environment, *, interval=0):
        self.directory = Path(directory)
        self.environment = environment
        self.interval = interval
        self.next_start = 0.0
        self.lock = Lock()
        self.jobs = {}
        self.worker = None

    def submit(self, browser, case, request):
        with self.lock:
            if self.worker and self.worker.is_alive():
                return None
            if len(self.jobs) >= 32 and browser not in self.jobs:
                raise ValueError("Workspace session limit reached. Restart the local server.")
            job = {"id": uuid4().hex, "state": "queued", "began": monotonic()}
            self.jobs[browser] = job
            self.worker = Thread(target=self.execute, args=(job, browser, case, request))
            self.worker.start()
            return job["id"]

    def scene(self, browser, case):
        session = self.directory / browser / case / "session.json"
        return read(session)["effective_scene"] if session.exists() else read(ROOT / f"datasets/case_{case}.json")

    def execute(self, job, browser, case, request):
        try:
            wait = max(0, self.next_start - monotonic())
            if wait:
                job.update(state="waiting", resume=monotonic() + wait)
                sleep(wait)
            folder = self.directory / browser / case
            folder.mkdir(parents=True, exist_ok=True)
            scene_path = ROOT / f"datasets/case_{case}.json"
            output = folder / "latest.json"
            session = folder / "session.json"
            log = folder / "logs/agent.jsonl"
            if log.exists() and log.stat().st_size >= MAX_LOG_BYTES:
                log.replace(log.with_name("agent.previous.jsonl"))
            job.update(state="running", log=log, offset=log.stat().st_size if log.exists() else 0)
            subprocess.run([sys.executable, str(ROOT / "run.py"), "--scene", str(scene_path),
                            "--request", request, "--out", str(output), "--session", str(session)],
                           cwd=folder, env=self.environment, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=600, check=True)
            job.update(state="finished", result=read(output),
                       scene=self.scene(browser, case))
        except subprocess.TimeoutExpired:
            job.update(state="failed", error="Mission timed out after 10 minutes.")
        except (OSError, ValueError, subprocess.SubprocessError):
            job.update(state="failed", error="The local CLI did not produce a readable result.")
        finally:
            job["ended"] = monotonic()
            self.next_start = job["ended"] + self.interval

    def status(self, browser, identifier):
        job = self.jobs.get(browser, {}).copy()
        if job.get("id") != identifier:
            return None
        result = {key: job[key] for key in ("state", "result", "scene", "error") if key in job}
        result["elapsed_ms"] = ((job["ended"] if "ended" in job else monotonic()) - job["began"]) * 1000
        if job["state"] == "waiting":
            result["wait_ms"] = max(0, (job["resume"] - monotonic()) * 1000)
        events = []
        if "log" in job and job["log"].exists():
            with job["log"].open("rb") as stream:
                stream.seek(job["offset"])
                lines = stream.read().splitlines(keepends=True)
            events = [json.loads(line) for line in lines if line.endswith(b"\n")]
        result["events"] = events
        return result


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
    timeout = BODY_TIMEOUT

    def log_request(self, code="-", size="-"):
        self.log_message("HTTP response %s (%s bytes)", code, size)

    def log_error(self, *_):
        self.log_message("HTTP protocol error")

    def local_origin(self):
        port = self.server.server_port
        hosts = self.headers.get_all("Host", [])
        if len(hosts) == 1 and hosts[0] in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            return f"http://{hosts[0]}"
        return None

    def read_body(self, size):
        deadline = monotonic() + BODY_TIMEOUT
        body = bytearray()
        while len(body) < size:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError
            self.connection.settimeout(remaining)
            chunk = self.rfile.read1(size - len(body))
            if not chunk:
                raise ValueError("Incomplete request body")
            body.extend(chunk)
        return json.loads(body)

    def send_data(self, data, content_type, status=200):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(data)

    def data(self, payload, status=200):
        self.send_data(json.dumps(payload).encode(), "application/json", status)

    def do_GET(self):
        if self.local_origin() is None:
            return self.data({"error": "Use the local workspace URL."}, 403)
        path = self.path.partition("?")[0]
        if path == "/api/config":
            return self.data(self.server.config)
        if path.startswith("/api/scene/") and self.server.workspace:
            parts = path.split("/")
            if len(parts) == 5 and TOKEN.fullmatch(parts[3]) and parts[4] in CASES:
                return self.data({"scene": self.server.workspace.scene(parts[3], CASES[parts[4]][2])})
        if path.startswith("/api/live/") and self.server.workspace:
            parts = path.split("/")
            if len(parts) == 5 and all(TOKEN.fullmatch(value) for value in parts[3:]):
                status = self.server.workspace.status(*parts[3:])
                return self.data(status or {"error": "Mission not found."}, 200 if status else 404)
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
        if self.path != "/api/live" or not self.server.workspace:
            return self.data({"error": self.server.config["reason"]}, 403)
        origin = self.local_origin()
        if origin is None or self.headers.get_all("Origin", []) != [origin]:
            return self.data({"error": "Use the local workspace URL to launch missions."}, 403)
        try:
            sizes = self.headers.get_all("Content-Length", [])
            if (len(sizes) != 1 or self.headers.get("Transfer-Encoding")
                    or self.headers.get_content_type() != "application/json"):
                raise ValueError
            size = int(sizes[0])
            if size > MAX_BODY_BYTES:
                return self.data({"error": "Mission request exceeds 8192 bytes."}, 413)
            if size <= 0:
                raise ValueError
            payload = self.read_body(size)
            _, _, case = CASES[payload["case"]]
            request, browser = payload["request"], payload["browser"]
            if (not isinstance(request, str) or not request.strip() or len(request) > 4000
                    or not isinstance(browser, str) or not TOKEN.fullmatch(browser)):
                raise ValueError
        except TimeoutError:
            return self.data({"error": "Mission request body timed out."}, 408)
        except (ValueError, TypeError, KeyError, RecursionError):
            return self.data({"error": "Select a scene and enter a valid mission."}, 400)
        try:
            identifier = self.server.workspace.submit(browser, case, request)
        except ValueError as exc:
            return self.data({"error": str(exc)}, 409)
        if identifier is None:
            return self.data({"error": "A live mission is already running."}, 409)
        self.data({"job": identifier}, 202)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--enable-live", action="store_true")
    parser.add_argument("--workspace-dir", type=Path, help="Reuse a private local dashboard session directory.")
    args = parser.parse_args()
    environment = None
    config = {"live": False, "model": None,
              "reason": "Restart with python scripts/serve_frontend.py --enable-live."}
    interval = 0
    if args.enable_live:
        sys.path.insert(0, str(ROOT))
        from nav_agent.agent.provider import ProviderConfig, ProviderFailure
        from nav_agent.runtime.config import ConfigurationError, configured_provider, load_environment

        try:
            settings = load_environment(ROOT / ".env")
            provider = ProviderConfig.from_env(settings)
            if provider.kind not in {"openai", "gemini", "ollama"}:
                raise ConfigurationError("Set LLM_PROVIDER to gemini, openai, or ollama.")
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", provider.model):
                raise ConfigurationError("Set LLM_MODEL to the provider's exact model ID.")
            if provider.api_key and provider.api_key in provider.model:
                raise ConfigurationError("Set LLM_MODEL to a model ID, separate from the credential.")
            if find_spec("jsonschema") is None:
                raise ConfigurationError("Install CLI dependencies with python -m pip install -r requirements.txt.")
            configured_provider(settings)
        except ConfigurationError as exc:
            config["reason"] = f"{exc} Correct the project .env and restart."
        except ProviderFailure as exc:
            config["reason"] = f"{exc.advice} Correct the project .env and restart."
        else:
            config.update(live=True, model=provider.model, reason=None)
            environment = {**os.environ, **settings, "PYTHONDONTWRITEBYTECODE": "1"}
            interval = 60 / provider.requests_per_minute if provider.requests_per_minute else 0

    try:
        server = LocalServer(("127.0.0.1", args.port), Handler)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            alternative = 8766 if args.port != 8766 else 8767
            print(f"Port {args.port} is already in use. Stop its server or run "
                  f"python scripts/serve_frontend.py --port {alternative}"
                  + (" --enable-live" if args.enable_live else ""), file=sys.stderr)
            return 1
        raise

    def stop(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    directory_context = (nullcontext(args.workspace_dir.resolve()) if args.workspace_dir
                         else TemporaryDirectory(prefix="navigator-workspace-"))
    with server, directory_context as directory:
        server.config = config
        server.workspace = Workspace(directory, environment, interval=interval) if environment else None
        print(f"Navigator AI · http://127.0.0.1:{server.server_port} · "
              + (f"live enabled ({config['model']})" if config["live"] else config["reason"]), flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
            if server.workspace and server.workspace.worker:
                server.workspace.worker.join()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
