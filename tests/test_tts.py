"""Проверка управления озвучкой без загрузки голосовой модели и без аудиоустройства."""

import sys
import threading
import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch


class SpeechTest(unittest.TestCase):
    def setUp(self):
        self.player = Mock(SND_ASYNC=1, SND_FILENAME=2)
        prep = Mock()
        prep.prepare_for_speech.side_effect = lambda text: text
        with patch.dict(sys.modules, {"torch": Mock(), "winsound": self.player, "voice.text_prep": prep}):
            from voice.tts import TextToSpeech
        self.voice = TextToSpeech.__new__(TextToSpeech)
        self.voice.model = Mock()
        self.path = Path(self.enterContext(TemporaryDirectory())) / "voice.wav"
        with wave.open(str(self.path), "wb") as wav:
            wav.setparams((1, 2, 8000, 0, "NONE", ""))
            wav.writeframes(bytes(16000))
        self.voice.model.save_wav.return_value = str(self.path)

    def test_stop_during_synthesis_does_not_play_or_leave_audio(self):
        cancelled = threading.Event()

        def save(**kwargs):
            cancelled.set()
            return str(self.path)

        self.voice.model.save_wav.side_effect = save
        self.voice.speak("Привет", cancelled=cancelled)
        self.player.PlaySound.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_stop_during_playback_prevents_more_chunks(self):
        def play(path, flags):
            if path:
                self.voice.stop()
        self.player.PlaySound.side_effect = play
        self.voice.speak("Текст " * 400)
        self.voice.model.save_wav.assert_called_once()
        self.assertLessEqual(len(self.voice.model.save_wav.call_args.kwargs["text"]), 900)
        self.assertEqual(self.player.PlaySound.call_args_list[0].args, (str(self.path), 3))
        self.player.PlaySound.assert_called_with(None, 0)
        self.assertFalse(self.path.exists())
