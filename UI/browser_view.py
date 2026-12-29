"""Боковая панель Chromium. Все операции WebEngine выполняются в потоке GUI."""

from concurrent.futures import Future, TimeoutError
from urllib.parse import quote_plus

from PyQt6.QtCore import (
    QBuffer, QEvent, QIODevice, QPointF, QRectF, QSize, Qt, QUrl, pyqtSignal, pyqtSlot,
)
from PyQt6.QtGui import QColor, QKeyEvent, QMouseEvent, QPainter, QPainterPath, QRegion, QShortcut
from PyQt6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QProgressBar, QPushButton,
    QSizePolicy, QStackedWidget, QTabBar, QVBoxLayout, QWidget,
)

# QtWebEngineWidgets нужно импортировать до QApplication. При отсутствии
# пакета окно чата, память, озвучка и обычный поиск остаются доступны.
try:
    from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineScript
    from PyQt6.QtWebEngineWidgets import QWebEngineView
except ImportError:
    QWebEngineView = None

from tools.browser import BrowserStopped, BrowserUnavailable, origin, profile_path
from tools.browser_page import page_script


INSTALL = "Для встроенного браузера установите python -m pip install -U PyQt6-WebEngine и перезапустите JARVIS."

STYLE = """
QFrame#web { background: $surface; border: 1px solid $border; border-radius: 9px; }
QLineEdit#location { padding: 0 6px; background: transparent; border: 1px solid transparent;
                     border-radius: 6px; font-size: 13px; color: $text; placeholder-text-color: $muted; }
QLineEdit#location:hover { background: $hover; }
QLineEdit#location:focus { background: $canvas; border-color: $focus; }
QPushButton#webAction { border-radius: 5px; color: $muted; font-size: 12px; }
QPushButton#webAction:hover, QPushButton#tabClose:hover { background: $selected; }
QTabBar::tab { background: transparent; padding: 5px 8px; margin-right: 3px;
               border-radius: 6px; color: $muted; font-size: 12px; }
QTabBar::tab:selected { background: $selected; color: $heading; }
QTabBar::tab:!selected:hover { background: $hover; }
QProgressBar { background: $line; border: none; }
QProgressBar::chunk { background: $ready; }
QLabel#webTitle { font-size: 19px; font-weight: 600; }
QLabel#webHint { color: $muted; font-size: 13px; }
QPushButton#tabClose { border-radius: 4px; }
"""


def create_profile(parent):
    path = profile_path()
    path.mkdir(parents=True, exist_ok=True)
    profile = QWebEngineProfile("Jarvis", parent)
    profile.setPersistentStoragePath(str(path))
    profile.setCachePath(str(path / "Cache"))
    return profile


def address_url(text):
    text = text.strip()
    if not text:
        return QUrl()
    if ":" not in text and (" " in text or "." not in text):
        return QUrl("https://duckduckgo.com/?q=" + quote_plus(text))
    url = QUrl.fromUserInput(text if "://" in text else "https://" + text)
    if not url.isValid() or not origin(bytes(url.toEncoded()).decode()):
        return QUrl()
    return url


if QWebEngineView is not None:
    class WebPage(QWebEnginePage):
        def acceptNavigationRequest(self, url, kind, main_frame):
            if not main_frame:
                return True
            return url.toString() == "about:blank" or bool(origin(bytes(url.toEncoded()).decode()))

    class WebTab(QWebEngineView):
        def __init__(self, pane, number):
            super().__init__(pane.stack)
            self.pane = pane
            self.number = number
            self.generation = 0
            self.setPage(WebPage(pane.profile, self))
            self.page().setBackgroundColor(QColor("white"))
            self.loadStarted.connect(self._started)
            self.page().windowCloseRequested.connect(lambda: pane.close_tab(pane.stack.indexOf(self)))

        def _started(self):
            self.generation += 1

        def createWindow(self, kind):
            # В том числе ссылки target="_blank" и всплывающие окна входа.
            return None if self.pane.closing else self.pane.new_tab()

        def identity(self):
            return self.number, self.generation, bytes(self.url().toEncoded()).decode()


class BrowserPane(QFrame):
    reveal = pyqtSignal()
    dismiss = pyqtSignal()
    minimize = pyqtSignal()
    maximize = pyqtSignal()
    requested = pyqtSignal(str, object, object)

    def __init__(self, theme):
        super().__init__()
        self.theme = theme
        self.setObjectName("web")
        self.setStyleSheet(theme.style(STYLE))
        self.setMinimumWidth(280)
        self.profile = None
        self.serial = 0
        self.page_count = 0
        self.gate = None
        self.closing = False
        self.requested.connect(self._dispatch, Qt.ConnectionType.QueuedConnection)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)

        def tool(layout, name, hint, callback):
            btn = QPushButton()
            btn.setObjectName("webAction")
            btn.setToolTip(hint)
            btn.setAccessibleName(hint)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedSize(26, 26)
            theme.bind(btn, name, "secondary")
            btn.setIconSize(QSize(16, 16))
            btn.clicked.connect(callback)
            layout.addWidget(btn)
            return btn

        # В обычном режиме всё управление помещается в одну строку.
        nav = QHBoxLayout()
        nav.setSpacing(1)
        nav.setContentsMargins(5, 4, 5, 4)
        box.addLayout(nav)
        self.tab_list = tool(nav, "globe", "Вкладки и новая вкладка", self._show_tabs)
        self.tab_list.setText("⌄")
        self.tab_list.setFixedWidth(40)
        self.back = tool(nav, "back", "Назад", lambda: self.active().back())
        self.forward = tool(nav, "forward", "Вперёд", lambda: self.active().forward())
        self.address = QLineEdit()
        self.address.setObjectName("location")
        self.address.setAccessibleName("Адрес сайта или поиск")
        self.address.setPlaceholderText("Адрес сайта или поиск")
        self.address.setFixedHeight(28)
        self.address.returnPressed.connect(self.navigate)
        nav.addWidget(self.address, 1)
        self.reload = tool(nav, "reload", "Обновить", self.refresh)
        self.more = tool(nav, "more", "Параметры браузера", self._show_options)
        self.minimize_button = tool(nav, "minus", "Свернуть в миниатюру", self.minimize.emit)
        self.maximize_button = tool(nav, "maximize", "Развернуть", self.maximize.emit)
        self.hide_button = tool(nav, "close", "Скрыть браузер и отключить чтение (Ctrl+\\)", self.dismiss.emit)
        self.menu = QMenu(self)

        self.tab_row = QWidget()
        top = QHBoxLayout(self.tab_row)
        top.setContentsMargins(6, 0, 6, 5)
        top.setSpacing(3)
        box.addWidget(self.tab_row)
        self.tab_row.hide()
        self.tabs = QTabBar()
        self.tabs.setDocumentMode(True)
        self.tabs.setExpanding(False)
        self.tabs.setElideMode(Qt.TextElideMode.ElideRight)
        self.tabs.setDrawBase(False)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        top.addWidget(self.tabs, 1)
        self.add = tool(top, "plus", "Новая вкладка", self.add_blank)
        self.progress = QProgressBar()
        self.progress.setFixedHeight(2)
        self.progress.setTextVisible(False)
        box.addWidget(self.progress)
        self.stack = QStackedWidget()
        box.addWidget(self.stack, 1)

        self.welcome = QWidget()
        welcome = QVBoxLayout(self.welcome)
        welcome.setContentsMargins(16, 10, 16, 10)
        welcome.addStretch()
        globe = QLabel()
        theme.bind(globe, "globe", "muted", 35)
        globe.setAlignment(Qt.AlignmentFlag.AlignCenter)
        welcome.addWidget(globe)
        for text, name in (("Новая вкладка", "webTitle"),
                           ("Введите адрес или запрос в строке сверху.\nДля быстрого перехода нажмите Ctrl+L.", "webHint")):
            label = QLabel(text)
            label.setObjectName(name)
            label.setWordWrap(True)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            welcome.addWidget(label)
        welcome.addStretch()
        box.addWidget(self.welcome, 1)

        self.tabs.currentChanged.connect(self.select)
        QShortcut("Ctrl+Tab", self, activated=self.next_tab)
        QShortcut("Ctrl+L", self, activated=self.focus_address)
        QShortcut("Ctrl+T", self, activated=self.add_blank)
        QShortcut("Ctrl+W", self, activated=lambda: self.close_tab(self.tabs.currentIndex()))
        self.hide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # WebEngine рисует собственную непрозрачную поверхность до краёв виджета.
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(self.rect()), 9, 9)
        self.setMask(QRegion(shape.toFillPolygon().toPolygon()))
        self.back.setVisible(self.width() >= 410)
        self.forward.setVisible(self.width() >= 410)
        self.minimize_button.setVisible(self.width() >= 340)

    def refresh_theme(self):
        self.setStyleSheet(self.theme.style(STYLE))
        for index in range(self.stack.count()):
            self.update_title(self.stack.widget(index))

    def set_expanded(self, expanded):
        self.theme.bind(self.maximize_button, "restore" if expanded else "maximize", "secondary")
        hint = "Показать рядом с чатом" if expanded else "Развернуть"
        self.maximize_button.setToolTip(hint)
        self.maximize_button.setAccessibleName(hint)

    def _show_tabs(self):
        menu = self.menu
        menu.clear()
        for i in range(self.tabs.count()):
            action = menu.addAction(self.tabs.tabIcon(i), self.tabs.tabText(i))
            action.setCheckable(True)
            action.setChecked(i == self.tabs.currentIndex())
            action.triggered.connect(lambda _, index=i: self.tabs.setCurrentIndex(index))
        menu.addSeparator()
        menu.addAction(self.theme.icon("plus"), "Новая вкладка\tCtrl+T", self.add_blank)
        menu.addAction("Закрыть вкладку\tCtrl+W", lambda: self.close_tab(self.tabs.currentIndex()))
        menu.popup(self.tab_list.mapToGlobal(self.tab_list.rect().bottomLeft()))

    def _show_options(self):
        menu = self.menu
        menu.clear()
        if self.back.isHidden():
            for btn in (self.back, self.forward):
                menu.addAction(btn.toolTip(), btn.click).setEnabled(btn.isEnabled())
            menu.addSeparator()
        menu.addAction(self.theme.icon("plus"), "Новая вкладка\tCtrl+T", self.add_blank)
        menu.addAction("Свернуть в миниатюру", self.minimize_button.click).setEnabled(self.minimize_button.isEnabled())
        menu.addSeparator()
        menu.addAction("Увеличить", lambda: self.zoom(0.1))
        menu.addAction("Уменьшить", lambda: self.zoom(-0.1))
        menu.addAction(f"Сбросить масштаб ({self.active().zoomFactor():.0%})", lambda: self.zoom(0))
        point = self.more.rect().bottomRight()
        point.setX(point.x() - menu.sizeHint().width())
        menu.popup(self.more.mapToGlobal(point))

    def next_tab(self):
        if self.tabs.count():
            self.tabs.setCurrentIndex((self.tabs.currentIndex() + 1) % self.tabs.count())

    def active(self):
        return self.stack.currentWidget()

    def ensure(self):
        if self.closing:
            raise BrowserStopped
        if QWebEngineView is None:
            raise BrowserUnavailable(INSTALL)
        if self.profile is None:
            self.profile = create_profile(self)
            self.profile.downloadRequested.connect(lambda download: download.cancel())
        if not self.stack.count():
            self.new_tab()
        if self.isHidden():
            self.reveal.emit()

    def new_tab(self):
        self.serial += 1
        view = WebTab(self, self.serial)
        self.page_count += 1
        view.page().destroyed.connect(self._page_destroyed)
        self.stack.addWidget(view)
        view.titleChanged.connect(lambda: self.update_title(view))
        view.iconChanged.connect(lambda: self.update_title(view))
        view.urlChanged.connect(lambda: self.update_nav(view, True))
        view.loadStarted.connect(lambda: self.update_nav(view))
        view.loadFinished.connect(lambda: self.update_nav(view))
        view.loadProgress.connect(lambda n: self.progress.setValue(n if n < 100 else 0)
                                  if view is self.active() else None)
        index = self.tabs.addTab(self.theme.icon("globe", "muted"), "Новая вкладка")
        close = QPushButton()
        self.theme.bind(close, "close", "secondary")
        close.setObjectName("tabClose")
        close.setFixedSize(18, 18)
        close.setIconSize(QSize(13, 13))
        close.setToolTip("Закрыть вкладку")
        close.clicked.connect(lambda: self.close_tab(self.stack.indexOf(view)))
        self.tabs.setTabButton(index, QTabBar.ButtonPosition.RightSide, close)
        self.tabs.setCurrentIndex(index)
        self.tab_row.setVisible(self.tabs.count() > 1)
        return view

    def add_blank(self):
        self.new_tab()
        self.focus_address()

    def close_tab(self, index):
        if index < 0 or index >= self.stack.count():
            return
        view = self.stack.widget(index)
        view.stop()
        self.stack.removeWidget(view)
        self.menu.hide()
        self.tabs.removeTab(index)
        self.tab_row.setVisible(self.tabs.count() > 1)
        view.deleteLater()
        if not self.stack.count():
            self.dismiss.emit()
        else:
            self.select(self.tabs.currentIndex())

    def select(self, index):
        if index >= 0:
            self.stack.setCurrentIndex(index)
            self.update_nav(self.active(), True)
            self.update_title(self.active())

    def update_title(self, view):
        index = self.stack.indexOf(view)
        if index >= 0:
            title = view.title() or view.url().host() or "Новая вкладка"
            self.tabs.setTabText(index, title[:48].replace("&", "&&"))
            self.tabs.setTabIcon(index, self.theme.icon("globe", "muted") if view.icon().isNull() else view.icon())

    def update_nav(self, view, location=False):
        if view is not self.active():
            return
        if location:
            self.address.setText(view.url().toDisplayString())
            self.address.setCursorPosition(0)
        loading = view.page().isLoading()
        blank = view.url().isEmpty() and not loading
        self.welcome.setVisible(blank)
        self.stack.setVisible(not blank)
        self.back.setEnabled(view.history().canGoBack())
        self.forward.setEnabled(view.history().canGoForward())
        self.reload.setEnabled(not blank)
        self.theme.bind(self.reload, "close" if loading else "reload", "secondary")
        self.reload.setToolTip("Остановить загрузку" if loading else "Обновить")
        if not loading:
            self.progress.setValue(0)

    def focus_address(self):
        self.address.setFocus()
        self.address.selectAll()

    def refresh(self):
        view = self.active()
        if view.page().isLoading():
            view.stop()
        else:
            view.reload()

    def zoom(self, delta):
        view = self.active()
        factor = view.zoomFactor() + delta if delta else 1
        view.setZoomFactor(max(0.5, min(2, factor)))
        self.update_nav(view)

    def navigate(self):
        url = address_url(self.address.text())
        if url.isEmpty():
            self.address.clear()
            self.address.setPlaceholderText("Нужен публичный HTTPS-адрес")
            return
        self.address.setPlaceholderText("Адрес сайта или поиск")
        self.address.setText(url.toDisplayString())
        self.address.setCursorPosition(0)
        self.active().setUrl(url)
        self.active().setFocus()

    def open_url(self, url):
        self.ensure()
        view = self.active()
        if not view.url().isEmpty() or view.page().isLoading():
            view = self.new_tab()
        view.setUrl(url)

    def _tabs(self, operation, args):
        views = [self.stack.widget(i) for i in range(self.stack.count())]
        if operation == "list_tabs":
            return [(v.identity(), v.title(), v is self.active()) for v in views]
        for index, tab in enumerate(views):
            if operation == "switch_tab" and tab.number == args[0]:
                self.tabs.setCurrentIndex(index)
                return True
            if operation == "close_tab" and tab.identity() == args[0] and len(views) > 1:
                self.close_tab(index)
                return True
        return False

    @staticmethod
    def _capture(view, elements):
        """Копия только активной вкладки. Метки рисуем на копии, без правок сайта."""
        frame = view.grab().toImage()
        if frame.isNull():
            return None
        frame.setDevicePixelRatio(1)
        if frame.width() > 1120 or frame.height() > 900:
            frame = frame.scaled(1120, 900, Qt.AspectRatioMode.KeepAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
        scale = view.zoomFactor() * frame.width() / view.width()
        painter = QPainter(frame)
        try:
            font = painter.font()
            font.setPixelSize(13)
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(QColor("white"))
            for item in elements:
                x, y = item["pos"]
                rect = QRectF(max(0, min(frame.width()-23, x*scale-12)),
                              max(0, min(frame.height()-18, y*scale-24)), 23, 18)
                painter.fillRect(rect, QColor("#164ace"))
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, str(item["id"]))
        finally:
            painter.end()
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if frame.save(buffer, "JPEG", 86):
            return bytes(buffer.data().toBase64()).decode("ascii")
        return None

    def _input(self, view, params, result):
        action, _, info, _ = params
        if action == "open_link":
            self.open_url(QUrl(info["href"]))
            return True
        if action == "fill":
            return True
        # События идут только поверхности WebEngine. Системный курсор и
        # клавиатура пользователя остаются на месте.
        target = view.focusProxy()
        if not target or not target.isVisible():
            return False
        none = Qt.KeyboardModifier.NoModifier
        if action == "enter":
            for event in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
                QApplication.sendEvent(target, QKeyEvent(event, Qt.Key.Key_Return, none, "\r"))
            return True
        x, y = result
        pos = QPointF(x, y) * view.zoomFactor()
        if not target.rect().contains(pos.toPoint()):
            return False
        left, empty = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
        events = ([(QEvent.Type.MouseMove, empty, empty)] if action == "hover" else
                  [(QEvent.Type.MouseButtonPress, left, left), (QEvent.Type.MouseButtonRelease, left, empty)])
        for event, button, buttons in events:
            QApplication.sendEvent(target, QMouseEvent(event, pos, target.mapToGlobal(pos), button, buttons, none))
        return True

    def call(self, operation, *args):
        """Вызывается только в рабочем потоке. GUI не ждёт ответа модели."""
        future = Future()
        self.requested.emit(operation, args, future)
        try:
            return future.result(timeout=10)
        except TimeoutError:
            future.cancel()
            raise BrowserUnavailable("Вкладка не ответила. Проверьте страницу.") from None

    @pyqtSlot(str, object, object)
    def _dispatch(self, operation, args, future):
        if future.cancelled():
            return
        try:
            if self.closing:
                raise BrowserStopped
            if operation == "show":
                self.ensure()
                future.set_result(True)
                return
            self.gate.check()
            if operation == "open":
                self.open_url(QUrl(args[0]))
                future.set_result(True)
                return
            view = self.active()
            if self.isHidden() or view is None:
                raise BrowserStopped
            if operation == "current":
                future.set_result((view.identity(), view.page().isLoading()))
                return
            if operation in ("list_tabs", "switch_tab", "close_tab"):
                future.set_result(self._tabs(operation, args))
                return
            expected, *params = args
            if view.identity() != expected or view.page().isLoading():
                future.set_result(False)
                return
            if operation == "back":
                can_go = view.history().canGoBack()
                if can_go:
                    view.back()
                future.set_result(can_go)
                return
            script = page_script(operation, expected[2], params)
            world = QWebEngineScript.ScriptWorldId.ApplicationWorld.value

            def complete(result):
                if future.done():
                    return
                try:
                    self.gate.check()
                    if (self.closing or self.isHidden() or self.active() is not view
                            or view.identity() != expected or view.page().isLoading()):
                        result = False
                    elif result and operation == "act":
                        result = self._input(view, params, result)
                    elif result and operation == "read" and result.pop("capture", False) and view.isVisible():
                        result["image"] = self._capture(view, result["elements"])
                    if not future.done():
                        future.set_result(result)
                except Exception as error:
                    if not future.done():
                        future.set_exception(error)

            view.page().runJavaScript(script, world, complete)
        except Exception as error:
            if not future.done():
                future.set_exception(error)

    def _page_destroyed(self):
        self.page_count -= 1
        self._release_profile()

    def shutdown(self):
        if self.closing:
            return
        self.closing = True
        while self.stack.count():
            self.close_tab(self.stack.count() - 1)
        self._release_profile()

    def _release_profile(self):
        # deleteLater из вложенного цикла Qt может опередить закрытие вкладок.
        if self.closing and not self.page_count and self.profile is not None:
            self.profile.deleteLater()
            self.profile = None


class BrowserPreview(QFrame):
    """Локальная миниатюра. Изображение не сохраняется и не попадает в чат."""

    restore = pyqtSignal()
    dismiss = pyqtSignal()

    STYLE = """
    QFrame#preview { background: $surface; border: 1px solid $border; border-radius: 9px; }
    QLabel { color: $text; font-size: 12px; }
    QPushButton { border-radius: 5px; }
    QPushButton:hover { background: $selected; }
    """

    def __init__(self, parent, composer, theme):
        super().__init__(parent)
        self.composer = composer
        self.setObjectName("preview")
        self.left = self.top = False
        self.setFixedSize(220, 151)
        box = QVBoxLayout(self)
        box.setContentsMargins(5, 3, 5, 5)
        box.setSpacing(2)
        header = QHBoxLayout()
        header.setSpacing(2)
        self.title = QLabel()
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        header.addWidget(self.title, 1)
        for name, hint, signal in (("maximize", "Восстановить браузер", self.restore),
                                   ("close", "Скрыть браузер и отключить чтение", self.dismiss)):
            button = QPushButton()
            theme.bind(button, name, "text")
            button.setFixedSize(24, 24)
            button.setIconSize(QSize(15, 15))
            button.setToolTip(hint)
            button.setAccessibleName(hint)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(signal.emit)
            header.addWidget(button)
        box.addLayout(header)
        self.picture = QLabel()
        self.picture.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self.picture.setFixedSize(208, 115)
        self.picture.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        box.addWidget(self.picture)
        self.setToolTip("Нажмите, чтобы открыть. Перетащите в другой угол чата.")
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.offset = None
        self.hide()

    def capture(self, web):
        source = web.welcome if web.welcome.isVisible() else web.active()
        title = web.active().url().host() or "Новая вкладка"
        self.title.setText(self.title.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, 150))
        pixmap = source.grab()
        self.picture.setPixmap(pixmap.scaled(
            self.picture.size() * pixmap.devicePixelRatio(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation))
        self.show()
        self.raise_()

    def hideEvent(self, event):
        self.picture.clear()
        super().hideEvent(event)

    def place(self):
        parent = self.parentWidget()
        # Длинный черновик может поднять редактор. Никогда не закрываем его.
        space_above = self.composer.y() - 66
        space_below = parent.height() - self.composer.geometry().bottom() - 20
        compact = max(space_above, space_below) < 151
        self.picture.setVisible(not compact)
        self.setFixedHeight(33 if compact else 151)
        if space_below >= self.height() and (not self.top or space_above < self.height()):
            y = parent.height() - self.height() - 16
        elif self.top:
            y = 58
        else:
            y = max(58, self.composer.y() - self.height() - 8)
        self.move(16 if self.left else parent.width() - self.width() - 16, y)

    def mousePressEvent(self, event):
        self.offset = event.position().toPoint()
        self.dragging = False

    def mouseMoveEvent(self, event):
        if self.offset is None:
            return
        diff = event.position().toPoint() - self.offset
        if self.dragging or diff.manhattanLength() > 5:
            self.dragging = True
            self.move(self.pos() + diff)

    def mouseReleaseEvent(self, event):
        if self.offset is None:
            return
        self.offset = None
        if self.dragging:
            center = self.parentWidget().rect().center()
            self.left = self.geometry().center().x() < center.x()
            self.top = self.geometry().center().y() < center.y()
            self.place()
        else:
            self.restore.emit()
