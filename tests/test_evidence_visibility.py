import unittest

from ai.evidence_visibility_validator import (
    validate_evidence_visibility
)


class TestEvidenceVisibility(unittest.TestCase):

    def make_scenario(self):

        return {
            "actions": [
                {
                    "id": 1,
                    "action": "create",
                    "path": "documents/report.pdf"
                },
                {
                    "id": 2,
                    "action": "copy",
                    "path": "documents/report.pdf",
                    "destination": "backup/report.pdf"
                },
                {
                    "id": 3,
                    "action": "move",
                    "path": "backup/report.pdf",
                    "destination": "archive/report.pdf"
                },
                {
                    "id": 4,
                    "action": "rename",
                    "path": "archive/report.pdf",
                    "destination": "archive/final.pdf"
                },
                {
                    "id": 5,
                    "action": "recycle",
                    "path": "documents/report.pdf"
                }
            ],
            "questions": []
        }

    def make_question(self, action_id, answer_type):

        return {
            "id": 1,
            "action_id": action_id,
            "answer_type": answer_type
        }

    def test_final_filename(self):

        scenario = self.make_scenario()

        scenario["questions"] = [
            self.make_question(4, "filename")
        ]

        validate_evidence_visibility(scenario)

    def test_final_filepath(self):

        scenario = self.make_scenario()

        scenario["questions"] = [
            self.make_question(4, "filepath")
        ]

        validate_evidence_visibility(scenario)

    def test_intermediate_filepath(self):

        scenario = self.make_scenario()

        scenario["questions"] = [
            self.make_question(2, "filepath")
        ]

        with self.assertRaises(ValueError):
            validate_evidence_visibility(scenario)

    def test_intermediate_filename(self):

        scenario = self.make_scenario()

        scenario["questions"] = [
            self.make_question(3, "filename")
        ]

        with self.assertRaises(ValueError):
            validate_evidence_visibility(scenario)

    def test_recycled_file(self):

        scenario = self.make_scenario()

        scenario["questions"] = [
            self.make_question(5, "filename")
        ]

        validate_evidence_visibility(scenario)

    def test_recycled_filepath(self):

        scenario = self.make_scenario()

        scenario["questions"] = [
            self.make_question(5, "filepath")
        ]

        validate_evidence_visibility(scenario)

    def test_recycled_timestamp(self):

        scenario = self.make_scenario()

        scenario["questions"] = [
            self.make_question(5, "timestamp")
        ]

        validate_evidence_visibility(scenario)

    def test_removed_original(self):

        scenario = self.make_scenario()

        scenario["questions"] = [
            self.make_question(1, "filepath")
        ]

        with self.assertRaises(ValueError):
            validate_evidence_visibility(scenario)

    def test_active_created_file(self):

        scenario = self.make_scenario()

        scenario["actions"] = scenario["actions"][:1]

        scenario["questions"] = [
            self.make_question(1, "filename")
        ]

        validate_evidence_visibility(scenario)

    def test_active_creation_timestamp(self):

        scenario = self.make_scenario()

        scenario["actions"] = scenario["actions"][:1]

        scenario["questions"] = [
            self.make_question(1, "timestamp")
        ]

        validate_evidence_visibility(scenario)


if __name__ == "__main__":
    unittest.main()