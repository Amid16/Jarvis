from queue import Empty, Full, Queue
from time import monotonic

import numpy as np
import sounddevice as sd
from faster_whisper import WhisperModel

from core.events import emit


SAMPLE_RATE = 16000
MODEL_SIZE = "small"


class SpeechToText:
    """
    Запись с микрофона и распознавание речи.

    Не зависит от интерфейса: start() начинает запись и сразу
    возвращает управление, stop() заканчивает запись и возвращает
    распознанный текст. Консоль ждёт между ними нажатия Enter,
    окно — нажатия кнопки.
    """

    def __init__(self):
        emit("stt", "Загружаю модель распознавания речи...")

        # device="cpu" — работает без настройки CUDA.
        # Если захочешь ускорить через видеокарту, можно
        # поменять на device="cuda", compute_type="float16",
        # но для этого понадобятся дополнительные библиотеки
        # NVIDIA (cuDNN, cuBLAS). Пока не обязательно.
        self.model = WhisperModel(
            MODEL_SIZE,
            device="cpu",
            compute_type="int8"
        )

        emit("stt", "Модель загружена.")

        self._frames = []
        self._stream = None

    @property
    def recording(self) -> bool:
        return self._stream is not None

    def start(self):
        """Начинает запись с микрофона. Не блокирует."""
        if self._stream is not None:
            return

        self._frames = []

        self._stream = sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="float32",
            callback=self._on_audio
        )

        self._stream.start()

    def _on_audio(self, indata, frames, time, status):
        self._frames.append(indata.copy())

    def _close_stream(self):
        stream, self._stream = self._stream, None

        if stream is not None:
            try:
                stream.stop()
            finally:
                stream.close()

    def cancel(self):
        """Прекращает запись и выбрасывает записанное."""
        try:
            self._close_stream()
        finally:
            self._frames = []

    def stop(self) -> str:
        """Заканчивает запись и возвращает распознанный текст."""
        if self._stream is None:
            return ""

        self._close_stream()

        frames, self._frames = self._frames, []

        if not frames:
            return ""

        audio = np.concatenate(frames, axis=0).reshape(-1)
        del frames

        emit("stt", "Распознаю...")

        segments, _ = self.model.transcribe(
            audio,
            language="ru"
        )

        text = " ".join(
            segment.text.strip()
            for segment in segments
        )

        return text.strip()

    def _recognize(self, audio, cancelled, waiting):
        # Короткое имя может целиком отфильтроваться вторым детектором речи.
        # Без фильтра повторяем только поиск имени, не отправляем фоновый текст.
        filters = [True, False] if waiting and len(audio) <= SAMPLE_RATE * 4 else [True]
        for filtered in filters:
            if cancelled.is_set():
                return ""
            segments, _ = self.model.transcribe(
                audio, language="ru", beam_size=3 if waiting else 1,
                condition_on_previous_text=False, vad_filter=filtered,
                vad_parameters={"min_silence_duration_ms": 400},
            )
            parts = []
            for segment in segments:
                if cancelled.is_set():
                    return ""
                parts.append(segment.text.strip())
            text = " ".join(parts).strip()
            if text:
                return text
        return ""

    def listen_phrase(self, cancelled, waiting, progress):
        """При проверке имени продолжаем записывать начало следующей фразы."""
        from config import VOICE_IDLE_TIMEOUT
        from voice.dialog import BLOCK, Phrase, RATE, wake_request

        if cancelled.is_set():
            return ""
        phrase = Phrase()
        # Во время проверки слова Whisper может занять несколько секунд.
        blocks = Queue(maxsize=RATE * 15 // BLOCK)

        def receive(indata, frames, timestamp, status):
            if cancelled.is_set():
                raise sd.CallbackStop
            try:
                blocks.put_nowait(indata.copy())
            except Full:
                pass

        with sd.InputStream(samplerate=RATE, channels=1, dtype="float32",
                            blocksize=BLOCK, callback=receive) as stream:
            progress("waiting" if waiting else "listening")
            last_audio = monotonic()
            while not cancelled.is_set():
                try:
                    block = blocks.get(timeout=0.1)
                except Empty:
                    if not stream.active or monotonic() - last_audio > 3:
                        raise OSError("Микрофон не передаёт звук.")
                    continue
                last_audio = monotonic()
                if not phrase.feed(block):
                    if not waiting and not phrase.frames and phrase.elapsed >= RATE * VOICE_IDLE_TIMEOUT:
                        progress("timeout")
                        return ""
                    continue
                if not waiting:
                    break
                progress("checking")
                text = self._recognize(phrase.audio(), cancelled, True)
                if cancelled.is_set():
                    return ""
                request = wake_request(text)
                if request:
                    # Окно отделяет имя от вопроса при обработке результата.
                    return text
                phrase = Phrase()
                last_audio = monotonic()
                if request is None:
                    progress("miss" if text else "unclear")
                else:
                    waiting = False
                    progress("activated")
        if cancelled.is_set():
            return ""
        progress("recognizing")
        return self._recognize(phrase.audio(), cancelled, False)
