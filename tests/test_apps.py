"""Проверки запуска приложений без открытия настоящих окон."""

from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch

from ai.action_context import ActionContext
from ai.ollama import OllamaProvider
from ai.tool_schemas import APP_TOOL
from tools import ToolSuccess
from tools.apps import app_names, open_app


def call(app, **extra):
    return {"function": {"name": "open_app", "arguments": {"app": app, **extra}}}


class AppTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.exe = self.root / "notepad.exe"
        self.exe.write_bytes(b"test")
        self.enterContext(patch("tools.apps.WINDOWS", True))
        self.enterContext(patch("tools.apps._system_dir", return_value=self.root))
        self.enterContext(patch("config.WORKSPACE_DIR", str(self.root / "workspace")))
        self.launch = self.enterContext(patch("tools.apps.subprocess.Popen"))
        self.approve = Mock(return_value=True)
        self.provider = OllamaProvider(confirm_command=self.approve)

    def test_exact_executable_without_arguments(self):
        result = self.provider._run_tool(call("notepad"))
        self.assertIsInstance(result, ToolSuccess)
        self.assertIn(str(self.exe), self.approve.call_args.args[0])
        self.assertEqual(self.launch.call_args.args, ([str(self.exe)],))
        self.assertFalse(self.launch.call_args.kwargs["shell"])
        self.assertEqual(self.launch.call_args.kwargs["cwd"], self.root)

    def test_unknown_names_paths_and_extra_fields_blocked(self):
        for request in (call("cmd"), call("powershell"), call(str(self.exe)), call("notepad /a"),
                        call("notepad", args=["example"]), call("notepad", path="test"), call([])):
            self.assertNotIsInstance(self.provider._run_tool(request), ToolSuccess)
        self.launch.assert_not_called()
        self.approve.assert_not_called()

    def test_reject_blocks_other_launches(self):
        self.approve.return_value = False
        for _ in range(2):
            self.provider._run_tool(call("notepad"))
        self.assertFalse(self.provider._commands_available())
        self.approve.assert_called_once()
        self.launch.assert_not_called()

    def test_cancellation_and_changed_program(self):
        cancelled = Event()
        def cancel(_):
            cancelled.set()
            return True
        open_app("notepad", approve=cancel, cancelled=cancelled)
        def change(_):
            self.exe.write_bytes(b"modified")
            return True
        self.assertIn("изменилась", open_app("notepad", approve=change))
        self.launch.assert_not_called()

    def test_unavailable_or_missing(self):
        self.provider._run_tool(call("calculator"))
        OllamaProvider()._run_tool(call("notepad"))
        with patch("config.AGENT_APPS_ENABLED", False):
            self.provider._run_tool(call("notepad"))
        with patch("tools.apps.WINDOWS", False):
            self.provider._run_tool(call("notepad"))
        self.approve.assert_not_called()
        self.launch.assert_not_called()

    def test_custom_path_must_be_trusted_exe_outside_workspace(self):
        workspace = self.root / "workspace"
        workspace.mkdir()
        unsafe = workspace / "other.exe"
        unsafe.touch()
        with patch("config.AGENT_APP_PATHS", {"editor": str(self.exe), "unsafe": str(unsafe),
                                             "relative": "program.exe", "script": str(self.root / "file.cmd")}):
            for name in ("unsafe", "relative", "script"):
                open_app(name, approve=self.approve)
            self.launch.assert_not_called()
            self.assertIsInstance(open_app("editor", approve=self.approve), ToolSuccess)
            self.approve.assert_called_once()

    def test_agent_schema_and_history(self):
        self.assertEqual(APP_TOOL["function"]["parameters"]["properties"]["app"]["enum"], app_names())
        ctx = ActionContext()
        self.provider._agent_request = Mock(side_effect=[
            {"message": {"tool_calls": [call("notepad")]}},
            {"message": {"content": "Запуск подтверждён."}}])
        self.provider._run_agent("Открой Блокнот", ctx)
        self.assertIn(APP_TOOL, self.provider._agent_request.call_args_list[0].kwargs["tools"])
        self.assertIn("notepad", ctx.entries[0])
        self.assertNotIn(str(self.exe), ctx.entries[0])
