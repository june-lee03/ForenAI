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
DRIVE_LETTER_RE = re.compile(r"^[A-Za-z]:")


def validate_rel_path(path: Any) -> str:
    """명세서 4쪽 VM 실행 안전성 기준에 따라 실습 루트 상대 경로를 2중 검증한다."""
    if type(path) is not str or not path.strip():
        raise ValueError("파일 경로가 비어 있거나 문자열이 아닙니다.")

    if path.startswith(("/", "\\")):
        raise ValueError(f"절대 경로 및 UNC 경로 사용 금지: {path}")

    if "\\" in path:
        raise ValueError(f"경로 구분자는 /만 허용됩니다: {path}")

    if DRIVE_LETTER_RE.match(path) or ":" in path:
        raise ValueError(f"드라이브 문자 및 ADS(:) 사용 금지: {path}")

    if ILLEGAL_PATH_RE.search(path):
        raise ValueError(f"허용되지 않는 경로 문자가 포함되어 있습니다: {path}")

    parts = path.split("/")
    for part in parts:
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


def _check_extension_preserved(src_rel: str, dst_rel: str, *, allow_extension_change: bool) -> None:
    if allow_extension_change:
        return
    src_ext = Path(src_rel).suffix.lower()
    dst_ext = Path(dst_rel).suffix.lower()
    if src_ext != dst_ext:
        raise ValueError(
            f"확장자 변경은 허용되지 않습니다: {src_rel} ({src_ext}) -> {dst_rel} ({dst_ext})"
        )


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


def _register_parents(norm_path: str, directories: set[str]) -> None:
    parts = norm_path.split("/")
    for idx in range(1, len(parts)):
        directories.add("/".join(parts[:idx]))


class FileOperator:
    """실습 파일 엔티티(LabFile) 상태를 추적하며 VM 내 5종 파일 작업을 안전 실행한다."""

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
        if not isinstance(adapter, OSAdapter):
            raise TypeError(f"adapter는 OSAdapter여야 합니다. (입력: {type(adapter).__name__})")
        if type(action_delay_sec) not in (int, float) or action_delay_sec < 0:
            raise ValueError(f"action_delay_sec는 0 이상이어야 합니다. (입력: {action_delay_sec!r})")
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
    def validate_scenario(
        scenario: Any,
        *,
        allow_extension_change: bool = False,
    ) -> list[dict[str, Any]]:
        """A 담당 검증과 독립적으로 B 담당 VM 실행 전 시나리오와 작업 목록을 재검증한다."""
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
                _check_destination_conflict(norm_path, existing_files, directories)
                _register_parents(norm_path, directories)
                existing_files.add(norm_path)

            elif act_type in (ActionType.COPY, ActionType.MOVE, ActionType.RENAME):
                if norm_path not in existing_files:
                    raise ValueError(f"존재하지 않는 원본 파일: {rel_path}")
                if "destination" not in item:
                    raise ValueError(f"작업 {action_id}: destination 누락")

                dst_path = validate_rel_path(item["destination"])
                _check_extension_preserved(
                    rel_path,
                    dst_path,
                    allow_extension_change=allow_extension_change,
                )
                norm_dst = dst_path.casefold()
                if norm_path == norm_dst:
                    raise ValueError("원본과 목적지 경로가 동일합니다.")

                _check_destination_conflict(norm_dst, existing_files, directories)

                if act_type == ActionType.RENAME:
                    if norm_path.rpartition("/")[0] != norm_dst.rpartition("/")[0]:
                        raise ValueError("rename은 같은 부모 폴더 내에서만 허용됩니다.")

                _register_parents(norm_dst, directories)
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
        _check_extension_preserved(src_rel, dst_rel, allow_extension_change=self.__allow_extension_change)
        src_key, dst_key = src_rel.casefold(), dst_rel.casefold()
        if src_key not in self.__files:
            raise ValueError(f"존재하지 않는 원본 파일: {src_rel}")
        if dst_key in self.__files:
            raise ValueError(f"목적지 파일이 이미 존재합니다: {dst_rel}")

        meta = self.__adapter.copy_file(src_rel, dst_rel)
        self.__files[dst_key] = self.__files[src_key].copied_to(dst_rel)
        return meta

    def task_move(self, action: dict[str, Any]) -> ArtifactMeta:
        src_rel = validate_rel_path(action["path"])
        dst_rel = validate_rel_path(action["destination"])
        _check_extension_preserved(src_rel, dst_rel, allow_extension_change=self.__allow_extension_change)
        src_key, dst_key = src_rel.casefold(), dst_rel.casefold()
        if src_key not in self.__files:
            raise ValueError(f"존재하지 않는 원본 파일: {src_rel}")
        if dst_key in self.__files:
            raise ValueError(f"목적지 파일이 이미 존재합니다: {dst_rel}")

        meta = self.__adapter.move_file(src_rel, dst_rel)
        lab_file = self.__files.pop(src_key)
        lab_file.moved_to(dst_rel)
        self.__files[dst_key] = lab_file
        return meta

    def task_rename(self, action: dict[str, Any]) -> ArtifactMeta:
        src_rel = validate_rel_path(action["path"])
        dst_rel = validate_rel_path(action["destination"])
        _check_extension_preserved(src_rel, dst_rel, allow_extension_change=self.__allow_extension_change)
        if src_rel.casefold().rpartition("/")[0] != dst_rel.casefold().rpartition("/")[0]:
            raise ValueError("rename은 같은 부모 폴더 내에서만 허용됩니다.")

        src_key, dst_key = src_rel.casefold(), dst_rel.casefold()
        if src_key not in self.__files:
            raise ValueError(f"존재하지 않는 원본 파일: {src_rel}")
        if dst_key in self.__files:
            raise ValueError(f"목적지 파일이 이미 존재합니다: {dst_rel}")

        meta = self.__adapter.rename_file(src_rel, dst_rel)
        lab_file = self.__files.pop(src_key)
        lab_file.moved_to(dst_rel)
        self.__files[dst_key] = lab_file
        return meta

    def task_recycle(self, action: dict[str, Any]) -> ArtifactMeta:
        rel_path = validate_rel_path(action["path"])
        key = rel_path.casefold()
        if key not in self.__files:
            raise ValueError(f"휴지통으로 이동할 파일이 없습니다: {rel_path}")

        meta = self.__adapter.recycle_file(rel_path)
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
        """명세서 5쪽: copy/move/rename은 목적지 기준, create/recycle은 원본 기준."""
        if act_type in (ActionType.COPY, ActionType.MOVE, ActionType.RENAME):
            dst = str(action["destination"])
            return dst.rsplit("/", 1)[-1], dst, dst
        src = str(action["path"])
        return src.rsplit("/", 1)[-1], src, None

    def execute_action(self, action: dict[str, Any]) -> ActionResult:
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
        """actions를 순서대로 실행한다. 실패 시 해당 작업까지 기록하고 즉시 중단(fail-fast)."""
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
