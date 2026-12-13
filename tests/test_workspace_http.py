"""Exercise the local HTTP boundary without opening sockets or a provider."""
import io
import json
import unittest
from contextlib import redirect_stderr
from types import SimpleNamespace
from unittest.mock import Mock, patch

from scripts.serve_frontend import Handler, LocalServer, MOCK_LOCK


class RequestSocket:
    def __init__(self, request):
        self.request = io.BytesIO(request)
        self.response = bytearray()

    def makefile(self, *_):
        return self.request

    def sendall(self, data):
        self.response.extend(data)

    def settimeout(self, _):
        pass


class WorkspaceHttpTests(unittest.TestCase):
    def request(self, raw, workspace=None, **settings):
        socket = RequestSocket(raw)
        server = SimpleNamespace(server_port=8765, workspace=workspace, **settings, config={"live": bool(workspace),
                                                                                  "reason": "Disabled"})
        with redirect_stderr(io.StringIO()) as log:
            Handler(socket, ("127.0.0.1", 12345), server)
        return bytes(socket.response), log.getvalue()

    def test_hosted_auth_exact_origin_and_health(self):
        workspace = Mock()
        settings = {"public_origin": "https://nav.example", "authorization": b"Basic example"}
        def request(method, path, extra=b""):
            return self.request(
                method + b" " + path + b" HTTP/1.1\r\nHost: nav.example\r\n" + extra + b"\r\n",
                workspace, **settings,
            )[0]

        self.assertIn(b"200 OK", request(b"GET", b"/healthz"))
        self.assertIn(b"401 Unauthorized", request(b"GET", b"/api/config"))
        self.assertIn(b"401 Unauthorized", request(b"POST", b"/api/live", b"Origin: https://nav.example\r\n"))
        self.assertIn(b"403 Forbidden", request(b"POST", b"/api/live",
                      b"Origin: http://nav.example\r\nAuthorization: Basic example\r\n"))
        self.assertIn(b"200 OK", request(b"GET", b"/api/config", b"Authorization: Basic example\r\n"))
        workspace.submit.assert_not_called()

    def test_hosted_mock_is_bounded_and_cannot_accept_arbitrary_body(self):
        settings = {"public_origin": "https://nav.example"}
        prefix = (b"POST /api/mock/c HTTP/1.1\r\nHost: nav.example\r\n"
                  b"Origin: https://nav.example\r\n")
        with MOCK_LOCK:
            self.assertIn(b"409 Conflict", self.request(prefix + b"\r\n", **settings)[0])
        with patch("scripts.serve_frontend.execute_mock", return_value={"events": []}) as mock:
            self.assertIn(b"400 Bad Request", self.request(prefix + b"Content-Length: 2\r\n\r\n{}", **settings)[0])
            self.assertIn(b"200 OK", self.request(prefix + b"Content-Length: 0\r\n\r\n", **settings)[0])
            mock.assert_called_once_with("c")

    def test_hosted_mock_case_c_uses_cli_without_provider_credentials(self):
        request = (b"POST /api/mock/c HTTP/1.1\r\nHost: nav.example\r\n"
                   b"Origin: https://nav.example\r\n\r\n")
        response, _ = self.request(request, public_origin="https://nav.example")
        headers, body = response.split(b"\r\n\r\n", 1)
        self.assertIn(b"200 OK", headers)
        payload = json.loads(body)
        self.assertEqual(payload["result"]["status"], "infeasible")
        self.assertTrue(any(event["event"] == "finalized" for event in payload["events"]))

    def test_rejects_untrusted_host_and_cross_origin_mutation(self):
        workspace = Mock()
        for request in (b"GET /api/config HTTP/1.1\r\nHost: wrong.example\r\n\r\n",
                        b"POST /api/live HTTP/1.1\r\nHost: 127.0.0.1:8765\r\n"
                        b"Origin: http://wrong.example\r\n\r\n"):
            response, _ = self.request(request, workspace)
            self.assertIn(b"403 Forbidden", response)
        workspace.submit.assert_not_called()

    def test_request_limits_and_invalid_json_do_not_start_a_job(self):
        workspace = Mock()
        prefix = (b"POST /api/live HTTP/1.1\r\nHost: localhost:8765\r\n"
                  b"Origin: http://localhost:8765\r\nContent-Type: application/json\r\n")
        cases = [
            (b"Content-Length: 8193\r\n\r\n", b"413"),
            (b"Content-Length: 2\r\nContent-Length: 2\r\n\r\n{}", b"400"),
            (b"Content-Length: 2\r\nTransfer-Encoding: chunked\r\n\r\n{}", b"400"),
            (b"Content-Length: 2\r\n\r\n{", b"400"),
            (b"Content-Length: 2502\r\n\r\n" + b"[" * 1251 + b"]" * 1251, b"400"),
        ]
        for body, status in cases:
            with self.subTest(status=status):
                response, _ = self.request(prefix + body, workspace)
                self.assertIn(b" " + status + b" ", response)
        workspace.submit.assert_not_called()

    def test_body_deadline_expires_without_starting_job(self):
        workspace = Mock()
        request = (b"POST /api/live HTTP/1.1\r\nHost: localhost:8765\r\n"
                   b"Origin: http://localhost:8765\r\nContent-Type: application/json\r\n"
                   b"Content-Length: 2\r\n\r\n{}")
        with patch("scripts.serve_frontend.monotonic", side_effect=[0, 6]):
            response, _ = self.request(request, workspace)
        self.assertIn(b"408 Request Timeout", response)
        workspace.submit.assert_not_called()

    def test_connection_cap_drops_work_before_spawning_a_thread(self):
        server = object.__new__(LocalServer)
        server.connections = Mock()
        server.connections.acquire.return_value = False
        server.shutdown_request = Mock()
        request, address = object(), object()
        server.process_request(request, address)
        server.connections.acquire.assert_called_once_with(blocking=False)
        server.shutdown_request.assert_called_once_with(request)
        server.connections.release.assert_not_called()

    def test_session_capabilities_are_omitted_from_access_logs(self):
        browser, job = b"a" * 32, b"b" * 32
        workspace = Mock()
        workspace.status.return_value = {"state": "running", "events": []}
        response, log = self.request(
            b"GET /api/live/" + browser + b"/" + job + b" HTTP/1.1\r\nHost: 127.0.0.1:8765\r\n\r\n",
            workspace,
        )
        self.assertIn(b"200 OK", response)
        self.assertIn(b"Content-Security-Policy:", response)
        self.assertNotIn(browser.decode(), log)
        self.assertNotIn(job.decode(), log)
        workspace.status.assert_called_once_with(browser.decode(), job.decode())

    def test_path_traversal_cannot_select_files_or_session(self):
        workspace = Mock()
        for path in (b"/.env", b"/api/replay/recorded/../.env",
                     b"/api/scene/%2e%2e/a", b"/api/live/../../"):
            response, _ = self.request(
                b"GET " + path + b" HTTP/1.1\r\nHost: localhost:8765\r\n\r\n", workspace,
            )
            self.assertIn(b"404 Not Found", response)
        workspace.scene.assert_not_called()
        workspace.status.assert_not_called()
