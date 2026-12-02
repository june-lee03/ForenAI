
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
        "min_actions": 7,
        "max_actions": 10,
        "question_count": 3,
        "min_noise": 1,
        "max_noise": 2
    },
    "hard": {
        "file_count": 7,
        "min_actions": 11,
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

    return (
        f"난이도: {difficulty}\n"
        f"파일 생성 작업: 정확히 {rules['file_count']}개\n"
        f"전체 작업: {rules['min_actions']}~"
        f"{rules['max_actions']}개\n"
        f"실습 문제: 정확히 {rules['question_count']}개\n"
        f"무관한 정상 작업: {rules['min_noise']}~"
        f"{rules['max_noise']}개\n"
        "사용자의 학습 목표를 유지하세요.\n"
        "파일명과 파일 내용을 다양하게 생성하세요.\n"
        "기존 JSON 필드명은 변경하지 마세요."
    )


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
            "관련된 작업을 참조해야 합니다."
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

    if len(core_actions) < min_core:

        raise ValueError(
            f"핵심 파일 관련 작업은 최소 {min_core}개 "
            f"필요합니다. 현재: {len(core_actions)}개"
        )

    core_types = {
        action["action"]
        for action in core_actions
    }

    if len(core_types) < min_core:

        raise ValueError(
            f"핵심 작업 종류는 최소 {min_core}종 "
            f"필요합니다. 현재: {len(core_types)}종"
        )

    noise_count = len(noise_actions)

    if not (
        rules["min_noise"]
        <= noise_count
        <= rules["max_noise"]
    ):

        raise ValueError(
            f"무관한 작업은 {rules['min_noise']}~"
            f"{rules['max_noise']}개여야 합니다. "
            f"현재: {noise_count}개"
        )

    core_action_ids = {
        action["id"]
        for action in core_actions
    }

    if len(question_action_ids & core_action_ids) < 2:

        raise ValueError(
            "실습 문제는 최소 2개의 서로 다른 "
            "핵심 파일 작업을 참조해야 합니다."
        )

    return scenario
