"""Запуск окна JARVIS и связь интерфейса UI/ui.py с ядром."""

import sys
from pathlib import Path

from PyQt6.QtCore import QObject, QThread, QUrl, Qt, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QDesktopServices, QFont
from PyQt6.QtWidgets import QApplication, QMainWindow

from ai.ollama import OllamaProvider
from config import USER_NAME, WORKSPACE_DIR
from core.events import bus
from core.jarvis import Jarvis
from memory.chat_history import ChatHistory
from tools.browser import BrowserGate, BrowserSession, BrowserUnavailable
from UI.ui import ChatView


STATUS_TEXT = {
    "idle": "Готов", "thinking": "Думаю…", "agent": "Агент работает…",
    "memory": "Анализирую диалог…", "recall": "Ищу в памяти…",
    "web_search": "Ищу в интернете…", "listening": "Слушаю…",
    "transcribing": "Распознаю…", "speaking": "Говорю…",
}


class JarvisWorker(QObject):
    """Все обращения к ядру выполняются в рабочем потоке."""

    chat_loaded = pyqtSignal(int, list)
    history_ready = pyqtSignal(str, list)
    reply_ready = pyqtSignal(int, object)
    event_received = pyqtSignal(object)
    memories_ready = pyqtSignal(list)
    recording_started = pyqtSignal()
    dictated = pyqtSignal(str)
    failed = pyqtSignal(str)
    stopped = pyqtSignal()
    browser_event = pyqtSignal(str, str, int)
    browser_ready = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.jarvis = None
        self.gate = BrowserGate(self.browser_event.emit)
        self.browser = BrowserSession(self.gate)

    @pyqtSlot()
    def start(self):
        self.console_enabled = bus.console_enabled
        bus.console_enabled = False
        self.unsubscribe = bus.subscribe(self.event_received.emit)
        try:
            self.jarvis = Jarvis(provider=OllamaProvider(browser=self.browser),
                                 background_memory=True, history=ChatHistory("window"))
        except Exception as error:
            self.failed.emit(f"Не удалось запустить JARVIS. {error}")
            return
        self.chat_loaded.emit(self.jarvis.chat_id, self.jarvis.transcript)

    @pyqtSlot(int)
    def switch(self, key):
        try:
            self.jarvis.open_chat(key)
            self.chat_loaded.emit(self.jarvis.chat_id, self.jarvis.transcript)
        except Exception as error:
            self.failed.emit(f"Не удалось открыть чат. {error}")

    @pyqtSlot(str)
    def list_chats(self, query):
        try:
            self.history_ready.emit(query, self.jarvis.list_chats(query))
        except Exception as error:
            self.failed.emit(f"Не удалось загрузить историю. {error}")

    @pyqtSlot(str)
    def send(self, text):
        try:
            reply = self.jarvis.handle_message(text)
        finally:
            self.browser.finish_turn()
        self.reply_ready.emit(self.jarvis.chat_id, reply)

    @pyqtSlot()
    def open_browser(self):
        try:
            self.browser.open_manual()
        except BrowserUnavailable as error:
            self.browser_ready.emit(str(error))
        except Exception:
            self.browser_ready.emit("Не удалось показать окно браузера. Откройте его заново.")
        else:
            self.browser_ready.emit("")

    @pyqtSlot()
    def list_memories(self):
        try:
            self.memories_ready.emit(self.jarvis.list_memories())
        except Exception as error:
            self.failed.emit(f"Не удалось открыть память. {error}")

    @pyqtSlot(bool)
    def dictate(self, finish):
        try:
            if finish:
                self.dictated.emit(self.jarvis.stop_listening())
            else:
                self.jarvis.start_listening()
                self.recording_started.emit()
        except Exception as error:
            try:
                self.jarvis.cancel_listening()
            except Exception:
                # Сохраняем исходную ошибку, даже если микрофон уже отключили.
                pass
            self.failed.emit(f"Не удалось записать речь. Проверьте микрофон и faster-whisper.\n{error}")

    @pyqtSlot()
    def stop(self):
        try:
            self.browser.close()
            if self.jarvis is not None:
                self.jarvis.shutdown()
        finally:
            self.unsubscribe()
            bus.console_enabled = self.console_enabled
            self.stopped.emit()


class MainWindow(QMainWindow):
    send_requested = pyqtSignal(str)
    switch_requested = pyqtSignal(int)
    search_requested = pyqtSignal(str)
    memories_requested = pyqtSignal()
    dictate_requested = pyqtSignal(bool)
    browser_requested = pyqtSignal()
    stop_requested = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setWindowTitle("JARVIS")
        self.setMinimumSize(640, 480)
        screen = self.screen().availableGeometry()
        self.resize(min(1200, screen.width() - 40), min(780, screen.height() - 70))
        self.view = ChatView(USER_NAME)
        self.setCentralWidget(self.view)
        self.setWindowIcon(self.view.windowIcon())

        self.drafts = {}
        self.current = 0
        self.initialized = False
        self.closing = False
        self.recording = False
        self.view.show_history([], 0)

        self.thread = QThread(self)
        self.worker = JarvisWorker()
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.start)
        self.send_requested.connect(self.worker.send)
        self.switch_requested.connect(self.worker.switch)
        self.search_requested.connect(self.worker.list_chats)
        self.memories_requested.connect(self.worker.list_memories)
        self.dictate_requested.connect(self.worker.dictate)
        self.browser_requested.connect(self.worker.open_browser)
        self.worker.browser_ready.connect(self.on_browser_ready)
        self.worker.browser_event.connect(self.on_browser_event)
        self.stop_requested.connect(self.worker.stop)
        self.worker.chat_loaded.connect(self.on_chat_loaded)
        self.worker.history_ready.connect(self.on_history)
        self.worker.event_received.connect(self.on_event)
        self.worker.reply_ready.connect(self.on_reply)
        self.worker.failed.connect(self.on_failure)
        self.worker.memories_ready.connect(self.on_memories)
        self.worker.recording_started.connect(self.on_recording)
        self.worker.dictated.connect(self.on_dictated)
        self.worker.stopped.connect(self.thread.quit)
        self.thread.finished.connect(self.worker.deleteLater)
        self.thread.finished.connect(self.close)

        self.view.send.clicked.connect(self.submit)
        self.view.new_chat.clicked.connect(self.new_chat)
        self.view.search.textChanged.connect(self.refresh_history)
        self.view.history.itemClicked.connect(self.select_chat)
        self.view.history.itemActivated.connect(self.select_chat)
        self.view.memory.clicked.connect(self.request_memories)
        self.view.files.clicked.connect(self.open_folder)
        self.view.attach.clicked.connect(self.select_image)
        self.view.mic.clicked.connect(self.dictate)
        self.view.browser.clicked.connect(self.open_browser)
        # При ожидании человека цикл событий рабочего потока занят.
        # Ответ пробуждает Condition напрямую, не обращаясь к Playwright из GUI.
        self.view.browser_panel.response.connect(self.worker.gate.respond)
        self.thread.start()

    def on_ready(self):
        self.initialized = True
        if not self.closing:
            self.recording = False
            self.view.set_busy(False)
            self.view.set_status("Готов", ready=True)

    def refresh_history(self):
        if self.initialized and not self.closing:
            self.search_requested.emit(self.view.search.text())

    def on_history(self, query, chats):
        if query == self.view.search.text():
            self.view.show_history(chats, self.current)

    def on_chat_loaded(self, key, messages):
        if self.initialized:
            self.drafts[self.current] = self.view.line.toPlainText()
        self.current = key
        self.view.line.setPlainText(self.drafts.pop(key, ""))
        self.view.show_chat(messages)
        self.view.browser_panel.reset()
        self.on_ready()
        self.refresh_history()

    def new_chat(self):
        self.view.search.clear()
        if not self.current:
            self.view.line.setFocus()
            return
        self.switch_chat(0)

    def select_chat(self, item):
        key = item.data(Qt.ItemDataRole.UserRole)
        if key != self.current:
            self.switch_chat(key)

    def switch_chat(self, key):
        self.view.set_busy(True)
        self.view.set_status("Открываю чат…")
        self.switch_requested.emit(key)

    def submit(self):
        text = self.view.line.toPlainText().strip()
        if not text or not self.view.send.isEnabled():
            return
        self.view.line.clear()
        self.worker.gate.reset()
        self.view.browser_panel.reset()
        self.view.set_busy(True)
        self.view.set_status("Думаю…")
        self.view.append_message("user", text)
        self.send_requested.emit(text)

    def on_reply(self, key, reply):
        self.current = key
        if self.view.browser_panel.running:
            self.view.browser_panel.update_step("idle", "Управляете вы. JARVIS больше не читает страницу.")
        if reply.kind != "empty":
            self.view.append_message("assistant" if reply.kind == "chat" else reply.kind, reply.text)
        self.on_ready()
        self.refresh_history()

    def open_browser(self):
        self.view.set_busy(True)
        self.view.set_status("Открываю браузер…")
        self.browser_requested.emit()

    def on_browser_ready(self, error):
        if not self.closing:
            self.on_ready()
            self.view.browser_panel.update_step("idle", error or
                "Управляете вы. Войдите в сервис в отдельном окне, затем напишите в чате, "
                "что сделать на открытой странице. Пароли и коды вводите только на сайте.")

    def on_browser_event(self, kind, text, ticket):
        if self.closing or self.worker.gate.cancelled:
            return
        self.view.browser_panel.update_step(kind, text, ticket)
        self.view.set_status({"confirm": "Жду подтверждения", "manual": "Управляете вы",
                              "thinking": "Думаю…"}.get(kind, "Работаю в браузере…"))
        if kind in ("manual", "confirm"):
            QApplication.alert(self)
            self.raise_()
            self.activateWindow()

    def on_event(self, event):
        if self.closing:
            return
        if event.channel == "status":
            self.view.set_status(STATUS_TEXT.get(event.text, event.text), event.text == "idle")
        elif event.channel == "note":
            self.view.append_message("note", event.text)

    def request_memories(self):
        self.view.set_busy(True)
        self.view.set_status("Открываю память…")
        self.memories_requested.emit()

    def on_memories(self, memories):
        self.on_ready()
        if not self.closing:
            self.view.show_memories(memories)

    def dictate(self):
        self.view.set_busy(True)
        self.view.set_status("Распознаю…" if self.recording else "Включаю микрофон…")
        self.dictate_requested.emit(self.recording)

    def on_recording(self):
        if not self.closing:
            self.recording = True
            self.view.set_busy(False, recording=True)

    def on_dictated(self, text):
        self.on_ready()
        if text:
            self.view.insert_prompt(text)
        else:
            self.view.set_status("Ничего не расслышал")

    def on_failure(self, error):
        if self.closing:
            return
        if self.initialized:
            self.on_ready()
        else:
            self.view.set_status("Ошибка запуска")
        self.view.warn(error)

    def open_folder(self):
        try:
            Path(WORKSPACE_DIR).mkdir(parents=True, exist_ok=True)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(WORKSPACE_DIR)):
                self.view.warn("Не удалось открыть рабочую папку.")
        except OSError as error:
            self.view.warn(str(error))

    def select_image(self):
        root = Path(WORKSPACE_DIR).resolve()
        name = self.view.choose_image(str(root))
        if not name:
            return
        try:
            relative = Path(name).resolve().relative_to(root)
        except ValueError:
            self.view.warn("Выберите изображение внутри рабочей папки JARVIS.")
            return
        self.view.insert_prompt(f"«{relative.as_posix()}» ")

    def closeEvent(self, event):
        # Дожидаемся штатного shutdown, не блокируя цикл событий окна.
        if not self.thread.isRunning():
            event.accept()
            return
        event.ignore()
        if not self.closing:
            self.closing = True
            self.worker.gate.respond("stop")
            self.view.setEnabled(False)
            self.view.set_status("Завершаю работу…")
            self.stop_requested.emit()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    font = QFont()
    font.setFamilies(["Segoe UI", "OpenAI Sans", "Noto Sans"])
    app.setFont(font)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
