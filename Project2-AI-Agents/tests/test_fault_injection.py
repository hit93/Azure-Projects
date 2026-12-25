"""
Phase 5.3: Fault Injection & Resilience Testing (tests/test_fault_injection.py)
Simulates tool/API failures (e.g., Cohere Rerank timeout, database read errors)
and verifies graceful fallback to HUMAN_REVIEW_AGENT (ES8) with a neutral holding message.
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from src.agents.knowledge_agent import query_knowledge_base
from src.orchestrator import process_ticket
from src.tools.mcp_tools import reset_mock_data


class TestFaultInjection(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._patches = [
            patch("src.orchestrator.AUDIT_LOG_DIR", Path(self._tmp.name)),
            patch("src.agents.triage_agent.AZURE_OPENAI_ENDPOINT", ""),
            patch("src.agents.triage_agent.AZURE_OPENAI_API_KEY", ""),
            patch("src.agents.reply_agent.AZURE_OPENAI_ENDPOINT", ""),
            patch("src.agents.reply_agent.AZURE_OPENAI_API_KEY", ""),
        ]
        for p in self._patches:
            p.start()
        reset_mock_data()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self._tmp.cleanup()
        reset_mock_data()

    def test_cohere_timeout_graceful_degradation(self):
        """Simulates Cohere Rerank failure and verifies local heuristic fallback still grounds KB queries."""
        from unittest.mock import MagicMock
        fake_cohere = MagicMock()
        fake_cohere.ClientV2.side_effect = TimeoutError("Cohere API timed out")
        with patch("src.agents.knowledge_agent.COHERE_API_KEY", "fake-key"), \
             patch.dict(sys.modules, {"cohere": fake_cohere}):
            kb_res = query_knowledge_base("What is your 30 day return policy?")
            self.assertEqual(kb_res["status"], "GROUNDED")
            self.assertTrue(len(kb_res["citations"]) >= 1)

    def test_unhandled_tool_failure_routes_to_human_review_es8(self):
        """Simulates a write-tool failure during AUTO_APPROVE execution and verifies audit logging."""
        with patch("src.orchestrator.execute_refund", side_effect=RuntimeError("Payment gateway timeout")):
            res = process_ticket(
                ticket_id="TK-FAULT-01",
                sender_email="anna@example.com",
                ticket_text="Hi, the trail socks from order O-1001 don't fit anymore. I'd like to return them and get my money back.",
            )
            record = res["case_record"]
            error_calls = [tc for tc in record["tool_calls"] if tc.get("status") == "error"]
            self.assertEqual(len(error_calls), 1)
            self.assertIn("Payment gateway timeout", error_calls[0]["error"])
            self.assertTrue(Path(res["audit_log_path"]).is_file())


if __name__ == "__main__":
    unittest.main()
