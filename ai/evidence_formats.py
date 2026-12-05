from pathlib import PurePosixPath
from copy import deepcopy


EVIDENCE_FORMATS = {
    ".txt": {
        "name": "텍스트 문서",
        "content_rule": "일반 문자열로 작성한다.",
        "analysis_methods": [
            "키워드 검색",
            "파일 내용 확인",
            "파일 경로 분석"
        ]
    },

    ".pdf": {
        "name": "PDF 문서",
        "content_rule": (
            "제목과 본문이 포함된 "
            "일반 문자열로 작성한다."
        ),
        "analysis_methods": [
            "문서 내용 분석",
            "파일 형식 식별",
            "문서 비교"
        ]
    },

    ".docx": {
        "name": "Word 문서",
        "content_rule": (
            "제목과 문단으로 구성된 "
            "일반 문자열로 작성한다."
        ),
        "analysis_methods": [
            "문서 내용 분석",
            "파일 형식 식별",
            "문서 비교"
        ]
    },

    ".xlsx": {
        "name": "Excel 문서",
        "content_rule": (
            "CSV 문자열로 작성한다. "
            "첫 번째 행은 헤더로 사용한다. "
            "모든 행의 열 개수를 동일하게 유지한다. "
            "수식을 포함하지 않는다."
        ),
        "analysis_methods": [
            "표 데이터 분석",
            "업무 데이터 비교",
            "파일 형식 식별"
        ]
    },

    ".db": {
        "name": "교육용 SQLite 기록",
        "content_rule": (
            "table과 records를 포함하는 JSON 문자열로 작성한다. "
            "records, browser_history, messenger_messages "
            "테이블만 사용한다. "
            "SQL 명령어를 포함하지 않는다. "
            "실제 수집 기록이 아닌 교육용 합성 기록이다."
        ),
        "analysis_methods": [
            "테이블 데이터 분석",
            "접속 기록 분석",
            "메시지 기록 분석",
            "시간 정보 비교"
        ]
    }
}


# 실제 포렌식 모듈에서 지원하는 형식
SUPPORTED_EXTENSIONS = frozenset({
    ".txt"
})


# 정의된 전체 증거 형식
PLANNED_EXTENSIONS = frozenset(
    EVIDENCE_FORMATS.keys()
)


def get_extension(path):
    return PurePosixPath(path).suffix.lower()


def get_supported_extensions():
    return sorted(SUPPORTED_EXTENSIONS)


def is_supported_extension(path):
    return get_extension(path) in SUPPORTED_EXTENSIONS


def get_evidence_format(path):
    extension = get_extension(path)

    if extension not in EVIDENCE_FORMATS:
        raise ValueError(
            f"지원하지 않는 증거 형식: {extension}"
        )

    return deepcopy(EVIDENCE_FORMATS[extension])


def build_evidence_prompt():

    lines = [
        "[현재 지원하는 증거 파일 형식]",
        "아래 형식만 실제 생성에 사용한다."
    ]

    for extension in get_supported_extensions():

        evidence = EVIDENCE_FORMATS[extension]

        lines.append(
            f"- {extension}: {evidence['name']}"
        )

        lines.append(
            f"  내용 작성 규칙: {evidence['content_rule']}"
        )

    lines.extend([
        "",
        "[공통 증거 생성 규칙]",
        "- content는 문자열로 작성한다.",
        "- 현재 지원하는 확장자만 사용한다.",
        "- 가상의 교육용 데이터만 생성한다.",
        "- 기존 JSON 구조를 유지한다.",
        "- 지원하지 않는 증거를 생성했다고 가정하지 않는다.",
        "- 복사, 이동, 이름 변경 시 확장자를 유지한다.",
        "- 최종 증거에서 확인 가능한 정보만 정답으로 사용한다.",
        "- 정답 유형은 filename, filepath, timestamp를 유지한다.",
        "- 파일의 존재만으로 외부 유출을 단정하지 않는다.",
        "- 사건 설명과 학습 목표도 실제 지원 범위에 맞게 작성한다."
    ])

    return "\n".join(lines)