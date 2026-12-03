import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from mcp_tools.mcp_client import (
    AutopsyMCPClient,
    JSONDict,
    MCPError,
    MCPStatus,
    MCPUnavailableError,
    StrPath,
    enable_autopsy_mcp,
    is_autopsy_mcp_enabled,
    resolve_autopsy_gui_exe,
    resolve_autopsy_mcp_exe,
)


PROJECT_ROOT = Path(__file__).resolve().parent.parent
TIME_TOLERANCE = timedelta(seconds=1)
TRASH_PARENT_MARKERS = ("/.trash-", "/$recycle.bin/")


def _plain_dict_factory(items: list[tuple[str, Any]]) -> dict[str, Any]:
    return {k: (str(v) if isinstance(v, StrEnum) else v) for k, v in items}


@dataclass(slots=True)
class EvidenceRecord:
    """명세서 8쪽 query_evidence().records[] 단일 레코드 모델."""

    path: str
    timestamp: str | None
    evidence_type: str
    evidence_reference: str

    def to_dict(self) -> JSONDict:
        return asdict(self, dict_factory=_plain_dict_factory)


@dataclass(slots=True)
class QueryEvidenceResult:
    """명세서 8쪽 query_evidence() 반환 모델."""

    status: MCPStatus
    records: list[EvidenceRecord] = field(default_factory=list)
    error: str | None = None

    def to_dict(self) -> JSONDict:
        return asdict(self, dict_factory=_plain_dict_factory)


def _parse_iso_utc(value: str) -> datetime:
    """시간대 포함 ISO 8601 문자열을 UTC datetime으로 파싱한다."""
    if type(value) is not str or not value.strip():
        raise ValueError("시각은 비어 있지 않은 문자열이어야 합니다.")
    parsed = datetime.fromisoformat(value.strip())
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"시간대가 포함되지 않은 시각입니다: {value!r}")
    return parsed.astimezone(timezone.utc)


def _to_utc_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _timestamp_matches(candidate_iso: str | None, target_utc: datetime | None) -> bool:
    if target_utc is None:
        return True
    if not candidate_iso:
        return False
    try:
        candidate_dt = _parse_iso_utc(candidate_iso)
    except ValueError:
        return False
    return abs(candidate_dt - target_utc) <= TIME_TOLERANCE


def _norm_rel(value: str) -> str:
    cleaned = value.strip().replace("\\", "/").lstrip("/")
    if cleaned.lower().startswith("lab/"):
        cleaned = cleaned[4:]
    return cleaned


def _matches_query_path(query_path: str, candidate_rel: str, candidate_name: str) -> bool:
    q = _norm_rel(query_path)
    if not q:
        return False
    if "/" not in q:
        return candidate_name.casefold() == q.casefold()
    return _norm_rel(candidate_rel).casefold() == q.casefold()


def _parse_trashinfo_text(text: str) -> tuple[str, str] | None:
    """XDG Trash .trashinfo 본문에서 (orig_rel_path, utc_iso_z)를 추출한다."""
    orig_path = ""
    del_date = ""
    for line in text.splitlines():
        if line.startswith("Path="):
            orig_path = unquote(line.split("=", 1)[1].strip())
        elif line.startswith("DeletionDate="):
            del_date = line.split("=", 1)[1].strip()
    if not orig_path or not del_date:
        return None
    try:
        raw_dt = datetime.fromisoformat(del_date.rstrip("Z"))
        if raw_dt.tzinfo is None:
            raw_dt = raw_dt.replace(tzinfo=timezone.utc)
        return _norm_rel(orig_path), _to_utc_iso(raw_dt)
    except ValueError:
        return None


def _is_trash_parent(parent_path: str) -> bool:
    lowered = parent_path.replace("\\", "/").lower()
    return any(marker in lowered for marker in TRASH_PARENT_MARKERS)


def _extract_file_list(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, dict) and isinstance(payload.get("result"), list):
        return [item for item in payload["result"] if isinstance(item, dict)]
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    return []


class AutopsyConnector:
    """Autopsy 4.23+ MCP 조회 및 실행/설정 자동화 어댑터."""

    __slots__ = ("__client",)

    __client: AutopsyMCPClient

    def __init__(self, client: AutopsyMCPClient | None = None) -> None:
        self.__client = client or AutopsyMCPClient()

    @property
    def client(self) -> AutopsyMCPClient:
        return self.__client

    def check_status(self) -> JSONDict:
        """UI 상태 표시 및 자동화 분기용 Autopsy/MCP 종합 진단 결과를 반환한다."""
        autopsy_exe: str | None = None
        mcp_exe: str | None = None
        try:
            autopsy_exe = resolve_autopsy_gui_exe().as_posix()
        except MCPUnavailableError:
            pass
        try:
            mcp_exe = self.__client.executable.as_posix()
        except MCPUnavailableError:
            pass

        config_enabled = is_autopsy_mcp_enabled()
        server_running = False
        case_open = False
        open_case_name: str | None = None
        error: str | None = None

        if mcp_exe is None:
            error = "Autopsy 4.23+ MCP 실행 파일(autopsy-mcp-stdio.exe)을 찾을 수 없습니다."
        else:
            try:
                status = self.__client.get_server_status()
                server_running = str(status.get("status", "")).lower() == "running"
                case_open = bool(status.get("caseOpen", False))
                raw_name = status.get("caseName")
                open_case_name = str(raw_name) if raw_name else None
            except MCPError as exc:
                error = str(exc)

        return {
            "installed": autopsy_exe is not None and mcp_exe is not None,
            "autopsy_exe": autopsy_exe,
            "mcp_exe": mcp_exe,
            "mcp_config_enabled": config_enabled,
            "server_running": server_running,
            "case_open": case_open,
            "open_case_name": open_case_name,
            "error": error,
        }

    def create_case(
        self,
        case_id: str,
        evidence_path: StrPath,
        case_base_dir: StrPath | None = None,
        run_ingest: bool = False,
        timeout: int = 180,
    ) -> JSONDict:
        """autopsy64.exe CLI로 새 사건을 생성하고 evidence.raw를 데이터 소스로 추가한다."""
        if type(case_id) is not str or not case_id.strip():
            raise ValueError("case_id는 비어 있지 않은 문자열이어야 합니다.")

        evidence = Path(evidence_path).expanduser().resolve()
        if not evidence.is_file():
            raise FileNotFoundError(f"증거 이미지를 찾을 수 없습니다: {evidence}")

        base_dir = (
            Path(case_base_dir).expanduser().resolve()
            if case_base_dir is not None
            else (evidence.parent / "autopsy_cases").resolve()
        )
        base_dir.mkdir(parents=True, exist_ok=True)

        exe = resolve_autopsy_gui_exe()
        cmd = [
            str(exe),
            "--createCase",
            f"--caseName={case_id.strip()}",
            f"--caseBaseDir={base_dir}",
            "--addDataSource",
            f"--dataSourcePath={evidence}",
        ]
        if run_ingest:
            cmd.append("--runIngest")

        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            raise MCPError(
                f"Autopsy CLI 사건 생성 실패 (code={proc.returncode}): "
                f"{proc.stderr.strip() or proc.stdout.strip()}"
            )

        aut_files = sorted(base_dir.rglob("*.aut"), key=lambda p: p.stat().st_mtime, reverse=True)
        aut_path = aut_files[0].as_posix() if aut_files else None
        return {
            "status": "created",
            "case_id": case_id.strip(),
            "case_base_dir": base_dir.as_posix(),
            "aut_path": aut_path,
        }

    def open_case(self, case_path_or_aut: StrPath, auto_enable_mcp: bool = False) -> JSONDict:
        """Autopsy 데스크톱 앱으로 지정한 .aut 사건 파일(또는 사건 폴더)을 연다 (비차단 실행)."""
        target = Path(case_path_or_aut).expanduser().resolve()
        if target.is_dir():
            aut_files = list(target.glob("*.aut"))
            if not aut_files:
                raise FileNotFoundError(f"폴더에서 .aut 사건 파일을 찾을 수 없습니다: {target}")
            aut_file = aut_files[0]
        elif target.is_file() and target.suffix.lower() == ".aut":
            aut_file = target
        else:
            raise ValueError(f"유효한 .aut 사건 파일 또는 사건 폴더가 아닙니다: {target}")

        if auto_enable_mcp and not is_autopsy_mcp_enabled():
            enable_autopsy_mcp()

        exe = resolve_autopsy_gui_exe()
        proc = subprocess.Popen([str(exe), str(aut_file)])
        return {
            "status": "launched",
            "pid": proc.pid,
            "aut_path": aut_file.as_posix(),
            "mcp_config_enabled": is_autopsy_mcp_enabled(),
        }

    def delete_case(self, case_path_or_aut: StrPath, *, confirm: bool = False) -> JSONDict:
        """유저가 명시적으로 삭제를 선택한 경우(confirm=True) 닫혀 있는 Autopsy 사건 폴더를 안전하게 삭제한다."""
        if confirm is not True:
            raise ValueError("유저가 삭제를 확인(confirm=True)해야 Autopsy 사건을 삭제할 수 있습니다.")

        target = Path(case_path_or_aut).expanduser().resolve()
        if target.is_file() and target.suffix.lower() == ".aut":
            aut_file = target
            case_dir = target.parent
        elif target.is_dir():
            aut_files = list(target.glob("*.aut"))
            if not aut_files:
                raise ValueError(f"Autopsy 사건 폴더가 아닙니다(.aut 파일 없음): {target}")
            aut_file = aut_files[0]
            case_dir = target
        else:
            raise FileNotFoundError(f"삭제할 Autopsy 사건을 찾을 수 없습니다: {target}")

        # 현재 Autopsy에 열려 있는 사건이면 파일 락 및 데이터 손상 방지를 위해 차단
        try:
            st = self.__client.get_server_status()
            if st.get("caseOpen") and str(st.get("caseName") or "").casefold() == aut_file.stem.casefold():
                raise MCPError(
                    f"현재 Autopsy에 열려 있는 사건('{aut_file.stem}')은 삭제할 수 없습니다. "
                    "먼저 Autopsy에서 사건을 닫아주세요."
                )
        except MCPUnavailableError:
            pass

        shutil.rmtree(case_dir)
        return {
            "status": "deleted",
            "case_name": aut_file.stem,
            "deleted_path": case_dir.as_posix(),
        }

    def _query_linux_trash_records(
        self,
        query_path: str,
        target_utc: datetime | None,
    ) -> list[EvidenceRecord]:
        raw_trash = self.__client.call_tool(
            "query_files",
            {"nameContains": ".trashinfo", "isDirectory": False, "limit": 100},
        )
        trash_files = [
            f for f in _extract_file_list(raw_trash)
            if f.get("fileType") == "FS" and str(f.get("name", "")).endswith(".trashinfo")
        ]
        if not trash_files:
            return []

        content_calls = [
            ("get_file_content", {"objectId": int(f["objectId"])})
            for f in trash_files
            if f.get("objectId") is not None
        ]
        contents = self.__client.call_batch(content_calls)

        matched: list[EvidenceRecord] = []
        for fmeta, content_resp in zip(trash_files, contents):
            text = ""
            if isinstance(content_resp, dict):
                inner = content_resp.get("result", content_resp)
                if isinstance(inner, dict):
                    text = str(inner.get("content", ""))
            elif isinstance(content_resp, str):
                text = content_resp

            parsed = _parse_trashinfo_text(text)
            if parsed is None:
                continue
            orig_rel, del_utc = parsed
            orig_name = orig_rel.rsplit("/", 1)[-1]
            if not _matches_query_path(query_path, orig_rel, orig_name):
                continue
            if not _timestamp_matches(del_utc, target_utc):
                continue

            parent = str(fmeta.get("parentPath", "")).replace("\\", "/").lstrip("/")
            name = str(fmeta.get("name", ""))
            ref = f"{parent}{name}" if parent.endswith("/") or not parent else f"{parent}/{name}"
            matched.append(
                EvidenceRecord(
                    path=orig_rel,
                    timestamp=del_utc,
                    evidence_type="recycle_bin",
                    evidence_reference=ref,
                )
            )
        return matched

    def _query_windows_recycle_records(
        self,
        query_path: str,
        target_utc: datetime | None,
    ) -> list[EvidenceRecord]:
        """Windows $Recycle.Bin 아티팩트(TSK_RECYCLE_BIN 또는 $I 파일)를 조회한다."""
        raw_rbin = self.__client.call_tool(
            "query_files",
            {"pathContains": "$Recycle.Bin", "isDirectory": False, "limit": 100},
        )
        rbin_files = [
            f for f in _extract_file_list(raw_rbin)
            if f.get("fileType") == "FS"
        ]
        if not rbin_files:
            return []

        matched: list[EvidenceRecord] = []
        for fmeta in rbin_files:
            name = str(fmeta.get("name", ""))
            parent = str(fmeta.get("parentPath", "")).replace("\\", "/")
            if not name.startswith("$I"):
                continue

            # Autopsy가 $I 파일 속성에 원본 경로/삭제 시각을 부여한 경우 우선 활용
            orig_path_attr = ""
            del_ts_attr: str | None = None
            attrs = fmeta.get("attributes")
            if isinstance(attrs, list):
                for attr in attrs:
                    if not isinstance(attr, dict):
                        continue
                    atype = str(attr.get("type", "") or attr.get("attributeType", "")).upper()
                    aval = str(attr.get("value", ""))
                    if "PATH" in atype and aval:
                        orig_path_attr = aval
                    elif "DATETIME" in atype and aval:
                        del_ts_attr = aval

            candidate_rel = _norm_rel(orig_path_attr) if orig_path_attr else name
            candidate_name = candidate_rel.rsplit("/", 1)[-1]
            candidate_ts = del_ts_attr or fmeta.get("modifiedTime") or fmeta.get("createdTime")

            if not _matches_query_path(query_path, candidate_rel, candidate_name):
                continue
            if not _timestamp_matches(candidate_ts, target_utc):
                continue

            ref_parent = parent.lstrip("/")
            ref = f"{ref_parent}{name}" if ref_parent.endswith("/") or not ref_parent else f"{ref_parent}/{name}"
            matched.append(
                EvidenceRecord(
                    path=candidate_rel,
                    timestamp=candidate_ts,
                    evidence_type="recycle_bin",
                    evidence_reference=ref,
                )
            )
        return matched

    def _query_filesystem_records(
        self,
        query_path: str,
        target_utc: datetime | None,
    ) -> list[EvidenceRecord]:
        base_name = _norm_rel(query_path).rsplit("/", 1)[-1]
        if not base_name:
            return []

        raw_files = self.__client.call_tool(
            "query_files",
            {"nameContains": base_name, "isDirectory": False, "limit": 100},
        )
        matched: list[EvidenceRecord] = []
        for fmeta in _extract_file_list(raw_files):
            if fmeta.get("fileType") != "FS":
                continue

            parent = str(fmeta.get("parentPath", "")).replace("\\", "/")
            name = str(fmeta.get("name", ""))
            if _is_trash_parent(parent):
                continue

            full_rel = f"{parent.lstrip('/')}{name}" if parent.endswith("/") or not parent else f"{parent.lstrip('/')}/{name}"
            logical_rel = _norm_rel(full_rel)
            if not _matches_query_path(query_path, logical_rel, name):
                continue

            created = fmeta.get("createdTime")
            modified = fmeta.get("modifiedTime")
            chosen_ts: str | None = None
            if target_utc is not None:
                if _timestamp_matches(created, target_utc):
                    chosen_ts = str(created)
                elif _timestamp_matches(modified, target_utc):
                    chosen_ts = str(modified)
                else:
                    continue
            else:
                chosen_ts = str(modified or created) if (modified or created) else None

            matched.append(
                EvidenceRecord(
                    path=logical_rel,
                    timestamp=chosen_ts,
                    evidence_type="filesystem",
                    evidence_reference=full_rel,
                )
            )
        return matched

    def query(
        self,
        case_id: str,
        path: str,
        timestamp: str | None = None,
    ) -> QueryEvidenceResult:
        """명세서 8쪽 계약: 현재 열린 Autopsy 사건에서 case_id·경로·시각이 일치하는 실제 기록 조회."""
        if type(case_id) is not str or not case_id.strip():
            return QueryEvidenceResult(
                status=MCPStatus.NOT_FOUND,
                records=[],
                error="case_id가 비어 있습니다.",
            )
        if type(path) is not str or not path.strip():
            return QueryEvidenceResult(
                status=MCPStatus.NOT_FOUND,
                records=[],
                error="조회할 파일 경로(path)가 비어 있습니다.",
            )

        target_utc: datetime | None = None
        if timestamp is not None and str(timestamp).strip():
            try:
                target_utc = _parse_iso_utc(str(timestamp))
            except ValueError as exc:
                return QueryEvidenceResult(
                    status=MCPStatus.NOT_FOUND,
                    records=[],
                    error=f"시각 형식 오류: {exc}",
                )

        try:
            server_status = self.__client.get_server_status()
        except MCPUnavailableError as exc:
            hint = ""
            if not is_autopsy_mcp_enabled():
                hint = " (Autopsy 설정에서 MCP_SERVER_ENABLED=true가 꺼져 있습니다.)"
            return QueryEvidenceResult(
                status=MCPStatus.UNAVAILABLE,
                records=[],
                error=f"{exc}{hint}",
            )
        except MCPError as exc:
            return QueryEvidenceResult(
                status=MCPStatus.UNAVAILABLE,
                records=[],
                error=str(exc),
            )

        if str(server_status.get("status", "")).lower() != "running":
            return QueryEvidenceResult(
                status=MCPStatus.UNAVAILABLE,
                records=[],
                error="Autopsy MCP 서버가 실행 중이 아닙니다.",
            )

        if not server_status.get("caseOpen"):
            return QueryEvidenceResult(
                status=MCPStatus.UNAVAILABLE,
                records=[],
                error="Autopsy에 열려 있는 사건이 없습니다. 먼저 사건을 열어주세요.",
            )

        open_case = str(server_status.get("caseName") or "").strip()
        if open_case.casefold() != case_id.strip().casefold():
            return QueryEvidenceResult(
                status=MCPStatus.NOT_FOUND,
                records=[],
                error=(
                    f"현재 Autopsy에 열린 사건('{open_case}')이 "
                    f"요청한 사건('{case_id.strip()}')과 일치하지 않습니다."
                ),
            )

        try:
            records: list[EvidenceRecord] = []
            records.extend(self._query_linux_trash_records(path, target_utc))
            records.extend(self._query_windows_recycle_records(path, target_utc))
            records.extend(self._query_filesystem_records(path, target_utc))
        except MCPUnavailableError as exc:
            return QueryEvidenceResult(status=MCPStatus.UNAVAILABLE, records=[], error=str(exc))
        except MCPError as exc:
            return QueryEvidenceResult(status=MCPStatus.UNAVAILABLE, records=[], error=str(exc))

        # 중복 레코드 제거 (evidence_type + evidence_reference 기준)
        deduped: list[EvidenceRecord] = []
        seen: set[tuple[str, str, str | None]] = set()
        for rec in records:
            key = (rec.evidence_type, rec.evidence_reference, rec.timestamp)
            if key not in seen:
                seen.add(key)
                deduped.append(rec)

        if not deduped:
            return QueryEvidenceResult(
                status=MCPStatus.NOT_FOUND,
                records=[],
                error="열린 Autopsy 사건에서 조건과 일치하는 원본 증거 기록을 찾지 못했습니다.",
            )

        return QueryEvidenceResult(status=MCPStatus.VERIFIED, records=deduped, error=None)


def query_evidence(
    case_id: str,
    path: str,
    timestamp: str | None = None,
) -> JSONDict:
    """명세서 8쪽 C-B 어댑터 계약: Autopsy MCP 읽기 전용 원본 증거 조회."""
    return AutopsyConnector().query(case_id=case_id, path=path, timestamp=timestamp).to_dict()


def check_autopsy_status() -> JSONDict:
    """UI 안내/자동화 버튼 분기용 Autopsy·MCP 상태 점검."""
    return AutopsyConnector().check_status()


def create_autopsy_case(
    case_id: str,
    evidence_path: StrPath,
    case_base_dir: StrPath | None = None,
    run_ingest: bool = False,
) -> JSONDict:
    """Autopsy CLI로 사건 생성 및 evidence.raw 추가."""
    return AutopsyConnector().create_case(
        case_id=case_id,
        evidence_path=evidence_path,
        case_base_dir=case_base_dir,
        run_ingest=run_ingest,
    )


def open_autopsy_case(
    case_path_or_aut: StrPath,
    auto_enable_mcp: bool = False,
) -> JSONDict:
    """Autopsy 데스크톱 앱으로 지정한 사건 열기."""
    return AutopsyConnector().open_case(case_path_or_aut, auto_enable_mcp=auto_enable_mcp)


def delete_autopsy_case(
    case_path_or_aut: StrPath,
    *,
    confirm: bool = False,
) -> JSONDict:
    """유저 명시 확인(confirm=True) 시 닫혀 있는 Autopsy 사건 폴더 삭제."""
    return AutopsyConnector().delete_case(case_path_or_aut, confirm=confirm)


__all__ = [
    "EvidenceRecord",
    "QueryEvidenceResult",
    "AutopsyConnector",
    "query_evidence",
    "check_autopsy_status",
    "create_autopsy_case",
    "open_autopsy_case",
    "delete_autopsy_case",
]
