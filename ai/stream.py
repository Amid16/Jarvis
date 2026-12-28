"""Поток /api/chat Ollama для окна. Один объект на последовательные запросы окна."""

import http.client
import json
import socket
import threading
import urllib.error
from contextlib import suppress
from urllib.parse import urlsplit


class GenerationStopped(Exception):
    def __init__(self, partial):
        super().__init__("Ответ остановлен.")
        self.partial = partial


class OllamaStream:
    def __init__(self, delta):
        self.delta = delta
        self._lock = threading.Lock()
        self._socket = None
        self.cancelled = threading.Event()
        self.reset()

    def reset(self):
        # Вызывается до передачи следующего сообщения рабочему потоку.
        self.cancelled.clear()
        self._partial = []
        self._had_thinking = False

    def cancel(self):
        self.cancelled.set()
        # Закрытия HTTPResponse из другого потока недостаточно: чтение может
        # ждать даже первых заголовков, пока Ollama загружает модель.
        with self._lock:
            if self._socket is not None:
                with suppress(OSError):
                    self._socket.shutdown(socket.SHUT_RDWR)

    def check(self):
        if self.cancelled.is_set():
            raise GenerationStopped("".join(self._partial))

    def request(self, base_url, data, timeout, *, agent=False):
        self.check()
        url = urlsplit(base_url.rstrip("/") + "/api/chat")
        connection = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
        conn = connection(url.hostname, url.port, timeout=timeout)
        body = json.dumps({**data, "stream": True}, ensure_ascii=False).encode("utf-8")
        try:
            conn.connect()
            with self._lock:
                self._socket = conn.sock
            self.check()
            conn.request("POST", url.path, body, {"Content-Type": "application/json"})
            with conn.getresponse() as response:
                if response.status >= 400:
                    raise urllib.error.HTTPError(url.geturl(), response.status, response.reason,
                                                 response.headers, None)
                return self._read(response, agent=agent)
        finally:
            with self._lock:
                self._socket = None
            conn.close()
            # Отличаем штатный обрыв по кнопке от сетевого сбоя.
            self.check()

    def _read(self, lines, *, agent=False):
        content, thinking, calls = [], [], []
        if not agent:
            # При остановке возвращаем те же фрагменты, которые ушли в окно.
            self._partial = content
        for line in lines:
            self.check()
            if not line.strip():
                continue
            part = json.loads(line)
            if part.get("error"):
                raise RuntimeError(f"Ollama: {part['error']}")
            message = part.get("message") or {}
            thought = message.get("thinking")
            if thought:
                prefix = ""
                if not thinking:
                    prefix = "\n\n" if self._had_thinking else ""
                    if agent:
                        prefix += "Агент\n"
                    self._had_thinking = True
                thinking.append(thought)
                self.delta("thinking", prefix + thought)
            text = message.get("content")
            if text:
                content.append(text)
                if not agent:
                    self.delta("content", text)
            calls.extend(message.get("tool_calls") or [])
            if part.get("done"):
                self.check()
                result = {"role": "assistant", "content": "".join(content)}
                if thinking:
                    result["thinking"] = "".join(thinking)
                if calls:
                    result["tool_calls"] = calls
                    # Вводная фраза перед инструментом не является итоговым ответом.
                    if content and not agent:
                        self._partial.clear()
                        self.delta("reset", "")
                return {**part, "message": result}
        self.check()
        raise ConnectionError("Поток Ollama оборвался без завершения ответа.")
