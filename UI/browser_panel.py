"""Панель управления встроенным браузером. Здесь никогда не вводят данные входа."""

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout


class BrowserPanel(QFrame):
    response = pyqtSignal(str, int)

    def __init__(self):
        super().__init__()
        self.ticket = 0
        self.running = False
        self.setObjectName("browserPanel")
        self.setStyleSheet("""
            QFrame#browserPanel { background: #2b2b2b; border-radius: 14px; }
            QLabel#browserTitle { font-weight: 600; }
            QLabel#browserStep { color: #c7c7c7; font-size: 13px; }
            QPlainTextEdit { background: #202020; padding: 5px; border-radius: 7px; }
            QPushButton { background: #3b3b3b; padding: 6px 12px; font-size: 13px; }
            QPushButton:hover { background: #484848; }
            QPushButton#allow { background: #d5f5e8; color: #16342c; font-weight: 600; }
            QPushButton#allow:hover { background: white; }
            QPushButton#stop { color: #ffaaa7; }
            QPushButton#journal { background: transparent; color: #bebebe; }
            QPushButton#journal:hover { color: white; }
        """)
        box = QVBoxLayout(self)
        box.setContentsMargins(15, 10, 12, 12)
        box.setSpacing(6)
        row = QHBoxLayout()
        self.title = QLabel("Браузер")
        self.title.setObjectName("browserTitle")
        row.addWidget(self.title)
        self.journal = self._button("Шаги", "journal")
        self.journal.setCheckable(True)
        row.addWidget(self.journal)
        row.addStretch()
        self.take = self._button("Взять управление", "take")
        self.stop = self._button("Стоп", "stop")
        self.hide_panel = self._button("Скрыть", "hide")
        for widget in (self.take, self.stop, self.hide_panel):
            row.addWidget(widget)
        box.addLayout(row)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(24)
        self.log.setFixedHeight(75)
        self.log.hide()
        box.addWidget(self.log)
        self.journal.toggled.connect(self.log.setVisible)
        self.step = QLabel()
        self.step.setObjectName("browserStep")
        self.step.setTextFormat(Qt.TextFormat.PlainText)
        self.step.setWordWrap(True)
        box.addWidget(self.step)
        self.question = QPlainTextEdit()
        self.question.setReadOnly(True)
        self.question.setFixedHeight(74)
        box.addWidget(self.question)
        self.allow = self._button("Разрешить", "allow")
        box.addWidget(self.allow, alignment=Qt.AlignmentFlag.AlignRight)

        self.hide_panel.clicked.connect(self.hide)
        self.stop.clicked.connect(lambda: self._send("stop"))
        self.take.clicked.connect(lambda: self._send("take"))
        self.allow.clicked.connect(lambda: self._send("allow"))
        self.hide()

    def _button(self, text, name):
        btn = QPushButton(text)
        btn.setObjectName(name)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        return btn

    def _send(self, decision):
        self.response.emit(decision, self.ticket)
        self.allow.hide()
        self.question.clear()
        self.question.hide()
        if decision == "stop":
            self.take.hide()
            self.stop.hide()
            self.step.setText("Дальнейшие действия отменены. Жду завершения текущего запроса…")
        elif decision == "take":
            self.take.hide()
            self.step.setText("Передаю управление. Дождитесь приглашения для входа…")
        else:
            self.step.setText("Продолжаю…")

    def update_step(self, kind, message, ticket=0):
        self.ticket = ticket
        self.running = kind in ("active", "confirm", "manual", "thinking")
        self.show()
        self.stop.setVisible(self.running)
        self.take.setVisible(self.running and kind != "manual")
        self.hide_panel.setVisible(not self.running)
        self.allow.setVisible(kind in ("manual", "confirm"))
        self.allow.setText("Вернуть JARVIS" if kind == "manual" else "Разрешить")
        self.question.setVisible(kind == "confirm")
        self.question.setPlainText(message if kind == "confirm" else "")
        self.step.setText("Проверьте действие перед подтверждением" if kind == "confirm" else message)
        # В журнале нет текстов форм, содержимого страниц и адресов с параметрами.
        if kind == "active":
            self.log.appendPlainText(message)
        elif kind == "manual":
            self.log.appendPlainText("Управление передано пользователю")
        self.journal.setVisible(bool(self.log.toPlainText()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.title.setVisible(self.width() >= 395)
        self.take.setText("Взять управление" if self.width() >= 340 else "Вручную")

    def reset(self):
        self.running = False
        self.log.clear()
        self.question.clear()
        self.journal.setChecked(False)
        self.hide()
