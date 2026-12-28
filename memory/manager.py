from memory.database import Database
from memory.decision import MemoryDecision
import re
from core.events import emit
from memory.deduplication import get_keywords
from memory.memory_score import calculate_keyword_match, calculate_memory_score


def select_relevant_facts(query: str, candidates) -> list[str]:
    """Дополнительный отбор только для ответов чат-модели."""
    # Код сравнения дублей и команда «найди:» по-прежнему видят исходную выдачу.
    terms = re.sub(r"\bпользовател\w*\b", "", query, flags=re.IGNORECASE)
    ranked = []
    for _, content, _, similarity in candidates:
        overlap = calculate_keyword_match(terms, content)
        # При отсутствии общих слов оставляем лишь близкие по смыслу записи.
        if not overlap and similarity < 0.80:
            continue
        score = calculate_memory_score(similarity, overlap)
        ranked.append((score, content))

    if not ranked:
        return []
    ranked.sort(key=lambda item: item[0], reverse=True)
    cutoff = ranked[0][0] - 0.12
    return [content[:600] for score, content in ranked[:3] if score >= cutoff]


# Факты, у которых может быть только ОДНО актуальное значение.
# Если приходит новое значение, старая запись обновляется (UPDATE).
SINGLE_VALUE_FACTS = {
    "name": (
        "Имя пользователя: ",
    ),
    "residence": (
        "Пользователь живёт в ",
        "Пользователь переехал в ",
        "Пользователь переехала в ",
    ),
}


class MemoryManager:
    def __init__(self):
        self.database = Database()
        self.search_engine = self.database.search_engine
        self.decision = MemoryDecision()

    def remember(self, content: str):
        # Точный повтор не требует ни эмбеддинга, ни запроса к языковой модели.
        if self.database.contains(content):
            return "DUPLICATE"

        fact_type = self._get_fact_type(content)
        if fact_type:
            for memory_id, existing, _ in self.database.get_memories():
                if self._get_fact_type(existing) == fact_type:
                    if existing.strip().casefold() == content.strip().casefold():
                        return "DUPLICATE"
                    if self.database.update_memory(memory_id, content):
                        return "UPDATE"

        # Для поиска, добавления и обновления нужен один и тот же вектор.
        vector = self.database.embedding_provider.embed(content)
        candidates = self.search_engine.search(content, limit=5, embedding=vector)
        words = get_keywords(content)
        ambiguous = False
        for _, other, _, similarity in candidates:
            if similarity >= 0.97:
                return "DUPLICATE"
            other_words = get_keywords(other)
            shared = len(words & other_words)
            if shared and shared / len(words | other_words) >= 0.75:
                return "DUPLICATE"
            if shared >= 2:
                ambiguous = True

        if ambiguous:
            emit("memory", "Уточняю, нужно ли обновить существующий факт.")
            decision = self.decision.classify_memory(content, candidates)
            if decision["type"] == "DUPLICATE":
                return "DUPLICATE"
            if decision["type"] == "UPDATE" and self.database.update_memory(
                decision["memory_id"], content, embedding=vector
            ):
                return "UPDATE"

        self.database.add_memory(content, embedding=vector)
        return "NEW"

    def process_dialog(self, dialog_text: str):
        """Ищет факты в последних сообщениях диалога и сохраняет их."""
        try:
            facts = self.decision.extract_facts(dialog_text)
        except Exception as error:
            emit(
                "memory",
                f"Анализ диалога не удался: {error}",
                level="warning"
            )
            return []

        if not facts:
            emit("memory", "Анализ диалога: новых фактов нет")
            return []

        results = []

        for fact in facts:
            result = self.remember(fact)

            emit(
                "memory",
                f"Из диалога {result}: {fact}",
                result=result,
                fact=fact
            )

            results.append((fact, result))

        return results

    def _get_fact_type(self, content: str):
        for fact_type, prefixes in SINGLE_VALUE_FACTS.items():
            for prefix in prefixes:
                if content.startswith(prefix):
                    return fact_type

        return None

    def delete(self, memory_id: int):
        return self.database.delete_memory(memory_id)

    def process_message(self, user_message: str):
        memory = self._extract_memory(user_message)

        if not memory:
            return False

        result = self.remember(memory)

        emit(
            "memory",
            f"{result}: {memory}",
            result=result,
            memory=memory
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
            ("я построил ", "Пользователь построил "),
            ("я построила ", "Пользователь построила "),
            ("я создал ", "Пользователь создал "),
            ("я создала ", "Пользователь создала "),
            ("я сделал ", "Пользователь сделал "),
            ("я сделала ", "Пользователь сделала "),
            ("я живу в ", "Пользователь живёт в "),
            ("я переехал в ", "Пользователь переехал в "),
            ("я переехала в ", "Пользователь переехала в "),
        )

        lower_text = text.lower()

        for prefix, replacement in patterns:
            if lower_text.startswith(prefix):
                value = text[len(prefix):].strip()

                if value:
                    return replacement + value

        return None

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
