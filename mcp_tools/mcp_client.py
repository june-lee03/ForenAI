import json
import os
import subprocess
from enum import StrEnum
from pathlib import Path
from typing import Any


AUTOPSY_INSTALL_ROOT = Path(r"C:\Program Files")
AUTOPSY_MCP_PROTOCOL_VERSION = "2024-11-05"
AUTOPSY_MCP_ENABLED_KEY = "MCP_SERVER_ENABLED"


class MCPStatus(StrEnum):
    VERIFIED = "verified"
    NOT_FOUND = "not_found"
    UNAVAILABLE = "unavailable"


type StrPath = str | Path
type JSONValue = None | bool | int | float | str | list[JSONValue] | dict[str, JSONValue]
type JSONDict = dict[str, JSONValue]


class MCPError(Exception):
    """Autopsy MCP 연동 공통 기반 예외."""


class MCPUnavailableError(MCPError):
    """Autopsy 실행 파일, MCP 서버 또는 열린 사건에 연결할 수 없을 때 발생."""


class MCPToolError(MCPError):
    """MCP 도구 호출 자체가 오류를 반환했을 때 발생."""


def resolve_autopsy_install_dir(explicit_dir: StrPath | None = None) -> Path | None:
    """설치된 Autopsy 디렉토리를 탐색한다 (환경변수 우선 -> C:\\Program Files\\Autopsy-* 최신순)."""
    if explicit_dir is not None:
        candidate = Path(explicit_dir).expanduser()
        if candidate.is_dir():
            return candidate.resolve()

    env_dir = os.getenv("AUTOPSY_INSTALL_DIR", "").strip().strip('"')
    if env_dir:
        candidate = Path(env_dir).expanduser()
        if candidate.is_dir():
            return candidate.resolve()

    if AUTOPSY_INSTALL_ROOT.is_dir():
        matches = sorted(
            (p for p in AUTOPSY_INSTALL_ROOT.glob("Autopsy-*") if p.is_dir()),
            key=lambda p: p.name,
            reverse=True,
        )
        if matches:
            return matches[0].resolve()

    return None


def resolve_autopsy_mcp_exe(explicit_path: StrPath | None = None) -> Path:
    """Autopsy 4.23+ 내장 STDIO MCP 서버 실행 파일(autopsy-mcp-stdio.exe) 경로를 찾는다."""
    candidates: list[Path] = []
    if explicit_path is not None:
        candidates.append(Path(explicit_path).expanduser())

    env_path = os.getenv("AUTOPSY_MCP_PATH", "").strip().strip('"')
    if env_path:
        candidates.append(Path(env_path).expanduser())

    install_dir = resolve_autopsy_install_dir()
    if install_dir is not None:
        candidates.append(install_dir / "bin" / "autopsy-mcp-stdio.exe")

    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()

    raise MCPUnavailableError(
        "Autopsy MCP 서버 실행 파일(autopsy-mcp-stdio.exe)을 찾을 수 없습니다. "
        "Autopsy 4.23 이상이 설치되어 있는지 또는 AUTOPSY_MCP_PATH를 확인해주세요."
    )


def resolve_autopsy_gui_exe(explicit_path: StrPath | None = None) -> Path:
    """Autopsy 데스크톱/CLI 실행 파일(autopsy64.exe) 경로를 찾는다."""
    candidates: list[Path] = []
    if explicit_path is not None:
        candidates.append(Path(explicit_path).expanduser())

    env_path = os.getenv("AUTOPSY_EXE_PATH", "").strip().strip('"')
    if env_path:
        candidates.append(Path(env_path).expanduser())

    install_dir = resolve_autopsy_install_dir()
    if install_dir is not None:
        candidates.append(install_dir / "bin" / "autopsy64.exe")

    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()

    raise MCPUnavailableError(
        "Autopsy 실행 파일(autopsy64.exe)을 찾을 수 없습니다. "
        "Autopsy가 설치되어 있는지 또는 AUTOPSY_EXE_PATH를 확인해주세요."
    )


def get_autopsy_core_properties_path(explicit_path: StrPath | None = None) -> Path:
    """Autopsy의 MCP 활성화 설정 파일(core.properties) 경로를 반환한다."""
    if explicit_path is not None:
        return Path(explicit_path).expanduser().resolve()

    env_path = os.getenv("AUTOPSY_CORE_PROPERTIES", "").strip().strip('"')
    if env_path:
        return Path(env_path).expanduser().resolve()

    appdata = os.getenv("APPDATA", "").strip()
    base = Path(appdata) / "autopsy" if appdata else Path.home() / "AppData" / "Roaming" / "autopsy"

    default_path = base / "dev" / "config" / "Preferences" / "org" / "sleuthkit" / "autopsy" / "core.properties"
    if default_path.is_file():
        return default_path

    if base.is_dir():
        found = list(base.glob("*/config/Preferences/org/sleuthkit/autopsy/core.properties"))
        if found:
            return found[0]

    return default_path


def is_autopsy_mcp_enabled(props_path: StrPath | None = None) -> bool:
    """Autopsy 설정 파일(core.properties)에서 MCP_SERVER_ENABLED=true 여부를 확인한다."""
    path = get_autopsy_core_properties_path(props_path)
    if not path.is_file():
        return False
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("#", "!")):
            continue
        if "=" in line:
            key, val = line.split("=", 1)
            if key.strip() == AUTOPSY_MCP_ENABLED_KEY:
                return val.strip().lower() == "true"
    return False


def enable_autopsy_mcp(props_path: StrPath | None = None) -> Path:
    """Autopsy 설정 파일에 MCP_SERVER_ENABLED=true를 자동 기록한다 (기존 설정 보존)."""
    path = get_autopsy_core_properties_path(props_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    lines: list[str] = []
    if path.is_file():
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()

    updated = False
    new_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith(("#", "!")) and "=" in stripped:
            key, _ = stripped.split("=", 1)
            if key.strip() == AUTOPSY_MCP_ENABLED_KEY:
                new_lines.append(f"{AUTOPSY_MCP_ENABLED_KEY}=true")
                updated = True
                continue
        new_lines.append(line)

    if not updated:
        new_lines.append(f"{AUTOPSY_MCP_ENABLED_KEY}=true")

    path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    return path


def _unwrap_tool_result(result: dict[str, Any]) -> Any:
    """MCP tools/call 응답의 content[].text를 파싱해 Python 객체 또는 문자열로 반환."""
    is_error = bool(result.get("isError"))
    content = result.get("content")
    texts: list[str] = []
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                texts.append(str(item.get("text", "")))
    combined = "\n".join(texts).strip()

    if is_error:
        if "not reachable" in combined.lower() or "no case is currently open" in combined.lower():
            raise MCPUnavailableError(combined)
        raise MCPToolError(combined or "MCP 도구 호출이 실패했습니다.")

    if combined.startswith("Autopsy is not reachable"):
        raise MCPUnavailableError(combined)

    if combined:
        try:
            return json.loads(combined)
        except json.JSONDecodeError:
            return combined
    return result


class AutopsyMCPClient:
    """Autopsy 4.23+ 공식 STDIO MCP 서버와 JSON-RPC 2.0으로 통신하는 읽기 전용 클라이언트."""

    __slots__ = ("__mcp_exe", "__timeout")

    __mcp_exe: Path | None
    __timeout: int

    def __init__(
        self,
        mcp_exe: StrPath | None = None,
        timeout: int = 15,
    ) -> None:
        if type(timeout) is not int or timeout <= 0:
            raise ValueError(f"timeout은 양의 정수여야 합니다. (입력: {timeout!r})")
        self.__mcp_exe = Path(mcp_exe).expanduser().resolve() if mcp_exe is not None else None
        self.__timeout = timeout

    @property
    def executable(self) -> Path:
        if self.__mcp_exe is not None:
            if not self.__mcp_exe.is_file():
                raise MCPUnavailableError(f"지정한 MCP 실행 파일을 찾을 수 없습니다: {self.__mcp_exe}")
            return self.__mcp_exe
        return resolve_autopsy_mcp_exe()

    def _communicate(self, requests: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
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
            stripped = line.strip()
            if not stripped:
                continue
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict) and isinstance(parsed.get("id"), int):
                responses[parsed["id"]] = parsed

        if 1 not in responses:
            detail = stderr.strip() or f"returncode={proc.returncode}"
            raise MCPUnavailableError(f"Autopsy MCP 초기화(initialize)에 실패했습니다: {detail}")

        return responses

    def list_tools(self) -> list[dict[str, Any]]:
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
        """단일 STDIO 세션에서 여러 읽기 전용 MCP 도구를 순차 호출한다."""
        requests: list[dict[str, Any]] = []
        for idx, (tool_name, args) in enumerate(calls, start=2):
            requests.append({
                "jsonrpc": "2.0",
                "id": idx,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": args or {}},
            })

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
            outputs.append(_unwrap_tool_result(resp.get("result", {})))
        return outputs

    def call_tool(self, tool_name: str, arguments: dict[str, Any] | None = None) -> Any:
        return self.call_batch([(tool_name, arguments)])[0]

    def get_server_status(self) -> dict[str, Any]:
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
