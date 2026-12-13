"""Select question references in Python; leave case-specific wording to the LLM."""
from collections import Counter
from copy import deepcopy
from itertools import combinations
from pathlib import PurePosixPath

from ai.difficulty_generator import (
    analyze_action_relations, get_difficulty_rules, validate_difficulty,
)
from ai.evidence_visibility_validator import (
    analyze_final_evidence, validate_evidence_visibility,
)
from ai.question_validator import (
    SUPPORTED_ANSWER_TYPES, is_valid_question_text, normalize_questions,
    action_file_roles, validate_question_meaning,
)


def select_question_slots(scenario, difficulty, scenario_type=None):
    """Requires already validated actions. Does not modify the supplied plan."""
    rules = get_difficulty_rules(difficulty)
    count = rules['question_count']
    actions = scenario['actions']
    if sum(a['action'] == 'create' for a in actions) != rules['file_count']:
        raise ValueError(f"파일 생성 작업은 {rules['file_count']}개여야 합니다.")
    if not rules['min_actions'] <= len(actions) <= rules['max_actions']:
        raise ValueError(f"전체 작업 수는 {rules['min_actions']}~{rules['max_actions']}개여야 합니다.")
    groups = analyze_action_relations(scenario)
    evidence = analyze_final_evidence(scenario)
    final_paths = {v: k for k, v in evidence['active_files'].items()}
    action_map = {a['id']: a for a in actions}
    hints = scenario.get('questions', [])
    hints = hints if isinstance(hints, list) else []
    votes = Counter()
    hinted_pairs = set()
    for q in hints:
        if not isinstance(q, dict):
            continue
        aid, kind = q.get('action_id'), q.get('answer_type')
        if type(aid) is int and aid in groups:
            votes[groups[aid]] += 1
            if isinstance(kind, str):
                hinted_pairs.add((aid, kind))

    # Prefer the last surviving action for each file object and answer type.
    # A create timestamp is permitted only when its original path still survives.
    candidates = {}
    for a in actions:
        aid, op = a['id'], a['action']
        result = evidence['action_results'][aid]
        fid, path = result['file_id'], result['path']
        if op != 'recycle' and final_paths.get(fid) != path:
            continue
        for kind in sorted(SUPPORTED_ANSWER_TYPES[op]):
            slot = {'id': 1, 'action_id': aid, 'answer_type': kind}
            try:
                validate_evidence_visibility({'actions': actions, 'questions': [slot]})
            except ValueError:
                continue
            # Identical file-object answers at successive steps are redundant.
            key = (fid, kind, op == 'recycle')
            candidates[key] = (slot, groups[aid], path)

    def priority(entry):
        slot, group, _ = entry
        op = action_map[slot['action_id']]['action']
        kind = slot['answer_type']
        return (int(op == 'recycle' and kind == 'timestamp'),
                int((slot['action_id'], kind) in hinted_pairs),
                int(op != 'create'), int(kind != 'timestamp'),
                slot['action_id'])

    def group_priority(group):
        ext = PurePosixPath(action_map[group]['path']).suffix.casefold()
        doc = ext in {'.pdf', '.docx', '.xlsx', '.txt'}
        return (int(doc) if scenario_type else 0, votes[group], group)

    # The existing medium/hard validator requires a single root and >=2
    # distinct non-create references. Search within roots, not across them.
    ordered_groups = sorted(set(groups.values()), key=group_priority, reverse=True)
    pools = [[e for e in candidates.values() if e[1] == g] for g in ordered_groups]
    if difficulty == 'easy':
        pools.append(list(candidates.values()))
    for pool in pools:
        pool.sort(key=priority, reverse=True)
        for combo in combinations(pool, count):
            # Avoid asking for the same filename/path value twice.
            values = []
            for slot, _, path in combo:
                kind = slot['answer_type']
                if kind == 'filename':
                    values.append((kind, PurePosixPath(path).name))
                elif kind == 'filepath':
                    values.append((kind, path))
                else:
                    values.append((kind, slot['action_id']))
            if len(set(values)) != len(values):
                continue
            slots = [dict(entry[0], id=i) for i, entry in enumerate(combo, 1)]
            trial = dict(scenario, questions=slots)
            try:
                validate_difficulty(trial, difficulty)
                validate_evidence_visibility(trial)
            except ValueError:
                continue
            return slots
    raise ValueError('현재 파일 작업에서 난이도 조건을 충족하는 출제 조합을 찾을 수 없습니다. 최종 파일과 휴지통 작업을 재구성하세요.')


def apply_question_wording(scenario, slots, payload):
    """Only wording is accepted from the LLM; references cannot be changed."""
    if not isinstance(payload, dict) or not isinstance(payload.get('questions'), list):
        raise ValueError('질문 응답은 questions 배열을 포함한 JSON 객체여야 합니다.')
    rows = payload['questions']
    expected = {s['id'] for s in slots}
    texts = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'id', 'question'}:
            raise ValueError('질문 응답에는 id와 question만 포함하세요.')
        qid = row['id']
        if type(qid) is not int or qid not in expected or qid in texts:
            raise ValueError('질문 ID가 누락되었거나 중복되었습니다.')
        texts[qid] = row['question']
    if set(texts) != expected:
        raise ValueError('선정된 모든 질문 ID의 문장을 작성하세요.')
    result = deepcopy(scenario)
    actions = {a['id']: a for a in result['actions']}
    roles = action_file_roles(result['actions'])
    result['questions'] = []
    for slot in slots:
        text = texts[slot['id']]
        op = actions[slot['action_id']]['action']
        try:
            validate_question_meaning(text, op, slot['answer_type'], roles.get(slot['action_id']))
        except ValueError as error:
            raise ValueError(f"문제 {slot['id']}: {error}") from error
        if not is_valid_question_text(text, op, slot['answer_type']):
            raise ValueError(f"문제 {slot['id']}: {op}/{slot['answer_type']}에 맞는 질문을 작성하세요: {text}")
        # Do not accept a creation-time question about recycling (or vice versa).
        if slot['answer_type'] == 'timestamp' and op == 'create' and any(x in text for x in ('휴지통', '삭제')):
            raise ValueError(f"문제 {slot['id']}: 생성 시각만 질문하세요.")
        result['questions'].append(dict(slot, question=text))
    return normalize_questions(result)
