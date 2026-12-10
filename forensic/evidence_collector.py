import hashlib
import re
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
ILLEGAL_CASE_ID_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class EvidenceCollector:
    """
    실습용 보조 디스크를 RAW 이미지로 추출하고 64자리 SHA-256 해시를 산출합니다.

    Note:
        RAW 변환(`VBoxManage clonemedium --format RAW`)은 클론 VM 전원이 완전히 꺼진 뒤 수행해야 합니다.
    """

    __slots__ = ("__config", "__vbox")

    _case_disks: ClassVar[dict[str, Path]] = {}

    __config: VMConfig
    __vbox: VBox

    def __init__(
        self,
        config: VMConfig | None = None,
        vbox: VBox | None = None,
    ) -> None:
        """
        증거 수집기를 초기화합니다.

        Args:
            config: 출력 경로 및 VBoxManage 설정(선택). 생략 시 `.env`에서 로드함.
            vbox: 주입할 `VBox` 제어 객체(선택). 생략 시 `config.vboxmanage_path`로 생성함.
        """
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
        """
        파일을 1MB 청크 단위로 읽어 64자리 소문자 SHA-256 16진수 해시를 계산합니다.

        Args:
            path: 해시를 계산할 파일 경로.

        Returns:
            64자리 소문자 SHA-256 해시 문자열.

        Raises:
            FileNotFoundError: 지정한 파일이 존재하지 않는 경우.
            TypeError: `path`가 `str` 또는 `Path`가 아닌 경우.
        """
        target = require_path(path, "path").resolve()
        if not target.is_file():
            raise FileNotFoundError(f"해시를 계산할 파일이 없습니다: {target}")
        digest = hashlib.sha256()
        with target.open("rb") as f:
            for chunk in iter(lambda: f.read(HASH_CHUNK_SIZE), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def _resolve_output_dir(self) -> Path:
        raw_out = Path(self.__config.output_dir).expanduser()
        return raw_out.resolve() if raw_out.is_absolute() else (PROJECT_ROOT / raw_out).resolve()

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
        """
        지정 사건의 실습용 보조 디스크를 `outputs/<case_id>/evidence.raw`로 추출하고 SHA-256을 계산합니다.

        Args:
            case_id: 사건 식별자(경로 구분자 및 Windows 금지문자 불가).
            disk_path: 추출할 가상 디스크 경로(선택). 생략 시 등록된 `_case_disks` 또는 클론 VM에서 탐색함.

        Returns:
            프로젝트 루트 기준 상대 `evidence_path`와 64자리 `sha256`을 담은 `EvidenceResult`.

        Raises:
            ValueError: `case_id` 형식이 안전하지 않거나 비어 있는 경우.
            ArtifactError: 실습용 보조 디스크를 찾지 못했거나 유효한 RAW 이미지·해시 확보에 실패한 경우.
            VBoxCommandError: `VBoxManage clonemedium` 실행에 실패한 경우.

        Note:
            추출된 RAW 파일은 `closemedium`으로 VirtualBox 미디어 레지스트리에서 즉시 등록 해제합니다.
        """
        cid = require_non_empty_str(case_id, "case_id")
        if ".." in cid or ILLEGAL_CASE_ID_RE.search(cid):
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


def collect_evidence(
    case_id: str,
    *,
    config: VMConfig | None = None,
    vbox: VBox | None = None,
) -> JSONDict:
    """
    명세서 6쪽 계약에 따라 RAW 증거 이미지를 추출하고 SHA-256 해시를 반환합니다.

    Args:
        case_id: 추출할 사건 ID.
        config: 선택 `VMConfig`(생략 시 `.env` 기본 설정을 사용함).
        vbox: 선택 `VBox` 인스턴스(생략 시 `config` 기준으로 자동 생성함).

    Returns:
        `evidence_path`, `sha256` 키를 갖는 `dict`.

    Raises:
        ValueError: `case_id`가 유효하지 않은 경우.
        ArtifactError: 디스크 탐색 또는 RAW 이미지·해시 생성에 실패한 경우.

    Note:
        단독 호출 시 1인자 `collect_evidence(case_id)` 계약을 그대로 유지합니다.
    """
    return EvidenceCollector(config=config, vbox=vbox).collect(case_id).to_dict()


__all__ = [
    "EvidenceCollector",
    "collect_evidence",
]
