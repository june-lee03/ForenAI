from datetime import datetime, timezone
import math
from typing import Any
from uuid import uuid4

from forensic.classes import (
    BaseSetupMode,
    ExecutionResult,
    ForensicError,
    JSONDict,
    Machine,
    OSAdapter,
    OSFamily,
    Status,
    StrEnumInput,
    StrPath,
    VBox,
    VMConfig,
    VMProfile,
    VMProfileStore,
    coerce_enum,
    require_non_empty_str,
)
from forensic.evidence_collector import EvidenceCollector, collect_evidence
from forensic.file_operations import FileOperator


class VMController:
    """
    베이스 VM 자동 구축(기존 VM 복제·승격 / OVA 임포트) 및 사건 실행 오케스트레이터입니다.

    Note:
        사건 실행(`run_scenario`)은 항상 `clean-base` 스냅샷 기반 Linked Clone에서 수행되며,
        성공·실패 여부와 무관하게 `finally` 블록에서 임시 클론 VM을 자동 삭제합니다.
    """

    __slots__ = ("__config", "__vbox", "__profiles", "__action_delay_sec")

    __config: VMConfig
    __vbox: VBox
    __profiles: VMProfileStore
    __action_delay_sec: float

    def __init__(
        self,
        config: VMConfig | None = None,
        vbox: VBox | None = None,
        profile_store: VMProfileStore | None = None,
        action_delay_sec: float = 1.0,
    ) -> None:
        """
        VM 컨트롤러를 초기화합니다.

        Args:
            config: VM·경로 설정(선택). 생략 시 `.env`에서 자동 로드함.
            vbox: `VBox` 제어 객체(선택). 생략 시 `config.vboxmanage_path`로 생성함.
            profile_store: 베이스 VM 프로파일 저장소(선택). 생략 시 `config.profiles_file`을 사용함.
            action_delay_sec: 시나리오 작업 간 대기 시간(초)(0 이상의 유한 실수).

        Raises:
            ValueError: `action_delay_sec`가 음수, `bool`, `NaN` 또는 `Inf`인 경우.
        """
        self.__config = config or VMConfig.from_env()
        self.__vbox = vbox or VBox(self.__config.vboxmanage_path)
        self.__profiles = profile_store or VMProfileStore(self.__config.profiles_file)
        if type(action_delay_sec) not in (int, float) or not math.isfinite(action_delay_sec) or action_delay_sec < 0:
            raise ValueError(f"action_delay_sec는 0 이상의 유한한 숫자여야 합니다. (입력: {action_delay_sec!r})")
        self.__action_delay_sec = float(action_delay_sec)

    @property
    def config(self) -> VMConfig:
        return self.__config

    @property
    def vbox(self) -> VBox:
        return self.__vbox

    @property
    def profiles(self) -> VMProfileStore:
        return self.__profiles

    def list_base_profiles(self) -> list[JSONDict]:
        """
        저장된 베이스 VM 프로파일 목록을 비밀번호 없이 반환합니다.

        Returns:
            `password` 키가 제외된 베이스 VM 프로파일 `dict`의 `list`.
        """
        return [profile.to_dict(include_password=False) for profile in self.__profiles.load_all()]

    @staticmethod
    def generate_case_id() -> str:
        """
        UTC 시각과 랜덤 4자리 16진수를 조합한 고유 `case_id`를 생성합니다.

        Returns:
            `case_YYYYMMDD_HHMMSS_xxxx` 형식의 안전한 사건 식별자 문자열.
        """
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        return f"case_{stamp}_{uuid4().hex[:4]}"

    def list_available_vms(self) -> list[JSONDict]:
        """
        호스트 VirtualBox에 등록된 모든 VM의 이름·UUID·OS 유형·전원 상태를 조회합니다.

        Returns:
            각 VM의 `name`, `uuid`, `os_type`, `state` 키를 갖는 `dict`의 `list`.

        Raises:
            VBoxCommandError: `VBoxManage` 조회에 실패한 경우.
        """
        items: list[JSONDict] = []
        for machine in self.__vbox.list_machines():
            info = machine.info()
            items.append({
                "name": machine.name,
                "uuid": machine.uuid,
                "os_type": info.get("ostype", "unknown"),
                "state": info.get("VMState", "unknown").lower(),
            })
        return items

    def _initialize_base_machine(
        self,
        machine: Machine,
        os_family: StrEnumInput[OSFamily] | None = None,
        username: str | None = None,
        password: str | None = None,
        admin_username: str | None = None,
        admin_password: str | None = None,
        source_vm: str | None = None,
        mode: BaseSetupMode | None = None,
    ) -> JSONDict:
        """
        베이스 VM 공통 초기화(ISO 제거 -> 64MB 디스크 부착·포맷 -> clean-base 스냅샷 -> 프로파일 저장)를 수행합니다.
        """
        if machine.state != "poweroff":
            machine.shutdown_gracefully()

        machine.eject_dvds()
        machine.disable_shared_folders()

        lab_disk = machine.find_lab_disk()
        if lab_disk is None:
            ctrl, port, dev = machine.find_free_hdd_slot()
            disk_file = machine.vm_dir / "evidence-base.vdi"
            lab_disk = self.__vbox.create_medium(disk_file, size_mb=self.__config.lab_disk_mb)
            machine.attach_disk(ctrl, port, dev, lab_disk, mark_as_lab=True)

        lab_user = username if username is not None else self.__config.username
        lab_pass = password if password is not None else self.__config.password
        resolved_os = os_family if os_family is not None else self.__config.os_family
        adapter = OSAdapter.for_machine(
            machine=machine,
            username=lab_user,
            password=lab_pass,
            os_family=resolved_os,
        )

        machine.start(headless=self.__config.headless)
        try:
            wait_user = admin_username if admin_username is not None else (
                "root" if adapter.os_family == OSFamily.LINUX else lab_user
            )
            wait_pass = admin_password if admin_password is not None else lab_pass
            adapter.wait_ready(username=wait_user, password=wait_pass)
            adapter.init_lab_disk(admin_username=admin_username, admin_password=admin_password)
        finally:
            try:
                adapter.shutdown_guest(admin_username=admin_username, admin_password=admin_password)
            finally:
                machine.shutdown_gracefully()

        if not machine.has_snapshot(self.__config.snapshot):
            machine.take_snapshot(self.__config.snapshot, description="ForenAI clean base")

        profile = VMProfile(
            vm_name=machine.name,
            username=lab_user,
            password=lab_pass,
            snapshot=self.__config.snapshot,
            os_family=adapter.os_family,
            source_vm=source_vm,
            mode=mode,
            lab_disk=lab_disk.as_posix(),
        )
        self.__profiles.upsert(profile)

        return {
            "status": "ready",
            "vm_name": machine.name,
            "uuid": machine.uuid,
            "os_family": adapter.os_family.value,
            "snapshot": self.__config.snapshot,
            "lab_disk": lab_disk.as_posix(),
            "profile_file": self.__profiles.path.as_posix(),
        }

    def setup_base_from_existing(
        self,
        source_vm: str,
        base_name: str | None = None,
        mode: StrEnumInput[BaseSetupMode] = BaseSetupMode.COPY,
        os_family: StrEnumInput[OSFamily] | None = None,
        username: str | None = None,
        password: str | None = None,
        admin_username: str | None = None,
        admin_password: str | None = None,
    ) -> JSONDict:
        """
        기존 VirtualBox VM을 복제(`copy`) 또는 이름변경 승격(`move`)하여 베이스 VM(`clean-base`)을 구축합니다.

        Args:
            source_vm: 호스트 VirtualBox에 등록된 원본 VM 이름 또는 UUID.
            base_name: 생성할 베이스 VM 이름(선택). 생략 시 `config.vm_name`을 사용함.
            mode: `BaseSetupMode.COPY`(원본 보존) 또는 `BaseSetupMode.MOVE`(추가 용량 0).
            os_family: 강제 지정할 OS 계열(선택). 생략 시 `VBoxManage list ostypes`로 자동 판별함.
            username: 게스트 실습 계정 이름(선택). 생략 시 `config.username`을 사용함.
            password: 게스트 실습 계정 비밀번호(선택). 생략 시 `config.password`를 사용함.
            admin_username: 디스크 포맷·계정 생성에 사용할 관리자 계정(선택, Linux 기본 `root`).
            admin_password: 관리자 계정 비밀번호(선택). 생략 시 `password`를 사용함.

        Returns:
            `status`, `vm_name`, `uuid`, `os_family`, `snapshot`, `lab_disk`, `profile_file` 키를 갖는 `dict`.

        Raises:
            VMNotFoundError: `source_vm`을 찾을 수 없는 경우.
            ForensicError: OS 판별 실패, Guest Additions 대기 초과 또는 디스크 초기화에 실패한 경우.

        Note:
            게스트 OS에 VirtualBox Guest Additions가 사전에 설치되어 있어야 합니다.
        """
        resolved_mode = coerce_enum(mode, BaseSetupMode, "mode")
        src_name = require_non_empty_str(source_vm, "source_vm")
        src = self.__vbox.find_machine(src_name)
        target_name = require_non_empty_str(base_name if base_name is not None else self.__config.vm_name, "base_name")

        if resolved_mode == BaseSetupMode.COPY:
            base_machine = src.clone(new_name=target_name, linked=False)
        else:
            src.rename(target_name)
            base_machine = src

        return self._initialize_base_machine(
            base_machine,
            os_family=os_family,
            username=username,
            password=password,
            admin_username=admin_username,
            admin_password=admin_password,
            source_vm=src_name,
            mode=resolved_mode,
        )

    def setup_base_from_ova(
        self,
        ova_path: StrPath,
        base_name: str | None = None,
        os_family: StrEnumInput[OSFamily] | None = None,
        username: str | None = None,
        password: str | None = None,
        admin_username: str | None = None,
        admin_password: str | None = None,
    ) -> JSONDict:
        """
        `.ova` 어플라이언스를 임포트한 뒤 베이스 VM(`clean-base`)으로 자동 초기화하고 프로파일을 저장합니다.

        Args:
            ova_path: 임포트할 `.ova` 파일 경로(`.ova` 외 확장자는 거부함).
            base_name: 임포트 후 등록할 베이스 VM 이름(선택). 생략 시 `config.vm_name`을 사용함.
            os_family: 강제 지정할 OS 계열(선택).
            username: 게스트 실습 계정 이름(선택).
            password: 게스트 실습 계정 비밀번호(선택).
            admin_username: 관리자 계정 이름(선택).
            admin_password: 관리자 계정 비밀번호(선택).

        Returns:
            `status`, `vm_name`, `uuid`, `os_family`, `snapshot`, `lab_disk`, `profile_file` 키를 갖는 `dict`.

        Raises:
            ValueError: `.ova` 확장자가 아니거나 `base_name`이 비어 있는 경우.
            FileNotFoundError: `ova_path` 파일이 존재하지 않는 경우.
            ForensicError: 임포트 또는 베이스 초기화에 실패한 경우.
        """
        target_name = require_non_empty_str(base_name if base_name is not None else self.__config.vm_name, "base_name")
        imported = self.__vbox.import_ova(ova_path, vm_name=target_name)
        return self._initialize_base_machine(
            imported,
            os_family=os_family,
            username=username,
            password=password,
            admin_username=admin_username,
            admin_password=admin_password,
            source_vm=str(ova_path),
            mode=BaseSetupMode.COPY,
        )

    def export_base_to_ova(
        self,
        base_vm: str | None = None,
        ova_path: StrPath = "alpine-base.ova",
        overwrite: bool = False,
    ) -> JSONDict:
        """
        완성된 베이스 VM을 배포 가능한 단일 `.ova` 파일로 내보냅니다.

        Args:
            base_vm: 내보낼 베이스 VM 이름 또는 UUID(선택). 생략 시 `config.vm_name`을 사용함.
            ova_path: 생성할 `.ova` 파일 경로.
            overwrite: True면 기존 `.ova` 파일을 덮어씀.

        Returns:
            `status`("exported"), `vm_name`, `ova_path`, `size_bytes` 키를 갖는 `dict`.

        Raises:
            ValueError: `.ova` 확장자가 아니거나 대상 경로가 디렉토리인 경우.
            FileExistsError: `overwrite=False`인데 `ova_path`가 이미 존재하는 경우.
            VMNotFoundError: 지정한 베이스 VM이 존재하지 않는 경우.
        """
        target_name = require_non_empty_str(base_vm if base_vm is not None else self.__config.vm_name, "base_vm")
        machine = self.__vbox.find_machine(target_name)
        if machine.state != "poweroff":
            machine.shutdown_gracefully()

        exported = self.__vbox.export_ova(machine.uuid, ova_path, overwrite=overwrite)
        return {
            "status": "exported",
            "vm_name": machine.name,
            "ova_path": exported.as_posix(),
            "size_bytes": exported.stat().st_size,
        }

    def prepare_existing_vm(
        self,
        vm_name: str | None = None,
        os_family: StrEnumInput[OSFamily] | None = None,
        username: str | None = None,
        password: str | None = None,
        admin_username: str | None = None,
        admin_password: str | None = None,
    ) -> JSONDict:
        """
        기존 VM을 복제 없이 그대로 베이스 VM(`clean-base`)으로 초기화합니다(`move` 모드 단축).

        Args:
            vm_name: 초기화할 기존 VM 이름(선택). 생략 시 `config.vm_name`을 사용함.
            os_family: 강제 지정할 OS 계열(선택).
            username: 게스트 실습 계정 이름(선택).
            password: 게스트 실습 계정 비밀번호(선택).
            admin_username: 관리자 계정 이름(선택).
            admin_password: 관리자 계정 비밀번호(선택).

        Returns:
            `status`, `vm_name`, `uuid`, `os_family`, `snapshot`, `lab_disk`, `profile_file` 키를 갖는 `dict`.
        """
        name = require_non_empty_str(vm_name if vm_name is not None else self.__config.vm_name, "vm_name")
        return self.setup_base_from_existing(
            source_vm=name,
            base_name=name,
            mode=BaseSetupMode.MOVE,
            os_family=os_family,
            username=username,
            password=password,
            admin_username=admin_username,
            admin_password=admin_password,
        )

    def run_scenario(
        self,
        scenario: dict[str, Any],
        case_id: str | None = None,
        base_vm: str | None = None,
        os_family: StrEnumInput[OSFamily] | None = None,
        *,
        allow_extension_change: bool = False,
    ) -> ExecutionResult:
        """
        시나리오 재검증 -> Linked Clone -> 파일 작업 -> 게스트 종료 -> RAW 증거 수집 -> 클론 삭제를 일괄 수행합니다.

        Args:
            scenario: `actions` 키를 갖는 포렌식 시나리오 `dict`.
            case_id: 지정할 사건 ID(선택). 생략 시 자동 생성함.
            base_vm: 사용할 베이스 VM 이름(선택). 생략 시 `config.vm_name`을 사용함.
            os_family: 강제 지정할 OS 계열(선택). 생략 시 프로파일·설정·자동 판별 순으로 결정함.
            allow_extension_change: True면 copy/move/rename 시 확장자 변경(위장 트릭)을 허용함.

        Returns:
            실행 상태(`SUCCESS`/`FAILED`), 작업별 실제 증거 목록, `evidence_path`, `sha256`, `error`를 담은 `ExecutionResult`.

        Raises:
            ValueError: `case_id` 또는 `base_vm`이 빈 문자열로 명시 전달된 경우.

        Note:
            시나리오 검증 실패 및 VM 실행 오류는 예외 대신 `ExecutionResult(status=FAILED, error=...)`로 반환합니다.
            호출 전 대상 베이스 VM에 `clean-base`(또는 프로파일 지정) 스냅샷이 준비되어 있어야 합니다.
        """
        cid = require_non_empty_str(case_id, "case_id") if case_id is not None else self.generate_case_id()
        target_base_name = (
            require_non_empty_str(base_vm, "base_vm") if base_vm is not None else self.__config.vm_name
        )

        try:
            actions = FileOperator.validate_scenario(
                scenario,
                allow_extension_change=allow_extension_change,
            )
        except (ValueError, TypeError) as exc:
            return ExecutionResult(case_id=cid, status=Status.FAILED, error=str(exc))

        profile = self.__profiles.get(target_base_name)
        snapshot_name = profile.snapshot if profile else self.__config.snapshot
        guest_user = profile.username if profile else self.__config.username
        guest_pass = profile.password if profile else self.__config.password
        resolved_os = (
            os_family
            if os_family is not None
            else (profile.os_family if profile and profile.os_family is not None else self.__config.os_family)
        )

        cloned: Machine | None = None
        results = []

        try:
            base_machine = self.__vbox.find_machine(target_base_name)
            if not base_machine.has_snapshot(snapshot_name):
                raise ForensicError(
                    f"베이스 VM '{base_machine.name}'에 스냅샷 '{snapshot_name}'이 없습니다. "
                    "먼저 베이스 VM 초기화를 수행해주세요."
                )

            cloned = base_machine.clone(
                new_name=cid,
                snapshot=snapshot_name,
                linked=True,
            )
            cloned.disable_shared_folders()
            cloned.start(headless=self.__config.headless)

            adapter = OSAdapter.for_machine(
                machine=cloned,
                username=guest_user,
                password=guest_pass,
                os_family=resolved_os,
            )
            adapter.wait_ready()

            operator = FileOperator(
                adapter,
                action_delay_sec=self.__action_delay_sec,
                allow_extension_change=allow_extension_change,
            )
            results, action_error = operator.execute_actions(actions)

            # 디스크 버퍼 flush 및 파일시스템 일관성 확보 후 RAW 추출
            try:
                adapter.shutdown_guest()
            finally:
                cloned.shutdown_gracefully()

            if action_error is not None:
                return ExecutionResult(
                    case_id=cid,
                    status=Status.FAILED,
                    results=results,
                    error=action_error,
                )

            lab_disk = cloned.find_lab_disk()
            if lab_disk is None:
                raise ForensicError(f"클론 VM '{cid}'에서 실습용 보조 디스크를 찾을 수 없습니다.")

            EvidenceCollector.register_case_disk(cid, lab_disk)
            evidence = collect_evidence(cid, config=self.__config, vbox=self.__vbox)

            return ExecutionResult(
                case_id=cid,
                status=Status.SUCCESS,
                results=results,
                evidence_path=str(evidence["evidence_path"]),
                sha256=str(evidence["sha256"]),
                error=None,
            )

        except Exception as exc:
            return ExecutionResult(
                case_id=cid,
                status=Status.FAILED,
                results=results,
                evidence_path=None,
                sha256=None,
                error=str(exc),
            )
        finally:
            EvidenceCollector.unregister_case_disk(cid)
            if cloned is not None:
                try:
                    cloned.delete()
                except Exception:
                    pass


def execute_scenario(scenario: dict[str, Any]) -> JSONDict:
    """
    명세서 5~6쪽 계약에 따라 시나리오를 실제 VM에서 실행하고 증거 수집 결과 `dict`를 반환합니다.

    Args:
        scenario: `actions` 키를 갖는 검증된 시나리오 `dict`.

    Returns:
        `case_id`, `status`, `results`, `evidence_path`, `sha256`, `error` 키를 갖는 JSON 직렬화 가능 `dict`.

    Note:
        `.env`의 `VM_NAME`과 `.config/vm_profiles.json`에 등록된 베이스 VM을 기본으로 사용합니다.
    """
    return VMController().run_scenario(scenario).to_dict()


__all__ = [
    "VMController",
    "execute_scenario",
]
