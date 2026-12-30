"""
Консольный интерфейс JARVIS.

Вся логика (память, команды, агент, голос) живёт в ядре core/jarvis.py.
Здесь только ввод с клавиатуры и вывод в консоль. Так же устроен любой
другой интерфейс, например окно на PyQt6 (см. docs/UI_INTEGRATION.md).
"""

from config import JARVIS_NAME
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


def main():
    print(f"{JARVIS_NAME} запускается...")
    print("Введите 'exit' для выхода.\n")

    # background_memory=False: анализ диалога для памяти запускаем сами,
    # после ответа и озвучки — так порядок вывода остаётся прежним.
    jarvis = Jarvis(background_memory=False, history=ChatHistory("console"))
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
        if command == "чаты":
            chats = jarvis.list_chats()
            for key, title in chats:
                print(f"[{key}] {title}")
            if not chats:
                print("Сохранённых чатов пока нет.")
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
