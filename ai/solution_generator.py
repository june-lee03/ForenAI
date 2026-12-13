import json

from copy import deepcopy
from openai import OpenAI

from ai.ai_generator import (
    ROOT,
    get_api_config,
    request_ai
)

from ai.question_validator import action_file_roles, has_recycle_role_conflict

from ai.exceptions import (
    AIConfigError,
    AIGenerationError
)


MAX_RETRIES = 3

SOLUTION_FIELDS = {
    "question_id",
    "solution_steps",
    "explanation",
    "learning_point",
    "limitations"
}


# 풀이 생성 프롬프트 불러오기
def load_solution_prompt():

    path = ROOT / "prompts" / "solution_prompt.md"

    try:

        return path.read_text(encoding="utf-8-sig")

    except OSError as error:

        raise AIConfigError(
            "풀이 생성 프롬프트 파일을 확인해주세요."
        ) from error


# 입력 데이터 검증
def validate_solution_input(scenario, answer_data):

    if not isinstance(scenario, dict):
        raise ValueError("사건 데이터가 올바르지 않습니다.")

    if not isinstance(answer_data, dict):
        raise ValueError("정답 데이터가 올바르지 않습니다.")

    questions = scenario.get("questions")
    answers = answer_data.get("answers")

    if not isinstance(questions, list) or not questions:
        raise ValueError("실습 문제가 없습니다.")

    if not isinstance(answers, list) or not answers:
        raise ValueError("정답 데이터가 없습니다.")

    case_id = answer_data.get("case_id")

    if not isinstance(case_id, str) or not case_id.strip():
        raise ValueError("사건 ID가 없습니다.")

    question_ids = set()

    for question in questions:

        qid = question.get("id")

        if type(qid) is not int or qid in question_ids:
            raise ValueError("잘못되거나 중복된 질문 ID입니다.")

        question_ids.add(qid)

    answer_ids = set()

    for answer in answers:

        qid = answer.get("question_id")

        if type(qid) is not int or qid in answer_ids:
            raise ValueError("잘못되거나 중복된 정답 ID입니다.")

        answer_ids.add(qid)

        for field in [
            "expected_value",
            "evidence_type",
            "evidence_reference"
        ]:

            value = answer.get(field)

            if not isinstance(value, str) or not value.strip():

                raise ValueError(
                    f"질문 {qid}: {field} 정보가 없습니다."
                )

    if question_ids != answer_ids:

        raise ValueError(
            "실습 문제와 정답 ID가 일치하지 않습니다."
        )

    question_types = {
        question["id"]: question["answer_type"]
        for question in questions
    }

    for answer in answers:

        if answer.get("answer_type") != question_types[
            answer["question_id"]
        ]:

            raise ValueError("문제와 정답 유형이 일치하지 않습니다.")

    return True


# AI 응답에서 풀이 JSON 추출
def extract_solution_json(text):

    if not isinstance(text, str) or not text.strip():

        raise ValueError("AI 응답이 비어 있습니다.")

    text = text.strip()

    try:

        data = json.loads(text)

        if isinstance(data, dict) and "solutions" in data:

            return data

    except json.JSONDecodeError:

        pass

    decoder = json.JSONDecoder()

    for index, char in enumerate(text):

        if char != "{":
            continue

        try:

            data, _ = decoder.raw_decode(text[index:])

            if (
                isinstance(data, dict)
                and "solutions" in data
            ):

                return data

        except json.JSONDecodeError:

            continue

    raise ValueError(
        "올바른 풀이 JSON 데이터를 찾을 수 없습니다."
    )


# 생성된 풀이 검증
def validate_solutions(solution_data, answer_data):

    if not isinstance(solution_data, dict):
        raise ValueError("풀이 데이터가 올바르지 않습니다.")

    solutions = solution_data.get("solutions")

    if not isinstance(solutions, list) or not solutions:

        raise ValueError("생성된 풀이가 없습니다.")

    expected_ids = {
        answer["question_id"]
        for answer in answer_data["answers"]
    }

    generated_ids = set()

    for solution in solutions:

        if not isinstance(solution, dict):
            raise ValueError("잘못된 풀이 객체입니다.")

        if set(solution) != SOLUTION_FIELDS:

            raise ValueError(
                "풀이 필드가 누락되었거나 "
                "허용되지 않은 필드가 있습니다."
            )

        qid = solution["question_id"]

        if type(qid) is not int:

            raise ValueError("질문 ID가 정수가 아닙니다.")

        if qid in generated_ids:

            raise ValueError(
                f"질문 {qid}: 풀이가 중복되었습니다."
            )

        generated_ids.add(qid)

        steps = solution["solution_steps"]

        if not isinstance(steps, list):

            raise ValueError(
                f"질문 {qid}: 풀이 단계는 리스트여야 합니다."
            )

        if not 3 <= len(steps) <= 6:

            raise ValueError(
                f"질문 {qid}: 풀이 단계는 3~6개여야 합니다."
            )

        for step in steps:

            if not isinstance(step, str) or not step.strip():

                raise ValueError(
                    f"질문 {qid}: 비어 있는 풀이 단계입니다."
                )

        for field in [
            "explanation",
            "learning_point",
            "limitations"
        ]:

            value = solution[field]

            if not isinstance(value, str) or not value.strip():

                raise ValueError(
                    f"질문 {qid}: {field}가 비어 있습니다."
                )

    if expected_ids != generated_ids:

        raise ValueError(
            "정답 ID와 생성된 풀이 ID가 일치하지 않습니다."
        )

    return solution_data


# 기존 정답에 풀이 추가
def merge_solutions(answer_data, solution_data):

    validate_solutions(solution_data, answer_data)

    result = deepcopy(answer_data)

    solution_map = {
        solution["question_id"]: solution
        for solution in solution_data["solutions"]
    }

    for answer in result["answers"]:

        solution = solution_map[answer["question_id"]]

        answer["solution_steps"] = deepcopy(
            solution["solution_steps"]
        )

        answer["explanation"] = solution["explanation"]

        answer["learning_point"] = solution["learning_point"]

        answer["limitations"] = solution["limitations"]

    return result


# 계획상의 대상 작업과 파일 계보를 AI에 전달한다. 실제 실행 결과라고 단정하지 않는다.
def build_solution_action_context(scenario):
    actions = scenario.get("actions", [])
    roles = action_file_roles(actions)
    action_map = {a["id"]: a for a in actions}
    context = []
    for question in scenario["questions"]:
        aid = question.get("action_id")
        action = action_map.get(aid)
        if action is None:
            continue
        context.append({
            "question_id": question["id"],
            "planned_action": action["action"],
            "planned_source_path": action.get("path"),
            "planned_destination": action.get("destination"),
            "planned_file_role": roles.get(aid),
        })
    return context


def validate_solution_meaning(solution_data, answer_data, action_context):
    contexts = {item["question_id"]: item for item in action_context}
    answers = {item["question_id"]: item for item in answer_data["answers"]}
    for solution in solution_data["solutions"]:
        qid = solution["question_id"]
        context = contexts.get(qid, {})
        if context.get("planned_action") != "recycle" or answers[qid]["evidence_type"] != "recycle_bin":
            continue
        role = context.get("planned_file_role")
        for text in [*solution["solution_steps"], solution["explanation"]]:
            if has_recycle_role_conflict(text, role):
                label = "원본" if role == "original" else "복사본"
                raise ValueError(f"질문 {qid}: 휴지통 이동 대상은 {label}입니다. 대상 파일의 계보와 정답 근거를 일치시키세요.")
    return solution_data


# HaiGPT 기반 풀이 자동 생성
def generate_solution(scenario, answer_data):

    validate_solution_input(scenario, answer_data)

    api_key, base_url, model = get_api_config()

    system_prompt = load_solution_prompt()

    action_context = build_solution_action_context(scenario)
    input_data = {
        "case_title": scenario.get("case_title", ""),
        "description": scenario.get("description", ""),
        "objective": scenario.get("objective", ""),
        "difficulty": scenario.get("difficulty", ""),
        "questions": scenario["questions"],
        "answers": answer_data["answers"],
        "planned_question_actions": action_context
    }

    user_prompt = (
        "다음 사건 정보와 정답 및 증거 정보를 기반으로 "
        "단계별 풀이를 작성하세요.\n"
        "정답과 증거 정보를 변경하거나 추측하지 마세요.\n"
        "JSON 객체만 반환하세요.\n\n"
        + json.dumps(
            input_data,
            ensure_ascii=False,
            indent=2
        )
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

    with OpenAI(
        api_key=api_key,
        base_url=base_url,
        timeout=120.0,
        max_retries=0
    ) as client:

        for attempt in range(MAX_RETRIES):

            response = request_ai(
                client,
                model,
                messages
            )

            try:

                solution_data = extract_solution_json(
                    response
                )

                validate_solutions(
                    solution_data,
                    answer_data
                )

                validate_solution_meaning(solution_data, answer_data, action_context)

                return merge_solutions(
                    answer_data,
                    solution_data
                )

            except ValueError as error:

                last_error = error

                messages.append({
                    "role": "assistant",
                    "content": response
                })

                messages.append({
                    "role": "user",
                    "content": (
                        f"이전 응답의 오류: {error}\n"
                        "오류를 수정하여 다시 작성하세요.\n"
                        "모든 질문의 풀이를 포함하세요.\n"
                        "기존 정답과 증거를 유지하세요.\n"
                        "JSON 객체만 반환하세요."
                    )
                })

    raise AIGenerationError(
        f"AI 풀이 생성에 {MAX_RETRIES}회 실패했습니다. "
        f"마지막 오류: {last_error}"
    )