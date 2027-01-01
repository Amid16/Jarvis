"""Проверки окна без реальных запросов к Ollama, микрофона и базы пользователя."""

import os
import sqlite3
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QMimeData, QSettings, Qt, QUrl
from PyQt6.QtGui import QImage
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog, QLabel, QPushButton, QTextBrowser

from UI.attachments import ImageStrip
from UI.ui import ChatView, Message
from UI.browser_view import QWebEngineView
from ui import MainWindow
from ai.ollama import OllamaProvider


class ChatTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["jarvis-tests"])

    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        settings = self.enterContext(patch("UI.ui.QSettings"))
        settings.Status = QSettings.Status
        settings.side_effect = lambda *_: QSettings(str(folder / "ui.ini"), QSettings.Format.IniFormat)
        if QWebEngineView is not None:
            from UI.browser_view import QWebEngineProfile
            self.enterContext(patch("UI.browser_view.create_profile", QWebEngineProfile))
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
        self.wait_for(lambda: not self.window.thread.isRunning() and not self.window.isVisible())

    def send(self, text):
        self.view.line.setPlainText(text)
        QTest.keyClick(self.view.line, Qt.Key.Key_Return)
        self.wait_for(self.view.line.isEnabled)

    def request_terminal(self):
        provider = self.window.worker.jarvis.provider
        self.chat.side_effect = lambda *a, **kw: provider._run_tool({
            "function": {"name": "run_command", "arguments": {"command": "ver"}}
        })
        self.view.line.setPlainText("Проверь версию ОС")
        self.view.send.click()
        self.wait_for(lambda: self.window.command_dialog is not None)
        return self.window.command_dialog

    def test_app_launch_requires_confirmation_in_chat(self):
        provider = self.window.worker.jarvis.provider
        self.chat.side_effect = lambda *a, **kw: provider._run_tool({
            "function": {"name": "open_app", "arguments": {"app": "notepad"}}
        })
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        exe = root / "notepad.exe"
        exe.touch()
        with patch("tools.apps.WINDOWS", True), patch("tools.apps._system_dir", return_value=root), \
             patch("tools.apps.subprocess.Popen") as launch:
            self.view.line.setPlainText("Открой Блокнот")
            self.view.send.click()
            self.wait_for(lambda: self.window.command_dialog is not None)
            box = self.window.command_dialog
            self.assertIn(str(exe), box.text())
            launch.assert_not_called()
            next(b for b in box.buttons() if b.text() == "Запустить один раз").click()
            self.wait_for(self.view.line.isEnabled)
            launch.assert_called_once()
            self.assertIsNone(self.window.command_dialog)

    def test_terminal_approval_in_window(self):
        with patch("tools.terminal._execute", return_value="Подтверждённый результат") as execute:
            box = self.request_terminal()
            self.assertIn("Команда: ver", box.text())
            self.assertEqual(box.defaultButton().text(), "Отклонить")
            execute.assert_not_called()
            next(b for b in box.buttons() if b.text() == "Запустить один раз").click()
            self.wait_for(self.view.line.isEnabled)
            execute.assert_called_once()
            self.assertIsNone(self.window.command_dialog)

    def test_terminal_reject_and_stop_never_launch(self):
        with patch("tools.terminal._execute") as execute:
            self.request_terminal().defaultButton().click()
            self.wait_for(self.view.line.isEnabled)
            self.window.worker.jarvis.provider.commands_left = 3
            self.request_terminal()
            self.view.stop_response.click()
            self.wait_for(self.view.line.isEnabled)
            self.assertIsNone(self.window.command_dialog)
            execute.assert_not_called()

    def test_terminal_close_releases_worker(self):
        with patch("tools.terminal._execute") as execute:
            self.request_terminal()
            self.close_window()
            execute.assert_not_called()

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
            self.wait_for(lambda previous=previous: bar.maximum() > previous)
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

    def test_theme_menu_changes_current_chat_and_persists_on_restart(self):
        view = self.view
        self.window.resize(1160, 680)
        self.wait_for(view.options.isVisible)
        self.assertFalse(view.light_theme.isCheckable())
        self.assertEqual(view.light_theme.text(), "Светлая тема")
        self.chat.return_value = "Ответ\n\n```python\nprint(7)\n```"
        self.send("Пример")
        view.line.setPlainText("Черновик")
        answer = view.transcript.findChild(Message, "assistant")
        before = answer.toPlainText()
        dark_style = view.styleSheet()
        dark_icon = view.options.icon().cacheKey()
        dark_code = answer.code_blocks[0].blockFormat().background().color()
        view.options.click()
        self.wait_for(lambda: self.app.activePopupWidget() is not None)
        menu = self.app.activePopupWidget()
        self.assertIn(view.light_theme, menu.actions())
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(view.light_theme).center())
        self.wait_for(lambda: view.light_theme.text() == "Тёмная тема")
        light_style = view.styleSheet()
        self.assertNotEqual(light_style, dark_style)
        self.assertIsNone(self.app.activeModalWidget())
        self.assertNotEqual(view.options.icon().cacheKey(), dark_icon)
        self.assertGreater(answer.code_blocks[0].blockFormat().background().color().lightness(),
                           dark_code.lightness())
        self.assertEqual(view.line.toPlainText(), "Черновик")
        self.assertEqual(answer.toPlainText(), before)
        self.assertIs(answer, view.transcript.findChild(Message, "assistant"))
        self.close_window()
        self.start_window()
        self.assertEqual(self.view.light_theme.text(), "Тёмная тема")
        self.assertEqual(self.view.styleSheet(), light_style)
        self.view.light_theme.trigger()
        self.assertEqual(self.view.light_theme.text(), "Светлая тема")
        self.assertEqual(self.view.styleSheet(), dark_style)
        self.close_window()
        self.start_window()
        self.assertEqual(self.view.light_theme.text(), "Светлая тема")
        self.assertEqual(self.view.styleSheet(), dark_style)

    @unittest.skipIf(QWebEngineView is None, "Нужен PyQt6-WebEngine")
    def test_theme_keeps_browser_tabs_and_pending_permission(self):
        view = self.view
        view.browser.click()
        self.wait_for(view.line.isEnabled)
        view.web.add_blank()
        current = view.web.active()
        view.web.address.setText("https://library.test/books")
        panel = view.browser_panel
        gate = self.window.worker.gate

        def ask(*args, **kwargs):
            gate.wait("Разрешить чтение?")
            return "Готово"

        self.chat.side_effect = ask
        view.line.setPlainText("Прочитай")
        view.send.click()
        self.wait_for(panel.allow.isVisible)
        ticket = panel.ticket
        widgets = (view.web, panel, view.preview)
        styles = [widget.styleSheet() for widget in widgets]
        view.light_theme.trigger()
        for widget, old_style in zip(widgets, styles, strict=True):
            self.assertNotEqual(widget.styleSheet(), old_style)
        self.assertIs(view.web.active(), current)
        self.assertEqual(view.web.address.text(), "https://library.test/books")
        self.assertEqual(view.web.tabs.count(), 2)
        self.assertTrue(view.read_tab.isChecked())
        self.assertEqual(panel.ticket, ticket)
        self.assertTrue(panel.allow.isVisible())
        self.assertFalse(view.line.isEnabled())
        panel.allow.click()
        self.wait_for(view.line.isEnabled)
        self.assertEqual(view.transcript.findChild(Message, "assistant").toPlainText(), "Готово")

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

    def test_source_links_require_a_click_and_a_web_url(self):
        open_url = self.enterContext(patch.object(self.view.web, "open_url"))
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

    def test_long_status_and_title_fit_their_actual_width(self):
        self.window.resize(660, 510)
        self.view.expand.click()
        self.view.set_status("Жду подтверждения действия в браузере")
        self.view.append_message("user", "Очень длинное название " * 10)
        # Ответ на запрос списка чатов может прийти уже после первой реплики.
        self.view.show_history([], 0)
        for label in (self.view.status, self.view.title):
            self.wait_for(lambda label=label: label.text().endswith("…"))
            self.assertLessEqual(label.fontMetrics().horizontalAdvance(label.text()), label.width())
            self.assertGreater(len(label.toolTip()), len(label.text()))

    @unittest.skipIf(QWebEngineView is None, "Нужен PyQt6-WebEngine")
    def test_browser_shortcuts_preview_and_full_width(self):
        view = self.view
        self.window.resize(1200, 700)
        modifiers = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
        QTest.keyClick(view.line, Qt.Key.Key_B, modifiers)
        self.wait_for(lambda: view.web.isVisible() and view.line.isEnabled())
        web = view.web
        first = web.active()
        self.assertTrue(view.sidebar.isVisible())
        self.assertTrue(web.tab_row.isHidden())
        view.splitter.setSizes([420, 510])
        sizes = view.splitter.sizes()
        web.maximize_button.click()
        self.wait_for(view.chat_column.isHidden)
        self.assertFalse(view.sidebar.isVisible())
        self.assertIs(web.active(), first)
        web.maximize_button.click()
        self.wait_for(view.chat_column.isVisible)
        self.assertEqual(view.splitter.sizes(), sizes)

        web.minimize_button.click()
        self.wait_for(view.preview.isVisible)
        self.assertTrue(web.isHidden())
        self.assertTrue(view.read_tab.isChecked())
        self.assertFalse(view.preview.picture.pixmap().isNull())
        self.assertIs(view.preview.window(), self.window)
        QTest.mouseClick(view.preview, Qt.MouseButton.LeftButton)
        self.wait_for(web.isVisible)
        self.assertTrue(view.preview.isHidden())
        self.assertIs(web.active(), first)
        self.assertEqual(view.splitter.sizes(), sizes)
        QTest.keyClick(web.address, Qt.Key.Key_Backslash, Qt.KeyboardModifier.ControlModifier)
        self.wait_for(web.isHidden)
        self.assertTrue(view.chat_column.isVisible())
        self.assertFalse(view.read_tab.isChecked())

    @unittest.skipIf(QWebEngineView is None, "Нужен PyQt6-WebEngine")
    def test_compact_browser_tab_and_zoom_menus(self):
        self.view.browser.click()
        self.wait_for(self.view.line.isEnabled)
        web = self.view.web
        first = web.active()

        def choose(button, name):
            button.click()
            self.wait_for(web.menu.isVisible)
            item = next(a for a in web.menu.actions() if a.text().startswith(name))
            QTest.mouseClick(web.menu, Qt.MouseButton.LeftButton, pos=web.menu.actionGeometry(item).center())
            self.wait_for(web.menu.isHidden)

        choose(web.tab_list, "Новая вкладка\t")
        self.assertTrue(web.tab_row.isVisible())
        self.assertIsNot(first, web.active())
        choose(web.more, "Увеличить")
        self.assertAlmostEqual(web.active().zoomFactor(), 1.1)
        choose(web.more, "Сбросить масштаб")
        self.assertAlmostEqual(web.active().zoomFactor(), 1.0)
        QTest.keyClick(web.address, Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier)
        self.wait_for(lambda: web.active() is first)
        choose(web.tab_list, "Закрыть вкладку")
        self.assertTrue(web.tab_row.isHidden())
        self.assertEqual(web.tabs.count(), 1)

    @unittest.skipIf(QWebEngineView is None, "Нужен PyQt6-WebEngine")
    def test_minimized_tab_reopens_before_permission_and_steps_are_inline(self):
        view = self.view
        panel = view.browser_panel
        gate = self.window.worker.gate
        view.browser.click()
        self.wait_for(view.line.isEnabled)
        tab = view.web.active()
        view.web.minimize_button.click()
        self.assertTrue(view.preview.isVisible())
        seen = []

        def chat(*args, **kwargs):
            seen.append(self.window.worker.jarvis.provider.read_tab)
            gate.wait("Разрешить доступ на время этого ответа?")
            gate.report("active", "Читаю страницу · https://library.test", 0)
            return "Готово"

        self.chat.side_effect = chat
        view.line.setPlainText("Что на странице?")
        view.send.click()
        self.wait_for(panel.allow.isVisible)
        self.assertEqual(seen, [True])
        self.assertIs(tab, view.web.active())
        self.assertTrue(view.web.isVisible())
        self.assertTrue(view.preview.isHidden())
        self.assertFalse(view.web.maximize_button.isEnabled())
        self.assertFalse(view.web.minimize_button.isEnabled())
        panel.allow.click()
        self.wait_for(view.line.isEnabled)
        self.assertTrue(panel.isHidden())
        self.assertEqual(view.messages.count(), 3)
        steps = view.messages.itemAt(1).widget()
        label = steps.findChild(QLabel)
        self.assertTrue(label.isHidden())
        steps.findChild(QPushButton).click()
        self.wait_for(label.isVisible)
        self.assertIn("library.test", label.text())
        self.assertNotIn("Разрешить", label.text())

    @unittest.skipIf(QWebEngineView is None, "Нужен PyQt6-WebEngine")
    def test_real_browser_survives_separate_qt_slots(self):
        from UI.browser_view import WebPage
        provider = self.window.worker.jarvis.provider
        self.chat.side_effect = lambda *args, **kwargs: self.original_chat(provider, *args, **kwargs)
        panel, web = self.view.browser_panel, self.view.web
        with patch.object(WebPage, "acceptNavigationRequest", return_value=True), \
                patch.object(provider, "_request", return_value={"message": {"content": "Ответ"}}) as request:
            self.view.browser.click()
            self.wait_for(self.view.line.isEnabled, 1500)
            self.assertTrue(self.view.read_tab.isChecked())
            self.assertTrue(web.isVisible())
            self.assertIs(web.active().window(), self.window)
            self.assertTrue(self.view.chat_column.isVisible())
            first = web.active()
            for index, question in enumerate(("Что открыто?", "Что здесь написано?")):
                if index:
                    web.add.click()
                done = []
                web.active().loadFinished.connect(done.append)
                web.active().setHtml(f"<h1>Library {index}</h1>", QUrl("https://library.test/"))
                self.wait_for(lambda done=done: done)
                self.view.line.setPlainText(question)
                self.view.send.click()
                self.wait_for(panel.allow.isVisible, 800)
                self.assertIn("https://library.test", panel.question.toPlainText())
                panel.allow.click()
                self.wait_for(self.view.line.isEnabled, 800)
                snapshot = next(msg for msg in request.call_args.args[0] if msg.get("tool_name") == "browser")
                self.assertIn(f"Library {index}", snapshot["content"])
            self.assertEqual(request.call_count, 2)
            web.tabs.setCurrentIndex(0)
            self.assertIs(web.active(), first)
            web.hide_button.click()
            self.assertTrue(web.isHidden())
            self.assertFalse(self.view.read_tab.isChecked())
            self.view.browser.click()
            self.wait_for(self.view.line.isEnabled)
            self.assertIs(web.active(), first)
            web.close_tab(0)
            self.assertEqual(web.tabs.count(), 1)
            web.close_tab(0)
            self.assertTrue(web.isHidden())

    @unittest.skipIf(QWebEngineView is None, "Нужен PyQt6-WebEngine")
    def test_address_bar_and_splitter(self):
        self.window.resize(1100, 680)
        self.view.browser.click()
        self.wait_for(self.view.line.isEnabled)
        web = self.view.web
        with patch.object(web.active(), "setUrl") as navigate:
            web.address.setText("books.test/catalog")
            QTest.keyClick(web.address, Qt.Key.Key_Return)
            navigate.assert_called_once_with(QUrl("https://books.test/catalog"))
        self.view.splitter.setSizes([430, 620])
        self.assertGreater(web.width(), self.view.chat_column.width())
        self.window.resize(670, 520)
        self.wait_for(lambda: self.window.width() == 670)
        self.assertTrue(self.view.sidebar.isHidden())
        self.assertTrue(self.view.line.isVisible())
        self.assertTrue(web.address.isVisible())
        self.assertGreater(web.address.width(), 100)
        self.chat.assert_not_called()

    def test_missing_engine_keeps_chat_available(self):
        with patch("UI.browser_view.QWebEngineView", None):
            self.view.browser.click()
            self.wait_for(self.view.line.isEnabled)
            self.assertIn("PyQt6-WebEngine", self.view.browser_panel.step.text())
            self.assertTrue(self.view.web.isHidden())
            self.send("Привет")
            self.assertTrue(self.view.line.isEnabled())

    @unittest.skipIf(QWebEngineView is None, "Нужен PyQt6-WebEngine")
    def test_hiding_browser_cancels_pending_permission(self):
        self.view.browser.click()
        self.wait_for(self.view.line.isEnabled)
        self.chat.side_effect = lambda *a, **kw: self.window.worker.gate.wait("Разрешить?")
        self.view.line.setPlainText("Что на странице?")
        self.view.send.click()
        self.wait_for(self.view.browser_panel.allow.isVisible)
        self.view.web.hide_button.click()
        self.wait_for(self.view.line.isEnabled)
        self.assertTrue(self.window.worker.gate.cancelled)
        self.assertFalse(self.view.web.isVisible())
        self.assertFalse(self.view.read_tab.isChecked())

    def test_worker_failure_does_not_close_chat(self):
        with patch.object(self.window.worker.browser, "finish_turn", side_effect=RuntimeError("private")):
            self.send("Тест")
        message = self.view.findChild(Message, "error").toPlainText()
        self.assertIn("RuntimeError", message)
        self.assertNotIn("private", message)
        self.send("Продолжим")
        self.assertTrue(self.window.isVisible())

    @unittest.skipIf(QWebEngineView is None, "Нужен PyQt6-WebEngine")
    def test_browser_button_attaches_tab_until_disabled_or_chat_switch(self):
        worker = self.window.worker
        states = []

        def answer(*args, **kwargs):
            states.append(worker.jarvis.provider.read_tab)
            return "Ответ"

        self.chat.side_effect = answer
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

    @unittest.skipIf(QWebEngineView is None, "Нужен PyQt6-WebEngine")
    def test_browser_manual_start_and_handoff_do_not_block_ui(self):
        panel = self.view.browser_panel
        worker = self.window.worker
        with patch.object(worker.browser, "open_manual", wraps=worker.browser.open_manual) as show:
            self.view.browser.click()
            self.wait_for(self.view.line.isEnabled)
            show.assert_called_once()
            self.chat.assert_not_called()
        self.assertTrue(self.view.web.isVisible())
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

    def test_close_with_disconnected_microphone_still_closes_databases(self):
        with patch.dict(sys.modules, {"sounddevice": Mock(), "faster_whisper": Mock()}):
            from voice.stt import SpeechToText
        recorder = SpeechToText.__new__(SpeechToText)
        stream = recorder._stream = Mock()
        recorder._frames = [b"test"]
        stream.stop.side_effect = OSError("Микрофон отключён")
        core = self.window.worker.jarvis
        core._stt = recorder
        self.close_window()
        stream.close.assert_called_once_with()
        self.assertFalse(recorder.recording)
        self.assertEqual(recorder._frames, [])
        for db in (core.history.db, core.memory.database.connection):
            with self.assertRaises(sqlite3.ProgrammingError):
                db.execute("SELECT 1")

    def test_close_wakes_browser_wait(self):
        gate = self.window.worker.gate
        self.chat.side_effect = lambda *a, **kw: gate.wait("Войдите", login=True)
        self.view.line.setPlainText("Открой сайт")
        self.view.send.click()
        self.wait_for(self.view.browser_panel.allow.isVisible)
        self.close_window()
        self.assertTrue(gate.cancelled)

    def test_image_preview_removal_drafts_and_history_after_restart(self):
        self.send("Чат с картинкой")
        first = self.window.current
        image = QImage(180, 90, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.blue)
        self.view.add_images([image])
        data = self.view.attachments.images
        self.view.light_theme.trigger()
        self.assertEqual(self.view.attachments.images, data)
        self.view.attachments.findChild(QPushButton, "thumbnail").click()
        self.wait_for(lambda: isinstance(self.app.activeModalWidget(), QDialog))
        self.app.activeModalWidget().reject()
        self.view.attachments.findChild(QPushButton, "removeImage").click()
        self.assertFalse(self.view.attachments.images)
        self.assertFalse(self.view.send.isEnabled())
        self.view.line.setPlainText("Какой цвет?")
        self.view.add_images([image])
        self.view.new_chat.click()
        self.wait_for(self.view.line.isEnabled)
        self.assertFalse(self.view.attachments.images)
        self.send("Другой чат")
        self.assertNotIn("images", self.chat.call_args.args[0][-1])
        self.window.switch_chat(first)
        self.wait_for(self.view.line.isEnabled)
        self.assertEqual(self.view.line.toPlainText(), "Какой цвет?")
        self.assertEqual(self.view.attachments.images, data)
        self.view.send.click()
        self.wait_for(self.view.line.isEnabled)
        self.assertEqual(self.view.transcript.findChild(ImageStrip).images, data)
        self.close_window()
        self.start_window()
        self.assertEqual(self.view.transcript.findChild(ImageStrip).images, data)
        self.assertFalse(self.view.attachments.images)
        self.assertFalse(self.view.send.isEnabled())
        self.view.transcript.findChild(ImageStrip).findChild(QPushButton, "thumbnail").click()
        self.wait_for(lambda: isinstance(self.app.activeModalWidget(), QDialog))
        self.app.activeModalWidget().findChild(QPushButton, "suggestion").click()
        self.assertEqual(self.view.attachments.images, data)
        self.assertTrue(self.view.send.isEnabled())

    def test_invalid_images_and_excess_files_keep_original_draft(self):
        self.view.line.setPlainText("Черновик")
        image = QImage(20, 20, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.blue)
        self.view.add_images([image])
        original = self.view.attachments.images
        with TemporaryDirectory() as folder, patch.object(self.view, "warn") as warn:
            path = Path(folder) / "broken.png"
            path.write_bytes(b"not an image")
            self.view.add_images([str(path)])
            self.view.add_images([image] * 3)
            self.assertEqual(warn.call_count, 2)
        self.assertEqual(self.view.attachments.images, original)
        self.assertEqual(self.view.line.toPlainText(), "Черновик")

    def test_paste_text_and_local_file_and_keep_workspace_tool(self):
        source = QMimeData()
        source.setText("Вопрос")
        self.view.line.insertFromMimeData(source)
        self.assertEqual(self.view.line.toPlainText(), "Вопрос")
        with TemporaryDirectory() as folder:
            name = str(Path(folder) / "пример.png")
            image = QImage(40, 90, QImage.Format.Format_RGB32)
            image.fill(Qt.GlobalColor.red)
            self.assertTrue(image.save(name))
            source.setUrls([QUrl.fromLocalFile(name)])
            self.view.line.insertFromMimeData(source)
            self.assertEqual(len(self.view.attachments.images), 1)
            self.assertEqual(self.view.line.toPlainText(), "Вопрос")
            with patch("ui.WORKSPACE_DIR", folder), patch.object(self.view, "choose_image", return_value=name):
                self.view.workspace_image.trigger()
            self.assertIn("«пример.png»", self.view.line.toPlainText())
            self.assertEqual(len(self.view.attachments.images), 1)

    def test_chat_folders_pin_and_search(self):
        self.send("Первый")
        first = self.window.current
        self.view.new_chat.click()
        self.wait_for(self.view.line.isEnabled)
        self.send("Второй")
        history = self.view.history
        self.wait_for(lambda: history.count() == 2)
        with patch("UI.history.QInputDialog.getText", return_value=("Работа", True)):
            self.view.new_folder.click()
        self.wait_for(lambda: bool(history.folders))
        folder = next(iter(history.folders))
        self.window.organize("move", first, folder)
        self.wait_for(lambda: history.count() == 4 and history.item(1).text() == "Первый")
        self.window.organize("pin", first, True)
        self.wait_for(lambda: history.item(1).data(Qt.ItemDataRole.UserRole + 1) == "pin")
        history.activate(history.item(0))
        self.assertTrue(history.item(1).isHidden())
        self.view.search.setText("первый")
        self.wait_for(lambda: history.count() == 2)
        self.assertFalse(history.item(1).isHidden())
        self.assertEqual(history.item(1).text(), "Первый")
        history.activate(history.item(1))
        self.wait_for(lambda: self.window.current == first)
        self.assertEqual(self.view.findChild(Message, "user").toPlainText(), "Первый")

    def test_context_menu_moves_chat_and_removes_only_folder(self):
        from PyQt6.QtWidgets import QMenu, QMessageBox
        self.send("Проект")
        history = self.view.history
        self.wait_for(lambda: history.count() == 1)

        def choose_new_folder(menu, pos):
            menu.actions()[1].menu().actions()[-1].trigger()

        with patch.object(QMenu, "exec", choose_new_folder), patch(
            "UI.history.QInputDialog.getText", return_value=("Работа", True)
        ):
            history.context_menu(history.visualItemRect(history.item(0)).center())
        self.wait_for(lambda: history.count() == 2)
        self.assertIn("Работа", history.item(0).text())
        with patch.object(QMenu, "exec", lambda menu, pos: menu.actions()[-1].trigger()), patch.object(
            QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes
        ):
            history.context_menu(history.visualItemRect(history.item(0)).center())
        self.wait_for(lambda: history.count() == 1)
        self.assertEqual(history.item(0).text(), "Проект")
        self.assertTrue(self.window.current)

    def test_delete_chat_requires_confirmation_and_clears_draft(self):
        from PyQt6.QtWidgets import QMessageBox
        self.send("Удалить меня")
        key = self.window.current
        self.view.line.setPlainText("Черновик")
        history = self.view.history
        self.wait_for(lambda: history.count() == 1)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            QTest.keyClick(history, Qt.Key.Key_Delete)
        self.assertEqual(self.window.current, key)
        self.assertTrue(history.isEnabled())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            QTest.keyClick(history, Qt.Key.Key_Delete)
        self.wait_for(lambda: history.count() == 0)
        self.assertFalse(self.window.current)
        self.assertTrue(self.view.heading.isVisible())
        self.assertEqual(self.view.line.toPlainText(), "")
        self.assertNotIn(key, self.window.drafts)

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

    def test_voice_chat_answers_out_loud_and_listens_again(self):
        core = self.window.worker.jarvis
        with patch.object(core, "listen_phrase", side_effect=["Первый", "Второй", "Стоп."]) as listen, \
             patch.object(core, "speak") as speak:
            self.view.voice.click()
            self.wait_for(lambda: listen.call_count == 3 and self.view.line.isEnabled())
        self.assertEqual(self.chat.call_count, 2)
        self.assertEqual([call.args[0] for call in speak.call_args_list], ["Ответ"] * 2)
        self.assertEqual([t.question for t in core.history.load(self.window.current)], ["Первый", "Второй"])
        self.assertFalse(self.view.voice.isChecked())
        self.assertTrue(self.view.findChild(Message, "assistant"))

    def test_wake_word_rejects_background_and_keeps_draft(self):
        core = self.window.worker.jarvis
        self.view.line.setPlainText("Черновик")
        with patch.object(core, "listen_phrase", side_effect=["Не обращай внимания", "Джарвис, Привет", "Стоп"]) as listen, \
             patch.object(core, "speak") as speak:
            self.view.wake.setChecked(True)
            self.assertFalse(self.view.voice.isEnabled())
            self.assertEqual(self.view.line.toPlainText(), "Черновик")
            self.assertFalse(listen.called)
            self.view.line.clear()
            self.wait_for(lambda: speak.called)
            self.view.voice.click()
            self.view.wake.setChecked(False)
        self.chat.assert_called_once()
        self.assertEqual(self.chat.call_args.kwargs["user_text"], "Привет")
        self.assertNotIn("Не обращай", str(self.chat.call_args))
        self.assertTrue(listen.call_args_list[0].args[1])

    def test_wake_retry_does_not_require_name_twice(self):
        modes = []

        def listen(token, waiting, progress):
            modes.append(waiting)
            if waiting:
                progress("miss")
                progress("activated")
                progress("recognizing")
                return ""
            progress("listening")
            if len(modes) == 2:
                return "Проверка"
            progress("timeout")
            return ""

        core = self.window.worker.jarvis
        with patch.object(core, "listen_phrase", side_effect=listen), patch.object(core, "speak") as speak:
            self.view.wake.setChecked(True)
            self.wait_for(lambda: speak.called)
            self.assertEqual(modes, [True, False])
            self.assertEqual(self.chat.call_args.kwargs["user_text"], "Проверка")
            self.view.voice.click()

    def test_voice_idle_timeout_does_not_retry(self):
        def listen(token, waiting, progress):
            progress("timeout")
            return ""

        core = self.window.worker.jarvis
        with patch.object(core, "listen_phrase", side_effect=listen) as capture:
            self.view.voice.click()
            self.wait_for(self.view.line.isEnabled)
            capture.assert_called_once()
            self.chat.assert_not_called()

    def test_wake_word_alone_then_cancel_late_result(self):
        def listen(token, waiting, progress):
            if waiting:
                return "Джарвис!"
            progress("listening")
            token.wait(2)
            return "Запоздалый запрос"

        core = self.window.worker.jarvis
        with patch.object(core, "listen_phrase", side_effect=listen):
            self.view.wake.setChecked(True)
            self.wait_for(lambda: self.view.status.text() == "Слушаю…")
            self.assertTrue(self.view.voice.isChecked())
            self.window.voice_chat.escape()
            self.wait_for(self.view.line.isEnabled)
            QTest.qWait(50)
            self.assertFalse(self.view.wake.isChecked())
            self.chat.assert_not_called()

    def test_close_cancels_wake_listener(self):
        def listen(token, waiting, progress):
            progress("waiting")
            token.wait(5)
            return "Джарвис, привет"

        core = self.window.worker.jarvis
        with patch.object(core, "listen_phrase", side_effect=listen):
            self.view.wake.setChecked(True)
            self.wait_for(lambda: self.view.status.text().startswith("Жду"))
            token = self.window.voice_chat.pending
            self.close_window()
            self.assertTrue(token.is_set())
            self.chat.assert_not_called()

    def test_voice_playback_error_keeps_text(self):
        core = self.window.worker.jarvis
        with patch.object(core, "listen_phrase", return_value="Вопрос"), \
             patch.object(core, "speak", side_effect=OSError("Нет звука")), \
             patch.object(self.view, "warn") as warn:
            self.view.voice.click()
            self.wait_for(lambda: warn.called)
            self.assertEqual(self.view.findChild(Message, "assistant").toPlainText(), "Ответ")
            self.assertTrue(self.view.line.isEnabled())
            self.assertFalse(self.view.voice.isChecked())

    def test_voice_microphone_error_stops_mode(self):
        core = self.window.worker.jarvis
        with patch.object(core, "listen_phrase", side_effect=OSError("Нет звука")), \
             patch.object(self.view, "warn") as warn:
            self.view.voice.click()
            self.wait_for(lambda: warn.called)
            self.assertFalse(self.view.voice.isChecked())
            self.assertTrue(self.view.line.isEnabled())
            self.chat.assert_not_called()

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
