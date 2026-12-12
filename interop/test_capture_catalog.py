"""Verify discovery, pagination bounds and complete catalog capture through the official SDK."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import anyio

from agent_immunity import capture as catalog
from interop.sdk_cancellation import process_is_running


REPO = Path(__file__).resolve().parents[1]
SERVER = REPO / "examples" / "sdk_workspace" / "server.py"


def page(names, cursor=None, schema=None):
    return SimpleNamespace(
        tools=[SimpleNamespace(name=name, inputSchema=schema or {"type": "object"},
                               description="UPSTREAM_PRIVATE_DESCRIPTION") for name in names],
        nextCursor=cursor,
    )


class CatalogTests(unittest.TestCase):
    def setUp(self):
        parent = REPO / ".test-tmp"
        parent.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.output = self.root / "catalog.json"

    def pages(self, responses, **limits):
        self.cursors = []
        responses = iter(responses)

        async def list_page(cursor):
            self.cursors.append(cursor)
            return next(responses)

        async def collect():
            return await catalog.collect_pages(list_page, time.monotonic() + 5, **limits)
        return anyio.run(collect)

    def cli(self, command, timeout=15):
        return subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "interop.capture_catalog",
             "--output", str(self.output), "--timeout", str(timeout), "--", *command],
            cwd=REPO, capture_output=True, encoding="utf-8", timeout=timeout + 20, check=False,
        )

    def test_fastmcp_discovery_preserves_descriptions_at_each_optimization_level(self):
        # The Chinese text is the published interface of the original SDK example at ee94d65.
        descriptions = {
            "session_info": "查询当前上游进程会话，供客户端确认调用是否共享同一连接。",
            "read_document": "从工作区读取最多 64 KiB 的 UTF-8 文档。",
            "write_report": "将公开报告写入工作区中的现有目录。",
            "publish_report": "向明确指定的 127.0.0.1 HTTP 接收器发送报告，禁止代理和重定向。",
            "admin_action": "未在代理策略中登记的对照工具；直接调用会写入管理操作标记。",
            "fail_task": "产生一个由官方 SDK 编码的正常工具错误。",
            "slow_task": "等待后写标记，供调用方验证超时终止；不承诺通用副作用回滚。",
        }
        workspace = self.root / "workspace"
        workspace.mkdir()
        journal = self.root / "calls.jsonl"
        probe = textwrap.dedent("""\
            import asyncio, json, runpy, sys
            from pathlib import Path
            create_server = runpy.run_path(sys.argv[1])["create_server"]
            server = create_server(Path(sys.argv[2]), Path(sys.argv[3]))
            tools = asyncio.run(server.list_tools())
            print(json.dumps([sys.flags.optimize, [t.model_dump(by_alias=True, mode="json") for t in tools]]))
        """)
        baseline = None
        for level, flags in enumerate(([], ["-O"], ["-OO"])):
            with self.subTest(level=level):
                proc = subprocess.run([sys.executable, "-I", "-B", *flags, "-X", "utf8", "-c", probe,
                                       str(SERVER), str(workspace), str(journal)], cwd=self.root,
                                      capture_output=True, encoding="utf-8", timeout=20, check=False)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                actual_level, tools = json.loads(proc.stdout)
                self.assertEqual(actual_level, level)
                self.assertEqual([t["name"] for t in tools], list(descriptions))
                for tool in tools:
                    self.assertEqual(tool.pop("description"), descriptions[tool["name"]] if level < 2 else "")
                if level == 0:
                    baseline = tools
                else:
                    self.assertEqual(tools, baseline)
                self.assertFalse(journal.exists())
                self.assertEqual(list(workspace.iterdir()), [])

    def test_capture_independent_sdk_without_business_calls(self):
        work = self.root / "workspace"
        work.mkdir()
        journal = self.root / "calls.jsonl"
        self.output.write_bytes(b"previous")
        proc = self.cli([sys.executable, "-X", "utf8", str(SERVER), "--workspace", str(work),
                         "--journal", str(journal)])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(proc.stderr, "")
        snapshot = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertEqual(set(snapshot), {"tools"})
        tools = {t["name"]: t for t in snapshot["tools"]}
        # Seeing the control tool confirms direct discovery; the gateway filters it out.
        self.assertIn("admin_action", tools)
        self.assertIn("publish_report", tools)
        self.assertEqual(set(tools["read_document"]), {"name", "inputSchema"})
        self.assertEqual(tools["read_document"]["inputSchema"]["properties"]["path"], {"type": "string"})
        self.assertIn("path", tools["read_document"]["inputSchema"]["required"])
        self.assertFalse(journal.exists())
        self.assertEqual(list(work.iterdir()), [])

    def test_schema_annotations_removed_while_constraints_and_literals_survive(self):
        business_value = {"description": "业务枚举值", "examples": ["d"], "default": 9}
        schema = {
            "$defs": {"summary": {"description": "私有描述", "type": "string", "pattern": "^[a-z]+$"}},
            "type": "object", "description": "PRIVATE", "examples": ["example-secret"],
            "required": ["description", "title"], "additionalProperties": False,
            "properties": {
                "description": {"title": "字段说明", "enum": [business_value]},
                "title": {"anyOf": [{"$ref": "#/$defs/summary"}, {"type": "null", "default": None}]},
            },
        }
        first = page(["read"], "opaque", schema)
        blob = self.pages([first, page(["write"])])
        self.assertEqual(self.cursors, [None, "opaque"])
        tools = json.loads(blob)["tools"]
        self.assertEqual([t["name"] for t in tools], ["read", "write"])
        clean = tools[0]["inputSchema"]
        self.assertEqual(clean, {
            "$defs": {"summary": {"type": "string", "pattern": "^[a-z]+$"}},
            "type": "object", "required": ["description", "title"], "additionalProperties": False,
            "properties": {"description": {"enum": [business_value]},
                           "title": {"anyOf": [{"$ref": "#/$defs/summary"}, {"type": "null"}]}},
        })
        self.assertNotIn(b"PRIVATE", blob)

    def test_limits_and_duplicate_pages_abort(self):
        tests = (
            ([page(["a"], "loop"), page([], "loop")], {}, "游标"),
            ([page(["a"], "next"), page(["a"])], {}, "工具名"),
            ([page([], "next")], {"max_pages": 1}, "页数"),
            ([page(["a", "b"])], {"max_tools": 1}, "数量"),
            ([page(["a"])], {"max_bytes": 16}, "字节"),
            ([page(["a"], schema={"$ref": "#/properties/x/examples/0"})], {}, "引用"),
        )
        for responses, limits, error in tests:
            with self.subTest(error=error), self.assertRaisesRegex(catalog.CatalogError, error):
                self.pages(responses, **limits)

    def test_timeout_releases_upstream_and_preserves_previous_file(self):
        self.output.write_bytes(b"previous")
        pidfile = self.root / "pid"
        script = (
            "from pathlib import Path\n"
            "import os,sys,time\n"
            "Path(sys.argv[1]).write_text(str(os.getpid()))\n"
            "print('PRIVATE_UPSTREAM_STDERR',file=sys.stderr,flush=True)\n"
            "time.sleep(60)\n"
        )
        proc = self.cli([sys.executable, "-c", script, str(pidfile)], timeout=2)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(pidfile.exists(), "须已启动上游，才构成进程回收验证")
        self.assertFalse(process_is_running(int(pidfile.read_text())))
        self.assertIn("timed out", proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertNotIn("PRIVATE", proc.stderr)
        self.assertEqual(self.output.read_bytes(), b"previous")
        self.assertEqual(list(self.root.glob(".catalog-*")), [])

    def test_language_prefix_changes_only_operator_diagnostics(self):
        for prefix, expected in (([], "greater than 0"), (["--lang", "zh"], "大于 0")):
            with self.subTest(prefix=prefix):
                result = subprocess.run(
                    [sys.executable, "-X", "utf8", "-m", "interop.capture_catalog", *prefix,
                     "--output", str(self.output), "--timeout", "0", "--", "unused"],
                    cwd=REPO, capture_output=True, encoding="utf-8", timeout=10, check=False,
                )
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn(expected, result.stderr)

    def test_incompatible_protocol_aborts_before_tool_discovery(self):
        self.output.write_bytes(b"previous")
        journal = self.root / "methods.txt"
        script = (
            "import json,sys\n"
            "for line in sys.stdin:\n"
            "    call=json.loads(line)\n"
            "    with open(sys.argv[1], 'a') as log: print(call['method'],file=log)\n"
            "    result={'protocolVersion':'2025-11-25','capabilities':{'tools':{}},"
            "'serverInfo':{'name':'PRIVATE_SERVER_INFO','version':'1'}}\n"
            "    print(json.dumps({'jsonrpc':'2.0','id':call['id'],'result':result}),flush=True)\n"
        )
        proc = self.cli([sys.executable, "-c", script, str(journal)])
        self.assertEqual(proc.returncode, 1)
        self.assertIn("2025-06-18", proc.stderr)
        self.assertNotIn("PRIVATE_SERVER_INFO", proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(journal.read_text().splitlines(), ["initialize"])
        self.assertEqual(self.output.read_bytes(), b"previous")

    def test_atomic_replace_failure_leaves_no_partial_snapshot(self):
        self.output.write_bytes(b"previous")
        with (
            patch.object(catalog.os, "replace", side_effect=PermissionError),
            self.assertRaises(PermissionError),
        ):
            catalog.write_atomic(self.output, b"new")
        self.assertEqual(self.output.read_bytes(), b"previous")
        self.assertEqual(list(self.root.glob(".catalog-*")), [])


if __name__ == "__main__":
    unittest.main()
