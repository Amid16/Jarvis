class Conversation:
    def __init__(
        self,
        system_prompt: str | None = None,
        user_context: str | None = None
    ):
        self.messages = []

        if system_prompt:
            self.messages.append({
                "role": "system",
                "content": system_prompt
            })

        if user_context:
            self.messages.append({
                "role": "system",
                "content": user_context
            })

    def add_user_message(self, content: str):
        self.messages.append({
            "role": "user",
            "content": content
        })

    def add_assistant_message(self, content: str):
        self.messages.append({
            "role": "assistant",
            "content": content
        })

    def get_messages(self):
        return self.messages

    def get_messages_trimmed(self, max_chars: int):
        """
        Системные сообщения и самые свежие реплики, которые помещаются
        в max_chars символов. Нужно, чтобы долгий разговор (особенно в
        окне, которое открыто часами) не переполнил контекст модели и
        не вытеснил из него системный промпт.
        """
        # Системные инструкции всегда в начале. В длинном чате обходим
        # только хвост, который действительно войдёт в запрос.
        prefix = 0
        while prefix < len(self.messages) and self.messages[prefix]["role"] == "system":
            prefix += 1
        start = len(self.messages)
        total = 0
        while start > prefix:
            size = len(self.messages[start - 1]["content"])
            if start < len(self.messages) and total + size > max_chars:
                break
            start -= 1
            total += size

        if start + 1 < len(self.messages) and self.messages[start]["role"] != "user":
            start += 1
        return self.messages[:prefix] + self.messages[start:]

    def clear(self):
        self.messages.clear()