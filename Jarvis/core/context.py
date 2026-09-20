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

    def clear(self):
        self.messages.clear()