from ai.evidence_formats import get_supported_extensions


SCENARIO_TEMPLATES = {
    "information_leak": {
        "name": "기업 내부정보 유출 사건",
        "description": (
            "퇴사 예정 직원의 업무용 컴퓨터에서 "
            "기업 내부 기밀자료의 유출 의혹을 조사한다."
        ),
        "objective": (
            "기밀문서를 식별하고 원본과 사본의 "
            "내용 및 저장 경로를 비교한다."
        ),
        "keywords": [
            "기밀", "고객", "계약", "내부자료"
        ],
        "evidence_types": [
            "txt", "pdf", "docx", "xlsx"
        ],
        "analysis_methods": [
            "키워드 검색",
            "파일 내용 비교",
            "파일 메타데이터 분석",
            "해시값 비교"
        ]
    },

    "file_deletion": {
        "name": "중요 업무자료 삭제 사건",
        "description": (
            "내부 감사 직전에 중요 업무자료가 "
            "삭제된 정황을 조사한다."
        ),
        "objective": (
            "삭제된 파일의 이름, 원래 저장 경로와 "
            "휴지통 이동 시각을 확인한다."
        ),
        "keywords": [
            "감사", "보고서", "업무자료", "삭제"
        ],
        "evidence_types": [
            "txt", "pdf", "docx", "xlsx"
        ],
        "analysis_methods": [
            "휴지통 기록 분석",
            "파일 경로 확인",
            "시간 정보 분석",
            "원본 및 사본 비교"
        ]
    },

    "web_transfer": {
        "name": "외부 사이트 자료 반출 의혹",
        "description": (
            "직원이 외부 파일 공유 사이트를 이용하여 "
            "사내 자료를 반출한 의혹을 조사한다."
        ),
        "objective": (
            "외부 사이트 접속 기록과 관련 문서를 "
            "비교하여 자료 반출 정황을 분석한다."
        ),
        "keywords": [
            "외부사이트", "공유", "업로드", "반출"
        ],
        "evidence_types": [
            "txt", "pdf", "browser_db"
        ],
        "analysis_methods": [
            "브라우저 방문 기록 분석",
            "URL 확인",
            "접속 시각 확인",
            "관련 파일 비교"
        ]
    },

    "messenger_leak": {
        "name": "메신저 기밀자료 공유 사건",
        "description": (
            "외부 관계자와의 메신저 대화에서 "
            "기밀문서가 공유된 의혹을 조사한다."
        ),
        "objective": (
            "대화 기록과 첨부파일을 분석하여 "
            "기밀자료 공유 정황을 확인한다."
        ),
        "keywords": [
            "메신저", "첨부파일", "기밀", "전송"
        ],
        "evidence_types": [
            "txt", "pdf", "docx", "messenger_db"
        ],
        "analysis_methods": [
            "메시지 기록 분석",
            "대화 상대방 확인",
            "전송 시각 분석",
            "첨부파일 비교"
        ]
    }
}


def get_scenario_template(scenario_type):
    if scenario_type not in SCENARIO_TEMPLATES:
        raise ValueError(
            f"지원하지 않는 사건 유형: {scenario_type}"
        )

    from copy import deepcopy

    return deepcopy(SCENARIO_TEMPLATES[scenario_type])


def list_scenario_types():
    return [
        {
            "id": key,
            "name": value["name"]
        }
        for key, value in SCENARIO_TEMPLATES.items()
    ]

def build_template_prompt(scenario_type):
    template = get_scenario_template(scenario_type)
    supported = set(get_supported_extensions())
    aliases = {"browser_db": ".db", "messenger_db": ".db"}
    formats = sorted({aliases.get(t, "." + t)
                      for t in template["evidence_types"]}
                     & supported)
    methods = list(template["analysis_methods"])
    objective = template["objective"]

    if scenario_type == "web_transfer":
        if ".db" not in supported:
            objective = "외부 공유 준비와 관련된 문서의 내용, 파일명 및 저장 경로를 조사한다."
            methods = ["키워드 검색", "문서 내용 비교", "파일 경로 확인"]
        else:
            objective = "교육용 합성 사이트 접속 기록과 관련 문서를 비교한다."
            methods = ["합성 SQLite 기록 분석", "관련 문서 비교", "파일 경로 확인"]
    elif scenario_type == "messenger_leak":
        if ".db" not in supported:
            objective = "외부 공유 대상으로 의심되는 문서와 사본의 내용 및 저장 경로를 조사한다."
            methods = ["키워드 검색", "파일 내용 비교", "파일 경로 확인"]
        else:
            objective = "교육용 합성 메시지 기록과 관련 문서를 비교한다."
            methods = ["합성 SQLite 기록 분석", "관련 문서 비교", "파일 경로 확인"]

    return f"""
[사건 유형]
{template['name']}

[사건 배경: 조사 의혹이며 확인된 사실이 아님]
{template['description']}

[기본 학습 목표]
{objective}

[핵심 키워드]
{', '.join(template['keywords'])}

[이 사건에서 권장하는 증거 형식]
{', '.join(formats)}

[목표 분석 방법]
{', '.join(methods)}

[현재 구현 제한]
- 실제 생성 파일은 중앙 증거 형식 지침에서 허용한 형식만 사용한다.
- 권장 형식은 필수 생성 개수가 아니며 기존 난이도 기준을 유지한다.
- 기존 JSON 스키마와 파일 작업 유형을 유지한다.
- 정답 유형은 filename, filepath, timestamp만 사용한다.
- timestamp는 기존 작업의 파일 생성 또는 휴지통 이동 시각만 묻는다.
- 지원하지 않는 증거를 실제로 생성했다고 가정하지 않는다.
- 실제 생성된 증거로 해결 가능한 문제만 생성한다.
- 사건 설명과 학습 목표도 실제 지원 범위에 맞춘다.
- DB가 지원되더라도 교육용 합성 기록만 생성하며 실제 브라우저나 메신저 수집 기록으로 설명하지 않는다.
- 합성 기록 내부의 URL, 메시지, 전송 시각은 분석 단서이며 자동 채점 정답으로 요구하지 않는다.
- 확인 가능한 증거와 사건 의혹을 구분하고 실제 외부 전송을 단정하지 않는다.
"""
