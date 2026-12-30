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


def article_excerpt(text, limit=5600):
    """В длинном учебнике сохраняем примеры из разных частей, включая конец."""
    lines = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
    full = "\n".join(lines)
    if len(full) <= limit:
        return full
    examples = []
    seen = set()
    for line in lines:
        # Учитываем и строчки кода без вызовов функций. Длинные абзацы
        # вокруг примеров остаются в выборке начала и конца главы.
        markers = set(re.findall(r"\b[a-zA-Z_][\w.]*\s*\(|//|%|\*\*|\bf['\"]", line))
        if markers - seen:
            examples.append(line[:240])
            seen.update(markers)
    middle = "\n".join(examples)
    if len(middle) > limit // 2:
        middle = middle[:limit // 4] + "\n[…]\n" + middle[-limit // 4:]
    size = (limit - len(middle) - 12) // 2
    return full[:size] + "\n[…]\n" + middle + "\n[…]\n" + full[-size:]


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
        self.extended = set()
        self.outline_page = None
        self.known_tabs = set()
        self.vision = False
        self.text_only = False
        self.image = None
        self.targets = {}
        self.source = None

    def open_manual(self):
        self.call("show")

    def invalidate_targets(self):
        self.outline_page = None
        self.source = None
        self.targets.clear()

    def finish_turn(self):
        self.invalidate_targets()
        self.allowed.clear()
        self.extended.clear()
        self.known_tabs.clear()
        self.image = None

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

    def _permission(self, site):
        data = ("текст, элементы и снимки видимой области вкладки"
                if self.vision else "текст и элементы страницы")
        return f"Передавать чату и браузерному агенту {data} на {site} до конца ответа?"

    def _grant(self, page):
        self.gate.check()
        site = origin(page[2])
        if not site:
            raise _Takeover
        if site not in self.allowed:
            self.gate.wait(self._permission(site))
            if self._page() != page:
                raise _Takeover
            self.allowed.add(site)
        return site

    def _read(self, page, query="", *, missed=""):
        self.invalidate_targets()
        if page[2] in ("", "about:blank"):
            self.known_tabs.add(page[0])
            return json.dumps({"tab_id": page[0], "text": "Пустая вкладка. Вызови open или list_tabs."},
                              ensure_ascii=False)
        site = self._grant(page)
        self._progress(f"Читаю страницу · {site}")
        deadline = time.monotonic() + 3
        while True:
            data = self.call("read", page, query, self.vision and not self.text_only, time.monotonic() >= deadline)
            if not data or not data.get("waiting"):
                break
            if time.monotonic() >= deadline:
                raise BrowserUnavailable("Страница ещё загружается. Попробуйте снова после загрузки.")
            time.sleep(0.15)
            self.gate.check()
            current = self._page()
            if current != page:
                if current[0] != page[0] or origin(current[2]) != site or query:
                    raise _Takeover
                page = current
        self.gate.check()
        if not data or data.get("login") or self._page() != page:
            raise _Takeover
        self.source = page
        self.known_tabs.add(page[0])
        image = data.pop("image", None)
        for item in data["elements"]:
            item.pop("pos", None)
            self.targets[str(item["id"])] = {k: v for k, v in item.items() if k != "id"}
            # Для перехода используем настоящий адрес, не раскрывая параметры модели.
            site_link = origin(item.pop("href", None))
            if site_link and site_link != site:
                item["destination"] = site_link
            if not item["new_tab"]:
                del item["new_tab"]
        if query:
            data["filter"] = query
        if missed:
            data["not_found_in_loaded_content"] = missed
        result = json.dumps({"tab_id": page[0], "site": site, **data}, ensure_ascii=False)
        if self.vision:
            self.image = image
        return result

    def _extended_read(self, page, site, action, offset):
        if page != self.source:
            return "Вкладка изменилась. Сначала вызови read."
        if offset is not None and (type(offset) is not int or not 0 <= offset <= 2**31-1):
            return "Укажи целое неотрицательное смещение offset из next_offset."
        outline = action == "outline"
        permission = (page, action)
        if permission not in self.extended:
            what = "заголовки и подписи элементов" if outline else "текст"
            self.gate.wait(f"Разрешить читать {what} всей загруженной страницы на {site}, "
                           "включая части за пределами экрана, до конца ответа?")
            if self._page() != page:
                raise _Takeover
            self.extended.add(permission)
        if outline:
            self._progress(f"Смотрю структуру страницы · {site}")
            data = self.call("outline", page, offset or 0)
        else:
            self._progress(f"Читаю текст статьи · {site}")
            data = self.call("article", page) if offset is None else self.call("article", page, offset)
        self.gate.check()
        if not data or data.get("login") or self._page() != page:
            raise _Takeover
        self.targets.clear()
        result = {"tab_id": page[0], "site": site}
        if outline:
            self.outline_page = page
            result.update(data)
        elif offset is None:
            text = article_excerpt(data["text"])
            result.update(article=text, truncated=data["truncated"] or "[…]" in text)
            if result["truncated"]:
                result["next_offset"] = 0  # Начало полного текста после обзора.
        else:
            text = data["text"]
            result.update(article=text, offset=offset, truncated=data["truncated"])
            if data["truncated"]:
                result["next_offset"] = offset + len(text.encode("utf-16-le")) // 2
        return json.dumps(result, ensure_ascii=False)

    def _tabs(self, action, args):
        if action == "list_tabs":
            self.gate.wait("Показать модели названия и сайты открытых вкладок JARVIS?")
            self._progress("Смотрю список вкладок")
            tabs = []
            for page, title, active in self.call("list_tabs"):
                site = origin(page[2])
                self.known_tabs.add(page[0])
                tabs.append({"tab_id": page[0], "site": site, "active": active,
                             "title": title[:90] if site and "://" not in title else ""})
            return json.dumps({"tabs": tabs}, ensure_ascii=False)
        tab_id = args.get("tab_id")
        if isinstance(tab_id, str) and re.fullmatch(r"[0-9]{1,9}", tab_id):
            tab_id = int(tab_id)
        if type(tab_id) is not int or tab_id not in self.known_tabs:
            return "Укажи известный tab_id. Для списка вкладок вызови list_tabs."
        if action == "close_tab":
            tabs = self.call("list_tabs")
            if len(tabs) <= 1:
                return "Это последняя вкладка. Оставляю её открытой."
            for page, title, _ in tabs:
                if page[0] == tab_id:
                    self.gate.wait(f"Закрыть вкладку №{tab_id} {origin(page[2])}?\n{title[:90]}\n"
                                   "Несохранённые данные могут быть потеряны.")
                    self._progress(f"Закрываю вкладку №{tab_id}")
                    if self.call("close_tab", page):
                        self.known_tabs.discard(tab_id)
                        self.invalidate_targets()
                        return f"Вкладка №{tab_id} закрыта. Вызови read для активной вкладки."
                    break
        else:
            self._progress(f"Переключаюсь на вкладку №{tab_id}")
            if self.call("switch_tab", tab_id):
                self.invalidate_targets()
                page = self._page()
                if page[0] == tab_id:
                    return self._read(page)
        return "Вкладка закрыта или изменилась. Вызови list_tabs."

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
        elif action == "hover":
            detail = f"Навести указатель на «{name}»?"
        else:
            if action == "open_link" and info["kind"] != "link":
                return "Для open_link нужна ссылка (link). Для кнопки используй click."
            if info.get("href") and not origin(info["href"]):
                return "Этот переход недоступен. Предложи ручное управление."
            detail = (f"Открыть «{name}» в новой вкладке?" if action == "open_link"
                      else f"Нажать «{name}»?")
            if info.get("context"):
                detail += "\n" + info["context"]
            if info.get("href"):
                detail += "\n" + info["href"]
        self.gate.wait(f"{origin(page[2])}\n{detail}")
        activity = {"fill": "Заполняю поле", "enter": "Нажимаю Enter", "click": "Нажимаю элемент",
                    "hover": "Навожу указатель", "open_link": "Открываю ссылку в новой вкладке"}[action]
        self._progress(f"{activity} №{key} · {origin(page[2])}")
        skipped = "Элемент изменился или перекрыт. Действие пропущено. Вызови read."
        if action == "click":
            if not self.call("act", page, "hover", key, info, None):
                return skipped
            # Наведение может раскрыть меню или заменить кнопку. Сверяем цель заново.
            time.sleep(0.1)
            self.gate.check()
        if not self.call("act", page, action, key, info, text if action == "fill" else None):
            return skipped
        return None

    def _step(self, args):
        action = args.get("action")
        if action == "open":
            url = args.get("url")
            site = origin(url)
            if not site:
                return "Нужен полный HTTPS-адрес общедоступного сайта без данных входа."
            self.gate.wait(f"Открыть адрес? {self._permission(site)}\n{url}")
            self._progress(f"Открываю {site}")
            self.call("open", url)
            self.allowed.add(site)
        elif action in ("list_tabs", "switch_tab", "close_tab"):
            self.call("show")
            return self._tabs(action, args)
        elif action in ("read", "read_article", "outline", "focus", "find", "click", "hover", "open_link", "fill", "enter",
                        "scroll_down", "scroll_up", "back", "handoff"):
            if action == "handoff":
                raise _Takeover
            self.call("show")
            page = self._page()
            if action == "read":
                return self._read(page)
            site = self._grant(page)
            if action in ("read_article", "outline"):
                return self._extended_read(page, site, action, args.get("offset"))
            if action == "focus":
                item = args.get("item")
                if page != self.outline_page or type(item) is not int or item < 1:
                    return "Укажи item из outline текущей страницы."
                self._progress(f"Перехожу к пункту {item} · {site}")
                if not self.call("focus", page, item):
                    return "Пункт изменился. Обнови outline."
                time.sleep(0.2)
                return self._read(page)
            if action == "find":
                query = args.get("text")
                if not isinstance(query, str) or not query.strip() or len(query) > 90:
                    return "Укажи в text часть подписи или текста страницы длиной до 90 символов."
                query = query.strip()
                self._progress(f"Ищу на странице · {site}")
                found = self.call("find", page, query)
                if not found:
                    # Оставляем доступными вкладки, фильтры и переходы даже при промахе.
                    return self._read(page, missed=query)
                time.sleep(0.2)
                # У заголовка нет номера. Оставляем кнопки рядом с ним.
                return self._read(page, query if found == "control" else "")
            if action in ("click", "hover", "open_link", "fill", "enter"):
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
        # После клика ждём перехода, новой вкладки или обновления содержимого
        # без смены URL. Не отправляем форму повторно, даже если страница молчит.
        if action in ("click", "enter"):
            deadline = time.monotonic() + 1.4
            while time.monotonic() < deadline:
                time.sleep(0.1)
                if self._page() != page:
                    # У SPA новый URL может появиться раньше первого кадра новой страницы.
                    time.sleep(0.35)
                    break
                if self.call("settled", page):
                    break
        else:
            time.sleep(0.25)
        return self._read(self._page())

    def run(self, args):
        self.image = None
        try:
            try:
                self.gate.check()
                return self._step(args if isinstance(args, dict) else {})
            except _Takeover:
                self.invalidate_targets()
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
            self.invalidate_targets()
            return "Браузер не подтвердил действие. Проверь страницу через read, не повторяй отправку."
