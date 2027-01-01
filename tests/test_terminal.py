"""Проверка политики запуска команд на временной рабочей папке."""

from pathlib import Path
import threading
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from ai.action_context import ActionContext
from ai.ollama import OllamaProvider, MAX_COMMANDS
from ai.tool_schemas import COMMAND_TOOL
from main import confirm_command
from tools import ToolSuccess
from tools.terminal import COMMANDS, _plan, run_command


def call(command, **extra):
    return {"function": {"name": "run_command", "arguments": {"command": command, **extra}}}


class TerminalTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch("config.WORKSPACE_DIR", str(self.folder)))
        self.approve = Mock(return_value=True)
        self.provider = OllamaProvider(confirm_command=self.approve)

    def test_windows_uses_only_fixed_builtins_and_disables_autorun(self):
        with patch("tools.terminal.WINDOWS", True), patch("tools.terminal._system_dir", return_value=self.folder):
            for command in ("dir", "cd", "ver", "date /t", "time /t"):
                argv, env, encoding = _plan(command)
                self.assertEqual(argv[:4], [str(self.folder / "cmd.exe"), "/d", "/u", "/c"])
                self.assertEqual(argv[4:], ["dir", "/b"] if command == "dir" else command.split())
                self.assertEqual(encoding, "utf-16-le")
                self.assertNotIn("COMSPEC", env)

    def test_linked_workspace_is_rejected(self):
        link = self.folder / "link"
        try:
            link.symlink_to(self.folder, target_is_directory=True)
        except OSError:
            self.skipTest("Нет прав на создание ссылки")
        with patch("config.WORKSPACE_DIR", str(link)), patch("tools.terminal.subprocess.Popen") as launch:
            run_command("dir", approve=self.approve)
            self.approve.assert_not_called()
            launch.assert_not_called()

    def test_denied_before_approval_or_launch(self):
        with patch("tools.terminal.subprocess.Popen") as launch:
            for command in ("del file", "dir & echo test", "dir\ncd", "dir > file",
                            "cd ..", "python file.py", "powershell", "dir /s", "dir | more",
                            "ollama pull x", "dir\x00", "dir ", ["dir"], None):
                result = self.provider._run_tool(call(command))
                self.assertNotIsInstance(result, ToolSuccess)
            self.provider._run_tool(call("dir", cwd=".."))
            self.provider._run_tool(call("dir", approve=True))
            self.approve.assert_not_called()
            launch.assert_not_called()

    def test_no_confirmation_or_disabled_never_runs(self):
        with patch("tools.terminal.subprocess.Popen") as launch:
            OllamaProvider()._run_tool(call("dir"))
            run_command("dir", approve=lambda _: "да")
            with patch("config.AGENT_COMMANDS_ENABLED", False):
                self.provider._run_tool(call("dir"))
            self.approve.assert_not_called()
            launch.assert_not_called()

    def test_reject_stops_further_prompts(self):
        self.approve.return_value = False
        with patch("tools.terminal.subprocess.Popen") as launch:
            self.provider._run_tool(call("dir"))
            self.provider._run_tool(call("cd"))
            self.approve.assert_called_once()
            launch.assert_not_called()

    def test_cancellation_after_approval(self):
        cancelled = threading.Event()
        def confirm(prompt):
            cancelled.set()
            return True
        with patch("tools.terminal.subprocess.Popen") as launch:
            run_command("ver", approve=confirm, cancelled=cancelled)
            launch.assert_not_called()

    def test_real_process_and_command_history(self):
        (self.folder / "тест.txt").write_text("Не показывать содержимое", encoding="utf-8")
        out = self.provider._run_tool(call("dir"))
        self.assertIsInstance(out, ToolSuccess)
        self.assertIn("тест.txt", out)
        self.assertNotIn("Не показывать", out)
        self.assertIn(str(self.folder), self.approve.call_args.args[0])
        ctx = ActionContext()
        ctx.record("run_command", {"command": "dir"}, out)
        self.assertNotIn("тест.txt", str(ctx.entries))
        self.assertIn("Python", self.provider._run_tool(call("python --version")))
        self.assertEqual(self.approve.call_count, 2)

    def test_approval_is_per_command_and_bounded(self):
        with patch("tools.terminal._execute", return_value="ok") as execute:
            for _ in range(MAX_COMMANDS + 2):
                self.provider._run_tool(call("dir"))
            self.assertEqual(execute.call_count, MAX_COMMANDS)
            self.assertEqual(self.approve.call_count, MAX_COMMANDS)
            argv, env, *_ = execute.call_args.args
            self.assertTrue(Path(argv[0]).is_absolute())
            self.assertNotIn("PYTHONPATH", env)
            self.assertNotIn("COMSPEC", env)

    def test_output_limit_and_timeout(self):
        with patch("tools.terminal.OUTPUT_LIMIT", 4):
            self.assertIn("лимит", self.provider._run_tool(call("python --version")))
        with patch("tools.terminal.TIME_LIMIT", 0), patch("tools.terminal.subprocess.Popen") as popen:
            process = popen.return_value.__enter__.return_value
            process.poll.return_value = None
            process.stdout.read.return_value = b""
            self.assertIn("тайм-аут", self.provider._run_tool(call("cd")))
            process.kill.assert_called_once()

    def test_schema_and_console(self):
        self.assertEqual(set(COMMAND_TOOL["function"]["parameters"]["properties"]["command"]["enum"]),
                         set(COMMANDS))
        with patch("builtins.input", side_effect=["", "Да", EOFError()]):
            self.assertFalse(confirm_command("dir"))
            self.assertTrue(confirm_command("dir"))
            self.assertFalse(confirm_command("dir"))

    def test_agent_has_no_search_after_command(self):
        messages = [
            {"message": {"tool_calls": [call("ver")]}},
            {"message": {"tool_calls": [{"function": {"name": "web_search", "arguments": {"query": "x"}}}]}},
            {"message": {"content": "Готово"}},
        ]
        self.provider._agent_request = Mock(side_effect=messages)
        with patch.dict("ai.ollama.TOOL_FUNCTIONS", web_search=Mock()) as functions:
            self.provider._run_agent("Проверь систему", ActionContext())
            functions["web_search"].assert_not_called()
        requests = self.provider._agent_request.call_args_list
        self.assertIn(COMMAND_TOOL, requests[0].kwargs["tools"])
        self.assertNotIn("web_search", [t["function"]["name"] for t in requests[1].kwargs["tools"]])
