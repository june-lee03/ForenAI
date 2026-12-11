import unittest
from unittest.mock import MagicMock, patch

from ai.ai_generator import MAX_RETRIES, generate_scenario
from ai.exceptions import AIGenerationError
from ai.scenario_validator import validate_actions


class TestRetryDiagnostics(unittest.TestCase):
    def test_missing_source_reports_current_paths(self):
        actions = [
            {"id": 1, "action": "create", "path": "work/a.docx", "content": "test"},
            {"id": 2, "action": "copy", "path": "work/a.docx", "destination": "review/b.docx"},
            {"id": 3, "action": "move", "path": "b.docx", "destination": "archive/b.docx"},
        ]
        with self.assertRaises(ValueError) as ctx:
            validate_actions(actions)
        message = str(ctx.exception)
        self.assertIn("작업 ID: 3", message)
        self.assertIn("review/b.docx", message)
        self.assertIn("work/a.docx", message)
        actions[2]["path"] = "review/b.docx"
        self.assertEqual(validate_actions(actions), {1, 2, 3})

    def test_recycle_reports_current_paths(self):
        actions = [
            {"id": 1, "action": "create", "path": "work/a.txt", "content": "test"},
            {"id": 2, "action": "move", "path": "work/a.txt", "destination": "archive/a.txt"},
            {"id": 3, "action": "recycle", "path": "work/a.txt"},
        ]
        with self.assertRaises(ValueError) as ctx:
            validate_actions(actions)
        self.assertIn("작업 ID: 3", str(ctx.exception))
        self.assertIn("archive/a.txt", str(ctx.exception))

    @patch("ai.ai_generator.build_evidence_prompt", return_value="")
    @patch("ai.ai_generator.build_required_evidence_prompt", return_value="")
    @patch("ai.ai_generator.build_difficulty_prompt", return_value="")
    @patch("ai.ai_generator.load_prompt", return_value="test prompt")
    @patch("ai.ai_generator.get_api_config", return_value=("test-key", "https://example.com", "test-model"))
    @patch("ai.ai_generator.OpenAI")
    @patch("ai.ai_generator.request_ai")
    def test_retry_uses_only_latest_failed_response(self, request, client, *_):
        client.return_value = MagicMock()
        request.side_effect = [f"invalid response {i}" for i in range(MAX_RETRIES)]
        with self.assertRaises(AIGenerationError):
            generate_scenario("문서 분석", "easy")
        self.assertEqual(request.call_count, MAX_RETRIES)
        for i, call in enumerate(request.call_args_list):
            messages = call.args[2]
            self.assertEqual(len(messages), 2 if i == 0 else 4)
            if i:
                self.assertEqual(messages[2]["content"], f"invalid response {i-1}")
                self.assertIn("action_id", messages[3]["content"])
