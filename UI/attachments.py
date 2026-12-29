"""Локальные изображения для чата. В ядро передаём только пиксели в PNG или JPEG."""

from pathlib import Path

from PyQt6.QtCore import QBuffer, QIODevice, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QIcon, QImage, QImageReader, QPainter, QPixmap
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget


MAX_IMAGES = 3
MAX_SIDE = 1600
IMAGE_FILTER = "Изображения (*.jpg *.jpeg *.png *.bmp *.gif *.tif *.tiff *.webp)"
FORMATS = {b"png", b"jpg", b"jpeg", b"bmp", b"gif", b"tif", b"tiff", b"webp"}


def _check_size(size):
    if size.isEmpty() or size.width() * size.height() > 32_000_000:
        raise ValueError("Не удалось прочитать изображение или его размер превышает 32 мегапикселя.")


def _encode(image, fmt, quality):
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, fmt, quality):
        raise ValueError("Не удалось подготовить изображение для чата.")
    return bytes(buffer.data())


def prepare_image(source):
    if isinstance(source, str):
        path = Path(source)
        if not path.is_file() or path.stat().st_size > 25 * 1024 * 1024:
            raise ValueError("Выберите изображение размером до 25 МБ.")
        reader = QImageReader(source)
        reader.setAutoTransform(True)
        if bytes(reader.format()).lower() not in FORMATS:
            raise ValueError("Выберите изображение PNG, JPEG, WebP, BMP, GIF или TIFF.")
        _check_size(reader.size())
        image = reader.read()
    elif isinstance(source, QPixmap):
        image = source.toImage()
    elif isinstance(source, QImage):
        image = source
    else:
        raise ValueError("Не удалось прочитать изображение из буфера обмена.")

    _check_size(image.size())
    size = image.size().boundedTo(QSize(MAX_SIDE, MAX_SIDE))
    size = image.size().scaled(size, Qt.AspectRatioMode.KeepAspectRatio)
    if size.isEmpty():
        raise ValueError("Изображение слишком вытянуто. Вырежьте нужный фрагмент.")
    # Новое полотно исключает путь, EXIF и текстовые метаданные исходного файла.
    clean = QImage(size, QImage.Format.Format_RGB32)
    if clean.isNull():
        raise ValueError("Недостаточно памяти для обработки изображения.")
    clean.fill(Qt.GlobalColor.white)
    painter = QPainter(clean)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    painter.drawImage(clean.rect(), image)
    painter.end()
    # Сохраняем чёткость текста на скриншотах. Для больших фото ограничиваем объём запроса.
    png = _encode(clean, "PNG", 20)
    return png if len(png) <= 1_500_000 else _encode(clean, "JPEG", 92)


class ImageStrip(QWidget):
    """Миниатюры черновика или отправленного сообщения."""

    changed = pyqtSignal()
    attach_again = pyqtSignal(bytes)

    def __init__(self, parent, *, editable=False):
        super().__init__(parent)
        self.editable = editable
        self.images = ()
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(0, 3, 0, 3)
        self.row.setSpacing(8)
        self.row.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.hide()

    def set_images(self, images):
        self.images = tuple(images)
        while self.row.count():
            button = self.row.takeAt(0).widget()
            button.hide()
            button.deleteLater()
        for index, data in enumerate(self.images):
            button = QPushButton()
            button.setObjectName("thumbnail")
            button.setAccessibleName(f"Открыть изображение {index + 1}")
            button.setToolTip(button.accessibleName())
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            width = 78 if self.editable else min(196, 236 // len(self.images))
            height = 62 if self.editable else (134 if len(self.images) == 1 else 92)
            button.setFixedSize(width, height)
            thumb = QPixmap()
            if thumb.loadFromData(data):
                thumb = thumb.scaled(width - 8, height - 8, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)
                if not self.editable:
                    button.setFixedSize(thumb.width() + 8, thumb.height() + 8)
                button.setIcon(QIcon(thumb))
                button.setIconSize(thumb.size())
                button.clicked.connect(lambda _, i=index: self.open_image(i))
            else:
                button.setText("Ошибка")
                button.setEnabled(False)
            if self.editable:
                remove = QPushButton("×", button)
                remove.setObjectName("removeImage")
                remove.setFixedSize(20, 20)
                remove.move(width-22, 2)
                remove.setAccessibleName(f"Убрать изображение {index + 1}")
                remove.setToolTip(remove.accessibleName())
                remove.clicked.connect(lambda _, i=index: self.set_images(self.images[:i] + self.images[i+1:]))
            self.row.addWidget(button)
        self.setVisible(bool(self.images))
        self.changed.emit()

    def open_image(self, index):
        pixmap = QPixmap()
        if not pixmap.loadFromData(self.images[index]):
            return
        dialog = QDialog(self.window())
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle(f"Изображение {index + 1} из {len(self.images)}")
        scroll = QScrollArea()
        scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label = QLabel()
        label.setPixmap(pixmap)
        scroll.setWidget(label)
        box = QVBoxLayout(dialog)
        box.addWidget(scroll)
        if not self.editable:
            reuse = QPushButton("Прикрепить снова")
            reuse.setObjectName("suggestion")
            reuse.setFixedHeight(34)
            reuse.clicked.connect(lambda: self.attach_again.emit(self.images[index]))
            reuse.clicked.connect(dialog.accept)
            box.addWidget(reuse, alignment=Qt.AlignmentFlag.AlignRight)
        space = self.screen().availableGeometry().size() * 0.9
        dialog.resize((pixmap.size() + QSize(44, 86)).expandedTo(QSize(250, 180)).boundedTo(space))
        dialog.open()
