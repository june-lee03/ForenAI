import unittest

from unittest.mock import patch

from ai.scenario_templates import (
    SCENARIO_TEMPLATES,
    get_scenario_template,
    list_scenario_types,
    build_template_prompt
)


class TestScenarioTemplates(unittest.TestCase):

    def test_template_count(self):
        self.assertEqual(
            len(SCENARIO_TEMPLATES), 4
        )

    def test_list_scenario_types(self):
        result = list_scenario_types()

        self.assertEqual(len(result), 4)

        ids = [item["id"] for item in result]

        self.assertIn("information_leak", ids)
        self.assertIn("file_deletion", ids)
        self.assertIn("web_transfer", ids)
        self.assertIn("messenger_leak", ids)

    def test_required_fields(self):

        required = {
            "name",
            "description",
            "objective",
            "keywords",
            "evidence_types",
            "analysis_methods"
        }

        for scenario_type in SCENARIO_TEMPLATES:

            with self.subTest(
                scenario_type=scenario_type
            ):

                template = get_scenario_template(
                    scenario_type
                )

                self.assertTrue(
                    required.issubset(template)
                )

    def test_invalid_scenario_type(self):

        with self.assertRaises(ValueError):
            get_scenario_template("unknown")

    def test_template_copy(self):

        template = get_scenario_template(
            "information_leak"
        )

        template["keywords"].append("TEST")

        original = get_scenario_template(
            "information_leak"
        )

        self.assertNotIn(
            "TEST", original["keywords"]
        )

    def test_build_template_prompt(self):

        for scenario_type in SCENARIO_TEMPLATES:

            with self.subTest(
                scenario_type=scenario_type
            ):

                template = get_scenario_template(
                    scenario_type
                )

                prompt = build_template_prompt(
                    scenario_type
                )

                self.assertIn(
                    template["name"], prompt
                )

                self.assertIn(
                    "[기본 학습 목표]", prompt
                )

                self.assertIn(
                    "[목표 분석 방법]", prompt
                )

                self.assertIn(
                    "[이 사건에서 권장하는 증거 형식]",
                    prompt
                )

    def test_txt_only_objective(self):

        with patch(
            "ai.evidence_formats.SUPPORTED_EXTENSIONS",
            frozenset({".txt"})
        ):

            web_prompt = build_template_prompt(
                "web_transfer"
            )

            messenger_prompt = build_template_prompt(
                "messenger_leak"
            )

            self.assertIn(
                "외부 공유 준비와 관련된 문서의 내용",
                web_prompt
            )

            self.assertIn(
                "외부 공유 대상으로 의심되는 문서와 사본",
                messenger_prompt
            )

            self.assertIn(".txt", web_prompt)
            self.assertIn(".txt", messenger_prompt)

    def test_invalid_template_prompt(self):

        with self.assertRaises(ValueError):
            build_template_prompt("unknown")


if __name__ == "__main__":
    unittest.main()