import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from mcp_tools.autopsy_typing import JSONDict, MCPStatus, StrPath, plain_dict_factory
from mcp_tools.mcp_client import (
    AutopsyMCPClient,
    MCPError,
    MCPToolError,
    MCPUnavailableError,
    enable_autopsy_mcp,
    is_autopsy_mcp_enabled,
    resolve_autopsy_gui_exe,
)


TIME_TOLERANCE = timedelta(seconds=1)
TRASH_PARENT_MARKERS = ("/.trash-", "/$recycle.bin/")
ILLEGAL_CASE_ID_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
WIN_DRIVE_PATH_RE = re.compile(r"[A-Za-z]:\\[^\x00-\x1f]+")


@dataclass(slots=True)
class EvidenceRecord:
    """
    명세서 8쪽 `query_evidence().records[]` 단일 원본 증거 레코드 모델입니다.

    Note:
        `to_dict()`는 JSON 직렬화가 가능한 순수 dict를 반환합니다.
    """

    path: str
    timestamp: str | None
    evidence_type: str
    evidence_reference: str

    def to_dict(self) -> JSONDict:
        """
        레코드를 JSON 직렬화 가능한 `dict`로 변환합니다.

        Returns:
            `path`, `timestamp`, `evidence_type`, `evidence_reference` 키를 갖는 `dict`.
        """
        return asdict(self, dict_factory=plain_dict_factory)


@dataclass(slots=True)
class QueryEvidenceResult:
    """
    명세서 8쪽 `query_evidence()` 최종 반환 모델입니다.

    Note:
        `status`는 `MCPStatus`(`verified` / `not_found` / `unavailable`)를 사용합니다.
    """

    status: MCPStatus
    records: list[EvidenceRecord] = field(default_factory=list)
    error: str | None = None

    def to_dict(self) -> JSONDict:
        """
        조회 결과를 JSON 직렬화 가능한 `dict`로 변환합니다.

        Returns:
            `status`(순수 `str`), `records`, `error` 키를 갖는 `dict`.
        """
        return asdict(self, dict_factory=plain_dict_factory)


class AutopsyConnector:
    """
    Autopsy 4.23+ MCP 조회 및 CLI/GUI 사건 수명주기 자동화 어댑터입니다.

    Note:
        MCP 조회(`query`)는 완전 읽기 전용이며, Autopsy GUI에 대상 사건이 열려 있어야 합니다.
        사건 생성(`create_case`)은 `autopsy64.exe` CLI를 호출하므로 기존 Autopsy 창이 닫혀 있어야 합니다.
    """

    __slots__ = ("__client",)

    __client: AutopsyMCPClient

    def __init__(self, client: AutopsyMCPClient | None = None) -> None:
        """
        Autopsy 커넥터를 초기화합니다.

        Args:
            client: 주입할 `AutopsyMCPClient` 인스턴스(선택). 생략 시 기본 클라이언트를 생성함.
        """
        self.__client = client or AutopsyMCPClient()

    @property
    def client(self) -> AutopsyMCPClient:
        return self.__client

    @staticmethod
    def _parse_iso_utc(value: str) -> datetime:
        """
        시간대 포함 ISO 8601 문자열을 UTC `datetime`으로 파싱합니다.

        Args:
            value: `Z` 또는 `+09:00` 등 오프셋이 포함된 ISO 8601 시각 문자열.

        Returns:
            UTC로 정규화된 `datetime` 객체.

        Raises:
            ValueError: 비어 있거나 문자열이 아니거나, ISO 형식이 잘못되었거나, 시간대가 없는 경우.
        """
        if type(value) is not str or not (cleaned := value.strip()):
            raise ValueError("시각은 비어 있지 않은 문자열이어야 합니다.")
        parsed = datetime.fromisoformat(cleaned)
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(f"시간대가 포함되지 않은 시각입니다: {value!r}")
        return parsed.astimezone(timezone.utc)

    @classmethod
    def _timestamp_matches(cls, candidate_iso: str | None, target_utc: datetime | None) -> bool:
        if target_utc is None:
            return True
        if not candidate_iso:
            return False
        try:
            return abs(cls._parse_iso_utc(candidate_iso) - target_utc) <= TIME_TOLERANCE
        except ValueError:
            return False

    @staticmethod
    def _norm_rel(value: str) -> str:
        cleaned = value.strip().replace("\\", "/")
        if len(cleaned) >= 2 and cleaned[1] == ":" and cleaned[0].isalpha():
            cleaned = cleaned[2:]
        cleaned = cleaned.lstrip("/")
        if cleaned.lower().startswith("lab/"):
            cleaned = cleaned[4:]
        return cleaned

    @staticmethod
    def _join_rel(parent: str, name: str) -> str:
        clean = parent.replace("\\", "/").strip("/")
        return f"{clean}/{name}" if clean else name

    @classmethod
    def _matches_query_path(cls, query_path: str, candidate_rel: str, candidate_name: str) -> bool:
        if not (q := cls._norm_rel(query_path)):
            return False
        if "/" not in q:
            return candidate_name.casefold() == q.casefold()
        return cls._norm_rel(candidate_rel).casefold() == q.casefold()

    @staticmethod
    def _extract_file_list(payload: Any) -> list[dict[str, Any]]:
        if isinstance(payload, dict) and isinstance(payload.get("result"), list):
            return [item for item in payload["result"] if isinstance(item, dict)]
        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, dict)]
        return []

    def check_status(self) -> JSONDict:
        """
        UI 상태 표시 및 자동화 분기용 Autopsy·MCP 종합 진단 결과를 반환합니다.

        Returns:
            `installed`, `autopsy_exe`, `mcp_exe`, `mcp_config_enabled`,
            `server_running`, `case_open`, `open_case_name`, `error` 키를 갖는 `dict`.

        Note:
            내부 연결 오류는 예외를 던지지 않고 `server_running=False` 및 `error` 메시지로 보고합니다.
        """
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
                if (raw_name := status.get("caseName")):
                    open_case_name = str(raw_name)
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
        """
        `autopsy64.exe` CLI로 새 사건을 생성하고 `evidence.raw`를 데이터 소스로 추가합니다.

        Args:
            case_id: 생성할 Autopsy 사건 이름(경로 구분자 및 Windows 금지문자 불가).
            evidence_path: 데이터 소스로 추가할 RAW 증거 이미지 파일 경로.
            case_base_dir: 사건 폴더를 생성할 상위 디렉토리(선택). 생략 시 `evidence_path.parent / "autopsy_cases"`를 사용함.
            run_ingest: True면 CLI 단계에서 기본 Ingest 모듈까지 함께 실행함.
            timeout: CLI 완료 대기 제한 시간(초). 양의 정수.

        Returns:
            `status`("created"), `case_id`, `case_base_dir`, `aut_path` 키를 갖는 `dict`.

        Raises:
            ValueError: `case_id`, 경로 인자 또는 `timeout`이 유효하지 않은 경우.
            FileNotFoundError: `evidence_path` 파일이 존재하지 않는 경우.
            MCPError: Autopsy가 이미 실행 중이거나 CLI 실행 실패·타임아웃·`.aut` 미생성인 경우.

        Note:
            Autopsy(NetBeans) 단일 인스턴스 락 충돌을 막기 위해 호출 전 실행 중인 Autopsy를 닫아야 합니다.
        """
        if type(case_id) is not str or not (cid := case_id.strip()):
            raise ValueError("case_id는 비어 있지 않은 문자열이어야 합니다.")
        if ".." in cid or ILLEGAL_CASE_ID_RE.search(cid):
            raise ValueError(f"안전하지 않은 case_id입니다: {cid!r}")
        if type(timeout) is not int or timeout <= 0:
            raise ValueError(f"timeout은 양의 정수여야 합니다. (입력: {timeout!r})")

        if type(evidence_path) is str and not evidence_path.strip():
            raise ValueError("evidence_path는 비어 있을 수 없습니다.")
        evidence = Path(evidence_path).expanduser().resolve()
        if not evidence.is_file():
            raise FileNotFoundError(f"증거 이미지를 찾을 수 없습니다: {evidence}")

        if case_base_dir is not None and type(case_base_dir) is str and not case_base_dir.strip():
            raise ValueError("case_base_dir는 비어 있을 수 없습니다.")

        try:
            st = self.__client.get_server_status()
            if str(st.get("status", "")).lower() == "running":
                raise MCPError(
                    "현재 Autopsy가 실행 중입니다. CLI 사건 생성 충돌을 방지하기 위해 "
                    "먼저 실행 중인 Autopsy를 닫아주세요."
                )
        except MCPUnavailableError:
            pass

        base_dir = (
            Path(case_base_dir).expanduser().resolve()
            if case_base_dir is not None
            else (evidence.parent / "autopsy_cases").resolve()
        )
        base_dir.mkdir(parents=True, exist_ok=True)
        before_aut = {p.resolve() for p in base_dir.rglob("*.aut")}

        exe = resolve_autopsy_gui_exe()
        cmd = [
            str(exe),
            "--createCase",
            f"--caseName={cid}",
            f"--caseBaseDir={base_dir}",
            "--addDataSource",
            f"--dataSourcePath={evidence}",
        ]
        if run_ingest:
            cmd.append("--runIngest")

        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise MCPError(f"Autopsy CLI 사건 생성 시간 초과 ({timeout}s)") from exc
        except OSError as exc:
            raise MCPError(f"Autopsy CLI 실행 오류: {exc}") from exc

        if proc.returncode != 0:
            raise MCPError(
                f"Autopsy CLI 사건 생성 실패 (code={proc.returncode}): "
                f"{proc.stderr.strip() or proc.stdout.strip()}"
            )

        new_matching = sorted(
            (
                p for p in base_dir.rglob("*.aut")
                if p.stem.casefold() == cid.casefold() and p.resolve() not in before_aut
            ),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if not new_matching:
            raise MCPError(
                f"Autopsy CLI가 종료되었으나 새 '{cid}.aut' 사건 파일이 생성되지 않았습니다. "
                "이미 다른 Autopsy 창이 열려 있지 않은지 확인해주세요."
            )

        return {
            "status": "created",
            "case_id": cid,
            "case_base_dir": base_dir.as_posix(),
            "aut_path": new_matching[0].as_posix(),
        }

    def open_case(self, case_path_or_aut: StrPath, auto_enable_mcp: bool = False) -> JSONDict:
        """
        Autopsy 데스크톱 앱으로 지정한 `.aut` 사건 파일(또는 사건 폴더)을 비차단 실행합니다.

        Args:
            case_path_or_aut: `.aut` 파일 경로 또는 `.aut`를 포함하는 사건(또는 상위) 폴더 경로.
            auto_enable_mcp: True면 실행 전 `MCP_SERVER_ENABLED=true`를 `core.properties`에 자동 기록함.

        Returns:
            `status`("launched"), `pid`, `aut_path`, `mcp_config_enabled` 키를 갖는 `dict`.

        Raises:
            ValueError: 경로가 비어 있거나 유효한 `.aut` 파일/폴더가 아닌 경우.
            FileNotFoundError: 지정한 폴더 아래에서 `.aut` 파일을 찾지 못한 경우.
            MCPError: `autopsy64.exe`를 찾지 못하거나 프로세스 실행에 실패한 경우.

        Note:
            GUI 로딩이 완료(약 15~20초)된 뒤부터 `query()`를 통한 MCP 조회가 가능합니다.
        """
        if type(case_path_or_aut) is str and not case_path_or_aut.strip():
            raise ValueError("case_path_or_aut 경로는 비어 있을 수 없습니다.")
        target = Path(case_path_or_aut).expanduser().resolve()
        if target.is_dir():
            aut_files = sorted(
                list(target.glob("*.aut")) or list(target.rglob("*.aut")),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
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
        try:
            proc = subprocess.Popen([str(exe), str(aut_file)])
        except OSError as exc:
            raise MCPError(f"Autopsy 실행 오류: {exc}") from exc
        return {
            "status": "launched",
            "pid": proc.pid,
            "aut_path": aut_file.as_posix(),
            "mcp_config_enabled": is_autopsy_mcp_enabled(),
        }

    def delete_case(self, case_path_or_aut: StrPath, *, confirm: bool = False) -> JSONDict:
        """
        유저가 명시적으로 삭제를 확인(`confirm=True`)한 경우 닫혀 있는 Autopsy 사건 폴더를 안전하게 삭제합니다.

        Args:
            case_path_or_aut: 삭제할 `.aut` 파일 경로 또는 단일 사건 폴더 경로.
            confirm: 삭제 확인 플래그. 반드시 키워드 인자로 `True`를 전달해야 함.

        Returns:
            `status`("deleted"), `case_name`, `deleted_path` 키를 갖는 `dict`.

        Raises:
            ValueError: `confirm`이 True가 아니거나, 경로가 비었거나, `.aut`가 없거나, 하위에 복수 사건이 있는 경우.
            FileNotFoundError: 삭제 대상 경로가 존재하지 않는 경우.
            MCPError: 해당 사건이 현재 Autopsy에 열려 있거나 파일 점유로 삭제에 실패한 경우.

        Note:
            상위 폴더(`autopsy_cases/`)를 넘긴 경우 하위에 `.aut`가 정확히 1개일 때만 해당 사건 폴더(`aut_file.parent`)를 삭제합니다.
        """
        if confirm is not True:
            raise ValueError("유저가 삭제를 확인(confirm=True)해야 Autopsy 사건을 삭제할 수 있습니다.")
        if type(case_path_or_aut) is str and not case_path_or_aut.strip():
            raise ValueError("삭제할 case_path_or_aut 경로는 비어 있을 수 없습니다.")

        target = Path(case_path_or_aut).expanduser().resolve()
        if target.is_file() and target.suffix.lower() == ".aut":
            aut_file = target
            case_dir = target.parent
        elif target.is_dir():
            found = list(target.glob("*.aut")) or list(target.rglob("*.aut"))
            if not found:
                raise ValueError(f"Autopsy 사건 폴더가 아닙니다(.aut 파일 없음): {target}")
            if len(found) > 1:
                raise ValueError(
                    f"하위에 여러 Autopsy 사건({len(found)}개)이 존재합니다. "
                    "삭제할 특정 사건 폴더나 .aut 파일을 지정해주세요."
                )
            aut_file = found[0]
            case_dir = aut_file.parent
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

        try:
            shutil.rmtree(case_dir)
        except OSError as exc:
            raise MCPError(
                f"Autopsy 사건 폴더 삭제 실패 (Autopsy 또는 다른 프로세스가 파일을 점유 중일 수 있습니다): {exc}"
            ) from exc

        return {
            "status": "deleted",
            "case_name": aut_file.stem,
            "deleted_path": case_dir.as_posix(),
        }

    def _parse_linux_trash_records(
        self,
        raw_trash: Any,
        query_path: str,
        target_utc: datetime | None,
    ) -> list[EvidenceRecord]:
        trash_files = [
            f for f in self._extract_file_list(raw_trash)
            if f.get("fileType") == "FS"
            and str(f.get("name", "")).endswith(".trashinfo")
            and f.get("objectId") is not None
        ]
        if not trash_files:
            return []

        content_calls = [
            ("get_file_content", {"objectId": int(f["objectId"])})
            for f in trash_files
        ]
        try:
            contents = self.__client.call_batch(content_calls)
        except MCPToolError:
            contents = []
            for tool_name, args in content_calls:
                try:
                    contents.append(self.__client.call_tool(tool_name, args))
                except MCPToolError:
                    contents.append(None)

        matched: list[EvidenceRecord] = []
        for fmeta, content_resp in zip(trash_files, contents):
            if content_resp is None:
                continue
            text = ""
            if isinstance(content_resp, dict):
                inner = content_resp.get("result", content_resp)
                if isinstance(inner, dict):
                    text = str(inner.get("content", ""))
            elif isinstance(content_resp, str):
                text = content_resp

            orig_path = ""
            del_date = ""
            for line in text.splitlines():
                if line.startswith("Path="):
                    orig_path = unquote(line.split("=", 1)[1].strip())
                elif line.startswith("DeletionDate="):
                    del_date = line.split("=", 1)[1].strip()
            if not orig_path or not del_date:
                continue
            try:
                raw_dt = datetime.fromisoformat(del_date)
            except ValueError:
                continue
            raw_dt = raw_dt.replace(tzinfo=timezone.utc) if raw_dt.tzinfo is None else raw_dt.astimezone(timezone.utc)
            orig_rel = self._norm_rel(orig_path)
            del_utc = raw_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

            if not self._matches_query_path(query_path, orig_rel, orig_rel.rsplit("/", 1)[-1]):
                continue
            if not self._timestamp_matches(del_utc, target_utc):
                continue

            matched.append(
                EvidenceRecord(
                    path=orig_rel,
                    timestamp=del_utc,
                    evidence_type="recycle_bin",
                    evidence_reference=self._join_rel(str(fmeta.get("parentPath", "")), str(fmeta.get("name", ""))),
                )
            )
        return matched

    def _parse_windows_recycle_records(
        self,
        raw_rbin: Any,
        query_path: str,
        target_utc: datetime | None,
    ) -> list[EvidenceRecord]:
        """
        Windows `$Recycle.Bin` `$I` 파일에서 원본 경로·삭제 시각을 추출해 일치 레코드를 반환합니다.

        Note:
            `attributes` -> `get_object_children` 아티팩트 -> `$I` 본문 텍스트 폴백 순으로 조회합니다.
        """
        i_files = [
            f for f in self._extract_file_list(raw_rbin)
            if f.get("fileType") == "FS" and str(f.get("name", "")).startswith("$I")
        ]
        if not i_files:
            return []

        def scan_attrs(attr_lists: list[Any]) -> tuple[str, str | None]:
            found_path = ""
            found_ts: str | None = None
            for attrs in attr_lists:
                if not isinstance(attrs, list):
                    continue
                for attr in attrs:
                    if not isinstance(attr, dict):
                        continue
                    atype = str(attr.get("type") or attr.get("attributeType") or "").upper()
                    aval = str(attr.get("value", ""))
                    if "PATH" in atype and aval and not found_path:
                        found_path = aval
                    elif "DATETIME" in atype and aval and found_ts is None:
                        found_ts = aval
            return found_path, found_ts

        # attributes가 비어 있는 $I 파일들은 배치 1회로 자식 아티팩트/본문을 일괄 조회
        parsed_meta: list[tuple[dict[str, Any], str, str | None]] = []
        need_lookup: list[int] = []
        for idx, fmeta in enumerate(i_files):
            p_attr, t_attr = scan_attrs([fmeta.get("attributes")])
            parsed_meta.append((fmeta, p_attr, t_attr))
            if not p_attr and fmeta.get("objectId") is not None:
                need_lookup.append(idx)

        if need_lookup:
            child_calls = [
                ("get_object_children", {"objectId": int(i_files[idx]["objectId"])})
                for idx in need_lookup
            ]
            try:
                child_results = self.__client.call_batch(child_calls)
            except MCPToolError:
                child_results = []
                for tool_name, args in child_calls:
                    try:
                        child_results.append(self.__client.call_tool(tool_name, args))
                    except MCPToolError:
                        child_results.append(None)

            still_missing: list[int] = []
            for idx, children_resp in zip(need_lookup, child_results):
                fmeta, p_attr, t_attr = parsed_meta[idx]
                if isinstance(children_resp, dict):
                    inner = children_resp.get("result", children_resp)
                    children = inner.get("children", []) if isinstance(inner, dict) else ()
                    c_path, c_ts = scan_attrs(
                        [c.get("attributes") for c in children if isinstance(c, dict)]
                    )
                    p_attr = p_attr or c_path
                    t_attr = t_attr or c_ts
                parsed_meta[idx] = (fmeta, p_attr, t_attr)
                if not p_attr:
                    still_missing.append(idx)

            if still_missing:
                content_calls = [
                    ("get_file_content", {"objectId": int(i_files[idx]["objectId"])})
                    for idx in still_missing
                ]
                try:
                    content_results = self.__client.call_batch(content_calls)
                except MCPToolError:
                    content_results = []
                    for tool_name, args in content_calls:
                        try:
                            content_results.append(self.__client.call_tool(tool_name, args))
                        except MCPToolError:
                            content_results.append(None)

                for idx, content_resp in zip(still_missing, content_results):
                    if content_resp is None:
                        continue
                    fmeta, p_attr, t_attr = parsed_meta[idx]
                    inner = content_resp.get("result", content_resp) if isinstance(content_resp, dict) else {}
                    text = str(inner.get("content", "")) if isinstance(inner, dict) else str(content_resp)
                    if (m := WIN_DRIVE_PATH_RE.search(text.replace("\x00", ""))):
                        parsed_meta[idx] = (fmeta, m.group(0).strip(), t_attr)

        matched: list[EvidenceRecord] = []
        for fmeta, orig_path_attr, del_ts_attr in parsed_meta:
            name = str(fmeta.get("name", ""))
            candidate_rel = self._norm_rel(orig_path_attr) if orig_path_attr else name
            candidate_name = candidate_rel.rsplit("/", 1)[-1]
            candidate_ts = del_ts_attr or fmeta.get("createdTime") or fmeta.get("modifiedTime")

            if not self._matches_query_path(query_path, candidate_rel, candidate_name):
                continue
            if not self._timestamp_matches(candidate_ts, target_utc):
                continue

            matched.append(
                EvidenceRecord(
                    path=candidate_rel,
                    timestamp=candidate_ts,
                    evidence_type="recycle_bin",
                    evidence_reference=self._join_rel(str(fmeta.get("parentPath", "")), name),
                )
            )
        return matched

    def _parse_filesystem_records(
        self,
        raw_files: Any,
        query_path: str,
        target_utc: datetime | None,
    ) -> list[EvidenceRecord]:
        matched: list[EvidenceRecord] = []
        for fmeta in self._extract_file_list(raw_files):
            if fmeta.get("fileType") != "FS":
                continue

            parent = str(fmeta.get("parentPath", ""))
            name = str(fmeta.get("name", ""))
            parent_lower = parent.replace("\\", "/").lower()
            if any(marker in parent_lower for marker in TRASH_PARENT_MARKERS):
                continue

            full_rel = self._join_rel(parent, name)
            logical_rel = self._norm_rel(full_rel)
            if not self._matches_query_path(query_path, logical_rel, name):
                continue

            created = fmeta.get("createdTime")
            modified = fmeta.get("modifiedTime")
            if target_utc is not None:
                if self._timestamp_matches(created, target_utc):
                    chosen_ts: str | None = str(created)
                elif self._timestamp_matches(modified, target_utc):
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
        """
        현재 Autopsy에 열려 있는 사건에서 `case_id`·경로·시각이 일치하는 실제 원본 증거를 조회합니다.

        Args:
            case_id: 조회 대상 사건 ID. 현재 Autopsy에 열린 `caseName`과 대소문자 무시로 일치해야 함.
            path: 조회할 파일명 또는 실습 루트 기준 상대 경로(`lab/` 및 드라이브 접두사는 자동 정규화함).
            timestamp: 비교할 시간대 포함 ISO 8601 시각 문자열(선택). 지정 시 UTC 기준 ±1초 오차를 허용함.

        Returns:
            조회 상태(`VERIFIED` / `NOT_FOUND` / `UNAVAILABLE`), 일치 레코드 목록, 오류 메시지를 담은 `QueryEvidenceResult`.

        Note:
            명세서 8쪽 계약에 따라 모든 MCP 연결·도구 오류는 예외를 전파하지 않고 `UNAVAILABLE` 결과로 반환합니다.
            호출 전 Autopsy GUI가 실행 중이고 `MCP_SERVER_ENABLED=true`이며 해당 `case_id` 사건이 열려 있어야 합니다.
        """
        if type(case_id) is not str or not (cid := case_id.strip()):
            return QueryEvidenceResult(
                status=MCPStatus.NOT_FOUND,
                records=[],
                error="case_id가 비어 있습니다.",
            )
        if type(path) is not str or not self._norm_rel(path):
            return QueryEvidenceResult(
                status=MCPStatus.NOT_FOUND,
                records=[],
                error="조회할 파일 경로(path)가 비어 있습니다.",
            )

        target_utc: datetime | None = None
        if timestamp is not None and not (type(timestamp) is str and not timestamp.strip()):
            try:
                target_utc = self._parse_iso_utc(timestamp)
            except ValueError as exc:
                return QueryEvidenceResult(
                    status=MCPStatus.NOT_FOUND,
                    records=[],
                    error=f"시각 형식 오류: {exc}",
                )

        try:
            server_status = self.__client.get_server_status()
        except MCPUnavailableError as exc:
            hint = "" if is_autopsy_mcp_enabled() else " (Autopsy 설정에서 MCP_SERVER_ENABLED=true가 꺼져 있습니다.)"
            return QueryEvidenceResult(status=MCPStatus.UNAVAILABLE, records=[], error=f"{exc}{hint}")
        except MCPError as exc:
            return QueryEvidenceResult(status=MCPStatus.UNAVAILABLE, records=[], error=str(exc))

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
        if open_case.casefold() != cid.casefold():
            return QueryEvidenceResult(
                status=MCPStatus.NOT_FOUND,
                records=[],
                error=(
                    f"현재 Autopsy에 열린 사건('{open_case}')이 "
                    f"요청한 사건('{cid}')과 일치하지 않습니다."
                ),
            )

        try:
            base_name = self._norm_rel(path).rsplit("/", 1)[-1]
            batch_calls: list[tuple[str, dict[str, Any]]] = [
                ("query_files", {"nameContains": ".trashinfo", "isDirectory": False, "limit": 500}),
                ("query_files", {"pathContains": "$Recycle.Bin", "isDirectory": False, "limit": 500}),
            ]
            if base_name:
                batch_calls.append(
                    ("query_files", {"nameContains": base_name, "isDirectory": False, "limit": 500})
                )
            batch_results = self.__client.call_batch(batch_calls)
            raw_trash = batch_results[0]
            raw_rbin = batch_results[1]
            raw_fs = batch_results[2] if len(batch_results) > 2 else []

            records: list[EvidenceRecord] = []
            records.extend(self._parse_linux_trash_records(raw_trash, path, target_utc))
            records.extend(self._parse_windows_recycle_records(raw_rbin, path, target_utc))
            records.extend(self._parse_filesystem_records(raw_fs, path, target_utc))
        except MCPError as exc:
            return QueryEvidenceResult(status=MCPStatus.UNAVAILABLE, records=[], error=str(exc))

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
    """
    명세서 8쪽 C-B 어댑터 계약에 따라 Autopsy MCP 읽기 전용 원본 증거를 조회합니다.

    Args:
        case_id: 조회할 사건 ID.
        path: 조회할 파일명 또는 상대 경로.
        timestamp: 비교할 시간대 포함 ISO 8601 시각(선택).

    Returns:
        `status`, `records`, `error` 키를 갖는 JSON 직렬화 가능 `dict`.

    Note:
        내부적으로 `AutopsyConnector().query(...)`를 호출하며, 연결 불가 시 `status="unavailable"`을 반환합니다.
    """
    return AutopsyConnector().query(case_id=case_id, path=path, timestamp=timestamp).to_dict()


def check_autopsy_status() -> JSONDict:
    """
    UI 안내 및 자동화 버튼 분기를 위해 Autopsy·MCP 상태를 점검합니다.

    Returns:
        설치 여부, 실행 파일 경로, MCP 설정 활성 여부, 서버 실행 및 열린 사건 키를 갖는 `dict`.
    """
    return AutopsyConnector().check_status()


def create_autopsy_case(
    case_id: str,
    evidence_path: StrPath,
    case_base_dir: StrPath | None = None,
    run_ingest: bool = False,
) -> JSONDict:
    """
    Autopsy CLI로 새 사건을 생성하고 `evidence.raw`를 데이터 소스로 추가합니다.

    Args:
        case_id: 생성할 사건 이름.
        evidence_path: 추가할 `evidence.raw` 경로.
        case_base_dir: 사건 저장 상위 폴더(선택).
        run_ingest: 기본 Ingest 모듈 실행 여부.

    Returns:
        `status`, `case_id`, `case_base_dir`, `aut_path` 키를 갖는 `dict`.

    Raises:
        ValueError: 인자 형식이 잘못된 경우.
        FileNotFoundError: `evidence_path`가 존재하지 않는 경우.
        MCPError: Autopsy 실행 중 충돌 또는 CLI 실행에 실패한 경우.

    Note:
        호출 전 실행 중인 Autopsy 창이 없어야 합니다.
    """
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
    """
    Autopsy 데스크톱 앱으로 지정한 사건을 엽니다.

    Args:
        case_path_or_aut: `.aut` 파일 또는 사건 폴더 경로.
        auto_enable_mcp: True면 실행 전 MCP 서버 설정을 자동 활성화함.

    Returns:
        `status`, `pid`, `aut_path`, `mcp_config_enabled` 키를 갖는 `dict`.

    Raises:
        ValueError: 잘못된 경로 인자인 경우.
        FileNotFoundError: `.aut` 파일을 찾지 못한 경우.
        MCPError: 실행 파일 탐색이나 기동에 실패한 경우.
    """
    return AutopsyConnector().open_case(case_path_or_aut, auto_enable_mcp=auto_enable_mcp)


def delete_autopsy_case(
    case_path_or_aut: StrPath,
    *,
    confirm: bool = False,
) -> JSONDict:
    """
    유저 명시 확인(`confirm=True`) 시 닫혀 있는 Autopsy 사건 폴더를 안전하게 삭제합니다.

    Args:
        case_path_or_aut: 삭제할 `.aut` 파일 또는 단일 사건 폴더 경로.
        confirm: 삭제 확인 플래그(`True` 필수).

    Returns:
        `status`, `case_name`, `deleted_path` 키를 갖는 `dict`.

    Raises:
        ValueError: `confirm` 미확인, 비어 있는 경로, `.aut` 없음 또는 복수 사건이 감지된 경우.
        FileNotFoundError: 대상 경로가 존재하지 않는 경우.
        MCPError: 현재 열려 있는 사건이거나 파일 락으로 삭제에 실패한 경우.
    """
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
