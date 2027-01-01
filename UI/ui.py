"""Окно чата. Работа с ядром и потоком находится в корневом ui.py."""

from functools import lru_cache
from math import ceil

from PyQt6.QtCore import QEvent, QSettings, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor, QIcon, QPainter, QPixmap, QShortcut, QTextBlockFormat, QTextCursor, QTextDocument,
    QTextFormat, QTextOption,
)
from PyQt6.QtSvg import QSvgRenderer
from UI.attachments import IMAGE_FILTER, MAX_IMAGES, ImageStrip, prepare_image
from UI.theme import Theme
from UI.history import ChatList
from config import VOICE_WAKE_WORD
from UI.browser_panel import BrowserPanel
from UI.browser_view import BrowserPane, BrowserPreview
from PyQt6.QtWidgets import (
    QApplication, QSplitter, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QMenu, QMessageBox, QPushButton, QScrollArea, QSizePolicy,
    QTextBrowser, QTextEdit, QVBoxLayout, QWidget,
)


# Векторные значки не зависят от шрифтов и текущей рабочей папки.
PATHS = {
    "maximize": "M14 4h6v6M20 4l-7 7M10 20H4v-6M4 20l7-7",
    "restore": "M20 10h-6V4M14 10l7-7M4 14h6v6M10 14l-7 7",
    "enter": "M20 5v9H4m5-5-5 5 5 5",
    "back": "M20 12H4M11 5l-7 7 7 7",
    "forward": "M4 12h16M13 5l7 7-7 7",
    "minus": "M5 12h14",
    "close": "M6 6l12 12M18 6L6 18",
    "reload": "M20 11a8 8 0 1 0-1.6 6M20 5v6h-6",
    "panel": "M5 4h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V6q0-2 2-2ZM9 4v16",
    "new": "M12 4H6a3 3 0 0 0-3 3v11a3 3 0 0 0 3 3h11a3 3 0 0 0 3-3v-6"
           "M16.5 4.5l3 3M9 12l9-9a2.12 2.12 0 0 1 3 3l-9 9-4 1Z",
    "search": "M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0ZM15 15l6 6",
    "folder": "M3 8h18v10q0 2-2 2H5q-2 0-2-2V6q0-2 2-2h5l3 4",
    "memory": "M12 6a3 3 0 1 0-6 0C3 6 2 10 4 12c-2 2-1 6 2 6a3 3 0 1 0 6 0V6"
              "a3 3 0 1 1 6 0c3 0 4 4 2 6 2 2 1 6-2 6a3 3 0 1 1-6 0M6 6v2"
              "m12-2v2M4 12h2m14 0h-2M6 18q0-3 2-3m10 3q0-3-2-3",
    "tune": "M3 7h3m5 0h10M3 17h10m5 0h3M11 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0"
            "M18 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0",
    "plus": "M4 12h16M12 4v16",
    "wave": "M3 10v4m4-8v12m5-15v18m5-15v12m4-8v4",
    "mic": "M9 6a3 3 0 0 1 6 0v6a3 3 0 0 1-6 0ZM5 11v1a7 7 0 0 0 14 0v-1M12 19v3",
    "stop": "M6 6h12v12H6Z",
    "speaker": "M3 9h4l5-4v14l-5-4H3ZM15.5 8.5a5 5 0 0 1 0 7M18.5 5.5a9 9 0 0 1 0 13",
    "right": "M9 5l7 7-7 7",
    "down": "M5 9l7 7 7-7",
    "send": "M12 20V4m-7 7 7-7 7 7",
    "copy": "M8 10q0-2 2-2h9q2 0 2 2v9q0 2-2 2h-9q-2 0-2-2ZM15 5q0-2-2-2H5q-2 0-2 2v8q0 2 2 2",
    "check": "M4 12l5 5L20 6",
    "doc": "M5 5q0-2 2-2h7l5 5v11q0 2-2 2H7q-2 0-2-2ZM14 3v6h5M9 13h6m-6 4h4",
    "globe": "M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 0 1 19 0ZM2.5 12h19"
             "M12 2.5a15 15 0 0 1 0 19 15 15 0 0 1 0-19Z",
    "code": "M7 7l-5 5 5 5m10-10 5 5-5 5M14 4l-4 16",
    "idea": "M9 17c0-4-4-4-4-9a7 7 0 0 1 14 0c0 5-4 5-4 9ZM10 21h4",
    "pin": "M14 3l7 7-3 1-4 4v4l-9-9h4l4-4zM10 14l-7 7",
    "chat": "M21 11.5a9 9 0 0 1-13 8L3 21l1.5-5A9 9 0 1 1 21 11.5Z",
    "more": "M5 12h.2M12 12h.2M19 12h.2",
    "logo": "M12 2 21 7v10l-9 5-9-5V7ZM3 7l9 5 9-5M12 12v10M7.5 4.5l9 5v5l-4.5 2.5-4.5-2.5V9.5l9-5",
}


@lru_cache(maxsize=64)
def icon(name, color="#eeeeee", disabled=None):
    stroke = {"more": 3, "send": 2.2, "logo": 1.5}.get(name, 1.8)
    fill = color if name == "stop" else "none"
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
           f'<path d="{PATHS[name]}" stroke="{color}" stroke-width="{stroke}" '
           f'stroke-linecap="round" stroke-linejoin="round" fill="{fill}"/></svg>')
    pixmap = QPixmap(72, 72)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(svg.encode()).render(painter)
    painter.end()
    result = QIcon(pixmap)
    if disabled:
        result.addPixmap(icon(name, disabled).pixmap(72, 72), QIcon.Mode.Disabled)
    return result


SUGGESTIONS = (
    ("doc", "document", "Создать документ", "Создай документ Word на тему "),
    ("globe", "search", "Поиск в сети", "Найди в интернете "),
    ("code", "program", "Написать код", "Напиши код на Python, который "),
    ("idea", "idea", "Придумать идеи", "Предложи идеи для "),
)

STYLE = """
QWidget { color: $text; font-size: 14px; background: transparent; border: 0; }
QWidget#chat, QDialog { background: $canvas; }
QSplitter::handle { background: transparent; }
QSplitter::handle:hover { background: $tint_hover; border-radius: 4px; }
QFrame#sidebar { background: $sidebar; border-right: 1px solid $line; }
QLabel#brand { font-weight: 600; font-size: 15px; color: $heading; }
QLabel#status { color: $muted; font-size: 12px; }
QLabel#title, QLabel#note { color: $muted; font-size: 14px; }
QLabel#section { color: $muted; font-size: 12px; padding: 0 9px; }
QLabel#heading { font-size: 27px; font-weight: 600; color: $heading; }
QLabel#footnote { color: $muted; font-size: 12px; }
QLabel#avatar { background: $selected; border-radius: 14px; color: $heading; font-weight: 600; }
QFrame#profile { border-top: 1px solid $line; }
QPushButton, QLineEdit { padding: 0; border-radius: 6px; }
QPushButton:hover, QLineEdit:hover, QLineEdit:focus { background: $hover; }
QPushButton:pressed { background: $selected; }
QPushButton:disabled { color: $disabled; }
QPushButton#nav { text-align: left; padding-left: 9px; font-size: 14px; }
QLineEdit { padding: 0 9px 0 32px; font-size: 14px; placeholder-text-color: $text; }
QListWidget { outline: none; font-size: 13px; }
QListWidget::item { height: 31px; padding: 0 9px; border-radius: 6px; }
QListWidget::item:hover { background: $hover; }
QListWidget::item:selected { background: $selected; color: $heading; }
QFrame#composer { background: $surface; border: 1px solid $border; border-radius: 11px; }
QTextEdit, QLineEdit, QPlainTextEdit { selection-background-color: $highlight; selection-color: $heading; }
QTextEdit#editor { font-size: 14px; placeholder-text-color: $muted; }
QPushButton#round, QPushButton#tools, QPushButton#send { border-radius: 6px; }
QPushButton#tools, QPushButton#read { padding: 0 6px; font-size: 12px; color: $secondary; }
QPushButton#read:checked, QPushButton#tools:checked { color: $accent; background: $tint; }
QPushButton#read:checked:hover, QPushButton#tools:checked:hover { background: $tint_hover; }
QPushButton#thumbnail { background: $canvas; border: 1px solid $border; border-radius: 8px; }
QPushButton#thumbnail:hover { border-color: $focus; }
QPushButton#removeImage { background: #333333; color: white; border-radius: 10px; font-size: 16px; }
QPushButton#removeImage:hover { background: #b4252e; }
QPushButton#send { background: $primary; }
QPushButton#send:hover { background: $primary_hover; }
QPushButton#send:disabled { background: transparent; }
QPushButton#suggestion { border: 1px solid $border; border-radius: 9px;
                        font-size: 13px; color: $secondary; padding: 0 12px; }
QTextBrowser { font-size: 15px; color: $text; }
QTextBrowser#user { background: $bubble; color: $question; border-radius: 10px; padding: 10px 14px; }
QTextBrowser#thinking { color: $secondary; font-size: 14px; padding-left: 13px;
                        border-left: 2px solid $border; }
QPushButton#thoughts { color: $secondary; padding: 3px 8px 3px 0; }
QPushButton#thoughts:hover { color: $heading; }
QScrollBar:vertical { width: 7px; background: transparent; }
QScrollBar::handle:vertical { background: $scroll; min-height: 28px; border-radius: 3px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QMenu, QToolTip { background: $menu; color: $heading; border: 1px solid $border; padding: 6px; }
QMenu::item { padding: 7px 22px 7px 28px; border-radius: 6px; }
QMenu::item:selected { background: $selected; }
"""


def label(text, style):
    widget = QLabel()
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setText(text)
    widget.setObjectName(style)
    return widget


def layout(parent=None, *, row=False, gap=0, margins=(0, 0, 0, 0)):
    box = (QHBoxLayout if row else QVBoxLayout)(parent)
    box.setContentsMargins(*margins)
    box.setSpacing(gap)
    return box


class ElidedLabel(QLabel):
    """Однострочная подпись с полным текстом во всплывающей подсказке."""

    def __init__(self, style, text=""):
        super().__init__()
        self.setObjectName(style)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.set_full_text(text)

    def set_full_text(self, text):
        self.full_text = text
        self.setToolTip(text)
        self._fit()

    def _fit(self):
        self.setText(self.fontMetrics().elidedText(
            self.full_text, Qt.TextElideMode.ElideRight, max(0, self.width() - 3)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()


class PromptEdit(QTextEdit):
    submitted = pyqtSignal()
    images_pasted = pyqtSignal(list)

    def __init__(self):
        super().__init__()
        self.setObjectName("editor")
        self.setAcceptRichText(False)
        self.setPlaceholderText("Спросите что-нибудь")
        self.setTabChangesFocus(True)
        self.document().setDocumentMargin(0)
        self.setFixedHeight(22)
        self.document().documentLayout().documentSizeChanged.connect(
            lambda size: self.setFixedHeight(min(146, max(22, ceil(size.height()) + 4)))
        )

    def canInsertFromMimeData(self, source):
        return source.hasImage() or any(url.isLocalFile() for url in source.urls()) or super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source):
        if source.hasImage():
            self.images_pasted.emit([source.imageData()])
        elif paths := [url.toLocalFile() for url in source.urls() if url.isLocalFile()]:
            self.images_pasted.emit(paths)
        else:
            super().insertFromMimeData(source)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self.submitted.emit()
                return
        super().keyPressEvent(event)


class Message(QTextBrowser):
    """Текст выделяется мышью. Прокрутка общая для всей переписки."""

    source_requested = pyqtSignal(object)

    def __init__(self, parent, role, text, theme):
        super().__init__(parent)
        self.theme = theme
        self.code_blocks = []
        self.setObjectName(role)
        self.ensurePolished()
        self.setOpenLinks(False)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(0)
        self.document().documentLayout().documentSizeChanged.connect(self.fit)
        if role == "assistant":
            self.anchorClicked.connect(self._open_source)
        self.render_text(text)

    def render_text(self, text):
        if self.objectName() == "assistant":
            features = QTextDocument.MarkdownFeature
            self.document().setMarkdown(text, features.MarkdownDialectGitHub | features.MarkdownNoHTML)
            self._format_blocks()
        else:
            self.setPlainText(text)
        self.moveCursor(QTextCursor.MoveOperation.Start)

    def add_delta(self, text):
        # Не разбираем весь Markdown заново на каждом токене.
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(text)

    def _open_source(self, url):
        if url.isValid() and url.scheme() in ("https", "http") and url.host() and not url.userInfo():
            self.source_requested.emit(url)

    def _format_blocks(self):
        # По умолчанию Qt не переносит строки в блоках кода. Одна длинная
        # строка создавала горизонтальную прокрутку для всего ответа.
        self.code_blocks.clear()
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        while True:
            block = cursor.blockFormat()
            block.setNonBreakableLines(False)
            block.setLineHeight(120, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
            if block.hasProperty(QTextFormat.Property.BlockCodeFence):
                self.code_blocks.append(cursor.block())
                block.setBackground(QColor(self.theme.colors["code"]))
                block.setTextIndent(10)
                block.setRightMargin(2)
                block.setLineHeight(100, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
            elif cursor.blockNumber() and not cursor.currentList():
                block.setTopMargin(8)
            cursor.setBlockFormat(block)
            if not cursor.movePosition(QTextCursor.MoveOperation.NextBlock):
                break
        cursor.endEditBlock()

    def refresh_theme(self):
        # Меняем только фон кода, не заменяя текст во время стриминга.
        code = QTextBlockFormat()
        code.setBackground(QColor(self.theme.colors["code"]))
        for block in self.code_blocks:
            if block.isValid():
                QTextCursor(block).mergeBlockFormat(code)

    def loadResource(self, kind, url):
        # Ответ модели не должен подгружать изображения или локальные файлы.
        return None

    def fit(self, size):
        padding = 20 if self.objectName() == "user" else 0
        self.setFixedHeight(ceil(size.height()) + padding + 2)

    def wheelEvent(self, event):
        event.ignore()


class Answer(QWidget):
    """Один блок на весь ответ, от первого фрагмента до итогового Markdown."""

    def __init__(self, view, *, thinking=""):
        super().__init__(view.transcript)
        self.view = view
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.column = layout(self, gap=5)
        self.thoughts = None
        self.body = None
        if thinking:
            self._create_thoughts(thinking, opened=False)

    def _create_thoughts(self, text, *, opened):
        self.thoughts = Message(self, "thinking", text, self.view.theme)
        toggle = self.view.button("down" if opened else "right", "Показать или скрыть рассуждения",
                                  "Рассуждения", "thoughts", 14, "muted")
        toggle.setCheckable(True)
        toggle.setChecked(opened)
        self.thoughts.setVisible(opened)
        toggle.setFixedHeight(29)
        toggle.toggled.connect(self.thoughts.setVisible)
        toggle.toggled.connect(lambda expanded: self.view.theme.bind(
            toggle, "down" if expanded else "right", "muted"))
        self.column.insertWidget(0, toggle, alignment=Qt.AlignmentFlag.AlignLeft)
        self.column.insertWidget(1, self.thoughts)

    def add_delta(self, kind, text):
        if kind == "thinking":
            if self.thoughts is None:
                self._create_thoughts("", opened=True)
            self.thoughts.add_delta(text)
        elif kind == "reset":
            if self.body:
                self.body.clear()
                self.body.hide()
        elif kind == "content":
            if self.body is None:
                self.body = Message(self, "assistant", "", self.view.theme)
                self.body.source_requested.connect(self.view.source_requested.emit)
                self.column.addWidget(self.body)
            self.body.show()
            self.body.add_delta(text)

    def finish(self, role, text):
        if self.body is not None and self.body.objectName() != role:
            self.body.hide()
            self.body.deleteLater()
            self.body = None
        if not text:
            return
        if self.body is None:
            self.body = Message(self, role, text, self.view.theme)
            self.body.source_requested.connect(self.view.source_requested.emit)
            self.column.addWidget(self.body)
        else:
            self.body.render_text(text)
            self.body.show()
        controls = layout(row=True, gap=1)
        copy = self.view.button("copy", "Скопировать ответ", size=16, role="muted")
        copy.clicked.connect(lambda: self.view._copy(copy, text))
        controls.addWidget(copy)
        if role == "assistant":
            self.speaker = self.view.button("speaker", "Озвучить ответ", size=19, role="secondary")
            self.speaker.clicked.connect(lambda: self.view.speech_requested.emit(self, self.body.toPlainText()))
            controls.addWidget(self.speaker)
        controls.addStretch()
        self.column.addLayout(controls)

    def set_playing(self, playing):
        hint = "Остановить озвучку" if playing else "Озвучить ответ"
        self.speaker.setToolTip(hint)
        self.speaker.setAccessibleName(hint)
        self.view.theme.bind(self.speaker, "stop" if playing else "speaker", "danger" if playing else "secondary")


class ChatView(QWidget):
    """Отображение и действия пользователя. Ядро не зависит от Qt."""

    HISTORY_PAGE_SIZE = 60

    speech_requested = pyqtSignal(object, str)
    availability_changed = pyqtSignal()
    source_requested = pyqtSignal(object)

    def __init__(self, user_name):
        super().__init__()
        self.setObjectName("chat")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.settings = QSettings("Jarvis", "Jarvis")
        light = self.settings.value("ui/theme", "dark") == "light"
        self.theme = Theme(icon, light)
        self.setStyleSheet(self.theme.style(STYLE))
        self.setWindowIcon(icon("logo"))
        self._collapsed = None
        self._empty = True
        self._busy = True
        self._recording = False
        self.streaming = None

        window = layout(self, row=True)
        self.sidebar = QFrame()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(235)
        self._build_sidebar(user_name)
        window.addWidget(self.sidebar)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setHandleWidth(9)
        self.splitter.setChildrenCollapsible(False)
        self.workspace = layout(row=True)
        self.workspace.addWidget(self.splitter)
        window.addLayout(self.workspace, 1)
        self.chat_column = QWidget()
        self.chat_column.setMinimumWidth(340)
        self.splitter.addWidget(self.chat_column)
        main = layout(self.chat_column)
        self.web = BrowserPane(self.theme)
        self.splitter.addWidget(self.web)
        self.web.reveal.connect(self.reveal_browser)
        self.web.minimize.connect(self.minimize_browser)
        self.web.maximize.connect(self.toggle_maximize)
        self._browser_sizes = None
        self._build_header(main)
        self._build_messages(main)

        # На старте поле по центру. В диалоге всё свободное место занимает лента.
        self.home_top = QWidget()
        main.addWidget(self.home_top, 9)
        self.heading = label("Чем могу помочь?", "heading")
        self.heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        main.addWidget(self.heading)
        self.prompt_area = QWidget()
        self.prompt_area.setMaximumWidth(792)
        self._build_composer()
        self.preview = BrowserPreview(self.chat_column, self.prompt_area, self.theme)
        self.preview.setStyleSheet(self.theme.style(self.preview.STYLE))
        self.preview.restore.connect(self.reveal_browser)
        self.preview.dismiss.connect(self.web.dismiss)
        self.prompt_area.installEventFilter(self)
        prompt_row = layout(row=True)
        prompt_row.addWidget(self.prompt_area)
        main.addLayout(prompt_row)
        self.home_bottom = QWidget()
        main.addWidget(self.home_bottom, 11)
        self.footnote = label("JARVIS может ошибаться. Проверяйте важную информацию.", "footnote")
        self.footnote.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.footnote.setWordWrap(True)
        self.footnote.setFixedHeight(32)
        main.addWidget(self.footnote)

        self.line.submitted.connect(self.send.click)
        self.line.textChanged.connect(self._update_controls)
        self.collapse.clicked.connect(self.toggle_sidebar)
        self.expand.clicked.connect(self.toggle_sidebar)
        QShortcut("Ctrl+Shift+B", self, activated=self.toggle_browser)
        QShortcut("Ctrl+\\", self, activated=self.close_pane)
        QShortcut("Ctrl+N", self, activated=self.new_chat.click)
        QShortcut("Ctrl+K", self, activated=self.focus_search)
        self.chat_column.installEventFilter(self)
        self.set_empty(True)
        self._update_controls()

    def button(self, name, hint, text="", style="round", size=20, role="icon"):
        widget = QPushButton(text)
        if style == "send":
            widget.setIcon(icon(name, "#ffffff", "#858582"))
        else:
            self.theme.bind(widget, name, role)
        widget.setObjectName(style)
        widget.setIconSize(QSize(size, size))
        widget.setCursor(Qt.CursorShape.PointingHandCursor)
        widget.setToolTip(hint)
        widget.setAccessibleName(hint)
        if not text:
            widget.setFixedSize(29, 29)
        else:
            widget.setFixedHeight(34 if style == "nav" else 32)
        return widget

    def _theme_label(self):
        return "Тёмная тема" if self.theme.light else "Светлая тема"

    def _change_theme(self):
        light = not self.theme.light
        self.theme.set_light(light)
        self.light_theme.setText(self._theme_label())
        self.setStyleSheet(self.theme.style(STYLE))
        self.browser_panel.setStyleSheet(self.theme.style(self.browser_panel.STYLE))
        self.preview.setStyleSheet(self.theme.style(self.preview.STYLE))
        self.web.refresh_theme()
        self.theme.refresh_icons(self)
        self.set_status(self.status.full_text, self._ready)
        self.history.refresh_icons()
        for message in self.transcript.findChildren(Message):
            message.refresh_theme()
        self.settings.setValue("ui/theme", "light" if light else "dark")
        self.settings.sync()
        if self.settings.status() != QSettings.Status.NoError:
            self.warn("Тема изменена, но сохранить её для следующего запуска не удалось.")

    def _build_sidebar(self, user_name):
        column = layout(self.sidebar, margins=(8, 10, 8, 0), gap=1)
        top = layout(row=True, margins=(8, 0, 0, 10))
        logo = QLabel()
        self.theme.bind(logo, "logo", "text", 23)
        self.collapse = self.button("panel", "Свернуть панель", role="secondary")
        top.addWidget(logo)
        top.addStretch()
        top.addWidget(self.collapse)
        column.addLayout(top)
        self.new_chat = self.button("plus", "Новый чат (Ctrl+N)", "  Новый чат", "nav", 16)
        column.addWidget(self.new_chat)
        self.search = QLineEdit()
        self.search.setFixedHeight(34)
        self.search.setPlaceholderText("Поиск по чатам")
        self.search.setToolTip("Поиск по чатам (Ctrl+K)")
        self.search.setClearButtonEnabled(True)
        magnifier = QLabel(self.search)
        self.theme.bind(magnifier, "search", "icon", 16)
        magnifier.move(9, 9)
        magnifier.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        column.addWidget(self.search)
        self.files = self.button("folder", "Открыть папку workspace", "  Рабочая папка", "nav", 16)
        self.memory = self.button("memory", "Показать память JARVIS", "  Память", "nav", 16)
        column.addWidget(self.files)
        column.addWidget(self.memory)
        self.section = label("Недавние", "section")
        heading = layout(row=True)
        heading.addWidget(self.section)
        heading.addStretch()
        self.new_folder = self.button("folder", "Создать папку чатов", "  Папка +", "tools", 15)
        heading.addWidget(self.new_folder)
        column.addLayout(heading)
        self.history = ChatList(self.theme)
        self.new_folder.clicked.connect(lambda: self.history.folder_dialog())
        self.history.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.history.setIconSize(QSize(14, 14))
        self.history.setTextElideMode(Qt.TextElideMode.ElideRight)
        column.addWidget(self.history, 1)

        profile = QFrame()
        profile.setObjectName("profile")
        bottom = layout(profile, row=True, gap=10, margins=(9, 14, 0, 14))
        avatar = label(user_name[:1].upper(), "avatar")
        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        avatar.setFixedSize(28, 28)
        bottom.addWidget(avatar)
        name = label(user_name, "name")
        name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        name.setToolTip(user_name)
        bottom.addWidget(name, 1)
        self.options = self.button("more", "Настройки чата")
        bottom.addWidget(self.options)
        column.addWidget(profile)
        menu = QMenu(self)
        self.light_theme = menu.addAction(self._theme_label())
        self.light_theme.triggered.connect(self._change_theme)
        self.show_hints = menu.addAction("Быстрые подсказки")
        self.show_hints.setCheckable(True)
        self.show_hints.setChecked(True)
        self.show_hints.toggled.connect(self._update_layout)
        self.wake = menu.addAction(f"Слушать слово «{VOICE_WAKE_WORD}»")
        self.wake.setCheckable(True)
        self.wake.setToolTip("Микрофон будет ждать обращения до отключения или закрытия окна")
        self.options.clicked.connect(lambda: self._popup(menu, self.options))

    def _build_header(self, main):
        header = layout(row=True, gap=7, margins=(28, 10, 24, 9))
        self.expand = self.button("panel", "Показать панель", size=17)
        header.addWidget(self.expand)
        self.brand = label("JARVIS", "brand")
        header.addWidget(self.brand)
        header.addWidget(label("/", "title"))
        self.title = ElidedLabel("title", "Новый чат")
        header.addWidget(self.title, 1)
        self.voice = self.button("wave", "Голосовой чат (Ctrl+Shift+Space). Остановить — Esc",
                                 " Голосовой чат", "tools", 17)
        self.voice.setCheckable(True)
        self.voice.toggled.connect(lambda checked: self._fit_chat())
        header.addWidget(self.voice)
        self.browser = self.button("globe", "Показать или скрыть браузер (Ctrl+Shift+B)", " Браузер", "tools", 16)
        self.browser.setCheckable(True)
        header.addWidget(self.browser)
        main.addLayout(header)

    def _build_messages(self, main):
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page = QWidget()
        center = layout(page, row=True, margins=(28, 0, 28, 0))
        self.transcript = QWidget()
        self.transcript.setMaximumWidth(736)
        center.addWidget(self.transcript)
        self.messages = layout(self.transcript, gap=14, margins=(0, 7, 0, 12))
        self.messages.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.scroll.setWidget(page)
        bar = self.scroll.verticalScrollBar()
        self._follow = True
        self._history_distance = None
        bar.rangeChanged.connect(self._scroll_if_following)
        bar.valueChanged.connect(self._track_scroll)
        main.addWidget(self.scroll, 20)

    def _build_composer(self):
        outer = layout(self.prompt_area, gap=4, margins=(28, 13, 28, 7))
        self.browser_panel = BrowserPanel()
        self.browser_panel.setStyleSheet(self.theme.style(self.browser_panel.STYLE))
        outer.addWidget(self.browser_panel)
        self.composer = QFrame()
        self.composer.setObjectName("composer")
        box = layout(self.composer, gap=5, margins=(12, 6, 6, 6))
        self.attachments = ImageStrip(self.composer, editable=True)
        self.attachments.changed.connect(self._update_controls)
        box.addWidget(self.attachments)
        field = layout(row=True, gap=6)
        box.addLayout(field)
        self.line = PromptEdit()
        self.line.images_pasted.connect(self.add_images)
        field.addWidget(self.line, 1)
        self.send = self.button("enter", "Отправить (Enter)", style="send", size=17)
        self.stop_response = self.button("stop", "Остановить ответ (Esc)", style="send", size=18)
        self.set_generating(False)
        self.escape = QShortcut("Esc", self)
        QShortcut("Ctrl+Shift+Space", self, activated=self.voice.click)
        field.addWidget(self.send)
        field.addWidget(self.stop_response)
        outer.addWidget(self.composer)
        actions = layout(row=True, gap=2)
        self.attach = self.button("plus", "Прикрепить изображения или вставить скриншот (Ctrl+V)", size=17)
        self.attach.clicked.connect(self.choose_attachments)
        self.mic = self.button("mic", "Диктовать", size=16)
        self.tools = self.button("tune", "Инструменты JARVIS", " Инструменты", "tools", 15)
        self.read_tab = self.button("globe", "Запрашивать доступ к активной вкладке перед каждым ответом",
                               " Читать вкладку", "read", 14)
        self.read_tab.setCheckable(True)
        self.read_tab.toggled.connect(lambda checked: self.theme.bind(
            self.read_tab, "check" if checked else "globe", "accent" if checked else "secondary"))
        for control in (self.attach, self.mic, self.tools, self.read_tab):
            control.setFixedHeight(26)
            actions.addWidget(control)
        actions.addSpacing(6)
        self.status = ElidedLabel("status")
        self.status.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        actions.addWidget(self.status, 1)
        self.dot = QLabel()
        self.dot.setFixedSize(8, 8)
        actions.addSpacing(5)
        actions.addWidget(self.dot)
        actions.addSpacing(5)
        outer.addLayout(actions)
        self.set_status("Загрузка…")
        self.hints = QWidget()
        self.hints.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        choices = layout(self.hints, row=True, gap=9)
        choices.addStretch()
        self.tool_menu = QMenu(self)
        self.tools.clicked.connect(lambda: self._popup(self.tool_menu, self.tools))
        for name, role, title, prompt in SUGGESTIONS:
            choice = self.button(name, prompt.strip(), " " + title, "suggestion", 17, role)
            choice.clicked.connect(lambda _, p=prompt: self.insert_prompt(p))
            choices.addWidget(choice)
            action = self.tool_menu.addAction(title)
            self.theme.bind(action, name, role)
            action.triggered.connect(lambda _, p=prompt: self.insert_prompt(p))
        choices.addStretch()
        for title, prompt in (("Создать презентацию", "Создай презентацию на тему "),
                              ("Создать таблицу", "Создай таблицу Excel с ")):
            self.tool_menu.addAction(title).triggered.connect(lambda _, p=prompt: self.insert_prompt(p))
        self.tool_menu.addSeparator()
        self.workspace_image = self.tool_menu.addAction("Вставить имя картинки из рабочей папки")
        outer.addWidget(self.hints)

    def choose_attachments(self):
        names, _ = QFileDialog.getOpenFileNames(self, "Прикрепить изображения", "", IMAGE_FILTER)
        if names:
            self.add_images(names)

    def add_images(self, sources, *, prepared=False):
        if self._busy or self._recording:
            self.warn("Дождитесь окончания ответа или записи.")
            return
        if len(self.attachments.images) + len(sources) > MAX_IMAGES:
            self.warn(f"К одному сообщению можно прикрепить до {MAX_IMAGES} изображений.")
            return
        try:
            images = tuple(sources) if prepared else tuple(prepare_image(source) for source in sources)
        except (ValueError, OSError) as error:
            self.warn(str(error))
            return
        self.attachments.set_images(self.attachments.images + images)
        self.line.setFocus()

    def _popup(self, menu, anchor):
        point = anchor.rect().bottomLeft()
        if anchor.mapTo(self, point).y() > self.height() / 2:
            point.setY(-menu.sizeHint().height() - 6)
        menu.popup(anchor.mapToGlobal(point))

    def insert_prompt(self, text):
        self.line.moveCursor(QTextCursor.MoveOperation.End)
        if self.line.toPlainText().strip():
            self.line.insertPlainText(" ")
        self.line.insertPlainText(text)
        self.line.setFocus()

    def toggle_browser(self):
        if self.web.isHidden():
            self.browser.click()
        else:
            self.web.dismiss.emit()

    def close_pane(self):
        if not self.web.isHidden() or not self.preview.isHidden():
            self.web.dismiss.emit()

    def reveal_browser(self):
        if not self.web.isHidden():
            return
        self.preview.hide()
        self.web.show()
        self._update_layout()
        self.splitter.setSizes(self._browser_sizes or [560, 440])

    def minimize_browser(self):
        if self.web.isHidden() or self._busy or self._recording:
            return
        if not self.chat_column.isHidden():
            self._browser_sizes = self.splitter.sizes()
        self.chat_column.show()
        self.preview.capture(self.web)
        self.web.hide()
        self._update_layout()
        self.line.setFocus()

    def toggle_maximize(self):
        if self.web.isHidden():
            return
        restore = self.chat_column.isHidden()
        if not restore:
            self._browser_sizes = self.splitter.sizes()
        self.chat_column.setVisible(restore)
        self._update_layout()
        if restore:
            self.splitter.setSizes(self._browser_sizes)

    def hide_browser(self):
        if not self.web.isHidden() and not self.chat_column.isHidden():
            self._browser_sizes = self.splitter.sizes()
        self.read_tab.setChecked(False)
        self.preview.hide()
        self.chat_column.show()
        self.web.hide()
        self._update_layout()
        self.line.setFocus()

    def toggle_sidebar(self):
        self._collapsed = not self.sidebar.isHidden()
        if not self.web.isHidden() and self.width() < 980 and not self._collapsed:
            self.web.dismiss.emit()
        self._update_layout()

    def focus_search(self):
        if self.chat_column.isHidden():
            self.toggle_maximize()
        if not self.web.isHidden() and self.width() < 980:
            self.web.dismiss.emit()
        self._collapsed = False
        self._update_layout()
        self.search.setFocus()
        self.search.selectAll()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_layout()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Resize and obj is self.chat_column:
            self._fit_chat()
        elif obj is self.prompt_area and event.type() in (QEvent.Type.Move, QEvent.Type.Resize):
            if not self.preview.isHidden():
                self.preview.place()
        return super().eventFilter(obj, event)

    def _update_layout(self):
        browsing = not self.web.isHidden()
        expanded = self.chat_column.isHidden()
        gap = 9 if browsing else 0
        self.workspace.setContentsMargins(gap if expanded else 0, gap, gap, gap)
        self.web.set_expanded(expanded)
        self.browser.setChecked(browsing)
        self.theme.bind(self.browser, "globe", "accent" if browsing else "secondary")
        self.read_tab.setVisible(browsing or not self.preview.isHidden())
        self.footnote.setVisible(not browsing and self.preview.isHidden())
        collapsed = self._collapsed
        if collapsed is None:
            collapsed = self.width() < (1120 if browsing else 900)
        if expanded or (browsing and self.width() < 980):
            collapsed = True
        self.sidebar.setVisible(not collapsed)
        self.expand.setVisible(collapsed)
        self._fit_chat()

    def _fit_chat(self):
        width = self.chat_column.width()
        talking = self.voice.isChecked()
        self.theme.bind(self.voice, "stop" if talking else "wave", "danger" if talking else "secondary")
        self.voice.setText((" Завершить" if talking else " Голосовой чат") if width >= 580 else "")
        self.voice.setFixedWidth(137 if width >= 580 else 32)
        self.browser.setText(" Браузер" if width >= 465 else "")
        self.browser.setFixedWidth(93 if width >= 465 else 32)
        full_tools = width >= (540 if not self.read_tab.isHidden() else 410)
        self.tools.setText(" Инструменты" if full_tools else "")
        self.tools.setFixedWidth(123 if full_tools else 29)
        self.read_tab.setText(" Читать вкладку" if width >= 420 else " Вкладка")
        self.read_tab.setFixedWidth(135 if width >= 420 else 87)
        if not self.preview.isHidden():
            self.preview.place()
        self.hints.setVisible(self._empty and self.show_hints.isChecked()
                              and width >= max(740, self.hints.sizeHint().width() + 56))

    def set_empty(self, empty):
        self._empty = empty
        for widget in (self.heading, self.home_top, self.home_bottom):
            widget.setVisible(empty)
        self.scroll.setVisible(not empty)
        self._update_layout()

    def set_status(self, text, ready=False):
        self.status.set_full_text(text)
        self._ready = ready
        color = self.theme.colors["ready" if ready else "busy"]
        self.dot.setStyleSheet(f"background: {color}; border-radius: 3px;")

    def set_busy(self, busy, recording=False):
        self._busy, self._recording = busy, recording
        self.theme.bind(self.mic, "stop" if recording else "mic", "danger" if recording else "icon")
        self.mic.setToolTip("Завершить запись" if recording else "Диктовать")
        self._update_controls()
        self.availability_changed.emit()
        if not busy and not recording:
            self.line.setFocus()

    def _update_controls(self):
        available = not self._busy and not self._recording
        for widget in (self.new_chat, self.new_folder, self.history, self.memory, self.browser, self.read_tab, self.line,
                       self.tools, self.hints, self.attach):
            widget.setEnabled(available)
        self.web.minimize_button.setEnabled(available)
        self.web.maximize_button.setEnabled(available or self.chat_column.isHidden())
        self.mic.setEnabled(not self._busy)
        self.attachments.setEnabled(available)
        self.send.setEnabled(available and bool(self.line.toPlainText().strip() or self.attachments.images))

    def show_history(self, chats, current, folders=()):
        query = self.search.text().strip()
        self.history.populate(chats, folders, current, bool(query))
        for key, title, _, _ in chats:
            if key == current:
                self.title.set_full_text(title)
                break
        self.section.setText("Нет совпадений" if query and not chats else "Чаты")

    def show_chat(self, messages):
        self.streaming = None
        while self.messages.count():
            self.messages.takeAt(0).widget().deleteLater()
        first = next((text for role, text in messages if role == "user" and text), "Новый чат")
        self.title.set_full_text(first.splitlines()[0][:80])
        self.set_empty(not messages)
        # Текст остаётся доступен целиком. Виджеты создаём по мере чтения.
        self._history_distance = None
        self._earlier = list(messages)
        self.older_button = None
        self._follow = True
        self._add_history_page()
        self._scroll_if_following()

    def _add_history_page(self):
        start = max(0, len(self._earlier) - self.HISTORY_PAGE_SIZE)
        while start and self._earlier[start][0] != "user":
            start -= 1
        if start and self.older_button is None:
            self.older_button = QPushButton("Показать предыдущие сообщения")
            self.older_button.setFixedHeight(36)
            self.older_button.clicked.connect(self._load_earlier)
            self.messages.insertWidget(0, self.older_button)
        elif not start and self.older_button is not None:
            self.messages.removeWidget(self.older_button)
            self.older_button.hide()
            self.older_button.deleteLater()
            self.older_button = None

        offset = 1 if start else 0
        # Ответ и его рассуждения остаются одним виджетом. При остановке
        # до первого слова после рассуждений сразу идёт пометка об остановке.
        pending = None
        for role, text in self._earlier[start:]:
            if role == "thinking":
                pending = widget = Answer(self, thinking=text)
            elif pending is not None and role in ("assistant", "error"):
                pending.finish(role, text)
                pending = None
                continue
            else:
                pending = None
                widget = self._message_widget(role, text)
            self.messages.insertWidget(offset, widget)
            offset += 1
        del self._earlier[start:]

    def _load_earlier(self):
        # Оставляем на экране то же сообщение после вставки сверху.
        bar = self.scroll.verticalScrollBar()
        self._history_distance = bar.maximum() - bar.value()
        self._follow = False
        self._add_history_page()

    def append_message(self, role, text):
        if self._empty and role == "user" and text:
            self.title.set_full_text(text.splitlines()[0][:80])
        self.set_empty(False)
        widget = self._message_widget(role, text)
        self.messages.addWidget(widget)
        self._follow = True
        self._scroll_if_following()
        return widget

    def _message_widget(self, role, text):
        if role == "images":
            strip = ImageStrip(self.transcript)
            strip.attach_again.connect(lambda data: self.add_images([data], prepared=True))
            strip.set_images(text)
            return strip
        if role == "note":
            note = label(text, "note")
            note.setWordWrap(True)
            return note
        elif role == "user":
            line = QWidget(self.transcript)
            line.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
            row = layout(line, row=True)
            message = Message(line, role, text, self.theme)
            width = max(message.fontMetrics().horizontalAdvance(s) for s in text.split("\n"))
            message.setMaximumWidth(width + 39)
            row.addWidget(message, 6)
            row.addStretch(1)
            return line
        else:
            answer = Answer(self)
            answer.finish(role, text)
            return answer

    def set_generating(self, active):
        self.send.setVisible(not active)
        self.stop_response.setEnabled(active)
        self.stop_response.setVisible(active)

    def add_delta(self, kind, text):
        if self.streaming is None:
            self.streaming = Answer(self)
            self.messages.addWidget(self.streaming)
        self.streaming.add_delta(kind, text)
        self._scroll_if_following()

    def _show_browser_steps(self, steps):
        # Журнал существует только в текущем представлении чата.
        group = QWidget(self.transcript)
        group.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        column = layout(group, gap=4)
        toggle = self.button("right", "Показать или скрыть шаги браузера",
                        f" Шаги браузера · {len(steps.splitlines())}", "thoughts", 14, "muted")
        toggle.setCheckable(True)
        details = label(steps, "note")
        details.setWordWrap(True)
        details.hide()
        toggle.toggled.connect(details.setVisible)
        toggle.toggled.connect(lambda opened: self.theme.bind(toggle, "down" if opened else "right", "muted"))
        column.addWidget(toggle, alignment=Qt.AlignmentFlag.AlignLeft)
        column.addWidget(details)
        index = self.messages.indexOf(self.streaming) if self.streaming else -1
        self.messages.insertWidget(index, group)

    def finish_reply(self, kind, text):
        if self.browser_panel.running:
            steps = self.browser_panel.log.toPlainText()
            self.browser_panel.reset()
            if steps:
                self._show_browser_steps(steps)
        self.set_generating(False)
        role = "assistant" if kind in ("chat", "stopped") else kind
        answer = self.streaming
        if answer is not None:
            answer.finish(role, text)
            self.streaming = None
        elif text and kind != "empty":
            answer = self.append_message(role, text)
        if kind == "stopped":
            self.append_message("note", "Ответ остановлен.")
        return answer

    def _track_scroll(self, value):
        bar = self.scroll.verticalScrollBar()
        if self._history_distance != bar.maximum() - value:
            self._history_distance = None
        self._follow = value >= bar.maximum() - 2

    def _scroll_if_following(self):
        bar = self.scroll.verticalScrollBar()
        if self._follow:
            self._history_distance = None
            bar.setValue(bar.maximum())
        elif self._history_distance is not None:
            # Qt может уточнять высоту несколько раз после разбора Markdown.
            bar.setValue(bar.maximum() - self._history_distance)

    def _copy(self, copy, text):
        QApplication.clipboard().setText(text)
        self.theme.bind(copy, "check", "success")
        timer = QTimer(copy)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: self.theme.bind(copy, "copy", "muted"))
        timer.timeout.connect(timer.deleteLater)
        timer.start(1300)

    def show_memories(self, memories):
        dialog = QDialog(self)
        dialog.setWindowTitle("Память JARVIS")
        dialog.resize(510, 420)
        column = layout(dialog, gap=16, margins=(22, 22, 22, 22))
        column.addWidget(label("Память", "brand"))
        facts = QTextBrowser()
        facts.setPlainText("\n\n".join(f"[{m.id}]  {m.content}" for m in memories)
                           or "Память пока пуста.")
        column.addWidget(facts)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.open()

    def choose_image(self, root):
        return QFileDialog.getOpenFileName(
            self, "Выберите изображение в рабочей папке", root,
            IMAGE_FILTER,
        )[0]

    def warn(self, text):
        popup = QMessageBox(QMessageBox.Icon.Warning, "JARVIS", "", parent=self)
        popup.setTextFormat(Qt.TextFormat.PlainText)
        popup.setText(text)
        popup.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        popup.open()
