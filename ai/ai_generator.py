from ai.evidence_visibility_validator import (
    validate_evidence_visibility
)
from ai.evidence_formats import build_evidence_prompt
from ai.scenario_templates import build_template_prompt
from ai.scenario_evidence_validator import (
    build_required_evidence_prompt,
    validate_scenario_evidence
)
import os
import json
import re
from pathlib import Path
from copy import deepcopy

from ai.difficulty_generator import (
    build_difficulty_prompt,
    validate_difficulty
)

from dotenv import load_dotenv

from openai import (
    OpenAI,
    APIConnectionError,
    APITimeoutError,
    AuthenticationError,
    PermissionDeniedError,
    RateLimitError,
    APIStatusError
)

from ai.scenario_validator import validate_scenario, validate_metadata, validate_actions
from ai.question_planner import select_question_slots, apply_question_wording
from ai.action_planner import rebuild_action_plan
from ai.question_validator import normalize_questions

from ai.exceptions import (
    AIError,
    AIConfigError,
    AIInputError,
    AIConnectionError,
    AIAuthenticationError,
    AIRateLimitError,
    AIGenerationError
)


ROOT = Path(__file__).resolve().parent.parent

load_dotenv(ROOT / ".env")

MAX_RETRIES = 5
MAX_OBJECTIVE_LENGTH = 1000

ALLOWED_DIFFICULTIES = {
    "easy",
    "medium",
    "hard"
}

# 사건 배경은 작업 계획과 별개로 충분한 조사 맥락을 제공한다.
NARRATIVE_GUIDE = (
    "description은 사건 유형의 요약이나 학습 목표의 반복이 아닌 구체적인 가상 사건 개요입니다. "
    "가상 조직과 담당 부서의 업무 상황, 조사 의뢰가 발생한 경위, 의심 정황, "
    "조사 대상 환경, 학습자의 조사관 역할 및 증거 분석 방향을 자연스러운 한국어 문단으로 작성하세요. "
    "초급도 4~6문장, 중급과 고급은 5~8문장 정도를 권장하며, "
    "난이도에 따라 관련 증거 비교와 증거 선별의 맥락을 구체화하세요. "
    "사건 유형 템플릿의 짧은 소개와 JSON 예시 문구를 그대로 복사하지 마세요. "
    "최종 actions와 문서 내용에 실제로 대응하는 단서만 사용하고, "
    "수행되지 않은 파일 작업이나 실제 외부 전송을 확인된 사실로 표현하지 마세요. "
    "합성 DB는 교육용 합성 기록이라고 명시하고 실제 수집 기록으로 표현하지 마세요. "
    "정답 파일명, 정확한 경로, 시각, 내부 작업 ID는 공개하지 마세요. "
    "objective는 실제 questions에서 요구하는 분석 목표를 구체적으로 요약하세요. "
    "기존 작업 수, 파일 수, 문제 수, 정답 유형과 JSON 구조는 변경하지 마세요."
)

NARRATIVE_REPAIR_GUIDE = (
    "기존 description의 가상 조직, 업무 상황, 조사 의뢰 경위 및 조사관 역할을 유지하세요. "
    "새 작업에 맞지 않는 증거 관련 설명만 수정하고, 배경을 한두 문장으로 축약하지 마세요. "
    "기존 설명이 짧다면 실제 최종 계획과 일치하는 조사 맥락을 보강하여 "
    "초급 4~6문장, 중급과 고급 5~8문장 정도의 자연스러운 사건 개요를 작성하세요. "
    "실행되지 않은 행위나 실제 외부 전송을 단정하지 말고, "
    "정답 파일명, 경로, 시각, 작업 ID를 노출하지 마세요. "
    "교육용 합성 기록은 실제 수집 기록과 구분하세요. "
    "고정된 작업, 출제 조건 및 기존 objective는 변경하지 마세요."
)


REQUIRED_KEYS = {
    "case_title",
    "description",
    "objective",
    "difficulty",
    "actions",
    "questions"
}


# 사용자 입력 검사
def validate_input(objective, difficulty):

    if not isinstance(objective, str):
        raise AIInputError(
            "실습 목표는 문자열이어야 합니다."
        )

    objective = objective.strip()

    if not objective:
        raise AIInputError(
            "실습 목표를 입력해주세요."
        )

    if len(objective) > MAX_OBJECTIVE_LENGTH:
        raise AIInputError(
            f"실습 목표는 {MAX_OBJECTIVE_LENGTH}자 "
            "이하로 입력해주세요."
        )

    if (
        not isinstance(difficulty, str)
        or difficulty not in ALLOWED_DIFFICULTIES
    ):
        raise AIInputError(
            "난이도는 easy, medium, hard 중 "
            "하나여야 합니다."
        )

    # 현재 지원하지 않는 실습 주제
    unsupported = [
        "USB 연결 기록",
        "USB 연결 시각",
        "브라우저 방문 기록",
        "인터넷 방문 기록",
        "레지스트리 수정",
        "악성코드 실행",
        "영구 삭제"
    ]

    normalized_objective = re.sub(
        r"\s+",
        "",
        objective.lower()
    )

    for keyword in unsupported:

        normalized_keyword = re.sub(
            r"\s+",
            "",
            keyword.lower()
        )

        if normalized_keyword in normalized_objective:

            raise AIInputError(
                f"현재 지원하지 않는 실습 주제입니다: "
                f"{keyword}"
            )

    return objective


# API 환경변수 검사
def get_api_config():

    api_key = os.getenv("HAIGPT_API_KEY", "").strip()
    base_url = os.getenv("HAIGPT_BASE_URL", "").strip()
    model = os.getenv("HAIGPT_MODEL", "").strip()

    if not all([api_key, base_url, model]):

        raise AIConfigError(
            "HaiGPT 환경변수가 설정되지 않았습니다."
        )

    if not api_key.isascii():

        raise AIConfigError(
            "API 키에 잘못된 문자가 포함되어 있습니다."
        )

    if any(char.isspace() for char in api_key):

        raise AIConfigError(
            "API 키에 공백이 포함되어 있습니다."
        )

    return api_key, base_url, model


# JSON 데이터 추출
def extract_json(text):

    if not text or not text.strip():

        raise ValueError(
            "AI 응답이 비어 있습니다."
        )

    text = text.strip()

    # 순수 JSON
    try:

        data = json.loads(text)

        if isinstance(data, dict):
            return data

    except json.JSONDecodeError:
        pass

    # 마크다운 및 추가 설명이 포함된 경우
    decoder = json.JSONDecoder()

    for index, char in enumerate(text):

        if char == "{":

            try:

                data, _ = decoder.raw_decode(
                    text[index:]
                )

                if (
                    isinstance(data, dict)
                    and REQUIRED_KEYS.issubset(data)
                ):
                    return data

            except json.JSONDecodeError:
                continue

    raise ValueError(
        "AI 응답에서 올바른 JSON을 찾을 수 없습니다."
    )


# 프롬프트 파일 불러오기
def load_prompt():

    prompt_path = (
        ROOT / "prompts" / "scenario_prompt.md"
    )

    example_path = (
        ROOT / "schemas" / "scenario_example.json"
    )

    try:

        prompt = prompt_path.read_text(
            encoding="utf-8-sig"
        )

        example = example_path.read_text(
            encoding="utf-8-sig"
        )

        example_data = json.loads(example)

        if not isinstance(example_data, dict):
            raise ValueError("JSON 예시는 객체여야 합니다.")

    except (OSError, ValueError) as error:

        raise AIConfigError(
            "프롬프트 또는 JSON 예시 파일을 "
            "확인해주세요."
        ) from error

    return (
        prompt
        + "\n\nJSON 출력 예시:\n"
        + example
        + "\n\n필드 이름을 변경하지 마세요."
        + "\n반드시 JSON 객체만 반환하세요."
        + "\n필수 항목:"
        + "\ncase_title, description, objective,"
        + "\ndifficulty, actions, questions"
    )


# HaiGPT API 호출 및 오류 처리
def request_ai(client, model, messages):

    try:

        response = client.chat.completions.create(
            model=model,
            messages=messages
        )

        if not response.choices:

            raise AIGenerationError(
                "HaiGPT에서 응답을 반환하지 않았습니다."
            )

        return response.choices[0].message.content or ""

    except AuthenticationError:

        raise AIAuthenticationError(
            "HaiGPT API 인증에 실패했습니다. "
            "API 키를 확인해주세요."
        ) from None

    except PermissionDeniedError:

        raise AIAuthenticationError(
            "해당 AI 모델의 사용 권한이 없습니다."
        ) from None

    except RateLimitError:

        raise AIRateLimitError(
            "HaiGPT 사용량 또는 요청 제한을 "
            "초과했습니다."
        ) from None

    except APITimeoutError:

        raise AIConnectionError(
            "HaiGPT 응답 시간이 초과되었습니다."
        ) from None

    except APIConnectionError:

        raise AIConnectionError(
            "HaiGPT 서버에 연결할 수 없습니다."
        ) from None

    except APIStatusError as error:

        raise AIGenerationError(
            f"HaiGPT 요청 실패 "
            f"(HTTP {error.status_code})"
        ) from None


# AI 사건 설계
def generate_scenario(
    objective,
    difficulty="easy",
    scenario_type=None
):

    objective = validate_input(
        objective,
        difficulty
    )

    template_prompt = ""

    if scenario_type is not None:
        try:
            template_prompt = build_template_prompt(
                scenario_type
            )

        except ValueError as error:
            raise AIInputError(str(error)) from error

    api_key, base_url, model = get_api_config()

    system_prompt = load_prompt()

    try:
        difficulty_prompt = (
            ROOT / "prompts" / "difficulty_prompt.md"
        ).read_text(encoding="utf-8-sig")

    except OSError as error:
        raise AIConfigError(
            "난이도별 프롬프트 파일을 확인해주세요."
        ) from error

    system_prompt += "\n\n" + difficulty_prompt
    system_prompt += "\n\n" + build_difficulty_prompt(difficulty)

    if template_prompt:
        system_prompt += "\n\n" + template_prompt

    system_prompt += "\n\n" + build_evidence_prompt()

    system_prompt += (
        "\n\n"
        + build_required_evidence_prompt(scenario_type)
    )
    
    if scenario_type is not None:
        system_prompt += ("\n\n첫 번째 create는 사건의 핵심 PDF/DOCX/XLSX 문서로 구성하세요. "
                          "나머지 파일에는 필수 보조 증거와 일반 업무 문서를 포함하세요. "
                          "합성 DB는 보조 증거로 유지하고 일반 업무 파일에 방해 작업을 구성하세요.")

    system_prompt += "\n\n[사건 개요 및 실습 목표 작성 규칙]\n" + NARRATIVE_GUIDE

    user_prompt = (
        f"실습 목표: {objective}\n"
        f"난이도: {difficulty}\n\n"
        "지정된 JSON 구조를 그대로 사용하세요.\n"
        "필드 이름을 변경하지 마세요.\n"
        "case_title, description, objective, "
        "difficulty, actions, questions를 "
        "반드시 포함하세요."
    )

    messages = [
        {
            "role": "system",
            "content": system_prompt
        },
        {
            "role": "user",
            "content": user_prompt
        }
    ]

    last_error = None
    original_messages = messages[:]
    locked_plan = None
    slots = None
    wording_messages = None
    rebuilt = False

    def validate_complete(scenario):
        scenario = validate_scenario(scenario)
        scenario = validate_scenario_evidence(scenario, scenario_type)
        if scenario["difficulty"] != difficulty:
            raise ValueError("요청한 난이도와 일치하지 않습니다.")
        scenario = normalize_questions(scenario)
        scenario = validate_difficulty(scenario, difficulty)
        return validate_evidence_visibility(scenario)

    with OpenAI(
        api_key=api_key,
        base_url=base_url,
        timeout=120.0,
        max_retries=0
    ) as client:
        for attempt in range(MAX_RETRIES):
            result = request_ai(client, model, messages)
            try:
                if locked_plan is not None:
                    # Accept a plain JSON object or a single Markdown JSON fence.
                    text = result.strip()
                    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL | re.IGNORECASE)
                    payload = json.loads(fenced.group(1) if fenced else text)
                    plan = locked_plan
                    if rebuilt:
                        if not isinstance(payload, dict) or not isinstance(payload.get("description"), str) or not payload["description"].strip():
                            raise ValueError("재구성된 작업에 맞는 description도 작성하세요.")
                        plan = dict(locked_plan, description=payload["description"].strip())
                    return validate_complete(apply_question_wording(plan, slots, payload))

                scenario = extract_json(result)
                # Validate the plan independently before attempting question repair.
                plan_check = dict(scenario, questions=[{}])
                validate_metadata(plan_check)
                if plan_check["difficulty"] != difficulty:
                    raise ValueError("요청한 난이도와 일치하지 않습니다.")
                try:
                    return validate_complete(deepcopy(scenario))
                except ValueError as question_error:
                    # Reuse valid actions first; rebuild only if that fails.
                    try:
                        validate_actions(plan_check["actions"])
                        validate_scenario_evidence(plan_check, scenario_type)
                        slots = select_question_slots(scenario, difficulty, scenario_type)
                        locked_plan = dict(scenario, questions=[])
                        rebuilt = False
                    except ValueError as plan_error:
                        if scenario_type is None:
                            raise
                        try:
                            locked_plan, slots = rebuild_action_plan(scenario, difficulty, scenario_type)
                            rebuilt = True
                        except ValueError as rebuild_error:
                            raise ValueError(f"최초 오류: {question_error} / 작업 검증: {plan_error} / 재구성: {rebuild_error}") from rebuild_error
                    wording_messages = [
                        {"role": "system", "content": (
                            "당신은 교육용 포렌식 실습 문제 작성자입니다. "
                            "제공된 사건과 고정 출제 조건을 기반으로 질문 문장만 작성하세요. "
                            "파일 작업과 출제 대상은 변경하지 마세요. "
                            "각 문항에 실제 문서 내용이나 공통 사건 키워드 단서를 포함하고 "
                            "정답 파일명, 경로, 시각, 작업 ID를 노출하지 마세요. "
                            "filename은 파일명, filepath는 경로 또는 위치, timestamp는 시각을 질문하세요. "
                            "create는 생성/작성/포함된/원본, copy는 복사본/사본, "
                            "move는 이동/옮겨진, rename은 변경/최종, recycle은 휴지통/삭제 표현을 사용하세요. "
                            "생성 시각과 휴지통 이동 시각을 혼동하지 마세요. "
                            "합성 기록은 실제 수집 기록이라고 단정하지 마세요. "
                            "반드시 순수 JSON 객체만 반환하세요. 예: "
                            '{"questions":[{"id":1,"question":"질문 문장"}]}.'
                        )},
                        {"role": "user", "content": json.dumps({
                            "scenario": locked_plan, "fixed_slots": slots,
                            "previous_error": str(question_error)
                        }, ensure_ascii=False)}
                    ]
                    if rebuilt:
                        wording_messages[0]["content"] += (
                            "\n작업이 재구성되었으므로 JSON 최상위에 description 문자열도 작성하세요. "
                            "기존 사건 배경과 문서 내용은 유지하되 새 작업에 맞게 설명하고 "
                            "실제로 수행되지 않은 행위는 단정하지 마세요. "
                            + NARRATIVE_REPAIR_GUIDE
                        )
                    last_error = question_error
                    messages = wording_messages[:]
                    continue

            except ValueError as error:
                last_error = error
                if locked_plan is not None:
                    messages = wording_messages + [
                        {"role": "assistant", "content": result},
                        {"role": "user", "content": (
                            f"질문 작성 오류: {error}\n"
                            "고정 출제 조건은 유지하고 질문 문장만 수정하세요. "
                            "id와 question만 포함한 questions JSON 객체를 반환하세요."
                            + (" 최상위 description도 작성하세요. " + NARRATIVE_REPAIR_GUIDE if rebuilt else "")
                        )}
                    ]
                else:
                    messages = original_messages + [
                        {"role": "assistant", "content": result},
                        {"role": "user", "content": (
                            f"이전 응답의 오류: {error}\n"
                            "오류가 발생한 작업과 그에 의존하는 후속 항목만 수정하세요. "
                            "작업 직전 존재하는 전체 상대 경로를 사용하고, "
                            "질문 action_id와 answer_type을 일치시키세요. "
                            "가능한 정상 파일 내용과 작업 ID를 유지하세요. "
                            "파일 개수 오류라면 누락 파일을 추가하거나 불필요한 파일을 제거하고 난이도와 필수 증거 조건을 맞추세요. "
                            f"실습 목표: {objective}\n난이도: {difficulty}\n"
                            f"사건 유형: {scenario_type or '자유 주제'}\n"
                            "기존 사건 배경과 구체적인 조사 맥락을 유지하고 한두 문장으로 축약하지 마세요. "
                            "수정된 전체 JSON 객체만 반환하세요."
                        )}
                    ]

    raise AIGenerationError(
        f"AI 사건 설계에 {MAX_RETRIES}회 실패했습니다. "
        f"마지막 오류: {last_error}"
    )



if __name__ == "__main__":

    print("===== ForenAI 사건 설계 시스템 =====")

    objective = input("\n실습 목표를 입력하세요: ")

    print("\n난이도를 선택하세요.")
    print("1. 초급 (easy)")
    print("2. 중급 (medium)")
    print("3. 고급 (hard)")

    choice = input("\n난이도 선택: ").strip()

    difficulty_map = {
        "1": "easy",
        "2": "medium",
        "3": "hard"
    }

    if choice not in difficulty_map:
        print("잘못된 난이도 선택입니다.")
        raise SystemExit(1)

    difficulty = difficulty_map[choice]

    try:

        print("\nAI 사건 생성 중...")

        scenario = generate_scenario(
            objective,
            difficulty
        )

        print("\n===== AI 사건 설계 결과 =====")

        print(
            json.dumps(
                scenario,
                ensure_ascii=False,
                indent=4
            )
        )

        file_count = sum(
            action["action"] == "create"
            for action in scenario["actions"]
        )

        print("\n===== 생성 결과 요약 =====")
        print("난이도:", scenario["difficulty"])
        print("생성 파일 수:", file_count)
        print("전체 작업 수:", len(scenario["actions"]))
        print("실습 문제 수:", len(scenario["questions"]))

        print("\nAI 사건 설계 성공!")

    except AIError as error:

        print(f"\n오류 발생: {error}")
        raise SystemExit(1)
