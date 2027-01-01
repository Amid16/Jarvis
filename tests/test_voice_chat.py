"""Реплики с синтетического микрофона без загрузки Whisper."""

import sys
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from voice.dialog import BLOCK, Phrase, wake_request


class VoiceTest(unittest.TestCase):
    def test_wake_at_start_only(self):
        self.assertIsNone(wake_request("Объясни, кто такой Джарвис"))
        self.assertIsNone(wake_request("Джарвису"))
        self.assertEqual(wake_request("Джарвис!"), "")
        self.assertEqual(wake_request("Jarvis, сколько времени?"), "сколько времени?")
        self.assertEqual(wake_request("ДЖАРВИС — Открой сайт"), "Открой сайт")

    def test_pause_and_noise(self):
        phrase = Phrase()
        silence = np.zeros((BLOCK, 1), dtype=np.float32)
        speech = silence + .05
        for block in [silence] * 800 + [speech] * 3 + [silence] * 60:
            self.assertFalse(phrase.feed(block))
        self.assertFalse(phrase.frames)
        for block in [speech] * 14 + [silence] * 10 + [speech] * 10:
            self.assertFalse(phrase.feed(block))
        self.assertTrue(any(phrase.feed(silence) for _ in range(40)))
        self.assertEqual(phrase.audio().ndim, 1)

    def test_microphone_closed_before_transcription(self):
        with patch.dict(sys.modules, {"sounddevice": Mock(), "faster_whisper": Mock()}):
            from voice.stt import SpeechToText
        recorder = SpeechToText.__new__(SpeechToText)
        recorder.model = Mock()
        closed = []
        phases = []

        class Microphone:
            def __init__(self, callback, **kwargs):
                self.callback = callback

            def __enter__(self):
                for level in [.05] * 15 + [0] * 40:
                    self.callback(np.full((BLOCK, 1), level, dtype=np.float32), BLOCK, None, None)
                return self

            def __exit__(self, *exc):
                closed.append(True)

        def recognize(audio, **kwargs):
            self.assertTrue(closed)
            self.assertTrue(kwargs["vad_filter"])
            return [SimpleNamespace(text=" Привет!")], None

        recorder.model.transcribe.side_effect = recognize
        with patch("voice.stt.sd.InputStream", Microphone):
            text = recorder.listen_phrase(threading.Event(), False, phases.append)
        self.assertEqual(text, "Привет!")
        self.assertEqual(phases, ["listening", "recognizing"])
