import pyttsx3


class TextToSpeech:
    def __init__(self):
        self.engine = pyttsx3.init()

        self.engine.setProperty("rate", 175)
        self.engine.setProperty("volume", 1.0)

        self._select_russian_voice()

    def _select_russian_voice(self):
        voices = self.engine.getProperty("voices")

        for voice in voices:
            voice_data = (
                f"{voice.id} "
                f"{voice.name} "
                f"{getattr(voice, 'languages', '')}"
            ).lower()

            if "russian" in voice_data or "рус" in voice_data:
                self.engine.setProperty(
                    "voice",
                    voice.id
                )
                return

    def speak(self, text: str):
        if not text.strip():
            return

        self.engine.say(text)
        self.engine.runAndWait()