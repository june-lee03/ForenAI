import unittest
import json

from unittest.mock import patch

from ai.scenario_evidence_validator import (
    validate_scenario_evidence,
    build_required_evidence_prompt
)


class TestScenarioEvidenceValidator(unittest.TestCase):

    def create_file(self, path, content="테스트 문서"):
        return {
            "action": "create",
            "path": path,
            "content": content
        }

    def test_information_leak_valid(self):
        scenario = {
            "actions": [
                self.create_file("contract.pdf"),
                self.create_file("report.docx")
            ]
        }

        validate_scenario_evidence(
            scenario, "information_leak"
        )

    def test_information_leak_invalid(self):
        scenario = {
            "actions": [
                self.create_file("contract.pdf"),
                self.create_file("report.pdf")
            ]
        }

        with self.assertRaises(ValueError):
            validate_scenario_evidence(
                scenario, "information_leak"
            )

    def test_file_deletion_valid(self):
        scenario = {
            "actions": [
                self.create_file("report.docx"),
                {
                    "action": "recycle",
                    "path": "report.docx"
                }
            ]
        }

        validate_scenario_evidence(
            scenario, "file_deletion"
        )

    def test_file_deletion_invalid(self):
        scenario = {
            "actions": [
                self.create_file("report.docx")
            ]
        }

        with self.assertRaises(ValueError):
            validate_scenario_evidence(
                scenario, "file_deletion"
            )

    def test_web_transfer_valid(self):
        content = json.dumps({
            "table": "browser_history",
            "records": [
                {"url": "https://example.com"}
            ]
        })

        scenario = {
            "actions": [
                self.create_file("history.db", content),
                self.create_file("contract.pdf")
            ]
        }

        validate_scenario_evidence(
            scenario, "web_transfer"
        )

    def test_web_transfer_invalid(self):
        scenario = {
            "actions": [
                self.create_file("contract.pdf")
            ]
        }

        with self.assertRaises(ValueError):
            validate_scenario_evidence(
                scenario, "web_transfer"
            )

    def test_messenger_leak_valid(self):
        content = json.dumps({
            "table": "messenger_messages",
            "records": [
                {"message": "업무 문서 공유"}
            ]
        })

        scenario = {
            "actions": [
                self.create_file("messages.db", content),
                self.create_file("report.docx")
            ]
        }

        validate_scenario_evidence(
            scenario, "messenger_leak"
        )

    def test_messenger_leak_invalid(self):
        content = json.dumps({
            "table": "browser_history",
            "records": [
                {"url": "https://example.com"}
            ]
        })

        scenario = {
            "actions": [
                self.create_file("history.db", content),
                self.create_file("report.docx")
            ]
        }

        with self.assertRaises(ValueError):
            validate_scenario_evidence(
                scenario, "messenger_leak"
            )

    def test_default_scenario(self):
        scenario = {"actions": []}

        self.assertEqual(
            validate_scenario_evidence(scenario, None),
            scenario
        )

    def test_required_prompt(self):
        self.assertIn(
            "browser_history",
            build_required_evidence_prompt(
                "web_transfer"
            )
        )

    def test_txt_only_mode(self):
        with patch(
            "ai.evidence_formats.SUPPORTED_EXTENSIONS",
            frozenset({".txt"})
        ):
            scenario = {
                "actions": [
                    self.create_file("report.txt")
                ]
            }

            validate_scenario_evidence(
                scenario, "web_transfer"
            )


if __name__ == "__main__":
    unittest.main()