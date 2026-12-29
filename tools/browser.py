"""Правила доступа к встроенному браузеру. Ожидание пользователя вне GUI."""

import json
import os
import re
import time
from pathlib import Path
from threading import Condition
from urllib.parse import urlsplit


class BrowserStopped(Exception):
    """Больше не выполнять инструменты до следующего сообщения."""


class BrowserUnavailable(RuntimeError):
    """Безопасное сообщение о проблеме с локальным браузером."""


class _Takeover(Exception):
    """Пропустить запланированное действие и передать окно пользователю."""


class BrowserGate:
    """Связь панели Qt с рабочим потоком, в том числе во время ожидания входа."""

    def __init__(self, report):
        self.report = report
        self.condition = Condition()
        self.ticket = 0
        self.reset()

    def reset(self):
        with self.condition:
            self.cancelled = self.manual = False
            self.pending = None

    def respond(self, decision, ticket=None):
        with self.condition:
            if decision == "stop":
                self.cancelled = True
            elif decision == "take":
                self.manual = True
            elif decision == "allow" and ticket is not None and ticket == self.pending:
                self.pending = None
            self.condition.notify_all()

    def check(self):
        with self.condition:
            if self.cancelled:
                raise BrowserStopped
            if self.manual:
                raise _Takeover

    def wait(self, message, *, login=False):
        with self.condition:
            if login:
                self.manual = False
            self.check()
            self.ticket += 1
            self.pending = self.ticket
            self.report("manual" if login else "confirm", message, self.ticket)
            self.condition.wait_for(lambda: self.cancelled or self.manual or self.pending is None)
            self.check()


def profile_path():
    root = os.getenv("LOCALAPPDATA") or os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share"
    return Path(root) / "Jarvis" / "WebEngineProfile"


def origin(url):
    """Принимаем только обычные публичные HTTPS-адреса без логина и пароля."""
    if not isinstance(url, str) or len(url) > 2048 or re.search(r'[\s\\\x00-\x1f\x7f]', url):
        return ""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").encode("idna").decode("ascii").rstrip(".")
        if parts.scheme != "https" or parts.username is not None or parts.port not in (None, 443):
            return ""
        if not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z][a-z0-9-]+", host):
            return ""
        if host.endswith((".localhost", ".local", ".internal", ".home", ".lan")):
            return ""
        return "https://" + host
    except (ValueError, UnicodeError):
        return ""


class BrowserSession:
    """Рабочий поток получает данные через вызовы панели, без доступа к виджетам."""

    def __init__(self, gate, call):
        self.gate = gate
        self.call = call
        self.allowed = set()
        self.targets = {}
        self.source = None

    def open_manual(self):
        self.call("show")

    def _clear_targets(self):
        self.source = None
        self.targets.clear()

    def finish_turn(self):
        self._clear_targets()
        self.allowed.clear()

    def _progress(self, message):
        self.gate.check()
        self.gate.report("active", message, 0)

    def _page(self):
        # Идентификатор вкладки, поколение документа и адрес. Перезагрузка
        # того же URL также делает старое подтверждение недействительным.
        deadline = time.monotonic() + 15
        while True:
            self.gate.check()
            page, loading = self.call("current")
            if not loading:
                return page
            if time.monotonic() >= deadline:
                raise BrowserUnavailable("Страница ещё загружается. Дождитесь загрузки и повторите вопрос.")
            time.sleep(0.1)

    def _grant(self, page):
        self.gate.check()
        site = origin(page[2])
        if not site:
            raise _Takeover
        if site not in self.allowed:
            self.gate.wait(f"Разрешить JARVIS читать видимый текст и считать ссылки на {site} до конца этого ответа?")
            if self._page() != page:
                raise _Takeover
            self.allowed.add(site)
        return site

    def _read(self, page):
        self._clear_targets()
        site = self._grant(page)
        self._progress(f"Читаю страницу · {site}")
        data = self.call("read", page)
        self.gate.check()
        if not data or data.get("login") or self._page() != page:
            raise _Takeover
        self.source = page
        for item in data["elements"]:
            self.targets[str(item["id"])] = {k: v for k, v in item.items() if k != "id"}
            # Адрес нужен только для проверки перед кликом, модель его не получает.
            item.pop("href", None)
        return json.dumps({"site": site, **data}, ensure_ascii=False)

    def _interact(self, page, action, args):
        key = str(args.get("element", ""))
        if key not in self.targets or self.source != page:
            return "Страница изменилась или элемент не найден. Вызови read и выбери новый номер."
        info = self.targets[key]
        name = info["label"]
        text = args.get("text")
        if action in ("fill", "enter") and info["kind"] != "field":
            return "Для ввода нужно выбрать поле (field)."
        if action == "fill":
            if not isinstance(text, str) or not text.strip() or len(text) > 1000:
                return "Нужен текст длиной от 1 до 1000 символов."
            detail = f"Ввести в поле «{name}»\n{text}"
        elif action == "enter":
            detail = f"Нажать Enter в поле «{name}»? Это может отправить форму."
        else:
            if info.get("href") and not origin(info["href"]):
                return "Этот переход недоступен. Предложи ручное управление."
            detail = f"Нажать «{name}»?"
            if info.get("href"):
                detail += "\n" + info["href"]
        self.gate.wait(f"{origin(page[2])}\n{detail}")
        activity = {"fill": "Заполняю поле", "enter": "Нажимаю Enter", "click": "Нажимаю элемент"}[action]
        self._progress(f"{activity} №{key} · {origin(page[2])}")
        if not self.call("act", page, action, key, info, text if action == "fill" else None):
            return "Элемент изменился. Действие пропущено. Снова прочитай страницу."
        return None

    def _step(self, args):
        action = args.get("action")
        if action == "open":
            url = args.get("url")
            site = origin(url)
            if not site:
                return "Нужен полный HTTPS-адрес общедоступного сайта без данных входа."
            self.gate.wait(f"Открыть адрес и разрешить чтение этого сайта на время ответа?\n{url}")
            self._progress(f"Открываю {site}")
            self.call("open", url)
            self.allowed.add(site)
        elif action in ("read", "click", "fill", "enter", "scroll_down", "scroll_up", "back", "handoff"):
            if action == "handoff":
                raise _Takeover
            self.call("show")
            page = self._page()
            if action == "read":
                return self._read(page)
            site = self._grant(page)
            if action in ("click", "fill", "enter"):
                error = self._interact(page, action, args)
                if error:
                    return error
            elif action == "back":
                self.gate.wait(f"Вернуться на предыдущую страницу вкладки {site}?")
                self._progress("Возвращаюсь на предыдущую страницу")
                if not self.call("back", page):
                    return "Нет предыдущей страницы или вкладка изменилась."
            else:
                self._progress("Прокручиваю страницу")
                if not self.call("scroll", page, action == "scroll_down"):
                    return "Вкладка изменилась. Снова прочитай страницу."
        else:
            return "Неизвестное действие браузера."
        # Даём обработчикам сайта начать переход, загрузку ждём в _page.
        time.sleep(0.25)
        return self._read(self._page())

    def run(self, args):
        try:
            try:
                self.gate.check()
                return self._step(args if isinstance(args, dict) else {})
            except _Takeover:
                self._clear_targets()
                self.open_manual()
            while True:
                self.gate.wait("Управляете вы. Войдите на сайте вручную, откройте нужную вкладку "
                               "и верните управление. Пароли и коды вводите только на сайте.", login=True)
                try:
                    return self._read(self._page())
                except _Takeover:
                    continue
        except BrowserStopped:
            raise
        except BrowserUnavailable:
            raise
        except Exception:
            # Исключения браузера могут содержать URL, содержимое и аргументы форм.
            self._clear_targets()
            return "Браузер не подтвердил действие. Проверь страницу через read, не повторяй отправку."
