"""Unit tests for CodeAgent harness improvements."""

import json
from unittest.mock import patch

import pytest

from dct.agent.codeagent import (
    CodeAgent,
    FunctionCallsFilter,
    _detect_loop,
    _msg_char_len,
    _truncate_tool_result,
)
from dct.agent.session import Session
from dct.core.registry import Server


@pytest.fixture
def make_agent(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def _factory(stream_fn, max_turns=5):
        server = Server("test", "http://localhost", 11434, "ollama")
        session = Session(mode="execute")
        return CodeAgent(
            server=server,
            model="test-model",
            session=session,
            stream_fn=stream_fn,
            on_text=lambda _: None,
            on_tool=lambda *_: None,
            on_result=lambda *_: None,
            max_turns=max_turns,
        )

    return _factory


class TestTruncateToolResult:
    def test_short_result_unchanged(self):
        text = "hello world"
        assert _truncate_tool_result(text, max_chars=100) == text

    def test_oversized_result_preserves_head_and_tail(self):
        head = "H" * 100
        mid = "M" * 500
        tail = "T" * 100
        out = _truncate_tool_result(head + mid + tail, max_chars=100)
        assert out.startswith("H" * 40)
        assert out.endswith("T" * 60)
        assert "truncated 600 chars" in out


class TestDetectLoop:
    def test_no_loop(self):
        hist = [("read_file", "a"), ("read_file", "b"), ("grep", "c")]
        assert _detect_loop(hist, "grep") is None

    def test_three_identical_calls(self):
        hist = [("read_file", "a")] * 3
        msg = _detect_loop(hist, "read_file")
        assert msg is not None
        assert "REPETITIVE LOOP DETECTED" in msg

    def test_five_identical_calls_escalates(self):
        hist = [("read_file", "a")] * 5
        msg = _detect_loop(hist, "read_file")
        assert msg is not None
        assert "STUCK IN LOOP" in msg

    def test_alternating_two_step_loop(self):
        hist = [("read_file", "a"), ("grep", "b"), ("read_file", "a"), ("grep", "b")]
        msg = _detect_loop(hist, "grep")
        assert msg is not None
        assert "ALTERNATING LOOP DETECTED" in msg


class TestContextAccounting:
    def test_msg_char_len_includes_tool_calls(self):
        msg = {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": "1", "function": {"name": "write_file", "arguments": "x" * 200}}],
        }
        assert _msg_char_len(msg) > 200

    def test_summarize_dropped_includes_tool_calls(self, make_agent):
        agent = make_agent(lambda *a, **kw: iter([]))
        dropped = [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"function": {"name": "read_file", "arguments": "{}"}}],
            }
        ]
        captured = {}

        def fake_chat_once(server, model, msgs):
            captured["prompt"] = msgs[0]["content"]
            return "ok"

        with patch("dct.core.client.chat_once", side_effect=fake_chat_once):
            res = agent._summarize_dropped(dropped)
        assert res == "ok"
        assert "[tool_calls:" in captured["prompt"]
        assert "read_file" in captured["prompt"]


class TestNativeToolCallResilience:
    def test_invalid_json_arguments_returns_tool_error(self, make_agent):
        turns = iter([
            [{"tool_calls": [{"id": "tc1", "function": {"name": "dct_tool", "arguments": "{bad json"}}]}],
            ["<tool>DONE</tool>Done."],
        ])
        seen_msgs = []

        def stream_fn(s, m, msgs, tools=None):
            seen_msgs.append(list(msgs))
            return iter(next(turns))

        agent = make_agent(stream_fn, max_turns=3)
        out = agent.run([{"role": "user", "content": "hi"}])
        assert "Done." in out
        # Second turn should have received the role=tool JSON error
        tool_msgs = [m for m in seen_msgs[1] if m.get("role") == "tool"]
        assert len(tool_msgs) == 1
        assert "Invalid JSON arguments" in tool_msgs[0]["content"]

    def test_dct_tool_with_none_or_string_kwargs(self, make_agent):
        turns = iter([
            [
                {
                    "tool_calls": [
                        {
                            "id": "tc1",
                            "function": {
                                "name": "dct_tool",
                                "arguments": json.dumps({"tool_name": "get_cwd", "kwargs": None}),
                            },
                        },
                        {
                            "id": "tc2",
                            "function": {
                                "name": "dct_tool",
                                "arguments": json.dumps({"tool_name": "get_cwd", "kwargs": "{}"}),
                            },
                        },
                    ]
                }
            ],
            ["<tool>DONE</tool>All good."],
        ])

        def stream_fn(s, m, msgs, tools=None):
            return iter(next(turns))

        agent = make_agent(stream_fn, max_turns=3)
        out = agent.run([{"role": "user", "content": "cwd?"}])
        assert "All good." in out


class TestPatchAndFilter:
    def test_patch_file_empty_old_returns_clear_error(self, make_agent):
        agent = make_agent(lambda *a, **kw: iter([]))
        res = agent._execute_tool({"tool": "patch_file", "path": "foo.py", "old": "", "new": "x"})
        assert "[TOOL ERROR]" in res
        assert "<old>" in res

    def test_function_calls_filter_streaming(self):
        chunks_out = []
        f = FunctionCallsFilter(chunks_out.append)
        for ch in ["Hello ", "<function_", "calls>secret</func", "tion_calls>", " world"]:
            f.push(ch)
        f.flush()
        assert "".join(chunks_out) == "Hello  world"


class TestPerToolNativeSchemas:
    def test_default_config_enables_native_tools(self):
        from dct.core.config import DEFAULTS

        assert DEFAULTS["use_native_tools"] is True

    def test_get_native_tools_returns_per_tool_schemas(self, make_agent):
        agent = make_agent(lambda *a, **kw: iter([]))
        with patch("dct.core.config.Config.get", return_value=True):
            tools = agent._get_native_tools()
        assert tools is not None
        names = {t["function"]["name"] for t in tools}
        assert {"read_file", "patch_file", "write_file", "run_bash", "DONE", "dct_tool"} <= names

    def test_direct_native_tool_call_with_bool_background(self, make_agent):
        turns = iter([
            [
                {
                    "tool_calls": [
                        {
                            "id": "tc_bash",
                            "function": {
                                "name": "run_bash",
                                "arguments": json.dumps(
                                    {"code": "echo native_ok", "background": False}
                                ),
                            },
                        }
                    ]
                }
            ],
            [
                {
                    "tool_calls": [
                        {
                            "id": "tc_done",
                            "function": {"name": "DONE", "arguments": "{}"},
                        }
                    ],
                    "content": "Finished!",
                }
            ],
        ])
        seen_msgs = []

        def stream_fn(s, m, msgs, tools=None):
            seen_msgs.append(list(msgs))
            return iter(next(turns))

        agent = make_agent(stream_fn, max_turns=3)
        out = agent.run([{"role": "user", "content": "run echo"}])
        assert out == "Finished!"
        tool_msgs = [m for m in seen_msgs[1] if m.get("role") == "tool"]
        assert len(tool_msgs) == 1
        assert "native_ok" in tool_msgs[0]["content"]


class TestPiInspiredHarness:
    def test_validate_tool_args_allows_empty_new_in_patch(self):
        from dct.agent.tool_schemas import validate_tool_args

        assert validate_tool_args("patch_file", {"path": "a.py", "old": "x", "new": ""}) is None
        err = validate_tool_args("patch_file", {"path": "a.py", "old": "x"})
        assert err is not None and "new" in err

    def test_patch_file_fuzzy_trailing_whitespace_fallback(self, tmp_path, monkeypatch):
        from dct.tools.files import patch_file

        monkeypatch.chdir(tmp_path)
        target = tmp_path / "sample.py"
        target.write_text("def foo():   \n    return 1  \n", encoding="utf-8")
        res = patch_file(str(target), "def foo():\n    return 1", "def foo():\n    return 2")
        assert res.ok is True
        assert "return 2" in target.read_text(encoding="utf-8")

    def test_parallel_read_only_batch_preserves_order(self, make_agent, tmp_path):
        import threading
        import time

        (tmp_path / "a.txt").write_text("alpha")
        (tmp_path / "b.txt").write_text("beta")
        active = 0
        max_active = 0
        lock = threading.Lock()

        turns = iter([
            [
                {
                    "tool_calls": [
                        {
                            "id": "tc1",
                            "function": {
                                "name": "read_file",
                                "arguments": json.dumps({"path": str(tmp_path / "a.txt")}),
                            },
                        },
                        {
                            "id": "tc2",
                            "function": {
                                "name": "read_file",
                                "arguments": json.dumps({"path": str(tmp_path / "b.txt")}),
                            },
                        },
                    ]
                }
            ],
            [{"tool_calls": [{"id": "tc3", "function": {"name": "DONE", "arguments": "{}"}}], "content": "ok"}],
        ])
        seen_msgs = []

        def stream_fn(s, m, msgs, tools=None):
            seen_msgs.append(list(msgs))
            return iter(next(turns))

        agent = make_agent(stream_fn, max_turns=3)
        orig_exec = agent._execute_tool

        def tracked_exec(call):
            nonlocal active, max_active
            with lock:
                active += 1
                max_active = max(max_active, active)
            time.sleep(0.05)
            try:
                return orig_exec(call)
            finally:
                with lock:
                    active -= 1

        agent._execute_tool = tracked_exec
        out = agent.run([{"role": "user", "content": "read both"}])
        assert out == "ok"
        assert max_active == 2
        tool_msgs = [m for m in seen_msgs[1] if m.get("role") == "tool"]
        assert [m["tool_call_id"] for m in tool_msgs] == ["tc1", "tc2"]
        assert "alpha" in tool_msgs[0]["content"]
        assert "beta" in tool_msgs[1]["content"]

    def test_cancel_event_stops_loop(self, make_agent):
        import threading

        cancel = threading.Event()
        cancel.set()
        agent = make_agent(lambda *a, **kw: iter(["should not run"]))
        agent.cancel_event = cancel
        assert agent.run([{"role": "user", "content": "hi"}]) == ""

    def test_steering_messages_injected_between_turns(self, make_agent):
        steering_queue = [{"role": "user", "content": "focus on tests"}]
        seen_msgs = []

        def stream_fn(s, m, msgs, tools=None):
            seen_msgs.append(list(msgs))
            return iter(["Done."])

        agent = make_agent(stream_fn, max_turns=2)
        agent.get_steering_messages = lambda: [steering_queue.pop(0)] if steering_queue else []
        out = agent.run([{"role": "user", "content": "start"}])
        assert out == "Done."
        assert any(m.get("content") == "focus on tests" for m in seen_msgs[0])
