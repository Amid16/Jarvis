"""Буфер текста, который ещё не передан в Silero."""

import re

from PyQt6.QtGui import QTextDocument


_END = re.compile(r'''[.!?…]+[»”"')*_]*(?=\s|$)|\n+''')
_PAUSE = re.compile(r"[,;:]\s+|\s+[—–]\s+")
_SPACE = re.compile(r"\s+")


def _plain(text):
    doc = QTextDocument()
    flags = QTextDocument.MarkdownFeature
    doc.setMarkdown(text, flags.MarkdownDialectGitHub | flags.MarkdownNoHTML)
    return doc.toPlainText().strip()


def _open_markup(text):
    # Ждём окончания ссылки или выделения, чтобы не читать разметку по частям.
    return (text.count("`") % 2 or text.count("**") % 2 or text.count("__") % 2
            or text.rfind("[") > text.rfind("]") or text.rfind("](") > text.rfind(")"))


class Narration:
    def __init__(self):
        self.buffer = ""
        self.started = False

    def add(self, text):
        self.buffer += text

    def take(self, *, timed=False, final=False):
        """Отдаёт только целые слова. После завершения можно отдать и последнее слово без пробела."""
        text = self.buffer
        if not text.strip():
            return ""
        # Длинный остаток после окончания генерации тоже подаём небольшими частями.
        limit = 36 if not self.started else 160
        if final and len(text) <= limit:
            cut = len(text)
        else:
            cut = self._boundary(text, limit, timed)
            if not cut:
                if not final:
                    return ""
                cut = len(text)
        self.buffer = text[cut:]
        result = _plain(text[:cut])
        if result:
            self.started = True
        elif final and self.buffer.strip():
            # Например, после отдельного разделителя Markdown.
            result = _plain(self.buffer)
            self.buffer = ""
        return result

    def _boundary(self, text, limit, timed):
        # Ограничиваем поиск, даже если модель выводит длинный блок кода.
        for match in _END.finditer(text):
            if match.start() > limit:
                break
            # Точка в конце токена может оказаться частью числа.
            if match.end() == len(text) and re.search(r"\d\.$", text):
                continue
            if not _open_markup(text[:match.end()]):
                return match.end()
        if not self.started:
            for match in _PAUSE.finditer(text):
                if match.start() > limit:
                    break
                if not _open_markup(text[:match.end()]):
                    return match.end()
        if timed or len(text) >= limit:
            cut = 0
            for match in _SPACE.finditer(text):
                if match.start() > limit:
                    return cut
                if match.start() and not _open_markup(text[:match.start()]):
                    cut = match.end()
            return cut
        return 0
