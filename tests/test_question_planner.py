import json
import unittest
from copy import deepcopy
from unittest.mock import patch, MagicMock

from ai.question_planner import select_question_slots, apply_question_wording
from ai.scenario_validator import validate_actions, validate_scenario
from ai.difficulty_generator import validate_difficulty
from ai.evidence_visibility_validator import validate_evidence_visibility
from ai.ai_generator import generate_scenario, MAX_RETRIES
from ai.exceptions import AIGenerationError


def sample():
    actions = [dict(id=i, action='create', path=f'work/{name}.txt', content=content)
               for i, (name, content) in enumerate([
                   ('core', 'Aurora 계약 검토 자료'), ('note', '정상 회의 메모'),
                   ('budget', '정상 예산 기록'), ('schedule', '일정 기록'),
                   ('guide', '업무 안내'), ('extra', '일반 자료'), ('summary', '회의 요약')], 1)]
    actions += [
        dict(id=8, action='copy', path='work/core.txt', destination='review/core_copy.txt'),
        dict(id=9, action='move', path='review/core_copy.txt', destination='archive/core_copy.txt'),
        dict(id=10, action='rename', path='archive/core_copy.txt', destination='archive/final.txt'),
        dict(id=11, action='recycle', path='work/core.txt'),
        dict(id=12, action='copy', path='work/note.txt', destination='review/note.txt'),
        dict(id=13, action='move', path='work/budget.txt', destination='archive/budget.txt'),
        dict(id=14, action='recycle', path='work/schedule.txt'),
    ]
    return dict(case_title='Aurora 조사', description='계약 검토 자료 조사',
                objective='계약 검토 자료 분석', difficulty='hard', actions=actions,
                questions=[dict(id=i, action_id=11, answer_type='filename', question='휴지통으로 이동된 Aurora 계약 검토 원본 문서의 파일명은 무엇인가?') for i in range(1,5)])


def wording(slots):
    text = {
        (11, 'filename'): '휴지통으로 이동된 Aurora 계약 검토 원본 문서의 파일명은 무엇인가?',
        (11, 'filepath'): '휴지통으로 이동되기 전 Aurora 계약 검토 원본 문서의 경로는 무엇인가?',
        (11, 'timestamp'): 'Aurora 계약 검토 원본 문서가 휴지통으로 이동된 시각은 언제인가?',
        (10, 'filename'): 'Aurora 계약 검토 복사본의 변경 후 최종 파일명은 무엇인가?',
        (10, 'filepath'): 'Aurora 계약 검토 복사본의 이름 변경 후 최종 저장 경로는 무엇인가?',
    }
    return {'questions': [dict(id=s['id'], question=text[(s['action_id'], s['answer_type'])]) for s in slots]}


class TestQuestionPlanner(unittest.TestCase):
    def test_duplicate_references_repaired(self):
        s = sample()
        before = deepcopy(s)
        slots = select_question_slots(s, 'hard')
        self.assertEqual(len(slots), 4)
        self.assertEqual(len({(q['action_id'], q['answer_type']) for q in slots}), 4)
        self.assertEqual({q['action_id'] for q in slots}, {10, 11})
        result = apply_question_wording(s, slots, wording(slots))
        validate_scenario(result)
        validate_difficulty(result, 'hard')
        validate_evidence_visibility(result)
        self.assertEqual(s, before)
        self.assertEqual(result['actions'], before['actions'])

    def test_ai_cannot_change_fixed_references(self):
        s = sample()
        slots = select_question_slots(s, 'hard')
        payload = wording(slots)
        payload['questions'][0]['action_id'] = 1
        with self.assertRaises(ValueError):
            apply_question_wording(s, slots, payload)

    def test_duplicate_wording_id_rejected(self):
        s = sample()
        slots = select_question_slots(s, 'hard')
        payload = wording(slots)
        payload['questions'][1]['id'] = payload['questions'][0]['id']
        with self.assertRaises(ValueError):
            apply_question_wording(s, slots, payload)

    def test_intermediate_path_not_selected(self):
        s = sample()
        slots = select_question_slots(s, 'hard')
        self.assertFalse({8, 9} & {q['action_id'] for q in slots})

    def test_wrong_question_type_rejected(self):
        s = sample()
        slots = select_question_slots(s, 'hard')
        payload = wording(slots)
        for row, slot in zip(payload['questions'], slots):
            if slot['answer_type'] == 'timestamp':
                row['question'] = 'Aurora 계약 문서가 생성된 시각은 언제인가?'
        with self.assertRaises(ValueError):
            apply_question_wording(s, slots, payload)

    def test_medium_and_easy_slots(self):
        s = sample()
        s['difficulty'] = 'medium'
        s['actions'] = s['actions'][:5] + [s['actions'][7], s['actions'][10], s['actions'][11]]
        # Remove the unused intermediate operations; copy and recycle suffice.
        slots = select_question_slots(s, 'medium')
        self.assertEqual(len(slots), 3)
        validate_difficulty(dict(s, questions=slots), 'medium')
        validate_evidence_visibility(dict(s, questions=slots))
        s['difficulty'] = 'easy'
        s['actions'] = s['actions'][:3] + [s['actions'][6]]
        slots = select_question_slots(s, 'easy')
        self.assertEqual(len(slots), 2)
        validate_difficulty(dict(s, questions=slots), 'easy')
        validate_evidence_visibility(dict(s, questions=slots))

    @patch('ai.ai_generator.get_api_config', return_value=('key','https://example.com','model'))
    @patch('ai.ai_generator.OpenAI')
    @patch('ai.ai_generator.request_ai')
    def test_valid_full_response_keeps_single_call(self, request, client, config):
        s = sample()
        slots = select_question_slots(s, 'hard')
        valid = apply_question_wording(s, slots, wording(slots))
        request.return_value = json.dumps(valid)
        self.assertEqual(generate_scenario(s['objective'], 'hard'), valid)
        self.assertEqual(request.call_count, 1)

    def test_invalid_plan_not_accepted(self):
        s = sample()
        s['actions'][8]['path'] = 'missing.txt'
        with self.assertRaises(ValueError):
            validate_actions(s['actions'])

    @patch('ai.ai_generator.get_api_config', return_value=('key','https://example.com','model'))
    @patch('ai.ai_generator.OpenAI')
    @patch('ai.ai_generator.request_ai')
    def test_generator_preserves_plan_on_question_retry(self, request, client, config):
        s = sample()
        slots = select_question_slots(s, 'hard')
        bad = {'questions': []}
        request.side_effect = [json.dumps(s), json.dumps(bad), "```json\n" + json.dumps(wording(slots)) + "\n```"]
        result = generate_scenario(s['objective'], 'hard')
        self.assertEqual(request.call_count, 3)
        self.assertEqual(result['actions'], s['actions'])
        for call in request.call_args_list[1:]:
            payload = json.loads(call.args[2][1]['content'])
            self.assertEqual(payload['fixed_slots'], slots)
            self.assertEqual(payload['scenario']['actions'], s['actions'])

    @patch('ai.ai_generator.get_api_config', return_value=('key','https://example.com','model'))
    @patch('ai.ai_generator.OpenAI')
    @patch('ai.ai_generator.request_ai')
    def test_budget_is_still_five_calls(self, request, client, config):
        request.side_effect = [json.dumps(sample())] + ['{"questions":[]}'] * (MAX_RETRIES-1)
        with self.assertRaises(AIGenerationError):
            generate_scenario('계약 검토 자료 분석', 'hard')
        self.assertEqual(request.call_count, MAX_RETRIES)


if __name__ == '__main__':
    unittest.main()
