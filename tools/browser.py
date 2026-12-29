"""Видимое окно Playwright. Только рабочий поток обращается к браузеру."""

import json
import os
import re
from pathlib import Path
from threading import Condition
from urllib.parse import urlsplit

from tools.browser_page import inspect_page, describe_element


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
    return Path(root) / "Jarvis" / "ChromeProfile"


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
    """Один отдельный постоянный профиль, разрешения выдаются на один ответ."""

    def __init__(self, gate):
        self.gate = gate
        self.playwright = self.context = None
        self.targets = {}
        self.allowed = set()
        self.source = None

    def _start(self):
        if self.context is not None:
            try:
                if self.context.pages:
                    self.context.pages[0].wait_for_timeout(1)
                    return
            except Exception:
                pass
            self.close()
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise BrowserUnavailable("Для браузера установите Playwright командой python -m pip install playwright.")
        try:
            self.playwright = sync_playwright().start()
            chromium = self.playwright.chromium
            self.context = chromium.launch_persistent_context(
                str(profile_path()), channel="chrome", headless=False, no_viewport=True,
                accept_downloads=False, chromium_sandbox=True, timeout=20000,
            )
            self.context.set_default_timeout(4000)
            self.context.set_default_navigation_timeout(15000)
        except Exception:
            self.close()
            raise BrowserUnavailable("Не удалось открыть Google Chrome. Проверьте, что Chrome установлен, "
                                     "и закройте другие окна профиля JARVIS.") from None

    def _page(self):
        pages = [page for page in self.context.pages if not page.is_closed()]
        for page in reversed(pages):
            if page.evaluate("document.visibilityState === 'visible'"):
                return page
        if not pages:
            raise BrowserUnavailable("Окно браузера закрыто.")
        if len(pages) > 1:
            raise BrowserUnavailable("Не удалось определить активную вкладку. Разверните Chrome JARVIS "
                                     "и выберите нужную вкладку.")
        return pages[0]

    def open_manual(self):
        """Открытие по кнопке не отправляет модели никаких данных."""
        self._start()
        self._page().bring_to_front()

    def _clear_targets(self):
        self.source = None
        for handle, _ in self.targets.values():
            try:
                handle.dispose()
            except Exception:
                pass
        self.targets.clear()

    def finish_turn(self):
        self._clear_targets()
        self.allowed.clear()

    def close(self):
        self.finish_turn()
        if self.context is not None:
            try:
                self.context.close()
            except Exception:
                pass
            self.context = None
        if self.playwright is not None:
            try:
                self.playwright.stop()
            except Exception:
                pass
            self.playwright = None

    def _progress(self, message):
        self.gate.check()
        self.gate.report("active", message, 0)

    def _grant(self, page):
        self.gate.check()
        site = origin(page.url)
        if not site:
            raise _Takeover
        if site not in self.allowed:
            self.gate.wait(f"Разрешить JARVIS читать видимый текст и считать ссылки на {site} до конца этого ответа?")
            if origin(page.url) != site or self._page() != page:
                raise _Takeover
            self.allowed.add(site)
        return site

    def _read(self, page):
        self._clear_targets()
        site = self._grant(page)
        self._progress(f"Читаю страницу · {site}")
        url = page.url
        data, self.targets = inspect_page(page)
        self.gate.check()
        if data.get("login") or url != page.url:
            raise _Takeover
        self.source = (page, url)
        return json.dumps({"site": site, **data}, ensure_ascii=False)

    def _interact(self, page, action, args):
        key = str(args.get("element", ""))
        if key not in self.targets or self.source != (page, page.url):
            return "Страница изменилась или элемент не найден. Вызови read и выбери новый номер."
        element, info = self.targets[key]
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
        self.gate.wait(f"{origin(page.url)}\n{detail}")
        # Подтверждение относится только к этому элементу на прежней странице.
        if (self._page() != page or self.source != (page, page.url)
                or describe_element(element) != info):
            return "Элемент изменился. Действие пропущено. Снова прочитай страницу."
        activity = {"fill": "Заполняю поле", "enter": "Нажимаю Enter", "click": "Нажимаю элемент"}[action]
        self._progress(f"{activity} №{key} · {origin(page.url)}")
        if action == "fill":
            element.fill(text)
        elif action == "enter":
            element.press("Enter")
        else:
            element.click()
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
            self._start()
            self.gate.check()
            self.allowed.add(site)
            page = self._page()
            if page.url not in ("about:blank", "chrome://newtab/"):
                page = self.context.new_page()
            page.bring_to_front()
            self.gate.check()
            page.goto(url, wait_until="domcontentloaded")
        elif action in ("read", "click", "fill", "enter", "scroll_down", "scroll_up", "back", "handoff"):
            self._start()
            self.gate.check()
            page = self._page()
            if action == "handoff":
                raise _Takeover
            if action == "read":
                return self._read(page)
            self._grant(page)
            if action in ("click", "fill", "enter"):
                error = self._interact(page, action, args)
                if error:
                    return error
            elif action == "back":
                url = page.url
                self.gate.wait(f"Вернуться на предыдущую страницу вкладки {origin(url)}?")
                if self._page() != page or page.url != url:
                    return "Вкладка изменилась. Снова прочитай страницу."
                self._progress("Возвращаюсь на предыдущую страницу")
                page.go_back(wait_until="domcontentloaded")
            else:
                self._progress("Прокручиваю страницу")
                # Ждём отрисовку новой области вместо фиксированной паузы.
                page.evaluate("""d => new Promise(resolve => {
                    window.scrollBy({top: d * innerHeight * 0.8, behavior: 'instant'});
                    if (document.hidden) return resolve();
                    const fallback = setTimeout(resolve, 400);
                    requestAnimationFrame(() => requestAnimationFrame(() => {
                        clearTimeout(fallback);
                        resolve();
                    }));
                })""", 1 if action == "scroll_down" else -1)
                self.gate.check()
                return self._read(self._page())
        else:
            return "Неизвестное действие браузера."
        # Даём отрисоваться меню, результатам поиска или новой вкладке.
        self.context.pages[-1].wait_for_timeout(400)
        self.gate.check()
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
                    self._start()
                    return self._read(self._page())
                except _Takeover:
                    continue
        except BrowserStopped:
            raise
        except BrowserUnavailable:
            raise
        except Exception:
            # Исключения Playwright могут содержать URL, содержимое и аргументы форм.
            self._clear_targets()
            return "Браузер не подтвердил действие. Проверь страницу через read, не повторяй отправку."


class BrowserWorker:
    """Сеанс Playwright живёт в одном Python-потоке между вызовами из Qt."""

    def __init__(self, gate):
        from concurrent.futures import ThreadPoolExecutor

        self.gate = gate
        self._session = BrowserSession(gate)
        # Между слотами QThread может теряться состояние asyncio и greenlet.
        # В этом потоке выполняются все операции вплоть до освобождения дескрипторов.
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="jarvis-chrome")
        self._used = False

    def open_manual(self):
        self._pool.submit(self._session.open_manual).result()

    def run(self, args):
        self._used = True
        return self._pool.submit(self._session.run, args).result()

    def finish_turn(self):
        if self._used:
            self._pool.submit(self._session.finish_turn).result()
            self._used = False

    def close(self):
        try:
            self._pool.submit(self._session.close).result()
        finally:
            self._pool.shutdown(wait=True)
