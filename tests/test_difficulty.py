import unittest

from ai.difficulty_generator import (
    get_difficulty_rules,
    validate_difficulty,
    build_difficulty_prompt
)


class TestDifficulty(unittest.TestCase):

    # 테스트용 사건 데이터 생성
    def make_scenario(self, difficulty):

        rules = get_difficulty_rules(difficulty)
        actions = []
        questions = []

        # 초기 파일 생성
        for i in range(rules["file_count"]):

            actions.append({
                "id": i + 1,
                "action": "create",
                "path": f"file_{i + 1}.txt",
                "content": f"테스트 문서 {i + 1}"
            })

        # 파일 작업 추가
        def add_action(action, path, destination=None):

            data = {
                "id": len(actions) + 1,
                "action": action,
                "path": path
            }

            if destination is not None:
                data["destination"] = destination

            actions.append(data)

            return data["id"]

        # 실습 문제 추가
        def add_question(question, answer_type, action_id):

            questions.append({
                "id": len(questions) + 1,
                "question": question,
                "answer_type": answer_type,
                "action_id": action_id
            })

        # 초급 시나리오
        if difficulty == "easy":

            recycle_id = add_action(
                "recycle", "file_1.txt"
            )

            add_question(
                "삭제된 파일명은 무엇인가?",
                "filename",
                recycle_id
            )

            add_question(
                "휴지통 이동 시각은 언제인가?",
                "timestamp",
                recycle_id
            )

        # 중급 시나리오
        elif difficulty == "medium":

            copy_id = add_action(
                "copy",
                "file_1.txt",
                "backup/file_1.txt"
            )

            recycle_id = add_action(
                "recycle", "file_1.txt"
            )

            # 무관한 정상 작업
            add_action(
                "copy",
                "file_2.txt",
                "archive/file_2.txt"
            )

            add_question(
                "삭제된 원본 파일명은 무엇인가?",
                "filename",
                recycle_id
            )

            add_question(
                "휴지통 이동 시각은 언제인가?",
                "timestamp",
                recycle_id
            )

            add_question(
                "복사본의 경로는 무엇인가?",
                "filepath",
                copy_id
            )

        # 고급 시나리오
        elif difficulty == "hard":

            add_action(
                "copy",
                "file_1.txt",
                "temp/file_1.txt"
            )

            add_action(
                "move",
                "temp/file_1.txt",
                "backup/file_1.txt"
            )

            rename_id = add_action(
                "rename",
                "backup/file_1.txt",
                "backup/document.txt"
            )

            recycle_id = add_action(
                "recycle", "file_1.txt"
            )

            # 무관한 정상 작업 3개
            add_action(
                "copy",
                "file_2.txt",
                "archive/file_2.txt"
            )

            add_action(
                "move",
                "file_3.txt",
                "archive/file_3.txt"
            )

            add_action(
                "recycle",
                "file_4.txt"
            )

            add_question(
                "삭제된 핵심 문서의 이름은 무엇인가?",
                "filename",
                recycle_id
            )

            add_question(
                "핵심 문서의 휴지통 이동 시각은 언제인가?",
                "timestamp",
                recycle_id
            )

            add_question(
                "삭제 전 원본 문서의 경로는 무엇인가?",
                "filepath",
                recycle_id
            )

            add_question(
                "핵심 문서 복사본의 최종 경로는 무엇인가?",
                "filepath",
                rename_id
            )

        return {
            "case_title": "난이도 테스트 사건",
            "description": "난이도 검증용 사건",
            "objective": "파일 작업 기록 분석",
            "difficulty": difficulty,
            "actions": actions,
            "questions": questions
        }

    # 초급 설정 검사
    def test_easy_rules(self):

        rules = get_difficulty_rules("easy")

        self.assertEqual(rules["file_count"], 3)
        self.assertEqual(rules["min_actions"], 4)
        self.assertEqual(rules["max_actions"], 5)
        self.assertEqual(rules["question_count"], 2)

    # 중급 설정 검사
    def test_medium_rules(self):

        rules = get_difficulty_rules("medium")

        self.assertEqual(rules["file_count"], 5)
        self.assertEqual(rules["min_actions"], 8)
        self.assertEqual(rules["max_actions"], 10)
        self.assertEqual(rules["question_count"], 3)

    # 고급 설정 검사
    def test_hard_rules(self):

        rules = get_difficulty_rules("hard")

        self.assertEqual(rules["file_count"], 7)
        self.assertEqual(rules["min_actions"], 13)
        self.assertEqual(rules["max_actions"], 15)
        self.assertEqual(rules["question_count"], 4)

    # 잘못된 난이도
    def test_invalid_difficulty(self):

        with self.assertRaises(ValueError):

            get_difficulty_rules("expert")

    # 초급 검증
    def test_valid_easy(self):

        scenario = self.make_scenario("easy")

        self.assertEqual(
            validate_difficulty(scenario, "easy"),
            scenario
        )

    # 중급 검증
    def test_valid_medium(self):

        scenario = self.make_scenario("medium")

        self.assertEqual(
            validate_difficulty(scenario, "medium"),
            scenario
        )

    # 고급 검증
    def test_valid_hard(self):

        scenario = self.make_scenario("hard")

        self.assertEqual(
            validate_difficulty(scenario, "hard"),
            scenario
        )

    # 생성 파일 수 부족
    def test_invalid_file_count(self):

        scenario = self.make_scenario("easy")
        scenario["actions"].pop(0)

        with self.assertRaises(ValueError):

            validate_difficulty(scenario, "easy")

    # 전체 작업 수 부족
    def test_too_few_actions(self):

        scenario = self.make_scenario("medium")

        scenario["actions"] = scenario["actions"][:6]

        with self.assertRaisesRegex(
            ValueError, "전체 작업 수"
        ):

            validate_difficulty(scenario, "medium")

    # 전체 작업 수 초과
    def test_too_many_actions(self):

        scenario = self.make_scenario("easy")

        for i in range(3):

            scenario["actions"].append({
                "id": 100 + i,
                "action": "copy",
                "path": "file_2.txt",
                "destination": f"copy_{i}.txt"
            })

        with self.assertRaises(ValueError):

            validate_difficulty(scenario, "easy")

    # 실습 문제 수 부족
    def test_invalid_question_count(self):

        scenario = self.make_scenario("hard")
        scenario["questions"].pop()

        with self.assertRaises(ValueError):

            validate_difficulty(scenario, "hard")

    # 난이도 불일치
    def test_difficulty_mismatch(self):

        scenario = self.make_scenario("easy")

        with self.assertRaises(ValueError):

            validate_difficulty(scenario, "hard")

    # 난이도 프롬프트 확인
    def test_difficulty_prompt(self):

        for difficulty in ["easy", "medium", "hard"]:

            with self.subTest(difficulty=difficulty):

                prompt = build_difficulty_prompt(difficulty)

                self.assertIn(difficulty, prompt)
                self.assertIn("파일 생성", prompt)
                self.assertIn("전체 작업", prompt)
                self.assertIn("실습 문제", prompt)

    # 원본 난이도 설정 보호
    def test_rules_copy(self):

        rules = get_difficulty_rules("easy")
        rules["file_count"] = 999

        original = get_difficulty_rules("easy")

        self.assertEqual(original["file_count"], 3)

    # 서로 다른 원본 파일 참조 차단
    def test_unrelated_questions(self):

        scenario = self.make_scenario("medium")

        scenario["questions"][-1]["action_id"] = 8

        with self.assertRaisesRegex(
            ValueError, "동일한 핵심 원본"
        ):

            validate_difficulty(scenario, "medium")

    # 무관한 정상 작업 부족
    def test_insufficient_noise(self):

        scenario = self.make_scenario("medium")

        # 전체 작업 수는 유지하고 방해 작업만 핵심 작업으로 교체
        scenario["actions"][-1] = {
            "id": 8,
            "action": "copy",
            "path": "backup/file_1.txt",
            "destination": "archive/core_copy.txt"
        }

        with self.assertRaisesRegex(
            ValueError, "무관한 작업"
        ):

            validate_difficulty(scenario, "medium")

    # 무관한 정상 작업 초과
    def test_excessive_noise(self):

        scenario = self.make_scenario("medium")

        for i in range(2):

            scenario["actions"].append({
                "id": 9 + i,
                "action": "copy",
                "path": "file_3.txt",
                "destination": f"archive/extra_{i}.txt"
            })

        with self.assertRaisesRegex(
            ValueError, "무관한 작업"
        ):

            validate_difficulty(scenario, "medium")

    # 핵심 작업 수 부족
    def test_insufficient_core_actions(self):

        scenario = self.make_scenario("medium")

        # 전체 작업 수는 유지하고 핵심 복사 작업만 일반 작업으로 교체
        scenario["actions"][5] = {
            "id": 6,
            "action": "copy",
            "path": "file_3.txt",
            "destination": "archive/file_3.txt"
        }

        for question in scenario["questions"]:

            question["action_id"] = 7

        with self.assertRaisesRegex(
            ValueError, "핵심 파일 관련 작업"
        ):

            validate_difficulty(scenario, "medium")

    # 핵심 작업 종류 부족
    def test_insufficient_core_types(self):

        scenario = self.make_scenario("medium")

        scenario["actions"][6] = {
            "id": 7,
            "action": "copy",
            "path": "file_1.txt",
            "destination": "backup/second.txt"
        }

        with self.assertRaisesRegex(
            ValueError, "핵심 작업 종류"
        ):

            validate_difficulty(scenario, "medium")

    # 하나의 핵심 작업에만 문제 집중
    def test_insufficient_question_actions(self):

        scenario = self.make_scenario("medium")

        for question in scenario["questions"]:

            question["action_id"] = 7

        with self.assertRaisesRegex(
            ValueError, "최소 2개의 서로 다른"
        ):

            validate_difficulty(scenario, "medium")


if __name__ == "__main__":
    unittest.main()