import json
import sqlite3
import struct
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from forensic import (
    ActionType,
    BaseSetupMode,
    EvidenceType,
    ForensicError,
    OSAdapter,
    OSFamily,
    Status,
    SupportedExtension,
    VMConfig,
    VMController,
    VMProfile,
    VMProfileStore,
)
from forensic.classes import (
    ArtifactError,
    DiskFormat,
    LinuxAdapter,
    Machine,
    VBox,
    VBoxCommandError,
    WindowsAdapter,
    coerce_enum,
)
from forensic.evidence_collector import EvidenceCollector, collect_evidence
from forensic.file_builders import build_evidence_file
from forensic.file_operations import FileOperator, validate_rel_path


def sample_scenario() -> dict:
    return {
        "case_title": "삭제된 문서 추적 사건",
        "description": "업무 문서의 휴지통 이동 기록을 분석하는 사건",
        "objective": "삭제된 파일의 이름과 이동 시각 확인",
        "difficulty": "easy",
        "actions": [
            {"id": 1, "action": "create", "path": "docs/report.txt", "content": "업무 보고서"},
            {"id": 2, "action": "copy", "path": "docs/report.txt", "destination": "backup/report_copy.txt"},
            {"id": 3, "action": "rename", "path": "docs/report.txt", "destination": "docs/secret.txt"},
            {"id": 4, "action": "move", "path": "docs/secret.txt", "destination": "archive/secret.txt"},
            {"id": 5, "action": "recycle", "path": "archive/secret.txt"},
        ],
        "questions": [
            {"id": 1, "question": "휴지통으로 이동된 파일의 이름은?", "answer_type": "filename", "action_id": 5},
            {"id": 2, "question": "휴지통으로 이동된 시각은?", "answer_type": "timestamp", "action_id": 5},
        ],
    }


class DummyAdapter(OSAdapter):
    """실제 VM 없이 FileOperator 및 VMController 흐름을 검증하는 Mock 어댑터."""

    def __init__(self, fail_on_action: str | None = None) -> None:
        self._fail_on = fail_on_action
        self.calls: list[tuple[str, tuple]] = []

    @property
    def os_family(self) -> OSFamily:
        return OSFamily.LINUX

    @property
    def lab_root(self) -> str:
        return "/mnt/evidence/lab"

    def ping_command(self):
        return "/bin/sh", ["-c", "echo ready"]

    def init_lab_disk(self, admin_username=None, admin_password=None) -> None:
        self.calls.append(("init_lab_disk", ()))

    def shutdown_guest(self, admin_username=None, admin_password=None) -> None:
        self.calls.append(("shutdown_guest", ()))

    def wait_ready(self, timeout: int = 90, username=None, password=None) -> None:
        self.calls.append(("wait_ready", (timeout, username)))

    def create_file(self, rel_path: str, content: str):
        if self._fail_on == "create":
            raise RuntimeError("mock create error")
        self.calls.append(("create", (rel_path, content)))
        return "2026-11-28T03:00:01Z", EvidenceType.FILESYSTEM, f"lab/{rel_path}"

    def copy_file(self, src_rel: str, dst_rel: str):
        if self._fail_on == "copy":
            raise RuntimeError("mock copy error")
        self.calls.append(("copy", (src_rel, dst_rel)))
        return "2026-11-28T03:00:02Z", EvidenceType.FILESYSTEM, f"lab/{dst_rel}"

    def move_file(self, src_rel: str, dst_rel: str):
        if self._fail_on == "move":
            raise RuntimeError("mock move error")
        self.calls.append(("move", (src_rel, dst_rel)))
        return "2026-11-28T03:00:04Z", EvidenceType.FILESYSTEM, f"lab/{dst_rel}"

    def rename_file(self, src_rel: str, dst_rel: str):
        if self._fail_on == "rename":
            raise RuntimeError("mock rename error")
        self.calls.append(("rename", (src_rel, dst_rel)))
        return "2026-11-28T03:00:03Z", EvidenceType.FILESYSTEM, f"lab/{dst_rel}"

    def recycle_file(self, rel_path: str):
        if self._fail_on == "recycle":
            raise RuntimeError("mock recycle error")
        self.calls.append(("recycle", (rel_path,)))
        return "2026-11-28T03:00:05Z", EvidenceType.RECYCLE_BIN, ".Trash-1000/info/secret.txt.trashinfo"


class TestForensicValidation(unittest.TestCase):
    def test_coerce_enum(self) -> None:
        self.assertIs(coerce_enum(DiskFormat.VDI, DiskFormat, "fmt"), DiskFormat.VDI)
        self.assertIs(coerce_enum("VDI", DiskFormat, "fmt"), DiskFormat.VDI)
        with self.assertRaises(ValueError):
            coerce_enum("UNKNOWN", DiskFormat, "fmt")
        with self.assertRaises(TypeError):
            coerce_enum(OSFamily.LINUX, DiskFormat, "fmt")
        with self.assertRaises(TypeError):
            coerce_enum(123, DiskFormat, "fmt")  # type: ignore[arg-type]

    def test_os_family_detection_and_unsupported_rejection(self) -> None:
        ostypes_output = "\n".join([
            "ID / Description: Other_64 -- Other/Unknown (64-bit)",
            "Family:           Other (Other)",
            "Architecture:     x86 (64-bit)",
            "",
            "ID / Description: Windows11_64 -- Windows 11 (64-bit)",
            "Family:           Windows (Microsoft Windows)",
            "Architecture:     x86 (64-bit)",
            "",
            "ID / Description: Fedora_64 -- Fedora (64-bit)",
            "Family:           Linux / Fedora (Linux)",
            "Architecture:     x86 (64-bit)",
            "",
            "ID / Description: Solaris11_64 -- Oracle Solaris 11 (64-bit)",
            "Family:           Solaris (Solaris)",
            "Architecture:     x86 (64-bit)",
            "",
            "ID / Description: FreeBSD_64 -- FreeBSD (64-bit)",
            "Family:           BSD / FreeBSD (BSD)",
            "Architecture:     x86 (64-bit)",
        ])

        def make_machine(ostype_str: str) -> Machine:
            vbox = VBox(vboxmanage_path="VBoxManage")
            return Machine(vbox, name="vm", uuid="uuid-1")

        def run_for(ostype_str: str):
            def _fake_run(_self, *args, **_kw):
                out = ostypes_output if args[:2] == ("list", "ostypes") else f'ostype="{ostype_str}"\n'
                return MagicMock(stdout=out)
            return _fake_run

        with patch.object(VBox, "run", run_for("Windows 11 (64-bit)")):
            self.assertIsInstance(OSAdapter.for_machine(make_machine("Windows 11 (64-bit)"), "u", "p"), WindowsAdapter)
        with patch.object(VBox, "run", run_for("Fedora (64-bit)")):
            self.assertIsInstance(OSAdapter.for_machine(make_machine("Fedora (64-bit)"), "u", "p"), LinuxAdapter)

        # Solaris / FreeBSD / Other/Unknown은 자동 판별 시 안전하게 거부
        for unknown in ("Oracle Solaris 11 (64-bit)", "FreeBSD (64-bit)", "Other/Unknown (64-bit)"):
            with self.subTest(ostype=unknown), patch.object(VBox, "run", run_for(unknown)):
                with self.assertRaises(ForensicError):
                    OSAdapter.for_machine(make_machine(unknown), "u", "p")

        # Solaris나 Other로 잡힌 Alpine이어도 유저가 OSFamily.LINUX를 명시하면 통과
        with patch.object(VBox, "run", run_for("Oracle Solaris 11 (64-bit)")):
            adapter = OSAdapter.for_machine(
                make_machine("Oracle Solaris 11 (64-bit)"),
                "u",
                "p",
                os_family=OSFamily.LINUX,
            )
        self.assertIsInstance(adapter, LinuxAdapter)

    def test_reject_unsafe_paths(self) -> None:
        bad_paths = [
            "",
            "/etc/passwd.txt",
            "\\server\\share\\a.txt",
            "C:/Users/a.txt",
            "a.txt:ads.txt",
            "../escape.txt",
            "sub/../a.txt",
            "sub\\a.txt",
            "CON.txt",
            "dir/NUL.txt",
            "report.exe",
            "trailing..txt.",
        ]
        for bad in bad_paths:
            with self.subTest(path=bad):
                with self.assertRaises(ValueError):
                    validate_rel_path(bad)

    def test_validate_scenario_state_errors(self) -> None:
        # 생성 전 삭제
        with self.assertRaises(ValueError):
            FileOperator.validate_scenario({
                "actions": [{"id": 1, "action": "recycle", "path": "missing.txt"}]
            })
        # 대소문자 충돌 덮어쓰기
        with self.assertRaises(ValueError):
            FileOperator.validate_scenario({
                "actions": [
                    {"id": 1, "action": "create", "path": "Secret.txt", "content": "a"},
                    {"id": 2, "action": "create", "path": "secret.txt", "content": "b"},
                ]
            })
        # 다른 폴더로 rename 금지
        with self.assertRaises(ValueError):
            FileOperator.validate_scenario({
                "actions": [
                    {"id": 1, "action": "create", "path": "a/file.txt", "content": "x"},
                    {"id": 2, "action": "rename", "path": "a/file.txt", "destination": "b/file2.txt"},
                ]
            })


class TestFileOperatorAndArtifacts(unittest.TestCase):
    def test_execute_all_5_actions_contract(self) -> None:
        adapter = DummyAdapter()
        operator = FileOperator(adapter, action_delay_sec=0)
        actions = FileOperator.validate_scenario(sample_scenario())
        results, err = operator.execute_actions(actions)

        self.assertIsNone(err)
        self.assertEqual(len(results), 5)

        # copy/rename/move는 destination 기준, recycle은 path 기준
        self.assertEqual(results[1].filename, "report_copy.txt")
        self.assertEqual(results[1].path, "backup/report_copy.txt")
        self.assertEqual(results[1].destination, "backup/report_copy.txt")

        self.assertEqual(results[4].action, ActionType.RECYCLE)
        self.assertEqual(results[4].filename, "secret.txt")
        self.assertEqual(results[4].path, "archive/secret.txt")
        self.assertIsNone(results[4].destination)
        self.assertEqual(results[4].evidence_type, EvidenceType.RECYCLE_BIN)

        # 살아있는 LabFile은 backup/report_copy.txt 1개만 남아야 함
        self.assertEqual(list(operator.files.keys()), ["backup/report_copy.txt"])

    def test_fail_fast_stops_remaining_actions(self) -> None:
        adapter = DummyAdapter(fail_on_action="rename")
        operator = FileOperator(adapter, action_delay_sec=0)
        actions = FileOperator.validate_scenario(sample_scenario())
        results, err = operator.execute_actions(actions)

        self.assertIsNotNone(err)
        self.assertEqual(len(results), 3)
        self.assertEqual(results[0].status, Status.SUCCESS)
        self.assertEqual(results[1].status, Status.SUCCESS)
        self.assertEqual(results[2].status, Status.FAILED)
        self.assertIsNone(results[2].evidence_type)

    def test_artifact_parsers(self) -> None:
        orig, ts = LinuxAdapter.parse_trashinfo(
            "[Trash Info]\nPath=lab/secret.txt\nDeletionDate=2026-11-28T03:00:05\n"
        )
        self.assertEqual((orig, ts), ("lab/secret.txt", "2026-11-28T03:00:05Z"))

        epoch = int(datetime(2026, 11, 28, 3, 0, 5, tzinfo=timezone.utc).timestamp())
        filetime = epoch * 10_000_000 + 116_444_736_000_000_000
        raw_path = "D:\\lab\\secret.txt\x00".encode("utf-16-le")
        i_bytes = struct.pack("<QQQI", 2, 10, filetime, len(raw_path) // 2) + raw_path
        w_orig, w_ts = WindowsAdapter.parse_recycle_i_file(i_bytes)
        self.assertEqual((w_orig, w_ts), ("D:\\lab\\secret.txt", "2026-11-28T03:00:05Z"))


class TestCollectorAndController(unittest.TestCase):
    def test_evidence_collector_hash_and_path(self) -> None:
        with tempfile.TemporaryDirectory(prefix="forenai_test_out_") as tmp:
            cfg = VMConfig(output_dir=tmp)
            mock_vbox = MagicMock()

            def fake_clone(_src, dst_raw):
                Path(dst_raw).write_bytes(b"forensic-raw-image-bytes")
                return Path(dst_raw)

            mock_vbox.clone_medium_raw.side_effect = fake_clone
            collector = EvidenceCollector(config=cfg, vbox=mock_vbox)
            EvidenceCollector.register_case_disk("case_test_01", Path(tmp) / "disk.vdi")
            try:
                ev = collector.collect("case_test_01")
                self.assertEqual(len(ev.sha256), 64)
                self.assertTrue(ev.evidence_path.endswith("case_test_01/evidence.raw"))
            finally:
                EvidenceCollector.unregister_case_disk("case_test_01")

    def test_run_scenario_success_and_cleanup(self) -> None:
        cfg = VMConfig(vm_name="base-vm", snapshot="clean-base")
        mock_vbox = MagicMock()
        mock_base = MagicMock()
        mock_clone = MagicMock()

        mock_vbox.find_machine.return_value = mock_base
        mock_base.has_snapshot.return_value = True
        mock_base.clone.return_value = mock_clone
        mock_clone.find_lab_disk.return_value = Path("C:/tmp/clone_lab.vdi")

        dummy_adapter = DummyAdapter()
        controller = VMController(config=cfg, vbox=mock_vbox, action_delay_sec=0)

        with (
            patch("forensic.vm_controller.OSAdapter.for_machine", return_value=dummy_adapter),
            patch(
                "forensic.vm_controller.collect_evidence",
                return_value={
                    "evidence_path": "outputs/case001/evidence.raw",
                    "sha256": "a" * 64,
                },
            ) as mock_collect,
        ):
            result = controller.run_scenario(sample_scenario(), case_id="case001")

        payload = result.to_dict()
        json.dumps(payload)
        self.assertEqual(payload["status"], "success")
        self.assertEqual(payload["case_id"], "case001")
        self.assertEqual(payload["evidence_path"], "outputs/case001/evidence.raw")
        self.assertEqual(payload["sha256"], "a" * 64)
        self.assertIsNone(payload["error"])
        self.assertEqual(len(payload["results"]), 5)
        mock_collect.assert_called_once_with("case001", config=cfg, vbox=mock_vbox)
        mock_clone.delete.assert_called_once()

    def test_run_scenario_failure_still_cleans_up(self) -> None:
        cfg = VMConfig(vm_name="base-vm", snapshot="clean-base")
        mock_vbox = MagicMock()
        mock_base = MagicMock()
        mock_clone = MagicMock()

        mock_vbox.find_machine.return_value = mock_base
        mock_base.has_snapshot.return_value = True
        mock_base.clone.return_value = mock_clone

        dummy_adapter = DummyAdapter(fail_on_action="recycle")
        controller = VMController(config=cfg, vbox=mock_vbox, action_delay_sec=0)

        with patch("forensic.vm_controller.OSAdapter.for_machine", return_value=dummy_adapter):
            result = controller.run_scenario(sample_scenario(), case_id="case_fail")

        payload = result.to_dict()
        self.assertEqual(payload["status"], "failed")
        self.assertIsNone(payload["evidence_path"])
        self.assertIsNone(payload["sha256"])
        self.assertIsNotNone(payload["error"])
        self.assertEqual(len(payload["results"]), 5)
        self.assertEqual(payload["results"][-1]["status"], "failed")
        mock_clone.delete.assert_called_once()

    def test_setup_base_copy_and_move_modes(self) -> None:
        with tempfile.TemporaryDirectory(prefix="forenai_cfg_") as tmp_cfg:
            cfg = VMConfig(vm_name="base-001", snapshot="clean-base", lab_disk_mb=64, config_path=tmp_cfg)

            # 1) COPY 모드: test-alpine ---cp--> base-001 (원본 보존 + 프로파일 자동 저장)
            mock_vbox_cp = MagicMock()
            src_cp = MagicMock()
            base_cp = MagicMock()
            base_cp.name = "base-001"
            base_cp.uuid = "uuid-base-001"
            base_cp.state = "poweroff"
            base_cp.find_lab_disk.return_value = None
            base_cp.find_free_hdd_slot.return_value = ("IDE", 0, 1)
            base_cp.vm_dir = Path("C:/VMs/base-001")
            base_cp.has_snapshot.return_value = False
            mock_vbox_cp.find_machine.return_value = src_cp
            src_cp.clone.return_value = base_cp
            mock_vbox_cp.create_medium.return_value = Path("C:/VMs/base-001/evidence-base.vdi")

            adapter_cp = DummyAdapter()
            ctrl_cp = VMController(config=cfg, vbox=mock_vbox_cp)
            with patch("forensic.vm_controller.OSAdapter.for_machine", return_value=adapter_cp):
                res_cp = ctrl_cp.setup_base_from_existing(
                    "test-alpine", "base-001", mode=BaseSetupMode.COPY, password="secret_pw"
                )

            src_cp.clone.assert_called_once_with(new_name="base-001", linked=False)
            src_cp.rename.assert_not_called()
            base_cp.take_snapshot.assert_called_once_with("clean-base", description="ForenAI clean base")
            self.assertEqual(res_cp["vm_name"], "base-001")
            self.assertEqual(res_cp["snapshot"], "clean-base")

            # 저장된 프로파일 검증: UI 목록에서는 비밀번호 숨김, 스토어에는 보관
            listed = ctrl_cp.list_base_profiles()
            self.assertEqual(len(listed), 1)
            self.assertEqual(listed[0]["vm_name"], "base-001")
            self.assertNotIn("password", listed[0])
            saved = ctrl_cp.profiles.get("base-001")
            self.assertIsNotNone(saved)
            assert saved is not None
            self.assertEqual(saved.password, "secret_pw")
            self.assertEqual(saved.os_family, OSFamily.LINUX)

            # 2) MOVE 모드: test-alpine ---mv--> base-002 (원본 승격, 용량 추가 없음)
            mock_vbox_mv = MagicMock()
            src_mv = MagicMock()
            src_mv.name = "base-002"
            src_mv.uuid = "uuid-src-mv"
            src_mv.state = "poweroff"
            src_mv.find_lab_disk.return_value = Path("C:/VMs/base-002/evidence-base.vdi")
            src_mv.has_snapshot.return_value = False
            mock_vbox_mv.find_machine.return_value = src_mv

            adapter_mv = DummyAdapter()
            ctrl_mv = VMController(config=cfg, vbox=mock_vbox_mv)
            with patch("forensic.vm_controller.OSAdapter.for_machine", return_value=adapter_mv):
                res_mv = ctrl_mv.setup_base_from_existing("test-alpine", "base-002", mode="move")

            src_mv.clone.assert_not_called()
            src_mv.rename.assert_called_once_with("base-002")
            src_mv.take_snapshot.assert_called_once_with("clean-base", description="ForenAI clean base")
            self.assertEqual(res_mv["vm_name"], "base-002")
            self.assertEqual(len(ctrl_mv.list_base_profiles()), 2)

    def test_config_path_default_and_profile_store_crud(self) -> None:
        default_cfg = VMConfig()
        self.assertEqual(default_cfg.config_dir.name, ".config")

        with tempfile.TemporaryDirectory(prefix="forenai_store_") as tmp:
            store = VMProfileStore(Path(tmp) / "vm_profiles.json")
            self.assertEqual(store.load_all(), [])

            p1 = VMProfile(vm_name="base-001", username="forensic", password="pw1", os_family=OSFamily.LINUX)
            self.assertNotIn("password", p1.to_dict())
            self.assertEqual(p1.to_dict(include_password=True)["password"], "pw1")

            store.upsert(p1)
            self.assertEqual(store.get("base-001").password, "pw1")  # type: ignore[union-attr]

            p1_updated = VMProfile(vm_name="base-001", username="forensic", password="pw2", os_family=OSFamily.LINUX)
            store.upsert(p1_updated)
            self.assertEqual(len(store.load_all()), 1)
            self.assertEqual(store.get("base-001").password, "pw2")  # type: ignore[union-attr]

            self.assertTrue(store.remove("base-001"))
            self.assertFalse(store.remove("base-001"))
            self.assertEqual(store.load_all(), [])

    def test_ova_only_import_export_validation(self) -> None:
        vbox = VBox(vboxmanage_path="VBoxManage")
        with self.assertRaises(ValueError):
            vbox.import_ova("disk.vdi", "base-001")
        with self.assertRaises(ValueError):
            vbox.export_ova("base-001", "disk.vdi")

        with tempfile.TemporaryDirectory(prefix="forenai_ova_") as tmp:
            ova_file = Path(tmp) / "alpine-base.ova"
            mock_vbox = MagicMock()
            mock_machine = MagicMock()
            mock_machine.name = "base-001"
            mock_machine.uuid = "uuid-base-001"
            mock_machine.state = "poweroff"
            mock_vbox.find_machine.return_value = mock_machine

            def fake_export(_vm_id, path, overwrite=False):
                p = Path(path)
                p.write_bytes(b"mock-ova-content")
                return p

            mock_vbox.export_ova.side_effect = fake_export
            ctrl = VMController(config=VMConfig(vm_name="base-001"), vbox=mock_vbox)
            res = ctrl.export_base_to_ova("base-001", ova_file)

            self.assertEqual(res["status"], "exported")
            self.assertEqual(res["vm_name"], "base-001")
            self.assertEqual(res["size_bytes"], len(b"mock-ova-content"))
            mock_vbox.export_ova.assert_called_once_with("uuid-base-001", ova_file, overwrite=False)


class TestEvidenceFileBuildersAndExtensions(unittest.TestCase):
    def test_build_all_5_formats_with_korean_and_verify_parsers(self) -> None:
        from docx import Document
        from openpyxl import load_workbook

        with tempfile.TemporaryDirectory(prefix="forenai_formats_") as tmp:
            root = Path(tmp)

            # 1) TXT
            txt_p = build_evidence_file(root / "memo.txt", "한글 메모\n줄바꿈 테스트")
            self.assertEqual(txt_p.read_text(encoding="utf-8"), "한글 메모\n줄바꿈 테스트")

            # 2) PDF (한글 + XML 특수문자 < & > 안전 처리)
            pdf_p = build_evidence_file(
                root / "secret_contract.pdf",
                "기밀 계약서\n계약 대상: A & B <기업>\n계약 금액: 50000000원",
            )
            pdf_bytes = pdf_p.read_bytes()
            self.assertTrue(pdf_bytes.startswith(b"%PDF-"))
            self.assertGreater(len(pdf_bytes), 500)

            # 3) DOCX
            docx_p = build_evidence_file(
                root / "meeting_report.docx",
                "내부 회의록\n프로젝트 진행 현황 및 기밀사항",
            )
            doc = Document(str(docx_p))
            self.assertEqual([p.text for p in doc.paragraphs], ["내부 회의록", "프로젝트 진행 현황 및 기밀사항"])

            # 4) XLSX (CSV 파싱 + 수식 인젝션 문자열 셀 강제 저장)
            xlsx_p = build_evidence_file(
                root / "customer_list.xlsx",
                "고객명,계약금액,메모\nA기업,50000000,=SUM(A1:A2)\nB기업,30000000,+HYPERLINK(\"http://evil\")",
            )
            wb = load_workbook(str(xlsx_p), data_only=False)
            ws = wb.active
            assert ws is not None
            self.assertEqual(ws["A1"].value, "고객명")
            self.assertEqual(ws["A2"].value, "A기업")
            self.assertEqual(ws["C2"].value, "=SUM(A1:A2)")
            self.assertEqual(ws["C2"].data_type, "s")
            self.assertEqual(ws["C3"].data_type, "s")
            wb.close()

            # 5) SQLite DB (JSON -> 고정 테이블 + 합성 메타 테이블)
            db_json = json.dumps({
                "table": "browser_history",
                "records": [
                    {"url": "https://files.example.com", "visited_at": "2026-12-05T07:30:00Z"},
                    {"url": "https://mail.example.com", "visited_at": "2026-12-05T07:35:00Z"},
                ],
            }, ensure_ascii=False)
            db_p = build_evidence_file(root / "history.db", db_json)
            conn = sqlite3.connect(str(db_p))
            try:
                rows = conn.execute('SELECT "url", "visited_at" FROM "browser_history" ORDER BY id').fetchall()
                meta = dict(conn.execute('SELECT "key", "value" FROM "_forenai_meta"').fetchall())
            finally:
                conn.close()
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0][0], "https://files.example.com")
            self.assertEqual(meta["origin"], "synthetic_educational_record")

    def test_reject_invalid_db_payload_and_extension_change_policy(self) -> None:
        # 잘못된 DB JSON / 허용되지 않은 테이블명 / SQL 인젝션 컬럼명 거부
        for bad_content in (
            "NOT JSON",
            json.dumps({"table": "drop_me; DROP TABLE x;", "records": [{"a": "1"}]}),
            json.dumps({"records": [{"a; DROP TABLE records;": "1"}]}),
            json.dumps({"records": []}),
        ):
            with self.subTest(bad_content=bad_content):
                with self.assertRaises(ValueError):
                    FileOperator.validate_scenario({
                        "actions": [{"id": 1, "action": "create", "path": "browser/history.db", "content": bad_content}]
                    })

        # 기본 allow_extension_change=False: .docx -> .pdf 확장자 변경 거부
        disguise_scenario = {
            "actions": [
                {"id": 1, "action": "create", "path": "docs/secret.docx", "content": "기밀"},
                {"id": 2, "action": "rename", "path": "docs/secret.docx", "destination": "docs/secret.pdf"},
            ]
        }
        with self.assertRaises(ValueError):
            FileOperator.validate_scenario(disguise_scenario)

        # allow_extension_change=True: 확장자 위장 트릭 허용
        validated = FileOperator.validate_scenario(disguise_scenario, allow_extension_change=True)
        self.assertEqual(len(validated), 2)
        self.assertEqual(SupportedExtension.PDF.value, ".pdf")

    def test_strict_content_validation_and_edge_cases(self) -> None:
        # 예약 id 컬럼, 대소문자 중복 컬럼, 행간 컬럼 불일치, 비기본 타입, NaN/Inf, 잘못된 CSV, 빈 PDF/DOCX, XML 제어문자 거부
        bad_cases = [
            ("doc.pdf", "   "),
            ("doc.docx", ""),
            ("doc.pdf", "hello\x00world"),
            ("doc.docx", "hello\x0bworld"),
            ("sheet.xlsx", "only_one_col\n1"),
            ("sheet.xlsx", "a,a\n1,2"),
            ("sheet.xlsx", "a,b\n1"),
            ("sheet.xlsx", "a,b\n1,2\x0c"),
            ("hist.db", json.dumps({"table": "records", "records": [{"id": 1, "x": "a"}]})),
            ("hist.db", json.dumps({"table": "records", "records": [{"Name": "a", "name": "b"}]})),
            ("hist.db", json.dumps({"table": "records", "records": [{"a": 1}, {"b": 2}]})),
            ("hist.db", json.dumps({"table": "records", "records": [{"a": {"nested": 1}}]})),
            ("hist.db", '{"table": "records", "records": [{"a": NaN}]}'),
        ]
        for path, content in bad_cases:
            with self.subTest(path=path, content=content):
                with self.assertRaises(ValueError):
                    FileOperator.validate_scenario({
                        "actions": [{"id": 1, "action": "create", "path": path, "content": content}]
                    })

        # build_evidence_file 실패 시 부모 폴더 생성 부작용 없음 + str 경로 허용
        with tempfile.TemporaryDirectory(prefix="forenai_fb_") as tmp:
            bad_dir = Path(tmp) / "should_not_exist"
            with self.assertRaises(ValueError):
                build_evidence_file(str(bad_dir / "empty.pdf"), "   ")
            self.assertFalse(bad_dir.exists())

            ok_path = build_evidence_file(str(Path(tmp) / "sub" / "ok.pdf"), "정상 PDF")
            self.assertTrue(ok_path.is_file())

    def test_file_operator_linux_case_resolution_and_guardrails(self) -> None:
        # 대소문자가 다른 경로 참조 시 생성 시점의 실제 경로로 어댑터에 전달(Linux ext4 대응)
        recorded: list[tuple[str, ...]] = []

        class RecordingAdapter(DummyAdapter):
            def create_file(self, rel_path: str, content: str):
                recorded.append(("create", rel_path))
                return super().create_file(rel_path, content)

            def copy_file(self, src_rel: str, dst_rel: str):
                recorded.append(("copy", src_rel, dst_rel))
                return super().copy_file(src_rel, dst_rel)

            def recycle_file(self, rel_path: str):
                recorded.append(("recycle", rel_path))
                return super().recycle_file(rel_path)

        op = FileOperator(RecordingAdapter(), action_delay_sec=0)
        results, err = op.execute_actions([
            {"id": 1, "action": "create", "path": "Docs/Report.txt", "content": "hi"},
            {"id": 2, "action": "copy", "path": "docs/report.txt", "destination": "Backup/Copy.txt"},
            {"id": 3, "action": "recycle", "path": "DOCS/REPORT.TXT"},
        ])
        self.assertIsNone(err)
        self.assertEqual(len(results), 3)
        self.assertEqual(recorded[1], ("copy", "Docs/Report.txt", "Backup/Copy.txt"))
        self.assertEqual(recorded[2], ("recycle", "Docs/Report.txt"))

        # NaN / Inf / bool action_delay_sec 차단
        for bad_delay in (-1, float("nan"), float("inf"), True):
            with self.assertRaises(ValueError):
                FileOperator(DummyAdapter(), action_delay_sec=bad_delay)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                VMController(action_delay_sec=bad_delay)  # type: ignore[arg-type]

        # .trashinfo %/공백 roundtrip + 타임존 오프셋 + 잘린 $I v2 ArtifactError 변환
        self.assertEqual(
            LinuxAdapter.parse_trashinfo(
                "[Trash Info]\nPath=lab/50%25%20report.pdf\nDeletionDate=2026-12-08T19:00:00+09:00\n"
            ),
            ("lab/50% report.pdf", "2026-12-08T10:00:00Z"),
        )
        trunc_i = struct.pack("<QQQI", 2, 100, 133_000_000_000_000_000, 50) + b"ab"
        with self.assertRaises(ArtifactError):
            WindowsAdapter.parse_recycle_i_file(trunc_i)

        # 손상된 vm_profiles.json -> ForensicError
        with tempfile.TemporaryDirectory(prefix="forenai_badprof_") as tmp:
            bad_json = Path(tmp) / "vm_profiles.json"
            bad_json.write_text("{corrupt", encoding="utf-8")
            with self.assertRaises(ForensicError):
                VMProfileStore(bad_json).load_all()

    def test_collect_evidence_injected_config_and_controller_guards(self) -> None:
        with tempfile.TemporaryDirectory(prefix="forenai_custom_out_") as tmp:
            out_dir = Path(tmp) / "custom_outputs"
            disk_vdi = Path(tmp) / "lab.vdi"
            disk_vdi.write_bytes(b"VDI")
            cfg = VMConfig(vm_name="base-vm", output_dir=str(out_dir))

            mock_vbox = MagicMock()

            def fake_clone(_src, dst):
                p = Path(dst)
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"CUSTOM-RAW-IMAGE")
                return p

            mock_vbox.clone_medium_raw.side_effect = fake_clone
            EvidenceCollector.register_case_disk("case_injected", disk_vdi)
            try:
                res = collect_evidence("case_injected", config=cfg, vbox=mock_vbox)
            finally:
                EvidenceCollector.unregister_case_disk("case_injected")

            self.assertEqual(len(str(res["sha256"])), 64)
            self.assertTrue((out_dir / "case_injected" / "evidence.raw").is_file())

            # 안전하지 않은 case_id 차단
            for bad_cid in ("../escape", "bad:id", "a/b", "a\\b"):
                with self.assertRaises(ValueError):
                    collect_evidence(bad_cid, config=cfg, vbox=mock_vbox)

        # run_scenario 빈 case_id / base_vm 차단 + shutdown_guest 오류 시에도 shutdown_gracefully 보장
        ctrl = VMController(config=VMConfig(vm_name="base-vm"), vbox=MagicMock(), action_delay_sec=0)
        with self.assertRaises(ValueError):
            ctrl.run_scenario(sample_scenario(), case_id="   ")
        with self.assertRaises(ValueError):
            ctrl.run_scenario(sample_scenario(), base_vm="")

        mock_vbox2 = MagicMock()
        mock_base = MagicMock()
        mock_clone = MagicMock()
        mock_vbox2.find_machine.return_value = mock_base
        mock_base.has_snapshot.return_value = True
        mock_base.clone.return_value = mock_clone

        class FailingShutdownAdapter(DummyAdapter):
            def shutdown_guest(self, admin_username=None, admin_password=None) -> None:
                raise VBoxCommandError("guest shutdown timeout", returncode=-1)

        ctrl2 = VMController(config=VMConfig(vm_name="base-vm"), vbox=mock_vbox2, action_delay_sec=0)
        with patch("forensic.vm_controller.OSAdapter.for_machine", return_value=FailingShutdownAdapter()):
            res2 = ctrl2.run_scenario(sample_scenario(), case_id="case_shut")
        self.assertEqual(res2.status, Status.FAILED)
        mock_clone.shutdown_gracefully.assert_called_once()
        mock_clone.delete.assert_called_once()

    def test_vbox_machine_and_adapter_edge_guards(self) -> None:
        vbox = VBox(vboxmanage_path="VBoxManage")
        # VBox.run OSError -> VBoxCommandError
        with patch("forensic.classes.subprocess.run", side_effect=PermissionError("denied")):
            with self.assertRaises(VBoxCommandError):
                vbox.run("--version")

        # export_ova 디렉터리 경로 차단
        with tempfile.TemporaryDirectory(prefix="forenai_ova_dir_") as tmp:
            fake_dir = Path(tmp) / "not_a_file.ova"
            fake_dir.mkdir()
            with self.assertRaises(ValueError):
                vbox.export_ova("base-001", fake_dir, overwrite=True)

        # Machine.clone(snapshot="") 차단
        m = Machine(vbox, "base-001", "uuid-1")
        with self.assertRaises(ValueError):
            m.clone("clone-1", snapshot="")

        # Machine.find_lab_disk: 컨트롤러 이름에 ':' 포함 시 rsplit(":", 2) 정상 파싱
        with (
            patch.object(
                Machine,
                "list_disks",
                return_value=[{"controller": "SATA:0", "port": 1, "device": 0, "path": Path("C:/VMs/lab.vdi")}],
            ),
            patch.object(Machine, "get_extradata", return_value="SATA:0:1:0"),
        ):
            self.assertEqual(m.find_lab_disk(), Path("C:/VMs/lab.vdi"))

        # WindowsAdapter 잘못된 드라이브 문자 차단 & LinuxAdapter._parse_epoch_utc 검증
        with self.assertRaises(ValueError):
            WindowsAdapter(m, "forensic", "pw", drive="D")
        self.assertEqual(LinuxAdapter._parse_epoch_utc("busybox notice\n1765152000\n"), "2025-12-08T00:00:00Z")
        with self.assertRaises(ArtifactError):
            LinuxAdapter._parse_epoch_utc("not-an-epoch")


if __name__ == "__main__":
    unittest.main()
