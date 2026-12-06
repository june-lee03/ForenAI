# 난이도별 생성 기준
DIFFICULTY_RULES = {
    "easy": {
        "file_count": 3,
        "min_actions": 4,
        "max_actions": 5,
        "question_count": 2,
        "min_noise": 0,
        "max_noise": 0
    },
    "medium": {
        "file_count": 5,
        "min_actions": 8,
        "max_actions": 10,
        "question_count": 3,
        "min_noise": 1,
        "max_noise": 2
    },
    "hard": {
        "file_count": 7,
        "min_actions": 13,
        "max_actions": 15,
        "question_count": 4,
        "min_noise": 3,
        "max_noise": 4
    }
}


# 난이도별 설정 반환
def get_difficulty_rules(difficulty):

    if difficulty not in DIFFICULTY_RULES:
        raise ValueError("지원하지 않는 난이도입니다.")

    return DIFFICULTY_RULES[difficulty].copy()


# 난이도별 생성 결과 검사
def validate_difficulty(scenario, difficulty):

    rules = get_difficulty_rules(difficulty)

    if scenario["difficulty"] != difficulty:
        raise ValueError("요청한 난이도와 일치하지 않습니다.")

    actions = scenario["actions"]
    questions = scenario["questions"]

    file_count = sum(
        action["action"] == "create"
        for action in actions
    )

    if file_count != rules["file_count"]:
        raise ValueError(
            f"파일 생성 작업은 {rules['file_count']}개여야 합니다. "
            f"현재: {file_count}개"
        )

    action_count = len(actions)

    if not (
        rules["min_actions"]
        <= action_count
        <= rules["max_actions"]
    ):
        raise ValueError(
            f"전체 작업 수는 "
            f"{rules['min_actions']}~{rules['max_actions']}개여야 합니다. "
            f"현재: {action_count}개"
        )

    question_count = len(questions)

    if question_count != rules["question_count"]:
        raise ValueError(
            f"실습 문제는 {rules['question_count']}개여야 합니다. "
            f"현재: {question_count}개"
        )

    validate_complexity(scenario, difficulty)

    return scenario


# 난이도별 프롬프트 생성
def build_difficulty_prompt(difficulty):

    rules = get_difficulty_rules(difficulty)

    lines = [
        "[난이도별 필수 생성 조건]",
        f"난이도: {difficulty}",
        f"파일 생성 작업: 정확히 {rules['file_count']}개",
        (
            f"전체 작업: {rules['min_actions']}~"
            f"{rules['max_actions']}개"
        ),
        f"실습 문제: 정확히 {rules['question_count']}개",
        (
            f"무관한 정상 작업: {rules['min_noise']}~"
            f"{rules['max_noise']}개"
        ),
        "사용자의 학습 목표를 유지하세요.",
        "파일명과 파일 내용을 다양하게 생성하세요.",
        "기존 JSON 필드명은 변경하지 마세요."
    ]

    if difficulty == "easy":

        lines.extend([
            "",
            "[초급 생성 지침]",
            "- 기본적인 파일 검색과 증거 식별을 중심으로 구성한다.",
            "- 생성 파일은 정확히 3개로 구성한다.",
            "- 문제는 정확히 2개로 구성한다.",
            "- 일반 업무 파일에 불필요한 방해 작업을 수행하지 않는다.",
            "- 조사 대상 파일을 식별할 수 있는 단서를 제공한다."
        ])

    else:

        min_core = 2 if difficulty == "medium" else 3

        lines.extend([
            "",
            "[핵심 원본 파일 계열]",
            "- 핵심 원본 파일은 하나만 지정한다.",
            "- 핵심 원본의 복사본도 동일한 파일 계열이다.",
            "- 모든 문제는 동일한 핵심 원본 계열을 참조한다.",
            f"- 핵심 추가 작업은 최소 {min_core}개 필요하다.",
            f"- 핵심 추가 작업 종류는 최소 {min_core}종 필요하다.",
            "- 최소 2개의 서로 다른 핵심 추가 작업을 문제에서 참조한다.",
            "- create는 핵심 추가 작업 개수에 포함하지 않는다.",
            "- 일반 업무 파일을 정답 대상으로 사용하지 않는다.",
            "",
            "[보조 증거]",
            "- 별도로 생성된 PDF, DOCX, XLSX, DB는 비교 단서로 활용한다.",
            "- 합성 접속 기록과 메시지 기록은 핵심 문서 식별에 사용한다.",
            "- 보조 증거 자체를 별도의 문제 정답으로 지정하지 않는다.",
            "- 보조 증거에는 핵심 문서와 공통되는 사건 키워드를 포함한다.",
            "",
            "[방해 작업]",
            (
                f"- 별도로 생성한 일반 업무 파일에 "
                f"{rules['min_noise']}~{rules['max_noise']}개의 "
                "추가 작업을 수행한다."
            ),
            "- create는 방해 작업 개수에 포함하지 않는다.",
            "- copy, move, rename, recycle만 추가 작업으로 계산한다.",
            "- 핵심 원본의 복사본에 수행한 작업은 방해 작업이 아니다.",
            "- 일반 업무 파일의 생성만으로 방해 작업 조건을 충족할 수 없다."
        ])

        if difficulty == "medium":

            lines.extend([
                "",
                "[중급 권장 작업 구성]",
                "- create: 5개",
                "- 핵심 추가 작업: 2개",
                "- 방해 작업: 1개",
                "- 전체 작업: 8개",
                "- 실습 문제: 3개",
                "- 핵심 원본 복사 및 휴지통 이동을 활용할 수 있다.",
                "- 최소 두 개의 핵심 추가 작업 ID를 문제에서 참조한다."
            ])

        elif difficulty == "hard":

            lines.extend([
                "",
                "[고급 권장 작업 구성]",
                "- create: 7개",
                "- 핵심 추가 작업: 4개",
                "- 방해 작업: 3개",
                "- 전체 작업: 14개",
                "- 실습 문제: 4개",
                "- 핵심 원본의 복사, 이동, 이름 변경, 휴지통 이동을 활용할 수 있다.",
                "- 서로 다른 일반 업무 파일에도 실제 추가 작업을 수행한다.",
                "- 최종 이름 변경 작업과 휴지통 이동 작업을 문제에서 참조할 수 있다.",
                "- 일반 업무 문서에 대한 별도 문제를 생성하지 않는다."
            ])

    lines.extend([
        "",
        "[질문 생성 필수 조건]",
        "- filename 질문에는 파일명 또는 파일 이름을 포함한다.",
        "- filepath 질문에는 경로 또는 위치를 포함한다.",
        "- timestamp 질문에는 시각을 포함한다.",
        "- create 질문에는 생성, 작성, 포함된, 저장된, 원본 중 하나를 포함한다.",
        "- copy 질문에는 복사본, 사본, 동일한 내용 중 하나를 포함한다.",
        "- move 질문에는 이동 또는 옮겨진 등의 표현을 포함한다.",
        "- rename 질문에는 변경 또는 새로운 이름 등의 표현을 포함한다.",
        "- recycle 질문에는 휴지통 또는 삭제 표현을 포함한다.",
        "- create의 timestamp 질문에는 생성 또는 만들어진 표현을 포함한다.",
        "- 최종 증거에서 확인할 수 없는 중간 경로를 정답으로 요구하지 않는다.",
        "- 실제 정답 파일명, 경로, 시각 및 작업 ID를 질문에 노출하지 않는다.",
        "",
        "[최종 자체 검사]",
        "- 파일 생성 수를 확인한다.",
        "- 전체 작업 수를 확인한다.",
        "- 실습 문제 수를 확인한다.",
        "- 핵심 작업 수와 작업 종류를 확인한다.",
        "- 방해 작업 수를 확인한다.",
        "- 문제의 action_id와 조사 대상이 일치하는지 확인한다.",
        "- 모든 필수 조건을 만족한 JSON 객체만 반환한다."
    ])

    return "\n".join(lines)


# 난이도별 사건 생성
def generate_variant(objective, difficulty="easy"):

    from ai.ai_generator import generate_scenario

    return generate_scenario(objective, difficulty)


# 파일 작업의 연관 관계 분석
def analyze_action_relations(scenario):

    files = {}
    action_groups = {}

    for action in scenario["actions"]:

        action_id = action["id"]
        action_type = action["action"]
        path = action["path"].casefold()

        if action_type == "create":

            files[path] = action_id

        elif action_type in {"copy", "move", "rename"}:

            destination = action["destination"].casefold()

            files[destination] = files[path]

        action_groups[action_id] = files[path]

        if action_type in {"move", "rename", "recycle"}:

            del files[path]

    return action_groups


# 난이도별 작업 복잡성 검증
def validate_complexity(scenario, difficulty):

    if difficulty == "easy":
        return scenario

    rules = get_difficulty_rules(difficulty)

    action_groups = analyze_action_relations(scenario)

    question_action_ids = {
        question["action_id"]
        for question in scenario["questions"]
    }

    question_groups = {
        action_groups[action_id]
        for action_id in question_action_ids
    }

    # 모든 문제가 동일한 핵심 파일 계열을 참조하는지 검사
    if len(question_groups) != 1:

        raise ValueError(
            "모든 실습 문제는 동일한 핵심 원본 파일과 "
            "관련된 작업을 참조해야 합니다. "
            f"현재 참조 원본 ID: {sorted(question_groups)}. "
            "별도로 생성된 문서나 DB는 보조 분석 단서로만 사용하고, "
            "모든 문제의 action_id를 하나의 핵심 원본 파일 계열로 수정하세요."
        )

    core_group = next(iter(question_groups))

    core_actions = []
    noise_actions = []

    for action in scenario["actions"]:

        if action["action"] == "create":
            continue

        if action_groups[action["id"]] == core_group:

            core_actions.append(action)

        else:

            noise_actions.append(action)

    min_core = 2 if difficulty == "medium" else 3

    # 핵심 작업 개수 검사
    if len(core_actions) < min_core:

        raise ValueError(
            f"핵심 파일 관련 작업은 최소 {min_core}개 "
            f"필요합니다. 현재: {len(core_actions)}개. "
            "핵심 원본 및 복사본에 실제 추가 작업을 구성하세요."
        )

    core_types = {
        action["action"]
        for action in core_actions
    }

    # 핵심 작업 종류 검사
    if len(core_types) < min_core:

        raise ValueError(
            f"핵심 작업 종류는 최소 {min_core}종 "
            f"필요합니다. 현재: {len(core_types)}종. "
            f"현재 작업 종류: {sorted(core_types)}. "
            "copy, move, rename, recycle 중 "
            "서로 다른 작업을 추가하세요."
        )

    noise_count = len(noise_actions)

    # 방해 작업 개수 검사
    if not (
        rules["min_noise"]
        <= noise_count
        <= rules["max_noise"]
    ):

        raise ValueError(
            f"무관한 작업은 {rules['min_noise']}~"
            f"{rules['max_noise']}개여야 합니다. "
            f"현재: {noise_count}개. "
            "create는 방해 작업으로 계산하지 않습니다. "
            "핵심 원본과 별도로 생성된 일반 업무 파일에 "
            "copy, move, rename, recycle 작업을 구성하세요."
        )

    core_action_ids = {
        action["id"]
        for action in core_actions
    }

    referenced_core_actions = (
        question_action_ids & core_action_ids
    )

    # 핵심 추가 작업 참조 검사
    if len(referenced_core_actions) < 2:

        raise ValueError(
            "실습 문제는 최소 2개의 서로 다른 "
            "핵심 파일 작업을 참조해야 합니다. "
            f"현재 참조 핵심 작업 ID: "
            f"{sorted(referenced_core_actions)}. "
            f"사용 가능한 핵심 추가 작업 ID: "
            f"{sorted(core_action_ids)}."
        )

    return scenario