"""Serve the Navigator AI dashboard and its opt-in live workspace."""
import argparse
import base64
import errno
import hmac
import json
import os
import re
import signal
import subprocess
import sys
from collections import defaultdict
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, Event, Lock, Thread
from time import monotonic
from urllib.parse import urlsplit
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
MOCK_LOCK = Lock()


def hosted_origin(value):
    url = urlsplit(value)
    if (url.scheme not in {"https", "http"} or not url.hostname or url.username is not None
            or url.password is not None or url.path not in {"", "/"} or url.query or url.fragment
            or not re.fullmatch(r"[A-Za-z0-9.-]+(?::[0-9]+)?", url.netloc)):
        raise ValueError("NAV_PUBLIC_ORIGIN must be a complete origin with no path.")
    return f"{url.scheme}://{url.netloc}"


def execute_mock(key):
    if __package__:
        from .mock_workflows import WORKFLOWS, script_document
    else:
        from mock_workflows import WORKFLOWS, script_document

    _, _, request, turns = WORKFLOWS[list(CASES).index(key)]
    case = CASES[key][2]
    source = ROOT / f"datasets/case_{case}.json"
    with TemporaryDirectory(prefix="navigator-mock-") as directory:
        folder = Path(directory)
        script, output = folder / "script.json", folder / "result.json"
        script.write_text(json.dumps(script_document(turns)))
        subprocess.run([sys.executable, str(ROOT / "run.py"), "--scene", str(source),
                        "--request", request, "--out", str(output)], cwd=folder,
                       env={"LLM_PROVIDER": "mock", "LLM_MOCK_SCRIPT": str(script),
                            "PYTHONDONTWRITEBYTECODE": "1"},
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=12, check=True)
        events = groups([folder / "logs/agent.jsonl"])
        return {"scene": read(source), "result": read(output), "events": events[0]}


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
    def __init__(self, directory, environment, *, interval=0, mission_limit=None):
        self.directory = Path(directory)
        self.environment = environment
        self.interval = interval
        self.mission_limit = mission_limit
        self.missions = 0
        self.next_start = 0.0
        self.lock = Lock()
        self.jobs = {}
        self.worker = None
        self.stopping = Event()
        self.child = None

    def submit(self, browser, case, request):
        with self.lock:
            if self.stopping.is_set() or (self.worker and self.worker.is_alive()):
                return None
            if len(self.jobs) >= 32 and browser not in self.jobs:
                raise ValueError("Workspace session limit reached. Restart the local server.")
            if self.mission_limit is not None and self.missions >= self.mission_limit:
                raise ValueError("Hosted live mission limit reached.")
            self.missions += 1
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
                if self.stopping.wait(wait):
                    return
            folder = self.directory / browser / case
            folder.mkdir(parents=True, exist_ok=True)
            scene_path = ROOT / f"datasets/case_{case}.json"
            output = folder / "latest.json"
            session = folder / "session.json"
            log = folder / "logs/agent.jsonl"
            if log.exists() and log.stat().st_size >= MAX_LOG_BYTES:
                log.replace(log.with_name("agent.previous.jsonl"))
            job.update(state="running", log=log, offset=log.stat().st_size if log.exists() else 0)
            with self.lock:
                if self.stopping.is_set():
                    return
                self.child = subprocess.Popen(
                    [sys.executable, str(ROOT / "run.py"), "--scene", str(scene_path),
                     "--request", request, "--out", str(output), "--session", str(session)],
                    cwd=folder, env=self.environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                child = self.child
            try:
                if child.wait(timeout=180 if self.mission_limit is not None else 600) != 0:
                    raise subprocess.SubprocessError("CLI failed")
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
                raise
            job.update(state="finished", result=read(output),
                       scene=self.scene(browser, case))
        except subprocess.TimeoutExpired:
            job.update(state="failed", error="Mission exceeded the workspace execution timeout.")
        except (OSError, ValueError, subprocess.SubprocessError):
            job.update(state="failed", error="The local CLI did not produce a readable result.")
        finally:
            job["ended"] = monotonic()
            self.next_start = job["ended"] + self.interval

    def close(self):
        self.stopping.set()
        with self.lock:
            child = self.child
        if child and child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
        if self.worker:
            self.worker.join()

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
        public = getattr(self.server, "public_origin", None)
        if public:
            return public if hosts == [urlsplit(public).netloc] else None
        if len(hosts) == 1 and hosts[0] in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            return f"http://{hosts[0]}"
        return None

    def authorize(self):
        expected = getattr(self.server, "authorization", None)
        if expected is None:
            return True
        supplied = self.headers.get_all("Authorization", [])
        if len(supplied) == 1 and hmac.compare_digest(supplied[0].encode(), expected):
            return True
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="Navigator AI"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()
        return False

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
        path = self.path.partition("?")[0]
        if path == "/healthz":
            ready = all((ROOT / name).is_file() for name in (
                "frontend/index.html", "frontend/app.js", "frontend/style.css", "run.py",
                "schema/result.schema.json", "logs/live_phase5.jsonl", "logs/live_phase5_flash_lite.jsonl",
                *(f"results/{row[0]}" for row in CASES.values()),
            ))
            return self.data({"status": "ok" if ready else "unavailable"}, 200 if ready else 503)
        if self.local_origin() is None:
            return self.data({"error": "Use the configured workspace URL."}, 403)
        if not self.authorize():
            return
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
        origin = self.local_origin()
        if origin is None or self.headers.get_all("Origin", []) != [origin]:
            return self.data({"error": "Use the configured workspace URL to launch missions."}, 403)
        if not self.authorize():
            return
        if self.path.startswith("/api/mock/") and self.path.rsplit("/", 1)[-1] in CASES:
            key = self.path.rsplit("/", 1)[-1]
            if self.path != f"/api/mock/{key}" or self.headers.get("Transfer-Encoding") or self.headers.get_all("Content-Length", []) not in ([], ["0"]):
                return self.data({"error": "Mock missions take no request body."}, 400)
            if not MOCK_LOCK.acquire(blocking=False):
                return self.data({"error": "A mock mission is already running."}, 409)
            try:
                return self.data(execute_mock(key))
            except (OSError, ValueError, IndexError, subprocess.SubprocessError):
                return self.data({"error": "Offline mock mission did not finish."}, 502)
            finally:
                MOCK_LOCK.release()
        if self.path != "/api/live" or not self.server.workspace:
            return self.data({"error": self.server.config["reason"] or "Live execution is unavailable."}, 403)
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
    parser.add_argument("--host", default=os.getenv("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=os.getenv("PORT", "8765"))
    parser.add_argument("--enable-live", action="store_true")
    parser.add_argument("--workspace-dir", type=Path, help="Reuse a private local dashboard session directory.")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("PORT must be between 0 and 65535.")
    hosted = args.host != "127.0.0.1"
    try:
        public = hosted_origin(os.getenv("NAV_PUBLIC_ORIGIN") or os.getenv("RENDER_EXTERNAL_URL")
                               or f"http://localhost:{args.port}") if hosted else None
    except ValueError as exc:
        parser.error(str(exc))
    enable_live = args.enable_live or os.getenv("NAV_ENABLE_LIVE") == "1"
    password = os.getenv("NAV_LIVE_PASSWORD", "")
    authorized = None
    if hosted and enable_live and public.startswith("https://") and len(password) >= 16:
        authorized = b"Basic " + base64.b64encode(("navigator:" + password).encode())
    environment = None
    config = {"live": False, "model": None,
              "reason": "Restart with python scripts/serve_frontend.py --enable-live."}
    interval = 0
    if hosted:
        config["reason"] = "Hosted live execution is disabled."
    if enable_live and (not hosted or authorized is not None):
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
            if hosted and (not provider.requests_per_minute or provider.requests_per_minute > 4):
                raise ConfigurationError("Hosted live execution requires LLM_REQUESTS_PER_MINUTE from 1 to 4.")
            configured_provider(settings)
        except ConfigurationError as exc:
            config["reason"] = f"{exc} Correct the project .env and restart."
        except ProviderFailure as exc:
            config["reason"] = f"{exc.advice} Correct the project .env and restart."
        else:
            config.update(live=True, model=provider.model, reason=None)
            environment = {**os.environ, **settings, "PYTHONDONTWRITEBYTECODE": "1"}
            environment.pop("NAV_LIVE_PASSWORD", None)
            interval = 60 / provider.requests_per_minute if provider.requests_per_minute else 0

    try:
        server = LocalServer((args.host, args.port), Handler)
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
        server.public_origin = public
        server.authorization = authorized if environment else None
        server.workspace = Workspace(directory, environment, interval=interval, mission_limit=16 if hosted else None) if environment else None
        print(f"Navigator AI · http://127.0.0.1:{server.server_port} · "
              + (f"live enabled ({config['model']})" if config["live"] else config["reason"]), flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
            if server.workspace and server.workspace.worker:
                server.workspace.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
