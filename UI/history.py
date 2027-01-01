"""Список чатов и папок. Все изменения передаются рабочему потоку."""

from collections import defaultdict

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QInputDialog, QListWidget, QListWidgetItem, QMenu, QMessageBox, QStyledItemDelegate


KEY = Qt.ItemDataRole.UserRole
ICON = KEY + 1
FOLDER = KEY + 2


class ChatDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        if index.data(FOLDER):
            option.rect = option.rect.adjusted(14, 0, 0, 0)
        super().paint(painter, option, index)


class ChatList(QListWidget):
    organize = pyqtSignal(str, int, object)
    open_chat = pyqtSignal(int)

    def __init__(self, theme):
        super().__init__()
        self.theme = theme
        self.setItemDelegate(ChatDelegate(self))
        self.folders = {}
        self.collapsed = set()
        self.searching = False
        self.itemClicked.connect(self.activate)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self.context_menu)
        self.setToolTip("Правая кнопка мыши открывает действия с чатом или папкой")

    def refresh_icons(self):
        for i in range(self.count()):
            item = self.item(i)
            if name := item.data(ICON):
                item.setIcon(self.theme.icon(name, "muted"))

    def populate(self, rows, folders, current, searching):
        self.clear()
        self.folders = dict(folders)
        self.collapsed.intersection_update(self.folders)
        self.searching = searching
        groups = defaultdict(list)
        for key, title, pinned, folder in rows:
            groups[folder].append((key, title, pinned))

        for folder in [*self.folders, None]:
            if searching and not groups[folder]:
                continue
            if folder:
                header = QListWidgetItem(self)
                header.setData(KEY, -folder)
                header.setData(ICON, "folder")
                header.setToolTip(self.folders[folder] + "\nПравая кнопка — действия с папкой")
                self.update_header(header, folder, len(groups[folder]))
            elif self.count() and groups[None]:
                header = QListWidgetItem("Без папки", self)
                header.setFlags(Qt.ItemFlag.NoItemFlags)
            for key, title, pinned in groups[folder]:
                item = QListWidgetItem(title, self)
                item.setData(KEY, key)
                item.setData(ICON, "pin" if pinned else "chat")
                item.setData(FOLDER, folder)
                item.setToolTip(title + "\nПравая кнопка — действия с чатом")
                item.setHidden(not searching and folder in self.collapsed)
                if key == current:
                    self.setCurrentItem(item)
        self.refresh_icons()

    def update_header(self, item, folder, count):
        arrow = "▸" if folder in self.collapsed and not self.searching else "▾"
        item.setText(f"{arrow}  {self.folders[folder]}  ({count})")
        font = item.font()
        font.setBold(True)
        item.setFont(font)

    def activate(self, item):
        key = item.data(KEY)
        if not key:
            return
        if key > 0:
            self.open_chat.emit(key)
        elif not self.searching:
            folder = -key
            self.collapsed.symmetric_difference_update({folder})
            count = 0
            for i in range(self.count()):
                child = self.item(i)
                if child.data(FOLDER) == folder:
                    child.setHidden(folder in self.collapsed)
                    count += 1
            self.update_header(item, folder, count)

    def keyPressEvent(self, event):
        item = self.currentItem()
        if item and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.activate(item)
        elif item and event.key() == Qt.Key.Key_Delete and item.data(KEY):
            self.confirm_delete(item.data(KEY), item.text())
        else:
            super().keyPressEvent(event)

    def folder_dialog(self, chat=0, folder=None):
        title = "Переименовать папку" if folder else "Новая папка"
        name, ok = QInputDialog.getText(self, title, "Название папки", text=self.folders.get(folder, ""))
        if ok:
            self.organize.emit("rename_folder" if folder else "create_folder", folder or chat, name)

    def confirm_delete(self, key, title):
        if key < 0:
            text = f"Удалить папку «{self.folders[-key]}»? Чаты останутся в разделе «Без папки»."
        else:
            text = (f"Удалить чат «{title}»? Сообщения и вложения будут удалены без возможности "
                    "восстановления. Факты в памяти и файлы рабочей папки сохранятся.")
        buttons = QMessageBox.StandardButton
        if QMessageBox.question(self, "Удаление", text, buttons.Yes | buttons.No, buttons.No) == buttons.Yes:
            self.organize.emit("delete_folder" if key < 0 else "delete", abs(key), None)

    def context_menu(self, pos):
        item = self.itemAt(pos)
        if not item or not item.data(KEY):
            return
        # Поиск может перестроить список, пока открыто меню.
        key, title = item.data(KEY), item.text()
        menu = QMenu(self)
        if key < 0:
            menu.addAction("Переименовать папку…", lambda: self.folder_dialog(folder=-key))
        else:
            pinned = item.data(ICON) == "pin"
            menu.addAction("Открепить" if pinned else "Закрепить",
                           lambda: self.organize.emit("pin", key, not pinned))
            move = menu.addMenu("Переместить в папку")
            for folder, name in [(None, "Без папки"), *self.folders.items()]:
                action = move.addAction(name.replace("&", "&&"))
                action.setEnabled(folder != item.data(FOLDER))
                action.triggered.connect(lambda checked, target=folder: self.organize.emit("move", key, target))
            move.addSeparator()
            move.addAction("Новая папка…", lambda: self.folder_dialog(chat=key))
        menu.addSeparator()
        menu.addAction("Удалить папку…" if key < 0 else "Удалить чат…",
                       lambda: self.confirm_delete(key, title))
        menu.exec(self.viewport().mapToGlobal(pos))
        menu.deleteLater()
