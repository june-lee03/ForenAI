import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import time
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any, ClassVar, Self
from urllib.parse import unquote

from dotenv import load_dotenv

from forensic.file_builders import build_evidence_file
from forensic.vm_typing import (
    CommandSpec,
    DiskSlot,
    JSONDict,
    JSONValue,
    StrEnumInput,
    StrPath,
    plain_dict_factory,
)


PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = Path(__file__).resolve().parent / "scripts"
DEFAULT_CONFIG_DIR_NAME = ".config"
VM_PROFILES_FILENAME = "vm_profiles.json"
WINDOWS_EPOCH_OFFSET_100NS = 116_444_736_000_000_000
LAB_DISK_SLOT_KEY = "ForenAI/LabDiskSlot"
PASSWORD_MASK = "***"


# ============================================================
# Enums
# ============================================================

class OSFamily(StrEnum):
    WINDOWS = "windows"
    LINUX = "linux"


class Status(StrEnum):
    SUCCESS = "success"
    FAILED = "failed"


class ActionType(StrEnum):
    CREATE = "create"
    COPY = "copy"
    MOVE = "move"
    RENAME = "rename"
    RECYCLE = "recycle"


class EvidenceType(StrEnum):
    FILESYSTEM = "filesystem"
    RECYCLE_BIN = "recycle_bin"


class DiskFormat(StrEnum):
    VDI = "VDI"
    VMDK = "VMDK"
    VHD = "VHD"
    RAW = "RAW"


class BaseSetupMode(StrEnum):
    COPY = "copy"
    MOVE = "move"


# ============================================================
# Type Aliases (Python 3.12 PEP 695)
# ============================================================

type ArtifactMeta = tuple[str | None, EvidenceType, str]


# ============================================================
# Runtime Validation Helpers
# ============================================================

def coerce_enum[E: StrEnum](
    value: StrEnumInput[E],
    enum_cls: type[E],
    label: str,
) -> E:
    """
    `StrEnum` 인스턴스는 그대로 반환하고 순수 `str`은 대상 열거형으로 변환·검증합니다.

    Args:
        value: 변환할 `StrEnum` 또는 문자열 값.
        enum_cls: 목표 `StrEnum` 클래스.
        label: 오류 메시지에 표시할 필드 이름.

    Returns:
        검증된 `enum_cls` 멤버.

    Raises:
        ValueError: 허용되지 않은 문자열 값인 경우.
        TypeError: `enum_cls` 또는 `str`이 아닌 타입인 경우.
    """
    if isinstance(value, enum_cls):
        return value
    if type(value) is str:
        try:
            return enum_cls(value)
        except ValueError:
            allowed = ", ".join(member.value for member in enum_cls)
            raise ValueError(
                f"{label} 값이 올바르지 않습니다: {value!r} (허용: {allowed})"
            ) from None
    raise TypeError(
        f"{label}은(는) {enum_cls.__name__} 또는 str이어야 합니다. "
        f"(입력: {type(value).__name__})"
    )


def require_positive_int(value: int, label: str) -> int:
    if type(value) is not int:
        raise TypeError(f"{label}은(는) int여야 합니다. (입력: {type(value).__name__})")
    if value <= 0:
        raise ValueError(f"{label}은(는) 양의 정수여야 합니다. (입력: {value})")
    return value


def require_non_empty_str(value: str, label: str) -> str:
    if type(value) is not str:
        raise TypeError(f"{label}은(는) str이어야 합니다. (입력: {type(value).__name__})")
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{label}은(는) 비어 있을 수 없습니다.")
    return stripped


def require_path(value: StrPath, label: str) -> Path:
    if isinstance(value, Path):
        return value
    if type(value) is str:
        stripped = value.strip()
        if not stripped:
            raise ValueError(f"{label} 경로가 비어 있습니다.")
        return Path(stripped)
    raise TypeError(
        f"{label}은(는) str 또는 Path여야 합니다. (입력: {type(value).__name__})"
    )


def require_ova_path(value: StrPath, label: str = "ova_path") -> Path:
    """
    외부 VM 입출력 경로가 `.ova` 단일 포맷인지 검증해 `Path`로 반환합니다.

    Args:
        value: 검증할 `.ova` 파일 경로.
        label: 오류 메시지에 표시할 인자 이름.

    Returns:
        확장자가 `.ova`로 확인된 `Path` 객체.

    Raises:
        TypeError: `value`가 `str` 또는 `Path`가 아닌 경우.
        ValueError: 경로가 비어 있거나 확장자가 `.ova`가 아닌 경우.
    """
    path = require_path(value, label)
    if path.suffix.lower() != ".ova":
        raise ValueError(
            f"{label}은(는) .ova 파일만 지원합니다. (입력: {path.name!r})"
        )
    return path


# ============================================================
# Exceptions
# ============================================================

class ForensicError(Exception):
    """
    forensic 모듈 공통 기반 예외입니다.
    """


class VBoxCommandError(ForensicError):
    """
    VBoxManage CLI 실행 실패 시 발생하는 예외입니다.
    """

    def __init__(self, message: str, returncode: int, stderr: str = "") -> None:
        super().__init__(message)
        self.returncode = returncode
        self.stderr = stderr


class VMNotFoundError(ForensicError):
    """
    지정한 VirtualBox VM을 찾을 수 없을 때 발생하는 예외입니다.
    """


class GuestExecutionError(ForensicError):
    """
    게스트 VM 내부 명령 실행 또는 파일 전송 실패 시 발생하는 예외입니다.
    """


class ArtifactError(ForensicError):
    """
    실제 포렌식 증거(아티팩트) 확인 또는 파싱 실패 시 발생하는 예외입니다.
    """


# ============================================================
# Data Models
# ============================================================


@dataclass(slots=True)
class VMConfig:
    """
    프로젝트 `.env` 기반 VirtualBox VM 및 출력·설정 경로 모델입니다.

    Note:
        `VMConfig.from_env()`로 `.env`를 로드하거나, 직접 생성자로 테스트·UI 커스텀 설정을 주입합니다.
    """

    vm_name: str = "ForenAI-Windows"
    username: str = "forensic"
    password: str = ""
    snapshot: str = "clean-base"
    vboxmanage_path: str = ""
    output_dir: str = "outputs"
    config_path: str | None = None
    os_family: StrEnumInput[OSFamily] | None = None
    lab_disk_mb: int = 64
    headless: bool = True

    def __post_init__(self) -> None:
        self.vm_name = require_non_empty_str(self.vm_name, "vm_name")
        self.username = require_non_empty_str(self.username, "username")
        if type(self.password) is not str:
            raise TypeError(f"password는 str이어야 합니다. (입력: {type(self.password).__name__})")
        self.snapshot = require_non_empty_str(self.snapshot, "snapshot")
        self.output_dir = require_non_empty_str(self.output_dir, "output_dir")
        if self.config_path is not None:
            if type(self.config_path) is not str:
                raise TypeError(f"config_path는 str 또는 None이어야 합니다. (입력: {type(self.config_path).__name__})")
            stripped_cfg = self.config_path.strip().strip('"')
            self.config_path = stripped_cfg or None
        if self.os_family is not None:
            self.os_family = coerce_enum(self.os_family, OSFamily, "os_family")
        self.lab_disk_mb = require_positive_int(self.lab_disk_mb, "lab_disk_mb")
        if type(self.headless) is not bool:
            raise TypeError(f"headless는 bool이어야 합니다. (입력: {type(self.headless).__name__})")
        if type(self.vboxmanage_path) is not str:
            raise TypeError(f"vboxmanage_path는 str이어야 합니다. (입력: {type(self.vboxmanage_path).__name__})")
        if not self.vboxmanage_path.strip():
            self.vboxmanage_path = self.resolve_vboxmanage()

    @property
    def config_dir(self) -> Path:
        """
        설정 디렉토리의 절대 경로를 반환합니다.

        Returns:
            `CONFIG_PATH` 미지정 시 `./.config/`, 상대 경로는 프로젝트 루트 기준, 절대·`~` 경로는 그대로 해석한 `Path`.
        """
        if not self.config_path:
            return (PROJECT_ROOT / DEFAULT_CONFIG_DIR_NAME).resolve()
        candidate = Path(self.config_path).expanduser()
        if candidate.is_absolute():
            return candidate.resolve()
        return (PROJECT_ROOT / candidate).resolve()

    @property
    def profiles_file(self) -> Path:
        return self.config_dir / VM_PROFILES_FILENAME

    @staticmethod
    def _env_str(key: str, *, strip_quotes: bool = False) -> str | None:
        if (raw := os.getenv(key)) is None:
            return None
        cleaned = raw.strip()
        if strip_quotes:
            cleaned = cleaned.strip('"')
        return cleaned or None

    @classmethod
    def resolve_vboxmanage(cls, explicit_path: StrPath | None = None) -> str:
        """
        호스트에 설치된 `VBoxManage.exe` 실행 파일 경로를 우선순위에 따라 탐색합니다.

        Args:
            explicit_path: 직접 지정할 `VBoxManage` 경로(선택).

        Returns:
            실제 존재하는 실행 파일 경로 문자열. 찾지 못하면 기본 명령어 `"VBoxManage"`.

        Note:
            탐색 순서: `explicit_path` -> `VBOXMANAGE_PATH` -> `VBOX_MSI_INSTALL_PATH` ->
            기본 설치 경로(`C:\\Program Files\\Oracle\\VirtualBox\\VBoxManage.exe`) -> `PATH`.
        """
        candidates: list[str] = []
        if explicit_path is not None:
            resolved = require_path(explicit_path, "vboxmanage_path")
            if (cleaned := str(resolved).strip().strip('"')):
                candidates.append(cleaned)

        if (env_path := cls._env_str("VBOXMANAGE_PATH", strip_quotes=True)):
            candidates.append(env_path)

        if (msi_dir := cls._env_str("VBOX_MSI_INSTALL_PATH", strip_quotes=True)):
            candidates.append(str(Path(msi_dir) / "VBoxManage.exe"))

        candidates.append(r"C:\Program Files\Oracle\VirtualBox\VBoxManage.exe")

        for candidate in candidates:
            if Path(candidate).exists():
                return candidate

        if (which_path := shutil.which("VBoxManage") or shutil.which("VBoxManage.exe")):
            return which_path

        return "VBoxManage"

    @classmethod
    def from_env(cls, env_path: StrPath | None = None) -> Self:
        """
        `.env` 파일과 현재 프로세스 환경변수에서 `VMConfig` 인스턴스를 구성합니다.

        Args:
            env_path: 로드할 `.env` 파일 경로(선택). 생략 시 프로젝트 루트의 `.env`를 읽음.

        Returns:
            환경변수가 반영된 `VMConfig` 인스턴스.

        Raises:
            ValueError: `VM_OS`에 `windows`/`linux`/`auto` 외의 값이 지정된 경우.
        """
        target_env = require_path(env_path, "env_path") if env_path is not None else (PROJECT_ROOT / ".env")
        load_dotenv(target_env)

        raw_os = (cls._env_str("VM_OS") or "").lower()
        os_family: OSFamily | None = (
            None if raw_os in ("", "auto") else coerce_enum(raw_os, OSFamily, "VM_OS")
        )

        raw_size = cls._env_str("VM_LAB_DISK_SIZE_MB")
        lab_disk_mb = int(raw_size) if raw_size and raw_size.isdigit() and int(raw_size) > 0 else 64

        raw_headless = (cls._env_str("VM_HEADLESS") or "true").lower()
        headless = raw_headless not in ("0", "false", "no", "off")

        return cls(
            vm_name=cls._env_str("VM_NAME") or "ForenAI-Windows",
            username=cls._env_str("VM_USERNAME") or "forensic",
            password=os.getenv("VM_PASSWORD", ""),
            snapshot=cls._env_str("VM_SNAPSHOT") or "clean-base",
            vboxmanage_path=cls.resolve_vboxmanage(),
            output_dir=cls._env_str("OUTPUT_DIR") or "outputs",
            config_path=cls._env_str("CONFIG_PATH", strip_quotes=True),
            os_family=os_family,
            lab_disk_mb=lab_disk_mb,
            headless=headless,
        )


@dataclass(slots=True)
class VMProfile:
    """
    저장되는 개별 베이스 VM 프로파일 모델입니다.

    Note:
        기본 직렬화(`to_dict()`)에서는 비밀번호를 제외합니다.
    """

    vm_name: str
    username: str = "forensic"
    password: str = ""
    snapshot: str = "clean-base"
    os_family: StrEnumInput[OSFamily] | None = None
    source_vm: str | None = None
    mode: StrEnumInput[BaseSetupMode] | None = None
    lab_disk: str | None = None

    def __post_init__(self) -> None:
        self.vm_name = require_non_empty_str(self.vm_name, "vm_name")
        self.username = require_non_empty_str(self.username, "username")
        if type(self.password) is not str:
            raise TypeError(f"password는 str이어야 합니다. (입력: {type(self.password).__name__})")
        self.snapshot = require_non_empty_str(self.snapshot, "snapshot")
        if self.os_family is not None:
            self.os_family = coerce_enum(self.os_family, OSFamily, "os_family")
        if self.mode is not None:
            self.mode = coerce_enum(self.mode, BaseSetupMode, "mode")

    def to_dict(self, *, include_password: bool = False) -> JSONDict:
        data = asdict(self, dict_factory=plain_dict_factory)
        if not include_password:
            data.pop("password", None)
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        if not isinstance(data, Mapping):
            raise TypeError(f"프로파일 데이터는 Mapping이어야 합니다. (입력: {type(data).__name__})")
        return cls(
            vm_name=data["vm_name"],
            username=data.get("username", "forensic"),
            password=data.get("password", ""),
            snapshot=data.get("snapshot", "clean-base"),
            os_family=data.get("os_family"),
            source_vm=data.get("source_vm"),
            mode=data.get("mode"),
            lab_disk=data.get("lab_disk"),
        )


class VMProfileStore:
    """
    베이스 VM 프로파일 목록을 JSON 배열 파일(`.config/vm_profiles.json`)로 원자적 저장·조회합니다.

    Note:
        저장 시 임시 파일 작성 후 `os.replace()`로 교체하여 쓰기 도중 파일 손상을 방지합니다.
    """

    __slots__ = ("__path",)

    __path: Path

    def __init__(self, path: StrPath | None = None) -> None:
        if path is None:
            self.__path = VMConfig.from_env().profiles_file
        else:
            self.__path = require_path(path, "path").expanduser().resolve()

    @property
    def path(self) -> Path:
        return self.__path

    def load_all(self) -> list[VMProfile]:
        """
        저장된 모든 베이스 VM 프로파일을 로드합니다.

        Returns:
            `VMProfile`의 `list`. 프로파일 파일이 아직 없으면 빈 `list`(`[]`).

        Raises:
            ForensicError: JSON 파싱 실패, 최상위 배열 아님 또는 필수 필드가 누락된 경우.
        """
        if not self.__path.is_file():
            return []
        try:
            raw = json.loads(self.__path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ForensicError(f"프로파일 파일을 읽을 수 없습니다: {self.__path} ({exc})") from exc
        if not isinstance(raw, list):
            raise ForensicError(f"프로파일 파일 형식이 올바르지 않습니다(배열 필요): {self.__path}")
        try:
            return [VMProfile.from_dict(item) for item in raw]
        except (KeyError, TypeError, ValueError) as exc:
            raise ForensicError(f"프로파일 항목 형식이 올바르지 않습니다: {self.__path} ({exc})") from exc

    def get(self, vm_name: str) -> VMProfile | None:
        target = require_non_empty_str(vm_name, "vm_name")
        for profile in self.load_all():
            if profile.vm_name == target:
                return profile
        return None

    def _save_all(self, profiles: list[VMProfile]) -> None:
        self.__path.parent.mkdir(parents=True, exist_ok=True)
        payload = [p.to_dict(include_password=True) for p in profiles]
        text = json.dumps(payload, ensure_ascii=False, indent=2) + "\r\n"

        fd, tmp_name = tempfile.mkstemp(dir=self.__path.parent, prefix=".vm_profiles_", suffix=".tmp")
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                f.write(text)
            os.replace(tmp_path, self.__path)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise

    def upsert(self, profile: VMProfile) -> None:
        if not isinstance(profile, VMProfile):
            raise TypeError(f"profile은 VMProfile이어야 합니다. (입력: {type(profile).__name__})")
        profiles = self.load_all()
        for idx, existing in enumerate(profiles):
            if existing.vm_name == profile.vm_name:
                profiles[idx] = profile
                break
        else:
            profiles.append(profile)
        self._save_all(profiles)

    def remove(self, vm_name: str) -> bool:
        target = require_non_empty_str(vm_name, "vm_name")
        profiles = self.load_all()
        remaining = [p for p in profiles if p.vm_name != target]
        if len(remaining) == len(profiles):
            return False
        self._save_all(remaining)
        return True


@dataclass(slots=True)
class LabFile:
    """
    실습 폴더 내부의 개별 파일 상태를 추적하는 도메인 엔티티입니다.
    """

    path: str
    is_recycled: bool = False

    def __post_init__(self) -> None:
        self.path = require_non_empty_str(self.path, "path")
        if type(self.is_recycled) is not bool:
            raise TypeError(
                f"is_recycled는 bool이어야 합니다. (입력: {type(self.is_recycled).__name__})"
            )

    @property
    def filename(self) -> str:
        return self.path.rsplit("/", 1)[-1]

    @property
    def parent(self) -> str:
        return self.path.rpartition("/")[0]

    def copied_to(self, destination: str) -> Self:
        return type(self)(path=destination, is_recycled=False)

    def moved_to(self, destination: str) -> None:
        self.path = require_non_empty_str(destination, "destination")

    def mark_recycled(self) -> None:
        self.is_recycled = True


@dataclass(slots=True)
class ActionResult:
    """
    명세서 5쪽 `results[]` 단일 작업 실행 결과 모델입니다.
    """

    action_id: int
    action: StrEnumInput[ActionType]
    filename: str
    path: str
    destination: str | None = None
    timestamp: str | None = None
    status: StrEnumInput[Status] = Status.SUCCESS
    evidence_type: StrEnumInput[EvidenceType] | None = None
    evidence_reference: str | None = None

    def __post_init__(self) -> None:
        self.action_id = require_positive_int(self.action_id, "action_id")
        self.action = coerce_enum(self.action, ActionType, "action")
        self.filename = require_non_empty_str(self.filename, "filename")
        self.path = require_non_empty_str(self.path, "path")
        self.status = coerce_enum(self.status, Status, "status")
        if self.evidence_type is not None:
            self.evidence_type = coerce_enum(self.evidence_type, EvidenceType, "evidence_type")

    def to_dict(self) -> JSONDict:
        return asdict(self, dict_factory=plain_dict_factory)


@dataclass(slots=True)
class EvidenceResult:
    """
    명세서 6쪽 `collect_evidence()` 반환 모델입니다.
    """

    evidence_path: str
    sha256: str

    def __post_init__(self) -> None:
        self.evidence_path = require_non_empty_str(self.evidence_path, "evidence_path")
        self.sha256 = require_non_empty_str(self.sha256, "sha256")

    def to_dict(self) -> JSONDict:
        return asdict(self, dict_factory=plain_dict_factory)


@dataclass(slots=True)
class ExecutionResult:
    """
    명세서 5쪽 `execute_scenario()` 최종 반환 모델입니다.
    """

    case_id: str
    status: StrEnumInput[Status]
    results: list[ActionResult] = field(default_factory=list)
    evidence_path: str | None = None
    sha256: str | None = None
    error: str | None = None

    def __post_init__(self) -> None:
        self.case_id = require_non_empty_str(self.case_id, "case_id")
        self.status = coerce_enum(self.status, Status, "status")
        if type(self.results) is not list:
            raise TypeError(f"results는 list여야 합니다. (입력: {type(self.results).__name__})")
        for idx, item in enumerate(self.results):
            if not isinstance(item, ActionResult):
                raise TypeError(
                    f"results[{idx}]는 ActionResult여야 합니다. (입력: {type(item).__name__})"
                )

    def to_dict(self) -> JSONDict:
        return asdict(self, dict_factory=plain_dict_factory)


# ============================================================
# VBox & Machine (VBoxManage.exe 기반 OOP 래퍼)
# ============================================================

def _mask_secrets(args: tuple[str, ...] | list[str]) -> str:
    masked: list[str] = []
    hide_next = False
    for arg in args:
        if hide_next:
            masked.append(PASSWORD_MASK)
            hide_next = False
        elif arg in ("--password", "-p"):
            masked.append(arg)
            hide_next = True
        elif arg.startswith("--password="):
            masked.append(f"--password={PASSWORD_MASK}")
        else:
            masked.append(arg)
    return " ".join(masked)


def _parse_machinereadable(output: str) -> dict[str, str]:
    info: dict[str, str] = {}
    for line in output.splitlines():
        if "=" not in line:
            continue
        raw_k, raw_v = line.split("=", 1)
        key = raw_k.strip().strip('"')
        val = raw_v.strip()
        if len(val) >= 2 and val.startswith('"') and val.endswith('"'):
            val = val[1:-1].replace("\\\\", "\\").replace('\\"', '"')
        info[key] = val
    return info


class VBox:
    """
    `VBoxManage.exe`를 `subprocess.run(..., shell=False)`로 안전하게 호출하는 VirtualBox 호스트 제어 클래스입니다.

    Note:
        모든 오류 메시지와 타임아웃 예외에서는 `--password` 값을 마스킹(`***`)합니다.
    """

    __slots__ = ("__vboxmanage", "__default_timeout", "__ostype_families")

    __vboxmanage: str
    __default_timeout: int
    __ostype_families: dict[str, str] | None

    def __init__(
        self,
        vboxmanage_path: StrPath | None = None,
        default_timeout: int = 120,
    ) -> None:
        self.__vboxmanage = VMConfig.resolve_vboxmanage(vboxmanage_path)
        self.__default_timeout = require_positive_int(default_timeout, "default_timeout")
        self.__ostype_families = None

    @property
    def executable(self) -> str:
        return self.__vboxmanage

    def run(
        self,
        *args: str,
        timeout: int | None = None,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        """
        `VBoxManage` 명령을 실행하고 결과를 반환합니다.

        Args:
            *args: `VBoxManage` 뒤에 전달할 인자 목록.
            timeout: 명령 제한 시간(초, 선택). 생략 시 인스턴스의 `default_timeout`을 사용함.
            check: True면 종료 코드가 0이 아닐 때 `VBoxCommandError`를 발생시킴.

        Returns:
            UTF-8 텍스트 출력이 담긴 `subprocess.CompletedProcess[str]`.

        Raises:
            VBoxCommandError: 실행 파일 미존재, 타임아웃, `OSError`, 또는 `check=True`에서 0이 아닌 종료 코드가 반환된 경우.
        """
        effective_timeout = (
            require_positive_int(timeout, "timeout")
            if timeout is not None
            else self.__default_timeout
        )
        cmd = [self.__vboxmanage, *args]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=effective_timeout,
                check=False,
            )
        except FileNotFoundError as exc:
            raise VBoxCommandError(
                f"VBoxManage 실행 파일을 찾을 수 없습니다: {self.__vboxmanage} "
                "(VirtualBox가 설치되어 있는지 확인해주세요.)",
                returncode=-1,
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise VBoxCommandError(
                f"VBoxManage 명령 시간 초과: {_mask_secrets(args)}",
                returncode=-1,
            ) from exc
        except OSError as exc:
            raise VBoxCommandError(
                f"VBoxManage 프로세스 실행 오류: {exc}",
                returncode=-1,
            ) from exc

        if check and proc.returncode != 0:
            stderr = proc.stderr.strip()
            raise VBoxCommandError(
                f"VBoxManage 실패 (code={proc.returncode}): {_mask_secrets(args)}\n{stderr}",
                returncode=proc.returncode,
                stderr=stderr,
            )
        return proc

    def version(self) -> str:
        return self.run("--version", timeout=15).stdout.strip()

    def get_ostype_families(self) -> dict[str, str]:
        """
        `VBoxManage list ostypes` 공식 출력에서 ID·Description -> Family 매핑을 1회 캐싱해 반환합니다.

        Returns:
            소문자 OS ID/설명을 키로 하고 소문자 Family 이름을 값으로 갖는 `dict`.
        """
        if self.__ostype_families is not None:
            return dict(self.__ostype_families)

        stdout = self.run("list", "ostypes", timeout=30).stdout
        mapping: dict[str, str] = {}
        pending_keys: list[str] = []

        for line in stdout.splitlines():
            stripped = line.strip()
            if stripped.startswith("ID / Description:"):
                val = stripped.split(":", 1)[1].strip()
                if " -- " in val:
                    os_id, os_desc = val.split(" -- ", 1)
                    pending_keys = [os_id.strip().casefold(), os_desc.strip().casefold()]
                else:
                    pending_keys = [val.casefold()]
            elif stripped.startswith("ID:"):
                pending_keys = [stripped.split(":", 1)[1].strip().casefold()]
            elif stripped.startswith("Description:"):
                pending_keys.append(stripped.split(":", 1)[1].strip().casefold())
            elif stripped.startswith("Family:") or stripped.startswith("Family ID:"):
                fam_raw = stripped.split(":", 1)[1].strip()
                family_id = fam_raw.split("(", 1)[0].split("/", 1)[0].strip().casefold()
                for key in pending_keys:
                    if key:
                        mapping[key] = family_id
                pending_keys = []

        self.__ostype_families = mapping
        return dict(mapping)

    def list_machines(self) -> list["Machine"]:
        stdout = self.run("list", "vms", timeout=30).stdout
        machines: list[Machine] = []
        pattern = re.compile(r'^"(.+)"\s+\{([0-9a-fA-F-]+)\}$')
        for line in stdout.splitlines():
            match = pattern.match(line.strip())
            if match:
                machines.append(Machine(self, name=match.group(1), uuid=match.group(2)))
        return machines

    def find_machine(self, name_or_id: str) -> "Machine":
        target = require_non_empty_str(name_or_id, "name_or_id")
        proc = self.run("showvminfo", target, "--machinereadable", timeout=30, check=False)
        if proc.returncode != 0:
            if "VBOX_E_OBJECT_NOT_FOUND" in proc.stderr or "Could not find" in proc.stderr:
                raise VMNotFoundError(f"VM을 찾을 수 없습니다: {target}")
            raise VBoxCommandError(
                f"VM 조회 실패: {target}\n{proc.stderr.strip()}",
                returncode=proc.returncode,
                stderr=proc.stderr.strip(),
            )
        info = _parse_machinereadable(proc.stdout)
        return Machine(self, name=info.get("name", target), uuid=info.get("UUID", target))

    def import_ova(self, ova_path: StrPath, vm_name: str, timeout: int = 600) -> "Machine":
        path = require_ova_path(ova_path, "ova_path").resolve()
        name = require_non_empty_str(vm_name, "vm_name")
        if not path.is_file():
            raise FileNotFoundError(f"OVA 파일을 찾을 수 없습니다: {path}")
        self.run("import", str(path), "--vsys", "0", "--vmname", name, timeout=timeout)
        return self.find_machine(name)

    def export_ova(
        self,
        name_or_id: str,
        ova_path: StrPath,
        overwrite: bool = False,
        timeout: int = 600,
    ) -> Path:
        target_vm = require_non_empty_str(name_or_id, "name_or_id")
        out_path = require_ova_path(ova_path, "ova_path").resolve()
        if out_path.is_dir():
            raise ValueError(f"ova_path는 디렉토리가 아닌 파일 경로여야 합니다: {out_path}")
        if out_path.exists():
            if not overwrite:
                raise FileExistsError(f"이미 존재하는 OVA 파일입니다: {out_path}")
            out_path.unlink()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        self.run("export", target_vm, "--output", str(out_path), timeout=timeout)
        if not out_path.is_file() or out_path.stat().st_size == 0:
            raise ForensicError(f"유효한 OVA 파일을 생성하지 못했습니다: {out_path}")
        return out_path

    def create_medium(
        self,
        filename: StrPath,
        size_mb: int = 64,
        fmt: StrEnumInput[DiskFormat] = DiskFormat.VDI,
    ) -> Path:
        target = require_path(filename, "filename").resolve()
        resolved_size = require_positive_int(size_mb, "size_mb")
        resolved_fmt = coerce_enum(fmt, DiskFormat, "fmt")
        target.parent.mkdir(parents=True, exist_ok=True)
        self.run(
            "createmedium", "disk",
            "--filename", str(target),
            "--size", str(resolved_size),
            "--format", resolved_fmt.value,
            timeout=120,
        )
        return target

    def clone_medium_raw(
        self,
        src_path: StrPath,
        dst_raw_path: StrPath,
        timeout: int = 300,
    ) -> Path:
        """
        VirtualBox 가상 디스크(VDI/VMDK/VHD)를 RAW 포렌식 이미지로 변환합니다.

        Args:
            src_path: 원본 가상 디스크 파일 경로.
            dst_raw_path: 출력할 `evidence.raw` 파일 경로(기존 파일이 있으면 덮어씀).
            timeout: 변환 제한 시간(초).

        Returns:
            생성된 RAW 이미지의 절대 `Path`.

        Raises:
            FileNotFoundError: 원본 가상 디스크가 존재하지 않는 경우.
            VBoxCommandError: `VBoxManage clonemedium` 실행에 실패한 경우.

        Note:
            변환 직후 `closemedium`으로 VirtualBox 미디어 레지스트리에서 RAW 파일을 등록 해제합니다.
            원본 디스크가 부착된 VM은 반드시 `poweroff` 상태여야 합니다.
        """
        src = require_path(src_path, "src_path").resolve()
        dst = require_path(dst_raw_path, "dst_raw_path").resolve()
        if not src.exists():
            raise FileNotFoundError(f"원본 가상 디스크를 찾을 수 없습니다: {src}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            dst.unlink()

        self.run(
            "clonemedium", "disk",
            str(src), str(dst),
            "--format", DiskFormat.RAW.value,
            timeout=timeout,
        )
        # RAW 파일은 유지하고 VirtualBox 미디어 레지스트리 등록만 해제
        self.run("closemedium", "disk", str(dst), timeout=30, check=False)
        return dst

    def close_medium(self, path_or_uuid: StrPath, delete: bool = False) -> None:
        target = str(require_path(path_or_uuid, "path_or_uuid"))
        args = ["closemedium", "disk", target]
        if delete:
            args.append("--delete")
        self.run(*args, timeout=60)


class Machine:
    """
    개별 VirtualBox VM을 제어하는 클래스입니다.
    """

    __slots__ = ("__vbox", "__name", "__uuid")

    __vbox: VBox
    __name: str
    __uuid: str

    def __init__(self, vbox: VBox, name: str, uuid: str) -> None:
        if not isinstance(vbox, VBox):
            raise TypeError(f"vbox는 VBox 인스턴스여야 합니다. (입력: {type(vbox).__name__})")
        self.__vbox = vbox
        self.__name = require_non_empty_str(name, "name")
        self.__uuid = require_non_empty_str(uuid, "uuid")

    @property
    def vbox(self) -> VBox:
        return self.__vbox

    @property
    def name(self) -> str:
        return self.__name

    @property
    def uuid(self) -> str:
        return self.__uuid

    def info(self) -> dict[str, str]:
        stdout = self.__vbox.run("showvminfo", self.__uuid, "--machinereadable", timeout=30).stdout
        return _parse_machinereadable(stdout)

    @property
    def state(self) -> str:
        return self.info().get("VMState", "unknown").lower()

    @property
    def os_type(self) -> str:
        return self.info().get("ostype", "unknown")

    def detect_os_family(self) -> OSFamily | None:
        """
        `VBoxManage list ostypes` 공식 Family 분류로 지원 OS 계열을 판별합니다.

        Returns:
            `OSFamily.WINDOWS` 또는 `OSFamily.LINUX`. 미지원 OS는 `None`.
        """
        family = self.__vbox.get_ostype_families().get(self.os_type.casefold())
        if family == OSFamily.WINDOWS.value:
            return OSFamily.WINDOWS
        if family == OSFamily.LINUX.value:
            return OSFamily.LINUX
        return None

    @property
    def vm_dir(self) -> Path:
        cfg = self.info().get("CfgFile", "")
        if not cfg:
            raise ForensicError(f"VM 설정 파일 경로를 확인할 수 없습니다: {self.__name}")
        return Path(cfg).parent

    def get_extradata(self, key: str) -> str | None:
        proc = self.__vbox.run("getextradata", self.__uuid, key, timeout=15, check=False)
        if proc.returncode != 0:
            return None
        out = proc.stdout.strip()
        if out.startswith("Value:"):
            return out.split("Value:", 1)[1].strip()
        return None

    def set_extradata(self, key: str, value: str) -> None:
        self.__vbox.run("setextradata", self.__uuid, key, value, timeout=15)

    def list_disks(self) -> list[dict[str, Any]]:
        """
        부착된 HDD(가상 디스크) 목록을 컨트롤러·포트·장치 번호와 함께 반환합니다.
        """
        data = self.info()
        controllers = [v for k, v in data.items() if k.startswith("storagecontrollername")]

        disks: list[dict[str, Any]] = []
        for ctrl in controllers:
            prefix = f"{ctrl}-"
            for k, v in data.items():
                if not k.startswith(prefix) or "ImageUUID" in k:
                    continue
                parts = k[len(prefix):].split("-")
                if len(parts) != 2 or not (parts[0].isdigit() and parts[1].isdigit()):
                    continue
                if v.lower() in ("none", "emptydrive", "") or v.lower().endswith(".iso"):
                    continue
                disks.append({
                    "controller": ctrl,
                    "port": int(parts[0]),
                    "device": int(parts[1]),
                    "path": Path(v),
                })

        disks.sort(key=lambda d: (d["controller"], d["port"], d["device"]))
        return disks

    def find_free_hdd_slot(self) -> DiskSlot:
        """
        새 보조 디스크를 부착할 빈 `(controller, port, device)` 슬롯을 탐색합니다.
        """
        data = self.info()
        ctrl_indices = sorted(
            int(k.replace("storagecontrollername", ""))
            for k in data
            if k.startswith("storagecontrollername") and k.replace("storagecontrollername", "").isdigit()
        )
        for idx in ctrl_indices:
            ctrl = data[f"storagecontrollername{idx}"]
            max_ports = int(data.get(f"storagecontrollerportcount{idx}", "2"))
            devs = (0, 1) if "ide" in ctrl.lower() else (0,)
            for port in range(max_ports):
                for dev in devs:
                    slot_val = data.get(f"{ctrl}-{port}-{dev}", "none")
                    if slot_val.lower() == "none":
                        return ctrl, port, dev
        raise ForensicError(f"VM '{self.__name}'에 새 디스크를 부착할 빈 슬롯이 없습니다.")

    def find_lab_disk(self) -> Path | None:
        """
        64MB 실습용 보조 디스크 경로를 탐색합니다(extradata 슬롯 우선 -> 2번째 HDD 폴백).
        """
        disks = self.list_disks()
        if not disks:
            return None

        if (saved_slot := self.get_extradata(LAB_DISK_SLOT_KEY)):
            parts = saved_slot.rsplit(":", 2)
            if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
                ctrl, port, dev = parts[0], int(parts[1]), int(parts[2])
                for d in disks:
                    if d["controller"] == ctrl and d["port"] == port and d["device"] == dev:
                        return d["path"]

        for d in disks:
            if "evidence" in d["path"].name.lower() or "lab" in d["path"].name.lower():
                return d["path"]

        if len(disks) >= 2:
            return disks[-1]["path"]
        return None

    def attach_disk(
        self,
        controller: str,
        port: int,
        device: int,
        medium_path: StrPath,
        mark_as_lab: bool = False,
    ) -> None:
        ctrl = require_non_empty_str(controller, "controller")
        medium = require_path(medium_path, "medium_path").resolve()
        self.__vbox.run(
            "storageattach", self.__uuid,
            "--storagectl", ctrl,
            "--port", str(port),
            "--device", str(device),
            "--type", "hdd",
            "--medium", str(medium),
            timeout=60,
        )
        if mark_as_lab:
            self.set_extradata(LAB_DISK_SLOT_KEY, f"{ctrl}:{port}:{device}")

    def eject_dvds(self) -> None:
        """
        연결된 설치 ISO/DVD 드라이브를 모두 비웁니다.
        """
        data = self.info()
        for k, v in data.items():
            if not v.lower().endswith(".iso"):
                continue
            match = re.match(r"^(.+)-(\d+)-(\d+)$", k)
            if not match:
                continue
            ctrl, port, dev = match.group(1), match.group(2), match.group(3)
            self.__vbox.run(
                "storageattach", self.__uuid,
                "--storagectl", ctrl,
                "--port", port,
                "--device", dev,
                "--type", "dvddrive",
                "--medium", "emptydrive",
                timeout=30,
                check=False,
            )

    def disable_shared_folders(self) -> None:
        """
        명세서 4쪽 기준에 따라 호스트 공유 폴더 접근을 제거합니다.
        """
        data = self.info()
        for k, v in data.items():
            if k.startswith("SharedFolderNameMachineMapping"):
                self.__vbox.run("sharedfolder", "remove", self.__uuid, "--name", v, timeout=30, check=False)

    def start(self, headless: bool = True) -> None:
        if self.state == "running":
            return
        vm_type = "headless" if headless else "gui"
        self.__vbox.run("startvm", self.__uuid, "--type", vm_type, timeout=120)

    def wait_state(self, target_state: str, timeout: int = 60, interval: float = 1.0) -> bool:
        deadline = time.monotonic() + require_positive_int(timeout, "timeout")
        target = require_non_empty_str(target_state, "target_state").lower()
        while time.monotonic() < deadline:
            if self.state == target:
                return True
            time.sleep(interval)
        return self.state == target

    def poweroff(self) -> None:
        if self.state == "poweroff":
            return
        self.__vbox.run("controlvm", self.__uuid, "poweroff", timeout=60, check=False)
        self.wait_state("poweroff", timeout=30)

    def shutdown_gracefully(self, timeout: int = 45) -> None:
        if self.state == "poweroff":
            return
        self.__vbox.run("controlvm", self.__uuid, "acpipowerbutton", timeout=30, check=False)
        if not self.wait_state("poweroff", timeout=timeout):
            self.poweroff()

    def list_snapshots(self) -> list[str]:
        proc = self.__vbox.run("snapshot", self.__uuid, "list", "--machinereadable", timeout=30, check=False)
        if proc.returncode != 0:
            return []
        data = _parse_machinereadable(proc.stdout)
        return [v for k, v in data.items() if k.startswith("SnapshotName")]

    def has_snapshot(self, name: str) -> bool:
        return require_non_empty_str(name, "name") in self.list_snapshots()

    def take_snapshot(self, name: str, description: str = "") -> None:
        snap_name = require_non_empty_str(name, "name")
        args = ["snapshot", self.__uuid, "take", snap_name]
        if description:
            args.extend(["--description", description])
        self.__vbox.run(*args, timeout=120)

    def restore_snapshot(self, name: str) -> None:
        snap_name = require_non_empty_str(name, "name")
        if self.state != "poweroff":
            self.poweroff()
        self.__vbox.run("snapshot", self.__uuid, "restore", snap_name, timeout=120)

    def clone(
        self,
        new_name: str,
        snapshot: str | None = None,
        linked: bool = False,
        timeout: int = 300,
    ) -> Self:
        """
        현재 VM을 전체 복제 또는 스냅샷 기반 Linked Clone으로 복제하고 lab 디스크 슬롯 메타를 승계합니다.

        Args:
            new_name: 새로 등록할 클론 VM 이름.
            snapshot: 복제 기준 스냅샷 이름(`linked=True`일 때 필수).
            linked: True면 디스크 차분만 생성하는 고속 Linked Clone을 수행함.
            timeout: 복제 제한 시간(초).

        Returns:
            복제 완료된 `Machine` 인스턴스.

        Raises:
            ValueError: `linked=True`인데 `snapshot`이 없거나 문자열 인자가 비어 있는 경우.
            VBoxCommandError: `VBoxManage clonevm` 실행에 실패한 경우.
        """
        target_name = require_non_empty_str(new_name, "new_name")
        if linked and not snapshot:
            raise ValueError("linked=True 복제 시 snapshot 이름이 필수입니다.")

        args = ["clonevm", self.__uuid, "--name", target_name, "--register"]
        if snapshot is not None:
            args.extend(["--snapshot", require_non_empty_str(snapshot, "snapshot")])
        if linked:
            args.extend(["--options", "link"])

        self.__vbox.run(*args, timeout=timeout)
        cloned = self.__vbox.find_machine(target_name)

        lab_slot = self.get_extradata(LAB_DISK_SLOT_KEY)
        if lab_slot:
            cloned.set_extradata(LAB_DISK_SLOT_KEY, lab_slot)
        return cloned  # type: ignore[return-value]

    def rename(self, new_name: str) -> None:
        """
        VM 이름을 변경합니다(원본을 그대로 베이스 VM으로 승격하는 `move` 모드용).
        """
        target_name = require_non_empty_str(new_name, "new_name")
        if target_name == self.__name:
            return
        if self.state != "poweroff":
            self.shutdown_gracefully()
        self.__vbox.run("modifyvm", self.__uuid, "--name", target_name, timeout=30)
        self.__name = target_name

    def delete(self) -> None:
        if self.state != "poweroff":
            self.poweroff()
        self.__vbox.run("unregistervm", self.__uuid, "--delete", timeout=120)

    # ---- GuestControl 래퍼 (VirtualBox 7.x 규격, 게스트 Python 불필요) ----

    def _guest_auth_args(self, username: str, password: str) -> list[str]:
        return ["--username", username, "--password", password]

    def guest_run(
        self,
        exe: str,
        args: list[str],
        username: str,
        password: str,
        putenv: dict[str, str] | None = None,
        timeout_ms: int = 30_000,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        """
        VirtualBox 7.x `guestcontrol run`으로 게스트 OS 내부 명령을 실행합니다.

        Args:
            exe: 게스트 OS 내 실행 파일 절대 경로(예: `/bin/sh`, `powershell.exe`).
            args: `--` 뒤에 전달할 명령 인자의 `list`(`argv[0]`인 `exe`는 중복 전달하지 않음).
            username: 게스트 로그인 계정 이름.
            password: 게스트 로그인 비밀번호.
            putenv: 게스트 프로세스에 주입할 환경변수 `dict`(선택).
            timeout_ms: 게스트 프로세스 제한 시간(밀리초).
            check: True면 종료 코드가 0이 아닐 때 `GuestExecutionError`를 발생시킴.

        Returns:
            실행 결과가 담긴 `subprocess.CompletedProcess[str]`.

        Raises:
            GuestExecutionError: `check=True`에서 게스트 명령이 실패한 경우.
            VBoxCommandError: 호스트 `VBoxManage` 호출 자체에 실패한 경우.

        Note:
            게스트 OS가 부팅되어 Guest Additions가 준비(`wait_guest_ready`)된 상태에서 호출해야 합니다.
        """
        cmd: list[str] = [
            "guestcontrol", self.__uuid, "run",
            *self._guest_auth_args(username, password),
            "--exe", exe,
            "--timeout", str(require_positive_int(timeout_ms, "timeout_ms")),
            "--wait-stdout", "--wait-stderr",
        ]
        if putenv:
            for k, v in putenv.items():
                cmd.append(f"--putenv={k}={v}")
        # VirtualBox 7.x: --exe가 기본 argv[0]이므로 '--' 뒤에는 인자만 전달한다.
        if args:
            cmd.append("--")
            cmd.extend(args)

        proc = self.__vbox.run(*cmd, timeout=max(30, timeout_ms // 1000 + 15), check=False)
        if check and proc.returncode != 0:
            raise GuestExecutionError(
                f"게스트 명령 실패 (code={proc.returncode}, exe={exe}):\n"
                f"STDOUT: {proc.stdout.strip()}\nSTDERR: {proc.stderr.strip()}"
            )
        return proc

    def guest_mkdir(
        self,
        guest_dir: str,
        username: str,
        password: str,
        parents: bool = True,
    ) -> None:
        cmd = ["guestcontrol", self.__uuid, "mkdir", *self._guest_auth_args(username, password)]
        if parents:
            cmd.append("--parents")
        cmd.append(guest_dir)
        self.__vbox.run(*cmd, timeout=30)

    def guest_copyto(
        self,
        host_src: StrPath,
        guest_target_dir: str,
        username: str,
        password: str,
    ) -> None:
        src = require_path(host_src, "host_src").resolve()
        sep = "\\" if "\\" in guest_target_dir else "/"
        guest_dst_file = f"{guest_target_dir.rstrip('/\\')}{sep}{src.name}"
        cmd = [
            "guestcontrol", self.__uuid, "copyto",
            *self._guest_auth_args(username, password),
            str(src),
            guest_dst_file,
        ]
        self.__vbox.run(*cmd, timeout=60)

    def guest_copyfrom(
        self,
        guest_src: str,
        host_target_dir: StrPath,
        username: str,
        password: str,
    ) -> Path:
        dst_dir = require_path(host_target_dir, "host_target_dir").resolve()
        dst_dir.mkdir(parents=True, exist_ok=True)
        filename = guest_src.replace("\\", "/").rsplit("/", 1)[-1]
        dst_file = dst_dir / filename
        cmd = [
            "guestcontrol", self.__uuid, "copyfrom",
            *self._guest_auth_args(username, password),
            guest_src,
            str(dst_file),
        ]
        self.__vbox.run(*cmd, timeout=60)
        return dst_file

    def wait_guest_ready(
        self,
        username: str,
        password: str,
        exe: str,
        args: list[str],
        timeout: int = 90,
        interval: float = 2.0,
    ) -> None:
        deadline = time.monotonic() + require_positive_int(timeout, "timeout")
        last_err = ""
        while time.monotonic() < deadline:
            proc = self.guest_run(
                exe=exe,
                args=args,
                username=username,
                password=password,
                timeout_ms=10_000,
                check=False,
            )
            if proc.returncode == 0:
                return
            last_err = proc.stderr.strip() or proc.stdout.strip()
            time.sleep(interval)
        raise GuestExecutionError(
            f"VM '{self.__name}' Guest Additions 준비 시간 초과 ({timeout}s): {last_err}"
        )


# ============================================================
# OS Adapters (외부 스크립트 지연 캐싱 + 게스트 Python 없음)
# ============================================================

class OSAdapter(ABC):
    """
    OS별 게스트 파일 작업 및 실제 아티팩트 파싱 추상 어댑터입니다.
    """

    __slots__ = ("_machine", "_username", "_password")

    _script_cache: ClassVar[dict[tuple[OSFamily, str], str]] = {}

    _machine: Machine
    _username: str
    _password: str

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        cls._script_cache = {}

    def __init__(self, machine: Machine, username: str, password: str) -> None:
        if not isinstance(machine, Machine):
            raise TypeError(f"machine은 Machine 인스턴스여야 합니다. (입력: {type(machine).__name__})")
        self._machine = machine
        self._username = require_non_empty_str(username, "username")
        if type(password) is not str:
            raise TypeError(f"password는 str이어야 합니다. (입력: {type(password).__name__})")
        self._password = password

    @classmethod
    def get_script(
        cls,
        os_family: StrEnumInput[OSFamily],
        filename: StrPath,
    ) -> str:
        """
        `forensic/scripts/<os>/<filename>` 내용을 지연 로드해 클래스 필드에 캐싱합니다.
        """
        resolved_os = coerce_enum(os_family, OSFamily, "os_family")
        rel_name = require_path(filename, "filename")
        if rel_name.is_absolute() or ".." in rel_name.parts:
            raise ValueError(f"허용되지 않는 스크립트 경로입니다: {filename!r}")

        cache_key = (resolved_os, rel_name.as_posix())
        if cache_key not in cls._script_cache:
            script_path = SCRIPTS_DIR / resolved_os.value / rel_name
            if not script_path.is_file():
                raise FileNotFoundError(f"게스트 스크립트를 찾을 수 없습니다: {script_path}")
            # Python universal newline으로 CRLF -> LF 자동 정규화
            cls._script_cache[cache_key] = script_path.read_text(encoding="utf-8")
        return cls._script_cache[cache_key]

    @property
    @abstractmethod
    def os_family(self) -> OSFamily: ...

    @property
    @abstractmethod
    def lab_root(self) -> str: ...

    @abstractmethod
    def ping_command(self) -> CommandSpec: ...

    @abstractmethod
    def init_lab_disk(
        self,
        admin_username: str | None = None,
        admin_password: str | None = None,
    ) -> None: ...

    @abstractmethod
    def shutdown_guest(
        self,
        admin_username: str | None = None,
        admin_password: str | None = None,
    ) -> None: ...

    @abstractmethod
    def create_file(self, rel_path: str, content: str) -> ArtifactMeta: ...

    @abstractmethod
    def copy_file(self, src_rel: str, dst_rel: str) -> ArtifactMeta: ...

    @abstractmethod
    def move_file(self, src_rel: str, dst_rel: str) -> ArtifactMeta: ...

    @abstractmethod
    def rename_file(self, src_rel: str, dst_rel: str) -> ArtifactMeta: ...

    @abstractmethod
    def recycle_file(self, rel_path: str) -> ArtifactMeta: ...

    def wait_ready(
        self,
        timeout: int = 90,
        username: str | None = None,
        password: str | None = None,
    ) -> None:
        exe, args = self.ping_command()
        self._machine.wait_guest_ready(
            username=username if username is not None else self._username,
            password=password if password is not None else self._password,
            exe=exe,
            args=args,
            timeout=timeout,
        )

    @classmethod
    def for_machine(
        cls,
        machine: Machine,
        username: str,
        password: str,
        os_family: StrEnumInput[OSFamily] | None = None,
    ) -> "OSAdapter":
        if os_family is not None:
            resolved = coerce_enum(os_family, OSFamily, "os_family")
        else:
            resolved = machine.detect_os_family()
            if resolved is None:
                raise ForensicError(
                    f"VM '{machine.name}'의 OS를 자동 판별할 수 없습니다 "
                    f"(ostype={machine.os_type!r}). "
                    "지원하는 OS(windows/linux)라면 os_family를 직접 지정해주세요."
                )

        if resolved == OSFamily.WINDOWS:
            return WindowsAdapter(machine, username, password)
        return LinuxAdapter(machine, username, password)


class LinuxAdapter(OSAdapter):
    """
    Linux 계열(Alpine, Ubuntu, Debian 등) 어댑터입니다(`/bin/sh` + XDG Trash).
    """

    __slots__ = ("_mount_root", "_lab_dir")

    def __init__(
        self,
        machine: Machine,
        username: str,
        password: str,
        mount_root: str = "/mnt/evidence",
    ) -> None:
        super().__init__(machine, username, password)
        self._mount_root = require_non_empty_str(mount_root, "mount_root").rstrip("/")
        self._lab_dir = f"{self._mount_root}/lab"

    @property
    def os_family(self) -> OSFamily:
        return OSFamily.LINUX

    @property
    def lab_root(self) -> str:
        return self._lab_dir

    def ping_command(self) -> CommandSpec:
        return "/bin/sh", ["-c", "echo ready"]

    def _run_script(
        self,
        script_name: StrPath,
        pos_args: list[str],
        username: str | None = None,
        password: str | None = None,
        timeout_ms: int = 30_000,
    ) -> str:
        script = self.get_script(self.os_family, script_name)
        proc = self._machine.guest_run(
            exe="/bin/sh",
            args=["-c", script, "_", *pos_args],
            username=username if username is not None else self._username,
            password=password if password is not None else self._password,
            timeout_ms=timeout_ms,
        )
        return proc.stdout.strip()

    def init_lab_disk(
        self,
        admin_username: str | None = None,
        admin_password: str | None = None,
    ) -> None:
        self._run_script(
            "init_lab_disk.sh",
            [self._mount_root, self._username, self._password],
            username=admin_username or "root",
            password=admin_password if admin_password is not None else self._password,
            timeout_ms=120_000,
        )

    def shutdown_guest(
        self,
        admin_username: str | None = None,
        admin_password: str | None = None,
    ) -> None:
        # 비루트 계정으로도 가능한 sync를 먼저 수행해 ext4 버퍼를 디스크에 기록
        self._machine.guest_run(
            exe="/bin/sh",
            args=["-c", "sync"],
            username=self._username,
            password=self._password,
            timeout_ms=15_000,
            check=False,
        )
        self._machine.guest_run(
            exe="/bin/sh",
            args=["-c", "sync && poweroff"],
            username=admin_username or "root",
            password=admin_password if admin_password is not None else self._password,
            timeout_ms=15_000,
            check=False,
        )

    @staticmethod
    def _parse_epoch_utc(output: str) -> str:
        lines = [ln.strip() for ln in output.splitlines() if ln.strip()]
        if not lines:
            raise ArtifactError("게스트 stat 출력이 비어 있습니다.")
        try:
            return datetime.fromtimestamp(int(lines[-1]), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError as exc:
            raise ArtifactError(f"게스트 epoch 시각 파싱 실패: {lines[-1]!r}") from exc

    def _stat_utc(self, rel_path: str) -> str:
        return self._parse_epoch_utc(self._run_script("stat_file.sh", [self._lab_dir, rel_path]))

    def create_file(self, rel_path: str, content: str) -> ArtifactMeta:
        parent_rel = rel_path.rpartition("/")[0]
        filename = rel_path.rsplit("/", 1)[-1]
        guest_parent = f"{self._lab_dir}/{parent_rel}" if parent_rel else self._lab_dir

        with tempfile.TemporaryDirectory(prefix="forenai_create_") as tmp:
            host_file = Path(tmp) / filename
            build_evidence_file(host_file, content, line_ending="\n")
            self._run_script("prep_create.sh", [self._lab_dir, guest_parent, filename])
            self._machine.guest_copyto(
                host_src=host_file,
                guest_target_dir=guest_parent,
                username=self._username,
                password=self._password,
            )

        ts = self._stat_utc(rel_path)
        return ts, EvidenceType.FILESYSTEM, f"lab/{rel_path}"

    def _transfer_file(
        self,
        mode: ActionType,
        src_rel: str,
        dst_rel: str,
    ) -> ArtifactMeta:
        if mode not in (ActionType.COPY, ActionType.MOVE):
            raise ValueError(f"지원하지 않는 전송 모드입니다: {mode!r}")
        dst_parent_rel = dst_rel.rpartition("/")[0]
        dst_parent = f"{self._lab_dir}/{dst_parent_rel}" if dst_parent_rel else self._lab_dir
        dst_name = dst_rel.rsplit("/", 1)[-1]

        epoch_str = self._run_script(
            "transfer_file.sh",
            [mode.value, self._lab_dir, src_rel, dst_parent, dst_name],
        )
        ts = self._parse_epoch_utc(epoch_str)
        return ts, EvidenceType.FILESYSTEM, f"lab/{dst_rel}"

    def copy_file(self, src_rel: str, dst_rel: str) -> ArtifactMeta:
        return self._transfer_file(ActionType.COPY, src_rel, dst_rel)

    def move_file(self, src_rel: str, dst_rel: str) -> ArtifactMeta:
        return self._transfer_file(ActionType.MOVE, src_rel, dst_rel)

    def rename_file(self, src_rel: str, dst_rel: str) -> ArtifactMeta:
        return self._transfer_file(ActionType.MOVE, src_rel, dst_rel)

    @staticmethod
    def parse_trashinfo(text: str) -> tuple[str, str]:
        """
        XDG Trash `.trashinfo` 텍스트에서 원본 경로와 UTC ISO 8601 삭제 시각을 파싱합니다.

        Args:
            text: `.trashinfo` 파일의 전체 UTF-8 텍스트.

        Returns:
            `(URL 디코딩된 원본 경로, "YYYY-MM-DDTHH:MM:SSZ" UTC 시각)` `tuple`.

        Raises:
            ArtifactError: `Path=` 또는 `DeletionDate=`가 누락되었거나 시각 형식이 유효하지 않은 경우.
        """
        orig_path = ""
        del_date = ""
        for line in text.splitlines():
            if line.startswith("Path="):
                orig_path = unquote(line.split("=", 1)[1].strip())
            elif line.startswith("DeletionDate="):
                del_date = line.split("=", 1)[1].strip()

        if not orig_path or not del_date:
            raise ArtifactError(f"유효하지 않은 .trashinfo 형식입니다:\n{text}")

        try:
            dt = datetime.fromisoformat(del_date)
        except ValueError as exc:
            raise ArtifactError(f"유효하지 않은 .trashinfo 삭제 시각입니다: {del_date!r}") from exc
        dt = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
        return orig_path, dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    def recycle_file(self, rel_path: str) -> ArtifactMeta:
        ref_rel = self._run_script("recycle_file.sh", [self._mount_root, self._lab_dir, rel_path])
        guest_info_path = f"{self._mount_root}/{ref_rel}"

        with tempfile.TemporaryDirectory(prefix="forenai_trash_") as tmp:
            local_info = self._machine.guest_copyfrom(
                guest_src=guest_info_path,
                host_target_dir=tmp,
                username=self._username,
                password=self._password,
            )
            orig_path, ts_utc = self.parse_trashinfo(local_info.read_text(encoding="utf-8"))

        if orig_path != f"lab/{rel_path}":
            raise ArtifactError(f".trashinfo 원본 경로 불일치: expected=lab/{rel_path}, actual={orig_path}")
        return ts_utc, EvidenceType.RECYCLE_BIN, ref_rel


class WindowsAdapter(OSAdapter):
    """
    Windows 게스트 어댑터입니다(기본 PowerShell + 실제 `$Recycle.Bin` `$I`/`$R` 파싱).
    """

    __slots__ = ("_drive", "_lab_dir")

    PS_EXE = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"

    def __init__(
        self,
        machine: Machine,
        username: str,
        password: str,
        drive: str = "D:",
    ) -> None:
        super().__init__(machine, username, password)
        self._drive = require_non_empty_str(drive, "drive").rstrip("\\")
        if not re.fullmatch(r"[A-Za-z]:", self._drive):
            raise ValueError(f"drive는 'D:' 형식이어야 합니다. (입력: {drive!r})")
        self._lab_dir = f"{self._drive}\\lab"

    @property
    def os_family(self) -> OSFamily:
        return OSFamily.WINDOWS

    @property
    def lab_root(self) -> str:
        return self._lab_dir

    def ping_command(self) -> CommandSpec:
        return self.PS_EXE, ["-NoProfile", "-NonInteractive", "-Command", "Write-Output ready"]

    def _run_ps_script(
        self,
        script_name: StrPath,
        env_vars: dict[str, str] | None = None,
        username: str | None = None,
        password: str | None = None,
        timeout_ms: int = 30_000,
    ) -> str:
        script = self.get_script(self.os_family, script_name)
        proc = self._machine.guest_run(
            exe=self.PS_EXE,
            args=["-NoProfile", "-NonInteractive", "-Command", script],
            username=username if username is not None else self._username,
            password=password if password is not None else self._password,
            putenv=env_vars,
            timeout_ms=timeout_ms,
        )
        return proc.stdout.strip()

    def init_lab_disk(
        self,
        admin_username: str | None = None,
        admin_password: str | None = None,
    ) -> None:
        self._run_ps_script(
            "init_lab_disk.ps1",
            env_vars={"FORENAI_DRIVE": self._drive, "FORENAI_LAB_ROOT": self._lab_dir},
            username=admin_username,
            password=admin_password,
            timeout_ms=60_000,
        )

    def shutdown_guest(
        self,
        admin_username: str | None = None,
        admin_password: str | None = None,
    ) -> None:
        self._machine.guest_run(
            exe=r"C:\Windows\System32\shutdown.exe",
            args=["/s", "/t", "0"],
            username=admin_username if admin_username is not None else self._username,
            password=admin_password if admin_password is not None else self._password,
            timeout_ms=15_000,
            check=False,
        )

    def _to_win_rel(self, rel_path: str) -> str:
        return rel_path.replace("/", "\\")

    def create_file(self, rel_path: str, content: str) -> ArtifactMeta:
        win_rel = self._to_win_rel(rel_path)
        parent_rel = rel_path.rpartition("/")[0]
        filename = rel_path.rsplit("/", 1)[-1]
        guest_parent = f"{self._lab_dir}\\{self._to_win_rel(parent_rel)}" if parent_rel else self._lab_dir

        with tempfile.TemporaryDirectory(prefix="forenai_create_") as tmp:
            host_file = Path(tmp) / filename
            build_evidence_file(host_file, content, line_ending="\r\n")
            self._run_ps_script(
                "prep_create.ps1",
                env_vars={
                    "FORENAI_LAB_ROOT": self._lab_dir,
                    "FORENAI_PARENT": guest_parent,
                    "FORENAI_NAME": filename,
                },
            )
            self._machine.guest_copyto(
                host_src=host_file,
                guest_target_dir=guest_parent,
                username=self._username,
                password=self._password,
            )

        ts = self._run_ps_script(
            "stat_file.ps1",
            env_vars={"FORENAI_LAB_ROOT": self._lab_dir, "FORENAI_REL": win_rel},
        )
        return ts, EvidenceType.FILESYSTEM, f"lab/{rel_path}"

    def _transfer_file(
        self,
        mode: ActionType,
        src_rel: str,
        dst_rel: str,
    ) -> ArtifactMeta:
        if mode not in (ActionType.COPY, ActionType.MOVE):
            raise ValueError(f"지원하지 않는 전송 모드입니다: {mode!r}")
        ts = self._run_ps_script(
            "transfer_file.ps1",
            env_vars={
                "FORENAI_MODE": mode.value,
                "FORENAI_LAB_ROOT": self._lab_dir,
                "FORENAI_SRC": self._to_win_rel(src_rel),
                "FORENAI_DST": self._to_win_rel(dst_rel),
            },
        )
        return ts, EvidenceType.FILESYSTEM, f"lab/{dst_rel}"

    def copy_file(self, src_rel: str, dst_rel: str) -> ArtifactMeta:
        return self._transfer_file(ActionType.COPY, src_rel, dst_rel)

    def move_file(self, src_rel: str, dst_rel: str) -> ArtifactMeta:
        return self._transfer_file(ActionType.MOVE, src_rel, dst_rel)

    def rename_file(self, src_rel: str, dst_rel: str) -> ArtifactMeta:
        return self._transfer_file(ActionType.MOVE, src_rel, dst_rel)

    @staticmethod
    def parse_recycle_i_file(data: bytes) -> tuple[str, str]:
        """
        Windows `$Recycle.Bin` `$I` 바이너리(v1/v2)에서 원본 경로와 UTC 삭제 시각을 파싱합니다.

        Args:
            data: 게스트 `$Recycle.Bin`에서 복사해 온 `$I...` 파일의 원시 바이트.

        Returns:
            `(UTF-16-LE 디코딩된 원본 경로, "YYYY-MM-DDTHH:MM:SSZ" UTC 시각)` `tuple`.

        Raises:
            ArtifactError: 파일 크기 부족, 잘못된 FILETIME, 미지원 버전, 잘린 경로 또는 UTF-16 디코딩에 실패한 경우.
        """
        if len(data) < 28:
            raise ArtifactError(f"$I 파일 크기가 너무 작습니다: {len(data)} bytes")

        version, _file_size, filetime = struct.unpack_from("<QQQ", data, 0)
        if filetime <= WINDOWS_EPOCH_OFFSET_100NS:
            raise ArtifactError(f"유효하지 않은 FILETIME 값: {filetime}")

        epoch_sec = (filetime - WINDOWS_EPOCH_OFFSET_100NS) / 10_000_000
        ts_utc = datetime.fromtimestamp(epoch_sec, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        try:
            if version == 2:
                char_len = struct.unpack_from("<I", data, 24)[0]
                end = 28 + char_len * 2
                if len(data) < end:
                    raise ArtifactError(f"$I v2 경로 데이터가 잘렸습니다: expected>={end}, actual={len(data)}")
                orig_path = data[28:end].decode("utf-16-le", errors="strict").rstrip("\x00")
            elif version == 1:
                orig_path = data[24:544].decode("utf-16-le", errors="strict").split("\x00", 1)[0]
            else:
                raise ArtifactError(f"지원하지 않는 $I 버전입니다: {version}")
        except UnicodeDecodeError as exc:
            raise ArtifactError(f"$I 원본 경로 UTF-16 디코딩 실패: {exc}") from exc

        return orig_path, ts_utc

    def recycle_file(self, rel_path: str) -> ArtifactMeta:
        win_rel = self._to_win_rel(rel_path)
        i_full_path = self._run_ps_script(
            "recycle_file.ps1",
            env_vars={
                "FORENAI_DRIVE": self._drive,
                "FORENAI_LAB_ROOT": self._lab_dir,
                "FORENAI_SRC": win_rel,
            },
        )

        with tempfile.TemporaryDirectory(prefix="forenai_rbin_") as tmp:
            local_i = self._machine.guest_copyfrom(
                guest_src=i_full_path,
                host_target_dir=tmp,
                username=self._username,
                password=self._password,
            )
            orig_path, ts_utc = self.parse_recycle_i_file(local_i.read_bytes())

        expected_full = f"{self._lab_dir}\\{win_rel}"
        if orig_path.casefold() != expected_full.casefold():
            raise ArtifactError(f"$I 원본 경로 불일치: expected={expected_full}, actual={orig_path}")

        ref = i_full_path.replace("\\", "/")
        if len(ref) >= 3 and ref[1:3] == ":/":
            ref = ref[3:]
        return ts_utc, EvidenceType.RECYCLE_BIN, ref


__all__ = [
    "PROJECT_ROOT",
    "SCRIPTS_DIR",
    "PASSWORD_MASK",
    "OSFamily",
    "Status",
    "ActionType",
    "EvidenceType",
    "DiskFormat",
    "BaseSetupMode",
    "StrPath",
    "StrEnumInput",
    "JSONValue",
    "JSONDict",
    "ArtifactMeta",
    "DiskSlot",
    "CommandSpec",
    "coerce_enum",
    "require_positive_int",
    "require_non_empty_str",
    "require_path",
    "require_ova_path",
    "ForensicError",
    "VBoxCommandError",
    "VMNotFoundError",
    "GuestExecutionError",
    "ArtifactError",
    "VMConfig",
    "VMProfile",
    "VMProfileStore",
    "LabFile",
    "ActionResult",
    "EvidenceResult",
    "ExecutionResult",
    "VBox",
    "Machine",
    "OSAdapter",
    "LinuxAdapter",
    "WindowsAdapter",
]
