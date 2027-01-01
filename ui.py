"""Запуск окна JARVIS и связь интерфейса UI/ui.py с ядром."""

import sys
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from threading import Event

from PyQt6.QtCore import QObject, QThread, QTimer, QUrl, Qt, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QDesktopServices, QFont
from PyQt6.QtWidgets import QApplication, QMainWindow, QMessageBox

from ai.ollama import OllamaProvider
from ai.stream import OllamaStream
from config import USER_NAME, WORKSPACE_DIR
from core.events import bus
from core.jarvis import Jarvis, Reply, message_text
from memory.chat_history import ChatHistory
from tools.browser import BrowserGate, BrowserSession, BrowserUnavailable, origin
from UI.ui import ChatView
from UI.voice_chat import VoiceChat


STATUS_TEXT = {
    "idle": "Готов", "thinking": "Думаю…", "agent": "Агент работает…",
    "memory": "Анализирую диалог…", "recall": "Ищу в памяти…",
    "web_search": "Ищу в интернете…", "listening": "Слушаю…",
    "transcribing": "Распознаю…", "speaking": "Говорю…",
}


class JarvisWorker(QObject):
    """Все обращения к ядру выполняются в рабочем потоке."""

    command_requested = pyqtSignal(str, object)
    chat_loaded = pyqtSignal(int, list)
    history_ready = pyqtSignal(str, list, list)
    organized = pyqtSignal(str, int, object)
    reply_ready = pyqtSignal(int, object)
    delta_ready = pyqtSignal(str, str)
    speech_done = pyqtSignal(object, str)
    voice_progress = pyqtSignal(object, str)
    phrase_ready = pyqtSignal(object, str, str)
    event_received = pyqtSignal(object)
    memories_ready = pyqtSignal(list)
    recording_started = pyqtSignal()
    dictated = pyqtSignal(str)
    failed = pyqtSignal(str)
    stopped = pyqtSignal()
    browser_event = pyqtSignal(str, str, int)
    browser_ready = pyqtSignal(str)

    def __init__(self, browser_call):
        super().__init__()
        self.jarvis = None
        self.stream = OllamaStream(self.delta_ready.emit)
        self.voice_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="voice")
        self.gate = BrowserGate(self.browser_event.emit)
        self.browser = BrowserSession(self.gate, browser_call)

    @pyqtSlot()
    def start(self):
        self.console_enabled = bus.console_enabled
        bus.console_enabled = False
        self.unsubscribe = bus.subscribe(self.event_received.emit)
        try:
            self.jarvis = Jarvis(provider=OllamaProvider(browser=self.browser, stream=self.stream,
                                                         confirm_command=self.confirm_command),
                                 background_memory=True, history=ChatHistory("window"))
        except Exception as error:
            self.failed.emit(f"Не удалось запустить JARVIS. {error}")
            return
        self.chat_loaded.emit(self.jarvis.chat_id, self.jarvis.transcript)

    def confirm_command(self, prompt):
        # Свой Future для каждого запуска. Поздний ответ не разблокирует следующий.
        decision = Future()
        self.command_requested.emit(prompt, decision)
        while not self.stream.cancelled.is_set():
            try:
                return decision.result(timeout=0.1)
            except TimeoutError:
                continue
        decision.cancel()
        return False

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
            self.history_ready.emit(query, *self.jarvis.chat_sidebar(query))
        except Exception as error:
            self.failed.emit(f"Не удалось загрузить историю. {error}")

    @pyqtSlot(str, int, object)
    def organize(self, action, key, value):
        try:
            self.jarvis.organize_chats(action, key, value)
            self.organized.emit(action, key, value)
        except Exception as error:
            self.failed.emit(f"Не удалось изменить историю. {error}")

    @pyqtSlot(str, bool, object)
    def send(self, text, read_tab, images):
        try:
            self.jarvis.provider.read_tab = read_tab
            try:
                reply = self.jarvis.handle_message(text, images=images)
            finally:
                self.jarvis.provider.read_tab = False
                self.browser.finish_turn()
        except Exception as error:
            # Исключение из слота PyQt может завершить всё приложение.
            reply = Reply(f"Не удалось завершить запрос ({type(error).__name__}). "
                          "Проверьте результат перед повторной отправкой.", kind="error")
        self.reply_ready.emit(self.jarvis.chat_id, reply)

    @pyqtSlot()
    def open_browser(self):
        try:
            self.browser.open_manual()
        except BrowserUnavailable as error:
            self.browser_ready.emit(str(error))
        except Exception:
            self.browser_ready.emit("Не удалось открыть панель браузера. Проверьте установку PyQt6-WebEngine.")
        else:
            self.browser_ready.emit("")

    @pyqtSlot(str, object)
    def speak(self, text, cancelled):
        self.voice_pool.submit(self._play, text, cancelled)

    def _play(self, text, cancelled):
        error = ""
        try:
            if not cancelled.is_set():
                self.jarvis.speak(text, cancelled=cancelled)
        except Exception as exc:
            error = f"Не удалось озвучить ответ. Проверьте установку Silero и PyTorch.\n{exc}"
        finally:
            self.speech_done.emit(cancelled, error)

    @pyqtSlot()
    def list_memories(self):
        try:
            self.memories_ready.emit(self.jarvis.list_memories())
        except Exception as error:
            self.failed.emit(f"Не удалось открыть память. {error}")

    @pyqtSlot(object, bool)
    def listen_phrase(self, token, waiting):
        self.voice_pool.submit(self._listen_phrase, token, waiting)

    def _listen_phrase(self, token, waiting):
        try:
            if token.is_set():
                return
            text = self.jarvis.listen_phrase(token, waiting, lambda phase: self.voice_progress.emit(token, phase))
            self.phrase_ready.emit(token, text, "")
        except Exception as error:
            self.phrase_ready.emit(token, "", f"Проверьте микрофон и faster-whisper.\n{error}")

    @pyqtSlot(bool)
    def dictate(self, finish):
        self.voice_pool.submit(self._dictate, finish)

    def _dictate(self, finish):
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
            self.voice_pool.shutdown(wait=True, cancel_futures=True)
            self.browser.finish_turn()
            if self.jarvis is not None:
                self.jarvis.shutdown()
        finally:
            self.unsubscribe()
            bus.console_enabled = self.console_enabled
            self.stopped.emit()


class MainWindow(QMainWindow):
    send_requested = pyqtSignal(str, bool, object)
    speech_requested = pyqtSignal(str, object)
    switch_requested = pyqtSignal(int)
    search_requested = pyqtSignal(str)
    organize_requested = pyqtSignal(str, int, object)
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
        self.playing = None
        self.speech_cancel = None
        self.view.show_history([], 0)

        self.thread = QThread(self)
        self.worker = JarvisWorker(self.view.web.call)
        self.view.web.gate = self.worker.gate
        self.view.web.dismiss.connect(self.hide_browser)
        self.view.source_requested.connect(self.open_source)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.start)
        self.send_requested.connect(self.worker.send)
        self.speech_requested.connect(self.worker.speak)
        self.worker.speech_done.connect(self.on_speech_done)
        self.worker.delta_ready.connect(self.on_delta)
        self.switch_requested.connect(self.worker.switch)
        self.search_requested.connect(self.worker.list_chats)
        self.memories_requested.connect(self.worker.list_memories)
        self.dictate_requested.connect(self.worker.dictate)
        self.browser_requested.connect(self.worker.open_browser)
        self.worker.browser_ready.connect(self.on_browser_ready)
        self.worker.browser_event.connect(self.on_browser_event)
        self.stop_requested.connect(self.worker.stop)
        self.command_dialog = None
        self.worker.command_requested.connect(self.confirm_command)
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
        self.view.stop_response.clicked.connect(self.cancel_response)
        self.view.speech_requested.connect(self.toggle_speech)
        self.view.new_chat.clicked.connect(self.new_chat)
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(150)
        self.search_timer.timeout.connect(self.refresh_history)
        self.view.search.textChanged.connect(lambda _: self.search_timer.start())
        self.view.history.open_chat.connect(self.select_chat)
        self.view.history.organize.connect(self.organize)
        self.organize_requested.connect(self.worker.organize)
        self.worker.organized.connect(self.on_organized)
        self.view.memory.clicked.connect(self.request_memories)
        self.view.files.clicked.connect(self.open_folder)
        self.view.workspace_image.triggered.connect(self.select_image)
        self.view.mic.clicked.connect(self.dictate)
        self.view.browser.clicked.connect(self.open_browser)
        # При ожидании человека цикл событий рабочего потока занят.
        # Ответ пробуждает Condition напрямую, без очереди рабочего потока.
        self.view.browser_panel.response.connect(self.browser_response)
        self.voice_chat = VoiceChat(self)
        self.thread.start()

    def on_ready(self):
        self.initialized = True
        if not self.closing:
            self.recording = False
            self.view.set_status("Готов", ready=True)
            self.view.set_busy(False)

    def refresh_history(self):
        self.search_timer.stop()
        if self.initialized and not self.closing:
            self.search_requested.emit(self.view.search.text())

    def on_history(self, query, chats, folders):
        if query == self.view.search.text():
            self.view.show_history(chats, self.current, folders)

    def on_chat_loaded(self, key, messages):
        if self.initialized:
            self.drafts[self.current] = (self.view.line.toPlainText(), self.view.attachments.images)
        self.current = key
        text, images = self.drafts.pop(key, ("", ()))
        self.view.line.setPlainText(text)
        self.view.attachments.set_images(images)
        self.view.read_tab.setChecked(False)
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

    def organize(self, action, key, value):
        if self.closing or not self.view.history.isEnabled():
            return
        if action == "delete" and key == self.current:
            self.stop_speech()
        self.view.set_busy(True)
        self.organize_requested.emit(action, key, value)

    def on_organized(self, action, key, value):
        if self.closing:
            return
        if action == "delete":
            if key == self.current:
                self.on_chat_loaded(0, [])
                self.drafts.pop(key, None)
                return
            self.drafts.pop(key, None)
        elif action == "move":
            self.view.history.collapsed.discard(value)
        elif action == "create_folder":
            self.view.search.clear()
        self.on_ready()
        self.refresh_history()

    def select_chat(self, key):
        if key != self.current:
            self.switch_chat(key)

    def switch_chat(self, key):
        self.stop_speech()
        self.view.set_busy(True)
        self.view.set_status("Открываю чат…")
        self.switch_requested.emit(key)

    def submit(self):
        images = self.view.attachments.images
        text = message_text(self.view.line.toPlainText(), images)
        if not self.view.send.isEnabled() or not text:
            return
        self.stop_speech()
        self.view.line.clear()
        self.view.attachments.set_images(())
        self.send_message(text, images)

    def send_message(self, text, images):
        self.worker.stream.reset()
        self.worker.gate.reset()
        self.view.browser_panel.reset()
        self.view.set_busy(True)
        self.view.set_status("Думаю…")
        self.view.set_generating(True)
        if self.view.read_tab.isChecked() and not self.view.preview.isHidden():
            self.view.reveal_browser()
        self.view.append_message("user", text)
        if images:
            self.view.append_message("images", images)
        self.send_requested.emit(text, self.view.web.isVisible() and self.view.read_tab.isChecked(), images)

    def browser_response(self, decision, ticket):
        if decision == "stop":
            self.cancel_response()
        else:
            self.worker.gate.respond(decision, ticket)

    def confirm_command(self, prompt, decision):
        if self.closing or self.worker.stream.cancelled.is_set() or decision.done():
            if not decision.done():
                decision.set_result(False)
            return
        box = QMessageBox(self)
        self.command_dialog = box
        box.setWindowTitle("JARVIS · Подтверждение запуска")
        box.setIcon(QMessageBox.Icon.Question)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(prompt)
        allow = box.addButton("Запустить один раз", QMessageBox.ButtonRole.AcceptRole)
        deny = box.addButton("Отклонить", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(deny)
        box.setEscapeButton(deny)

        def finish(_):
            if self.command_dialog is box:
                self.command_dialog = None
            if not decision.done() and decision.set_running_or_notify_cancel():
                decision.set_result(box.clickedButton() is allow and not self.closing)
            if not self.closing and not self.worker.stream.cancelled.is_set():
                self.view.set_status("Агент работает…")
            box.deleteLater()

        box.finished.connect(finish)
        self.view.set_status("Жду разрешения на запуск")
        box.show()

    def cancel_response(self):
        self.worker.stream.cancel()
        if self.command_dialog:
            self.command_dialog.reject()
        self.worker.gate.respond("stop")
        self.view.stop_response.setEnabled(False)
        self.view.set_status("Останавливаю…")

    def on_delta(self, kind, text):
        if self.closing or self.worker.stream.cancelled.is_set():
            return
        if kind == "content" and self.view.status.text() != "Пишу ответ…":
            self.view.set_status("Пишу ответ…")
        self.view.add_delta(kind, text)

    def on_reply(self, key, reply):
        self.current = key
        answer = self.view.finish_reply(reply.kind, reply.text)
        if self.voice_chat.responding:
            self.voice_chat.reply(reply, answer)
        else:
            self.on_ready()
        self.refresh_history()

    def toggle_speech(self, answer, text):
        if self.voice_chat.speaker is answer and self.voice_chat.speaking:
            self.voice_chat.speaking.set()
            return
        if self.playing is answer:
            self.stop_speech()
            return
        if self.recording or not self.view.line.isEnabled() or self.closing:
            return
        self.stop_speech()
        if text.strip():
            self.playing = answer
            self.voice_chat.sync()
            self.speech_cancel = Event()
            answer.set_playing(True)
            self.view.set_status("Готовлю озвучку…")
            self.speech_requested.emit(text, self.speech_cancel)

    def stop_speech(self):
        if self.playing is not None:
            self.speech_cancel.set()
            self.playing.set_playing(False)
            self.playing = self.speech_cancel = None
            self.view.set_status("Готов", ready=True)
            self.voice_chat.sync()

    def on_speech_done(self, cancelled, error):
        if cancelled is self.speech_cancel and not self.closing:
            self.stop_speech()
            if error:
                self.view.warn(error)

    def open_source(self, url):
        if self.closing:
            return
        if url.scheme() == "http":
            url.setScheme("https")
        if not origin(bytes(url.toEncoded()).decode()):
            self.view.warn("В браузере доступны только публичные HTTPS-адреса.")
            return
        try:
            self.view.web.open_url(url)
        except (BrowserUnavailable, OSError) as error:
            self.view.warn(str(error))

    def hide_browser(self):
        if self.closing:
            return
        if self.view.browser_panel.running or (self.view.stop_response.isVisible() and self.view.read_tab.isChecked()):
            self.cancel_response()
        self.view.hide_browser()
        self.view.browser_panel.reset()

    def open_browser(self):
        if not self.view.preview.isHidden():
            self.view.reveal_browser()
            return
        if not self.view.web.isHidden():
            self.hide_browser()
            return
        self.view.set_busy(True)
        self.view.set_status("Открываю браузер…")
        self.browser_requested.emit()

    def on_browser_ready(self, error):
        if not self.closing:
            self.on_ready()
            self.view.read_tab.setChecked(not error and self.view.web.isVisible())
            if error:
                self.view.browser.setChecked(False)
                self.view.browser_panel.update_step("idle", error)
            else:
                self.view.browser_panel.reset()
                self.view.web.focus_address()

    def on_browser_event(self, kind, text, ticket):
        if self.closing or self.worker.gate.cancelled:
            return
        if self.view.chat_column.isHidden():
            self.view.toggle_maximize()
        if not self.view.preview.isHidden():
            self.view.reveal_browser()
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
        self.stop_speech()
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
            self.view.web.shutdown()
            event.accept()
            return
        event.ignore()
        if not self.closing:
            self.closing = True
            self.voice_chat.stop(disarm=True)
            self.stop_speech()
            self.worker.stream.cancel()
            if self.command_dialog:
                self.command_dialog.reject()
            self.worker.gate.respond("stop")
            self.view.web.shutdown()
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
