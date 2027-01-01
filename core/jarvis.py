"""
Ядро JARVIS.

Интерфейс (консоль, окно PyQt6, Telegram...) не содержит собственной
логики ИИ. Он делает три вещи:
  1. передаёт ядру текст: jarvis.handle_message(text)
  2. показывает ответ (Reply)
  3. при желании слушает события (core.events), чтобы показывать
     статус, вызовы инструментов, работу памяти.

Все долгие методы (handle_message, speak, stop_listening, shutdown)
БЛОКИРУЮТ вызвавший их поток. Окну нужно вызывать их из рабочего потока
(например, QThread), иначе оно «зависнет».
"""

import sqlite3
import threading
import urllib.error
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime

from ai.action_context import ActionContext
from ai.ollama import OllamaProvider, overwrite_allowed
from ai.prompts.loader import load_prompt
from ai.stream import GenerationStopped
from config import (
    MAX_HISTORY_CHARS,
    MEMORY_ANALYZE_EVERY,
    MEMORY_DIALOG_WINDOW,
    USER_NAME,
)
from core.context import Conversation
from core.events import bus, emit
from core.user import UserProfile
from memory.chat_history import ChatHistory, Turn
from memory.manager import MemoryManager, select_relevant_facts


@dataclass
class Reply:
    """Результат handle_message()."""

    # Основной текст для показа пользователю.
    text: str

    # chat         — обычный ответ модели (его можно озвучить)
    # stopped      — видимая часть прерванного ответа, без участия в анализе
    # command      — результат команды памяти (запомни:, память, ...)
    # confirmation — JARVIS ждёт «да» или «нет»
    # error        — не получилось (Ollama недоступна и т.п.)
    # busy         — JARVIS ещё занят предыдущим запросом
    # empty        — пришла пустая строка, делать нечего
    kind: str = "chat"

    # Служебные пометки, например «Новая информация сохранена в память.»
    notes: list = field(default_factory=list)


@dataclass
class MemoryItem:
    id: int
    content: str
    created_at: str


def message_text(text, images):
    text = (text or "").strip()
    if images and not text:
        return "Опиши изображение." if len(images) == 1 else "Опиши изображения."
    return text


class Jarvis:
    def __init__(
        self,
        provider=None,
        memory=None,
        user_name: str = None,
        background_memory: bool = True,
        history: ChatHistory | None = None
    ):
        """
        provider          — объект с методом chat(messages) -> str.
                            По умолчанию OllamaProvider.
        memory            — по умолчанию MemoryManager.
        background_memory — True: анализ диалога для памяти идёт в фоне,
                            ответ возвращается сразу (хорошо для окна).
                            False: анализ запускает сам интерфейс вызовом
                            run_pending_analysis() (так делает консоль,
                            чтобы сохранить прежний порядок вывода).
        """
        self.provider = provider or OllamaProvider()
        self.memory = memory or MemoryManager()
        self.history = history or ChatHistory()
        self.user = UserProfile(user_name or USER_NAME)
        self.background_memory = background_memory

        # Одновременно ядро обрабатывает только один запрос.
        self._lock = threading.RLock()
        self._state_lock = threading.Lock()
        self._working = 0
        self._closed = False

        self._analysis_due = False
        self._memory_worker = (
            ThreadPoolExecutor(max_workers=1, thread_name_prefix="jarvis-memory")
            if background_memory else None
        )
        self._last_analysis = None
        self._pending_forget = None

        self._tts = None
        self._stt = None
        self._voice_init_lock = threading.Lock()
        self._speak_lock = threading.Lock()

        self._restore_chat(self.history.current)

    # ------------------------------------------------------------------
    # Состояние
    # ------------------------------------------------------------------

    @property
    def busy(self) -> bool:
        """True, пока ядро обрабатывает запрос или сохраняет память."""
        return self._working > 0

    @property
    def status(self) -> str:
        """idle, thinking, agent, memory, recall, web_search, listening, transcribing, speaking"""
        return bus.status

    def _begin_work(self):
        with self._state_lock:
            self._working += 1

    def _end_work(self):
        with self._state_lock:
            self._working -= 1
            idle = self._working == 0

        if idle:
            emit("status", "idle")

    def _voice_done(self):
        if not self.busy:
            emit("status", "idle")

    @property
    def chat_id(self):
        return self.history.current

    def list_chats(self, query=""):
        with self._lock:
            return self.history.list_chats(query)

    def chat_sidebar(self, query=""):
        with self._lock:
            return self.history.chat_rows(query), self.history.folders()

    def organize_chats(self, action, key, value=None):
        with self._lock:
            deleting_current = action == "delete" and key == self.chat_id
            self.history.organize(action, key, value)
            if deleting_current:
                self._analysis_due = False
                self._pending_forget = None
                self._restore_chat(0)

    def _restore_chat(self, chat_id):
        """Разделяем видимую историю, контекст модели и подтверждённые действия."""
        conversation = Conversation(
            system_prompt=load_prompt("chat"),
            user_context=self.user.get_context()
        )
        actions = ActionContext()
        transcript = []
        chat_turns = 0
        for turn in self.history.load(chat_id):
            transcript.extend(turn.visible())
            actions.entries.extend(turn.actions)
            if turn.kind == "chat":
                chat_turns += 1
                conversation.add_user_message(turn.question)
                conversation.add_assistant_message(turn.answer)

        # Восстановление не запускает инструменты и не возобновляет удаление.
        if transcript and transcript[-1][0] == "confirmation":
            transcript.append(("note", "Запрос на удаление больше не действует."))
        # При ошибке чтения или записи выбора окно остаётся в предыдущем чате.
        if chat_id != self.chat_id:
            self.history.select(chat_id)
        self.conversation = conversation
        self.actions = actions
        self.transcript = transcript
        # Счётчик относится к чату, включая реплики до переключения и перезапуска.
        self._chat_turns = chat_turns

    def _save_turn(self, text, reply, images):
        # Берём и при остановке или ошибке, пока следующий запрос не сбросил поток.
        thinking = self.provider.thinking.take() if isinstance(self.provider, OllamaProvider) else ""
        turn = Turn(text, reply.text, reply.kind, reply.notes, self.actions.take_pending(), images, thinking)
        self.transcript.extend(turn.visible())
        try:
            self.history.append(turn)
        except sqlite3.Error as error:
            # Ответ всё равно показываем: инструмент мог уже изменить файл.
            emit("error", f"Не удалось сохранить историю: {error}", level="error")
            emit("note", "Не удалось сохранить эту пару сообщений на диск.")

    # ------------------------------------------------------------------
    # Главный метод
    # ------------------------------------------------------------------

    def handle_message(self, text: str, *, images: tuple[bytes, ...] = ()) -> Reply:
        """
        Обрабатывает сообщение пользователя: команды памяти, автоматическое
        запоминание, ответ модели. Никогда не бросает исключения — при
        сбое возвращает Reply(kind="error").
        """
        text = message_text(text, images)

        if not text:
            return Reply("", kind="empty")

        if self._closed:
            return Reply("JARVIS уже завершил работу.", kind="error")

        if not self._lock.acquire(blocking=False):
            return Reply(
                "JARVIS ещё занят предыдущим запросом. Подожди немного.",
                kind="busy"
            )

        self._begin_work()

        try:
            try:
                # В консоли анализ мог остаться до следующего запроса.
                if self._analysis_due:
                    self.run_pending_analysis()
                if images:
                    # Подпись к картинке не должна выполнять команды удаления памяти.
                    self._pending_forget = None
                    reply = self._chat(text, images)
                else:
                    reply = self._handle(text)
            except Exception as error:
                emit("error", f"Необработанная ошибка: {error}", level="error")
                reply = Reply(f"Что-то пошло не так: {error}", kind="error")
            self._save_turn(text, reply, images)
            if self._analysis_due and self.background_memory:
                self.run_pending_analysis()
            return reply
        finally:
            self._lock.release()
            self._end_work()

    def _handle(self, text: str) -> Reply:
        lower = text.lower()

        if lower.startswith("запомни:"):
            return self._cmd_remember(text[8:].strip())

        if lower.startswith("найди:"):
            return self._cmd_search(text[6:].strip())

        if self._pending_forget is not None:
            return self._answer_forget(lower.strip())

        if lower.startswith("забудь:"):
            return self._cmd_forget(text[7:].strip())

        if lower == "память":
            return self._cmd_show_memory()

        if lower.startswith("удали память"):
            return self._cmd_delete_memory(text[len("удали память"):].strip())

        return self._chat(text)

    # ------------------------------------------------------------------
    # Обычный разговор
    # ------------------------------------------------------------------

    def _chat(self, text: str, images: tuple[bytes, ...] = ()) -> Reply:
        self.conversation.add_user_message(text)

        emit("status", "thinking")

        try:
            messages = self.conversation.get_messages_trimmed(MAX_HISTORY_CHARS)
            now = datetime.now().strftime("%d.%m.%Y, %H:%M")
            request = f"Текущие дата и время: {now}.\n\nВопрос пользователя:\n{text}"
            messages[-1] = {"role": "user", "content": self.actions.with_history(request)}
            # Не кладём base64 в Conversation, анализ памяти или контекст агента.
            if images:
                messages[-1]["images"] = [b64encode(data).decode("ascii") for data in images]
            if isinstance(self.provider, OllamaProvider):
                role, previous = self.transcript[-1] if self.transcript else ("", "")
                answer = self.provider.chat(
                    messages, actions=self.actions, search_memory=self._search_memory,
                    user_text=text,
                    allow_overwrite=overwrite_allowed(text, previous if role == "assistant" else ""),
                )
            else:
                answer = self.provider.chat(messages)
            if not isinstance(answer, str) or not answer.strip():
                raise ValueError("Модель не вернула текст ответа. Проверь результат перед повтором.")
        except GenerationStopped as stopped:
            self.conversation.messages.pop()
            return Reply(stopped.partial, kind="stopped")
        except Exception as error:
            # Не оставляем в истории вопрос без ответа.
            self.conversation.messages.pop()

            emit("error", f"Не удалось получить ответ: {error}", level="error")

            return Reply(
                self._explain_error(error),
                kind="error"
            )

        self.conversation.add_assistant_message(answer)

        self._chat_turns += 1
        self._analysis_due = self._chat_turns % MEMORY_ANALYZE_EVERY == 0

        return Reply(answer, kind="chat")

    def _search_memory(self, query: str) -> list[str]:
        """Вызывается только по явному запросу search_memory от чат-модели."""
        candidates = self._get_memory().search(query, limit=10)
        return select_relevant_facts(query, candidates)

    def _explain_error(self, error: Exception) -> str:
        if isinstance(error, urllib.error.HTTPError):
            return (
                f"Ollama вернула ошибку {error.code}. Подробности "
                f"смотри в журнале Ollama."
            )

        if isinstance(error, (urllib.error.URLError, ConnectionError, TimeoutError)):
            return (
                "Не удалось связаться с Ollama. Проверь, что она запущена "
                "(или она слишком долго не отвечает)."
            )

        return f"Не удалось получить ответ: {error}"

    # ------------------------------------------------------------------
    # Команды памяти (то же, что умела консоль)
    # ------------------------------------------------------------------

    def _cmd_remember(self, memory_text: str) -> Reply:
        if not memory_text:
            return Reply(
                "После 'запомни:' нужно указать информацию.",
                kind="command"
            )

        self._get_memory().remember(memory_text)

        return Reply("Запомнил.", kind="command")

    def _cmd_search(self, search_text: str) -> Reply:
        if not search_text:
            return Reply(
                "После 'найди:' нужно указать текст для поиска.",
                kind="command"
            )

        memories = self._get_memory().search(search_text)

        if not memories:
            return Reply("Ничего не нашёл в памяти.", kind="command")

        lines = "\n".join(f"- {item[1]}" for item in memories)

        return Reply(f"Нашёл в памяти:\n{lines}", kind="command")

    def _cmd_show_memory(self) -> Reply:
        memories = self._get_memory().get_all()

        if not memories:
            return Reply("Долговременная память пуста.", kind="command")

        lines = "\n".join(
            f"[{item[0]}] {item[1]} ({item[2]})"
            for item in memories
        )

        return Reply(
            f"Моя долговременная память:\n\n{lines}",
            kind="command"
        )

    def _cmd_delete_memory(self, argument: str) -> Reply:
        try:
            memory_id = int(argument)
        except ValueError:
            return Reply(
                "Укажи ID памяти. Например: 'удали память 5'.",
                kind="command"
            )

        if self._get_memory().delete(memory_id):
            return Reply(
                f"Воспоминание [{memory_id}] удалено.",
                kind="command"
            )

        return Reply(
            f"Воспоминание [{memory_id}] не найдено.",
            kind="command"
        )

    def _cmd_forget(self, query: str) -> Reply:
        if not query:
            return Reply(
                "После 'забудь:' нужно указать, что именно забыть.",
                kind="command"
            )

        candidates = self._get_memory().find_forget_candidates(query, limit=5)

        if not candidates:
            return Reply(
                "Я не нашёл подходящих воспоминаний.",
                kind="command"
            )

        selected_ids = self._get_memory().select_forget_candidates(
            query,
            candidates
        )

        selected = [
            item for item in candidates
            if item[0] in selected_ids
        ]

        if not selected:
            return Reply(
                "Я не нашёл воспоминаний, которые точно соответствуют "
                "запросу.",
                kind="command"
            )

        self._pending_forget = selected

        lines = "\n".join(f"[{item[0]}] {item[1]}" for item in selected)

        return Reply(
            f"Я нашёл:\n\n{lines}\n\nУдалить эти воспоминания? (да/нет)",
            kind="confirmation"
        )

    def _answer_forget(self, answer: str) -> Reply:
        if answer in ("да", "yes", "д", "y"):
            deleted = 0

            for item in self._pending_forget:
                if self._get_memory().delete(item[0]):
                    deleted += 1

            self._pending_forget = None

            return Reply(f"Удалил воспоминаний: {deleted}.", kind="command")

        if answer in ("нет", "no", "н", "n"):
            self._pending_forget = None

            return Reply("Ничего не удаляю.", kind="command")

        return Reply("Ответь «да» или «нет».", kind="confirmation")

    # ------------------------------------------------------------------
    # Память для интерфейса (кнопки вместо команд)
    # ------------------------------------------------------------------

    def list_memories(self) -> list:
        with self._lock:
            return [
                MemoryItem(item[0], item[1], item[2])
                for item in self._get_memory().get_all()
            ]

    def remember(self, text: str) -> str:
        """Сохраняет факт напрямую. Возвращает NEW, UPDATE или DUPLICATE."""
        with self._lock:
            return self._get_memory().remember(text)

    def delete_memory(self, memory_id: int) -> bool:
        with self._lock:
            return bool(self._get_memory().delete(memory_id))

    # ------------------------------------------------------------------
    # Анализ диалога для долговременной памяти
    # ------------------------------------------------------------------

    @property
    def analysis_pending(self) -> bool:
        return self._analysis_due

    def run_pending_analysis(self):
        """
        Сохраняет в память факты из последних реплик, если подошло время.
        В режиме background_memory=True вызывается ядром само.
        """
        with self._lock:
            if self._closed or not self._analysis_due:
                return

            # Под блокировкой чата только снимаем копию. Анализ не читает
            # активный чат, который за это время может уже смениться.
            recent = self.conversation.messages[-MEMORY_DIALOG_WINDOW:]
            dialog_text = "\n".join(
                f"{message['role'].capitalize()}: {message['content']}"
                for message in recent if message["role"] in ("user", "assistant")
            )
            self._analysis_due = False
            self._begin_work()
            emit("status", "memory")
            if self._memory_worker is None:
                self._analyze_dialog(dialog_text)
            else:
                self._last_analysis = self._memory_worker.submit(self._analyze_dialog, dialog_text)

    def _get_memory(self):
        # Один исполнитель сохраняет снимки по порядку. Только операции
        # с этой же базой должны ждать его, история и чат независимы.
        if self._last_analysis is not None:
            self._last_analysis.result()
            self._last_analysis = None
        return self.memory

    def _analyze_dialog(self, dialog_text):
        try:
            self.memory.process_dialog(dialog_text)
        except Exception as error:
            emit(
                "memory",
                f"Анализ диалога не удался: {error}",
                level="warning"
            )
        finally:
            self._end_work()

    # ------------------------------------------------------------------
    # Новый чат и завершение
    # ------------------------------------------------------------------

    def new_chat(self):
        """Начинает разговор заново. Долговременная память остаётся."""
        self.open_chat(0)

    def open_chat(self, chat_id):
        """Завершает предыдущий диалог и открывает выбранный. 0 — пустой чат."""
        with self._lock:
            if self._analysis_due:
                self.run_pending_analysis()
            self._restore_chat(chat_id)
            self._pending_forget = None

    def shutdown(self):
        """Завершает только уже назначенный анализ и закрывает обе базы."""
        with self._lock:
            if self._closed:
                return
            if self._analysis_due:
                self.run_pending_analysis()

            # Сбой отключённого микрофона не должен прервать сохранение памяти
            # или выйти из слота завершения Qt необработанным исключением.
            cleanup = [self.stop_speaking, self.cancel_listening]
            if self._memory_worker is not None:
                cleanup.append(self._memory_worker.shutdown)
            cleanup.extend((self.memory.close, self.history.close))
            for close in cleanup:
                try:
                    close()
                except Exception as error:
                    emit("error", f"Ошибка при завершении работы: {error}", level="error")
            self._closed = True

    # ------------------------------------------------------------------
    # Голос. Модели грузятся при первом использовании.
    # ------------------------------------------------------------------

    def preload_voice(self):
        """Заранее загружает озвучку и распознавание (это долго)."""
        self._get_tts()
        self._get_stt()

    def _get_tts(self):
        with self._voice_init_lock:
            if self._tts is None:
                from voice.tts import TextToSpeech
                self._tts = TextToSpeech()

            return self._tts

    def _get_stt(self):
        with self._voice_init_lock:
            if self._stt is None:
                from voice.stt import SpeechToText
                self._stt = SpeechToText()

            return self._stt

    def speak(self, text: str, *, cancelled: threading.Event | None = None):
        """Озвучивает текст. Блокирует поток до конца озвучки."""
        if not (text or "").strip():
            return

        tts = self._get_tts()

        with self._speak_lock:
            if cancelled is not None and cancelled.is_set():
                return
            emit("status", "speaking")

            try:
                tts.speak(text, cancelled=cancelled)
            finally:
                self._voice_done()

    def stop_speaking(self):
        """Прерывает озвучку, которая сейчас играет."""
        if self._tts is not None:
            self._tts.stop()

    def start_listening(self):
        """Начинает запись с микрофона (не блокирует)."""
        self._get_stt().start()
        emit("status", "listening")

    def stop_listening(self) -> str:
        """Заканчивает запись и возвращает распознанный текст."""
        if self._stt is None:
            return ""

        emit("status", "transcribing")

        try:
            return self._stt.stop()
        finally:
            self._voice_done()

    def cancel_listening(self):
        """Отменяет запись, ничего не распознавая."""
        if self._stt is not None:
            self._stt.cancel()
            self._voice_done()

    def listen_phrase(self, cancelled, waiting, progress):
        """Распознаёт реплику для голосового чата без ручной остановки."""
        return self._get_stt().listen_phrase(cancelled, waiting, progress)
