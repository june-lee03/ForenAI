import unittest

from copy import deepcopy
from unittest.mock import patch
from ai.solution_generator import (
    validate_solution_input,
    extract_solution_json,
    validate_solutions,
    merge_solutions,
    generate_solution
)


class TestSolution(unittest.TestCase):

    def setUp(self):

        self.scenario = {
            "case_title": "업무 문서 삭제 사건",
            "description": "업무 문서 삭제 기록을 조사한다.",
            "objective": "삭제된 파일명 확인",
            "difficulty": "easy",
            "questions": [
                {
                    "id": 1,
                    "question": "삭제된 파일의 이름은 무엇인가?",
                    "answer_type": "filename",
                    "action_id": 4
                }
            ]
        }

        self.answer_data = {
            "case_id": "case001",
            "answers": [
                {
                    "question_id": 1,
                    "answer_type": "filename",
                    "expected_value": "report.txt",
                    "evidence_type": "recycle_bin",
                    "evidence_reference": "test/evidence"
                }
            ]
        }

        self.solution_data = {
            "solutions": [
                {
                    "question_id": 1,
                    "solution_steps": [
                        "증거 이미지를 불러온다.",
                        "휴지통 기록을 조사한다.",
                        "원본 파일명을 확인한다."
                    ],
                    "explanation": "휴지통 기록에서 파일명을 확인한다.",
                    "learning_point": "휴지통 메타데이터 분석",
                    "limitations": "삭제 의도는 확인할 수 없다."
                }
            ]
        }

    # 정상 입력 검증
    def test_valid_input(self):

        self.assertTrue(
            validate_solution_input(
                self.scenario,
                self.answer_data
            )
        )

    # 문제와 정답 ID 불일치
    def test_invalid_question_id(self):

        self.answer_data["answers"][0]["question_id"] = 2

        with self.assertRaises(ValueError):

            validate_solution_input(
                self.scenario,
                self.answer_data
            )

    # 증거 정보 누락
    def test_missing_evidence(self):

        del self.answer_data["answers"][0]["evidence_reference"]

        with self.assertRaises(ValueError):

            validate_solution_input(
                self.scenario,
                self.answer_data
            )

    # 정답 유형 불일치
    def test_wrong_answer_type(self):

        self.answer_data["answers"][0]["answer_type"] = "timestamp"

        with self.assertRaises(ValueError):

            validate_solution_input(
                self.scenario,
                self.answer_data
            )

    # 정답 데이터 누락
    def test_empty_answers(self):

        self.answer_data["answers"] = []

        with self.assertRaises(ValueError):

            validate_solution_input(
                self.scenario,
                self.answer_data
            )

    # JSON 추출
    def test_extract_json(self):

        result = extract_solution_json(
            '{"solutions": []}'
        )

        self.assertEqual(result, {"solutions": []})

    # 마크다운이 포함된 JSON 추출
    def test_extract_markdown_json(self):

        text = '```json\n{"solutions": []}\n```'

        result = extract_solution_json(text)

        self.assertEqual(result, {"solutions": []})

    # 잘못된 JSON 차단
    def test_invalid_json(self):

        with self.assertRaises(ValueError):

            extract_solution_json("잘못된 응답")

    # 정상 풀이 검증
    def test_valid_solution(self):

        result = validate_solutions(
            self.solution_data,
            self.answer_data
        )

        self.assertEqual(result, self.solution_data)

    # 풀이 단계 부족
    def test_insufficient_steps(self):

        self.solution_data["solutions"][0]["solution_steps"] = [
            "증거를 조사한다."
        ]

        with self.assertRaises(ValueError):

            validate_solutions(
                self.solution_data,
                self.answer_data
            )

    # 풀이 단계 초과
    def test_excessive_steps(self):

        self.solution_data["solutions"][0]["solution_steps"] = [
            f"풀이 단계 {i}" for i in range(7)
        ]

        with self.assertRaises(ValueError):

            validate_solutions(
                self.solution_data,
                self.answer_data
            )

    # 해설 필드 누락
    def test_missing_explanation(self):

        del self.solution_data["solutions"][0]["explanation"]

        with self.assertRaises(ValueError):

            validate_solutions(
                self.solution_data,
                self.answer_data
            )

    # 빈 학습 개념 차단
    def test_empty_learning_point(self):

        self.solution_data["solutions"][0]["learning_point"] = ""

        with self.assertRaises(ValueError):

            validate_solutions(
                self.solution_data,
                self.answer_data
            )

    # 중복 풀이 차단
    def test_duplicate_solution(self):

        self.solution_data["solutions"].append(
            deepcopy(self.solution_data["solutions"][0])
        )

        with self.assertRaises(ValueError):

            validate_solutions(
                self.solution_data,
                self.answer_data
            )

    # 정답 변경 시도 차단
    def test_unexpected_answer_field(self):

        self.solution_data["solutions"][0]["expected_value"] = (
            "wrong.txt"
        )

        with self.assertRaises(ValueError):

            validate_solutions(
                self.solution_data,
                self.answer_data
            )

    # 풀이 병합 확인
    def test_merge_solutions(self):

        result = merge_solutions(
            self.answer_data,
            self.solution_data
        )

        answer = result["answers"][0]

        self.assertIn("solution_steps", answer)
        self.assertIn("explanation", answer)
        self.assertIn("learning_point", answer)
        self.assertIn("limitations", answer)

    # 기존 정답 및 증거 유지
    def test_original_answer_preserved(self):

        original = deepcopy(self.answer_data)

        result = merge_solutions(
            self.answer_data,
            self.solution_data
        )

        for key, value in original["answers"][0].items():

            self.assertEqual(
                result["answers"][0][key],
                value
            )

        self.assertEqual(self.answer_data, original)

    # API 호출 없이 전체 풀이 생성 과정 테스트
    @patch("ai.solution_generator.request_ai")
    @patch("ai.solution_generator.OpenAI")
    @patch("ai.solution_generator.get_api_config")
    def test_generate_solution(
        self,
        mock_config,
        mock_client,
        mock_request
    ):

        import json

        mock_config.return_value = (
            "test-key",
            "https://example.com",
            "test-model"
        )

        mock_request.return_value = json.dumps(
            self.solution_data,
            ensure_ascii=False
        )

        result = generate_solution(
            self.scenario,
            self.answer_data
        )

        self.assertEqual(
            result["answers"][0]["expected_value"],
            "report.txt"
        )

        self.assertIn(
            "solution_steps",
            result["answers"][0]
        )

        mock_request.assert_called_once()


if __name__ == "__main__":
    unittest.main()