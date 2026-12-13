import json
import unittest
from copy import deepcopy
from unittest.mock import patch

from ai.action_planner import rebuild_action_plan
from ai.difficulty_generator import get_difficulty_rules, validate_difficulty, analyze_action_relations
from ai.evidence_visibility_validator import validate_evidence_visibility
from ai.scenario_evidence_validator import validate_scenario_evidence
from ai.scenario_validator import validate_actions, validate_scenario
from ai.question_planner import apply_question_wording
from ai.ai_generator import generate_scenario

TYPES = ('information_leak', 'file_deletion', 'web_transfer', 'messenger_leak')


def sample(kind, difficulty, extra=0):
    n = get_difficulty_rules(difficulty)['file_count'] + extra
    files = [('work/core.pdf', 'Aurora 계약 검토 자료'), ('work/related.docx', 'Aurora 계약 검토 관련 자료')]
    if kind in ('web_transfer', 'messenger_leak'):
        table = 'browser_history' if kind == 'web_transfer' else 'messenger_messages'
        files.append(('work/log.db', json.dumps({'table': table, 'records': [{'project': 'Aurora', 'note': '계약 검토'}]})))
    files += [(f'work/routine_{i}.txt', f'일반 업무 자료 {i}') for i in range(n-len(files))]
    actions = [dict(id=i, action='create', path=path, content=content) for i, (path, content) in enumerate(files, 1)]
    return dict(case_title='Aurora 조사', description='계약 검토 자료 조사', objective='계약 검토 자료 분석', difficulty=difficulty, actions=actions, questions=[])


def wording(plan, slots):
    templates = {
        'create': {'filename':'Aurora 계약 검토 원본 문서의 파일명은 무엇인가?', 'filepath':'Aurora 계약 검토 원본 문서의 저장 경로는 무엇인가?', 'timestamp':'Aurora 계약 검토 원본 문서의 생성 시각은 언제인가?'},
        'copy': {'filename':'Aurora 계약 검토 복사본의 파일명은 무엇인가?', 'filepath':'Aurora 계약 검토 복사본의 저장 경로는 무엇인가?'},
        'rename': {'filename':'Aurora 계약 검토 사본의 변경 후 파일명은 무엇인가?', 'filepath':'Aurora 계약 검토 사본의 변경 후 저장 경로는 무엇인가?'},
        'recycle': {'filename':'휴지통으로 이동된 Aurora 계약 검토 원본의 파일명은 무엇인가?', 'filepath':'휴지통으로 이동되기 전 Aurora 계약 검토 원본의 경로는 무엇인가?', 'timestamp':'Aurora 계약 검토 원본이 휴지통으로 이동된 시각은 언제인가?'}
    }
    actions = {a['id']:a['action'] for a in plan['actions']}
    return {'description':'Aurora 계약 검토 자료의 파일 작업을 조사한다.', 'questions':[dict(id=s['id'], question=templates[actions[s['action_id']]][s['answer_type']]) for s in slots]}


class TestActionPlanner(unittest.TestCase):
    def test_all_twelve_structures(self):
        for kind in TYPES:
            for difficulty in ('easy', 'medium', 'hard'):
                with self.subTest(kind=kind, difficulty=difficulty):
                    s = sample(kind, difficulty)
                    old = deepcopy(s)
                    plan, slots = rebuild_action_plan(s, difficulty, kind)
                    self.assertEqual(s, old)
                    self.assertEqual([a['content'] for a in plan['actions'] if a['action']=='create'], [a['content'] for a in s['actions']])
                    result = apply_question_wording(plan, slots, wording(plan, slots))
                    validate_scenario(result)
                    validate_scenario_evidence(result, kind)
                    validate_difficulty(result, difficulty)
                    validate_evidence_visibility(result)
                    roots = analyze_action_relations(result)
                    self.assertEqual({roots[q['action_id']] for q in slots}, {1})
    def test_extra_file_trimmed(self):
        s = sample('messenger_leak', 'hard', extra=1)
        plan, slots = rebuild_action_plan(s, 'hard', 'messenger_leak')
        self.assertEqual(sum(a['action']=='create' for a in plan['actions']), 7)
        validate_scenario_evidence(plan, 'messenger_leak')
    def test_missing_file_rejected(self):
        s = sample('file_deletion','medium'); s['actions'].pop()
        with self.assertRaisesRegex(ValueError, '부족한 증거'):
            rebuild_action_plan(s, 'medium', 'file_deletion')
    def test_missing_required_db_rejected(self):
        s = sample('web_transfer','medium'); s['actions'][2].update(path='work/other.txt',content='메모')
        with self.assertRaises(ValueError):
            rebuild_action_plan(s, 'medium', 'web_transfer')
    def test_bad_source_rebuilt(self):
        s = sample('information_leak','medium'); s['actions'].append(dict(id=6, action='copy', path='missing.pdf', destination='copy.pdf'))
        plan, slots = rebuild_action_plan(s, 'medium', 'information_leak')
        validate_actions(plan['actions'])
        self.assertEqual(len(plan['actions']), 8)
    @patch('ai.ai_generator.get_api_config', return_value=('key','https://example.com','model'))
    @patch('ai.ai_generator.OpenAI')
    @patch('ai.ai_generator.request_ai')
    def test_generator_rebuilds_and_requests_wording(self, request, client, config):
        s = sample('messenger_leak','medium')
        plan, slots = rebuild_action_plan(s, 'medium','messenger_leak')
        request.side_effect = [json.dumps(s), json.dumps(wording(plan, slots))]
        result = generate_scenario(s['objective'],'medium','messenger_leak')
        self.assertEqual(result['actions'], plan['actions'])
        self.assertEqual(result['description'], wording(plan, slots)['description'])
        self.assertEqual(request.call_count, 2)
    @patch('ai.ai_generator.get_api_config', return_value=('key','https://example.com','model'))
    @patch('ai.ai_generator.OpenAI')
    @patch('ai.ai_generator.request_ai')
    def test_valid_case_not_rebuilt(self, request, client, config):
        s = sample('information_leak','medium')
        plan, slots = rebuild_action_plan(s, 'medium','information_leak')
        valid = apply_question_wording(plan, slots, wording(plan, slots))
        request.return_value = json.dumps(valid)
        self.assertEqual(generate_scenario(s['objective'],'medium','information_leak'), valid)
        self.assertEqual(request.call_count, 1)
