import re

from collections import Counter
from ai.evidence_formats import PLANNED_EXTENSIONS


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

    if not isinstance(text, str) or not text.strip():
        return False

    if action_type not in SUPPORTED_ANSWER_TYPES:
        return False

    if answer_type not in SUPPORTED_ANSWER_TYPES[action_type]:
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
    if any(
        ext in lower_text
        for ext in PLANNED_EXTENSIONS
    ):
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
        "filename": [
            "파일명",
            "이름",
            "문서명",
            "파일 명칭",
            "파일의 명칭"
        ],

        "filepath": [
            "경로",
            "위치",
            "저장 위치",
            "저장 경로"
        ],

        "timestamp": [
            "시각",
            "시간",
            "언제"
        ]
    }

    if not any(
        keyword in text
        for keyword in answer_keywords[answer_type]
    ):
        return False

    # 작업 종류별 관련 표현 검사
    action_keywords = {
        "create": [
            "생성",
            "작성",
            "만들어진",
            "기록된",
            "포함된",
            "저장된",
            "저장 위치",
            "저장 경로",
            "저장된 위치",
            "저장되어",
            "보관된",
            "원본",
            "담긴",
            "수록된",
            "기재된",
            "확인된",
            "식별된",
            "나타난",
            "언급된",
            "적힌",
            "포함하는"
        ],

        "copy": [
            "복사",
            "복제",
            "동일한 내용",
            "사본",
            "파생",
            "같은 내용",
            "복사본",
            "동일한 문서"
        ],

        "move": [
            "이동",
            "옮겨",
            "저장된",
            "저장 경로",
            "저장 위치",
            "보관된",
            "최종 경로",
            "최종 위치"
        ],

        "rename": [
            "변경",
            "바뀐",
            "최종",
            "새로운 이름",
            "새 이름"
        ],

        "recycle": [
            "휴지통",
            "삭제"
        ]
    }

    # 생성 시각 질문은 실제 생성 관련 표현을 요구
    if action_type == "create" and answer_type == "timestamp":

        creation_time_keywords = [
            "생성",
            "만들어진",
            "만들었",
            "만들기"
        ]

        if not any(
            keyword in text
            for keyword in creation_time_keywords
        ):
            return False

    if not any(
        keyword in text
        for keyword in action_keywords[action_type]
    ):
        return False

    return True


# 실습 문제 정규화
def normalize_questions(scenario):

    validate_question_references(scenario)

    action_counts = Counter(
        action["action"]
        for action in scenario["actions"]
    )

    actions = {
        action["id"]: action
        for action in scenario["actions"]
    }

    used_texts = set()

    for question in scenario["questions"]:

        action_id = question["action_id"]
        answer_type = question["answer_type"]

        action = actions[action_id]
        action_type = action["action"]

        original_text = question.get("question", "")

        valid_text = is_valid_question_text(
            original_text,
            action_type,
            answer_type
        )

        template = generate_question_text(
            action_type,
            answer_type
        )

        # 동일한 작업이 여러 개 존재하는 경우
        if action_counts[action_type] > 1:

            if not valid_text:
                raise ValueError(
                    f"문제 {question['id']}: "
                    "사건 단서가 포함된 구체적인 "
                    "질문을 다시 생성하세요. "
                    f"생성된 질문: {original_text} / "
                    f"작업 유형: {action_type} / "
                    f"정답 유형: {answer_type}"
                )

            text = original_text.strip()

            # 일반적인 표준 질문 사용 방지
            if text == template:
                raise ValueError(
                    f"문제 {question['id']}: "
                    "조사 대상 파일을 식별할 수 있도록 "
                    "키워드나 문서 내용 등의 단서를 "
                    "질문에 포함하세요."
                )

        # 동일한 작업이 하나만 존재하는 경우
        else:

            if valid_text:
                text = original_text.strip()

            else:
                text = template

        # 동일한 질문 문장 중복 방지
        normalized_text = "".join(
            text.casefold().split()
        ).rstrip("?？.")

        if normalized_text in used_texts:
            raise ValueError(
                f"문제 {question['id']}: "
                "동일한 질문이 존재합니다. "
                "서로 다른 증거를 식별할 수 있도록 "
                "질문을 구체화하세요."
            )

        used_texts.add(normalized_text)

        question["question"] = text

    return scenario