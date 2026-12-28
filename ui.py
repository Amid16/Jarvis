"""Запуск окна JARVIS и связь интерфейса UI/ui.py с ядром."""

import sys
from pathlib import Path

from PyQt6.QtCore import QObject, QThread, QUrl, Qt, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QDesktopServices, QFont
from PyQt6.QtWidgets import QApplication, QMainWindow

from config import OLLAMA_CHAT_MODEL, USER_NAME, WORKSPACE_DIR
from core.events import bus
from core.jarvis import Jarvis
from UI.ui import ChatView


STATUS_TEXT = {
    "idle": "Готов", "thinking": "Думаю…", "agent": "Агент работает…",
    "memory": "Сохраняю в память…", "listening": "Слушаю…",
    "transcribing": "Распознаю…", "speaking": "Говорю…",
}


class JarvisWorker(QObject):
    """Все обращения к ядру выполняются в рабочем потоке."""

    ready = pyqtSignal()
    reply_ready = pyqtSignal(object)
    event_received = pyqtSignal(object)
    memories_ready = pyqtSignal(list)
    recording_started = pyqtSignal()
    dictated = pyqtSignal(str)
    failed = pyqtSignal(str)
    stopped = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.jarvis = None
        self.contexts = {}
        self.current = 0

    @pyqtSlot()
    def start(self):
        self.console_enabled = bus.console_enabled
        bus.console_enabled = False
        self.unsubscribe = bus.subscribe(self.event_received.emit)
        try:
            self.jarvis = Jarvis(background_memory=True)
        except Exception as error:
            self.failed.emit(f"Не удалось запустить JARVIS. {error}")
            return
        self.ready.emit()

    @pyqtSlot(int)
    def switch(self, key):
        # new_chat завершает анализ реплик и сбрасывает ожидающие подтверждения.
        # Сохраняем контекст модели отдельно от текста, видимого в окне.
        self.contexts[self.current] = self.jarvis.conversation
        self.jarvis.new_chat()
        if key in self.contexts:
            self.jarvis.conversation = self.contexts.pop(key)
        self.current = key
        self.ready.emit()

    @pyqtSlot(str)
    def send(self, text):
        self.reply_ready.emit(self.jarvis.handle_message(text))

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
            if self.jarvis is not None:
                self.jarvis.shutdown()
        finally:
            self.unsubscribe()
            bus.console_enabled = self.console_enabled
            self.stopped.emit()


class MainWindow(QMainWindow):
    send_requested = pyqtSignal(str)
    switch_requested = pyqtSignal(int)
    memories_requested = pyqtSignal()
    dictate_requested = pyqtSignal(bool)
    stop_requested = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setWindowTitle("JARVIS")
        self.setMinimumSize(640, 480)
        screen = self.screen().availableGeometry()
        self.resize(min(1200, screen.width() - 40), min(780, screen.height() - 70))
        self.view = ChatView(USER_NAME, OLLAMA_CHAT_MODEL)
        self.setCentralWidget(self.view)
        self.setWindowIcon(self.view.windowIcon())

        self.chats = {0: []}
        self.drafts = {}
        self.current = 0
        self.initialized = False
        self.closing = False
        self.recording = False
        self.refresh_history()

        self.thread = QThread(self)
        self.worker = JarvisWorker()
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.start)
        self.send_requested.connect(self.worker.send)
        self.switch_requested.connect(self.worker.switch)
        self.memories_requested.connect(self.worker.list_memories)
        self.dictate_requested.connect(self.worker.dictate)
        self.stop_requested.connect(self.worker.stop)
        self.worker.ready.connect(self.on_ready)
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
        self.thread.start()

    def on_ready(self):
        self.initialized = True
        if not self.closing:
            self.recording = False
            self.view.set_busy(False)
            self.view.set_status("Готов", ready=True)

    def refresh_history(self):
        self.view.show_history(self.chats, self.current)

    def new_chat(self):
        self.view.search.clear()
        if not self.chats[self.current]:
            self.view.line.setFocus()
            return
        key = next((k for k, chat in self.chats.items() if not chat), len(self.chats))
        self.chats[key] = []
        self.switch_chat(key)
        self.refresh_history()

    def select_chat(self, item):
        key = item.data(Qt.ItemDataRole.UserRole)
        if key != self.current:
            self.switch_chat(key)

    def switch_chat(self, key):
        self.view.set_busy(True)
        previous = self.chats[self.current]
        if previous and previous[-1][0] == "confirmation":
            previous.append(("note", "При смене чата удаление отменено."))
        self.drafts[self.current] = self.view.line.toPlainText()
        self.current = key
        self.view.line.setPlainText(self.drafts.pop(key, ""))
        self.view.show_chat(self.chats[key])
        self.switch_requested.emit(key)

    def append(self, role, text):
        self.chats[self.current].append((role, text))
        self.view.append_message(role, text)
        self.refresh_history()

    def submit(self):
        text = self.view.line.toPlainText().strip()
        if not text or not self.view.send.isEnabled():
            return
        self.view.line.clear()
        self.view.set_busy(True)
        self.view.set_status("Думаю…")
        self.chats[self.current] = self.chats.pop(self.current)
        self.append("user", text)
        self.send_requested.emit(text)

    def on_reply(self, reply):
        if reply.kind != "empty":
            self.append("assistant" if reply.kind == "chat" else reply.kind, reply.text)
        self.on_ready()

    def on_event(self, event):
        if self.closing:
            return
        if event.channel == "status":
            self.view.set_status(STATUS_TEXT.get(event.text, event.text), event.text == "idle")
        elif event.channel == "note":
            self.append("note", event.text)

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
