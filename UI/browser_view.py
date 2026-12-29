"""Боковая панель Chromium. Все операции WebEngine выполняются в потоке GUI."""

from concurrent.futures import Future, InvalidStateError, TimeoutError
from urllib.parse import quote_plus

from PyQt6.QtCore import QSize, Qt, QUrl, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QColor, QShortcut
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QProgressBar, QPushButton,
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
QFrame#web { background: #191919; }
QFrame#webToolbar { background: #242424; }
QLineEdit#location { padding: 0 11px; background: #151515; border: 1px solid #393939;
                     border-radius: 15px; font-size: 13px; placeholder-text-color: #9c9c9c; }
QLineEdit#location:focus { border-color: #559c87; }
QPushButton#webAction { border-radius: 7px; color: #b7b7b7; font-size: 12px; }
QPushButton#webAction:hover { background: #363636; }
QTabBar::tab { background: transparent; padding: 7px 10px; margin-right: 3px;
               border-top-left-radius: 9px; border-top-right-radius: 9px;
               color: #aaa; font-size: 13px; }
QTabBar::tab:selected { background: #242424; color: #fff; }
QTabBar::tab:!selected:hover { background: #2d2d2d; }
QProgressBar { background: #333; border: none; }
QProgressBar::chunk { background: #65cfad; }
QLabel#webTitle { font-size: 22px; font-weight: 600; }
QLabel#webHint { color: #aaa; font-size: 13px; }
QPushButton#read { border-radius: 12px; padding: 5px 10px; font-size: 12px; color: #bbb; background: #303030; }
QPushButton#read:checked { color: #acf0d6; background: #1c3c33; }
QPushButton#read:hover { border: 1px solid #769389; }
QPushButton#tabClose:hover { background: #454545; border-radius: 4px; }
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
    requested = pyqtSignal(str, object, object)

    def __init__(self, icon):
        super().__init__()
        self.setObjectName("web")
        self.setStyleSheet(STYLE)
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

        def row(top=0, bottom=0, toolbar=False):
            frame = QFrame()
            if toolbar:
                frame.setObjectName("webToolbar")
            layout = QHBoxLayout(frame)
            layout.setContentsMargins(9, top, 9, bottom)
            layout.setSpacing(3)
            box.addWidget(frame)
            return layout

        def tool(layout, name, hint, callback):
            btn = QPushButton()
            btn.setObjectName("webAction")
            btn.setToolTip(hint)
            btn.setAccessibleName(hint)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedSize(29, 29)
            btn.setIcon(icon(name, "#d0d0d0"))
            btn.setIconSize(QSize(17, 17))
            btn.clicked.connect(callback)
            layout.addWidget(btn)
            return btn

        top = row(9)
        self.tabs = QTabBar()
        self.tabs.setDocumentMode(True)
        self.tabs.setExpanding(False)
        self.tabs.setElideMode(Qt.TextElideMode.ElideRight)
        self.tabs.setDrawBase(False)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        top.addWidget(self.tabs, 1)
        self.add = tool(top, "plus", "Новая вкладка", self.add_blank)
        self.hide_button = tool(top, "panelRight", "Скрыть браузер и отключить чтение", lambda: self.dismiss.emit())

        nav = row(7, 7, True)
        self.back = tool(nav, "back", "Назад", lambda: self.active().back())
        self.forward = tool(nav, "forward", "Вперёд", lambda: self.active().forward())
        self.reload = tool(nav, "reload", "Обновить", self.refresh)
        self.address = QLineEdit()
        self.address.setObjectName("location")
        self.address.setPlaceholderText("Адрес сайта или поиск")
        self.address.setClearButtonEnabled(True)
        self.address.setFixedHeight(32)
        self.address.returnPressed.connect(self.navigate)
        nav.addWidget(self.address, 1)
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
        globe.setPixmap(icon("globe", "#7ed3b6").pixmap(46, 46))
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

        bottom = row(5, 5)
        self.read_tab = QPushButton("Читать вкладку")
        self.read_tab.setObjectName("read")
        self.read_tab.setCheckable(True)
        self.read_tab.setCursor(Qt.CursorShape.PointingHandCursor)
        self.read_tab.setIconSize(QSize(14, 14))
        self.read_tab.setIcon(icon("globe", "#bbb"))
        self.read_tab.toggled.connect(lambda checked: self.read_tab.setIcon(
            icon("check", "#acf0d6") if checked else icon("globe", "#bbb")))
        self.read_tab.setToolTip("Запрашивать доступ к активной вкладке перед каждым ответом в этом чате")
        bottom.addWidget(self.read_tab)
        bottom.addStretch()
        tool(bottom, "minus", "Уменьшить", lambda: self.zoom(-0.1))
        self.scale = QPushButton("100%")
        self.scale.setObjectName("webAction")
        self.scale.setFixedSize(47, 28)
        self.scale.setToolTip("Сбросить масштаб")
        self.scale.clicked.connect(lambda: self.zoom(0))
        bottom.addWidget(self.scale)
        tool(bottom, "plus", "Увеличить", lambda: self.zoom(0.1))
        self.tabs.currentChanged.connect(self.select)
        QShortcut("Ctrl+L", self, activated=self.focus_address)
        QShortcut("Ctrl+T", self, activated=self.add_blank)
        QShortcut("Ctrl+W", self, activated=lambda: self.close_tab(self.tabs.currentIndex()))
        self.icon = icon
        self.hide()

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
        index = self.tabs.addTab(self.icon("globe", "#aaa"), "Новая вкладка")
        close = QPushButton(self.icon("close", "#bbb"), "")
        close.setObjectName("tabClose")
        close.setFixedSize(18, 18)
        close.setIconSize(QSize(13, 13))
        close.setToolTip("Закрыть вкладку")
        close.clicked.connect(lambda: self.close_tab(self.stack.indexOf(view)))
        self.tabs.setTabButton(index, QTabBar.ButtonPosition.RightSide, close)
        self.tabs.setCurrentIndex(index)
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
        self.tabs.removeTab(index)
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
            self.tabs.setTabIcon(index, self.icon("globe", "#aaa") if view.icon().isNull() else view.icon())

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
        self.reload.setIcon(self.icon("close" if loading else "reload", "#d0d0d0"))
        self.reload.setToolTip("Остановить загрузку" if loading else "Обновить")
        if not loading:
            self.progress.setValue(0)
        self.scale.setText(f"{view.zoomFactor():.0%}")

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
            view.page().runJavaScript(script, world, lambda result: self.complete(future, result))
        except Exception as error:
            if not future.done():
                future.set_exception(error)

    @staticmethod
    def complete(future, result):
        try:
            future.set_result(result)
        except InvalidStateError:
            pass  # Вкладка ответила уже после таймаута.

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
