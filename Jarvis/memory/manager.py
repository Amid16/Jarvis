from memory.database import Database
from memory.search import MemorySearch
from memory.decision import MemoryDecision
import re
from memory.deduplication import calculate_keyword_similarity
import time

class MemoryManager:
    def __init__(self):
        self.database = Database()
        self.search_engine = MemorySearch(self.database)
        self.decision = MemoryDecision()

    def remember(self, content: str):
        similar_memories = self.search(
            content,
            limit=5
        )

        print(f"[Memory] Checking: {content}")

        for memory in similar_memories:
            print(
                f"[Memory] Candidate [{memory[0]}]: {memory[1]}"
            )
            print(
                f"[Memory] Semantic similarity: "
                f"{memory[3]:.4f}"
            )

            keyword_similarity = calculate_keyword_similarity(
                content,
                memory[1]
            )

            print(
                f"[Memory] Keyword similarity: "
                f"{keyword_similarity:.4f}"
            )

        if not similar_memories:
            self.database.add_memory(content)
            return "NEW"

        # Сначала проверяем очевидные дубли.
        for memory in similar_memories:
            existing_content = memory[1]
            semantic_similarity = memory[3]

            keyword_similarity = calculate_keyword_similarity(
                content,
                existing_content
            )

            if keyword_similarity >= 0.75:
                return "DUPLICATE"

            if semantic_similarity >= 0.97:
                return "DUPLICATE"

        # Если информация явно новая — сохраняем сразу.
        if self._is_obviously_new(content, similar_memories):
            self.database.add_memory(content)
            return "NEW"

        # Остались неоднозначные случаи.
        decision = self.decision.classify_memory(
            content,
            similar_memories
        )

        decision_type = decision["type"]

        if decision_type == "DUPLICATE":
            return "DUPLICATE"

        if decision_type == "UPDATE":
            memory_id = decision.get("memory_id")

            if not isinstance(memory_id, int):
                self.database.add_memory(content)
                return "NEW"

            updated = self.database.update_memory(
                memory_id,
                content
            )

            if updated:
                return "UPDATE"

            self.database.add_memory(content)
            return "NEW"

        self.database.add_memory(content)
        return "NEW"

    def _is_obviously_new(self, content: str, memories):
        content_words = set(
            content.lower().split()
        )

        for memory in memories:
            existing_words = set(
                memory[1].lower().split()
            )

            common_words = content_words & existing_words

            if len(common_words) >= 2:
                return False

        return True

    def delete(self, memory_id: int):
        return self.database.delete_memory(memory_id)

    def process_message(self, user_message: str):
        if not self._looks_like_memory(user_message):
            return False

        memory = self._extract_memory(user_message)

        if not memory:
            return False

        result = self.remember(memory)

        print(
            f"[Memory] {result}: {memory}"
        )

        return result

    def _extract_memory(self, user_message: str):
        text = user_message.strip()

        patterns = (
            ("меня зовут ", "Имя пользователя: "),
            ("я люблю ", "Пользователь любит "),
            ("мне нравится ", "Пользователю нравится "),
            ("я изучаю ", "Пользователь изучает "),
            ("я учусь ", "Пользователь учится "),
            ("я занимаюсь ", "Пользователь занимается "),
            ("я разрабатываю ", "Пользователь разрабатывает "),
            ("я делаю ", "Пользователь делает "),
            ("я играю ", "Пользователь играет "),
            ("моя цель ", "Цель пользователя: "),
            ("я хочу научиться ", "Пользователь хочет научиться "),
        )

        lower_text = text.lower()

        for prefix, replacement in patterns:
            if lower_text.startswith(prefix):
                value = text[len(prefix):].strip()

                if value:
                    return replacement + value

        return None
    
    def _looks_like_memory(self, text: str):
        text = text.lower().strip()

        memory_patterns = (
            r"\bя люблю\b",
            r"\bмне нравится\b",
            r"\bя изучаю\b",
            r"\bя учусь\b",
            r"\bя занимаюсь\b",
            r"\bя разрабатываю\b",
            r"\bя делаю\b",
            r"\bя играю\b",
            r"\bменя зовут\b",
            r"\bмоего .* зовут\b",
            r"\bмоя цель\b",
            r"\bя хочу научиться\b",
        )

        for pattern in memory_patterns:
            if re.search(pattern, text):
                return True

        return False

    def get_all(self):
        return self.database.get_memories()

    def search(self, query: str, limit: int = 5):
        return self.search_engine.search(query, limit)

    def find_forget_candidates(self, query: str, limit: int = 3):
        return self.search(query, limit)

    def select_forget_candidates(self, query: str, memories):
        return self.decision.select_forget_candidates(
            query,
            memories
        )

    def close(self):
        self.database.close()