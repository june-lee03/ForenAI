import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from mcp_tools import (
    AutopsyConnector,
    AutopsyMCPClient,
    MCPError,
    MCPStatus,
    MCPUnavailableError,
    enable_autopsy_mcp,
    is_autopsy_mcp_enabled,
)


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


if __name__ == "__main__":
    unittest.main()
