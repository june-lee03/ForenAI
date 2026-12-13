import json
import unittest
from copy import deepcopy
from unittest.mock import patch

from ai.question_validator import (
    action_file_roles, normalize_questions, is_valid_question_text,
)
from ai.question_planner import apply_question_wording
from ai.solution_generator import (
    build_solution_action_context, validate_solution_meaning, generate_solution,
)


class TestQuestionSolutionSemantics(unittest.TestCase):
    def setUp(self):
        self.actions = [
            dict(id=1, action='create', path='work/core.txt', content='cinder-lantern'),
            dict(id=2, action='copy', path='work/core.txt', destination='work/copy.txt'),
            dict(id=3, action='move', path='work/copy.txt', destination='archive/copy.txt'),
            dict(id=4, action='rename', path='archive/copy.txt', destination='archive/final.txt'),
            dict(id=5, action='recycle', path='work/core.txt'),
            dict(id=6, action='recycle', path='archive/final.txt'),
        ]
        self.s = dict(actions=self.actions, questions=[dict(id=1, action_id=5, answer_type='filename', question='cinder-lantern 원본 문서가 휴지통으로 이동되기 전의 파일명은 무엇인가?')])
        self.a = dict(case_id='case_test', answers=[dict(question_id=1, answer_type='filename', expected_value='core.txt', evidence_type='recycle_bin', evidence_reference='.Trash-0/info/core.txt.trashinfo')])
        self.good = dict(solutions=[dict(question_id=1, solution_steps=['휴지통 관련 기록을 확인한다.', 'cinder-lantern 관련 파일을 식별한다.', '원래 파일명을 기록한다.'], explanation='원본 문서가 휴지통으로 이동되기 전 파일명은 core.txt이다.', learning_point='휴지통 메타데이터', limitations='실제 외부 전송은 단정할 수 없다.')])

    def test_role_survives_move_and_rename(self):
        self.assertEqual(action_file_roles(self.actions), {1:'original', 2:'copy', 3:'copy', 4:'copy', 5:'original', 6:'copy'})

    def test_compound_question_rejected(self):
        text = '합성 메신저 기록에 나온 cinder-lantern 키워드와 기밀 검토 항목이 실제로 포함된 원본 문서는 무엇이며, 그 원본 문서가 휴지통으로 이동된 시각은 언제인가?'
        self.assertFalse(is_valid_question_text(text, 'recycle', 'timestamp'))
        self.s['questions'][0].update(answer_type='timestamp', question=text)
        with self.assertRaisesRegex(ValueError, '하나의 정답'):
            normalize_questions(self.s)

    def test_original_recycle_wrong_role_rejected(self):
        self.s['questions'][0]['question'] = 'cinder-lantern 검토본의 복사본이 휴지통으로 이동되기 전의 파일명은 무엇인가?'
        with self.assertRaisesRegex(ValueError, '원본'):
            normalize_questions(self.s)

    def test_copy_recycle_wrong_role_rejected(self):
        self.s['questions'][0]['action_id'] = 6
        with self.assertRaisesRegex(ValueError, '복사본'):
            normalize_questions(self.s)

    def test_valid_clues_preserved(self):
        before = deepcopy(self.s)
        self.assertEqual(normalize_questions(self.s), before)
        self.s['questions'][0].update(action_id=6, question='cinder-lantern 복사본이 휴지통으로 이동되기 전 원래 파일명은 무엇인가?')
        before = deepcopy(self.s)
        self.assertEqual(normalize_questions(self.s), before)

    def test_valid_timestamp_with_clue_preserved(self):
        text = '합성 메신저 기록의 cinder-lantern 키워드와 기밀 검토 항목이 포함된 원본 문서가 휴지통으로 이동된 시각은 언제인가?'
        self.s['questions'][0].update(answer_type='timestamp', question=text)
        self.assertEqual(normalize_questions(self.s)['questions'][0]['question'], text)

    def test_repair_path_checks_role(self):
        slots = [dict(id=1, action_id=5, answer_type='filename')]
        payload = dict(questions=[dict(id=1, question='cinder-lantern 복사본이 휴지통으로 이동되기 전의 파일명은 무엇인가?')])
        with self.assertRaisesRegex(ValueError, '원본'):
            apply_question_wording(self.s, slots, payload)

    def test_solution_context_and_contradiction(self):
        context = build_solution_action_context(self.s)
        self.assertEqual(context[0]['planned_file_role'], 'original')
        self.assertEqual(context[0]['planned_action'], 'recycle')
        self.assertEqual(validate_solution_meaning(self.good, self.a, context), self.good)
        bad = deepcopy(self.good)
        bad['solutions'][0]['explanation'] = 'cinder-lantern 검토본의 복사본이 휴지통으로 이동되기 전 파일명은 core.txt이다.'
        with self.assertRaisesRegex(ValueError, '원본'):
            validate_solution_meaning(bad, self.a, context)

    @patch('ai.solution_generator.get_api_config', return_value=('key','https://example.com','model'))
    @patch('ai.solution_generator.OpenAI')
    @patch('ai.solution_generator.request_ai')
    def test_solution_retries_preserving_answer(self, request, client, config):
        bad = deepcopy(self.good)
        bad['solutions'][0]['explanation'] = '복사본이 휴지통으로 이동되기 전 파일명은 core.txt이다.'
        request.side_effect = [json.dumps(bad), json.dumps(self.good)]
        original = deepcopy(self.a)
        result = generate_solution(self.s, self.a)
        self.assertEqual(request.call_count, 2)
        self.assertIn('planned_question_actions', request.call_args_list[0].args[2][1]['content'])
        self.assertEqual(self.a, original)
        for key, value in original['answers'][0].items():
            self.assertEqual(result['answers'][0][key], value)

if __name__ == '__main__':
    unittest.main()
