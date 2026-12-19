"""Tests for replay steps that call a plugin's MCP tools. Standard library only:
python3 -m unittest discover -s tests"""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "sandbox.py"
if "sandbox" in sys.modules:
    sandbox = sys.modules["sandbox"]
else:
    spec = importlib.util.spec_from_file_location("sandbox", SCRIPT)
    assert spec and spec.loader
    sandbox = importlib.util.module_from_spec(spec)
    sys.modules["sandbox"] = sandbox
    spec.loader.exec_module(sandbox)

# A tiny stdio MCP server: `review` answers with structuredContent, `boom` with a tool error.
FAKE_SERVER = r"""
import json, sys
for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg:
        continue
    if msg["method"] == "initialize":
        result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                  "serverInfo": {"name": "fake", "version": "1"}}
    elif msg["params"]["name"] == "review":
        data = {"path": msg["params"]["arguments"].get("path"), "score": 7.0, "average": 9.25}
        result = {"content": [{"type": "text", "text": json.dumps(data, indent=2)}],
                  "structuredContent": data, "isError": False}
    else:
        result = {"content": [{"type": "text", "text": "CH002: no such ref"}], "isError": True}
    print("a log line that isn't JSON-RPC", flush=True)
    print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}), flush=True)
"""


class JsJsonTest(unittest.TestCase):
    def test_compact_and_whole_floats_as_ints(self) -> None:
        value = {"score": 7.0, "average": 9.25, "items": [10.0, {"n": 0.0}], "name": "café"}
        self.assertEqual(
            sandbox.js_json(value),
            '{"score":7,"average":9.25,"items":[10,{"n":0}],"name":"café"}',
        )


class LintMcpStepTest(unittest.TestCase):
    def lint(self, step: dict) -> list[str]:
        return sandbox.lint_mcp_step("x", step)

    def test_valid_step(self) -> None:
        step = {"mcp": {"tool": "review", "arguments": {"path": "a.py"}}, "expect_tool_error": True}
        self.assertEqual(self.lint(step), [])

    def test_needs_a_tool_name(self) -> None:
        self.assertTrue(self.lint({"mcp": {"arguments": {}}}))
        self.assertTrue(self.lint({"mcp": "review"}))

    def test_rejects_hook_keys_and_unknown_fields(self) -> None:
        problems = self.lint({"mcp": {"tool": "review", "extra": 1}, "edit": "a.py"})
        self.assertEqual(len(problems), 2)

    def test_expect_tool_error_needs_an_mcp_call(self) -> None:
        self.assertTrue(self.lint({"stop": True, "expect_tool_error": True}))


class McpReplayTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        root = self.tmp / "plugin"
        root.mkdir()
        (root / "server.py").write_text(FAKE_SERVER, encoding="utf-8")
        mcp = {
            "mcpServers": {
                "fake": {"command": sys.executable, "args": ["${CLAUDE_PLUGIN_ROOT}/server.py"]}
            }
        }
        (root / ".mcp.json").write_text(json.dumps(mcp), encoding="utf-8")
        self.plugin = sandbox.Plugin("fake", "o/r", "main", "a" * 40, root, root)
        self.work = self.tmp / "work"
        self.work.mkdir()

    def client(self) -> sandbox.McpClient:
        argv, env = sandbox.mcp_server_command(self.plugin, None)
        self.assertIn(str(self.plugin.root / "server.py"), argv)
        client = sandbox.McpClient(argv, self.work, {**sandbox.os.environ, **env})
        self.addCleanup(client.close)
        return client

    def test_result_reads_like_the_live_stream(self) -> None:
        body, is_error = self.client().call_tool("review", {"path": "a.py"})
        self.assertEqual(body, '{"path":"a.py","score":7,"average":9.25}')
        self.assertFalse(is_error)

    def test_tool_error_is_flagged(self) -> None:
        body, is_error = self.client().call_tool("boom", {})
        self.assertEqual(body, "CH002: no such ref")
        self.assertTrue(is_error)

    def test_unknown_server_is_a_harness_error(self) -> None:
        with self.assertRaises(sandbox.HarnessError):
            sandbox.mcp_server_command(self.plugin, "other")

    def test_scenario_checks_run_only_the_replayable_ones(self) -> None:
        (self.work / "a.py").write_text("def f(): pass\n", encoding="utf-8")
        checks = [
            {"kind": "text", "regex": r'"path":"a\.py","score":7', "level": "required"},
            {"kind": "no_text", "contains": ["CH00"], "level": "required"},
            {"kind": "file_matches", "file": "a.py", "regex": "def f", "level": "required"},
            # Skipped: live-only kind, Claude's own words, advisory.
            {"kind": "tool_called", "regex": "never", "level": "required"},
            {"kind": "text", "contains": ["never said"], "scope": "main", "level": "required"},
            {"kind": "text", "contains": ["never said"], "level": "advisory"},
            # Fails: the score was 7.
            {"kind": "text", "contains": ['"score":10'], "level": "required"},
        ]
        sc = sandbox.Scenario("C99", self.tmp, {"check": checks}, [])
        results = ['{"path":"a.py","score":7,"average":9.25}']
        fails = sandbox.replay_scenario_checks(sc, results, self.work)
        self.assertEqual([i for i, _, _ in fails], [7])


if __name__ == "__main__":
    unittest.main()
