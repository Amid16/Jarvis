import json
import requests

class MemoryDecision:
    def __init__(self, model: str = "qwen3:4b"):
        self.model = model
        self.url = "http://localhost:11434/api/chat"

    def should_remember(self, user_message: str):
        prompt = f"""
You are a memory filter.

Decide whether the user's message contains useful long-term personal information.

Remember:
- name
- preferences
- interests
- skills being learned
- long-term projects
- long-term goals
- stable personal facts

Do not remember:
- questions
- greetings
- temporary actions
- casual conversation
- information useful only for the current chat

Return ONLY valid JSON:

{{"should_remember":true,"memory":"short fact"}}

or:

{{"should_remember":false,"memory":""}}

User message:
{user_message}
"""

        response = requests.post(
            self.url,
            json={
                "model": self.model,
                "messages": [
                    {
                        "role": "user",
                        "content": prompt
                    }
                ],
                "stream": False
            }
        )

        response.raise_for_status()

        data = response.json()

        answer = data["message"]["content"].strip()

        return self._parse_response(answer)
    
    def _parse_response(self, answer: str):
        try:
            result = json.loads(answer)

            return {
                "should_remember": bool(
                    result.get("should_remember", False)
                ),
                "memory": result.get("memory", "").strip()
            }

        except json.JSONDecodeError:
            return {
                "should_remember": False,
                "memory": ""
            }

    def select_forget_candidates(self, query: str, memories):
        if not memories:
            return []

        memories_text = "\n".join(
            f"[{memory[0]}] {memory[1]}"
            for memory in memories
        )

        prompt = f"""
Select memories that match the user's request to forget.

Use meaning, not exact words.

User request:
"{query}"

Candidates:
{memories_text}

Return ONLY valid JSON:

{{"memory_ids":[1,2]}}

If none match:

{{"memory_ids":[]}}
"""

        response = requests.post(
            self.url,
            json={
                "model": self.model,
                "messages": [
                    {
                        "role": "user",
                        "content": prompt
                    }
                ],
                "stream": False
            }
        )

        response.raise_for_status()

        data = response.json()

        answer = data["message"]["content"].strip()

        try:
            result = json.loads(answer)

            memory_ids = result.get("memory_ids", [])

            return [
                int(memory_id)
                for memory_id in memory_ids
            ]

        except (json.JSONDecodeError, ValueError, TypeError):
            return []

    def classify_memory(self, content: str, memories):
        memories_text = "\n".join(
            f"[{memory[0]}] {memory[1]}"
            for memory in memories
        )

        prompt = f"""
    You are a memory manager.

    Compare the new information with existing memories.

    New information:
    "{content}"

    Existing memories:
    {memories_text}

    Choose one:

    DUPLICATE:
    The new information means essentially the same thing as an existing memory.

    UPDATE:
    The new information changes or replaces an existing fact.

    NEW:
    The new information is an additional independent fact.

    Return ONLY valid JSON.

    For DUPLICATE:
    {{"type":"DUPLICATE","memory_id":1}}

    For UPDATE:
    {{"type":"UPDATE","memory_id":1}}

    For NEW:
    {{"type":"NEW","memory_id":null}}
    """

        response = requests.post(
            self.url,
            json={
                "model": self.model,
                "messages": [
                    {
                        "role": "user",
                        "content": prompt
                    }
                ],
                "stream": False
            }
        )

        response.raise_for_status()

        data = response.json()

        return json.loads(
            data["message"]["content"]
        )