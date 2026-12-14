"""app.py - ForenAI Streamlit 서비스 (C 담당)

실행: streamlit run app.py
호출 순서는 명세서 6장 그대로:
generate_scenario -> validate_scenario -> execute_scenario(내부에서 collect_evidence)
-> generate_answer -> generate_solution -> generate_package
A/B 모듈이 없으면 service/mock_backend.py 의 mock 을 쓰고, 화면에 경고를 표시한다.
"""
from __future__ import annotations

import copy
import html
import importlib
import json
import os
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import streamlit as st

from service.answer_generator import generate_answer
from service.grading import grade_answer
from service.package_generator import generate_package
from service.presenter import (
    action_rows,
    question_rows,
    student_answer_rows,
    teacher_answer_rows,
)

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

REAL_OUTPUT_DIR = os.environ.get("OUTPUT_DIR", "outputs")
MOCK_OUTPUT_DIR = str(Path(REAL_OUTPUT_DIR) / "mock_dev")
OUTPUT_DIR = REAL_OUTPUT_DIR
from service.mock_backend import mock_execute_scenario

# ---------------------------------------------------------------- A/B 모듈 로드
MOCK_NOTES: list[str] = []
try:
    from ai.ai_generator import generate_scenario
    from ai.scenario_validator import validate_scenario
except ImportError as exc:
    from service.mock_backend import mock_generate_scenario as generate_scenario
    from service.mock_backend import mock_validate_scenario as validate_scenario

    MOCK_NOTES.append(f"A(AI) 모듈을 불러오지 못해 mock 사용 중: {exc}")

try:
    from forensic.vm_controller import execute_scenario
except ImportError as exc:
    from service.mock_backend import mock_execute_scenario as execute_scenario

    MOCK_NOTES.append(f"B(포렌식) 모듈을 불러오지 못해 mock 사용 중: {exc}")

try:
    from ai.solution_generator import generate_solution
except ImportError:
    generate_solution = None

try:  # 선택 기능: Autopsy MCP 어댑터 (B 구현, 12/5까지)
    from mcp_tools.autopsy_connector import query_evidence
except ImportError:
    query_evidence = None

try:
    from mcp_tools.autopsy_connector import (
        check_autopsy_status, create_autopsy_case, open_autopsy_case, delete_autopsy_case,
    )
except ImportError:
    check_autopsy_status = create_autopsy_case = open_autopsy_case = delete_autopsy_case = None

STATUS_LABEL = {"verified": "검증됨", "not_found": "일치 기록 없음", "unavailable": "미검증(연결 불가)"}


# ---------------------------------------------------------------- 보조 함수
def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def list_cases() -> list[str]:
    root = Path(OUTPUT_DIR)
    if not root.is_dir():
        return []
    return sorted(
        p.name
        for p in root.iterdir()
        if (OUTPUT_DIR == MOCK_OUTPUT_DIR or not p.name.startswith("mock_"))
        and (p / "student" / "questions.json").is_file() and (p / "teacher" / "answers.json").is_file()
    )


def load_case(case_id: str) -> dict:
    """outputs/{case_id}/ 에서 사건 자료를 읽는다 (화면 새로고침 후에도 유지)."""
    root = Path(OUTPUT_DIR) / case_id
    return {
        "root": root,
        "scenario": read_json(root / "scenario.json"),
        "result": read_json(root / "execution_result.json"),
        "answer": read_json(root / "teacher" / "answers.json"),
    }


def run_pipeline(
    objective: str,
    difficulty: str,
    progress,
    mock_mode: bool = False,
    scenario_type: str | None = None,
) -> dict:
    if not mock_mode and MOCK_NOTES:
        raise RuntimeError("실제 모듈을 불러올 수 없습니다. 개발용 테스트 모드를 선택하세요.")
    if mock_mode and any(note.startswith("A(") for note in MOCK_NOTES):
        raise RuntimeError("AI 모듈을 불러올 수 없습니다.")

    progress("1/6 사건 계획 생성 중")

    scenario = generate_scenario(
        objective,
        difficulty,
        scenario_type=scenario_type
    )

    progress("2/6 계획 검증 중")

    scenario = validate_scenario(scenario)

    progress("3/6 VM 실행 및 증거 수집 중")

    if mock_mode:
        scenario = dict(scenario)
        scenario["case_title"] = "[MOCK - 배포 금지] " + scenario["case_title"]
        scenario["description"] = (
            "개발용 가상 데이터입니다. 실제 VM 또는 Autopsy에서 확인한 증거가 아닙니다. "
            + scenario["description"]
        )
        result = mock_execute_scenario(scenario, output_dir=MOCK_OUTPUT_DIR)
    else:
        result = execute_scenario(scenario)

    if result["status"] != "success":

        raise RuntimeError(
            result.get("error") or "VM 작업 실패"
        )

    progress("4/6 정답 생성 중")

    answer = generate_answer(
        scenario,
        result
    )

    progress("5/6 AI 단계별 풀이 생성 중")

    solution_data = None
    solution_error = None

    try:

        if generate_solution is None:

            solution_error = "AI 풀이 생성 모듈을 불러올 수 없습니다."

        else:

            enriched_answer = generate_solution(
                scenario,
                answer
            )

            if mock_mode:
                for item in enriched_answer["answers"]:
                    item["limitations"] = (
                        "MOCK 테스트용 풀이: 실제 증거로 검증되지 않았습니다. "
                        + item["limitations"]
                    )

            solution_data = {
                "solutions": [
                    {
                        "question_id": item["question_id"],
                        "solution_steps": item["solution_steps"],
                        "explanation": item["explanation"],
                        "learning_point": item["learning_point"],
                        "limitations": item["limitations"]
                    }
                    for item in enriched_answer["answers"]
                ]
            }

            answer = enriched_answer

    except Exception as exc:

        solution_error = str(exc)

    progress("6/6 자료 패키지 생성 중")

    packages = generate_package(
        scenario,
        result,
        output_dir=MOCK_OUTPUT_DIR if mock_mode else REAL_OUTPUT_DIR,
        solution_data=solution_data
    )

    return {
        "scenario": scenario,
        "result": result,
        "answer": answer,
        "packages": packages,
        "solution_error": solution_error
    }

def verify_with_mcp(case_id: str, answer: dict, student: dict):
    """원본 근거 조회. 연결이 없으면 '미검증'으로 돌려준다 (mock 을 성공으로 위장하지 않는다)."""
    if case_id.startswith("mock_"):
        return {"status": "unavailable", "records": [], "error": "MOCK 자료는 원본 증거 검증 대상이 아닙니다."}
    if query_evidence is None:
        return {"status": "unavailable", "records": [], "error": "Autopsy MCP 어댑터가 연결되지 않았습니다."}
    types = {a["question_id"]: a["answer_type"] for a in answer["answers"]}
    path = ts = None
    for item in student["answers"]:
        kind = types.get(item["question_id"])
        if kind in ("filename", "filepath") and path is None:
            path = item["submitted_value"]
        if kind == "timestamp" and ts is None:
            ts = item["submitted_value"]
    if not path:
        return None
    try:
        return query_evidence(case_id, path, ts)
    except Exception as exc:  # noqa: BLE001 - 연결 실패는 미검증으로 표시
        return {"status": "unavailable", "records": [], "error": str(exc)}


# ---------------------------------------------------------------- 화면 공통 설정
NAV_CREATE = "🆕 사건 생성"
NAV_CASE = "📄 결과·채점"
NAV_HISTORY = "🗂 사건 이력"
NAV_ITEMS = [NAV_CREATE, NAV_CASE, NAV_HISTORY]

MODE_REAL = "실제 포렌식 모드"
MODE_MOCK = "개발용 테스트 모드 (Mock)"

DIFFICULTY_LABEL = {"easy": "초급", "medium": "중급", "hard": "고급"}
DIFFICULTY_ICON = {"easy": "🟢", "medium": "🟡", "hard": "🔴"}
DIFFICULTY_HINT = {
    "easy": "단일 증거 탐색 · 파일 3개, 문제 2개",
    "medium": "관련 파일 비교 · 파일 5개, 문제 3개",
    "hard": "증거 선별·교차 비교 · 파일 7개, 문제 4개",
}

SCENARIO_TYPES = {
    None: "자유 주제 (기존 방식)",
    "information_leak": "내부정보 유출",
    "file_deletion": "업무자료 삭제",
    "web_transfer": "외부 사이트 반출",
    "messenger_leak": "메신저 자료 공유",
}
SCENARIO_HINT = {
    None: "실습 목표를 직접 입력해 사건을 만듭니다.",
    "information_leak": "회사 내부 자료가 외부로 유출된 정황을 조사합니다.",
    "file_deletion": "중요 업무 문서가 삭제·이동된 기록을 추적합니다.",
    "web_transfer": "외부 사이트로 자료가 반출된 의혹을 조사합니다. 교육용 합성 기록과 관련 문서를 비교합니다.",
    "messenger_leak": "메신저로 기밀 자료가 공유된 정황을 조사합니다. 교육용 합성 기록과 관련 문서를 비교합니다.",
}

PIPELINE_STEPS = [
    "사건 계획 생성 (AI)",
    "계획 검증",
    "VM 실행 및 증거 수집",
    "정답 생성",
    "단계별 풀이 생성 (AI)",
    "학생용·교수용 자료 패키지 생성",
]

CUSTOM_CSS = """
<style>
.block-container { padding-top: 1.8rem; padding-bottom: 4rem; }
.fa-hero {
    padding: 1.3rem 1.6rem; border-radius: 16px; margin-bottom: 1.2rem;
    background: linear-gradient(135deg, #1f3a5f 0%, #2f6f8f 100%); color: #ffffff;
}
.fa-hero-title { font-size: 1.9rem; font-weight: 800; letter-spacing: -0.02em; line-height: 1.2; }
.fa-hero-sub { font-size: 1rem; opacity: .92; margin: .25rem 0 .75rem 0; }
.fa-badge {
    display: inline-block; padding: .18rem .7rem; border-radius: 999px; margin-right: .4rem;
    font-size: .78rem; font-weight: 700; color: #ffffff;
    border: 1px solid rgba(255,255,255,.45); background: rgba(255,255,255,.16);
}
.fa-badge.real { background: rgba(46,204,113,.30); }
.fa-badge.mock { background: rgba(241,196,15,.35); }
.fa-chip {
    display: inline-block; padding: .16rem .65rem; border-radius: 999px; margin: 0 .35rem .3rem 0;
    font-size: .78rem; font-weight: 700;
    border: 1px solid rgba(128,128,128,.40); background: rgba(128,128,128,.12);
}
.fa-chip.warn { border-color: rgba(241,196,15,.75); background: rgba(241,196,15,.20); }
div[data-testid="stMetric"] {
    padding: .65rem .85rem; border-radius: 12px;
    border: 1px solid rgba(128,128,128,.25); background: rgba(128,128,128,.06);
}
div[data-testid="stExpander"] { border-radius: 10px; }
button[kind="primary"] { font-weight: 700; }
</style>
"""

_SECRET_NAME_HINTS = ("KEY", "PASSWORD", "SECRET", "TOKEN")


def redact(text) -> str:
    """오류 메시지에 API 키·VM 비밀번호 등이 섞여 있으면 가린다 (화면 노출 방지)."""
    text = str(text)
    for name, value in os.environ.items():
        if value and len(value) >= 4 and any(hint in name.upper() for hint in _SECRET_NAME_HINTS):
            text = text.replace(value, "***")
    return text


def badge(text: str, kind: str = "") -> str:
    return f'<span class="fa-badge {kind}">{html.escape(text)}</span>'


def chip(text: str, kind: str = "") -> str:
    return f'<span class="fa-chip {kind}">{html.escape(text)}</span>'


def diff_text(value: str) -> str:
    return f"{DIFFICULTY_ICON.get(value, '')} {DIFFICULTY_LABEL.get(value, value)}".strip()


def go_to(target: str) -> None:
    st.session_state["menu"] = target
    st.session_state["show_settings"] = False


def close_settings() -> None:
    st.session_state["show_settings"] = False


def toggle_settings() -> None:
    st.session_state["show_settings"] = not st.session_state.get("show_settings", False)


def page_header(title: str, description: str) -> None:
    st.markdown(f"## {title}")
    st.caption(description)


def case_label(case_id: str) -> str:
    try:
        info = read_json(Path(OUTPUT_DIR) / case_id / "student" / "questions.json")
        return f"{info['case_title']}  ·  {DIFFICULTY_LABEL.get(info['difficulty'], info['difficulty'])}  ·  {case_id}"
    except Exception:  # noqa: BLE001 - 라벨 생성 실패 시 ID만 표시
        return case_id


def pick_case(label: str):
    """사건 목록에서 하나를 고른다. 방금 만든 사건이 기본 선택."""
    cases = list_cases()
    if not cases:
        return None
    last = st.session_state.get("last_case_id")
    index = cases.index(last) if last in cases else len(cases) - 1
    return st.selectbox(label, cases, index=index, format_func=case_label)


def module_status_rows() -> list[tuple[str, bool]]:
    return [
        ("AI 시나리오 생성", not any(n.startswith("A(") for n in MOCK_NOTES)),
        ("포렌식 VM 실행", not any(n.startswith("B(") for n in MOCK_NOTES)),
        ("AI 풀이 생성", generate_solution is not None),
        ("Autopsy MCP 조회", query_evidence is not None),
    ]


def render_status_banner() -> None:
    if mock_mode:
        st.warning("🧪 **MOCK 개발용 테스트 모드** — 실제 디스크 이미지가 아닙니다. 실습 자료로 배포하지 마세요.")
    if MOCK_NOTES:
        blocking = True if not mock_mode else any(n.startswith("A(") for n in MOCK_NOTES)
        box = st.error if blocking else st.info
        box(
            "필요한 모듈이 연결되지 않았습니다."
            + (" 이 상태에서는 사건을 생성할 수 없습니다." if blocking else " 개발용 테스트 모드로는 사용할 수 있습니다.")
        )
        with st.expander("연결 오류 상세 보기"):
            for note in MOCK_NOTES:
                st.code(redact(note), language=None)


# ---------------------------------------------------------------- 환경 설정 (.env · config · VirtualBox · Autopsy)
ENV_FILE = Path(__file__).resolve().parent / ".env"
_ENV_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")

# (환경변수 이름, 화면 라벨, 비밀값 여부)
ENV_AI = [
    ("HAIGPT_API_KEY", "HaiGPT API 키", True),
    ("HAIGPT_BASE_URL", "HaiGPT API 주소", False),
    ("HAIGPT_MODEL", "모델 이름", False),
]
ENV_VM = [
    ("VM_NAME", "VM 이름", False),
    ("VM_SNAPSHOT", "기준 스냅샷 이름", False),
    ("VM_USERNAME", "VM 계정", False),
    ("VM_PASSWORD", "VM 비밀번호", True),
    ("VBOXMANAGE_PATH", "VBoxManage 실행 파일 경로", False),
]
ENV_GENERAL = [
    ("OUTPUT_DIR", "생성 결과 저장 폴더", False),
    ("CONFIG_PATH", "설정 파일 경로", False),
]

# VirtualBox·Autopsy 설정용 함수를 버튼으로 연결하는 등록부.
# 연결할 함수가 정해지면 아래 형식으로 추가한다. (비어 있으면 버튼이 나타나지 않음)
# 예) {"group": "virtualbox", "label": "스냅샷 상태 확인", "module": "forensic.vm_controller",
#      "function": "함수이름", "args": (), "kwargs": {}, "confirm": False, "description": "설명"}
SETUP_ACTIONS: list[dict] = []


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] == '"':
        return re.sub(r'\\(["\\])', r"\1", value[1:-1])
    if len(value) >= 2 and value[0] == value[-1] == "'":
        return value[1:-1]
    return value


def read_env_file() -> dict[str, str]:
    values: dict[str, str] = {}
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text(encoding="utf-8-sig").splitlines():
            matched = _ENV_LINE.match(line)
            if matched and not line.lstrip().startswith("#"):
                values[matched.group(1)] = _unquote(matched.group(2))
    return values


def format_env_value(value: str) -> str:
    if value != value.strip() or any(ch in value for ch in "#\"'\n"):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'
    return value


def write_env_updates(updates: dict[str, str]) -> None:
    """.env 의 해당 줄만 바꾸고(없으면 끝에 추가) 나머지 줄·주석은 그대로 둔다. 직전 내용은 .env.bak 에 보관."""
    raw = ""
    if ENV_FILE.is_file():
        with ENV_FILE.open("r", encoding="utf-8-sig", newline="") as handle:
            raw = handle.read()  # newline="" 로 읽어야 원래 줄바꿈(CRLF)을 알아낼 수 있다
    newline = "\r\n" if "\r\n" in raw else "\n"
    lines = raw.splitlines()
    if ENV_FILE.is_file():
        shutil.copyfile(ENV_FILE, ENV_FILE.with_name(".env.bak"))
    remaining = dict(updates)
    for index, line in enumerate(lines):
        matched = _ENV_LINE.match(line)
        if matched and not line.lstrip().startswith("#") and matched.group(1) in remaining:
            key = matched.group(1)
            lines[index] = f"{key}={format_env_value(remaining.pop(key))}"
    for key, value in remaining.items():
        lines.append(f"{key}={format_env_value(value)}")
    with ENV_FILE.open("w", encoding="utf-8", newline="") as handle:
        handle.write(newline.join(lines) + newline)
    for key, value in updates.items():
        os.environ[key] = value


def settings_summary() -> list[str]:
    key_ok = bool(os.environ.get("HAIGPT_API_KEY"))
    vbox = os.environ.get("VBOXMANAGE_PATH", "")
    vbox_ok = bool(vbox) and Path(vbox).is_file()
    return [
        f"{'✅' if key_ok else '⚠️'} AI 키 {'설정됨' if key_ok else '미설정'}",
        f"{'✅' if vbox_ok else '⚠️'} VBoxManage {'경로 확인됨' if vbox_ok else '경로 확인 필요'}",
        f"🖥 VM: {os.environ.get('VM_NAME') or '-'} · {os.environ.get('VM_SNAPSHOT') or '-'}",
    ]


def env_inputs(fields: list, file_values: dict[str, str]) -> dict[str, str]:
    entered: dict[str, str] = {}
    for key, label, secret in fields:
        current = file_values.get(key, os.environ.get(key, ""))
        if secret:
            state = "설정됨" if current else "미설정"
            entered[key] = st.text_input(
                label, type="password", key=f"cfg_{key}",
                placeholder=f"변경할 때만 입력합니다 (현재: {state})",
            )
        else:
            entered[key] = st.text_input(label, value=current, key=f"cfg_{key}")
    return entered


def save_env_section(entered: dict[str, str], fields: list) -> None:
    secret_keys = {key for key, _label, secret in fields if secret}
    updates = {}
    for key, value in entered.items():
        value = value.strip()
        if key in secret_keys and not value:
            continue  # 비밀값은 비워 두면 기존 값을 유지
        updates[key] = value
    try:
        write_env_updates(updates)
    except OSError as exc:
        st.error(f".env 저장 실패: {redact(exc)}")
        return
    st.success("저장했습니다. 변경한 항목: " + ", ".join(updates))
    st.caption("현재 실행 중인 앱에는 바로 적용됩니다. 시작할 때 한 번만 읽는 값(저장 폴더, AI 키 등)은 앱을 다시 시작해야 반영될 수 있습니다.")


# ---- VirtualBox 점검 (읽기 전용 명령만 실행)
def run_vboxmanage(vbox_path: str, *args: str, timeout: int = 20) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            [vbox_path, *args], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return -1, "시간 초과"
    except OSError as exc:
        return -1, str(exc)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def find_vboxmanage_candidates() -> list[str]:
    candidates = []
    found = shutil.which("VBoxManage")
    if found:
        candidates.append(found)
    for raw in (
        r"C:\Program Files\Oracle\VirtualBox\VBoxManage.exe",
        r"C:\Program Files (x86)\Oracle\VirtualBox\VBoxManage.exe",
        "/usr/bin/VBoxManage",
        "/usr/local/bin/VBoxManage",
        "/Applications/VirtualBox.app/Contents/MacOS/VBoxManage",
    ):
        if Path(raw).is_file() and raw not in candidates:
            candidates.append(raw)
    return candidates


def check_virtualbox(vbox_path: str, vm_name: str, snapshot: str) -> dict:
    """{"rows": [(상태, 항목, 설명)], "vms": [...], "snapshots": [...]} — 상태: ok / warn / error"""
    rows: list[tuple[str, str, str]] = []
    info = {"rows": rows, "vms": [], "snapshots": []}
    vbox_path = vbox_path.strip()
    if not vbox_path:
        rows.append(("error", "VBoxManage 경로", "경로가 비어 있습니다."))
        return info
    if vbox_path.lower().endswith(".lnk"):
        rows.append(("error", "VBoxManage 경로", "바로가기(.lnk)가 아니라 VBoxManage.exe 실행 파일을 가리켜야 합니다."))
        return info
    if not Path(vbox_path).is_file():
        rows.append(("error", "VBoxManage 경로", "해당 경로에 파일이 없습니다."))
        return info
    if not Path(vbox_path).name.lower().startswith("vboxmanage"):
        rows.append(("error", "VBoxManage 경로", "VBoxManage 실행 파일이 아닙니다."))
        return info

    code, out = run_vboxmanage(vbox_path, "--version")
    if code != 0:
        rows.append(("error", "VBoxManage 실행", redact(out.strip()) or "실행에 실패했습니다."))
        return info
    rows.append(("ok", "VBoxManage 실행", f"버전 {out.strip()}"))

    code, out = run_vboxmanage(vbox_path, "list", "vms")
    if code != 0:
        rows.append(("error", "VM 목록", redact(out.strip()) or "VM 목록을 읽지 못했습니다."))
        return info
    info["vms"] = re.findall(r'^"(.*)" \{', out, flags=re.MULTILINE)
    vm_name = vm_name.strip()
    if not vm_name or vm_name.startswith("-"):
        rows.append(("error", "VM 이름", "VM 이름이 비어 있거나 올바르지 않습니다."))
        return info
    if vm_name not in info["vms"]:
        shown = ", ".join(info["vms"]) or "없음"
        rows.append(("error", "VM 등록", f"'{vm_name}' VM을 찾지 못했습니다. 등록된 VM: {shown}"))
        return info
    rows.append(("ok", "VM 등록", f"'{vm_name}' VM이 등록되어 있습니다."))

    code, out = run_vboxmanage(vbox_path, "snapshot", vm_name, "list", "--machinereadable")
    if code != 0 and "does not have any snapshots" in out:
        info["snapshots"] = []
    elif code != 0:
        rows.append(("error", "스냅샷 목록", redact(out.strip()) or "스냅샷 목록을 읽지 못했습니다."))
        return info
    else:
        info["snapshots"] = re.findall(r'^SnapshotName(?:-\d+)?="(.*)"', out, flags=re.MULTILINE)
    snapshot = snapshot.strip()
    if snapshot in info["snapshots"]:
        rows.append(("ok", "기준 스냅샷", f"'{snapshot}' 스냅샷이 있습니다."))
    else:
        shown = ", ".join(info["snapshots"]) or "없음"
        rows.append(("error", "기준 스냅샷", f"'{snapshot}' 스냅샷을 찾지 못했습니다. 현재 스냅샷: {shown}"))
    return info


def render_check_rows(rows: list) -> None:
    for status, title, detail in rows:
        text = f"**{title}** — {detail}"
        (st.success if status == "ok" else st.warning if status == "warn" else st.error)(text)


# ---- config 파일
def list_config_files() -> list[Path]:
    files: list[Path] = []
    seen: set[Path] = set()
    candidate = os.environ.get("CONFIG_PATH", "config.json")
    paths = [Path(candidate)] if candidate else []
    config_dir = Path("config")
    if config_dir.is_dir():
        paths += sorted(config_dir.glob("*.json"))
    for path in paths:
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if path.is_file() and resolved not in seen:
            seen.add(resolved)
            files.append(path)
    return files


def save_config_file(path: Path, text: str) -> str | None:
    """JSON 검증 후 저장. 성공하면 None, 실패하면 오류 문구를 돌려준다. 저장 전 내용은 outputs/.config_backup 에 보관."""
    try:
        json.loads(text)
    except json.JSONDecodeError as exc:
        return f"JSON 형식 오류 (줄 {exc.lineno}, 열 {exc.colno}): {exc.msg}"
    try:
        backup_to_outputs(path)
        with path.open("w", encoding="utf-8", newline="") as handle:
            handle.write(text if text.endswith("\n") else text + "\n")
    except OSError as exc:
        return f"저장 실패: {redact(exc)}"
    return None


# ---- VM 프로필 (.config/vm_profiles.json) — 프로필이 여러 개일 때 셀렉트박스로 고른다
PROFILE_FILE = Path(".config") / "vm_profiles.json"
_ACTIVE_KEYS = ("active_profile", "active", "default_profile", "default", "current_profile", "current", "selected_profile", "selected")
_NAME_KEYS = ("name", "profile_name", "profile", "id", "label")
_SECRET_FIELD_HINTS = ("password", "passwd", "secret", "token", "api_key", "apikey")
# 프로필 값을 아래 .env 입력란에 채울 때 쓰는 필드 이름 후보 (비밀값은 채우지 않음)
FILL_ALIASES = {
    "VM_NAME": ("vm_name", "machine_name", "machine", "vm"),
    "VM_SNAPSHOT": ("snapshot", "snapshot_name", "base_snapshot", "clean_snapshot"),
    "VM_USERNAME": ("username", "user", "guest_user", "guest_username"),
    "VBOXMANAGE_PATH": ("vboxmanage_path", "vboxmanage"),
}


def _is_secret_field(key) -> bool:
    return any(hint in str(key).lower() for hint in _SECRET_FIELD_HINTS)


def mask_secrets(value):
    """화면에 보여 줄 때 비밀번호 같은 값은 ***로 가린다."""
    if isinstance(value, dict):
        return {k: ("***" if _is_secret_field(k) and isinstance(v, str) and v else mask_secrets(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [mask_secrets(v) for v in value]
    return value


def restore_secrets(new, original):
    """저장할 때 ***로 남아 있는 비밀값은 원래 값으로 되돌린다."""
    if isinstance(new, dict) and isinstance(original, dict):
        restored = {}
        for key, value in new.items():
            if _is_secret_field(key) and value == "***" and isinstance(original.get(key), str):
                restored[key] = original[key]
            else:
                restored[key] = restore_secrets(value, original.get(key))
        return restored
    if isinstance(new, list) and isinstance(original, list):
        return [restore_secrets(v, original[i] if i < len(original) else None) for i, v in enumerate(new)]
    return new


def backup_to_outputs(path: Path) -> None:
    backup_dir = Path(REAL_OUTPUT_DIR) / ".config_backup"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    shutil.copyfile(path, backup_dir / f"{path.name}.{stamp}.bak")


def load_profiles(path: Path) -> dict | None:
    """프로필 파일을 읽어 구조를 판별한다.
    파일이 없으면 None, 읽기 실패·미지원 구조면 {"error": 문구}, 성공하면 {"data", "shape", "names", "name_key", "active_key", "active"}.
    지원 구조: {"profiles": {이름: {...}}} / {"profiles": [{...}]} / {이름: {...}} / [{...}]"""
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"error": f"프로필 파일을 읽지 못했습니다: {redact(exc)}"}

    if isinstance(data, dict) and isinstance(data.get("profiles"), dict):
        shape, collection = "profiles_dict", data["profiles"]
    elif isinstance(data, dict) and isinstance(data.get("profiles"), list):
        shape, collection = "profiles_list", data["profiles"]
    elif isinstance(data, list) and data and all(isinstance(item, dict) for item in data):
        shape, collection = "top_list", data
    elif isinstance(data, dict) and any(isinstance(v, dict) for v in data.values()):
        shape, collection = "top_dict", data
    else:
        return {"error": "프로필 구조를 인식하지 못했습니다. 'config 파일' 탭에서 직접 수정하세요."}

    name_key = None
    if shape in ("profiles_list", "top_list"):
        for key in _NAME_KEYS:
            if collection and isinstance(collection[0].get(key), str):
                name_key = key
                break
        names = [str(item.get(name_key, f"#{i + 1}")) if name_key else f"#{i + 1}" for i, item in enumerate(collection) if isinstance(item, dict)]
    else:
        names = [k for k, v in collection.items() if isinstance(v, dict)]

    active_key = active = None
    if isinstance(data, dict):
        for key in _ACTIVE_KEYS:
            if isinstance(data.get(key), str):
                active_key, active = key, data[key]
                break
    return {"data": data, "shape": shape, "names": names, "name_key": name_key, "active_key": active_key, "active": active}


def _profile_index(info: dict, name: str) -> int:
    return info["names"].index(name)


def get_profile(info: dict, name: str) -> dict:
    data, shape = info["data"], info["shape"]
    if shape == "profiles_dict":
        return data["profiles"][name]
    if shape == "top_dict":
        return data[name]
    items = data["profiles"] if shape == "profiles_list" else data
    return [item for item in items if isinstance(item, dict)][_profile_index(info, name)]


def set_profile(info: dict, name: str, new: dict) -> None:
    data, shape = info["data"], info["shape"]
    if shape == "profiles_dict":
        data["profiles"][name] = new
    elif shape == "top_dict":
        data[name] = new
    else:
        items = data["profiles"] if shape == "profiles_list" else data
        items[_profile_index(info, name)] = new


def add_profile(info: dict, new_name: str, base: dict) -> None:
    data, shape = info["data"], info["shape"]
    if new_name in info["names"]:
        raise ValueError("같은 이름의 프로필이 이미 있습니다.")
    clone = copy.deepcopy(base)
    if shape == "profiles_dict":
        data["profiles"][new_name] = clone
    elif shape == "top_dict":
        data[new_name] = clone
    else:
        if not info["name_key"]:
            raise ValueError("프로필 이름 필드를 알 수 없어 복제할 수 없습니다.")
        clone[info["name_key"]] = new_name
        (data["profiles"] if shape == "profiles_list" else data).append(clone)


def write_profiles(info: dict) -> str | None:
    try:
        backup_to_outputs(PROFILE_FILE)
        with PROFILE_FILE.open("w", encoding="utf-8", newline="") as handle:
            handle.write(json.dumps(info["data"], ensure_ascii=False, indent=2) + "\n")
    except OSError as exc:
        return f"저장 실패: {redact(exc)}"
    return None


def fill_vm_inputs(profile: dict) -> None:
    """선택한 프로필의 값을 아래 VM 설정 입력란에 채운다 (비밀번호는 채우지 않음). 저장은 따로 눌러야 한다."""
    lowered = {str(k).lower(): v for k, v in profile.items() if isinstance(v, (str, int, float))}
    filled = []
    for env_key, aliases in FILL_ALIASES.items():
        for alias in aliases:
            if alias in lowered and str(lowered[alias]).strip():
                st.session_state[f"cfg_{env_key}"] = str(lowered[alias])
                filled.append(f"{env_key} ← {alias}")
                break
    if filled:
        st.session_state["profile_msg"] = ("ok", "입력란에 채웠습니다: " + ", ".join(filled) + ". 확인한 뒤 'VirtualBox 설정 저장'을 누르세요.")
    else:
        st.session_state["profile_msg"] = ("error", "이 프로필에서 채울 수 있는 항목(VM 이름, 스냅샷, 계정, 경로)을 찾지 못했습니다.")


def _rerun() -> None:
    (getattr(st, "rerun", None) or st.experimental_rerun)()


def render_vm_profiles() -> None:
    st.markdown("##### VM 프로필")
    message = st.session_state.pop("profile_msg", None)
    if message:
        (st.success if message[0] == "ok" else st.error)(message[1])
    info = load_profiles(PROFILE_FILE)
    if info is None:
        st.info(f"`{PROFILE_FILE.as_posix()}` 파일이 없습니다. VM 프로필을 만들면 이곳에서 선택할 수 있습니다.")
        return
    if "error" in info:
        st.error(info["error"])
        return
    names = info["names"]
    if not names:
        st.warning("프로필이 비어 있습니다.")
        return

    pending = st.session_state.pop("vm_profile_pending", None)
    if pending in names:
        st.session_state["vm_profile_select"] = pending
    if st.session_state.get("vm_profile_select") not in names:
        st.session_state.pop("vm_profile_select", None)
    default = names.index(info["active"]) if info.get("active") in names else 0
    selected = st.selectbox("프로필 선택", names, index=default, key="vm_profile_select",
                            help=f"{PROFILE_FILE.as_posix()}에 있는 VM 프로필 목록입니다.")
    raw = get_profile(info, selected)
    if info["active_key"]:
        st.caption("⭐ 현재 사용 프로필" if selected == info["active"] else "현재 사용 중인 프로필이 아닙니다.")

    with st.container(border=True):
        text = st.text_area(
            "프로필 내용 (비밀번호 등은 ***로 가려집니다)",
            value=json.dumps(mask_secrets(raw), ensure_ascii=False, indent=2),
            height=220, key=f"profile_edit_{selected}",
        )
        cols = st.columns(3 if info["active_key"] else 2)
        cols[0].button("📥 아래 VM 설정에 채우기", key="profile_fill", on_click=fill_vm_inputs, args=(raw,), use_container_width=True)
        if cols[1].button("💾 프로필 저장", key="profile_save", use_container_width=True):
            try:
                edited = json.loads(text)
                if not isinstance(edited, dict):
                    raise ValueError("프로필은 { } 형태의 JSON 객체여야 합니다.")
            except (json.JSONDecodeError, ValueError) as exc:
                st.error(f"프로필 JSON 오류: {exc}")
            else:
                set_profile(info, selected, restore_secrets(edited, raw))
                error = write_profiles(info)
                st.session_state["profile_msg"] = ("error", error) if error else ("ok", f"'{selected}' 프로필을 저장했습니다. (파일 형식은 들여쓰기 2칸으로 정리됩니다)")
                _rerun()
        if info["active_key"] and cols[2].button("⭐ 사용 프로필로 지정", key="profile_activate", use_container_width=True,
                                                  disabled=selected == info["active"]):
            info["data"][info["active_key"]] = selected
            error = write_profiles(info)
            st.session_state["profile_msg"] = ("error", error) if error else ("ok", f"사용 프로필을 '{selected}'(으)로 지정했습니다.")
            _rerun()

    with st.expander("➕ 선택한 프로필을 복제해 새 프로필 만들기"):
        new_name = st.text_input("새 프로필 이름", key="profile_new_name").strip()
        if st.button("복제", key="profile_clone", disabled=not new_name):
            try:
                add_profile(info, new_name, raw)
            except ValueError as exc:
                st.error(str(exc))
            else:
                error = write_profiles(info)
                if error:
                    st.error(error)
                else:
                    st.session_state["vm_profile_pending"] = new_name
                    st.session_state["profile_msg"] = ("ok", f"'{new_name}' 프로필을 만들었습니다.")
                    _rerun()
    st.divider()


def render_setup_actions(group: str) -> None:
    actions = [a for a in SETUP_ACTIONS if a.get("group") == group]
    if not actions:
        st.caption("연결된 설정 함수가 아직 없습니다.")
        return
    for index, action in enumerate(actions):
        with st.container(border=True):
            st.markdown(f"**{action['label']}**")
            if action.get("description"):
                st.caption(action["description"])
            confirmed = True
            if action.get("confirm"):
                confirmed = st.checkbox("실행 내용을 확인했습니다", key=f"setup_ok_{group}_{index}")
            if st.button("실행", key=f"setup_run_{group}_{index}", disabled=not confirmed):
                try:
                    func = getattr(importlib.import_module(action["module"]), action["function"])
                    outcome = func(*action.get("args", ()), **action.get("kwargs", {}))
                except Exception as exc:  # noqa: BLE001
                    st.error(f"실행 실패: {redact(exc)}")
                else:
                    st.success("실행을 마쳤습니다.")
                    if outcome is not None:
                        st.code(redact(json.dumps(outcome, ensure_ascii=False, indent=2, default=str)), language="json")


def settings_ai(file_values: dict[str, str]) -> None:
    st.markdown("##### HaiGPT 연결")
    st.caption("API 키는 화면에 표시되지 않습니다. 변경할 때만 입력하세요.")
    entered = env_inputs(ENV_AI, file_values)
    if st.button("💾 AI 설정 저장", type="primary", key="save_ai"):
        save_env_section(entered, ENV_AI)


def settings_vm(file_values: dict[str, str]) -> None:
    render_vm_profiles()
    st.markdown("##### VirtualBox · VM 설정 (.env)")
    entered = env_inputs(ENV_VM, file_values)

    with st.expander("🔍 VBoxManage 경로 자동 탐지"):
        if st.button("설치 위치 찾기", key="find_vbox"):
            st.session_state["vbox_candidates"] = find_vboxmanage_candidates()
        candidates = st.session_state.get("vbox_candidates")
        if candidates is not None:
            if not candidates:
                st.info("기본 설치 위치에서 VBoxManage를 찾지 못했습니다. 직접 경로를 입력하세요.")
            for number, path in enumerate(candidates):
                left, right = st.columns([4, 1])
                left.code(path, language=None)
                right.button("사용", key=f"use_vbox_{number}", on_click=lambda p=path: st.session_state.update({"cfg_VBOXMANAGE_PATH": p}))

    save_col, check_col = st.columns(2)
    if save_col.button("💾 VirtualBox 설정 저장", type="primary", key="save_vm", use_container_width=True):
        save_env_section(entered, ENV_VM)
    if check_col.button("🩺 VirtualBox 점검", key="check_vm", use_container_width=True):
        st.session_state["vbox_check"] = check_virtualbox(
            entered["VBOXMANAGE_PATH"], entered["VM_NAME"], entered["VM_SNAPSHOT"]
        )
    result = st.session_state.get("vbox_check")
    if result:
        st.markdown("##### 점검 결과")
        render_check_rows(result["rows"])
        if result["vms"]:
            st.caption("등록된 VM: " + ", ".join(result["vms"]))
        if result["snapshots"]:
            st.caption("스냅샷: " + ", ".join(result["snapshots"]))
        st.caption("점검은 읽기 전용 명령(버전, VM 목록, 스냅샷 목록)만 실행하며 VM을 시작하거나 바꾸지 않습니다.")

    st.divider()
    st.markdown("##### 설정 함수")
    render_setup_actions("virtualbox")


def settings_autopsy() -> None:
    st.markdown("##### Autopsy · MCP 연결")
    if query_evidence is None:
        st.warning("Autopsy MCP 어댑터(`mcp_tools.autopsy_connector.query_evidence`)를 불러오지 못했습니다.")
    else:
        st.success("Autopsy MCP 어댑터를 불러왔습니다.")
    st.caption("Autopsy 사용 방법은 `docs/forensic_autopsy_user_guide.md`를 참고하세요. 연결 값이 config 파일에 있다면 'config 파일' 탭에서 수정합니다.")
    render_autopsy_status("settings")
    st.divider()
    st.markdown("##### 설정 함수")
    render_setup_actions("autopsy")


def settings_general(file_values: dict[str, str]) -> None:
    st.markdown("##### 일반")
    entered = env_inputs(ENV_GENERAL, file_values)
    if st.button("💾 일반 설정 저장", type="primary", key="save_general"):
        if not entered["OUTPUT_DIR"].strip():
            st.error("생성 결과 저장 폴더는 비워 둘 수 없습니다.")
        else:
            save_env_section(entered, ENV_GENERAL)


def settings_config_file() -> None:
    st.markdown("##### config 파일")
    files = list_config_files()
    if not files:
        st.info("수정할 JSON 설정 파일을 찾지 못했습니다. (`CONFIG_PATH` 파일 또는 `config/*.json`)")
        return
    path = st.selectbox("파일 선택", files, format_func=str)
    try:
        original = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        st.error(f"파일을 읽지 못했습니다: {redact(exc)}")
        return
    st.caption("비밀번호나 키가 들어 있을 수 있으니 화면을 공유할 때 주의하세요. 저장하기 전 내용은 `outputs/.config_backup`에 보관됩니다.")
    text = st.text_area("내용", value=original, height=360, key=f"cfg_file_{path}")
    check_col, save_col = st.columns(2)
    if check_col.button("✅ JSON 검증", key="check_cfg", use_container_width=True):
        try:
            json.loads(text)
        except json.JSONDecodeError as exc:
            st.error(f"JSON 형식 오류 (줄 {exc.lineno}, 열 {exc.colno}): {exc.msg}")
        else:
            st.success("올바른 JSON 형식입니다.")
    if save_col.button("💾 config 저장", type="primary", key="save_cfg", use_container_width=True):
        error = save_config_file(path, text)
        if error:
            st.error(error)
        else:
            st.success(f"{path} 저장 완료")


def page_settings():
    page_header("환경 설정", ".env 값과 config 파일을 화면에서 수정하고, VirtualBox·Autopsy 연결을 점검합니다.")
    st.info("저장하면 `.env`가 갱신되고 직전 내용은 `.env.bak`에 보관됩니다. `.env`와 `.env.bak`은 Git에 올라가지 않도록 `.gitignore`에 있어야 합니다.")
    file_values = read_env_file()
    tab_ai, tab_vm, tab_autopsy, tab_general, tab_config = st.tabs(
        ["🔑 AI 연결", "🖥 VirtualBox", "🧭 Autopsy·MCP", "📁 일반", "📄 config 파일"]
    )
    with tab_ai:
        settings_ai(file_values)
    with tab_vm:
        settings_vm(file_values)
    with tab_autopsy:
        settings_autopsy()
    with tab_general:
        settings_general(file_values)
    with tab_config:
        settings_config_file()
    st.divider()
    st.button("← 설정 닫기", on_click=close_settings, key="close_settings_bottom")


# ---------------------------------------------------------------- 화면 구성 (공통 레이아웃)
st.set_page_config(page_title="ForenAI 교수자", page_icon="🔎", layout="wide")
if st.get_option("server.address") not in ("127.0.0.1", "localhost", "::1"):
    st.error("교수자 서버는 localhost에만 바인딩해야 합니다. start_teacher.ps1로 실행하세요.")
    st.stop()
st.markdown(CUSTOM_CSS, unsafe_allow_html=True)

if st.session_state.get("menu") not in NAV_ITEMS:
    st.session_state["menu"] = NAV_CREATE
st.session_state.setdefault("show_settings", False)

with st.sidebar:
    st.markdown("### 🔎 ForenAI · 교수자")
    st.caption("AI 디지털 포렌식 실습 케이스 생성기")
    menu = st.radio("메뉴", NAV_ITEMS, key="menu", on_change=close_settings)
    st.divider()
    mode_label = st.radio(
        "실행 환경",
        [MODE_REAL, MODE_MOCK],
        help="Mock 모드는 개발 확인용 가짜 데이터를 만듭니다. 실제 증거가 아니므로 배포하면 안 됩니다.",
    )
    mock_mode = mode_label == MODE_MOCK
    st.divider()
    st.markdown("**환경 설정**")
    for line in settings_summary():
        st.caption(line)
    st.button(
        "← 설정 닫기" if st.session_state["show_settings"] else "⚙️ 환경 설정 열기",
        on_click=toggle_settings,
        use_container_width=True,
        key="toggle_settings_btn",
    )
    st.divider()
    st.markdown("**모듈 상태**")
    for name, ok in module_status_rows():
        st.caption(f"{'✅' if ok else '⚠️'} {name}" + ("" if ok else " (미연결)"))

OUTPUT_DIR = MOCK_OUTPUT_DIR if mock_mode else REAL_OUTPUT_DIR

st.markdown(
    '<div class="fa-hero">'
    '<div class="fa-hero-title">ForenAI · 교수자</div>'
    '<div class="fa-hero-sub">실습 목표를 입력하면 AI가 사건을 설계하고, 증거 자료와 정답지를 자동으로 만듭니다.</div>'
    + (badge("MOCK · 배포 금지", "mock") if mock_mode else badge("실제 포렌식 모드", "real"))
    + "</div>",
    unsafe_allow_html=True,
)
render_status_banner()


# ---------------------------------------------------------------- 1. 사건 생성
def run_generation(objective: str, difficulty: str, scenario_type, auto_share: bool = True) -> None:
    total = len(PIPELINE_STEPS)
    bar = st.progress(0.0, text="준비 중")
    with st.status("사건을 생성하고 있습니다…", expanded=True) as box:

        def progress(message: str) -> None:
            matched = re.match(r"\s*(\d+)\s*/\s*(\d+)", message)
            step = int(matched.group(1)) if matched else 0
            bar.progress(min(max((step - 1) / total, 0.0), 1.0), text=message)
            box.write(f"▸ {message}")

        try:
            case = run_pipeline(
                objective,
                difficulty,
                progress,
                mock_mode=mock_mode,
                scenario_type=scenario_type,
            )
        except Exception as exc:  # noqa: BLE001 - 모든 실패는 오류로 표시하고 배포 중단
            box.update(label="사건 생성 실패", state="error", expanded=True)
            st.session_state.pop("last_case_id", None)
            st.error(f"사건 생성 실패 (자료 배포 중단): {redact(exc)}")
            return
        box.update(label="사건 생성 완료", state="complete", expanded=False)

    bar.progress(1.0, text="완료")
    st.session_state["last_case_id"] = case["result"]["case_id"]
    st.success("✅ 사건 생성이 완료되었습니다.")
    if case.get("solution_error"):
        st.warning("AI 풀이 생성 미완료: " + redact(case["solution_error"]))
    if mock_mode:
        st.warning("MOCK 자료입니다. 실습 자료로 배포하지 마세요.")
    elif auto_share:
        from service.classroom_ui import publish_and_display
        publish_and_display(Path(REAL_OUTPUT_DIR) / case["result"]["case_id"])
    st.button("📄 결과·채점으로 이동", on_click=go_to, args=(NAV_CASE,), use_container_width=True)


def page_create():
    page_header("사건 생성", "사건 유형과 난이도를 고르고 실습 목표를 입력하면 AI가 사건을 설계합니다.")
    form_col, guide_col = st.columns([3, 2], gap="large")

    with form_col:
        with st.container(border=True):
            st.markdown("##### ① 사건 유형")
            scenario_type = st.selectbox(
                "사건 유형",
                options=list(SCENARIO_TYPES),
                format_func=lambda value: SCENARIO_TYPES[value],
                index=1,
                label_visibility="collapsed",
            )
            st.caption(SCENARIO_HINT[scenario_type])

            st.markdown("##### ② 난이도")
            difficulty = st.selectbox(
                "난이도",
                ["easy", "medium", "hard"],
                format_func=diff_text,
                label_visibility="collapsed",
            )
            st.caption(DIFFICULTY_HINT[difficulty])

            st.markdown("##### ③ 실습 목표")
            objective = st.text_area(
                "실습 목표",
                placeholder="예: 삭제된 파일명과 이동 시각 확인",
                height=110,
                label_visibility="collapsed",
            )
            auto_share = st.checkbox("사건 생성 후 학생용 외부 링크 자동 발급", value=not mock_mode, disabled=mock_mode)
            st.caption("체크하면 실제 학생용 자료가 인터넷에 공개됩니다. 가상 정보로만 테스트하세요.")
            run = st.button("🚀 사건 생성", type="primary", use_container_width=True)

    with guide_col:
        with st.container(border=True):
            st.markdown("##### 생성 과정")
            st.markdown("\n".join(f"{i}. {step}" for i, step in enumerate(PIPELINE_STEPS, start=1)))
            st.caption("VM 실행 단계는 시간이 걸릴 수 있습니다. 완료될 때까지 기다려 주세요.")
        with st.container(border=True):
            st.markdown("##### 알아 두세요")
            st.markdown(
                "- 학생에게는 **학생용 ZIP만** 배포합니다.\n"
                "- 정답·풀이·작업 목록은 **교수용 자료**입니다.\n"
                "- Mock 모드의 결과는 **배포 금지**입니다."
            )

    if run:
        if not objective.strip():
            st.error("실습 목표를 입력하세요.")
            return
        run_generation(objective.strip(), difficulty, scenario_type, auto_share)


# ---------------------------------------------------------------- 2. 결과 · 채점 (한 화면)
def open_case(case_id: str) -> None:
    st.session_state["last_case_id"] = case_id
    go_to(NAV_CASE)


def render_autopsy_status(key: str) -> None:
    if check_autopsy_status is None:
        st.info("Autopsy 상태 확인 함수를 불러올 수 없습니다.")
        return
    state = f"autopsy_status_{key}"
    if st.button("🔌 Autopsy·MCP 상태 확인", key=f"check_{state}"):
        try:
            st.session_state[state] = check_autopsy_status()
        except Exception as exc:
            st.session_state.pop(state, None)
            st.error(redact(exc))
    status = st.session_state.get(state)
    if status:
        st.caption("마지막 점검 결과 (현재 상태는 다시 확인하세요)")
        for label, field in [("설치", "installed"), ("MCP 설정", "mcp_config_enabled"),
                             ("MCP 서버", "server_running"), ("사건 열림", "case_open")]:
            st.write(f"{'✅' if status.get(field) else '⚪'} {label}")
        st.write("열린 사건: " + str(status.get("open_case_name") or "없음"))
        if status.get("error"):
            st.caption(redact(status["error"]))


def autopsy_case_paths(root: Path, case_id: str) -> list[Path]:
    """Only accept exact case files inside dedicated nested Autopsy folders."""
    root = root.resolve()
    base = root / "autopsy_cases"
    if base.resolve() != base or not base.is_dir():
        return []
    found = []
    for path in base.glob("*/*.aut"):
        if (path.is_file() and path.stem == case_id and path.resolve() == path
                and path.parent.parent == base
                and path.parent.name.startswith(case_id + "_")
                and len(list(path.parent.glob("*.aut"))) == 1
                and not any((path.parent / name).exists() for name in (
                    "evidence.raw", "scenario.json", "execution_result.json",
                    "student", "teacher", "student_case.zip", "teacher_answer.zip"))):
            found.append(path)
    return sorted(found)


def render_autopsy_manager(case_id: str, root: Path) -> None:
    with st.container(border=True):
        st.markdown("##### 🧭 Autopsy 원본 증거 관리")
        if mock_mode or case_id.startswith("mock_"):
            st.info("Mock 사건은 Autopsy 관리 대상이 아닙니다.")
            return
        if any(fn is None for fn in (check_autopsy_status, create_autopsy_case,
                                     open_autopsy_case, delete_autopsy_case)):
            st.warning("Autopsy 관리 함수를 불러오지 못했습니다.")
            return
        root = root.resolve()
        if root.parent != Path(REAL_OUTPUT_DIR).resolve() or root.name != case_id:
            st.error("안전하지 않은 사건 경로입니다.")
            return
        base = root / "autopsy_cases"
        evidence = root / "evidence.raw"
        if base.resolve() != base or evidence.resolve() != evidence:
            st.error("연결된 외부 경로는 사용할 수 없습니다.")
            return
        prefix = f"autopsy_{case_id}"
        msg = st.session_state.pop(prefix + "_message", None)
        if msg:
            st.success(msg)
        paths = autopsy_case_paths(root, case_id)
        st.caption("등록 전에는 Autopsy를 완전히 종료하세요. 기본 분석(Ingest)은 실행하지 않습니다.")
        if st.button("📁 Autopsy 사건 자동 등록", key=prefix + "_create",
                     disabled=not evidence.is_file() or bool(paths)):
            try:
                with st.spinner("Autopsy 사건 등록 중"):
                    outcome = create_autopsy_case(case_id, evidence, base, run_ingest=False)
                if outcome.get("status") != "created" or not autopsy_case_paths(root, case_id):
                    raise RuntimeError("등록 결과 또는 사건 파일을 확인하지 못했습니다.")
                st.session_state[prefix + "_message"] = "Autopsy 사건 등록 완료"
                st.session_state.pop(f"autopsy_status_{case_id}", None)
                _rerun()
            except Exception as exc:
                st.error(redact(exc))
        if paths:
            target = st.selectbox("Autopsy 사건 파일", paths,
                                  format_func=lambda p: str(p.relative_to(base)), key=prefix + "_target")
            if st.button("📂 Autopsy 사건 열기", key=prefix + "_open"):
                try:
                    if target not in autopsy_case_paths(root, case_id):
                        raise ValueError("사건 파일이 변경되었습니다.")
                    outcome = open_autopsy_case(target, auto_enable_mcp=True)
                    if outcome.get("status") != "launched":
                        raise RuntimeError("Autopsy 실행 결과를 확인하지 못했습니다.")
                    st.session_state.pop(f"autopsy_status_{case_id}", None)
                    st.success("실행 요청 완료. 사건이 열린 뒤 아래 상태 확인을 누르세요.")
                except Exception as exc:
                    st.error(redact(exc))
            with st.expander("Autopsy 사건 삭제"):
                st.warning("Autopsy를 완전히 종료하세요. 선택한 Autopsy 분석 폴더만 삭제하며 원본 RAW와 실습 자료는 유지합니다.")
                st.code(str(target.parent), language=None)
                confirmed = st.checkbox("위 Autopsy 사건 폴더 삭제에 동의합니다.", key=prefix + "_confirm_" + target.parent.name)
                if st.button("Autopsy 사건 삭제", key=prefix + "_delete", disabled=not confirmed):
                    try:
                        if target not in autopsy_case_paths(root, case_id):
                            raise ValueError("삭제 대상이 변경되었습니다.")
                        outcome = delete_autopsy_case(target, confirm=True)
                        if outcome.get("status") != "deleted" or target.exists():
                            raise RuntimeError("삭제 완료 여부를 확인하지 못했습니다.")
                        st.session_state[prefix + "_message"] = "Autopsy 사건 삭제 완료"
                        st.session_state.pop(f"autopsy_status_{case_id}", None)
                        _rerun()
                    except Exception as exc:
                        st.error(redact(exc))
        else:
            st.info("등록된 Autopsy 사건이 없습니다.")
        render_autopsy_status(case_id)


def page_case():
    page_header("결과 · 채점", "사건 내용을 확인하고, 문제 바로 아래에서 답안을 작성해 채점합니다.")
    case_id = pick_case("사건 선택")
    if not case_id:
        st.info("먼저 '🆕 사건 생성'에서 사건을 만드세요.")
        return
    case = load_case(case_id)
    scenario, result, answer, root = case["scenario"], case["result"], case["answer"], case["root"]
    questions = read_json(root / "student" / "questions.json")
    actions = scenario.get("actions", [])

    # ---- 사건 요약
    st.markdown(f"### {scenario['case_title']}")
    chips = chip(diff_text(scenario.get("difficulty", "")))
    chips += chip("MOCK · 배포 금지", "warn") if case_id.startswith("mock_") else chip("실제 모드 생성")
    st.markdown(chips, unsafe_allow_html=True)
    created = datetime.fromtimestamp((root / "scenario.json").stat().st_mtime)
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("난이도", DIFFICULTY_LABEL.get(scenario.get("difficulty", ""), scenario.get("difficulty", "-")))
    m2.metric("문제 수", len(questions["questions"]))
    m3.metric("작업 수", len(actions))
    m4.metric("생성 시각", created.strftime("%m-%d %H:%M"))

    with st.container(border=True):
        st.markdown("##### 📋 사건 개요")
        st.write(scenario["description"])
        st.markdown("**실습 목표**")
        st.write(scenario["objective"])

    render_autopsy_manager(case_id, root)

    # ---- 1. 문제와 답안 작성 (문제 바로 아래에 답안란)
    st.markdown("### 1. 문제와 답안 작성")
    st.caption("시각은 시간대가 포함된 ISO 8601로 입력합니다. 예: 2026-11-24T09:30:15Z 또는 2026-11-24T18:30:15+09:00")
    items = []
    for q in questions["questions"]:
        with st.container(border=True):
            st.markdown(f"**문제 {q['id']}.** {q['question']}")
            key = f"{case_id}_{q['id']}"
            c1, c2, c3 = st.columns([2, 1.3, 2])
            value = c1.text_input("답", key=f"{key}_v", placeholder="파일명, 경로 또는 시각")
            etype = c2.text_input("근거 종류", key=f"{key}_t")
            eref = c3.text_input("근거 식별자", key=f"{key}_r")
            items.append({"question_id": q["id"], "submitted_value": value,
                          "evidence_type": etype, "evidence_reference": eref})

    # ---- 2. 채점
    state_key = f"graded_{case_id}"
    st.markdown("### 2. 채점")
    if st.button("📝 채점하기", type="primary", use_container_width=True, key=f"grade_btn_{case_id}"):
        student = {"case_id": case_id, "answers": items}
        try:
            graded = grade_answer(student, answer)
        except ValueError as exc:
            st.session_state.pop(state_key, None)
            st.error(f"채점 입력 오류: {redact(exc)}")
        else:
            mcp = verify_with_mcp(case_id, answer, student)
            st.session_state[state_key] = {"graded": graded, "mcp": mcp, "items": items}

    saved = st.session_state.get(state_key)
    if saved:
        render_grade_result(saved, items)
    else:
        st.caption("답안을 입력한 뒤 '채점하기'를 누르면 결과가 여기에 표시됩니다.")

    # ---- 3. 정답지 · 풀이 · 배포 자료 (채점 아래 칸)
    st.divider()
    st.markdown("### 3. 정답지 · 풀이 · 배포 자료")
    tab_teacher, tab_student = st.tabs(["🧑‍🏫 교수용", "🎓 학생용"])

    with tab_teacher:
        with st.container(border=True):
            st.markdown("##### 교수용 정답지")
            st.dataframe(teacher_answer_rows(answer), use_container_width=True, hide_index=True)

            st.markdown("##### AI 단계별 풀이 및 해설")
            question_map = {q["id"]: q["question"] for q in questions["questions"]}
            for item in answer["answers"]:
                render_solution(item, question_map.get(item["question_id"], ""))

            st.download_button(
                "⬇️ 교수용 ZIP 다운로드",
                data=(root / "teacher_answer.zip").read_bytes(),
                file_name="MOCK_teacher_answer.zip" if mock_mode else "teacher_answer.zip",
                mime="application/zip",
                key=f"{case_id}_teacher_zip",
            )

    with tab_student:
        with st.container(border=True):
            st.markdown("##### 학생용 답안지 (입력한 답안)")
            st.dataframe(student_answer_rows(items, answer), use_container_width=True, hide_index=True)
            st.download_button(
                "⬇️ 학생용 ZIP 다운로드",
                data=(root / "student_case.zip").read_bytes(),
                file_name="MOCK_student_case.zip" if mock_mode else "student_case.zip",
                mime="application/zip",
                key=f"{case_id}_student_zip",
            )
            st.caption("MOCK 자료는 배포 금지입니다." if mock_mode else "학생에게는 학생용 ZIP만 배포하세요.")

    from service.classroom_ui import render as render_classroom
    render_classroom(root, mock_mode)

    # ---- 교수용 상세 (접어 둠)
    with st.expander("🧩 교수용 상세 시나리오 · 증거 정보 (학생에게 배포 금지)"):
        st.warning("교수용 자료입니다. 작업 목록과 대상 작업은 학생에게 배포하지 마세요.")
        st.markdown("**작업 순서** — 이 순서대로 VM에서 실행됩니다.")
        st.dataframe(action_rows(scenario), use_container_width=True, hide_index=True)
        st.markdown("**문제와 대상 작업**")
        st.dataframe(question_rows(scenario), use_container_width=True, hide_index=True)
        st.markdown("**증거 이미지 경로**")
        st.code(str(result.get("evidence_path", "")), language=None)
        st.markdown("**SHA-256**")
        st.code(str(result.get("sha256", "")), language=None)


# ---------------------------------------------------------------- 채점 결과·풀이 표시 도우미
def render_solution(item: dict, question_text: str) -> None:
    qid = item["question_id"]
    title = question_text if len(question_text) <= 40 else question_text[:40] + "…"
    with st.expander(f"문제 {qid}. {title}"):
        if question_text:
            st.write(question_text)
        c1, c2, c3 = st.columns(3)
        c1.markdown("**정답**")
        c1.code(str(item["expected_value"]), language=None)
        c2.markdown("**증거 유형**")
        c2.code(str(item["evidence_type"]), language=None)
        c3.markdown("**증거 참조**")
        c3.code(str(item["evidence_reference"]), language=None)

        if not item.get("solution_steps"):
            st.info("생성된 AI 풀이가 없습니다.")
            return

        st.markdown("**단계별 풀이**")
        for index, step in enumerate(item["solution_steps"], start=1):
            st.markdown(f"{index}. {step}")
        st.markdown("**해설**")
        st.write(item.get("explanation", ""))
        st.info("**관련 학습 개념**  \n" + str(item.get("learning_point", "")))
        st.warning("**분석 한계**  \n" + str(item.get("limitations", "")))
        st.caption("AI 생성 해설이므로 실제 증거 확인이 필요합니다.")


def render_grade_result(saved: dict, current_items: list) -> None:
    graded, mcp = saved["graded"], saved["mcp"]
    if saved["items"] != current_items:
        st.warning("입력한 답안이 채점 시점과 다릅니다. 다시 채점하세요.")

    total = float(graded["total_score"])
    max_score = float(graded["max_score"])
    rows = graded.get("items", [])
    value_ok = sum(1 for it in rows if it.get("value_correct"))
    evidence_ok = sum(1 for it in rows if it.get("evidence_correct"))

    c1, c2, c3 = st.columns(3)
    c1.metric("총점", f"{total:.2f} / {max_score:.0f}")
    c2.metric("정답 일치", f"{value_ok} / {len(rows)}")
    c3.metric("근거 일치", f"{evidence_ok} / {len(rows)}")
    ratio = total / max_score if max_score else 0.0
    st.progress(min(max(ratio, 0.0), 1.0))
    if ratio >= 1.0:
        st.success("만점입니다. 정답과 근거가 모두 일치합니다.")
    elif ratio > 0:
        st.info("일부 항목이 일치하지 않습니다. 아래 표에서 틀린 항목을 확인하세요.")
    else:
        st.error("일치하는 항목이 없습니다.")

    st.dataframe(
        [
            {
                "문제": it.get("question_id"),
                "정답": "✅" if it.get("value_correct") else "❌",
                "근거": "✅" if it.get("evidence_correct") else "❌",
                "점수": f"{float(it.get('score', 0)):.2f} / {float(it.get('max_score', 0)):.2f}",
                "피드백": it.get("feedback", ""),
            }
            for it in rows
        ],
        use_container_width=True,
        hide_index=True,
    )
    st.caption("배점: 문제별 균등 배분, 정답 70% + 근거 30%를 각각 채점합니다.")

    if mcp is not None:
        st.markdown("##### 원본 근거 조회 (Autopsy MCP)")
        label = STATUS_LABEL.get(mcp["status"], mcp["status"])
        if mcp["status"] == "verified":
            st.success(f"상태: {label}")
        elif mcp["status"] == "not_found":
            st.warning(f"상태: {label}")
        else:
            st.info(f"상태: {label}")
        if mcp.get("error"):
            st.caption(redact(mcp["error"]))
        if mcp.get("records"):
            st.dataframe(mcp["records"], use_container_width=True, hide_index=True)


# ---------------------------------------------------------------- 3. 사건 이력
def page_history():
    page_header("사건 이력", "지금까지 생성한 사건 목록입니다.")
    cases = list_cases()
    if not cases:
        st.info("생성된 사건이 없습니다.")
        return

    rows, broken = [], 0
    for cid in cases:
        path = Path(OUTPUT_DIR) / cid / "student" / "questions.json"
        try:
            info = read_json(path)
            created = datetime.fromtimestamp(path.stat().st_mtime)
            rows.append(
                {
                    "사건 ID": cid,
                    "제목": info.get("case_title", ""),
                    "난이도": DIFFICULTY_LABEL.get(info.get("difficulty", ""), info.get("difficulty", "")),
                    "문제 수": len(info.get("questions", [])),
                    "생성 시각": created.strftime("%Y-%m-%d %H:%M"),
                    "_sort": created,
                }
            )
        except Exception:  # noqa: BLE001 - 손상된 사건은 건너뛰고 개수만 안내
            broken += 1
    rows.sort(key=lambda row: row["_sort"], reverse=True)
    for row in rows:
        row.pop("_sort")

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("전체 사건", len(rows))
    for col, level in zip((c2, c3, c4), ("초급", "중급", "고급")):
        col.metric(level, sum(1 for row in rows if row["난이도"] == level))

    keyword = st.text_input("검색", placeholder="제목 또는 사건 ID로 검색").strip().lower()
    shown = [r for r in rows if keyword in r["제목"].lower() or keyword in r["사건 ID"].lower()] if keyword else rows
    st.dataframe(shown, use_container_width=True, hide_index=True)
    st.caption(f"{len(shown)}건 표시")
    if shown:
        st.divider()
        target = st.selectbox("열어 볼 사건", [r["사건 ID"] for r in shown], format_func=case_label, key="history_open")
        st.button("📄 결과·채점에서 열기", on_click=open_case, args=(target,))
    if broken:
        st.warning(f"읽을 수 없는 사건 {broken}건을 건너뛰었습니다.")



if st.session_state["show_settings"]:
    page_settings()
else:
    {NAV_CREATE: page_create, NAV_CASE: page_case, NAV_HISTORY: page_history}[menu]()
