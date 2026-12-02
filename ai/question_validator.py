
from collections import Counter


# 작업별 지원 가능한 정답 유형
SUPPORTED_ANSWER_TYPES = {
    "create": {"filename", "filepath", "timestamp"},
    "copy": {"filename", "filepath"},
    "move": {"filename", "filepath"},
    "rename": {"filename", "filepath"},
    "recycle": {"filename", "filepath", "timestamp"}
}


# 작업별 실습 문제 문장
QUESTION_TEMPLATES = {
    "create": {
        "filename": "생성된 파일의 이름은 무엇인가?",
        "filepath": "생성된 파일의 경로는 무엇인가?",
        "timestamp": "파일이 생성된 시각은 언제인가?"
    },

    "copy": {
        "filename": "복사본 파일의 이름은 무엇인가?",
        "filepath": "복사본 파일의 경로는 무엇인가?"
    },

    "move": {
        "filename": "이동 후 파일의 이름은 무엇인가?",
        "filepath": "이동 후 파일의 경로는 무엇인가?"
    },

    "rename": {
        "filename": "변경 후 파일의 이름은 무엇인가?",
        "filepath": "이름 변경 후 파일의 경로는 무엇인가?"
    },

    "recycle": {
        "filename": "휴지통으로 이동된 파일의 이름은 무엇인가?",
        "filepath": "휴지통으로 이동되기 전 파일의 경로는 무엇인가?",
        "timestamp": "파일이 휴지통으로 이동된 시각은 언제인가?"
    }
}


ACTION_LABELS = {
    "create": "파일 생성",
    "copy": "파일 복사",
    "move": "파일 이동",
    "rename": "파일 이름 변경",
    "recycle": "휴지통 이동"
}


# 문제와 작업 계획의 참조 관계 검사
def validate_question_references(scenario):

    actions = {
        action["id"]: action
        for action in scenario["actions"]
    }

    used_questions = set()

    for question in scenario["questions"]:

        question_id = question["id"]
        action_id = question["action_id"]
        answer_type = question["answer_type"]

        # 참조하는 작업이 존재하는지 검사
        if action_id not in actions:

            raise ValueError(
                f"문제 {question_id}: "
                f"존재하지 않는 작업 ID {action_id}"
            )

        action = actions[action_id]
        action_type = action["action"]

        # 지원하지 않는 작업 검사
        if action_type not in SUPPORTED_ANSWER_TYPES:

            raise ValueError(
                f"지원하지 않는 작업: {action_type}"
            )

        # 작업과 정답 유형의 일치 여부 검사
        if answer_type not in SUPPORTED_ANSWER_TYPES[action_type]:

            raise ValueError(
                f"문제 {question_id}: "
                f"{action_type} 작업에서는 "
                f"{answer_type} 정답 유형을 지원하지 않습니다."
            )

        # 동일한 작업에 대한 중복 문제 검사
        question_key = (action_id, answer_type)

        if question_key in used_questions:

            raise ValueError(
                f"문제 {question_id}: 중복된 실습 문제입니다."
            )

        used_questions.add(question_key)

    return scenario


# 작업 종류에 맞는 표준 문제 생성
def generate_question_text(action_type, answer_type):

    if action_type not in QUESTION_TEMPLATES:
        raise ValueError("지원하지 않는 작업입니다.")

    templates = QUESTION_TEMPLATES[action_type]

    if answer_type not in templates:
        raise ValueError("지원하지 않는 정답 유형입니다.")

    return templates[answer_type]

# AI 질문의 기본 적합성 검사
def is_valid_question_text(text, action_type, answer_type):

    import re

    if not isinstance(text, str) or not text.strip():
        return False

    text = text.strip()
    lower_text = text.casefold()

    # 지원하지 않는 증거 관련 질문 차단
    unsupported_keywords = [
        "usb",
        "레지스트리",
        "브라우저",
        "인터넷 방문",
        "로그인",
        "이메일",
        "비밀번호",
        "네트워크 접속"
    ]

    if any(
        keyword in lower_text
        for keyword in unsupported_keywords
    ):
        return False

    # 실제 파일명 및 경로 노출 방지
    if ".txt" in lower_text:
        return False

    # 구체적인 시각 노출 방지
    if re.search(r"\d{1,2}:\d{2}", text):
        return False

    # 작업 순서 및 내부 작업 ID 노출 방지
    if re.search(
        r"\d+\s*번째|action_id|작업\s*id",
        lower_text
    ):
        return False

    # 정답 유형별 질문 표현 검사
    answer_keywords = {
        "filename": ["파일명", "이름", "문서명"],
        "filepath": ["경로", "위치", "저장 위치"],
        "timestamp": ["시각", "시간", "언제"]
    }

    if not any(
        keyword in text
        for keyword in answer_keywords[answer_type]
    ):
        return False

    # 작업 종류별 관련 표현 검사
    action_keywords = {
        "create": ["생성", "작성"],
        "copy": ["복사", "복제", "동일한 내용"],
        "move": ["이동", "옮겨"],
        "rename": ["변경", "바뀐", "최종"],
        "recycle": ["휴지통", "삭제"]
    }

    if not any(
        keyword in text
        for keyword in action_keywords[action_type]
    ):
        return False

    return True


# 실습 문제 검증 및 구체적인 질문 유지
def normalize_questions(scenario):

    validate_question_references(scenario)

    action_counts = Counter(
        action["action"]
        for action in scenario["actions"]
    )

    action_positions = {}
    current_counts = Counter()
    actions = {}

    for action in scenario["actions"]:

        action_type = action["action"]

        current_counts[action_type] += 1

        action_positions[action["id"]] = (
            current_counts[action_type]
        )

        actions[action["id"]] = action

    for question in scenario["questions"]:

        action_id = question["action_id"]
        answer_type = question["answer_type"]

        action = actions[action_id]
        action_type = action["action"]

        original_text = question.get("question", "")

        # 적합한 AI 질문은 그대로 유지
        if is_valid_question_text(
            original_text,
            action_type,
            answer_type
        ):

            text = original_text.strip()

        # 부적합한 질문은 기존 표준 질문으로 대체
        else:

            text = generate_question_text(
                action_type,
                answer_type
            )

        # 동일한 종류의 작업이 여러 개이면
        # 기존 작업 구분 방식 유지
        if action_counts[action_type] > 1:

            position = action_positions[action_id]
            label = ACTION_LABELS[action_type]

            text = f"{position}번째 {label} 작업: {text}"

        question["question"] = text

    return scenario