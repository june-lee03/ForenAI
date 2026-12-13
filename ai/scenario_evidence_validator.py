import json

from ai.evidence_formats import (
    get_extension,
    get_supported_extensions
)


DOCUMENT_EXTENSIONS = {
    ".pdf",
    ".docx",
    ".xlsx"
}


DB_TABLES = {
    "web_transfer": "browser_history",
    "messenger_leak": "messenger_messages"
}


def build_required_evidence_prompt(scenario_type):

    supported = set(get_supported_extensions())
    documents = sorted(
        DOCUMENT_EXTENSIONS & supported
    )

    if scenario_type is None:
        return ""

    lines = ["[사건 유형별 필수 증거 구성]"]

    if scenario_type == "information_leak":

        if len(documents) >= 2:

            lines.append(
                f"- {', '.join(documents)} 중 "
                "서로 다른 2종 이상을 생성한다."
            )

    elif scenario_type == "file_deletion":

        if documents:
            lines.append(
                f"- {', '.join(documents)} 중 "
                "하나 이상의 문서를 생성한다."
            )

        lines.append(
            "- 조사 대상 문서를 휴지통으로 이동한다."
        )

    elif scenario_type in DB_TABLES:

        if ".db" in supported:

            table = DB_TABLES[scenario_type]

            lines.append(
                f"- {table} 테이블을 포함하는 "
                "교육용 합성 DB를 생성한다."
            )

        if documents:

            lines.append(
                f"- {', '.join(documents)} 중 "
                "하나 이상의 관련 문서를 생성한다."
            )

    lines.extend([
        "- 필수 증거는 기존 파일 생성 개수 안에서 구성한다.",
        "- 기존 난이도 조건을 변경하지 않는다.",
        "- 관련 증거에는 공통 사건 키워드를 포함한다.",
        "- 실제 외부 전송이나 정보 유출을 단정하지 않는다.",
        "- DB 내부 데이터는 분석 단서로만 사용한다.",
        "- 기존 정답 유형을 유지한다."
    ])

    return "\n".join(lines)


def validate_scenario_evidence(scenario, scenario_type):

    if scenario_type is None:
        return scenario

    supported = set(get_supported_extensions())

    available_documents = (
        DOCUMENT_EXTENSIONS & supported
    )

    actions = scenario["actions"]

    created_files = [
        action for action in actions
        if action["action"] == "create"
    ]

    document_types = {
        get_extension(action["path"])
        for action in created_files
        if get_extension(action["path"])
        in available_documents
    }

    if scenario_type == "information_leak":

        required_count = min(
            2, len(available_documents)
        )

        if len(document_types) < required_count:

            raise ValueError(
                "내부정보 유출 사건에는 서로 다른 "
                f"문서 형식이 {required_count}종 "
                "이상 필요합니다."
            )

    elif scenario_type == "file_deletion":

        if available_documents and not document_types:

            raise ValueError(
                "업무자료 삭제 사건에는 문서 파일이 "
                "하나 이상 필요합니다."
            )

        recyclable_extensions = (
            available_documents
            if available_documents
            else {".txt"}
        )

        recycled_documents = [
            action for action in actions
            if action["action"] == "recycle"
            and get_extension(action["path"])
            in recyclable_extensions
        ]

        if not recycled_documents:

            raise ValueError(
                "업무자료 삭제 사건에는 조사 대상 "
                "문서의 휴지통 이동 작업이 필요합니다."
            )

    elif scenario_type in DB_TABLES:

        if available_documents and not document_types:

            raise ValueError(
                "사건과 관련된 문서 파일이 "
                "하나 이상 필요합니다."
            )

        if ".db" in supported:

            required_table = DB_TABLES[scenario_type]
            found = False

            for action in created_files:

                if get_extension(action["path"]) != ".db":
                    continue

                data = json.loads(action["content"])

                table = data.get("table", "records").strip()

                if table == required_table:
                    found = True
                    break

            if not found:

                raise ValueError(
                    f"{required_table} 테이블을 포함한 "
                    "교육용 DB 증거가 필요합니다."
                )

    else:

        raise ValueError(
            f"지원하지 않는 사건 유형: {scenario_type}"
        )

    return scenario