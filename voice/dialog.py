"""Локальное выделение реплик и разбор слова активации."""

from collections import deque
import re

import numpy as np

from config import VOICE_THRESHOLD, VOICE_PAUSE, VOICE_WAKE_WORD

RATE = 16000
BLOCK = 480  # 30 мс


def wake_request(text):
    """None — фраза не адресована помощнику, пустая строка — ждём вопрос."""
    word = VOICE_WAKE_WORD.strip()
    if not word:
        return None
    names = [re.escape(word)]
    if word.casefold() == "джарвис":
        # Варианты транскрипции имени, включая разбивку на два слова.
        names.extend([r"(?:джар|джер|жар|дар)[\s-]*в[ие](?:сс?|з)", r"jar[\s-]*vis"])
    separator = r'[\s,.:;!?…—–«»“”"\-]*'
    greeting = r"(?:(?:эй|привет|слушай|hey)(?!\w)" + separator + ")?"
    match = re.match(separator + greeting + "(?:" + "|".join(names) + r")(?!\w)" + separator, text, re.I)
    return text[match.end():].strip() if match else None


def stop_phrase(text):
    return " ".join(re.findall(r"\w+", text.casefold())) in {
        "стоп", "останови голосовой чат", "заверши голосовой чат", "закончи разговор",
    }


class Phrase:
    """Сохраняет начало слова до порога громкости и обрезает длинную тишину."""

    def __init__(self):
        self.before = deque(maxlen=10)
        self.frames = []
        self.voiced = self.quiet = self.elapsed = 0
        self.noise = 0.0

    def feed(self, block):
        self.elapsed += len(block)
        level = float(np.sqrt(np.mean(np.square(block))))
        loud = level >= max(VOICE_THRESHOLD, self.noise * 3)
        if not self.frames:
            self.before.append(block)
            if not loud:
                self.noise = self.noise * .94 + level * .06
                self.voiced = 0
                return False
            self.voiced += len(block)
            if self.voiced < RATE * .09:
                return False
            self.frames.extend(self.before)
        else:
            self.frames.append(block)
            if loud:
                self.voiced += len(block)
        self.quiet = 0 if loud else self.quiet + len(block)
        if self.quiet >= RATE * VOICE_PAUSE or len(self.frames) * BLOCK >= RATE * 45:
            if self.voiced >= RATE * .18:
                return True
            self.frames.clear()
            self.before.clear()
            self.voiced = self.quiet = 0
        return False

    def audio(self):
        return np.concatenate(self.frames).reshape(-1)
