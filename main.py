"""
Консольный интерфейс JARVIS.

Вся логика (память, команды, агент, голос) живёт в ядре core/jarvis.py.
Здесь только ввод с клавиатуры и вывод в консоль. Так же устроен любой
другой интерфейс, например окно на PyQt6 (см. docs/UI_INTEGRATION.md).
"""

import re
import sqlite3

from config import JARVIS_NAME
from ai.ollama import OllamaProvider
from core.events import bus
from core.jarvis import Jarvis
from memory.chat_history import ChatHistory


def show_event(event):
    """События, которые консоль показывает пользователю."""
    if event.channel == "note":
        print(f"JARVIS: {event.text}\n")

    elif (
        event.channel == "status"
        and event.text == "thinking"
        and event.data.get("previous") not in ("thinking", "agent", "recall", "web_search")
    ):
        print("\nJARVIS думает...\n")


def listen_from_console(jarvis: Jarvis) -> str:
    jarvis.start_listening()

    print("[STT] Говорите. Нажмите Enter, чтобы закончить запись...")
    input()

    return jarvis.stop_listening()


def manage_chats(jarvis, text):
    """Команды истории выполняются локально, без отправки текста модели."""
    text = text.strip()
    if text.casefold() == "чаты":
        rows, folders = jarvis.chat_sidebar()
        for folder, name in [*folders, (None, "Без папки")]:
            if folder or any(row[3] is None for row in rows):
                print(f"Папка {folder or 0} · {name}")
            for key, title, pinned, parent in rows:
                if parent == folder:
                    print(f"  [{key}] {'★ ' if pinned else ''}{title}")
        if not rows:
            print("Сохранённых чатов пока нет.")
        return True

    name = re.fullmatch(r"создай папку чатов (.+)", text, re.I)
    move = re.fullmatch(r"перемести чат (\d+) в папку (\d+)", text, re.I)
    command = re.fullmatch(r"(закрепи|открепи|удали) чат (\d+)", text, re.I)
    if not (name or move or command):
        return False
    try:
        if name:
            jarvis.organize_chats("create_folder", 0, name[1])
        else:
            rows, folders = jarvis.chat_sidebar()
            titles = {row[0]: row[1] for row in rows}
            key = int(move[1] if move else command[2])
            if key not in titles:
                raise ValueError("Укажи номер чата из списка «чаты».")
            if move:
                folder = int(move[2]) or None
                if folder and folder not in dict(folders):
                    raise ValueError("Укажи номер папки из списка «чаты».")
                jarvis.organize_chats("move", key, folder)
            elif command[1].casefold() == "удали":
                if input(f"Удалить чат «{titles[key]}» со всеми вложениями? (да/нет) ").strip().casefold() != "да":
                    print("Удаление отменено.")
                    return True
                jarvis.organize_chats("delete", key)
            else:
                jarvis.organize_chats("pin", key, command[1].casefold() == "закрепи")
        print("История обновлена.")
    except (ValueError, sqlite3.Error) as error:
        print(f"Не удалось изменить историю. {error}")
    return True


def confirm_command(prompt):
    try:
        return input(f"\n{prompt}\nДля запуска введите «да», иначе нажмите Enter: ").strip().casefold() == "да"
    except (EOFError, KeyboardInterrupt):
        return False


def main():
    print(f"{JARVIS_NAME} запускается...")
    print("Введите 'exit' для выхода.\n")

    # background_memory=False: анализ диалога для памяти запускаем сами,
    # после ответа и озвучки — так порядок вывода остаётся прежним.
    jarvis = Jarvis(provider=OllamaProvider(confirm_command=confirm_command),
                    background_memory=False, history=ChatHistory("console"))
    print("Команды истории — «чаты», «открой чат N», «новый чат».")
    if jarvis.chat_id:
        print(f"Продолжаем чат №{jarvis.chat_id}.")
    jarvis.preload_voice()

    bus.subscribe(show_event)

    while True:
        user_message = input("Ты: ")

        if user_message.strip().lower() == "голос":
            user_message = listen_from_console(jarvis)

            if not user_message:
                print("JARVIS: Ничего не расслышал.\n")
                continue

            print(f"Ты (голосом): {user_message}")

        if user_message.strip().lower() in ("exit", "выход"):
            jarvis.shutdown()
            print("JARVIS завершает работу.")
            break

        command = user_message.strip().lower()
        if manage_chats(jarvis, user_message):
            continue

        if command == "новый чат":
            jarvis.new_chat()
            print("Открыт новый чат.")
            continue

        if command.startswith("открой чат "):
            try:
                jarvis.open_chat(int(command.removeprefix("открой чат ")))
                for role, text in jarvis.transcript:
                    if role == "thinking":
                        print(f"[Рассуждения]\n{text}")
                        continue
                    if role == "images":
                        print(f"[Изображений в сообщении — {len(text)}]")
                        continue
                    print(f"{'Ты' if role == 'user' else JARVIS_NAME}: {text}")
            except (ValueError, OverflowError):
                print("Укажи номер из списка «чаты».")
            continue

        reply = jarvis.handle_message(user_message)

        if reply.kind == "empty":
            continue

        print(f"JARVIS: {reply.text}\n")

        if reply.kind == "chat":
            jarvis.speak(reply.text)

        if jarvis.analysis_pending:
            jarvis.run_pending_analysis()


if __name__ == "__main__":
    main()
