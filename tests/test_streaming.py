"""Потоковые ответы через локальный HTTP-сервер. Не требует запущенной Ollama."""

import base64
import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QImage
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton

from ai.stream import OllamaStream
from ui import MainWindow
from UI.ui import Answer, Message


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append(data)
        self.server.received.set()
        try:
            if self.server.before_headers:
                self.server.resume.wait(8)
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            for item in self.server.parts:
                if isinstance(item, threading.Event):
                    item.wait(8)
                    continue
                if item is None:
                    self.server.resume.wait(8)
                    continue
                line = json.dumps(item, ensure_ascii=False).encode() + b"\n"
                # Граница HTTP-чанка в середине символа UTF-8.
                split = next((i + 1 for i, b in enumerate(line) if b > 127), 4)
                for chunk in (line[:split], line[split:]):
                    self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
            self.wfile.write(b"0\r\n\r\n")
        except OSError:
            pass  # клиент остановил генерацию


class StreamTest(unittest.TestCase):
    def test_intermediate_text_and_agent_report_are_not_final_answer(self):
        deltas = []
        stream = OllamaStream(lambda *args: deltas.append(args))
        call = {"function": {"name": "search_memory", "arguments": {"query": "чай"}}}
        lines = [
            {"message": {"content": "Проверю."}},
            {"message": {"tool_calls": [call]}},
            {"message": {}, "done": True, "eval_count": 12},
        ]
        result = stream._read(map(json.dumps, lines))
        self.assertEqual(result["message"]["tool_calls"], [call])
        self.assertEqual(result["eval_count"], 12)
        self.assertEqual(deltas[-1], ("reset", ""))
        stream._read([json.dumps({"message": {"content": "Служебный отчёт"}, "done": True})], agent=True)
        self.assertNotIn("Служебный отчёт", str(deltas))

    def test_bad_stream_is_not_a_completed_answer(self):
        stream = OllamaStream(lambda *_: None)
        with self.assertRaises(ConnectionError):
            stream._read(['{"message":{"content":"hi"}}'])
        with self.assertRaisesRegex(RuntimeError, "Ollama"):
            stream._read(['{"error":"unavailable"}'])


class StreamWindowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["jarvis-tests"])

    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("memory.chat_history.HISTORY_PATH", folder / "test.db"))
        self.enterContext(patch("memory.database.DATABASE_PATH", ":memory:"))
        server = self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        self.enterContext(patch("ai.ollama.OLLAMA_URL", f"http://127.0.0.1:{server.server_port}"))
        server.parts = [
            {"message": {"thinking": "Тестовое поле"}},
            {"message": {"content": "При"}},
            None,
            {"message": {"content": "вет, **мир**!"}},
            {"message": {}, "done": True},
        ]
        server.requests = []
        server.before_headers = False
        server.received = threading.Event()
        server.resume = threading.Event()
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .05}, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.resume.set)
        self.addCleanup(self.close_window)
        self.start_window()

    def start_window(self):
        self.window = MainWindow()
        self.view = self.window.view
        self.window.show()
        self.wait(lambda: self.window.initialized)

    def close_window(self):
        self.window.close()
        self.wait(lambda: not self.window.thread.isRunning())

    def wait(self, condition):
        for _ in range(400):
            QTest.qWait(10)
            if condition():
                return
        self.fail("Истекло время ожидания окна")

    def send(self):
        self.view.line.setPlainText("Привет")
        self.view.send.click()

    def first_chunk(self):
        self.send()
        self.wait(lambda: self.view.streaming and self.view.streaming.body and self.view.streaming.body.isVisible())
        self.assertTrue(self.view.stop_response.isVisible())
        self.assertEqual(self.view.streaming.body.toPlainText(), "При")

    def test_narration_handles_split_markdown_and_numbers(self):
        from UI.narration import Narration
        stream = Narration()
        stream.add("**Добрый ")
        self.assertEqual(stream.take(timed=True), "")
        stream.add("день**! Время 18:47, число 3.")
        self.assertEqual(stream.take(), "Добрый день!")
        self.assertEqual(stream.take(), "")
        stream.add("14. [Подробнее](https://example.org)")
        self.assertEqual(stream.take(), "Время 18:47, число 3.14.")
        self.assertEqual(stream.take(final=True), "Подробнее")
        self.assertEqual(stream.take(final=True), "")

    def test_voice_synthesis_failure_does_not_stop_text_stream(self):
        self.server.parts = [{"message": {"content": "Начало."}}, None,
                             {"message": {"content": " Конец."}, "done": True}]
        core = self.window.worker.jarvis
        with patch.object(core, "listen_phrase", return_value="Вопрос"), \
             patch.object(core, "speak", side_effect=OSError("Нет звука")) as speak, \
             patch.object(self.view, "warn") as warn:
            self.view.voice.click()
            self.wait(lambda: self.window.voice_chat.playback_error)
            self.assertFalse(warn.called)
            self.server.resume.set()
            self.wait(lambda: warn.called)
            self.assertEqual(self.view.findChild(Message, "assistant").toPlainText(), "Начало. Конец.")
            speak.assert_called_once()
            self.assertFalse(self.window.voice_chat.active)

    def test_voice_starts_before_http_done_and_never_repeats(self):
        self.server.parts = [
            {"message": {"thinking": "Скрытый текст"}},
            {"message": {"content": "При"}},
            {"message": {"content": "вет, **мир**!"}},
            None,
            {"message": {"content": " Встреча в 18:47"}},
            {"message": {}, "done": True},
        ]
        core = self.window.worker.jarvis
        release = threading.Event()
        self.addCleanup(release.set)
        def play(text, *, cancelled):
            if text == "Привет, мир!":
                release.wait(5)
        with patch.object(core, "listen_phrase", side_effect=["Вопрос", "Стоп"]) as listen, \
             patch.object(core, "speak", side_effect=play) as speak:
            self.view.voice.click()
            self.wait(lambda: speak.called)
            self.assertTrue(self.window.voice_chat.responding)
            self.assertEqual(speak.call_args.args[0], "Привет, мир!")
            self.server.resume.set()
            self.wait(lambda: not self.window.voice_chat.responding)
            self.assertEqual(listen.call_count, 1)
            release.set()
            self.wait(self.view.line.isEnabled)
            self.assertEqual([c.args[0] for c in speak.call_args_list], ["Привет, мир!", "Встреча в 18:47"])
            self.assertEqual(listen.call_count, 2)

    def test_voice_slow_generation_reads_complete_words_then_waits(self):
        self.server.parts = [
            {"message": {"content": "Это только нач"}},
            None,
            {"message": {"content": "ало ответа."}, "done": True},
        ]
        core = self.window.worker.jarvis
        with patch.object(core, "listen_phrase", side_effect=["Вопрос", "Стоп"]) as listen, \
             patch.object(core, "speak") as speak:
            self.view.voice.click()
            self.wait(lambda: speak.called)
            self.assertEqual(speak.call_args.args[0], "Это только")
            QTest.qWait(400)
            self.assertEqual(listen.call_count, 1)
            self.server.resume.set()
            self.wait(self.view.line.isEnabled)
            self.assertEqual([c.args[0] for c in speak.call_args_list], ["Это только", "начало ответа."])

    def test_voice_stop_cancels_audio_and_pending_text(self):
        self.server.parts = [{"message": {"content": "Первая фраза. Вторая фраза."}}, None]
        core = self.window.worker.jarvis
        def play(text, *, cancelled):
            cancelled.wait(4)
        with patch.object(core, "listen_phrase", return_value="Вопрос") as listen, \
             patch.object(core, "speak", side_effect=play) as speak:
            self.view.voice.click()
            self.wait(lambda: speak.called)
            token = speak.call_args.kwargs["cancelled"]
            self.view.stop_response.click()
            self.assertTrue(token.is_set())
            self.wait(self.view.line.isEnabled)
            self.assertFalse(self.window.voice_chat.active)
            speak.assert_called_once()
            listen.assert_called_once()

    def test_voice_reset_discards_intro_and_ignores_late_completion(self):
        core = self.window.worker.jarvis
        self.server.parts = [{"message": {"thinking": "План"}}, None,
                             {"message": {"content": "Итог."}, "done": True}]
        def play(text, *, cancelled):
            if text == "Смотрю.":
                cancelled.wait(4)
        with patch.object(core, "listen_phrase", side_effect=["Вопрос", "Стоп"]), \
             patch.object(core, "speak", side_effect=play) as speak:
            self.view.voice.click()
            self.wait(self.server.received.is_set)
            self.window.on_delta("content", "Смотрю. Лишнее")
            self.wait(lambda: speak.called)
            token = speak.call_args.kwargs["cancelled"]
            self.window.on_delta("reset", "")
            self.assertTrue(token.is_set())
            self.server.resume.set()
            self.wait(self.view.line.isEnabled)
            self.assertEqual([c.args[0] for c in speak.call_args_list], ["Смотрю.", "Итог."])

    def test_pasted_screenshot_reaches_chat_once_as_pixels_with_its_question(self):
        image = QImage(512, 288, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.red)
        image.setText("Comment", "private-metadata")
        self.app.clipboard().setImage(image)
        self.addCleanup(self.app.clipboard().clear)
        self.view.line.setPlainText("Какого цвета фон?")
        QTest.keyClick(self.view.line, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(len(self.view.attachments.images), 1)
        self.assertEqual(self.view.line.toPlainText(), "Какого цвета фон?")
        self.server.resume.set()
        QTest.keyClick(self.view.line, Qt.Key.Key_Return)
        self.wait(self.view.line.isEnabled)
        self.assertEqual(len(self.server.requests), 1)
        request = self.server.requests[0]
        self.assertEqual(request["model"], "qwen3-vl:8b")
        self.assertTrue(request["stream"])
        self.assertNotIn("think", request)
        question = request["messages"][-1]
        self.assertEqual(question["role"], "user")
        self.assertIn("Какого цвета фон?", question["content"])
        self.assertEqual(len(question["images"]), 1)
        data = base64.b64decode(question["images"][0], validate=True)
        self.assertNotIn(b"private-metadata", data)
        received = QImage.fromData(data)
        self.assertEqual(received.size(), image.size())
        self.assertEqual(received.pixelColor(42, 42), image.pixelColor(42, 42))
        self.assertFalse(self.view.attachments.images)
        self.assertTrue(self.view.attachments.isHidden())
        self.assertFalse(any("images" in m for m in self.window.worker.jarvis.conversation.messages))
        self.send()
        self.wait(self.view.line.isEnabled)
        following = self.server.requests[-1]
        self.assertEqual(following["model"], request["model"])
        self.assertFalse(any("images" in m for m in following["messages"]))

    def test_image_only_message_from_files_outside_workspace(self):
        with TemporaryDirectory() as folder:
            files = []
            for name, color in (("one", Qt.GlobalColor.red), ("two", Qt.GlobalColor.green)):
                image = QImage(2560, 1440, QImage.Format.Format_RGB32)
                image.fill(color)
                path = str(Path(folder) / (name + ".png"))
                self.assertTrue(image.save(path))
                files.append(path)
            with patch("UI.ui.QFileDialog.getOpenFileNames", return_value=(files, "")):
                self.view.attach.click()
            self.assertTrue(self.view.send.isEnabled())
            self.assertTrue(self.view.attachments.isVisible())
            self.assertEqual(len(self.view.attachments.images), 2)
            self.server.resume.set()
            self.view.send.click()
            self.wait(self.view.line.isEnabled)
            question = self.server.requests[0]["messages"][-1]
            self.assertNotIn(folder, question["content"])
            self.assertIn("Опиши изображения.", question["content"])
            images = [QImage.fromData(base64.b64decode(i)) for i in question["images"]]
            self.assertEqual([im.width() for im in images], [1600, 1600])
            self.assertEqual([im.pixelColor(0, 0).name() for im in images], ["#ff0000", "#00ff00"])

    def test_thinking_is_visible_and_grows_before_the_first_answer_token(self):
        next_chunk = threading.Event()
        self.addCleanup(next_chunk.set)
        self.server.parts = [
            {"message": {"thinking": "Первый"}},
            next_chunk,
            {"message": {"thinking": " фрагмент"}},
            None,
            {"message": {"content": "Готово"}, "done": True},
        ]
        self.send()
        self.wait(lambda: self.view.streaming and self.view.streaming.thoughts
                  and self.view.streaming.thoughts.isVisible())
        answer = self.view.streaming
        self.assertEqual(answer.thoughts.toPlainText(), "Первый")
        self.assertIsNone(answer.body)
        next_chunk.set()
        self.wait(lambda: answer.thoughts.toPlainText() == "Первый фрагмент")
        self.assertTrue(answer.thoughts.isVisible())
        self.assertIsNone(answer.body)
        self.server.resume.set()
        self.wait(self.view.line.isEnabled)
        self.assertEqual(answer.body.toPlainText(), "Готово")

    def test_collapse_is_respected_while_thinking_continues(self):
        self.server.parts = [
            {"message": {"thinking": "Часть 1"}},
            None,
            {"message": {"thinking": " и часть 2"}},
            {"message": {"content": "Готово"}, "done": True},
        ]
        self.send()
        self.wait(lambda: self.view.streaming and self.view.streaming.thoughts
                  and self.view.streaming.thoughts.isVisible())
        answer = self.view.streaming
        toggle = answer.findChild(QPushButton, "thoughts")
        toggle.click()
        self.server.resume.set()
        self.wait(self.view.line.isEnabled)
        self.assertFalse(answer.thoughts.isVisible())
        toggle.click()
        self.wait(answer.thoughts.isVisible)
        self.assertEqual(answer.thoughts.toPlainText(), "Часть 1 и часть 2")

    def test_live_text_thinking_copy_and_playback(self):
        self.first_chunk()
        self.assertTrue(self.server.requests[0]["stream"])
        answer = self.view.streaming
        self.wait(answer.thoughts.isVisible)
        self.assertEqual(answer.thoughts.toPlainText(), "Тестовое поле")
        self.server.resume.set()
        self.wait(self.view.line.isEnabled)
        self.assertFalse(self.view.stop_response.isVisible())
        self.assertEqual(self.view.findChildren(Message, "assistant"), [answer.body])
        self.assertEqual(answer.body.toPlainText(), "Привет, мир!")
        self.assertIn(("thinking", "Тестовое поле"), self.window.worker.jarvis.transcript)
        self.assertNotIn("Тестовое поле", str(self.window.worker.jarvis.conversation.messages))
        answer.findChild(QPushButton, "round").click()
        self.assertEqual(self.app.clipboard().text(), "Привет, **мир**!")

        started = threading.Event()
        ended = threading.Event()
        def speak(text, *, cancelled):
            started.set()
            if cancelled.wait(4):
                ended.set()
        with patch("core.jarvis.Jarvis.speak", side_effect=speak) as play:
            answer.speaker.click()
            self.wait(started.is_set)
            self.assertTrue(self.view.line.isEnabled())
            self.assertEqual(play.call_args.args[0], "Привет, мир!")
            self.assertEqual(answer.speaker.toolTip(), "Остановить озвучку")
            answer.speaker.click()
            self.wait(ended.is_set)
            self.assertEqual(answer.speaker.toolTip(), "Озвучить ответ")

    def test_thinking_survives_restart_without_entering_next_prompt(self):
        self.server.resume.set()
        self.send()
        self.wait(self.view.line.isEnabled)
        key = self.window.current
        self.close_window()
        self.start_window()
        core = self.window.worker.jarvis
        self.assertEqual(core.chat_id, key)
        self.assertEqual(core.list_chats("ТЕСТОВОЕ ПОЛЕ"), [(key, "Привет")])
        self.assertEqual(len(self.server.requests), 1)
        answer = self.view.transcript.findChild(Answer)
        self.assertTrue(answer.thoughts.isHidden())
        toggle = answer.findChild(QPushButton, "thoughts")
        toggle.click()
        self.wait(answer.thoughts.isVisible)
        self.assertEqual(answer.thoughts.toPlainText(), "Тестовое поле")
        self.assertEqual(answer.body.toPlainText(), "Привет, мир!")
        toggle.click()
        self.assertFalse(answer.thoughts.isVisible())
        self.server.parts = [{"message": {"content": "Готово"}, "done": True}]
        self.send()
        self.wait(self.view.line.isEnabled)
        self.assertNotIn("Тестовое поле", str(self.server.requests[-1]["messages"]))
        self.assertNotIn("Тестовое поле", str(core.conversation.messages))
        self.assertEqual([turn.thinking for turn in core.history.load(key)], ["Тестовое поле", ""])
        self.assertEqual(len(self.view.transcript.findChildren(Message, "thinking")), 1)

    def test_thinking_only_stop_restores_block_without_empty_answer(self):
        self.server.parts = [{"message": {"thinking": "Фрагмент"}}, None, {"done": True}]
        self.send()
        self.wait(lambda: self.view.streaming and self.view.streaming.thoughts)
        self.view.stop_response.click()
        self.wait(self.view.line.isEnabled)
        key = self.window.current
        self.window.switch_chat(0)
        self.wait(self.view.line.isEnabled)
        self.assertIsNone(self.view.transcript.findChild(Answer))
        self.window.switch_chat(key)
        self.wait(self.view.line.isEnabled)
        answer = self.view.transcript.findChild(Answer)
        self.assertIsNone(answer.body)
        self.assertEqual(answer.thoughts.toPlainText(), "Фрагмент")
        self.assertEqual(self.view.transcript.findChild(QLabel, "note").text(), "Ответ остановлен.")

    def test_all_chat_and_agent_fragments_stay_with_one_answer(self):
        call = {"function": {"name": "run_agent", "arguments": {"task": "Проверка"}}}
        rounds = iter([
            [{"message": {"thinking": "Часть "}},
             {"message": {"thinking": "1", "tool_calls": [call], "content": "Начинаю"}, "done": True}],
            [{"message": {"thinking": "Часть 2", "content": "Отчёт"}, "done": True}],
            [{"message": {"thinking": "Часть 3", "content": "Готово"}, "done": True}],
        ])
        stream = self.window.worker.stream

        def scripted(*args, agent=False):
            return stream._read(map(json.dumps, next(rounds)), agent=agent)

        with patch.object(stream, "request", side_effect=scripted):
            self.send()
            self.wait(self.view.line.isEnabled)
        expected = "Часть 1\n\nАгент\nЧасть 2\n\nЧасть 3"
        self.assertEqual(self.view.transcript.findChild(Answer).thoughts.toPlainText(), expected)
        core = self.window.worker.jarvis
        turn, = core.history.load(core.chat_id)
        self.assertEqual(turn.thinking, expected)
        self.assertEqual(turn.answer, "Готово")
        self.assertNotIn("Часть", str(core.conversation.messages))

    def test_stop_midstream_preserves_only_visible_text_and_next_message_works(self):
        self.first_chunk()
        self.view.stop_response.click()
        self.wait(self.view.line.isEnabled)
        self.assertFalse(self.server.resume.is_set())
        core = self.window.worker.jarvis
        self.assertEqual(core.transcript[-2:], [("assistant", "При"), ("note", "Ответ остановлен.")])
        self.assertEqual(core._chat_turns, 0)
        self.assertEqual(list(core.history.load(core.chat_id))[0].kind, "stopped")
        self.assertNotIn("Привет", str(core.conversation.messages))
        key = core.chat_id
        self.window.switch_chat(0)
        self.wait(self.view.line.isEnabled)
        self.window.switch_chat(key)
        self.wait(self.view.line.isEnabled)
        self.assertEqual(self.view.findChild(Answer).body.toPlainText(), "При")
        self.assertEqual(self.view.findChild(Answer).thoughts.toPlainText(), "Тестовое поле")
        self.server.resume.set()
        self.send()
        self.wait(self.view.line.isEnabled)
        self.assertEqual(core._chat_turns, 1)
        self.assertEqual(core.transcript[-1], ("assistant", "Привет, **мир**!"))

    def test_done_without_answer_shows_error_and_allows_next_question(self):
        self.server.parts = [{"message": {"thinking": "Начало"}}, {"message": {}, "done": True}]
        self.send()
        self.wait(self.view.line.isEnabled)
        self.assertIn("не вернула текст", self.view.findChild(Message, "error").toPlainText())
        self.close_window()
        self.start_window()
        answer = self.view.transcript.findChild(Answer)
        self.assertEqual(answer.thoughts.toPlainText(), "Начало")
        self.assertEqual(answer.body.objectName(), "error")
        self.assertEqual(self.window.worker.jarvis._chat_turns, 0)
        self.server.parts = [{"message": {"content": "Готово"}, "done": True}]
        self.send()
        self.wait(self.view.line.isEnabled)
        self.assertEqual(self.view.findChild(Message, "assistant").toPlainText(), "Готово")
        self.assertEqual(self.window.worker.jarvis._chat_turns, 1)

    def test_escape_before_first_token(self):
        self.server.before_headers = True
        self.send()
        self.wait(self.server.received.is_set)
        QTest.keyClick(self.window, Qt.Key.Key_Escape)
        self.wait(self.view.line.isEnabled)
        self.assertFalse(self.server.resume.is_set())
        self.assertFalse(self.view.findChildren(Message, "assistant"))
        self.assertEqual(self.view.transcript.findChild(QLabel, "note").text(), "Ответ остановлен.")

    def test_close_cancels_pending_http_request(self):
        self.server.before_headers = True
        self.send()
        self.wait(self.server.received.is_set)
        self.close_window()
        self.assertFalse(self.server.resume.is_set())
