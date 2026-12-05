import csv
import io
import json
import re
import sqlite3
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape


class SupportedExtension(StrEnum):
    TXT = ".txt"
    PDF = ".pdf"
    DOCX = ".docx"
    XLSX = ".xlsx"
    DB = ".db"


SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(ext.value for ext in SupportedExtension)

ALLOWED_DB_TABLES: frozenset[str] = frozenset({
    "records",
    "browser_history",
    "messenger_messages",
    "file_events",
    "email_logs",
})

SAFE_SQL_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
KOREAN_PDF_FONT_NAME = "ForenAIKorean"
KOREAN_FONT_CANDIDATES = (
    Path(r"C:\Windows\Fonts\malgun.ttf"),
    Path(r"C:\Windows\Fonts\gulim.ttc"),
    Path(r"C:\Windows\Fonts\batang.ttc"),
)

_pdf_font_registered: str | None = None


def parse_extension(path: str | Path) -> SupportedExtension:
    suffix = Path(path).suffix.lower()
    try:
        return SupportedExtension(suffix)
    except ValueError:
        allowed = ", ".join(ext.value for ext in SupportedExtension)
        raise ValueError(f"지원하지 않는 파일 확장자입니다: {path} (허용: {allowed})") from None


def _parse_db_payload(content: str) -> tuple[str, list[str], list[dict[str, Any]]]:
    """SQLite .db 생성용 JSON 문자열을 엄격 검증해 (table_name, columns, records)를 반환한다."""
    try:
        payload = json.loads(content)
    except json.JSONDecodeError as exc:
        raise ValueError(f".db content는 올바른 JSON 문자열이어야 합니다: {exc}") from None

    if not isinstance(payload, dict):
        raise ValueError(".db JSON 최상위 구조는 객체(dict)여야 합니다.")

    raw_table = payload.get("table", "records")
    if type(raw_table) is not str or raw_table.strip() not in ALLOWED_DB_TABLES:
        allowed = ", ".join(sorted(ALLOWED_DB_TABLES))
        raise ValueError(f"허용되지 않는 DB 테이블명입니다: {raw_table!r} (허용: {allowed})")
    table_name = raw_table.strip()

    records = payload.get("records")
    if not isinstance(records, list) or not records:
        raise ValueError(".db JSON의 records는 비어 있지 않은 리스트여야 합니다.")

    columns: list[str] = []
    seen_cols: set[str] = set()
    for idx, row in enumerate(records):
        if not isinstance(row, dict) or not row:
            raise ValueError(f".db records[{idx}]는 비어 있지 않은 dict여야 합니다.")
        for col in row:
            if type(col) is not str or not SAFE_SQL_IDENT_RE.match(col):
                raise ValueError(f"허용되지 않는 DB 컬럼명입니다: {col!r}")
            if col not in seen_cols:
                seen_cols.add(col)
                columns.append(col)

    return table_name, columns, records


def validate_content_for_extension(path: str | Path, content: str) -> None:
    """VM 부팅 전에 확장자별 content 형식 오류를 사전 검증한다."""
    if type(content) is not str:
        raise ValueError("content는 문자열이어야 합니다.")
    ext = parse_extension(path)
    if ext == SupportedExtension.DB:
        _parse_db_payload(content)


def _resolve_pdf_font() -> str:
    global _pdf_font_registered
    if _pdf_font_registered is not None:
        return _pdf_font_registered

    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    for font_path in KOREAN_FONT_CANDIDATES:
        if font_path.is_file():
            try:
                pdfmetrics.registerFont(TTFont(KOREAN_PDF_FONT_NAME, str(font_path)))
                _pdf_font_registered = KOREAN_PDF_FONT_NAME
                return _pdf_font_registered
            except Exception:
                continue

    _pdf_font_registered = "Helvetica"
    return _pdf_font_registered


def _build_txt(target_path: Path, content: str, line_ending: str) -> None:
    target_path.write_text(content, encoding="utf-8", newline=line_ending)


def _build_pdf(target_path: Path, content: str, _line_ending: str) -> None:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    font_name = _resolve_pdf_font()
    style = ParagraphStyle(
        name="ForenAIBody",
        fontName=font_name,
        fontSize=11,
        leading=16,
        wordWrap="CJK",
    )

    doc = SimpleDocTemplate(str(target_path), pagesize=A4)
    story: list[Any] = []
    lines = content.splitlines()
    if not lines:
        story.append(Paragraph("&nbsp;", style))
    else:
        for line in lines:
            if not line.strip():
                story.append(Spacer(1, 8))
            else:
                story.append(Paragraph(xml_escape(line), style))
    doc.build(story)


def _build_docx(target_path: Path, content: str, _line_ending: str) -> None:
    from docx import Document

    document = Document()
    normal_style = document.styles["Normal"]
    normal_style.font.name = "Malgun Gothic"

    lines = content.splitlines()
    if not lines:
        document.add_paragraph("")
    else:
        for line in lines:
            document.add_paragraph(line)
    document.save(str(target_path))


def _build_xlsx(target_path: Path, content: str, _line_ending: str) -> None:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Sheet1"

    reader = csv.reader(io.StringIO(content))
    for r_idx, row in enumerate(reader, start=1):
        for c_idx, raw_val in enumerate(row, start=1):
            cell = ws.cell(row=r_idx, column=c_idx)
            cell.value = raw_val
            # 수식 인젝션(=, +, -, @ 등) 방지를 위해 항상 일반 문자열 셀로 강제 저장
            if raw_val.startswith(FORMULA_PREFIXES):
                cell.data_type = "s"

    wb.save(str(target_path))


def _build_sqlite_db(target_path: Path, content: str, _line_ending: str) -> None:
    table_name, columns, records = _parse_db_payload(content)

    if target_path.exists():
        target_path.unlink()

    conn = sqlite3.connect(str(target_path))
    try:
        cur = conn.cursor()
        # 교육용 합성 기록임을 DB 내부 메타 테이블에 명시 (명세·협의서 2·4항)
        cur.execute(
            'CREATE TABLE "_forenai_meta" ("key" TEXT PRIMARY KEY, "value" TEXT NOT NULL)'
        )
        cur.executemany(
            'INSERT INTO "_forenai_meta" ("key", "value") VALUES (?, ?)',
            [
                ("origin", "synthetic_educational_record"),
                ("notice", "교육용 합성 SQLite 기록 (실제 브라우저/메신저 수집 기록 아님)"),
                ("target_table", table_name),
            ],
        )

        col_defs = ", ".join(f'"{col}" TEXT' for col in columns)
        cur.execute(
            f'CREATE TABLE "{table_name}" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, {col_defs})'
        )

        col_names = ", ".join(f'"{col}"' for col in columns)
        placeholders = ", ".join("?" for _ in columns)
        insert_sql = f'INSERT INTO "{table_name}" ({col_names}) VALUES ({placeholders})'

        for row in records:
            values = [
                None if row.get(col) is None else str(row.get(col))
                for col in columns
            ]
            cur.execute(insert_sql, values)

        conn.commit()
    finally:
        conn.close()


_BUILDERS: dict[SupportedExtension, Callable[[Path, str, str], None]] = {
    SupportedExtension.TXT: _build_txt,
    SupportedExtension.PDF: _build_pdf,
    SupportedExtension.DOCX: _build_docx,
    SupportedExtension.XLSX: _build_xlsx,
    SupportedExtension.DB: _build_sqlite_db,
}


def build_evidence_file(
    target_path: Path,
    content: str,
    *,
    line_ending: str = "\n",
) -> Path:
    """확장자(.txt/.pdf/.docx/.xlsx/.db)에 맞는 실제 포렌식 증거 파일을 호스트에 생성한다."""
    if type(content) is not str:
        raise TypeError(f"content는 str이어야 합니다. (입력: {type(content).__name__})")
    ext = parse_extension(target_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    _BUILDERS[ext](target_path, content, line_ending)
    return target_path


__all__ = [
    "SupportedExtension",
    "SUPPORTED_EXTENSIONS",
    "ALLOWED_DB_TABLES",
    "parse_extension",
    "validate_content_for_extension",
    "build_evidence_file",
]
