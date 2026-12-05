from datetime import datetime, timezone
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
    """베이스 VM 자동 구축(기존 VM 복제 / OVA 임포트) 및 사건 실행 오케스트레이터."""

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
        self.__config = config or VMConfig.from_env()
        self.__vbox = vbox or VBox(self.__config.vboxmanage_path)
        self.__profiles = profile_store or VMProfileStore(self.__config.profiles_file)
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
        """저장된 베이스 VM 프로파일 목록 반환 (비밀번호 제외)."""
        return [profile.to_dict(include_password=False) for profile in self.__profiles.load_all()]

    @staticmethod
    def generate_case_id() -> str:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        return f"case_{stamp}_{uuid4().hex[:4]}"

    def list_available_vms(self) -> list[JSONDict]:
        """UI 머신 선택 목록용 VM 정보 조회 (VM당 showvminfo 1회 호출)."""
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
        """베이스 VM 공통 초기화: ISO 제거 -> 64MB 디스크 부착/포맷 -> clean-base 스냅샷 -> 프로파일 저장."""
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
            adapter.shutdown_guest(admin_username=admin_username, admin_password=admin_password)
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
        """원본 VM 선택 -> 복제(cp) 또는 이동/이름변경(mv) -> 내부 패키지·디스크 자동 세팅 -> 프로파일 저장."""
        resolved_mode = coerce_enum(mode, BaseSetupMode, "mode")
        src_name = require_non_empty_str(source_vm, "source_vm")
        src = self.__vbox.find_machine(src_name)
        target_name = require_non_empty_str(base_name or self.__config.vm_name, "base_name")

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
        """OVA 파일을 임포트한 뒤 베이스 VM으로 자동 초기화하고 프로파일을 저장한다."""
        target_name = require_non_empty_str(base_name or self.__config.vm_name, "base_name")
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
        """완성된 베이스 VM을 배포 가능한 단일 .ova 파일로 내보낸다."""
        target_name = require_non_empty_str(base_vm or self.__config.vm_name, "base_vm")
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
        """기존 VM을 복제 없이 그대로 베이스 VM(clean-base)으로 초기화한다 (mv 모드 단축)."""
        name = require_non_empty_str(vm_name or self.__config.vm_name, "vm_name")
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
        """시나리오 재검증 -> 프로파일/설정 해석 -> Linked Clone -> 파일 작업 -> 종료 -> 증거 수집 -> 클론 삭제."""
        cid = require_non_empty_str(case_id, "case_id") if case_id else self.generate_case_id()
        target_base_name = require_non_empty_str(base_vm, "base_vm") if base_vm else self.__config.vm_name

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
            adapter.shutdown_guest()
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
            evidence = collect_evidence(cid)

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
    """명세서 5~6쪽 계약: 시나리오 실행 및 증거 수집 결과 dict 반환."""
    return VMController().run_scenario(scenario).to_dict()


__all__ = [
    "VMController",
    "execute_scenario",
]
