import json
import os
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

from scripts.mock_workflows import WORKFLOWS, script_document
from scripts.serve_frontend import Workspace


class FrontendWorkspaceTests(unittest.TestCase):
    def test_production_cli_session_and_polling_with_offline_provider(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "mock.json"
            env = {key: value for key, value in os.environ.items() if not key.startswith("LLM_")}
            env.update(LLM_PROVIDER="mock", LLM_MOCK_SCRIPT=str(script))
            workspace = Workspace(directory, env)
            browser = "a" * 32
            for index in (0, 1, 2):
                _, _, request, turns = WORKFLOWS[index]
                script.write_text(json.dumps(script_document(turns)))
                identifier = workspace.submit(browser, "a", request)
                workspace.worker.join(20)
                self.assertFalse(workspace.worker.is_alive())
                status = workspace.status(browser, identifier)
                self.assertEqual(status["state"], "finished")
                self.assertEqual(status["result"]["request"], request)
                self.assertEqual(status["result"]["status"], "ok")
                self.assertTrue(any(e["event"] == "tool_requested" for e in status["events"]))
                self.assertIsNone(workspace.status("b" * 32, identifier))
            self.assertEqual(status["scene"]["max_altitude"], 4)
            self.assertEqual(status["scene"]["preference"], "clearance")
            self.assertEqual([o["id"] for o in status["scene"]["obstacles"]], ["O1", "O2"])

    def test_duplicate_submission_rejected_until_job_finishes(self):
        entered, release = Event(), Event()
        with tempfile.TemporaryDirectory() as directory:
            workspace = Workspace(directory, {})
            with patch.object(workspace, "execute", side_effect=lambda *_: (
                entered.set(), release.wait(5)
            )):
                workspace.submit("a" * 32, "a", "First")
                try:
                    self.assertTrue(entered.wait(5))
                    self.assertIsNone(workspace.submit("a" * 32, "a", "Duplicate"))
                finally:
                    release.set()
                    workspace.worker.join(5)
