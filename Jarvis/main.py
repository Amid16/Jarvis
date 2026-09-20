from config import JARVIS_NAME
from ai.ollama import OllamaProvider
from ai.prompts.loader import load_prompt
from core.context import Conversation
from core.user import UserProfile
from memory.manager import MemoryManager
from voice.tts import TextToSpeech


def main():
    print(f"{JARVIS_NAME} запускается...")
    print("Введите 'exit' для выхода.\n")

    ai = OllamaProvider()
    memory = MemoryManager()
    tts = TextToSpeech()

    pending_forget = None

    system_prompt = load_prompt("chat")

    user = UserProfile("Амид")

    conversation = Conversation(
        system_prompt=system_prompt,
        user_context=user.get_context()
    )

    while True:
        user_message = input("Ты: ")

        if user_message.lower().startswith("запомни:"):
            memory_text = user_message[8:].strip()

            if memory_text:
                memory.remember(memory_text)
                print("JARVIS: Запомнил.\n")
            else:
                print("JARVIS: После 'запомни:' нужно указать информацию.\n")

            continue

        if user_message.lower().startswith("найди:"):
            search_text = user_message[6:].strip()

            if search_text:
                memories = memory.search(search_text)

                if memories:
                    print("JARVIS: Нашёл в памяти:")

                    for memory_item in memories:
                        print(f"- {memory_item[1]}")

                    print()
                else:
                    print("JARVIS: Ничего не нашёл в памяти.\n")
            else:
                print("JARVIS: После 'найди:' нужно указать текст для поиска.\n")

            continue

        if user_message.lower() == "exit" or user_message.lower() == "выход":
            print("JARVIS завершает работу.")
            break

        if pending_forget is not None:
            answer = user_message.lower().strip()

            if answer in ("да", "yes", "д", "y"):
                deleted_count = 0

                for memory_id, _, _, _ in pending_forget:
                    if memory.delete(memory_id):
                        deleted_count += 1

                print(
                    f"JARVIS: Удалил воспоминаний: {deleted_count}.\n"
                )

                pending_forget = None
                continue

            if answer in ("нет", "no", "н", "n"):
                print("JARVIS: Ничего не удаляю.\n")

                pending_forget = None
                continue

            print("JARVIS: Ответь «да» или «нет».\n")
            continue

        if user_message.lower().startswith("забудь:"):
            forget_query = user_message[7:].strip()

            if not forget_query:
                print(
                    "JARVIS: После 'забудь:' нужно указать, "
                    "что именно забыть.\n"
                )
                continue

            candidates = memory.find_forget_candidates(
                forget_query,
                limit=5
            )

            if not candidates:
                print(
                    "JARVIS: Я не нашёл подходящих воспоминаний.\n"
                )
                continue

            selected_ids = memory.select_forget_candidates(
                forget_query,
                candidates
            )

            selected_memories = [
                memory_item
                for memory_item in candidates
                if memory_item[0] in selected_ids
            ]

            if not selected_memories:
                print(
                    "JARVIS: Я не нашёл воспоминаний, "
                    "которые точно соответствуют запросу.\n"
                )
                continue

            pending_forget = selected_memories

            print("\nJARVIS: Я нашёл:\n")

            for memory_id, content, created_at, similarity in selected_memories:
                print(
                    f"[{memory_id}] {content}"
                )

            print(
                "\nУдалить эти воспоминания? "
                "(да/нет)\n"
            )

            continue

        if user_message.lower() == "память":
            memories = memory.get_all()

            if memories:
                print("\nJARVIS: Моя долговременная память:\n")

                for memory_item in memories:
                    memory_id = memory_item[0]
                    content = memory_item[1]
                    created_at = memory_item[2]

                    print(
                        f"[{memory_id}] {content} "
                        f"({created_at})"
                    )

                print()
            else:
                print("JARVIS: Долговременная память пуста.\n")

            continue

        if user_message.lower().startswith("удали память"):
            command = user_message[len("удали память"):].strip()

            try:
                memory_id = int(command)
            except ValueError:
                print(
                    "JARVIS: Укажи ID памяти. Например: "
                    "'удали память 5'.\n"
                )
                continue

            deleted = memory.delete(memory_id)

            if deleted:
                print(
                    f"JARVIS: Воспоминание [{memory_id}] удалено.\n"
                )
            else:
                print(
                    f"JARVIS: Воспоминание [{memory_id}] не найдено.\n"
                )

            continue

        memory_result = memory.process_message(user_message)

        if memory_result == "NEW":
            print("JARVIS: Новая информация сохранена в память.\n")

        elif memory_result == "UPDATE":
            print(
                "JARVIS: Похоже, информация изменилась. "
                "Я сохранил новую версию.\n"
            )

        memory_context = memory.search(user_message)

        if memory_context:
            memory_text = "\n".join(
                f"- {memory_item[1]}"
                for memory_item in memory_context
            )

            user_message_with_memory = (
                f"Информация из долговременной памяти пользователя:\n"
                f"{memory_text}\n\n"
                f"Вопрос пользователя:\n"
                f"{user_message}"
            )

        else:
            user_message_with_memory = user_message

        conversation.add_user_message(user_message_with_memory)

        print("\nJARVIS думает...\n")

        answer = ai.chat(conversation.get_messages())

        print(f"JARVIS: {answer}\n")

        tts.speak(answer)

        conversation.add_assistant_message(answer)

    memory.close()


if __name__ == "__main__":
    main()