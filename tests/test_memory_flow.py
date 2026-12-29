"""Анализ диалога и поисковые инструменты чата. Без сети и личной базы."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from ai.ollama import OllamaProvider
from config import OLLAMA_AGENT_MODEL, OLLAMA_CHAT_MODEL
from core.events import bus
from core.jarvis import Jarvis
from memory.chat_history import ChatHistory


def answer(text):
    return {"message": {"role": "assistant", "content": text}}


def tool(name, **arguments):
    return {"message": {"role": "assistant", "tool_calls": [
        {"function": {"name": name, "arguments": arguments}}
    ]}}


class MemoryFlowTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "chats.db"
        self.enterContext(patch.object(bus, "console_enabled", False))
        self.statuses = []
        self.addCleanup(bus.subscribe(
            lambda event: self.statuses.append(event.text) if event.channel == "status" else None
        ))
        self.memory = Mock()
        self.memory.search.return_value = []
        self.requests = []
        self.responses = []
        self.core = self.start()

    def start(self):
        provider = OllamaProvider()

        def request(messages, model, tools, **kwargs):
            self.requests.append((model, deepcopy(messages), [t["function"]["name"] for t in tools or []]))
            response = self.responses.pop(0)
            if isinstance(response, Exception):
                raise response
            return response

        provider._request = request
        core = Jarvis(provider, self.memory, background_memory=False,
                      history=ChatHistory("window", self.path))
        self.addCleanup(core.shutdown)
        return core

    def exchange(self, text):
        self.responses.append(answer("Ответ " + text))
        reply = self.core.handle_message(text)
        self.assertEqual(reply.kind, "chat", reply.text)

    def test_invalid_reply_does_not_break_next_question_or_memory_counter(self):
        self.exchange("Начало")
        for invalid in ("", "  ", None, ["текст"]):
            self.responses.append(answer(invalid))
            reply = self.core.handle_message("Сбой")
            self.assertEqual(reply.kind, "error")
            self.assertIn("не вернула текст", reply.text)
            self.assertFalse(self.core.analysis_pending)
        self.exchange("Продолжение")
        self.assertEqual(self.core._chat_turns, 2)
        self.assertNotIn("Сбой", str(self.requests[-1][1]))
        self.core.open_chat(self.core.chat_id)
        self.exchange("Третий")
        self.assertFalse(self.core.analysis_pending)
        self.exchange("Четвёртый")
        self.assertTrue(self.core.analysis_pending)

    def test_exact_four_turn_windows_without_automatic_lookup(self):
        self.memory.search.return_value = [(1, "Случайное воспоминание", "", 1.0)]
        for n in range(1, 10):
            self.exchange(f"Я изучаю предмет {n}")
            self.assertEqual(self.core.analysis_pending, n % 4 == 0)
            self.core.run_pending_analysis()
            self.assertEqual(self.memory.process_dialog.call_count, n // 4)
        self.core.shutdown()
        self.memory.process_message.assert_not_called()
        self.memory.search.assert_not_called()
        self.assertNotIn("Случайное воспоминание", str(self.requests))
        self.assertEqual(self.statuses.count("memory"), 2)
        self.assertEqual(self.memory.process_dialog.call_count, 2)
        for index, args in enumerate(self.memory.process_dialog.call_args_list):
            expected = []
            for i in range(index * 4 + 1, index * 4 + 5):
                expected += [f"User: Я изучаю предмет {i}", f"Assistant: Ответ Я изучаю предмет {i}"]
            self.assertEqual(args.args[0].splitlines(), expected)

    def test_partial_batch_survives_switch_and_restart(self):
        self.exchange("Первый")
        self.exchange("Второй")
        key = self.core.chat_id
        self.core.new_chat()
        self.exchange("Другой чат")
        self.core.open_chat(key)
        self.exchange("Третий")
        self.core.shutdown()
        self.memory.process_dialog.assert_not_called()
        self.core = self.start()
        self.exchange("Четвёртый")
        self.assertTrue(self.core.analysis_pending)
        self.core.run_pending_analysis()
        self.memory.process_dialog.assert_called_once()
        dialog = self.memory.process_dialog.call_args.args[0]
        self.assertIn("Первый", dialog)
        self.assertNotIn("Другой чат", dialog)
        self.assertEqual(len(dialog.splitlines()), 8)
        self.core.shutdown()
        self.core = self.start()
        self.exchange("Пятый")
        self.core.shutdown()
        self.memory.process_dialog.assert_called_once()

    def test_pending_window_is_not_shifted_by_next_message(self):
        for i in range(5):
            self.exchange(f"Реплика {i}")
        self.memory.process_dialog.assert_called_once()
        dialog = self.memory.process_dialog.call_args.args[0]
        self.assertIn("Реплика 0", dialog)
        self.assertNotIn("Реплика 4", dialog)
        self.assertFalse(self.core.analysis_pending)

    def test_explicit_commands_and_errors_do_not_count_as_turns(self):
        self.core.handle_message("запомни: Люблю чай")
        self.memory.remember.assert_called_once_with("Люблю чай")
        self.core.handle_message("найди: чай")
        self.memory.search.assert_called_once_with("чай")
        self.responses.append(TimeoutError())
        self.assertEqual(self.core.handle_message("Сбой").kind, "error")
        self.core.handle_message("   ")
        for i in range(3):
            self.exchange(str(i))
        self.assertFalse(self.core.analysis_pending)
        self.exchange("Номер четыре")
        self.core.shutdown()
        self.memory.process_dialog.assert_called_once()
        dialog = self.memory.process_dialog.call_args.args[0]
        self.assertNotIn("чай", dialog)
        self.assertNotIn("Сбой", dialog)

    def test_model_decides_when_to_search_and_can_then_delegate(self):
        self.memory.search.return_value = [
            (7, "Пользователь любит чай", "", 0.54),
            (3, "Шуруповёрт Makita DDF484", "", 0.78),
        ]
        self.responses.extend([
            tool("search_memory", query="шуруповёрт"),
            tool("run_agent", task="Создай памятку"),
            answer("Памятка подготовлена"), answer("Готово"),
        ])
        reply = self.core.handle_message("Составь памятку для моего инструмента")
        self.assertEqual(reply.text, "Готово")
        self.assertEqual([r[0] for r in self.requests],
                         [OLLAMA_CHAT_MODEL, OLLAMA_CHAT_MODEL, OLLAMA_AGENT_MODEL, OLLAMA_CHAT_MODEL])
        self.assertIn("search_memory", self.requests[0][2])
        self.assertNotIn("search_memory", self.requests[2][2])
        self.memory.search.assert_called_once_with("шуруповёрт", limit=10)
        result = self.requests[1][1][-1]
        self.assertEqual(result["role"], "tool")
        self.assertEqual(result["tool_name"], "search_memory")
        self.assertIn("DDF484", result["content"])
        self.assertNotIn("любит чай", result["content"])
        self.assertIn("recall", self.statuses)
        self.assertNotIn("memory", self.statuses)
        self.exchange("Спасибо")
        for index in [0, 2, 4]:
            self.assertNotIn("DDF484", str(self.requests[index]))
        self.assertNotIn("DDF484", str(self.core.transcript))
        self.assertNotIn("DDF484", str(self.core.actions.entries))

    def test_weak_matches_repeats_and_search_errors(self):
        self.memory.search.return_value = [(1, "Любит чай", "", 0.31)]
        self.responses.extend([tool("search_memory", query="машина"),
                               tool("search_memory", query=" МАШИНА "),
                               answer("Не знаю.")])
        self.assertEqual(self.core.handle_message("Какая у меня машина?").text, "Не знаю.")
        self.memory.search.assert_called_once()
        self.assertNotIn("Любит чай", str(self.requests))
        self.assertIn('"facts": []', self.requests[1][1][-1]["content"])
        self.memory.search.side_effect = TimeoutError()
        self.responses.extend([tool("search_memory", query=" "), tool("search_memory", query="кот"),
                               answer("Память недоступна.")])
        self.assertEqual(self.core.handle_message("Что помнишь про кота?").kind, "chat")
        self.assertEqual(self.memory.search.call_count, 2)
        self.assertIn("недоступен", self.requests[-1][1][-1]["content"])

    @patch("tools.web_search.DDGS")
    def test_direct_web_search_returns_sources_to_chat_only(self, ddgs):
        ddgs.return_value.text.return_value = [
            {"title": "Python", "body": "Список выпусков", "href": "https://www.python.org/downloads/"},
            {"title": "Python", "body": "Первая версия", "href": "/go/test"},
            {"title": "Обзор", "body": "История выпусков", "href": "file:///tmp/example"},
        ]
        self.responses.extend([tool("web_search", query="  Python   releases "), answer("Нашёл.")])
        reply = self.core.handle_message("Найди в интернете последнюю версию Python")
        self.assertEqual(reply.text, "Нашёл.")
        ddgs.return_value.text.assert_called_once_with("Python releases", max_results=5)
        self.assertEqual([r[0] for r in self.requests], [OLLAMA_CHAT_MODEL, OLLAMA_CHAT_MODEL])
        self.assertIn("web_search", self.requests[0][2])
        result = self.requests[1][1][-1]
        self.assertEqual(result["role"], "tool")
        self.assertEqual(result["tool_name"], "web_search")
        self.assertIn("Список выпусков", result["content"])
        self.assertIn("https://www.python.org/downloads/", result["content"])
        self.assertIn("Первая версия", result["content"])
        self.assertNotIn("/go/test", result["content"])
        self.assertNotIn("file://", result["content"])
        self.assertIn("web_search", self.statuses)
        self.assertNotIn("agent", self.statuses)
        self.memory.search.assert_not_called()
        self.exchange("Спасибо")
        self.assertNotIn("Список выпусков", str(self.requests[-1]))
        self.assertNotIn("Список выпусков", str(self.core.actions.entries))
        self.assertEqual(ddgs.return_value.text.call_count, 1)

    @patch("ai.ollama.web_search", return_value="Результат из интернета")
    def test_web_and_memory_search_have_separate_caches(self, search):
        self.responses.extend([tool("search_memory", query="Python"),
                               tool("web_search", query="Python"),
                               tool("web_search", query=" python "), answer("Готово")])
        self.assertEqual(self.core.handle_message("Что я знаю о Python и что нового в сети?").text, "Готово")
        self.memory.search.assert_called_once_with("Python", limit=10)
        search.assert_called_once_with("Python")
        self.assertIn('"facts": []', self.requests[1][1][-1]["content"])
        for request in self.requests[2:]:
            self.assertEqual(request[1][-1]["content"], "Результат из интернета")
        self.assertEqual(self.statuses.count("web_search"), 1)

    @patch("tools.web_search.DDGS")
    def test_web_search_failure_does_not_call_agent(self, ddgs):
        ddgs.return_value.text.side_effect = TimeoutError("timeout")
        self.responses.extend([tool("web_search", query=" "), tool("web_search", query="Python"),
                               answer("Не удалось проверить.")])
        reply = self.core.handle_message("Проверь в интернете версии Python")
        self.assertEqual(reply.text, "Не удалось проверить.")
        ddgs.return_value.text.assert_called_once_with("Python", max_results=5)
        self.assertIn("непустую", self.requests[1][1][-1]["content"])
        self.assertIn("Не удалось выполнить поиск", self.requests[2][1][-1]["content"])
        self.assertNotIn("agent", self.statuses)
        self.assertEqual(self.statuses[self.statuses.index("web_search") + 1], "thinking")

    @patch("ai.ollama.web_search", return_value="Список выпусков")
    def test_chat_can_delegate_a_file_after_web_search(self, search):
        self.responses.extend([tool("web_search", query="Python"),
                               tool("run_agent", task="Создай документ про Python"),
                               answer("Документ подготовлен"), answer("Готово")])
        self.assertEqual(self.core.handle_message("Найди версии Python и создай документ").text, "Готово")
        search.assert_called_once_with("Python")
        self.assertEqual([r[0] for r in self.requests],
                         [OLLAMA_CHAT_MODEL, OLLAMA_CHAT_MODEL, OLLAMA_AGENT_MODEL, OLLAMA_CHAT_MODEL])
        self.assertIn("web_search", self.requests[2][2])
        self.assertNotIn("search_memory", self.requests[2][2])
        self.assertLess(self.statuses.index("web_search"), self.statuses.index("agent"))
