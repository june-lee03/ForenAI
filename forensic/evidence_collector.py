import hashlib
from pathlib import Path
from typing import ClassVar

from forensic.classes import (
    PROJECT_ROOT,
    ArtifactError,
    EvidenceResult,
    JSONDict,
    StrPath,
    VBox,
    VMConfig,
    require_non_empty_str,
    require_path,
)


HASH_CHUNK_SIZE = 1024 * 1024


class EvidenceCollector:
    """실습용 보조 디스크를 RAW 이미지로 추출하고 SHA-256 해시를 산출한다."""

    __slots__ = ("__config", "__vbox")

    _case_disks: ClassVar[dict[str, Path]] = {}

    __config: VMConfig
    __vbox: VBox

    def __init__(
        self,
        config: VMConfig | None = None,
        vbox: VBox | None = None,
    ) -> None:
        self.__config = config or VMConfig.from_env()
        self.__vbox = vbox or VBox(self.__config.vboxmanage_path)

    @classmethod
    def register_case_disk(cls, case_id: str, disk_path: StrPath) -> None:
        key = require_non_empty_str(case_id, "case_id")
        cls._case_disks[key] = require_path(disk_path, "disk_path").resolve()

    @classmethod
    def unregister_case_disk(cls, case_id: str) -> None:
        cls._case_disks.pop(case_id, None)

    @staticmethod
    def sha256_file(path: StrPath) -> str:
        target = require_path(path, "path").resolve()
        if not target.is_file():
            raise FileNotFoundError(f"해시를 계산할 파일이 없습니다: {target}")
        digest = hashlib.sha256()
        with target.open("rb") as f:
            for chunk in iter(lambda: f.read(HASH_CHUNK_SIZE), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def _resolve_output_dir(self) -> Path:
        raw_out = Path(self.__config.output_dir)
        if raw_out.is_absolute():
            return raw_out
        return (PROJECT_ROOT / raw_out).resolve()

    @staticmethod
    def _to_project_relative(path: Path) -> str:
        resolved = path.resolve()
        try:
            return resolved.relative_to(PROJECT_ROOT.resolve()).as_posix()
        except ValueError:
            return resolved.as_posix()

    def _resolve_source_disk(self, case_id: str, disk_path: StrPath | None) -> Path:
        if disk_path is not None:
            return require_path(disk_path, "disk_path").resolve()
        if case_id in self._case_disks:
            return self._case_disks[case_id]

        # 레지스트리에 없으면 case_id 이름의 클론 VM에서 실습 디스크 탐색
        machine = self.__vbox.find_machine(case_id)
        found = machine.find_lab_disk()
        if found is None:
            raise ArtifactError(f"사건 '{case_id}'의 실습용 보조 디스크를 찾을 수 없습니다.")
        return found.resolve()

    def collect(
        self,
        case_id: str,
        disk_path: StrPath | None = None,
    ) -> EvidenceResult:
        cid = require_non_empty_str(case_id, "case_id")
        if "/" in cid or "\\" in cid or ".." in cid:
            raise ValueError(f"잘못된 case_id 형식입니다: {cid!r}")

        src_disk = self._resolve_source_disk(cid, disk_path)
        case_dir = self._resolve_output_dir() / cid
        case_dir.mkdir(parents=True, exist_ok=True)
        raw_path = case_dir / "evidence.raw"

        self.__vbox.clone_medium_raw(src_disk, raw_path)

        if not raw_path.is_file() or raw_path.stat().st_size == 0:
            raise ArtifactError(f"유효한 RAW 증거 이미지를 확보하지 못했습니다: {raw_path}")

        sha256 = self.sha256_file(raw_path)
        if len(sha256) != 64:
            raise ArtifactError(f"SHA-256 해시 길이가 올바르지 않습니다: {sha256}")

        return EvidenceResult(
            evidence_path=self._to_project_relative(raw_path),
            sha256=sha256,
        )


def collect_evidence(case_id: str) -> JSONDict:
    """명세서 6쪽 계약: RAW 증거 이미지 추출 및 SHA-256 반환."""
    return EvidenceCollector().collect(case_id).to_dict()


__all__ = [
    "EvidenceCollector",
    "collect_evidence",
]
