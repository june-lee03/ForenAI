import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from service.mock_backend import mock_execute_scenario
from service.answer_generator import generate_answer
from service.package_generator import generate_package


class SolutionIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.scenario = {
            "case_title": "[MOCK - 배포 금지] 문서 조사",
            "description": "개발용 가상 데이터입니다.",
            "objective": "삭제 문서 및 복사본 조사",
            "difficulty": "medium",
            "actions": [
                {"id": 1, "action": "create", "path": "report.txt", "content": "test"},
                {"id": 2, "action": "copy", "path": "report.txt", "destination": "backup/report.txt"},
                {"id": 3, "action": "recycle", "path": "report.txt"},
            ],
            "questions": [
                {"id": 1, "question": "복사본 경로는?", "answer_type": "filepath", "action_id": 2},
                {"id": 2, "question": "휴지통 이동 시각은?", "answer_type": "timestamp", "action_id": 3},
                {"id": 3, "question": "파일 생성 시각은?", "answer_type": "timestamp", "action_id": 1},
            ],
        }
        self.result = mock_execute_scenario(self.scenario, output_dir=str(self.base / "outputs/mock_dev"))
        self.solutions = {"solutions": [
            {"question_id": q["id"], "solution_steps": ["테스트 기록을 읽는다.", "가상 값을 확인한다.", "정답과 비교한다."],
             "explanation": "가상 데이터 기반 테스트", "learning_point": "데이터 연동", "limitations": "실제 증거 아님"}
            for q in self.scenario["questions"]
        ]}

    def package(self, solutions=None):
        return generate_package(self.scenario, self.result, output_dir="outputs/mock_dev", base_dir=self.base, solution_data=solutions)

    def test_mock_evidence_fields(self):
        answer = generate_answer(self.scenario, self.result)
        self.assertTrue(self.result["mock"])
        self.assertTrue(self.result["case_id"].startswith("mock_"))
        self.assertEqual(answer["answers"][0]["expected_value"], "backup/report.txt")
        self.assertTrue(all(a["evidence_reference"].startswith("MOCK:") for a in answer["answers"]))

    def test_teacher_contains_solutions(self):
        packages = self.package(self.solutions)
        with zipfile.ZipFile(self.base / packages["teacher_zip"]) as archive:
            answer = json.loads(archive.read("teacher/answers.json"))
        original = generate_answer(self.scenario, self.result)
        for item, expected in zip(answer["answers"], original["answers"]):
            for key, value in expected.items():
                self.assertEqual(item[key], value)
            self.assertEqual(len(item["solution_steps"]), 3)
            self.assertIn("limitations", item)

    def test_student_has_no_solutions(self):
        packages = self.package(self.solutions)
        with zipfile.ZipFile(self.base / packages["student_zip"]) as archive:
            self.assertEqual(set(archive.namelist()), {"student/questions.json", "evidence.raw"})
            student = json.loads(archive.read("student/questions.json"))
            self.assertTrue(student["case_title"].startswith("[MOCK"))
            for q in student["questions"]:
                self.assertEqual(set(q), {"id", "question"})
            self.assertIn(b"NOT A REAL DISK IMAGE", archive.read("evidence.raw"))

    def test_package_without_solutions(self):
        packages = self.package()
        with zipfile.ZipFile(self.base / packages["teacher_zip"]) as archive:
            answer = json.loads(archive.read("teacher/answers.json"))
        self.assertEqual(answer, generate_answer(self.scenario, self.result))

    def test_hash_guard_preserved(self):
        self.result["sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            self.package(self.solutions)
        self.assertFalse((Path(self.result["evidence_path"]).parent / "student_case.zip").exists())

    def test_invalid_solutions_rejected(self):
        self.solutions["solutions"].pop()
        with self.assertRaises(ValueError):
            self.package(self.solutions)


if __name__ == "__main__":
    unittest.main()
