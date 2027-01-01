"""Жизненный цикл голосового диалога в основном потоке Qt."""

from threading import Event

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from config import VOICE_WAKE_WORD
from voice.dialog import stop_phrase, wake_request


class VoiceChat(QObject):
    listen = pyqtSignal(object, bool)

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.view = view = window.view
        self.active = False
        self.pending = None
        self.speaking = None
        self.responding = False
        self.retrying = False
        self.timed_out = False
        self.speaker = None
        self.resume = QTimer(self)
        self.resume.setSingleShot(True)
        self.resume.timeout.connect(self.capture)
        self.listen.connect(window.worker.listen_phrase)
        window.worker.phrase_ready.connect(self.recognized)
        window.worker.voice_progress.connect(self.progress)
        window.worker.speech_done.connect(self.spoken)
        view.voice.clicked.connect(self.toggle)
        view.wake.toggled.connect(self.sync)
        view.availability_changed.connect(self.sync)
        view.line.textChanged.connect(self.sync)
        view.attachments.changed.connect(self.sync)
        view.escape.activated.connect(self.escape)
        self.sync()

    def cancel_input(self):
        if self.pending:
            self.pending.set()
            self.pending = None

    def sync(self):
        """Ожидание активации уступает место набору текста, диктовке и озвучке."""
        view = self.view
        available = (not self.window.closing and self.window.initialized and view.line.isEnabled()
                     and self.window.playing is None)
        empty = not view.line.toPlainText().strip() and not view.attachments.images
        view.voice.setEnabled(self.active or (available and empty))
        view.voice.setChecked(self.active)
        view.wake.setEnabled(not self.active and self.window.initialized)
        if self.active:
            return
        if available and empty and view.wake.isChecked():
            if not self.pending:
                self.capture()
        elif self.pending:
            self.cancel_input()
            if available:
                view.set_status("Готов", ready=True)

    def toggle(self):
        if self.active:
            self.stop(disarm=True)
            return
        self.cancel_input()
        self.active = True
        self.view.set_busy(True)
        self.capture()

    def capture(self):
        if self.window.closing:
            return
        self.pending = Event()
        self.timed_out = False
        self.view.set_status("Включаю микрофон…")
        self.listen.emit(self.pending, not self.active)

    def progress(self, token, phase):
        if token is not self.pending or self.window.closing:
            return
        if phase == "activated":
            self.active = True
            self.view.set_busy(True)
        elif phase == "timeout":
            self.timed_out = True
            return
        statuses = {
            "waiting": f"Жду «{VOICE_WAKE_WORD}»",
            "checking": "Проверяю обращение…",
            "miss": f"Жду «{VOICE_WAKE_WORD}» в начале фразы",
            "unclear": f"Не разобрал. Жду «{VOICE_WAKE_WORD}»",
            "activated": "Слушаю вопрос…",
            "listening": "Повторите вопрос…" if self.retrying else "Слушаю…",
            "recognizing": "Распознаю…",
        }
        self.view.set_status(statuses[phase])

    def recognized(self, token, text, error):
        if token is not self.pending or self.window.closing:
            return
        self.pending = None
        if error:
            self.stop(disarm=True)
            self.view.set_status("Голосовой чат выключен")
            self.view.warn(error)
            return
        text = text.strip()
        if not self.active:
            request = wake_request(text)
            if request is None:
                self.sync()
                return
            self.active = True
            self.view.set_busy(True)
            if not request:
                self.capture()
                return
            text = request
        if not text and not self.timed_out and not self.retrying:
            self.retrying = True
            self.capture()
            return
        self.retrying = False
        if not text or stop_phrase(text):
            self.stop()
            return
        self.responding = True
        self.window.send_message(text, ())

    def reply(self, reply, answer):
        self.responding = False
        if reply.kind not in ("chat", "command", "confirmation") or not reply.text.strip():
            self.stop()
            return
        self.speaking = Event()
        if reply.kind == "chat":
            self.speaker = answer
            answer.set_playing(True)
        self.view.set_status("Готовлю озвучку…")
        self.window.speech_requested.emit(answer.body.toPlainText(), self.speaking)

    def clear_speaker(self):
        if self.speaker:
            self.speaker.set_playing(False)
            self.speaker = None
        self.speaking = None

    def spoken(self, token, error):
        if token is not self.speaking or self.window.closing:
            return
        self.clear_speaker()
        if error:
            self.stop(disarm=True)
            self.view.set_status("Голосовой чат выключен")
            self.view.warn(error)
            return
        # Даём затихнуть последнему звуку, чтобы он не попал в новую реплику.
        self.resume.start(300)

    def escape(self):
        if self.active or self.pending:
            self.stop(disarm=True)
        else:
            self.view.stop_response.click()

    def stop(self, *, disarm=False):
        if disarm:
            self.view.wake.setChecked(False)
        self.cancel_input()
        self.resume.stop()
        self.retrying = False
        if self.speaking:
            self.speaking.set()
            self.clear_speaker()
        was_active = self.active
        self.active = False
        if self.responding:
            self.responding = False
            self.window.cancel_response()
        elif was_active and not self.window.closing:
            self.window.on_ready()
        self.sync()
