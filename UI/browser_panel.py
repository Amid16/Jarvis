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
            QFrame#browserPanel { background: #191918; border: 1px solid #353533; border-radius: 10px; }
            QLabel#browserTitle { color: #eeede6; font-size: 13px; font-weight: 600; }
            QLabel#browserStep { color: #c7c6bf; font-size: 13px; }
            QPlainTextEdit { background: #101010; padding: 5px; border-radius: 6px; font-size: 13px; }
            QPlainTextEdit#question { background: transparent; padding: 0; color: #d7d6cf; }
            QPushButton { background: #2e2e2c; padding: 6px 9px; font-size: 12px; }
            QPushButton:hover { background: #41413f; }
            QPushButton#allow { background: #2764a5; color: white; font-weight: 600; }
            QPushButton#allow:hover { background: #377ac4; }
            QPushButton#stop { color: #ffaaa7; }
            QPushButton#journal { background: transparent; color: #a7a69f; }
            QPushButton#journal:hover { color: white; }
        """)
        box = QVBoxLayout(self)
        box.setContentsMargins(12, 9, 12, 11)
        box.setSpacing(6)
        row = QHBoxLayout()
        self.title = QLabel("Браузер")
        self.title.setObjectName("browserTitle")
        row.addWidget(self.title)
        row.addStretch()
        self.journal = self._button("Шаги", "journal")
        self.journal.setCheckable(True)
        row.addWidget(self.journal)
        self.hide_panel = self._button("Скрыть", "hide")
        row.addWidget(self.hide_panel)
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
        self.question.setObjectName("question")
        self.question.setFixedHeight(64)
        box.addWidget(self.question)
        actions = QHBoxLayout()
        self.stop = self._button("Стоп", "stop")
        self.take = self._button("Взять управление", "take")
        self.allow = self._button("Разрешить", "allow")
        actions.addWidget(self.stop)
        actions.addStretch()
        actions.addWidget(self.take)
        actions.addWidget(self.allow)
        box.addLayout(actions)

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
        self.step.show()
        self.title.setText("Браузер")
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
        self.title.setText({"confirm": "Подтвердите действие", "manual": "Управляете вы"}.get(kind, "Браузер"))
        self.step.setVisible(kind != "confirm")
        self.step.setText(message if kind != "confirm" else "")
        # В журнале нет текстов форм, содержимого страниц и адресов с параметрами.
        if kind == "active":
            self.log.appendPlainText(message)
        elif kind == "manual":
            self.log.appendPlainText("Управление передано пользователю")
        self.journal.setVisible(bool(self.log.toPlainText()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.take.setText("Взять управление" if self.width() >= 380 else "Вручную")

    def reset(self):
        self.running = False
        self.log.clear()
        self.question.clear()
        self.journal.setChecked(False)
        self.hide()
