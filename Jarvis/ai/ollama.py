import json
import urllib.request

from config import OLLAMA_URL, OLLAMA_MODEL
from ai.provider import AIProvider


class OllamaProvider(AIProvider):

    def chat(self, messages: list[dict]) -> str:
        data = {
            "model": OLLAMA_MODEL,
            "messages": messages,
            "stream": False
        }

        request = urllib.request.Request(
            f"{OLLAMA_URL}/api/chat",
            data=json.dumps(data).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST"
        )

        with urllib.request.urlopen(request) as response:
            result = json.loads(response.read().decode("utf-8"))

        return result["message"]["content"]