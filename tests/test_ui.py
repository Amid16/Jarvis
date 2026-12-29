"""Проверки окна без реальных запросов к Ollama, микрофона и базы пользователя."""

import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog, QPushButton, QTextBrowser

from UI.ui import ChatView, Message
from ui import MainWindow
from ai.ollama import OllamaProvider


class ChatTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("memory.chat_history.HISTORY_PATH", folder / "chats.db"))
        self.enterContext(patch("memory.database.DATABASE_PATH", ":memory:"))
        self.embed = self.enterContext(patch("memory.embeddings.EmbeddingProvider.embed", return_value=[1.0]))
        self.extract = self.enterContext(patch("memory.decision.MemoryDecision.extract_facts", return_value=[]))
        self.original_chat = OllamaProvider.chat
        self.chat = self.enterContext(patch("ai.ollama.OllamaProvider.chat", return_value="**Ответ**"))
        self.addCleanup(self.close_window)
        self.start_window()

    def start_window(self):
        self.window = MainWindow()
        self.view = self.window.view
        self.window.show()
        self.wait_for(lambda: self.window.initialized)

    def wait_for(self, condition, attempts=200):
        for _ in range(attempts):
            QTest.qWait(10)
            if condition():
                return
        self.fail("Окно не завершило операцию")

    def close_window(self):
        self.window.close()
        self.wait_for(lambda: not self.window.thread.isRunning())

    def send(self, text):
        self.view.line.setPlainText(text)
        QTest.keyClick(self.view.line, Qt.Key.Key_Return)
        self.wait_for(self.view.line.isEnabled)

    def test_long_chat_loads_in_pages_without_losing_position(self):
        size = self.view.HISTORY_PAGE_SIZE
        messages = [("user" if i % 2 == 0 else "assistant", str(i)) for i in range(size * 2 + 8)]
        self.view.show_chat(messages)
        bar = self.view.scroll.verticalScrollBar()
        QTest.qWait(70)
        self.assertEqual(self.view.messages.count(), size + 1)
        self.assertEqual(bar.value(), bar.maximum())
        for remaining in (8, 0):
            bar.setValue(0)
            previous = bar.maximum()
            self.view.older_button.click()
            self.wait_for(lambda: bar.maximum() > previous)
            QTest.qWait(40)
            self.assertEqual(bar.maximum() - bar.value(), previous)
            self.assertEqual(len(self.view._earlier), remaining)
        self.assertIsNone(self.view.older_button)
        self.assertEqual(self.view.messages.count(), len(messages))
        for index, (_, text) in enumerate(messages):
            widget = self.view.messages.itemAt(index).widget()
            self.assertEqual(widget.findChild(Message).toPlainText(), text)
        self.view.show_chat([])
        self.assertEqual(self.view.messages.count(), 0)

    def test_composer_and_copy(self):
        self.assertIsInstance(self.window.centralWidget(), ChatView)
        self.assertFalse(self.view.send.isEnabled())
        self.view.line.setPlainText("Вопрос")
        self.view.line.moveCursor(self.view.line.textCursor().MoveOperation.End)
        QTest.keyClick(self.view.line, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(self.view.line.toPlainText(), "Вопрос\n")
        self.chat.assert_not_called()
        self.view.send.click()
        self.wait_for(self.view.line.isEnabled)
        self.assertTrue(self.view.scroll.isVisible())
        self.assertFalse(self.view.heading.isVisible())
        self.assertEqual(self.view.findChild(Message, "assistant").toPlainText(), "Ответ")
        self.view.transcript.findChild(QPushButton).click()
        self.assertEqual(self.app.clipboard().text(), "**Ответ**")

    @patch("UI.ui.QDesktopServices.openUrl")
    def test_source_links_require_a_click_and_a_web_url(self, open_url):
        link = "https://docs.python.org/3/"
        self.chat.return_value = f"[Документация]({link})"
        self.send("Найди документацию Python")
        message = self.view.findChild(Message, "assistant")
        open_url.assert_not_called()
        for target in ["file:///tmp/example", "javascript:void(0)", "/go/test", "https://user@host/"]:
            message.anchorClicked.emit(QUrl(target))
        open_url.assert_not_called()
        cursor = message.document().find("Доку")
        self.wait_for(lambda: message.anchorAt(message.cursorRect(cursor).center()) == link)
        QTest.mouseClick(message.viewport(), Qt.MouseButton.LeftButton, pos=message.cursorRect(cursor).center())
        open_url.assert_called_once_with(QUrl(link))

    def test_real_browser_survives_separate_qt_slots(self):
        try:
            from playwright.sync_api import BrowserType
        except ImportError:
            self.skipTest("Нужен Playwright")
        executable = shutil.which("chromium")
        if not executable:
            self.skipTest("Нужен Chromium в PATH")
        launch = BrowserType.launch_persistent_context
        launches = []

        def local_site(engine, folder, **kwargs):
            launches.append(folder)
            context = launch(engine, folder, headless=True, executable_path=executable)
            context.route("**/*", lambda route: route.fulfill(
                content_type="text/html", body="<h1>Library</h1>"))
            context.pages[0].goto("https://library.test/")
            return context

        provider = self.window.worker.jarvis.provider
        self.chat.side_effect = lambda *args, **kwargs: self.original_chat(provider, *args, **kwargs)
        folder = self.enterContext(TemporaryDirectory())
        panel = self.view.browser_panel
        with patch("tools.browser.profile_path", return_value=Path(folder)), \
                patch.object(BrowserType, "launch_persistent_context", local_site), \
                patch.object(provider, "_request", return_value={"message": {"content": "Ответ"}}) as request:
            self.view.browser.click()
            self.wait_for(self.view.line.isEnabled, 1500)
            self.assertTrue(self.view.read_tab.isChecked())
            for question in ("Что открыто?", "Что здесь написано?"):
                self.view.line.setPlainText(question)
                self.view.send.click()
                self.wait_for(panel.allow.isVisible, 800)
                self.assertIn("https://library.test", panel.question.toPlainText())
                panel.allow.click()
                self.wait_for(self.view.line.isEnabled, 800)
                self.assertIn("Library", request.call_args.args[0][-1]["content"])
            self.assertEqual(request.call_count, 2)
            self.assertEqual(len(launches), 1)
        self.close_window()

    def test_worker_failure_does_not_close_chat(self):
        with patch.object(self.window.worker.browser, "finish_turn", side_effect=RuntimeError("private")):
            self.send("Тест")
        message = self.view.findChild(Message, "error").toPlainText()
        self.assertIn("RuntimeError", message)
        self.assertNotIn("private", message)
        self.send("Продолжим")
        self.assertTrue(self.window.isVisible())

    def test_browser_button_attaches_tab_until_disabled_or_chat_switch(self):
        worker = self.window.worker
        states = []

        def answer(*args, **kwargs):
            states.append(worker.jarvis.provider.read_tab)
            return "Ответ"

        self.chat.side_effect = answer
        with patch.object(worker.browser, "open_manual"):
            self.view.browser.click()
            self.wait_for(self.view.line.isEnabled)
        self.assertTrue(self.view.read_tab.isVisible())
        self.send("Сколько здесь ссылок?")
        self.send("Реши задачу по материалам")
        self.view.read_tab.click()
        self.send("Обычный чат")
        self.assertEqual(states, [True, True, False])
        self.view.read_tab.click()
        self.view.new_chat.click()
        self.wait_for(self.view.line.isEnabled)
        self.assertFalse(self.view.read_tab.isChecked())

    def test_browser_manual_start_and_handoff_do_not_block_ui(self):
        panel = self.view.browser_panel
        worker = self.window.worker
        with patch.object(worker.browser, "open_manual") as show:
            self.view.browser.click()
            self.wait_for(self.view.line.isEnabled)
            show.assert_called_once()
            self.chat.assert_not_called()
        self.assertTrue(panel.isVisible())
        self.assertFalse(panel.allow.isVisible())

        def chat(*args, **kwargs):
            worker.gate.wait("Разрешить сайт?")
            worker.gate.wait("Войдите на сайте", login=True)
            return "Готово"

        self.chat.side_effect = chat
        self.view.line.setPlainText("Прочитай страницу")
        self.view.send.click()
        self.wait_for(panel.allow.isVisible)
        self.assertIn("Разрешить сайт", panel.question.toPlainText())
        panel.allow.click()
        self.wait_for(lambda: panel.allow.isVisible() and panel.allow.text() == "Вернуть JARVIS")
        self.assertFalse(self.view.line.isEnabled())
        panel.allow.click()
        self.wait_for(self.view.line.isEnabled)
        self.assertFalse(panel.running)
        self.assertEqual(self.view.findChild(Message, "assistant").toPlainText(), "Готово")

    def test_close_wakes_browser_wait(self):
        gate = self.window.worker.gate
        self.chat.side_effect = lambda *a, **kw: gate.wait("Войдите", login=True)
        self.view.line.setPlainText("Открой сайт")
        self.view.send.click()
        self.wait_for(self.view.browser_panel.allow.isVisible)
        self.close_window()
        self.assertTrue(gate.cancelled)

    def test_history_and_context(self):
        self.send("Первый вопрос")
        self.view.line.setPlainText("черновик")
        self.view.new_chat.click()
        self.wait_for(self.view.line.isEnabled)
        self.assertTrue(self.view.heading.isVisible())
        self.send("Второй вопрос")
        self.assertNotIn("Первый вопрос", str(self.chat.call_args))
        self.view.search.setText("первый")
        self.wait_for(lambda: self.view.history.count() == 1)
        rect = self.view.history.visualItemRect(self.view.history.item(0))
        QTest.mouseClick(self.view.history.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
        self.wait_for(self.view.line.isEnabled)
        self.assertEqual(self.view.line.toPlainText(), "черновик")
        self.send("Продолжи")
        self.assertIn("Первый вопрос", str(self.chat.call_args))
        self.assertNotIn("Второй вопрос", str(self.chat.call_args))

    def test_restart_restores_selection_messages_and_search(self):
        self.send("Первый вопрос")
        first = self.window.current
        self.view.new_chat.click()
        self.wait_for(self.view.line.isEnabled)
        self.chat.return_value = "Содержимое второго диалога"
        self.send("Второй вопрос")
        self.window.switch_chat(first)
        self.wait_for(self.view.line.isEnabled)
        self.view.line.setPlainText("неотправленный текст")
        self.close_window()
        self.start_window()
        self.wait_for(lambda: self.view.history.count() == 2)
        self.assertEqual(self.window.current, first)
        self.assertEqual(self.view.line.toPlainText(), "")
        self.assertEqual(self.view.findChild(Message, "user").toPlainText(), "Первый вопрос")
        self.assertEqual(self.view.findChild(Message, "assistant").toPlainText(), "Ответ")
        self.assertEqual(self.chat.call_count, 2)
        self.view.search.setText("СОДЕРЖИМОЕ")
        self.wait_for(lambda: self.view.history.count() == 1)
        self.assertEqual(self.view.history.item(0).text(), "Второй вопрос")
        self.send("Продолжи")
        self.assertIn("Первый вопрос", str(self.chat.call_args))
        self.assertNotIn("Второй вопрос", str(self.chat.call_args))

    def test_memory(self):
        self.send("запомни: Тестовый факт")
        self.view.memory.click()
        self.wait_for(lambda: self.view.findChild(QDialog) is not None)
        dialog = self.view.findChild(QDialog)
        self.assertIn("Тестовый факт", dialog.findChild(QTextBrowser).toPlainText())
        dialog.close()
        self.chat.assert_not_called()

    def test_background_memory_waits_for_four_user_messages(self):
        self.extract.return_value = ["Пользователь изучает Python"]
        self.send("Я изучаю Python")
        self.send("Что такое цикл?")
        self.send("Покажи пример")
        self.close_window()
        self.extract.assert_not_called()
        self.embed.assert_not_called()
        self.start_window()
        self.send("Продолжай")
        self.wait_for(lambda: self.extract.called)
        self.send("Спасибо")
        self.close_window()
        self.extract.assert_called_once()
        dialog = self.extract.call_args.args[0].splitlines()
        self.assertEqual(len(dialog), 8)
        self.assertEqual(dialog[0], "User: Я изучаю Python")
        self.assertEqual(dialog[-2], "User: Продолжай")
        self.assertTrue(self.embed.called)
        self.assertNotIn("Пользователь изучает Python", str(self.chat.call_args.args[0]))

    def test_dictation_inserts_text_without_sending(self):
        with patch("core.jarvis.Jarvis.start_listening"), \
             patch("core.jarvis.Jarvis.stop_listening", return_value="Тест"):
            self.view.mic.click()
            self.wait_for(lambda: self.window.recording)
            self.assertFalse(self.view.send.isEnabled())
            self.view.mic.click()
            self.wait_for(self.view.line.isEnabled)
        self.assertEqual(self.view.line.toPlainText(), "Тест")
        self.chat.assert_not_called()

    def test_narrow_window_and_long_answer(self):
        self.window.resize(660, 510)
        self.chat.return_value = "```python\n" + "пример " * 220 + "\n```"
        self.send("Тест")
        self.assertTrue(self.view.sidebar.isHidden())
        self.view.expand.click()
        self.assertTrue(self.view.sidebar.isVisible())
        bar = self.view.scroll.verticalScrollBar()
        self.wait_for(lambda: bar.maximum() > 0 and bar.value() == bar.maximum())
        self.assertEqual(self.view.findChild(Message, "assistant").horizontalScrollBar().maximum(), 0)


if __name__ == "__main__":
    unittest.main()
