# Окно JARVIS на PyQt6

Запускай `python ui.py` из корня проекта. Класс `MainWindow` в этом файле
создаёт `ChatView` из `UI/ui.py` и подключает его к `JarvisWorker` в отдельном
потоке. Цвета обеих тем заданы в `UI/theme.py`, компоновка окна в `UI/ui.py`.
Старый макет Qt Designer в `UI/Chat.ui` и `UI/Chat.py` сохранён отдельно.

## Управление

| Действие | Как выполнить |
|---|---|
| Сменить тему | Нажми «⋯» рядом с именем и выбери «Светлая тема» или «Тёмная тема» |
| Отправить сообщение | Enter или кнопка ↵ в поле ввода |
| Остановить генерацию | Квадрат на месте кнопки отправки или Esc |
| Посмотреть рассуждения | Блок открывается с первым фрагментом `thinking`. Нажми «Рассуждения», чтобы свернуть или снова раскрыть его |
| Озвучить ответ | Нажми динамик под ответом. Повторное нажатие остановит звук |
| Начать новую строку | Shift+Enter |
| Начать новый чат | Ctrl+N |
| Искать по сообщениям сохранённых чатов | Ctrl+K |
| Прочитать более ранние реплики длинного чата | Кнопка «Показать предыдущие сообщения» вверху переписки |
| Подготовить запрос | Выбери подсказку или открой «Инструменты» |
| Прикрепить скриншот или фото | Вставь через Ctrl+V, перетащи в редактор или выбери файл через «+» |
| Просмотреть или убрать картинку | Нажми на миниатюру или на крестик в черновике |
| Ещё раз задать вопрос по картинке | Открой миниатюру в чате и нажми «Прикрепить снова» |
| Передать агенту имя файла из `workspace` | «Инструменты» → «Вставить имя картинки из рабочей папки» |
| Продиктовать текст | Нажми микрофон для начала и ещё раз для завершения записи. Текст можно проверить перед отправкой |
| Открыть браузер | «Браузер» вверху чата или Ctrl+Shift+B |
| Войти в сервис | Введи данные на сайте в панели справа |
| Выбрать вкладку | Меню с глобусом слева от адреса или Ctrl+Tab |
| Развернуть сайт на всё окно и вернуть чат | Кнопка с двумя стрелками |
| Свернуть сайт в миниатюру | Кнопка «−» или пункт меню «⋯». Для возврата нажми на миниатюру |
| Скрыть браузер и отключить чтение | Крестик панели, Ctrl+\ или повторное нажатие «Браузер» в открытом режиме |
| Посмотреть действия на сайте | «Шаги» над полем ввода во время работы или «Шаги браузера» перед готовым ответом |
| Перехватить управление | Нажми «Взять управление», затем «Вернуть JARVIS» для продолжения или «Стоп» для отмены |
| Скопировать ответ | Нажми значок копирования под ответом |

По умолчанию используется тёмная тема. Выбор сохраняется для всех чатов
в пользовательских настройках Qt (`QSettings`, ключ `ui/theme`). При смене
темы обновляется и панель браузера. Открытые сайты сохраняют свои цвета.

У каждого чата свой контекст, черновик и счётчик сообщений. После каждого
четвёртого ответа на обычное сообщение ядро анализирует восемь реплик.
Смена чата и выход не запускают досрочный анализ. При переключении
отменяется ожидающее подтверждение удаления из памяти.
После перезапуска окно открывает последний выбранный чат из
`data/database/chats.db`. Неотправленные черновики доступны до закрытия окна.
Долговременная память в `jarvis.db` остаётся общей для всех чатов.
Фоновый обработчик получает снимок восьми реплик. Операции сохранения
выполняются последовательно. Пока идёт анализ, ядро принимает обычные
сообщения. Перед доступом к той же базе оно ждёт завершения очереди.

`ChatView.show_chat()` получает весь диалог. При открытии создаются
виджеты только для последней порции (`ChatView.HISTORY_PAGE_SIZE`).
Поиск в левой панели запускается через 150 мс после последнего изменения
текста и охватывает все сохранённые реплики.

Для проверки окна запусти `python -m unittest discover -s tests -v`.
Тесты используют временную базу чатов и работают без Ollama.

### Изображения в чате

`UI/attachments.py` готовит копии изображений в PNG или JPEG без исходных
метаданных. `JarvisWorker` получает кортеж байтов, а `Jarvis.handle_message`
добавляет список `images` в формате base64 к текущему сообщению `user`
для `/api/chat`. В текстовую историю модели и анализ памяти эти байты
не попадают. В чате отправленные изображения сохраняются в таблице
`turn_images` локальной базы `chats.db` вместе с соответствующей репликой.
Черновики с вложениями хранятся в оперативной памяти отдельно для каждого чата.

### Управление браузером

Установи `python -m pip install -U PyQt6-WebEngine` в том же окружении,
из которого запускаешь `ui.py`. Обычный чат работает и без этого пакета.
`ChatView` делит окно между перепиской и `BrowserPane` с помощью `QSplitter`.
Вкладки создаются при первом обращении к панели. При сворачивании
`BrowserPreview` показывает локальный снимок страницы на момент сворачивания.
Снимок остаётся в оперативной памяти интерфейса до закрытия миниатюры.
Он не передаётся модели. Переключатель «Читать вкладку» находится под
полем ввода. При включённом чтении перед запросом панель восстанавливается.
На время ожидания подтверждения кнопки сворачивания и разворачивания
недоступны, чтобы пользователь видел страницу и запрос одновременно.

`JarvisWorker` передаёт `BrowserSession` в `OllamaProvider`. Сеанс проверяет
разрешения в рабочем потоке. Вызовы передаются сигналом в `UI/browser_view.py`,
где главный поток управляет QWebEngineView. Вкладки получают постоянные номера
до закрытия. Команды `list_tabs`, `switch_tab` и `close_tab` используют
`tab_id`. Для `open_link` нужен номер ссылки из последнего снимка.
Изолированный контекст JavaScript проверяет адрес, доступность и положение
элемента. Qt направляет движение мыши, нажатие, отпускание и Enter в WebEngine.
После наведения JARVIS повторно проверяет цель. Во время перехода он ждёт
загрузки страницы или изменений содержимого. Отладочный порт не используется.

Если в `config.py` включён `BROWSER_SCREENSHOTS`, после разрешения на чтение со снимками
`BrowserPane` может передать в модель JPEG видимой страницы. Он добавляет на
копию номера из `elements`. Изображение прикрепляется через `images` только
к ближайшему запросу Ollama. Кадры вкладки в историю не записываются.

Панель
`UI/browser_panel.py` получает сигнал `browser_event(kind, text, ticket)`.
Для ответа во время приостановки она вызывает потокобезопасный
`BrowserGate.respond` напрямую. Подтверждение относится к конкретному
номеру запроса. Закрытие окна прерывает ожидание. [Настройка и примеры](README.md#как-работать-с-сайтом-и-войти-в-аккаунт).

## Как окно связано с ядром

Ядро JARVIS не знает, какой у него интерфейс. Консоль (`main.py`) и твоё
окно используют один и тот же класс `Jarvis` из `core/jarvis.py`.

```
Окно PyQt6 ──► Jarvis (core/jarvis.py) ──► ИИ, память, агент, голос
     ▲                    │
     └──── события ◄──────┘   (core/events.py)
```

В самом ядре нет ни одной строчки Qt и нет `print` — всё, что раньше шло
в консоль, теперь приходит окну событиями.

## Три правила, без которых окно зависнет или упадёт

1. **Методы ядра блокируют поток.** `handle_message()` может работать
   минуты (агент!). Вызывай их только из рабочего потока (`QThread`),
   а не из потока окна.
2. **События приходят из рабочего потока.** Нельзя трогать виджеты
   прямо из подписчика. Передавай событие в окно через сигнал Qt
   (`pyqtSignal`), как в примере ниже.
3. **Один запрос за раз.** Если вызвать `handle_message()` во время
   работы, вернётся `Reply(kind="busy")`. Блокируй кнопку «Отправить»,
   пока не пришёл ответ.

## Что есть в ядре

| Что | Зачем |
|---|---|
| `Jarvis(background_memory=True)` | Создать ядро. `True` — память сохраняется в фоне, ответ приходит сразу |
| `handle_message(text) -> Reply` | Главный метод. Команды памяти, ответ, агент. Не бросает исключений |
| `Reply.text`, `.kind`, `.notes` | `kind` принимает значения `chat`, `stopped`, `command`, `confirmation`, `error`, `busy`, `empty` |
| `speak(text)` / `stop_speaking()` | Озвучка. `speak` блокирует до конца, `stop_speaking` можно из любого потока |
| `start_listening()` / `stop_listening() -> str` | Микрофон: начать запись и закончить (вернёт текст) |
| `cancel_listening()` | Отменить запись |
| `list_memories()`, `delete_memory(id)`, `remember(text)` | Для панели «Память» вместо команд |
| `new_chat()` | Начать разговор заново (память остаётся) |
| `list_chats(query)` | Получить номера и заголовки по убыванию времени последнего сообщения |
| `open_chat(chat_id)` | Загрузить сообщения и сводки действий выбранного чата |
| `chat_id`, `transcript` | Номер текущего чата и видимые пары «роль, текст» |
| `shutdown()` | Дожидается запроса и назначенного анализа, закрывает базы |
| `busy`, `status` | Занят ли JARVIS и что делает |
| `preload_voice()` | Заранее загрузить голосовые модели (долго; по умолчанию они грузятся при первом использовании) |

`kind == "confirmation"` значит, что JARVIS ждёт «да» или «нет» (команда
`забудь:`). Просто отправь следующее сообщение пользователя как обычно.

## События

Подписка: `bus.subscribe(функция)`. Функция получает `Event` с полями
`channel`, `text`, `level` (`debug`, `info`, `warning`, `error`) и `data`.

| Канал | Что это |
|---|---|
| `status` | Состояние в `text` — `idle`, `thinking`, `agent`, `memory` (анализ диалога), `recall` (поиск в памяти), `web_search` (поиск в интернете), `listening`, `transcribing`, `speaking`. В `data["previous"]` — прежнее |
| `note` | Короткая пометка, например «Новая информация сохранена в память.» |
| `agent` | Задача для агента (`data["task"]`) и его отчёт (`data["report"]`) |
| `tools` | Вызов инструмента (`data["name"]`, `data["arguments"]`) |
| `memory`, `ollama`, `stt`, `tts`, `error` | Технические сообщения, удобны для панели журнала |

`bus.console_enabled = False` выключает дублирование в консоль.

## Минимальный пример

Ниже приведён упрощённый пример для отдельного клиента. В основном
окне код интерфейса вынесен в `UI/ui.py`, а завершение работы асинхронное.

```python
import sys

from PyQt6.QtCore import QMetaObject, QObject, Qt, QThread, pyqtSignal, pyqtSlot
from PyQt6.QtWidgets import (
    QApplication, QLineEdit, QMainWindow, QPushButton, QTextEdit,
    QVBoxLayout, QWidget,
)

from core.events import bus
from core.jarvis import Jarvis

STATUS_TEXT = {
    "idle": "Готов", "thinking": "Думаю...", "agent": "Агент работает...",
    "memory": "Анализирую диалог...", "recall": "Ищу в памяти...",
    "web_search": "Ищу в интернете…", "listening": "Слушаю...",
    "transcribing": "Распознаю...", "speaking": "Говорю...",
}


class JarvisWorker(QObject):
    """Живёт в рабочем потоке. С ядром работаем только отсюда."""

    ready = pyqtSignal()
    reply_ready = pyqtSignal(object)      # core.jarvis.Reply
    event_received = pyqtSignal(object)   # core.events.Event

    def __init__(self):
        super().__init__()
        self.jarvis = None

    @pyqtSlot()
    def start(self):
        bus.console_enabled = False                # консоль окну не нужна
        bus.subscribe(self.event_received.emit)    # событие -> сигнал Qt
        self.jarvis = Jarvis(background_memory=True)
        self.ready.emit()

    @pyqtSlot(str)
    def send(self, text):
        self.reply_ready.emit(self.jarvis.handle_message(text))

    @pyqtSlot()
    def stop(self):
        if self.jarvis is not None:
            self.jarvis.shutdown()


class MainWindow(QMainWindow):
    send_requested = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("JARVIS")

        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.line = QLineEdit()
        self.button = QPushButton("Отправить")
        self.line.setEnabled(False)
        self.button.setEnabled(False)

        layout = QVBoxLayout()
        layout.addWidget(self.log)
        layout.addWidget(self.line)
        layout.addWidget(self.button)
        central = QWidget()
        central.setLayout(layout)
        self.setCentralWidget(central)

        self.thread = QThread()
        self.worker = JarvisWorker()
        self.worker.moveToThread(self.thread)

        self.thread.started.connect(self.worker.start)
        self.worker.ready.connect(self.on_ready)
        self.worker.reply_ready.connect(self.on_reply)
        self.worker.event_received.connect(self.on_event)
        self.send_requested.connect(self.worker.send)

        self.button.clicked.connect(self.submit)
        self.line.returnPressed.connect(self.submit)

        self.statusBar().showMessage("Загружаюсь...")
        self.thread.start()

    def on_ready(self):
        self.line.setEnabled(True)
        self.button.setEnabled(True)

    def submit(self):
        text = self.line.text().strip()

        if not text:
            return

        self.line.clear()
        self.line.setEnabled(False)      # один запрос за раз
        self.button.setEnabled(False)
        self.log.append(f"Ты: {text}")
        self.send_requested.emit(text)

    def on_reply(self, reply):
        self.line.setEnabled(True)
        self.button.setEnabled(True)

        if reply.kind != "empty":
            self.log.append(f"JARVIS: {reply.text}")

    def on_event(self, event):
        if event.channel == "status":
            self.statusBar().showMessage(STATUS_TEXT.get(event.text, event.text))
        elif event.channel == "note":
            self.log.append(f"({event.text})")

    def closeEvent(self, event):
        # shutdown() дожидается текущего запроса, поэтому вызываем его
        # в рабочем потоке и ждём (окно на это время замирает).
        QMetaObject.invokeMethod(
            self.worker, "stop", Qt.ConnectionType.BlockingQueuedConnection
        )
        self.thread.quit()
        self.thread.wait()
        event.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
```

## Потоковый ответ и голос в окне

Окно передаёт `OllamaStream` провайдеру. Сигнал `delta_ready(kind, text)`
обновляет текущий блок ответа. Каждый фрагмент `thinking` сразу дописывается
в отдельную секцию, даже если пользователь её свернул. `content` дописывает
текст ответа, `reset` убирает вводную фразу перед вызовом инструмента.
Сигнал `reply_ready` завершает тот же блок, применяет Markdown и добавляет
кнопки копирования и озвучки. `ThinkingBuffer` собирает те же фрагменты за
весь ответ, включая вызовы агента. `ChatHistory` записывает их в таблицу
`turn_thinking` в одной транзакции с ответом. При загрузке переписки
`ChatView` показывает сохранённые рассуждения в свёрнутой секции над
соответствующим ответом. В `Conversation` попадают только вопрос и ответ.

Кнопка остановки вызывает `OllamaStream.cancel()` из GUI, прерывает чтение
HTTP-ответа и снимает ожидание подтверждения в браузере. В `Reply(kind="stopped")`
остаётся уже полученная часть ответа. Анализ памяти её пропускает.

По нажатию на динамик отдельный поток вызывает `jarvis.speak` для текста
выбранного ответа без оформления Markdown. У каждого воспроизведения свой
`threading.Event`. Повторное нажатие, переход в другой чат, новый вопрос
или включение микрофона устанавливают этот флаг и останавливают озвучку.

## Если что-то пошло не так

- Окно «молчит»: смотри события `error` и `warning`, они приходят
  с понятным текстом.
- Пустая память после запуска окна: проверь `data\database\jarvis.db`
  в папке проекта. Путь теперь считается от папки проекта, а не от
  папки запуска.
