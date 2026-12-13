import csv
import io
import json
import math
import re
import sqlite3
from enum import StrEnum
from pathlib import Path
from typing import Any, ClassVar
from xml.sax.saxutils import escape as xml_escape

from forensic.vm_typing import StrPath


class SupportedExtension(StrEnum):
    """
    호스트에서 실제 포렌식 증거 파일로 생성할 수 있는 지원 확장자 열거형입니다.
    """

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
ILLEGAL_XML_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
KOREAN_PDF_FONT_NAME = "ForenAIKorean"
KOREAN_FONT_CANDIDATES = (
    Path(r"C:\Windows\Fonts\malgun.ttf"),
    Path(r"C:\Windows\Fonts\gulim.ttc"),
    Path(r"C:\Windows\Fonts\batang.ttc"),
)


class EvidenceFileBuilder:
    """
    확장자별(`.txt`/`.pdf`/`.docx`/`.xlsx`/`.db`) content 검증 및 실제 바이너리 파일 생성기입니다.

    Note:
        게스트 VM 내부에 Python이나 오피스 패키지를 설치하지 않고, 호스트에서 실제 포맷의
        바이너리 파일을 빌드한 뒤 `VBoxManage guestcontrol copyto`로 주입하기 위해 사용합니다.
    """

    _pdf_font: ClassVar[str | None] = None

    @staticmethod
    def parse_extension(path: StrPath) -> SupportedExtension:
        """
        파일 경로의 확장자를 소문자로 정규화해 `SupportedExtension`으로 변환합니다.

        Args:
            path: 검사할 파일 경로.

        Returns:
            지원되는 `SupportedExtension` 열거값.

        Raises:
            ValueError: 지원하지 않는 확장자이거나 확장자가 없는 경우.
        """
        suffix = Path(path).suffix.lower()
        try:
            return SupportedExtension(suffix)
        except ValueError:
            allowed = ", ".join(ext.value for ext in SupportedExtension)
            raise ValueError(f"지원하지 않는 파일 확장자입니다: {path} (허용: {allowed})") from None

    @staticmethod
    def _parse_csv(content: str) -> list[list[str]]:
        if not content.strip():
            raise ValueError(".xlsx content가 비어 있습니다.")
        try:
            rows = list(csv.reader(io.StringIO(content), strict=True))
        except csv.Error as exc:
            raise ValueError(f".xlsx content는 올바른 CSV 형식이어야 합니다: {exc}") from None

        if len(rows) < 2:
            raise ValueError(".xlsx CSV에는 헤더와 최소 1개 이상의 데이터 행이 필요합니다.")

        headers = rows[0]
        col_count = len(headers)
        if col_count < 2:
            raise ValueError(".xlsx CSV에는 최소 2개 이상의 열이 필요합니다.")
        if any(not h.strip() for h in headers):
            raise ValueError(".xlsx CSV 헤더에 빈 값이 있습니다.")
        if len({h.strip().casefold() for h in headers}) != col_count:
            raise ValueError(".xlsx CSV 헤더에 중복 컬럼명이 있습니다.")

        for idx, row in enumerate(rows[1:], start=2):
            if len(row) != col_count:
                raise ValueError(f".xlsx CSV {idx}행의 열 개수({len(row)})가 헤더({col_count})와 다릅니다.")

        return rows

    @staticmethod
    def _parse_db(content: str) -> tuple[str, list[str], list[dict[str, Any]]]:
        try:
            payload = json.loads(content)
        except json.JSONDecodeError as exc:
            raise ValueError(f".db content는 올바른 JSON 문자열이어야 합니다: {exc}") from None

        if not isinstance(payload, dict):
            raise ValueError(".db JSON 최상위 구조는 객체(dict)여야 합니다.")

        raw_table = payload.get("table", "records")
        if type(raw_table) is not str or (table_name := raw_table.strip()) not in ALLOWED_DB_TABLES:
            allowed = ", ".join(sorted(ALLOWED_DB_TABLES))
            raise ValueError(f"허용되지 않는 DB 테이블명입니다: {raw_table!r} (허용: {allowed})")

        records = payload.get("records")
        if not isinstance(records, list) or not records:
            raise ValueError(".db JSON의 records는 비어 있지 않은 리스트여야 합니다.")

        columns: list[str] | None = None
        expected_col_set: set[str] | None = None
        for idx, row in enumerate(records):
            if not isinstance(row, dict) or not row:
                raise ValueError(f".db records[{idx}]는 비어 있지 않은 dict여야 합니다.")

            seen_lower: set[str] = set()
            for col, val in row.items():
                if type(col) is not str or not SAFE_SQL_IDENT_RE.match(col):
                    raise ValueError(f"허용되지 않는 DB 컬럼명입니다: {col!r}")
                lowered = col.casefold()
                if lowered == "id":
                    raise ValueError("id는 자동 생성되는 예약 컬럼명입니다.")
                if lowered in seen_lower:
                    raise ValueError(f"대소문자 중복 DB 컬럼명입니다: {col!r}")
                seen_lower.add(lowered)

                if not isinstance(val, (str, int, float, bool, type(None))):
                    raise ValueError(f".db records[{idx}][{col!r}] 값은 기본 타입이어야 합니다.")
                if isinstance(val, float) and not math.isfinite(val):
                    raise ValueError(f".db records[{idx}][{col!r}] 값에 NaN/Infinity를 사용할 수 없습니다.")

            if columns is None:
                columns = list(row.keys())
                expected_col_set = set(columns)
            elif set(row.keys()) != expected_col_set:
                raise ValueError(f".db records[{idx}]의 컬럼 구성이 첫 행과 일치하지 않습니다.")

        assert columns is not None
        return table_name, columns, records

    @classmethod
    def validate(cls, path: StrPath, content: str) -> None:
        """
        VM 부팅 전에 확장자별 `content` 형식과 안전성(XML 제어문자, CSV/DB 스키마)을 사전 검증합니다.

        Args:
            path: 생성 대상 파일 경로(확장자 판별용).
            content: 파일에 기록할 원본 문자열(CSV 또는 DB JSON 포함).

        Raises:
            ValueError: 지원하지 않는 확장자, 빈 문서 content, XML 금지 제어문자,
                잘못된 CSV 구조 또는 허용되지 않는 DB 테이블·컬럼·값 형식인 경우.

        Note:
            `FileOperator.validate_scenario()`에서 VM 실행 전 2중 검증 단계로 호출됩니다.
        """
        if type(content) is not str:
            raise ValueError("content는 문자열이어야 합니다.")
        ext = cls.parse_extension(path)
        if ext == SupportedExtension.TXT:
            return
        if not content.strip():
            raise ValueError(f"{ext.value} 파일의 content가 비어 있습니다.")
        if ext in (SupportedExtension.PDF, SupportedExtension.DOCX, SupportedExtension.XLSX):
            if ILLEGAL_XML_CTRL_RE.search(content):
                raise ValueError(f"{ext.value} 파일의 content에 허용되지 않는 제어 문자가 포함되어 있습니다.")
        if ext == SupportedExtension.XLSX:
            cls._parse_csv(content)
        elif ext == SupportedExtension.DB:
            cls._parse_db(content)

    @staticmethod
    def _build_txt(target_path: Path, content: str, line_ending: str) -> None:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(content, encoding="utf-8", newline=line_ending)

    @classmethod
    def _build_pdf(cls, target_path: Path, content: str) -> None:
        if not content.strip():
            raise ValueError(".pdf 파일의 content가 비어 있습니다.")
        if ILLEGAL_XML_CTRL_RE.search(content):
            raise ValueError(".pdf 파일의 content에 허용되지 않는 제어 문자가 포함되어 있습니다.")

        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

        if cls._pdf_font is None:
            for font_path in KOREAN_FONT_CANDIDATES:
                if font_path.is_file():
                    try:
                        kwargs = {"subfontIndex": 0} if font_path.suffix.lower() == ".ttc" else {}
                        pdfmetrics.registerFont(TTFont(KOREAN_PDF_FONT_NAME, str(font_path), **kwargs))
                        cls._pdf_font = KOREAN_PDF_FONT_NAME
                        break
                    except Exception:
                        continue
            else:
                cls._pdf_font = "Helvetica"

        style = ParagraphStyle(
            name="ForenAIBody",
            fontName=cls._pdf_font,
            fontSize=11,
            leading=16,
            wordWrap="CJK",
        )
        story: list[Any] = [
            Paragraph(xml_escape(line), style) if line.strip() else Spacer(1, 8)
            for line in content.splitlines()
        ]
        target_path.parent.mkdir(parents=True, exist_ok=True)
        SimpleDocTemplate(str(target_path), pagesize=A4).build(story)

    @staticmethod
    def _build_docx(target_path: Path, content: str) -> None:
        if not content.strip():
            raise ValueError(".docx 파일의 content가 비어 있습니다.")
        if ILLEGAL_XML_CTRL_RE.search(content):
            raise ValueError(".docx 파일의 content에 허용되지 않는 제어 문자가 포함되어 있습니다.")

        from docx import Document

        document = Document()
        document.styles["Normal"].font.name = "Malgun Gothic"
        for line in content.splitlines():
            document.add_paragraph(line)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        document.save(str(target_path))

    @classmethod
    def _build_xlsx(cls, target_path: Path, content: str) -> None:
        if ILLEGAL_XML_CTRL_RE.search(content):
            raise ValueError(".xlsx 파일의 content에 허용되지 않는 제어 문자가 포함되어 있습니다.")

        from openpyxl import Workbook

        rows = cls._parse_csv(content)
        wb = Workbook()
        ws = wb.active
        assert ws is not None
        ws.title = "Sheet1"

        for r_idx, row in enumerate(rows, start=1):
            for c_idx, raw_val in enumerate(row, start=1):
                cell = ws.cell(row=r_idx, column=c_idx)
                cell.value = raw_val
                # 수식 인젝션(=, +, -, @ 등) 방지를 위해 일반 문자열 셀로 강제 저장
                if raw_val.startswith(FORMULA_PREFIXES) or raw_val.lstrip().startswith(FORMULA_PREFIXES):
                    cell.data_type = "s"

        target_path.parent.mkdir(parents=True, exist_ok=True)
        wb.save(str(target_path))

    @classmethod
    def _build_sqlite_db(cls, target_path: Path, content: str) -> None:
        table_name, columns, records = cls._parse_db(content)

        target_path.parent.mkdir(parents=True, exist_ok=True)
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
                    None if (val := row[col]) is None else str(val)
                    for col in columns
                ]
                cur.execute(insert_sql, values)

            conn.commit()
        finally:
            conn.close()

    @classmethod
    def build(cls, target_path: StrPath, content: str, *, line_ending: str = "\n") -> Path:
        """
        확장자(`.txt`/`.pdf`/`.docx`/`.xlsx`/`.db`)에 맞는 실제 포렌식 증거 파일을 호스트에 생성합니다.

        Args:
            target_path: 호스트 임시 경로에 생성할 출력 파일 경로.
            content: 파일 내용 문자열(`.xlsx`는 CSV, `.db`는 `{"table", "records"}` JSON).
            line_ending: `.txt` 파일 저장 시 사용할 줄바꿈 문자(Linux `\\n`, Windows `\\r\\n`).

        Returns:
            생성이 완료된 출력 파일의 `Path`.

        Raises:
            TypeError: `content`가 `str`이 아닌 경우.
            ValueError: 확장자 미지원 또는 `content` 형식·안전성 검증에 실패한 경우.

        Note:
            `.xlsx`는 수식 인젝션 방지를 위해 수식 접두 셀을 강제 문자열 셀로 저장하며,
            `.db`는 교육용 합성 기록임을 알리는 `_forenai_meta` 메타 테이블을 자동 생성합니다.
        """
        if type(content) is not str:
            raise TypeError(f"content는 str이어야 합니다. (입력: {type(content).__name__})")
        out_path = Path(target_path)
        ext = cls.parse_extension(out_path)
        match ext:
            case SupportedExtension.TXT:
                cls._build_txt(out_path, content, line_ending)
            case SupportedExtension.PDF:
                cls._build_pdf(out_path, content)
            case SupportedExtension.DOCX:
                cls._build_docx(out_path, content)
            case SupportedExtension.XLSX:
                cls._build_xlsx(out_path, content)
            case SupportedExtension.DB:
                cls._build_sqlite_db(out_path, content)
        return out_path


parse_extension = EvidenceFileBuilder.parse_extension
validate_content_for_extension = EvidenceFileBuilder.validate
build_evidence_file = EvidenceFileBuilder.build


__all__ = [
    "SupportedExtension",
    "SUPPORTED_EXTENSIONS",
    "ALLOWED_DB_TABLES",
    "EvidenceFileBuilder",
    "parse_extension",
    "validate_content_for_extension",
    "build_evidence_file",
]
