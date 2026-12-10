import math
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, ClassVar, Self

from forensic.classes import (
    ActionResult,
    ActionType,
    ArtifactMeta,
    LabFile,
    OSAdapter,
    Status,
    coerce_enum,
    require_positive_int,
)
from forensic.file_builders import (
    SUPPORTED_EXTENSIONS,
    validate_content_for_extension,
)


RESERVED_NAMES = frozenset({
    "CON", "PRN", "AUX", "NUL",
    "COM1", "COM2", "COM3", "COM4", "COM5",
    "COM6", "COM7", "COM8", "COM9",
    "LPT1", "LPT2", "LPT3", "LPT4", "LPT5",
    "LPT6", "LPT7", "LPT8", "LPT9",
    "COM¹", "COM²", "COM³",
    "LPT¹", "LPT²", "LPT³",
    "CONIN$", "CONOUT$",
})

ILLEGAL_PATH_RE = re.compile(r'[<>:"|?*\x00-\x1f]')


def validate_rel_path(path: Any) -> str:
    """
    명세서 4쪽 VM 실행 안전성 기준에 따라 실습 루트 기준 상대 경로를 2중 검증합니다.

    Args:
        path: 검증할 상대 파일 경로 문자열(구분자 `/`만 허용).

    Returns:
        검증을 통과한 원본 상대 경로 문자열.

    Raises:
        ValueError: 빈 문자열, 절대/UNC 경로, 역슬래시, 드라이브/ADS(`:`), 금지 문자,
            `..`/`.` 루트 이탈 위험, Windows 예약 장치명, 미지원 확장자가 포함된 경우.
    """
    if type(path) is not str or not path.strip():
        raise ValueError("파일 경로가 비어 있거나 문자열이 아닙니다.")

    if path.startswith(("/", "\\")):
        raise ValueError(f"절대 경로 및 UNC 경로 사용 금지: {path}")

    if "\\" in path:
        raise ValueError(f"경로 구분자는 /만 허용됩니다: {path}")

    if ":" in path:
        raise ValueError(f"드라이브 문자 및 ADS(:) 사용 금지: {path}")

    if ILLEGAL_PATH_RE.search(path):
        raise ValueError(f"허용되지 않는 경로 문자가 포함되어 있습니다: {path}")

    for part in path.split("/"):
        if part in ("", ".", ".."):
            raise ValueError(f"실습 루트 이탈 위험 상대 경로: {path}")
        if part != part.strip() or part.endswith("."):
            raise ValueError(f"잘못된 파일 또는 폴더 이름: {part}")

        stem = part.split(".", 1)[0].rstrip().upper()
        if stem in RESERVED_NAMES:
            raise ValueError(f"Windows 예약 이름 사용 금지: {part}")

    suffix = Path(path).suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        allowed = ", ".join(sorted(SUPPORTED_EXTENSIONS))
        raise ValueError(f"지원하지 않는 파일 형식입니다: {path} (허용: {allowed})")

    return path


class FileOperator:
    """
    실습 파일 엔티티(`LabFile`) 상태를 추적하며 VM 내 5종 파일 작업을 안전하게 실행합니다.

    Note:
        `VMController.run_scenario()`가 부팅 전에 `FileOperator.validate_scenario()`를 먼저 호출해
        모든 작업과 상태 전이를 사전 검증한 뒤, 부팅된 게스트 어댑터에 `execute_actions()`를 실행합니다.
    """

    __slots__ = ("__adapter", "__action_delay_sec", "__allow_extension_change", "__files")

    __adapter: OSAdapter
    __action_delay_sec: float
    __allow_extension_change: bool
    __files: dict[str, LabFile]

    def __init__(
        self,
        adapter: OSAdapter,
        action_delay_sec: float = 1.0,
        *,
        allow_extension_change: bool = False,
    ) -> None:
        """
        파일 작업 실행기를 초기화합니다.

        Args:
            adapter: 대상 VM OS에 맞는 `OSAdapter`(`LinuxAdapter` 또는 `WindowsAdapter`).
            action_delay_sec: 연속 작업 사이 타임스탬프 구분을 위한 대기 시간(초)(0 이상의 유한 실수).
            allow_extension_change: True면 copy/move/rename 시 확장자 변경(위장 트릭)을 허용함.

        Raises:
            TypeError: `adapter`가 `OSAdapter`가 아니거나 `allow_extension_change`가 `bool`이 아닌 경우.
            ValueError: `action_delay_sec`가 음수, `bool`, `NaN` 또는 `Inf`인 경우.
        """
        if not isinstance(adapter, OSAdapter):
            raise TypeError(f"adapter는 OSAdapter여야 합니다. (입력: {type(adapter).__name__})")
        if type(action_delay_sec) not in (int, float) or not math.isfinite(action_delay_sec) or action_delay_sec < 0:
            raise ValueError(f"action_delay_sec는 0 이상의 유한한 숫자여야 합니다. (입력: {action_delay_sec!r})")
        if type(allow_extension_change) is not bool:
            raise TypeError(
                f"allow_extension_change는 bool이어야 합니다. (입력: {type(allow_extension_change).__name__})"
            )
        self.__adapter = adapter
        self.__action_delay_sec = float(action_delay_sec)
        self.__allow_extension_change = allow_extension_change
        self.__files = {}

    @property
    def files(self) -> dict[str, LabFile]:
        return dict(self.__files)

    @staticmethod
    def _check_extension_preserved(src_rel: str, dst_rel: str, *, allow_extension_change: bool) -> None:
        if allow_extension_change:
            return
        src_ext = Path(src_rel).suffix.lower()
        dst_ext = Path(dst_rel).suffix.lower()
        if src_ext != dst_ext:
            raise ValueError(
                f"확장자 변경은 허용되지 않습니다: {src_rel} ({src_ext}) -> {dst_rel} ({dst_ext})"
            )

    @staticmethod
    def _check_destination_conflict(
        norm_path: str,
        existing_files: set[str],
        directories: set[str],
    ) -> None:
        if norm_path in existing_files:
            raise ValueError(f"기존 파일 덮어쓰기 금지: {norm_path}")
        if norm_path in directories:
            raise ValueError(f"폴더와 파일 경로가 충돌합니다: {norm_path}")

        parts = norm_path.split("/")
        for idx in range(1, len(parts)):
            parent = "/".join(parts[:idx])
            if parent in existing_files:
                raise ValueError(f"상위 경로가 기존 파일과 충돌합니다: {parent}")

    @staticmethod
    def _register_parents(norm_path: str, directories: set[str]) -> None:
        parts = norm_path.split("/")
        for idx in range(1, len(parts)):
            directories.add("/".join(parts[:idx]))

    @classmethod
    def validate_scenario(
        cls,
        scenario: Any,
        *,
        allow_extension_change: bool = False,
    ) -> list[dict[str, Any]]:
        """
        A 담당 검증과 독립적으로 B 담당 VM 실행 전 시나리오와 작업 상태 전이를 재검증합니다.

        Args:
            scenario: `actions` 키를 갖는 시나리오 `dict`.
            allow_extension_change: True면 copy/move/rename 시 확장자 변경을 허용함.

        Returns:
            검증을 통과한 작업 `dict`의 `list`.

        Raises:
            ValueError: 필수 필드 누락, 중복 작업 ID, 경로 보안 위반, content 형식 오류,
                존재하지 않는 원본 참조, 덮어쓰기/폴더 충돌 또는 rename 폴더 변경을 시도한 경우.
            TypeError: 작업 ID나 action 필드의 타입이 올바르지 않은 경우.
        """
        if not isinstance(scenario, dict):
            raise ValueError("시나리오는 dict여야 합니다.")

        actions = scenario.get("actions")
        if not isinstance(actions, list) or not actions:
            raise ValueError("actions는 비어 있지 않은 리스트여야 합니다.")

        action_ids: set[int] = set()
        existing_files: set[str] = set()
        directories: set[str] = set()
        validated: list[dict[str, Any]] = []

        for item in actions:
            if not isinstance(item, dict):
                raise ValueError("각 작업 항목은 dict여야 합니다.")

            for req_key in ("id", "action", "path"):
                if req_key not in item:
                    raise ValueError(f"파일 작업 필수 항목 누락: {req_key}")

            action_id = require_positive_int(item["id"], "작업 ID")
            if action_id in action_ids:
                raise ValueError(f"중복된 작업 ID: {action_id}")
            action_ids.add(action_id)

            act_type = coerce_enum(item["action"], ActionType, "action")
            rel_path = validate_rel_path(item["path"])
            norm_path = rel_path.casefold()

            if act_type == ActionType.CREATE:
                if "content" not in item or type(item["content"]) is not str:
                    raise ValueError(f"작업 {action_id}: content는 문자열이어야 합니다.")
                validate_content_for_extension(rel_path, item["content"])
                cls._check_destination_conflict(norm_path, existing_files, directories)
                cls._register_parents(norm_path, directories)
                existing_files.add(norm_path)

            elif act_type in (ActionType.COPY, ActionType.MOVE, ActionType.RENAME):
                if norm_path not in existing_files:
                    raise ValueError(f"존재하지 않는 원본 파일: {rel_path}")
                if "destination" not in item:
                    raise ValueError(f"작업 {action_id}: destination 누락")

                dst_path = validate_rel_path(item["destination"])
                cls._check_extension_preserved(
                    rel_path,
                    dst_path,
                    allow_extension_change=allow_extension_change,
                )
                norm_dst = dst_path.casefold()
                if norm_path == norm_dst:
                    raise ValueError("원본과 목적지 경로가 동일합니다.")

                cls._check_destination_conflict(norm_dst, existing_files, directories)

                if act_type == ActionType.RENAME:
                    if norm_path.rpartition("/")[0] != norm_dst.rpartition("/")[0]:
                        raise ValueError("rename은 같은 부모 폴더 내에서만 허용됩니다.")

                cls._register_parents(norm_dst, directories)
                if act_type in (ActionType.MOVE, ActionType.RENAME):
                    existing_files.remove(norm_path)
                existing_files.add(norm_dst)

            elif act_type == ActionType.RECYCLE:
                if norm_path not in existing_files:
                    raise ValueError(f"휴지통으로 이동할 파일이 없습니다: {rel_path}")
                existing_files.remove(norm_path)

            validated.append(item)

        return validated

    def task_create(self, action: dict[str, Any]) -> ArtifactMeta:
        rel_path = validate_rel_path(action["path"])
        validate_content_for_extension(rel_path, action["content"])
        key = rel_path.casefold()
        if key in self.__files:
            raise ValueError(f"이미 존재하는 파일입니다: {rel_path}")

        meta = self.__adapter.create_file(rel_path, action["content"])
        self.__files[key] = LabFile(path=rel_path)
        return meta

    def task_copy(self, action: dict[str, Any]) -> ArtifactMeta:
        src_rel = validate_rel_path(action["path"])
        dst_rel = validate_rel_path(action["destination"])
        self._check_extension_preserved(src_rel, dst_rel, allow_extension_change=self.__allow_extension_change)
        src_key, dst_key = src_rel.casefold(), dst_rel.casefold()
        if src_key not in self.__files:
            raise ValueError(f"존재하지 않는 원본 파일: {src_rel}")
        if dst_key in self.__files:
            raise ValueError(f"목적지 파일이 이미 존재합니다: {dst_rel}")

        actual_src = self.__files[src_key].path
        meta = self.__adapter.copy_file(actual_src, dst_rel)
        self.__files[dst_key] = self.__files[src_key].copied_to(dst_rel)
        return meta

    def task_move(self, action: dict[str, Any]) -> ArtifactMeta:
        src_rel = validate_rel_path(action["path"])
        dst_rel = validate_rel_path(action["destination"])
        self._check_extension_preserved(src_rel, dst_rel, allow_extension_change=self.__allow_extension_change)
        src_key, dst_key = src_rel.casefold(), dst_rel.casefold()
        if src_key not in self.__files:
            raise ValueError(f"존재하지 않는 원본 파일: {src_rel}")
        if dst_key in self.__files:
            raise ValueError(f"목적지 파일이 이미 존재합니다: {dst_rel}")

        actual_src = self.__files[src_key].path
        meta = self.__adapter.move_file(actual_src, dst_rel)
        lab_file = self.__files.pop(src_key)
        lab_file.moved_to(dst_rel)
        self.__files[dst_key] = lab_file
        return meta

    def task_rename(self, action: dict[str, Any]) -> ArtifactMeta:
        src_rel = validate_rel_path(action["path"])
        dst_rel = validate_rel_path(action["destination"])
        self._check_extension_preserved(src_rel, dst_rel, allow_extension_change=self.__allow_extension_change)
        if src_rel.casefold().rpartition("/")[0] != dst_rel.casefold().rpartition("/")[0]:
            raise ValueError("rename은 같은 부모 폴더 내에서만 허용됩니다.")

        src_key, dst_key = src_rel.casefold(), dst_rel.casefold()
        if src_key not in self.__files:
            raise ValueError(f"존재하지 않는 원본 파일: {src_rel}")
        if dst_key in self.__files:
            raise ValueError(f"목적지 파일이 이미 존재합니다: {dst_rel}")

        actual_src = self.__files[src_key].path
        meta = self.__adapter.rename_file(actual_src, dst_rel)
        lab_file = self.__files.pop(src_key)
        lab_file.moved_to(dst_rel)
        self.__files[dst_key] = lab_file
        return meta

    def task_recycle(self, action: dict[str, Any]) -> ArtifactMeta:
        rel_path = validate_rel_path(action["path"])
        key = rel_path.casefold()
        if key not in self.__files:
            raise ValueError(f"휴지통으로 이동할 파일이 없습니다: {rel_path}")

        actual_src = self.__files[key].path
        meta = self.__adapter.recycle_file(actual_src)
        lab_file = self.__files.pop(key)
        lab_file.mark_recycled()
        return meta

    _HANDLERS: ClassVar[dict[ActionType, Callable[[Self, dict[str, Any]], ArtifactMeta]]] = {
        ActionType.CREATE: task_create,
        ActionType.COPY: task_copy,
        ActionType.MOVE: task_move,
        ActionType.RENAME: task_rename,
        ActionType.RECYCLE: task_recycle,
    }

    @staticmethod
    def _target_fields(
        act_type: ActionType,
        action: dict[str, Any],
    ) -> tuple[str, str, str | None]:
        """
        명세서 5쪽 기준에 따라 작업별 결과 파일명·경로·목적지 필드를 추출합니다.

        Note:
            `copy`/`move`/`rename`은 목적지(`destination`) 기준, `create`/`recycle`은 원본(`path`) 기준입니다.
        """
        if act_type in (ActionType.COPY, ActionType.MOVE, ActionType.RENAME):
            dst = str(action["destination"])
            return dst.rsplit("/", 1)[-1], dst, dst
        src = str(action["path"])
        return src.rsplit("/", 1)[-1], src, None

    def execute_action(self, action: dict[str, Any]) -> ActionResult:
        """
        단일 파일 작업(`create`/`copy`/`move`/`rename`/`recycle`)을 실행하고 증거 메타를 수집합니다.

        Args:
            action: `id`, `action`, `path` 및 작업별 필수 키를 갖는 작업 `dict`.

        Returns:
            실제 게스트 파일시스템·휴지통에서 확인한 타임스탬프와 증거 참조를 담은 `ActionResult`.

        Raises:
            ValueError: 경로·확장자·상태 전이 검증에 실패한 경우.
            ForensicError: 게스트 명령 실패 또는 아티팩트 파싱 오류가 발생한 경우.
        """
        act_type = coerce_enum(action["action"], ActionType, "action")
        filename, rel_path, destination = self._target_fields(act_type, action)
        ts, ev_type, ev_ref = self._HANDLERS[act_type](self, action)

        return ActionResult(
            action_id=action["id"],
            action=act_type,
            filename=filename,
            path=rel_path,
            destination=destination,
            timestamp=ts,
            status=Status.SUCCESS,
            evidence_type=ev_type,
            evidence_reference=ev_ref,
        )

    def execute_actions(
        self,
        actions: list[dict[str, Any]],
    ) -> tuple[list[ActionResult], str | None]:
        """
        검증된 작업 목록을 순서대로 실행하고 실패 시 즉시 중단(fail-fast)합니다.

        Args:
            actions: `validate_scenario()`를 통과한 작업 `dict`의 `list`.

        Returns:
            `(실행된 ActionResult의 list, 오류 메시지 또는 None)` `tuple`.

        Note:
            중간 작업이 실패하면 해당 작업까지 `status=FAILED`로 기록한 뒤 남은 작업은 실행하지 않습니다.
            호출 전 `validate_scenario()`로 사전 검증을 완료하는 것을 권장합니다.
        """
        results: list[ActionResult] = []
        for idx, action in enumerate(actions):
            if idx > 0 and self.__action_delay_sec > 0:
                time.sleep(self.__action_delay_sec)

            act_type = coerce_enum(action["action"], ActionType, "action")
            filename, rel_path, destination = self._target_fields(act_type, action)
            try:
                results.append(self.execute_action(action))
            except Exception as exc:
                results.append(
                    ActionResult(
                        action_id=action["id"],
                        action=act_type,
                        filename=filename,
                        path=rel_path,
                        destination=destination,
                        timestamp=None,
                        status=Status.FAILED,
                        evidence_type=None,
                        evidence_reference=None,
                    )
                )
                return results, f"작업 {action['id']}({act_type.value}) 실행 실패: {exc}"

        return results, None


__all__ = [
    "RESERVED_NAMES",
    "validate_rel_path",
    "FileOperator",
]
