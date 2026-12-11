import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from mcp_tools.autopsy_typing import JSONDict, JSONValue, MCPStatus, StrPath


AUTOPSY_INSTALL_ROOT = Path(r"C:\Program Files")
AUTOPSY_MCP_PROTOCOL_VERSION = "2024-11-05"
AUTOPSY_MCP_ENABLED_KEY = "MCP_SERVER_ENABLED"


class MCPError(Exception):
    """
    Autopsy MCP 연동 공통 기반 예외입니다.

    Note:
        하위 예외(`MCPUnavailableError`, `MCPToolError`)를 한 번에 처리할 때 사용합니다.
    """


class MCPUnavailableError(MCPError):
    """
    Autopsy 실행 파일, MCP 서버 또는 열린 사건에 연결할 수 없을 때 발생하는 예외입니다.

    Note:
        `AutopsyConnector.query()`에서는 이 예외를 `MCPStatus.UNAVAILABLE`로 변환합니다.
    """


class MCPToolError(MCPError):
    """
    MCP 서버가 개별 도구 호출 자체에 대해 오류를 반환했을 때 발생하는 예외입니다.
    """


def _env_path(key: str) -> Path | None:
    """
    환경변수 문자열을 따옴표·공백 제거 후 `Path`로 변환합니다.

    Args:
        key: 조회할 환경변수 이름.

    Returns:
        비어 있지 않은 경로 문자열이면 확장된 `Path`, 아니면 `None`.
    """
    if (raw := os.getenv(key)) and (cleaned := raw.strip().strip('"')):
        return Path(cleaned).expanduser()
    return None


def resolve_autopsy_install_dir(explicit_dir: StrPath | None = None) -> Path | None:
    """
    설치된 Autopsy 루트 디렉토리를 우선순위에 따라 탐색합니다.

    Args:
        explicit_dir: 명시적으로 지정할 Autopsy 설치 폴더 경로(선택). 비어 있거나 `None`이면 무시함.

    Returns:
        유효한 Autopsy 설치 디렉토리의 절대 `Path`. 찾지 못하면 `None`.

    Note:
        탐색 순서: `explicit_dir` -> `AUTOPSY_INSTALL_DIR` -> `ProgramFiles`/`ProgramFiles(x86)` 내
        `Autopsy-*`(MCP 실행 파일 보유 및 버전 숫자 내림차순 우선) -> `PATH` 상의 실행 파일 상위 폴더.
    """
    if explicit_dir is not None and (cleaned := str(explicit_dir).strip().strip('"')):
        if (candidate := Path(cleaned).expanduser()).is_dir():
            return candidate.resolve()

    if (env_dir := _env_path("AUTOPSY_INSTALL_DIR")) and env_dir.is_dir():
        return env_dir.resolve()

    seen: set[str] = set()
    matches: list[Path] = []
    for raw_root in (
        os.getenv("ProgramFiles"),
        os.getenv("ProgramFiles(x86)"),
        str(AUTOPSY_INSTALL_ROOT),
        r"C:\Program Files (x86)",
    ):
        if not raw_root or not (cleaned := raw_root.strip().strip('"')):
            continue
        root = Path(cleaned)
        key = str(root).casefold()
        if key not in seen and root.is_dir():
            seen.add(key)
            matches.extend(p for p in root.glob("Autopsy-*") if p.is_dir())

    if matches:
        matches.sort(
            key=lambda p: (
                (p / "bin" / "autopsy-mcp-stdio.exe").is_file(),
                tuple(int(n) for n in re.findall(r"\d+", p.name)),
                p.name.casefold(),
            ),
            reverse=True,
        )
        return matches[0].resolve()

    for exe_name in ("autopsy-mcp-stdio.exe", "autopsy64.exe"):
        if (found := shutil.which(exe_name)):
            return Path(found).resolve().parent.parent

    return None


def _resolve_autopsy_exe(
    explicit_path: StrPath | None,
    env_key: str,
    exe_name: str,
    not_found_msg: str,
) -> Path:
    """
    Autopsy 실행 파일 후보(명시 경로, 환경변수, 설치 폴더, PATH) 중 실제 존재하는 파일을 반환합니다.

    Args:
        explicit_path: 호출자가 직접 지정한 실행 파일 경로.
        env_key: 실행 파일 경로를 담는 환경변수 이름.
        exe_name: 탐색할 실행 파일 이름(예: `autopsy64.exe`).
        not_found_msg: 탐색 실패 시 예외에 포함할 오류 메시지.

    Returns:
        실제 존재하는 실행 파일의 절대 `Path`.

    Raises:
        MCPUnavailableError: 모든 후보 경로에서 실행 파일을 찾지 못한 경우.
    """
    candidates: list[Path] = []
    if explicit_path is not None and (cleaned := str(explicit_path).strip().strip('"')):
        candidates.append(Path(cleaned).expanduser())
    if (env_path := _env_path(env_key)):
        candidates.append(env_path)
    if (install_dir := resolve_autopsy_install_dir()) is not None:
        candidates.append(install_dir / "bin" / exe_name)
    if (which_exe := shutil.which(exe_name)):
        candidates.append(Path(which_exe))

    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()

    raise MCPUnavailableError(not_found_msg)


def resolve_autopsy_mcp_exe(explicit_path: StrPath | None = None) -> Path:
    """
    Autopsy 4.23+ 내장 STDIO MCP 서버 실행 파일(`autopsy-mcp-stdio.exe`) 경로를 반환합니다.

    Args:
        explicit_path: 명시적으로 지정할 실행 파일 경로(선택). 생략 시 환경변수 및 설치 폴더에서 자동 탐색함.

    Returns:
        `autopsy-mcp-stdio.exe`의 절대 `Path`.

    Raises:
        MCPUnavailableError: Autopsy 4.23+ MCP 실행 파일을 찾지 못한 경우.

    Note:
        `AUTOPSY_MCP_PATH` 또는 `AUTOPSY_INSTALL_DIR` 환경변수로 기본 탐색 경로를 재정의할 수 있습니다.
    """
    return _resolve_autopsy_exe(
        explicit_path,
        "AUTOPSY_MCP_PATH",
        "autopsy-mcp-stdio.exe",
        "Autopsy MCP 서버 실행 파일(autopsy-mcp-stdio.exe)을 찾을 수 없습니다. "
        "Autopsy 4.23 이상이 설치되어 있는지 또는 AUTOPSY_MCP_PATH를 확인해주세요.",
    )


def resolve_autopsy_gui_exe(explicit_path: StrPath | None = None) -> Path:
    """
    Autopsy 데스크톱/CLI 실행 파일(`autopsy64.exe`) 경로를 반환합니다.

    Args:
        explicit_path: 명시적으로 지정할 실행 파일 경로(선택). 생략 시 환경변수 및 설치 폴더에서 자동 탐색함.

    Returns:
        `autopsy64.exe`의 절대 `Path`.

    Raises:
        MCPUnavailableError: `autopsy64.exe`를 찾지 못한 경우.

    Note:
        `AUTOPSY_EXE_PATH` 또는 `AUTOPSY_INSTALL_DIR` 환경변수로 기본 탐색 경로를 재정의할 수 있습니다.
    """
    return _resolve_autopsy_exe(
        explicit_path,
        "AUTOPSY_EXE_PATH",
        "autopsy64.exe",
        "Autopsy 실행 파일(autopsy64.exe)을 찾을 수 없습니다. "
        "Autopsy가 설치되어 있는지 또는 AUTOPSY_EXE_PATH를 확인해주세요.",
    )


def get_autopsy_core_properties_path(explicit_path: StrPath | None = None) -> Path:
    """
    Autopsy MCP 활성화 설정 파일(`core.properties`)의 경로를 반환합니다.

    Args:
        explicit_path: 명시적으로 지정할 `core.properties` 경로(선택). 생략 시 환경변수 및 `%APPDATA%\\autopsy`를 탐색함.

    Returns:
        `core.properties` 파일의 `Path`(아직 생성되지 않은 기본 경로 포함).

    Note:
        Autopsy 최초 실행 전에는 `dev/config/Preferences/org/sleuthkit/autopsy/core.properties`가
        아직 없을 수 있으며, 이 경우 해당 기본 경로를 반환합니다.
    """
    if explicit_path is not None and (cleaned := str(explicit_path).strip().strip('"')):
        return Path(cleaned).expanduser().resolve()

    if (env_path := _env_path("AUTOPSY_CORE_PROPERTIES")):
        return env_path.resolve()

    if (appdata := os.getenv("APPDATA")) and (cleaned := appdata.strip()):
        base = Path(cleaned) / "autopsy"
    else:
        base = Path.home() / "AppData" / "Roaming" / "autopsy"

    default_path = base / "dev" / "config" / "Preferences" / "org" / "sleuthkit" / "autopsy" / "core.properties"
    if default_path.is_file():
        return default_path

    if base.is_dir():
        found = sorted(base.glob("*/config/Preferences/org/sleuthkit/autopsy/core.properties"))
        if found:
            return found[0]

    return default_path


def is_autopsy_mcp_enabled(props_path: StrPath | None = None) -> bool:
    """
    Autopsy 설정 파일(`core.properties`)에서 `MCP_SERVER_ENABLED=true` 여부를 확인합니다.

    Args:
        props_path: 확인할 `core.properties` 파일 경로(선택). 생략 시 기본 설정 경로를 사용함.

    Returns:
        `MCP_SERVER_ENABLED=true`가 설정되어 있으면 `True`, 파일이 없거나 비활성이면 `False`.
    """
    path = get_autopsy_core_properties_path(props_path)
    if not path.is_file():
        return False
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("#", "!")) or "=" not in line:
            continue
        key, val = line.split("=", 1)
        if key.strip() == AUTOPSY_MCP_ENABLED_KEY:
            return val.strip().lower() == "true"
    return False


def enable_autopsy_mcp(props_path: StrPath | None = None) -> Path:
    """
    Autopsy 설정 파일(`core.properties`)에 `MCP_SERVER_ENABLED=true`를 기록합니다.

    Args:
        props_path: 수정할 `core.properties` 파일 경로(선택). 생략 시 기본 설정 경로를 사용함.

    Returns:
        기록이 완료된 `core.properties`의 `Path`.

    Note:
        기존 다른 설정 키와 주석은 보존하며, 중복된 `MCP_SERVER_ENABLED` 항목은 1줄로 정리합니다.
        Autopsy가 이미 실행 중이었다면 설정 반영을 위해 Autopsy를 재시작해야 합니다.
    """
    path = get_autopsy_core_properties_path(props_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    lines = path.read_text(encoding="utf-8", errors="replace").splitlines() if path.is_file() else []
    updated = False
    new_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith(("#", "!")) and "=" in stripped:
            key, _ = stripped.split("=", 1)
            if key.strip() == AUTOPSY_MCP_ENABLED_KEY:
                if not updated:
                    new_lines.append(f"{AUTOPSY_MCP_ENABLED_KEY}=true")
                    updated = True
                continue
        new_lines.append(line)

    if not updated:
        new_lines.append(f"{AUTOPSY_MCP_ENABLED_KEY}=true")

    path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    return path


class AutopsyMCPClient:
    """
    Autopsy 4.23+ 공식 STDIO MCP 서버와 JSON-RPC 2.0으로 통신하는 읽기 전용 클라이언트입니다.

    Note:
        각 호출(`call_tool`, `call_batch`, `list_tools`)은 단발성 STDIO 프로세스로
        `initialize` -> `notifications/initialized` -> 요청 순으로 통신한 뒤 종료합니다.
        실제 데이터 조회를 위해서는 Autopsy GUI가 실행 중이고 사건이 열려 있어야 합니다.
    """

    __slots__ = ("__mcp_exe", "__timeout")

    __mcp_exe: Path | None
    __timeout: int

    def __init__(
        self,
        mcp_exe: StrPath | None = None,
        timeout: int = 15,
    ) -> None:
        """
        Autopsy MCP 클라이언트를 초기화합니다.

        Args:
            mcp_exe: `autopsy-mcp-stdio.exe` 명시 경로(선택). `None`이면 호출 시 자동 탐색함.
            timeout: 단일 STDIO 세션 응답 대기 제한 시간(초). 양의 정수.

        Raises:
            ValueError: `timeout`이 양의 정수가 아니거나 `mcp_exe`가 공백 문자열인 경우.
        """
        if type(timeout) is not int or timeout <= 0:
            raise ValueError(f"timeout은 양의 정수여야 합니다. (입력: {timeout!r})")
        if mcp_exe is not None and not (cleaned := str(mcp_exe).strip().strip('"')):
            raise ValueError("mcp_exe 경로는 비어 있을 수 없습니다.")
        self.__mcp_exe = Path(cleaned).expanduser().resolve() if mcp_exe is not None else None
        self.__timeout = timeout

    @property
    def executable(self) -> Path:
        """
        통신에 사용할 `autopsy-mcp-stdio.exe` 경로를 반환합니다.

        Returns:
            실제 존재하는 MCP 실행 파일의 절대 `Path`.

        Raises:
            MCPUnavailableError: 지정했거나 탐색된 실행 파일이 존재하지 않는 경우.
        """
        if self.__mcp_exe is not None:
            if not self.__mcp_exe.is_file():
                raise MCPUnavailableError(f"지정한 MCP 실행 파일을 찾을 수 없습니다: {self.__mcp_exe}")
            return self.__mcp_exe
        return resolve_autopsy_mcp_exe()

    @staticmethod
    def _unwrap_result(result: dict[str, Any]) -> Any:
        """
        MCP `tools/call` 응답의 `content[].text`를 파싱해 Python 객체 또는 문자열로 반환합니다.

        Args:
            result: JSON-RPC 응답의 `result` `dict`.

        Returns:
            JSON 파싱에 성공하면 Python 객체, 평문 응답이면 `str`, 텍스트가 없으면 원본 `result`.

        Raises:
            MCPUnavailableError: Autopsy 미연결 또는 열린 사건 없음 오류 응답인 경우.
            MCPToolError: 그 외 도구 실행 오류(`isError=True`)가 반환된 경우.

        Note:
            정상 JSON 응답(`isError=False`)은 먼저 `json.loads()`를 시도하므로 파일 본문에
            `"No case is currently open"` 같은 문구가 들어 있어도 오탐하지 않습니다.
        """
        is_error = bool(result.get("isError"))
        content = result.get("content")
        texts = [
            str(item.get("text", ""))
            for item in (content if isinstance(content, list) else ())
            if isinstance(item, dict) and item.get("type") == "text"
        ]
        combined = "\n".join(texts).strip()
        lowered = combined.lower()

        if is_error:
            if any(tok in lowered for tok in ("not reachable", "no case is currently open", "fetch failed")):
                raise MCPUnavailableError(combined)
            raise MCPToolError(combined or "MCP 도구 호출이 실패했습니다.")

        if combined:
            try:
                return json.loads(combined)
            except json.JSONDecodeError:
                if "autopsy is not reachable" in lowered or "no case is currently open" in lowered:
                    raise MCPUnavailableError(combined)
                return combined
        return result

    def _communicate(self, requests: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
        """
        STDIO MCP 프로세스를 실행해 JSON-RPC 핸드셰이크와 요청 배치를 송수신합니다.

        Args:
            requests: `id`가 2 이상인 JSON-RPC 요청 `dict`의 `list`.

        Returns:
            응답 `id`를 키로 하고 JSON-RPC 응답 `dict`를 값으로 갖는 `dict`.

        Raises:
            MCPUnavailableError: 실행 실패, 타임아웃 또는 `initialize`(id=1) 응답이 누락된 경우.
        """
        exe = self.executable
        handshake = [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": AUTOPSY_MCP_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "forenai-autopsy-client", "version": "1.0.0"},
                },
            },
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
        ]
        payload = "\n".join(json.dumps(msg, ensure_ascii=False) for msg in [*handshake, *requests]) + "\n"

        try:
            proc = subprocess.Popen(
                [str(exe)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            stdout, stderr = proc.communicate(payload, timeout=self.__timeout)
        except FileNotFoundError as exc:
            raise MCPUnavailableError(f"MCP 실행 파일을 실행할 수 없습니다: {exe}") from exc
        except subprocess.TimeoutExpired as exc:
            proc.kill()
            proc.communicate()
            raise MCPUnavailableError(
                f"Autopsy MCP 서버 응답 시간 초과 ({self.__timeout}s)"
            ) from exc
        except OSError as exc:
            raise MCPUnavailableError(f"Autopsy MCP 프로세스 실행 오류: {exc}") from exc

        responses: dict[int, dict[str, Any]] = {}
        for line in stdout.splitlines():
            if not (stripped := line.strip()):
                continue
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict) and type(parsed.get("id")) is int:
                responses[parsed["id"]] = parsed

        if 1 not in responses:
            err_lines = [
                ln for ln in stderr.splitlines()
                if "ExperimentalWarning" not in ln and "--trace-warnings" not in ln
            ]
            detail = "\n".join(err_lines).strip() or stderr.strip() or f"returncode={proc.returncode}"
            raise MCPUnavailableError(f"Autopsy MCP 초기화(initialize)에 실패했습니다: {detail}")

        return responses

    def list_tools(self) -> list[dict[str, Any]]:
        """
        현재 Autopsy MCP 서버가 노출하는 도구 목록(`tools/list`)을 조회합니다.

        Returns:
            `name`, `description`, `inputSchema` 키를 갖는 도구 메타 `dict`의 `list`.

        Raises:
            MCPUnavailableError: 서버 연결 또는 응답 수신에 실패한 경우.
            MCPToolError: JSON-RPC `error`가 반환된 경우.
        """
        req_id = 2
        responses = self._communicate([{"jsonrpc": "2.0", "id": req_id, "method": "tools/list", "params": {}}])
        resp = responses.get(req_id)
        if resp is None:
            raise MCPUnavailableError("tools/list 응답을 받지 못했습니다.")
        if "error" in resp:
            raise MCPToolError(str(resp["error"]))
        tools = resp.get("result", {}).get("tools", [])
        return tools if isinstance(tools, list) else []

    def call_batch(self, calls: list[tuple[str, dict[str, Any] | None]]) -> list[Any]:
        """
        단일 STDIO 세션에서 여러 읽기 전용 MCP 도구를 순차 호출합니다.

        Args:
            calls: `(도구명, 인자 dict 또는 None)` `tuple`의 `list`.

        Returns:
            입력 `calls`와 같은 순서로 언래핑된 도구 응답의 `list`. `calls`가 비어 있으면 `[]`.

        Raises:
            MCPUnavailableError: 서버 연결 불가, 응답 누락 또는 타임아웃이 발생한 경우.
            MCPToolError: 개별 MCP 도구가 오류를 반환한 경우.

        Note:
            여러 조회를 개별 `call_tool()` 대신 `call_batch()`로 묶으면 프로세스 기동 비용을 줄일 수 있습니다.
        """
        if not calls:
            return []

        requests = [
            {
                "jsonrpc": "2.0",
                "id": idx,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": args or {}},
            }
            for idx, (tool_name, args) in enumerate(calls, start=2)
        ]

        responses = self._communicate(requests)
        outputs: list[Any] = []
        for idx, (tool_name, _) in enumerate(calls, start=2):
            resp = responses.get(idx)
            if resp is None:
                raise MCPUnavailableError(f"MCP 도구 '{tool_name}' 응답을 받지 못했습니다.")
            if "error" in resp:
                err_msg = str(resp["error"])
                if "not reachable" in err_msg.lower():
                    raise MCPUnavailableError(err_msg)
                raise MCPToolError(f"MCP 도구 '{tool_name}' 오류: {err_msg}")
            outputs.append(self._unwrap_result(resp.get("result", {})))
        return outputs

    def call_tool(self, tool_name: str, arguments: dict[str, Any] | None = None) -> Any:
        """
        단일 읽기 전용 MCP 도구를 호출합니다.

        Args:
            tool_name: 호출할 Autopsy MCP 도구 이름(예: `query_files`, `get_file_content`).
            arguments: 도구에 전달할 인자 `dict`(선택).

        Returns:
            파싱된 도구 응답 객체 또는 문자열.

        Raises:
            MCPUnavailableError: 서버 연결 불가 또는 타임아웃이 발생한 경우.
            MCPToolError: 도구 호출 자체에서 오류가 발생한 경우.
        """
        return self.call_batch([(tool_name, arguments)])[0]

    def get_server_status(self) -> dict[str, Any]:
        """
        Autopsy MCP 서버 가동 상태와 현재 열린 사건 정보를 조회합니다.

        Returns:
            `status`, `caseOpen`, `caseName` 등의 키를 갖는 `dict`.

        Raises:
            MCPUnavailableError: Autopsy가 실행 중이 아니거나 MCP 연결이 불가한 경우.
            MCPToolError: 도구 호출 오류가 발생한 경우.
        """
        raw = self.call_tool("get_server_status", {})
        if isinstance(raw, dict):
            return raw
        return {"status": "unknown", "caseOpen": False, "raw": raw}


__all__ = [
    "AUTOPSY_MCP_ENABLED_KEY",
    "MCPStatus",
    "StrPath",
    "JSONValue",
    "JSONDict",
    "MCPError",
    "MCPUnavailableError",
    "MCPToolError",
    "resolve_autopsy_install_dir",
    "resolve_autopsy_mcp_exe",
    "resolve_autopsy_gui_exe",
    "get_autopsy_core_properties_path",
    "is_autopsy_mcp_enabled",
    "enable_autopsy_mcp",
    "AutopsyMCPClient",
]
