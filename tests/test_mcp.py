import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from mcp_tools import (
    AutopsyConnector,
    AutopsyMCPClient,
    MCPError,
    MCPStatus,
    MCPToolError,
    MCPUnavailableError,
    enable_autopsy_mcp,
    is_autopsy_mcp_enabled,
)
from mcp_tools.mcp_client import resolve_autopsy_install_dir


class FakeMCPClient:
    """실제 Autopsy 없이 AutopsyConnector 로직을 검증하는 Mock 클라이언트."""

    def __init__(
        self,
        status_resp: dict | Exception,
        files_by_query: dict[str, list[dict]] | None = None,
        content_by_id: dict[int, str] | None = None,
    ) -> None:
        self._status = status_resp
        self._files = files_by_query or {}
        self._contents = content_by_id or {}

    def get_server_status(self) -> dict:
        if isinstance(self._status, Exception):
            raise self._status
        return self._status

    def call_tool(self, tool_name: str, arguments: dict | None = None):
        args = arguments or {}
        if tool_name == "query_files":
            key = args.get("nameContains") or args.get("pathContains") or ""
            return {"caseId": "case-001-002", "result": self._files.get(key, [])}
        raise AssertionError(f"unexpected tool: {tool_name}")

    def call_batch(self, calls: list[tuple[str, dict | None]]) -> list:
        results = []
        for tool_name, args in calls:
            if tool_name == "get_file_content":
                oid = int((args or {})["objectId"])
                results.append({"caseId": "case-001-002", "result": {"content": self._contents.get(oid, "")}})
            else:
                results.append(self.call_tool(tool_name, args))
        return results


class TestAutopsyMCPConfig(unittest.TestCase):
    def test_enable_and_read_mcp_property(self) -> None:
        with tempfile.TemporaryDirectory(prefix="forenai_autopsy_props_") as tmp:
            props = Path(tmp) / "core.properties"
            self.assertFalse(is_autopsy_mcp_enabled(props))

            props.write_text("OTHER_KEY=hello\nMCP_SERVER_ENABLED=false\n", encoding="utf-8")
            self.assertFalse(is_autopsy_mcp_enabled(props))

            enable_autopsy_mcp(props)
            self.assertTrue(is_autopsy_mcp_enabled(props))
            text = props.read_text(encoding="utf-8")
            self.assertIn("OTHER_KEY=hello", text)
            self.assertIn("MCP_SERVER_ENABLED=true", text)
            self.assertNotIn("MCP_SERVER_ENABLED=false", text)


class TestAutopsyConnector(unittest.TestCase):
    def _sample_files(self) -> tuple[dict[str, list[dict]], dict[int, str]]:
        files = {
            ".trashinfo": [
                {
                    "objectId": 37,
                    "fileType": "SLACK",
                    "name": "secret.txt.trashinfo-slack",
                    "parentPath": "/.Trash-1000/info/",
                    "modifiedTime": "2026-11-29T12:18:56Z",
                },
                {
                    "objectId": 36,
                    "fileType": "FS",
                    "name": "secret.txt.trashinfo",
                    "parentPath": "/.Trash-1000/info/",
                    "modifiedTime": "2026-11-29T12:18:56Z",
                },
            ],
            "secret.txt": [
                {
                    "objectId": 31,
                    "fileType": "FS",
                    "name": "secret.txt",
                    "parentPath": "/.Trash-1000/files/",
                    "modifiedTime": "2026-11-29T12:18:51Z",
                },
            ],
            "report_copy.txt": [
                {
                    "objectId": 21,
                    "fileType": "SLACK",
                    "name": "report_copy.txt-slack",
                    "parentPath": "/lab/backup/",
                    "modifiedTime": "2026-11-29T12:18:51Z",
                },
                {
                    "objectId": 20,
                    "fileType": "FS",
                    "name": "report_copy.txt",
                    "parentPath": "/lab/backup/",
                    "modifiedTime": "2026-11-29T12:18:51Z",
                    "createdTime": "2026-11-29T12:18:53Z",
                },
            ],
        }
        contents = {
            36: "[Trash Info]\nPath=lab/archive/secret.txt\nDeletionDate=2026-11-29T12:18:56\n",
        }
        return files, contents

    def test_unavailable_when_server_unreachable(self) -> None:
        client = FakeMCPClient(MCPUnavailableError("Autopsy is not reachable"))
        res = AutopsyConnector(client).query("case-001-002", "secret.txt").to_dict()  # type: ignore[arg-type]
        self.assertEqual(res["status"], MCPStatus.UNAVAILABLE.value)
        self.assertEqual(res["records"], [])
        self.assertIsNotNone(res["error"])

    def test_unavailable_when_no_case_open(self) -> None:
        client = FakeMCPClient({"status": "running", "caseOpen": False})
        res = AutopsyConnector(client).query("case-001-002", "secret.txt").to_dict()  # type: ignore[arg-type]
        self.assertEqual(res["status"], "unavailable")
        self.assertEqual(res["records"], [])

    def test_not_found_when_open_case_differs(self) -> None:
        files, contents = self._sample_files()
        client = FakeMCPClient({"status": "running", "caseOpen": True, "caseName": "other-case"}, files, contents)
        res = AutopsyConnector(client).query("case-001-002", "secret.txt").to_dict()  # type: ignore[arg-type]
        self.assertEqual(res["status"], "not_found")
        self.assertEqual(res["records"], [])
        self.assertIn("other-case", res["error"])

    def test_verified_recycle_bin_with_kst_timestamp_and_tolerance(self) -> None:
        files, contents = self._sample_files()
        client = FakeMCPClient({"status": "running", "caseOpen": True, "caseName": "case-001-002"}, files, contents)
        conn = AutopsyConnector(client)  # type: ignore[arg-type]

        # filename + KST (+09:00) +1초 허용 오차 검증
        res = conn.query("case-001-002", "secret.txt", "2026-11-29T21:18:57+09:00").to_dict()
        json.dumps(res)
        self.assertEqual(res["status"], "verified")
        self.assertIsNone(res["error"])
        self.assertEqual(len(res["records"]), 1)
        rec = res["records"][0]
        self.assertEqual(rec["path"], "archive/secret.txt")
        self.assertEqual(rec["timestamp"], "2026-11-29T12:18:56Z")
        self.assertEqual(rec["evidence_type"], "recycle_bin")
        self.assertEqual(rec["evidence_reference"], ".Trash-1000/info/secret.txt.trashinfo")

        # 허용 오차(±1초) 초과 시 not_found
        miss = conn.query("case-001-002", "secret.txt", "2026-11-29T12:19:10Z").to_dict()
        self.assertEqual(miss["status"], "not_found")
        self.assertEqual(miss["records"], [])

    def test_verified_filesystem_record_filters_slack(self) -> None:
        files, contents = self._sample_files()
        client = FakeMCPClient({"status": "running", "caseOpen": True, "caseName": "case-001-002"}, files, contents)
        conn = AutopsyConnector(client)  # type: ignore[arg-type]

        res = conn.query("case-001-002", "backup/report_copy.txt", "2026-11-29T12:18:51Z").to_dict()
        self.assertEqual(res["status"], "verified")
        self.assertEqual(len(res["records"]), 1)
        self.assertEqual(res["records"][0]["evidence_type"], "filesystem")
        self.assertEqual(res["records"][0]["evidence_reference"], "lab/backup/report_copy.txt")

    def test_mcp_client_jsonrpc_batch_parsing(self) -> None:
        client = AutopsyMCPClient(mcp_exe="dummy.exe")
        fake_stdout = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2024-11-05"}}),
            json.dumps({
                "jsonrpc": "2.0",
                "id": 2,
                "result": {"content": [{"type": "text", "text": json.dumps({"status": "running", "caseOpen": True})}]},
            }),
        ])
        mock_proc = MagicMock()
        mock_proc.communicate.return_value = (fake_stdout, "")
        mock_proc.returncode = 0

        with (
            unittest.mock.patch.object(Path, "is_file", return_value=True),
            unittest.mock.patch("mcp_tools.mcp_client.subprocess.Popen", return_value=mock_proc),
        ):
            status = client.get_server_status()
        self.assertEqual(status, {"status": "running", "caseOpen": True})

    def test_delete_case_requires_confirm_and_blocks_open_or_non_case(self) -> None:
        with tempfile.TemporaryDirectory(prefix="forenai_del_") as tmp:
            base = Path(tmp)
            case_dir = base / "case-001-001_2026_12_03"
            case_dir.mkdir()
            aut_file = case_dir / "case-001-001.aut"
            aut_file.write_text("<AutopsyCase/>", encoding="utf-8")

            not_a_case = base / "random_folder"
            not_a_case.mkdir()

            # 1) confirm=False면 거부
            closed_conn = AutopsyConnector(FakeMCPClient(MCPUnavailableError("closed")))  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                closed_conn.delete_case(case_dir)
            self.assertTrue(case_dir.exists())

            # 2) .aut 없는 일반 폴더는 삭제 거부
            with self.assertRaises(ValueError):
                closed_conn.delete_case(not_a_case, confirm=True)
            self.assertTrue(not_a_case.exists())

            # 3) 현재 Autopsy에 열려 있는 사건이면 삭제 거부
            open_conn = AutopsyConnector(
                FakeMCPClient({"status": "running", "caseOpen": True, "caseName": "case-001-001"})  # type: ignore[arg-type]
            )
            with self.assertRaises(MCPError):
                open_conn.delete_case(aut_file, confirm=True)
            self.assertTrue(case_dir.exists())

            # 4) 닫혀 있고 confirm=True이면 안전 삭제
            res = closed_conn.delete_case(aut_file, confirm=True)
            self.assertEqual(res["status"], "deleted")
            self.assertEqual(res["case_name"], "case-001-001")
            self.assertFalse(case_dir.exists())

    def test_mcp_edge_cases_and_windows_recycle_fallback(self) -> None:
        # 1) 빈 문자열 경로가 CWD로 오인되지 않고 차단되는지 검증
        self.assertNotEqual(resolve_autopsy_install_dir(""), Path.cwd().resolve())
        with self.assertRaises(ValueError):
            AutopsyMCPClient(mcp_exe="   ")

        conn = AutopsyConnector(FakeMCPClient(MCPUnavailableError("closed")))  # type: ignore[arg-type]
        for bad_call in (
            lambda: conn.open_case(""),
            lambda: conn.delete_case("", confirm=True),
            lambda: conn.create_case("case1", ""),
            lambda: conn.create_case("case1", "nonexistent.raw", timeout=0),
        ):
            with self.assertRaises(ValueError):
                bad_call()

        # 2) "/" 또는 "/lab/" 조회 시 MCP 호출 없이 NOT_FOUND 반환
        res_empty = conn.query("case1", "/lab/")
        self.assertEqual(res_empty.status, MCPStatus.NOT_FOUND)

        # 3) _unwrap_result JSON 본문 오탐 방지 vs 평문 오류 감지
        json_ok = AutopsyMCPClient._unwrap_result({
            "isError": False,
            "content": [{"type": "text", "text": json.dumps({"content": "No case is currently open"})}],
        })
        self.assertEqual(json_ok, {"content": "No case is currently open"})
        with self.assertRaises(MCPUnavailableError):
            AutopsyMCPClient._unwrap_result({
                "isError": False,
                "content": [{"type": "text", "text": "No case is currently open."}],
            })

        # 4) Windows $Recycle.Bin: child 아티팩트 조회가 MCPToolError를 내도 $I 본문 폴백으로 검증 성공
        class WinFallbackClient:
            def get_server_status(self) -> dict:
                return {"status": "running", "caseOpen": True, "caseName": "win-case"}

            def call_batch(self, calls: list[tuple[str, dict | None]]) -> list:
                out = []
                for name, args in calls:
                    if name == "query_files":
                        if (args or {}).get("pathContains") == "$Recycle.Bin":
                            out.append({
                                "result": [{
                                    "objectId": 99,
                                    "fileType": "FS",
                                    "name": "$IABC123.txt",
                                    "parentPath": "/$Recycle.Bin/S-1-5-21/",
                                    "createdTime": "2026-12-08T10:00:00Z",
                                    "attributes": [],
                                }]
                            })
                        else:
                            out.append({"result": []})
                    elif name == "get_object_children":
                        raise MCPToolError("unsupported")
                    elif name == "get_file_content":
                        raw = "hdr" + "D:\x00\\\x00l\x00a\x00b\x00\\\x00a\x00r\x00c\x00h\x00i\x00v\x00e\x00\\\x00s\x00e\x00c\x00.\x00t\x00x\x00t\x00"
                        out.append({"result": {"content": raw}})
                return out

            def call_tool(self, name: str, args: dict | None = None):
                return self.call_batch([(name, args)])[0]

        win_res = AutopsyConnector(WinFallbackClient()).query(  # type: ignore[arg-type]
            "win-case", "archive/sec.txt", "2026-12-08T10:00:01Z"
        )
        self.assertEqual(win_res.status, MCPStatus.VERIFIED)
        self.assertEqual(len(win_res.records), 1)
        self.assertEqual(win_res.records[0].path, "archive/sec.txt")
        self.assertEqual(win_res.records[0].evidence_type, "recycle_bin")

        # 5) delete_case: 하위에 여러 사건이 있는 부모 폴더는 오삭제 방지
        with tempfile.TemporaryDirectory(prefix="forenai_multi_") as tmp:
            base = Path(tmp)
            for name in ("case-a", "case-b"):
                sub = base / name
                sub.mkdir()
                (sub / f"{name}.aut").write_text("<AutopsyCase/>", encoding="utf-8")
            with self.assertRaises(ValueError):
                conn.delete_case(base, confirm=True)

    def test_resolve_autopsy_install_dir_prefers_mcp_and_semver(self) -> None:
        with tempfile.TemporaryDirectory(prefix="forenai_autopsy_roots_") as tmp:
            root = Path(tmp)
            for ver in ("Autopsy-4.9.0", "Autopsy-4.21.0", "Autopsy-4.23.1", "Autopsy-4.99.0"):
                (root / ver / "bin").mkdir(parents=True)

            # 4.23.1만 MCP 바이너리를 보유 -> 4.99.0보다 우선 선택
            (root / "Autopsy-4.23.1" / "bin" / "autopsy-mcp-stdio.exe").write_bytes(b"")
            with (
                patch.dict(os.environ, {"AUTOPSY_INSTALL_DIR": "", "ProgramFiles": str(root), "ProgramFiles(x86)": ""}, clear=False),
                patch("mcp_tools.mcp_client.AUTOPSY_INSTALL_ROOT", root),
            ):
                picked = resolve_autopsy_install_dir()
                self.assertEqual(picked, (root / "Autopsy-4.23.1").resolve())

                # 4.9.0에도 MCP가 있다고 가정해도 숫자 버전 정렬로 4.23.1이 4.9.0을 이김
                (root / "Autopsy-4.9.0" / "bin" / "autopsy-mcp-stdio.exe").write_bytes(b"")
                picked2 = resolve_autopsy_install_dir()
                self.assertEqual(picked2, (root / "Autopsy-4.23.1").resolve())

    def test_create_case_guards_running_timeout_and_stale_aut(self) -> None:
        with tempfile.TemporaryDirectory(prefix="forenai_create_case_") as tmp:
            base = Path(tmp)
            evidence = base / "evidence.raw"
            evidence.write_bytes(b"RAW")
            out_dir = base / "autopsy_cases"
            stale_dir = out_dir / "case-01_old"
            stale_dir.mkdir(parents=True)
            (stale_dir / "case-01.aut").write_text("<AutopsyCase/>", encoding="utf-8")

            # 1) 이미 Autopsy가 실행 중이면 CLI 호출 전 차단
            running_conn = AutopsyConnector(
                FakeMCPClient({"status": "running", "caseOpen": False})  # type: ignore[arg-type]
            )
            with self.assertRaises(MCPError):
                running_conn.create_case("case-01", evidence, case_base_dir=out_dir)

            # 2) TimeoutExpired -> MCPError 래핑
            closed_conn = AutopsyConnector(FakeMCPClient(MCPUnavailableError("closed")))  # type: ignore[arg-type]
            with (
                patch("mcp_tools.autopsy_connector.resolve_autopsy_gui_exe", return_value=Path("autopsy64.exe")),
                patch("mcp_tools.autopsy_connector.subprocess.run", side_effect=subprocess.TimeoutExpired("cmd", 10)),
            ):
                with self.assertRaises(MCPError):
                    closed_conn.create_case("case-01", evidence, case_base_dir=out_dir, timeout=10)

            # 3) CLI가 code=0으로 끝났지만 새 .aut를 못 만들면 기존 stale .aut를 오반환하지 않고 MCPError
            ok_proc = MagicMock(returncode=0, stdout="", stderr="")
            with (
                patch("mcp_tools.autopsy_connector.resolve_autopsy_gui_exe", return_value=Path("autopsy64.exe")),
                patch("mcp_tools.autopsy_connector.subprocess.run", return_value=ok_proc),
            ):
                with self.assertRaises(MCPError):
                    closed_conn.create_case("case-01", evidence, case_base_dir=out_dir)

            # 4) CLI가 새 .aut를 정상 생성하면 신규 경로 반환
            def fake_run(*_args, **_kwargs):
                new_dir = out_dir / "case-01_2026_12_10"
                new_dir.mkdir(parents=True, exist_ok=True)
                (new_dir / "case-01.aut").write_text("<AutopsyCase/>", encoding="utf-8")
                return ok_proc

            with (
                patch("mcp_tools.autopsy_connector.resolve_autopsy_gui_exe", return_value=Path("autopsy64.exe")),
                patch("mcp_tools.autopsy_connector.subprocess.run", side_effect=fake_run),
            ):
                created = closed_conn.create_case("case-01", evidence, case_base_dir=out_dir)
                self.assertEqual(created["status"], "created")
                self.assertTrue(str(created["aut_path"]).endswith("case-01_2026_12_10/case-01.aut"))

    def test_open_and_delete_nested_case_and_permission_error(self) -> None:
        with tempfile.TemporaryDirectory(prefix="forenai_nested_") as tmp:
            parent = Path(tmp) / "autopsy_cases"
            case_dir = parent / "case-09_2026_12_10"
            case_dir.mkdir(parents=True)
            aut_file = case_dir / "case-09.aut"
            aut_file.write_text("<AutopsyCase/>", encoding="utf-8")

            closed_conn = AutopsyConnector(FakeMCPClient(MCPUnavailableError("closed")))  # type: ignore[arg-type]

            # 1) open_case에 상위 폴더 전달 시 하위 .aut 자동 탐색 + Popen 실행
            mock_proc = MagicMock(pid=4321)
            with (
                patch("mcp_tools.autopsy_connector.resolve_autopsy_gui_exe", return_value=Path("autopsy64.exe")),
                patch("mcp_tools.autopsy_connector.subprocess.Popen", return_value=mock_proc),
            ):
                opened = closed_conn.open_case(parent)
                self.assertEqual(opened["status"], "launched")
                self.assertEqual(opened["pid"], 4321)
                self.assertEqual(
                    Path(opened["aut_path"]).resolve(),
                    aut_file.resolve()
                )

            # 2) delete_case 시 rmtree PermissionError -> MCPError 래핑
            with patch("mcp_tools.autopsy_connector.shutil.rmtree", side_effect=PermissionError("locked")):
                with self.assertRaises(MCPError):
                    closed_conn.delete_case(parent, confirm=True)

            # 3) 단일 하위 사건 삭제 시 사건 폴더만 삭제되고 상위 parent는 보존됨
            deleted = closed_conn.delete_case(parent, confirm=True)
            self.assertEqual(deleted["status"], "deleted")
            self.assertFalse(case_dir.exists())
            self.assertTrue(parent.exists())

    def test_linux_trash_objectid_none_and_partial_error_isolation(self) -> None:
        batch_call_counts: list[int] = []

        class PartialErrorClient:
            def get_server_status(self) -> dict:
                return {"status": "running", "caseOpen": True, "caseName": "case-partial"}

            def call_batch(self, calls: list[tuple[str, dict | None]]) -> list:
                batch_call_counts.append(len(calls))
                if calls and calls[0][0] == "query_files":
                    out = []
                    for _, args in calls:
                        if (args or {}).get("nameContains") == ".trashinfo":
                            out.append({
                                "result": [
                                    {"objectId": None, "fileType": "FS", "name": "ghost.trashinfo", "parentPath": "/.Trash-1000/info/"},
                                    {"objectId": 10, "fileType": "FS", "name": "broken.trashinfo", "parentPath": "/.Trash-1000/info/"},
                                    {"objectId": 11, "fileType": "FS", "name": "good.txt.trashinfo", "parentPath": "/.Trash-1000/info/"},
                                ]
                            })
                        else:
                            out.append({"result": []})
                    return out
                # 배치 get_file_content 중 1개 실패 시 개별 폴백 경로 유도
                raise MCPToolError("batch failed on objectId=10")

            def call_tool(self, tool_name: str, args: dict | None = None):
                oid = (args or {}).get("objectId")
                if oid == 10:
                    raise MCPToolError("too large")
                if oid == 11:
                    return {
                        "result": {
                            "content": "[Trash Info]\nPath=lab/50%25%20good.txt\nDeletionDate=2026-12-08T10:00:00\n"
                        }
                    }
                raise AssertionError(f"unexpected: {tool_name} {args}")

        res = AutopsyConnector(PartialErrorClient()).query(  # type: ignore[arg-type]
            "case-partial", "50% good.txt", "2026-12-08T10:00:00Z"
        )
        self.assertEqual(res.status, MCPStatus.VERIFIED)
        self.assertEqual(len(res.records), 1)
        self.assertEqual(res.records[0].path, "50% good.txt")
        self.assertEqual(res.records[0].evidence_reference, ".Trash-1000/info/good.txt.trashinfo")
        # 첫 번째 call_batch는 query_files 3종을 1회로 묶어 호출
        self.assertEqual(batch_call_counts[0], 3)


if __name__ == "__main__":
    unittest.main()
