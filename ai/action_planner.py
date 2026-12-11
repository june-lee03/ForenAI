"""Rebuild invalid typed case plans using validated AI-created file contents."""
from copy import deepcopy
from itertools import combinations
from pathlib import PurePosixPath
from collections import Counter

from ai.difficulty_generator import get_difficulty_rules, analyze_action_relations
from ai.evidence_formats import get_extension
from ai.scenario_evidence_validator import validate_scenario_evidence, DOCUMENT_EXTENSIONS
from ai.scenario_validator import validate_actions
from ai.question_planner import select_question_slots


def rebuild_action_plan(scenario, difficulty, scenario_type):
    if scenario_type not in {'information_leak', 'file_deletion', 'web_transfer', 'messenger_leak'}:
        raise ValueError('정형 사건 유형에서만 작업 구조를 재구성합니다.')
    count = get_difficulty_rules(difficulty)['file_count']
    creates = [deepcopy(a) for a in scenario['actions']
               if isinstance(a, dict) and a.get('action') == 'create']
    # Never invent missing file content, or discard an invalid file silently.
    validate_actions(creates)
    if len(creates) < count:
        raise ValueError(f'파일 생성 작업은 {count}개가 필요합니다. 현재 {len(creates)}개: 부족한 증거 내용을 생성하세요.')
    if len(creates) > count + 5:
        raise ValueError(f'파일 생성 작업은 {count}개가 필요합니다. 불필요한 파일을 줄이세요.')
    votes = Counter()
    try:
        validate_actions(scenario['actions'])
        groups = analyze_action_relations(scenario)
        hints = scenario.get('questions', [])
        for q in hints if isinstance(hints, list) else []:
            if isinstance(q, dict) and type(q.get('action_id')) is int:
                root = groups.get(q['action_id'])
                if root is not None:
                    votes[root] += 1
    except ValueError:
        pass
    docs = [a for a in creates if get_extension(a['path']) in DOCUMENT_EXTENSIONS]
    if not docs:
        raise ValueError('작업 재구성에는 핵심 문서(PDF, DOCX, XLSX)가 필요합니다.')
    # The prompt requests the first create to be the core; original question
    # references are stronger hints if the original actions are valid.
    core = max(docs, key=lambda a: votes[a['id']])
    others = [a for a in creates if a is not core]
    last_error = None
    for subset in combinations(others, count - 1):
        selected = [core, *subset]
        actions = [dict(a, id=i) for i, a in enumerate(selected, 1)]
        occupied = {a['path'].casefold() for a in actions}
        # A dedicated directory avoids collisions with existing names/parents.
        folder = 'forenai_review'
        while any(p == folder or p.startswith(folder + '/') for p in occupied):
            folder += '_'
        original = core['path']
        p = PurePosixPath(original)
        copy_path = f'{folder}/copies/{p.stem}_copy{p.suffix}'
        moved = f'{folder}/archive/{p.stem}_copy{p.suffix}'
        renamed = f'{folder}/archive/{p.stem}_review{p.suffix}'
        def add(op, path, destination=None):
            row = dict(id=len(actions)+1, action=op, path=path)
            if destination is not None:
                row['destination'] = destination
            actions.append(row)
        if difficulty == 'easy':
            if scenario_type == 'file_deletion':
                add('recycle', original)
            else:
                add('copy', original, copy_path)
        else:
            add('copy', original, copy_path)
            if difficulty == 'hard':
                add('move', copy_path, moved)
                add('rename', moved, renamed)
            add('recycle', original)
            noise = [a for a in subset if get_extension(a['path']) != '.db']
            required = 1 if difficulty == 'medium' else 3
            if len(noise) < required:
                continue
            for i, a in enumerate(noise[:required], 1):
                path = a['path']
                dest = f'{folder}/routine_{i}/{PurePosixPath(path).name}'
                add('move' if i == 2 else 'copy', path, dest)
        candidate = dict(deepcopy(scenario), actions=actions, questions=[])
        try:
            validate_actions(actions)
            validate_scenario_evidence(candidate, scenario_type)
            # Bias the existing planner to the explicit core family, then verify.
            groups = analyze_action_relations(candidate)
            candidate['questions'] = [dict(action_id=a['id'], answer_type='filepath')
                                      for a in actions if groups[a['id']] == 1 and a['action'] != 'create']
            slots = select_question_slots(candidate, difficulty, scenario_type)
            if any(groups[s['action_id']] != 1 for s in slots):
                raise ValueError('핵심 문서에서 출제 조건을 찾지 못했습니다.')
            candidate['questions'] = []
            return candidate, slots
        except ValueError as error:
            last_error = error
    raise ValueError(f'필수 증거와 난이도를 만족하는 작업 재구성 실패: {last_error or "일반 업무 파일 부족"}')
