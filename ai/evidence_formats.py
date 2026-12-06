import csv
import io
import json
import re
import math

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
        "content_rule": "제목과 본문이 포함된 문자열로 작성한다.",
        "analysis_methods": [
            "문서 내용 분석",
            "파일 형식 식별",
            "문서 비교"
        ]
    },

    ".docx": {
        "name": "Word 문서",
        "content_rule": "제목과 문단으로 구성된 문자열로 작성한다.",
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
            "수식이 아닌 일반 데이터로 작성한다. "
            "음수 데이터는 사용할 수 있다."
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
            "records, browser_history, messenger_messages, "
            "file_events, email_logs 테이블만 사용한다. "
            "컬럼명은 영문 또는 밑줄로 시작하고 영문, 숫자, 밑줄만 사용한다. "
            "id 및 대소문자만 다른 컬럼명은 금지한다. "
            "모든 레코드의 컬럼 구성은 동일해야 한다. "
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


# 현재 실제 지원하는 확장자
SUPPORTED_EXTENSIONS = frozenset({
    ".txt",
    ".pdf",
    ".docx",
    ".xlsx",
    ".db"
})

# 향후 지원할 전체 확장자
PLANNED_EXTENSIONS = frozenset(
    EVIDENCE_FORMATS.keys()
)


ALLOWED_DB_TABLES = {
    "records",
    "browser_history",
    "messenger_messages",
    "file_events",
    "email_logs"
}

SAFE_SQL_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")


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


def validate_csv_content(content):

    try:
        rows = list(
            csv.reader(
                io.StringIO(content),
                strict=True
            )
        )

    except csv.Error as error:
        raise ValueError(
            "잘못된 CSV 형식입니다."
        ) from error

    if len(rows) < 2:
        raise ValueError(
            "CSV에는 헤더와 데이터가 필요합니다."
        )

    headers = rows[0]
    column_count = len(headers)

    if column_count < 2:
        raise ValueError(
            "CSV에는 두 개 이상의 열이 필요합니다."
        )

    if any(not header.strip() for header in headers):
        raise ValueError(
            "CSV 헤더가 비어 있습니다."
        )

    if len(set(h.strip().casefold() for h in headers)) != column_count:
        raise ValueError(
            "CSV 헤더가 중복되었습니다."
        )

    for row in rows:

        if len(row) != column_count:
            raise ValueError(
                "CSV의 모든 행은 열 개수가 같아야 합니다."
            )

    return content


def validate_db_content(content):

    try:
        data = json.loads(content)

    except json.JSONDecodeError as error:
        raise ValueError(
            "DB content는 JSON 문자열이어야 합니다."
        ) from error

    if not isinstance(data, dict):
        raise ValueError(
            "DB 데이터는 JSON 객체여야 합니다."
        )

    table = data.get("table", "records")

    if (
        not isinstance(table, str)
        or table not in ALLOWED_DB_TABLES
    ):
        raise ValueError(
            "허용되지 않은 DB 테이블입니다."
        )

    records = data.get("records")

    if not isinstance(records, list) or not records:
        raise ValueError(
            "DB records는 비어 있지 않은 리스트여야 합니다."
        )

    columns = None

    for record in records:

        if not isinstance(record, dict) or not record:
            raise ValueError(
                "각 DB 레코드는 JSON 객체여야 합니다."
            )

        normalized_columns = set()

        for column in record:
            if not SAFE_SQL_IDENT_RE.fullmatch(column):
                raise ValueError(f"허용되지 않은 DB 컬럼명: {column}")

            normalized = column.casefold()

            if normalized == "id":
                raise ValueError("id는 자동 생성되는 예약 컬럼입니다.")

            if normalized in normalized_columns:
                raise ValueError(f"중복된 DB 컬럼명: {column}")

            normalized_columns.add(normalized)

        if columns is None:
            columns = set(record.keys())

        elif set(record.keys()) != columns:
            raise ValueError(
                "DB 레코드의 컬럼 구성이 일치하지 않습니다."
            )

        for value in record.values():

            if not isinstance(
                value, (str, int, float, bool, type(None))
            ):
                raise ValueError(
                    "DB 값은 기본 데이터 유형이어야 합니다."
                )

            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError("DB 값에 NaN 또는 Infinity를 사용할 수 없습니다.")

    return content


def validate_content(path, content):

    extension = get_extension(path)

    if extension not in EVIDENCE_FORMATS:
        raise ValueError(
            f"정의되지 않은 파일 형식: {extension}"
        )

    if not isinstance(content, str):
        raise ValueError(
            "content는 문자열이어야 합니다."
        )

    if extension == ".txt":
        return content

    if not content.strip():
        raise ValueError(
            "파일 내용이 비어 있습니다."
        )

    if extension == ".xlsx":
        return validate_csv_content(content)

    if extension == ".db":
        return validate_db_content(content)

    return content
