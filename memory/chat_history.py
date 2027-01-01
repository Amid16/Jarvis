"""Локальная история диалогов. Хранится отдельно от личных фактов jarvis.db."""

import json
import sqlite3
from dataclasses import dataclass, field
from itertools import groupby
from pathlib import Path

from config import BASE_DIR

HISTORY_PATH = Path(BASE_DIR) / "data" / "database" / "chats.db"


@dataclass
class Turn:
    question: str
    answer: str
    kind: str
    notes: list[str]
    actions: list[str]
    images: tuple[bytes, ...] = field(default=(), repr=False)
    thinking: str = field(default="", repr=False)

    def visible(self):
        yield "user", self.question
        if self.images:
            yield "images", self.images
        for note in self.notes:
            yield "note", note
        if self.thinking:
            yield "thinking", self.thinking
        if self.kind == "stopped":
            if self.answer:
                yield "assistant", self.answer
            yield "note", "Ответ остановлен."
            return
        yield "assistant" if self.kind == "chat" else self.kind, self.answer


class ChatHistory:
    """Общая история. Окно и консоль запоминают свой активный чат."""

    def __init__(self, client="default", path=None):
        path = HISTORY_PATH if path is None else path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.client = client
        self.db = sqlite3.connect(path, check_same_thread=False)
        # Встроенный SQLite LOWER не учитывает регистр кириллицы.
        self.db.create_function("fold", 1, str.casefold)
        self.db.create_function("note_text", 1, lambda raw: "\n".join(json.loads(raw)).casefold())
        self.db.executescript("""
            PRAGMA foreign_keys = ON;
            CREATE TABLE IF NOT EXISTS chats (
                id INTEGER PRIMARY KEY, title TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS chat_counter (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1), last_id INTEGER NOT NULL
            );
            INSERT OR IGNORE INTO chat_counter VALUES (1, 0);
            CREATE TABLE IF NOT EXISTS folders (
                id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, folded TEXT NOT NULL UNIQUE
            );
            CREATE TABLE IF NOT EXISTS chat_settings (
                chat_id INTEGER PRIMARY KEY REFERENCES chats(id) ON DELETE CASCADE,
                pinned INTEGER NOT NULL DEFAULT 0,
                folder_id INTEGER REFERENCES folders(id) ON DELETE SET NULL
            );
            CREATE TABLE IF NOT EXISTS turns (
                id INTEGER PRIMARY KEY,
                chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                question TEXT NOT NULL, answer TEXT NOT NULL, kind TEXT NOT NULL,
                notes TEXT NOT NULL, actions TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS by_chat ON turns(chat_id, id);
            CREATE TABLE IF NOT EXISTS turn_thinking (
                turn_id INTEGER PRIMARY KEY REFERENCES turns(id) ON DELETE CASCADE,
                content TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS turn_images (
                turn_id INTEGER NOT NULL REFERENCES turns(id) ON DELETE CASCADE,
                position INTEGER NOT NULL,
                data BLOB NOT NULL,
                PRIMARY KEY(turn_id, position)
            );
            CREATE TABLE IF NOT EXISTS active (
                client TEXT PRIMARY KEY, chat_id INTEGER REFERENCES chats(id) ON DELETE SET NULL
            );
        """)
        row = self.db.execute("SELECT chat_id FROM active WHERE client=?", (client,)).fetchone()
        self.current = (row and row[0]) or 0

    def list_chats(self, query=""):
        return [(key, title) for key, title, _, _ in self.chat_rows(query)]

    def folders(self):
        return self.db.execute("SELECT id, name FROM folders ORDER BY folded").fetchall()

    def organize(self, action, key, value=None):
        """Изменяем только метаданные или удаляем один явно выбранный чат."""
        with self.db:
            if action in ("create_folder", "rename_folder"):
                name = " ".join(value.split())
                if not 1 <= len(name) <= 60:
                    raise ValueError("Название папки должно содержать от 1 до 60 символов.")
                if self.db.execute("SELECT 1 FROM folders WHERE folded=? AND id<>?",
                                   (name.casefold(), key if action == "rename_folder" else 0)).fetchone():
                    raise ValueError("Папка с таким названием уже есть.")
                if action == "create_folder":
                    folder = self.db.execute("INSERT INTO folders(name, folded) VALUES (?, ?)",
                                             (name, name.casefold())).lastrowid
                    if key:
                        self._move(key, folder)
                    return
                changed = self.db.execute("UPDATE folders SET name=?, folded=? WHERE id=?",
                                          (name, name.casefold(), key))
            elif action == "delete_folder":
                changed = self.db.execute("DELETE FROM folders WHERE id=?", (key,))
            elif action == "delete":
                # Не переиспользуем номер, на который может ссылаться другое окно.
                self.db.execute("UPDATE chat_counter SET last_id=max(last_id, ?)", (key,))
                changed = self.db.execute("DELETE FROM chats WHERE id=?", (key,))
            elif action == "pin":
                self.db.execute("""INSERT INTO chat_settings(chat_id, pinned) VALUES (?, ?)
                    ON CONFLICT(chat_id) DO UPDATE SET pinned=excluded.pinned""", (key, bool(value)))
                return
            elif action == "move":
                self._move(key, value)
                return
            else:
                raise ValueError("Неизвестная операция с историей.")
            if not changed.rowcount:
                raise ValueError("Чат или папка уже удалены.")
        if action == "delete" and self.current == key:
            self.current = 0

    def _move(self, key, folder):
        self.db.execute("""INSERT INTO chat_settings(chat_id, folder_id) VALUES (?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET folder_id=excluded.folder_id""", (key, folder))

    def chat_rows(self, query=""):
        """Сортируем по последней реплике, ищем только по видимым сообщениям."""
        query = query.strip().casefold()
        condition = ""
        params = ()
        if query:
            condition = """
                AND (instr(fold(t.question), ?) OR instr(fold(t.answer), ?)
                     OR (t.notes <> '[]' AND instr(note_text(t.notes), ?))
                     OR EXISTS (SELECT 1 FROM turn_thinking r
                                WHERE r.turn_id=t.id AND instr(fold(r.content), ?)))
            """
            params = (query, query, query, query)
        # EXISTS завершает поиск после первого совпадения. Порядок задаёт
        # последняя реплика всего чата, даже если нашлась только первая.
        return self.db.execute("""
            SELECT c.id, c.title, COALESCE(s.pinned, 0), s.folder_id FROM chats c
            LEFT JOIN chat_settings s ON s.chat_id=c.id
            WHERE EXISTS (SELECT 1 FROM turns t WHERE t.chat_id=c.id
        """ + condition + """)
            ORDER BY COALESCE(s.pinned, 0) DESC, (SELECT MAX(last.id) FROM turns last WHERE last.chat_id=c.id) DESC
        """, params).fetchall()

    def _mark_active(self, chat_id):
        self.db.execute("""
            INSERT INTO active(client, chat_id) VALUES (?, ?)
            ON CONFLICT(client) DO UPDATE SET chat_id=excluded.chat_id
        """, (self.client, chat_id or None))

    def select(self, chat_id):
        with self.db:
            if chat_id and not self.db.execute(
                "SELECT 1 FROM chats WHERE id=?", (chat_id,)
            ).fetchone():
                raise ValueError("Чат не найден.")
            self._mark_active(chat_id)
        self.current = chat_id

    def load(self, chat_id):
        rows = self.db.execute("""
            SELECT t.id, question, answer, kind, notes, actions, r.content, i.data
            FROM turns AS t
            LEFT JOIN turn_thinking AS r ON r.turn_id=t.id
            LEFT JOIN turn_images AS i ON i.turn_id=t.id
            WHERE t.chat_id=? ORDER BY t.id, i.position
        """, (chat_id,))
        for _, group in groupby(rows, key=lambda row: row[0]):
            parts = list(group)
            _, question, answer, kind, notes, actions, thinking, _ = parts[0]
            images = tuple(row[-1] for row in parts if row[-1] is not None)
            yield Turn(question, answer, kind, json.loads(notes), json.loads(actions), images, thinking or "")

    def append(self, turn):
        # Заголовок появляется только при первой отправке. Вопрос, ответ
        # и следы работы инструментов записываются одной транзакцией.
        chat_id = self.current
        with self.db:
            if not chat_id:
                title = " ".join(turn.question.split())[:100]
                chat_id = self.db.execute("""
                    INSERT INTO chats(id, title)
                    SELECT max(last_id, COALESCE((SELECT max(id) FROM chats), 0)) + 1, ?
                    FROM chat_counter
                """, (title,)).lastrowid
                self._mark_active(chat_id)
            turn_id = self.db.execute("""
                INSERT INTO turns(chat_id, question, answer, kind, notes, actions)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (chat_id, turn.question, turn.answer, turn.kind,
                  json.dumps(turn.notes, ensure_ascii=False),
                  json.dumps(turn.actions, ensure_ascii=False))).lastrowid
            if turn.thinking:
                self.db.execute("INSERT INTO turn_thinking(turn_id, content) VALUES (?, ?)",
                                (turn_id, turn.thinking))
            if turn.images:
                self.db.executemany(
                    "INSERT INTO turn_images(turn_id, position, data) VALUES (?, ?, ?)",
                    ((turn_id, i, data) for i, data in enumerate(turn.images)),
                )
        self.current = chat_id

    def close(self):
        self.db.close()
