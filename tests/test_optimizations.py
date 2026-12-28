"""Регрессии на временных базах, без загрузки моделей."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch

from ai.ollama import OllamaProvider, TOOL_FUNCTIONS, TOOL_PARAMS
from core.context import Conversation
from core.events import bus
from core.jarvis import Jarvis
from memory.chat_history import ChatHistory, Turn
from memory.decision import MemoryDecision
from memory.manager import MemoryManager
from migrate_memory_embeddings import migrate


class VectorSearchTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "test.db"
        self.enterContext(patch("memory.database.DATABASE_PATH", self.path))
        self.enterContext(patch.object(bus, "console_enabled", False))
        self.manager = MemoryManager()
        self.addCleanup(self.manager.close)
        self.db = self.manager.database
        self.embed = Mock(return_value=[1.0, 0.0])
        self.db.embedding_provider.embed = self.embed

    def test_empty_search_new_fact_and_exact_duplicate(self):
        self.assertEqual(self.manager.search("Тест"), [])
        self.embed.assert_not_called()
        fact = "Пользователь рисует на холсте"
        self.assertEqual(self.manager.remember(fact), "NEW")
        self.assertEqual(self.manager.remember(fact), "DUPLICATE")
        self.embed.assert_called_once_with(fact)
        self.assertEqual(self.manager.search("Живопись")[0][1], fact)

    def test_cache_invalidation_and_stable_order(self):
        for text, vector in (("А", [3, 0]), ("Б", [1, 0]), ("В", [0, 0]), ("Г", [-1, 0])):
            self.db.add_memory(text, embedding=vector)
        rows = self.manager.search("тест")
        self.assertEqual([(r[1], r[3]) for r in rows], [("А", 1), ("Б", 1), ("В", 0), ("Г", -1)])
        with patch("memory.search.json.loads", side_effect=AssertionError("Повторный разбор векторов")):
            self.assertEqual(self.db.semantic_search_memories("ещё запрос"), rows)
        self.db.update_memory(rows[0][0], "Д", embedding=[0, 1])
        self.assertEqual(self.manager.search("тест", 1)[0][1], "Б")
        self.manager.delete(rows[1][0])
        self.assertEqual(self.manager.search("тест", 1)[0][1], "Д")
        other = sqlite3.connect(self.path)
        self.addCleanup(other.close)
        with other:
            other.execute("INSERT INTO memories(content, embedding) VALUES ('Е','[1, 0]')")
            other.execute("INSERT INTO memories(content, embedding) VALUES ('битый','[NaN]')")
        self.assertEqual(self.manager.search("тест", 1)[0][1], "Е")
        self.assertEqual(self.manager.search("тест", 0), [])

    def test_different_dimensions_do_not_mix(self):
        self.db.add_memory("Старый", embedding=[1, 0, 0])
        self.db.add_memory("Новый", embedding=[1, 0])
        self.assertEqual([row[1] for row in self.manager.search("тест")], ["Новый"])
        self.embed.return_value = [1]
        with self.assertRaises(ValueError):
            self.manager.search("тест")

    def test_migration_skips_ready_and_changed_rows(self):
        self.db.add_memory("Готово", embedding=[0, 1])
        with self.db.connection as connection:
            connection.executemany("INSERT INTO memories(content) VALUES (?)", [("Первый",), ("Второй",)])

        def embed(text):
            self.assertFalse(connection.in_transaction)
            if text == "Второй":
                with connection:
                    connection.execute("UPDATE memories SET content='Новый' WHERE content='Второй'")
            return [1, 0]

        self.embed.side_effect = embed
        self.assertEqual(migrate(self.db), 1)
        self.assertEqual(self.embed.call_count, 2)
        self.assertEqual(connection.execute("SELECT content FROM memories WHERE embedding IS NULL").fetchall(),
                         [("Новый",)])


class ChatPerformanceTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(bus, "console_enabled", False))
        self.history = ChatHistory(path=":memory:")
        self.addCleanup(self.history.close)

    def test_background_saves_in_order_without_locking_new_chat(self):
        started, release = Event(), Event()
        snapshots = []

        def process(text):
            snapshots.append(text)
            started.set()
            release.wait(5)

        memory = Mock()
        memory.process_dialog.side_effect = process
        provider = Mock()
        provider.chat.return_value = "Ответ"
        core = Jarvis(provider, memory, history=self.history)
        self.addCleanup(core.shutdown)

        def ask_four(label):
            for i in range(4):
                self.assertEqual(core.handle_message(f"{label} {i}").kind, "chat")
            return core.list_chats()

        def switch_and_send():
            core.new_chat()
            return ask_four("Б")

        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                self.assertEqual(len(pool.submit(ask_four, "А").result(timeout=2)), 1)
                self.assertTrue(started.wait(2))
                self.assertEqual(len(pool.submit(switch_and_send).result(timeout=2)), 2)
                self.assertEqual(len(snapshots), 1)
                self.assertTrue(core.busy)
            finally:
                release.set()
        core.shutdown()
        self.assertFalse(core.busy)
        self.assertEqual(snapshots, [
            "\n".join(f"User: {label} {i}\nAssistant: Ответ" for i in range(4))
            for label in ("А", "Б")
        ])

    def test_memory_commands_wait_for_the_pending_write(self):
        started, release, reading = Event(), Event(), Event()
        facts = []

        def process(text):
            started.set()
            release.wait(5)
            facts.append((1, "Новый факт", "сейчас"))

        memory = Mock()
        memory.process_dialog.side_effect = process
        memory.get_all.return_value = facts
        provider = Mock()
        provider.chat.return_value = "Ответ"
        core = Jarvis(provider, memory, history=self.history)
        self.addCleanup(core.shutdown)

        def read():
            reading.set()
            return core.handle_message("память")

        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                for i in range(4):
                    core.handle_message(str(i))
                self.assertTrue(started.wait(2))
                result = pool.submit(read)
                self.assertTrue(reading.wait(2))
                self.assertFalse(result.done())
            finally:
                release.set()
            self.assertIn("Новый факт", result.result(timeout=2).text)

    def test_search_is_case_insensitive_and_orders_by_last_turn(self):
        self.history.append(Turn("Раз", "Ответ", "chat", ["Ёлка"], ["Скрыто"]))
        first = self.history.current
        self.history.select(0)
        self.history.append(Turn("ЁЛКА", "Два", "chat", [], []))
        second = self.history.current
        self.history.select(first)
        self.history.append(Turn("Три", "Ответ", "chat", [], []))
        self.assertEqual(self.history.list_chats("ёлк"), [(first, "Раз"), (second, "ЁЛКА")])
        self.assertEqual(self.history.list_chats("скрыто"), [])

    def test_budget_keeps_instructions_and_latest_question(self):
        chat = Conversation("система", "имя")
        for _ in range(50):
            chat.add_user_message("а")
            chat.add_assistant_message("б")
        chat.add_user_message("последний")
        for budget, expected in ((0, ["последний"]), (10, ["последний"]), (11, ["а", "б", "последний"])):
            self.assertEqual([m["content"] for m in chat.get_messages_trimmed(budget)],
                             ["система", "имя", *expected])

    def test_tools_validate_booleans_and_filter_arguments(self):
        self.assertEqual(set(TOOL_FUNCTIONS), set(TOOL_PARAMS))
        provider = OllamaProvider()
        args = {"filename": "test", "rows": [[1]], "overwrite": "false"}
        call = {"function": {"name": "create_xlsx", "arguments": args}}
        write = Mock()
        with patch.dict(TOOL_FUNCTIONS, create_xlsx=write):
            provider._run_tool(call, allow_overwrite=True)
            write.assert_not_called()
            args.update(overwrite=True, extra="extra")
            provider._run_tool(call)
            write.assert_called_once_with(filename="test", rows=[[1]], overwrite=False)

    @patch("memory.decision._post_with_retry")
    def test_memory_prompt_and_candidate_ids(self, post):
        decision = MemoryDecision()
        response = post.return_value.json
        response.return_value = {"message": {"content": '{"facts":["Пользователь любит чай","Пользователь любит чай"]}'}}
        self.assertEqual(decision.extract_facts("User: Пример"), ["Пользователь любит чай"])
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["format"], "json")
        self.assertEqual([m["role"] for m in payload["messages"]], ["system", "user"])
        self.assertNotIn("Пример", payload["messages"][0]["content"])
        self.assertIn("Пример", payload["messages"][1]["content"])
        candidates = [(7, "Чай", "", 0.9)]
        response.return_value = {"message": {"content": '{"type":"UPDATE","memory_id":70}'}}
        self.assertEqual(decision.classify_memory("Кофе", candidates)["type"], "NEW")
        response.return_value = {"message": {"content": '{"memory_ids":[7,70,"7",true]}'}}
        self.assertEqual(decision.select_forget_candidates("Чай", candidates), [7])
