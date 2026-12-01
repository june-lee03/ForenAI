"""service/presenter.py - 화면에 표시할 표 데이터 생성 (Streamlit 비의존, 테스트 가능)"""
from __future__ import annotations

from datetime import timedelta, timezone

from service.grading import parse_iso_utc

KST = timezone(timedelta(hours=9))  # UI 시각은 KST로 표시 (명세서 5장)

ACTION_LABEL = {
    "create": "생성",
    "copy": "복사",
    "move": "이동",
    "rename": "이름 변경",
    "recycle": "휴지통 이동",
}


def to_kst(iso_text: str) -> str:
    try:
        return parse_iso_utc(iso_text).astimezone(KST).strftime("%Y-%m-%d %H:%M:%S KST")
    except ValueError:
        return iso_text


def action_rows(scenario: dict) -> list:
    """상세 시나리오의 작업 순서 표 (교수용)."""
    rows = []
    for order, action in enumerate(scenario.get("actions", []), start=1):
        rows.append(
            {
                "순서": order,
                "작업 ID": action.get("id"),
                "작업": ACTION_LABEL.get(action.get("action"), action.get("action")),
                "경로": action.get("path"),
                "목적지": action.get("destination") or "-",
                "내용": action.get("content") or "-",
            }
        )
    return rows


def question_rows(scenario: dict) -> list:
    """문제와 대상 작업 연결 표 (교수용)."""
    actions = {a.get("id"): a for a in scenario.get("actions", [])}
    rows = []
    for q in scenario.get("questions", []):
        target = actions.get(q.get("action_id"))
        target_text = "-"
        if target:
            target_text = f"{q.get('action_id')}번 {ACTION_LABEL.get(target.get('action'), target.get('action'))} ({target.get('path')})"
        rows.append(
            {
                "문제": q.get("id"),
                "질문": q.get("question"),
                "답 유형": q.get("answer_type"),
                "대상 작업": target_text,
            }
        )
    return rows


def teacher_answer_rows(answer: dict) -> list:
    rows = []
    for a in answer.get("answers", []):
        value = a["expected_value"]
        shown = f"{value}  ({to_kst(value)})" if a["answer_type"] == "timestamp" else value
        rows.append(
            {
                "문제": a["question_id"],
                "유형": a["answer_type"],
                "정답": shown,
                "근거 종류": a["evidence_type"],
                "근거 식별자": a["evidence_reference"],
            }
        )
    return rows


def student_answer_rows(items: list, answer: dict) -> list:
    """학생이 입력한 답안을 문제 순서대로 표로 만든다. 비어 있으면 '(미입력)'."""
    types = {a["question_id"]: a["answer_type"] for a in answer.get("answers", [])}
    rows = []
    for item in items:
        value = (item.get("submitted_value") or "").strip()
        if value and types.get(item["question_id"]) == "timestamp":
            shown = f"{value}  ({to_kst(value)})"
        else:
            shown = value or "(미입력)"
        rows.append(
            {
                "문제": item["question_id"],
                "제출 답": shown,
                "근거 종류": (item.get("evidence_type") or "").strip() or "(미입력)",
                "근거 식별자": (item.get("evidence_reference") or "").strip() or "(미입력)",
            }
        )
    return rows
