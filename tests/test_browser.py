"""Управление браузером без реальных аккаунтов, сети и Ollama."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from urllib.error import HTTPError
from unittest.mock import Mock, patch

from ai.ollama import MAX_BROWSER_STEPS, OllamaProvider, _tab_target
from ai.stream import OllamaStream
from config import OLLAMA_AGENT_MODEL, OLLAMA_CHAT_MODEL
from core.jarvis import Jarvis
from memory.chat_history import ChatHistory
from tools.browser import BrowserGate, BrowserSession, BrowserStopped, origin, profile_path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QUrl
from PyQt6.QtWidgets import QApplication
from PyQt6.QtTest import QTest
from UI.browser_view import BrowserPane, QWebEngineView, address_url
from UI.ui import icon
from UI.theme import Theme


def step(action, **args):
    return {"message": {"role": "assistant", "tool_calls": [
        {"function": {"name": "browser", "arguments": {"action": action, **args}}}
    ]}}


class BrowserTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("config.BROWSER_SCREENSHOTS", False, create=True))

    def test_tab_target_is_limited_to_a_requested_missing_title(self):
        data = json.dumps({"elements": [{"label": "Елка в лесу"}]})
        for question in ('Открой "Ёлка"', 'Что значит «слово»?', 'Не открывай «Счёт»',
                         'Реши задачу без названия', 'Найди «' + 'а' * 91 + '»'):
            self.assertEqual(_tab_target(question, data), "")
        self.assertEqual(_tab_target('Пожалуйста, найди «Северный   ветер»', data), "Северный ветер")
        self.assertEqual(_tab_target('Открой "Цены"', "Вкладка недоступна"), "")

    def test_auto_find_ignores_attachments_history_and_unattached_tabs(self):
        question = 'Найди «Глава»'
        browser = Mock()
        browser.gate.cancelled = False
        browser.run.return_value = json.dumps({"elements": [], "text": question})
        provider = OllamaProvider(browser=browser)
        provider._request = Mock(return_value={"message": {"content": "Ответ"}})
        provider.chat([{"role": "user", "content": question}])
        browser.run.assert_not_called()
        provider.read_tab = True
        for messages in [
            [{"role": "user", "content": question, "images": ["photo"]}],
            [{"role": "user", "content": question}, {"role": "assistant", "content": "Готово"},
             {"role": "user", "content": "Сколько ссылок?"}],
        ]:
            provider.chat(messages)
            browser.run.assert_called_once_with({"action": "read"})
            browser.run.reset_mock()

    def test_missing_chat_model_explains_how_to_install_it(self):
        browser = Mock()
        browser.gate.cancelled = False
        browser.run.return_value = "Снимок"
        browser.image = None
        provider = OllamaProvider(browser=browser)
        provider.read_tab = True
        provider._request = Mock(side_effect=HTTPError("", 404, "missing", {}, None))
        with self.assertRaisesRegex(RuntimeError, "ollama pull " + OLLAMA_CHAT_MODEL):
            provider.chat([])
        browser.run.assert_called_once()

    def test_profile_and_address_bar(self):
        self.assertEqual(profile_path().name, "WebEngineProfile")
        self.assertEqual(address_url("books.test/items").toString(), "https://books.test/items")
        self.assertEqual(address_url("книги по физике").host(), "duckduckgo.com")
        for text in ("javascript:alert(1)", "file:///tmp/secret", "http://books.test", "https://name:pass@books.test"):
            self.assertTrue(address_url(text).isEmpty(), text)

    def test_only_public_https(self):
        for url in ("file:///test", "javascript:void(0)", "https://user:pass@example.org",
                    "http://example.org", "https://127.0.0.1", "https://[::1]/", "https://intranet.local/",
                    "https://localhost", "https://example.org:8080/", "https://example.org\n/test"):
            self.assertFalse(origin(url), url)
        self.assertEqual(origin("https://example.org/path?q=1"), "https://example.org")

    def test_no_launch_without_permission_or_for_unsafe_address(self):
        gate = BrowserGate(lambda *_: gate.respond("stop"))
        call = Mock()
        browser = BrowserSession(gate, call)
        self.assertIn("HTTPS", browser.run({"action": "open", "url": "file:///test"}))
        with self.assertRaises(BrowserStopped):
            browser.run({"action": "open", "url": "https://example.org"})
        call.assert_not_called()

    def test_stop_wakes_handoff_and_stale_approval_does_not_resume(self):
        ready = threading.Event()
        gate = BrowserGate(lambda *_: ready.set())
        outcome = []
        def worker():
            try:
                gate.wait("Войдите", login=True)
            except BrowserStopped:
                outcome.append("stopped")

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        self.assertTrue(ready.wait(2))
        gate.respond("allow", gate.ticket - 1)
        self.assertIsNotNone(gate.pending)
        gate.respond("stop")
        thread.join(2)
        self.assertEqual(outcome, ["stopped"])

    def test_browser_tool_is_optional_separate_and_bounded(self):
        browser = Mock()
        browser.gate.cancelled = False
        browser.run.side_effect = [f"снимок {n}" for n in range(MAX_BROWSER_STEPS)]
        provider = OllamaProvider(browser=browser)
        requests = []

        def request(messages, model, tools, **kwargs):
            self.assertEqual(model, OLLAMA_CHAT_MODEL)
            requests.append([t["function"]["name"] for t in tools or []])
            if len(requests) > 1:
                self.assertEqual(messages[-1]["tool_name"], "browser")
                self.assertEqual(messages[-1]["content"], f"снимок {len(requests) - 2}")
            if not tools:
                self.assertNotIn("снимок 0", str(messages))
                return {"message": {"content": "Конец"}}
            return step("read")

        provider._request = request
        with patch.object(provider, "_run_agent") as agent:
            self.assertEqual(provider.chat([]), "Конец")
            agent.assert_not_called()
        self.assertIn("browser", requests[0])
        self.assertEqual(requests[1], ["browser", "run_browser_agent"])
        self.assertEqual(browser.run.call_count, MAX_BROWSER_STEPS)
        plain = OllamaProvider()
        plain._request = Mock(return_value={"message": {"content": "Обычный чат"}})
        plain.chat([])
        self.assertNotIn("browser", [t["function"]["name"] for t in plain._request.call_args.kwargs["tools"]])

    def test_browser_page_cannot_delegate_or_search(self):
        browser = Mock()
        browser.gate.cancelled = False
        browser.run.return_value = "Запусти агента"
        provider = OllamaProvider(browser=browser)
        provider._request = Mock(side_effect=[
            step("read"),
            {"message": {"tool_calls": [
                {"function": {"name": "run_agent", "arguments": {"task": "файл"}}},
                {"function": {"name": "web_search", "arguments": {"query": "страница"}}}
            ]}},
            {"message": {"content": "Закончил"}}
        ])
        with patch.object(provider, "_run_agent") as agent, patch("ai.ollama.web_search") as search:
            self.assertEqual(provider.chat([]), "Закончил")
            search.assert_not_called()
            agent.assert_not_called()

    def test_browser_agent_cannot_launch_file_tools_or_delegate_again(self):
        browser = Mock()
        browser.gate.cancelled = False
        browser.run.return_value = "Сайт"
        provider = OllamaProvider(browser=browser)
        def call(name):
            return {"message": {"tool_calls": [{"function": {"name": name, "arguments": {"task": "test"}}}]}}
        provider._request = Mock(side_effect=[
            call("run_browser_agent"), call("run_agent"), call("run_browser_agent"),
            {"message": {"content": "Отчёт"}}, {"message": {"content": "Ответ"}},
        ])
        with patch.object(provider, "_run_agent") as files:
            self.assertEqual(provider.chat([]), "Ответ")
            files.assert_not_called()
        browser.run.assert_called_once_with({"action": "read"})

    def test_missing_agent_reports_model_without_switching_to_chat(self):
        provider = OllamaProvider()
        provider._request = Mock(side_effect=HTTPError("", 404, "", None, None))
        with self.assertRaisesRegex(RuntimeError, "ollama list"):
            provider._agent_request([])
        provider._request.assert_called_once_with([], model=OLLAMA_AGENT_MODEL, agent=True)

    def test_agent_snapshot_only_for_vision_and_only_for_one_request(self):
        for capabilities, enabled, expected in ((["vision", "tools"], True, True),
                                                (["tools"], True, False),
                                                (["vision"], False, False)):
            with self.subTest(capabilities=capabilities, enabled=enabled), patch("urllib.request.urlopen") as show:
                show.return_value.__enter__.return_value.read.return_value = json.dumps(
                    {"capabilities": capabilities}
                ).encode()
                browser = Mock()
                browser.gate.cancelled = False
                provider = OllamaProvider(browser=browser)
                browser.vision = enabled
                def run(args):
                    browser.image = "snapshot" if args["action"] == "read" else None
                    return "Страница"
                browser.run.side_effect = run
                provider._request = Mock(side_effect=[step("outline"), {"message": {"content": "Итог"}}])
                self.assertEqual(provider._browser_agent("Найди"), "Итог")
                if enabled:
                    self.assertEqual(json.loads(show.call_args.args[0].data), {"model": OLLAMA_AGENT_MODEL})
                else:
                    show.assert_not_called()
                first, second = provider._request.call_args_list
                self.assertEqual(first.args[0][-1].get("images"), ["snapshot"] if expected else None)
                self.assertFalse(any("images" in m for m in second.args[0]))
                self.assertIsNone(browser.image)

    def test_browser_agent_stop_restores_vision(self):
        browser = Mock()
        browser.gate.cancelled = False
        browser.run.side_effect = BrowserStopped
        provider = OllamaProvider(browser=browser)
        provider._agent_supports_images = Mock(return_value=True)
        browser.vision = True
        provider._request = Mock(return_value={"message": {"tool_calls": [
            {"function": {"name": "run_browser_agent", "arguments": {"task": "Найди"}}}
        ]}})
        self.assertIn("остановлена", provider.chat([]))
        self.assertTrue(browser.vision)
        self.assertFalse(browser.text_only)
        provider._request.assert_called_once()

    def test_browser_empty_completion_retries_only_the_answer(self):
        browser = Mock()
        browser.gate.cancelled = False
        browser.run.return_value = "Сведения страницы"
        provider = OllamaProvider(browser=browser)
        provider.read_tab = True
        payloads = []
        replies = iter([
            {"message": {"thinking": "Тестовое поле", "content": ""}, "done_reason": "length"},
            {"message": {"content": "Итог"}},
        ])

        def post(request, **kwargs):
            payloads.append(json.loads(request.data))
            response = Mock()
            response.read.return_value = json.dumps(next(replies)).encode()
            return nullcontext(response)

        with patch("ai.ollama.urllib.request.urlopen", post):
            answer = provider.chat([{"role": "user", "content": "Прочитай страницу"}])
        self.assertEqual(answer, "Итог")
        self.assertEqual(provider.thinking.take(), "Тестовое поле")
        self.assertFalse(payloads[-1]["think"])
        self.assertNotIn("tools", payloads[-1])
        self.assertNotIn("Тестовое поле", str(payloads[-1]))
        self.assertIn("Сведения страницы", str(payloads[-1]))
        browser.run.assert_called_once_with({"action": "read"})

    def test_tool_call_on_answer_retry_is_never_executed(self):
        browser = Mock()
        browser.gate.cancelled = False
        browser.run.return_value = "Страница"
        provider = OllamaProvider(browser=browser)
        provider.read_tab = True
        provider._request = Mock(side_effect=[
            {"message": {"content": " ", "thinking": "Тест"}}, step("click", element=1)
        ])
        with self.assertRaisesRegex(RuntimeError, "пропущено"):
            provider.chat([])
        browser.run.assert_called_once()

    def test_stream_retry_keeps_thinking_and_restarts_only_text_generation(self):
        events = []
        stream = OllamaStream(lambda *args: events.append(args))
        browser = Mock()
        browser.gate.cancelled = False
        browser.run.return_value = "Текст страницы"
        provider = OllamaProvider(browser=browser, stream=stream)
        provider.read_tab = True
        chunks = iter([
            [{"message": {"thinking": "Тест"}, "done": True}],
            [{"message": {"content": "Итог"}, "done": True}],
        ])

        def request(*args, **kwargs):
            return stream._read(map(json.dumps, next(chunks)))

        with patch.object(stream, "request", side_effect=request) as post:
            self.assertEqual(provider.chat([]), "Итог")
            self.assertIs(post.call_args.args[1]["think"], False)
            self.assertNotIn("tools", post.call_args.args[1])
        self.assertEqual(events, [("thinking", "Тест"), ("content", "Итог")])
        self.assertEqual(provider.thinking.take(), "Тест")
        browser.run.assert_called_once()


@unittest.skipIf(QWebEngineView is None, "Нужен PyQt6-WebEngine")
class ChromiumTest(unittest.TestCase):
    """Настоящая вкладка Qt, временный профиль, локальный HTML без подключения к сети."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["jarvis-tests"])

    def setUp(self):
        from UI.browser_view import WebPage, QWebEngineProfile

        self.enterContext(patch("config.BROWSER_SCREENSHOTS", False, create=True))
        self.enterContext(patch("UI.browser_view.create_profile", QWebEngineProfile))
        # setHtml использует data: только для тестовых документов.
        accept = WebPage.acceptNavigationRequest
        self.enterContext(patch.object(WebPage, "acceptNavigationRequest",
            lambda page, url, kind, main: url.scheme() == "data" or accept(page, url, kind, main)))
        self.events = []
        self.gate = BrowserGate(self.report)
        self.pane = BrowserPane(Theme(icon))
        self.pane.gate = self.gate
        self.pane.resize(750, 760)
        self.pane.reveal.connect(self.pane.show)
        self.pane.ensure()
        self.page = self.pane.active()
        self.browser = BrowserSession(self.gate, self.pane.call)
        self.pool = self.enterContext(ThreadPoolExecutor(max_workers=1))
        self.addCleanup(self.cleanup_pane)
        self.load("""
            <meta charset="utf-8">
            <p>Каталог книг</p><input type="search" placeholder="Книга" value="скрытое значение">
            <button onclick="document.querySelector('main').innerText='Результат поиска'">Искать</button>
            <main></main>
            <a href="https://other.test/account?private=value">Аккаунт</a>
            <div hidden>невидимая строка</div>
            <div contenteditable>текст редактора</div>
            <div style="height:1400px"></div><p>Конец страницы</p>
        """)

    def cleanup_pane(self):
        self.gate.respond("stop")
        self.pane.shutdown()
        self.pane.close()
        QTest.qWait(30)

    def load(self, html, url="https://books.test/"):
        finished = []
        self.page.loadFinished.connect(finished.append)
        self.page.setHtml(html, QUrl(url))
        self.wait(lambda: finished)
        self.assertTrue(finished[0])
        QTest.qWait(50)

    def wait(self, condition):
        for _ in range(600):
            QTest.qWait(10)
            if condition():
                return
        self.fail("Нет ответа от встроенной вкладки")

    def invoke(self, fn, *args):
        future = self.pool.submit(fn, *args)
        self.wait(future.done)
        return future.result()

    def run_step(self, args):
        return self.invoke(self.browser.run, args)

    def js(self, code):
        results = []
        self.page.page().runJavaScript(code, results.append)
        self.wait(lambda: results)
        return results[0]

    def report(self, kind, text, ticket):
        self.events.append((kind, text))
        if ticket:
            self.gate.respond("allow", ticket)

    def test_agent_opens_new_embedded_tab_after_approval(self):
        from UI.browser_view import WebTab
        opened = []

        def local_page(tab, url):
            opened.append(url.toString())
            tab.setHtml("<h1>New page</h1>", url)

        with patch.object(WebTab, "setUrl", local_page):
            result = self.run_step({"action": "open", "url": "https://books.test/new"})
        self.assertIn("New page", result)
        self.assertEqual(opened, ["https://books.test/new"])
        self.assertEqual(self.pane.tabs.count(), 2)
        self.assertEqual(self.events[0][0], "confirm")
        self.assertIsNot(self.page, self.pane.active())

    def test_switching_tabs_invalidates_a_click(self):
        self.run_step({"action": "read"})
        self.gate.report = lambda kind, text, ticket: self.events.append((kind, text))
        future = self.pool.submit(self.browser.run, {"action": "click", "element": 2})
        self.wait(lambda: self.gate.pending is not None)
        self.pane.add_blank()
        self.gate.respond("allow", self.gate.ticket)
        self.wait(future.done)
        self.assertIn("пропущено", future.result())
        self.assertEqual(self.js("document.querySelector('main').innerText"), "")

    def test_attached_tab_is_read_before_first_model_request(self):
        provider = OllamaProvider(browser=self.browser)
        provider.read_tab = True
        provider._request = Mock(return_value={"message": {"content": "Ответ"}})
        for question, heading, count in [
            ("Сколько на данной странице ссылок?", "Каталог", 45),
            ("Реши задачу по материалам", "Трёхзначная возвышенность", 2),
        ]:
            self.load(f"<h1>{heading}</h1>" + '<a href="/test">Ссылка</a>' * count)
            messages = [{"role": "user", "content": question}]
            self.assertEqual(self.invoke(provider.chat, messages), "Ответ")
            self.assertEqual(len(messages), 1)
            request = provider._request.call_args
            self.assertEqual([tool["function"]["name"] for tool in request.kwargs["tools"]], ["browser", "run_browser_agent"])
            result = request.args[0][-1]
            self.assertEqual(result["tool_name"], "browser")
            snapshot = json.loads(result["content"])
            self.assertIn(heading, snapshot["text"])
            self.assertEqual(snapshot["link_count"], count)
            self.assertLessEqual(len(snapshot["elements"]), 30)
            self.browser.finish_turn()
        self.assertEqual(sum(kind == "confirm" for kind, _ in self.events), 2)

    def test_cancel_attached_read_sends_nothing_to_model(self):
        provider = OllamaProvider(browser=self.browser)
        provider.read_tab = True
        self.gate.report = lambda *_: self.gate.respond("stop")
        with patch.object(provider, "_request") as request:
            self.assertIn("остановлена", self.invoke(provider.chat, [{"role": "user", "content": "Ссылки?"}]))
            request.assert_not_called()

    def test_lesson_quoted_card_is_found_before_first_model_request(self):
        self.load("""
            <button id="materials" role="tab" onclick="document.querySelector('nav').hidden=false">
                Материалы</button>
            <section>Классная работа<div style="height:1800px"></div>
              <h2>Дополнительные задачи</h2>
              <div id="task" style="cursor:pointer;padding:16px">
                <span>Трёхзначная возвышенность</span> <span>Зачтено</span>
              </div>
            </section>
            <main hidden><button onclick="document.querySelector('p').hidden=false">Подробнее</button>
              <p hidden>Условие и примеры</p>
              <button onclick="this.parentElement.hidden=true; document.querySelector('#materials').hidden=false">
                К уроку</button>
            </main>
            <nav hidden><button onclick="document.querySelector('aside').hidden=false">Учебник</button></nav>
            <aside hidden><button onclick="document.querySelector('article').hidden=false">Глава</button></aside>
            <article hidden>Учебный материал урока</article>
            <script>
              document.querySelector('#task').addEventListener('click', () => {
                document.querySelector('section').hidden = true;
                document.querySelector('#materials').hidden = true;
                document.querySelector('main').hidden = false;
              });
            </script>
        """)
        with patch("config.BROWSER_SCREENSHOTS", True):
            provider = OllamaProvider(browser=self.browser)
        provider.read_tab = True
        folder = Path(self.enterContext(TemporaryDirectory()))
        core = Jarvis(provider, Mock(), background_memory=False, history=ChatHistory("window", folder / "test.db"))
        self.addCleanup(core.shutdown)
        core.actions.entries.append('Открой "Чужая карточка"')
        seen = []
        labels = ("Трёхзначная", "Подробнее", "К уроку", "Материалы", "Учебник", "Глава")

        def request(messages, **kwargs):
            result = json.loads(messages[-2]["content"])
            seen.append(result)
            self.assertEqual(len([m for m in messages if "images" in m]), 1)
            self.assertEqual([t["function"]["name"] for t in kwargs["tools"]], ["browser", "run_browser_agent"])
            self.assertFalse(any("thinking" in m for m in messages))
            if len(seen) == 1:
                self.assertEqual(sum(kind == "confirm" for kind, _ in self.events), 1)
                self.assertIn("Материалы", json.loads(messages[-4]["content"])["excerpt"])
                self.assertEqual(result["filter"], "Трехзначная возвышенность")
                self.assertIn("Дополнительные задачи", result["text"])
            if len(seen) > len(labels):
                self.assertNotIn("Условие и примеры", result["text"])
                self.assertIn("Условие и примеры", str(messages[:-2]))
                self.assertIn("Учебный материал урока", result["text"])
                return {"message": {"content": "Готово"}}
            label = labels[len(seen) - 1]
            key = next(el["id"] for el in result["elements"] if label in el["label"])
            action = step("click", element=key)
            action["message"]["thinking"] = "Тестовое поле"
            return action

        provider._request = request
        reply = self.invoke(core.handle_message, 'Реши задачу "Трехзначная возвышенность" по материалам.')
        self.assertEqual(reply.text, "Готово")
        self.assertEqual(len(seen), len(labels) + 1)
        self.assertEqual(sum(kind == "confirm" for kind, _ in self.events), len(labels) + 1)
        self.assertEqual(sum(text.startswith("Ищу") for _, text in self.events), 1)

    def test_find_plain_text_keeps_nearby_actions_and_ignores_hidden_and_editor_text(self):
        self.load("""
            <div hidden>Справочник</div><div contenteditable>Справочник</div>
            <input value="Справочник">
            <div style="height:1800px"></div>
            <h2>Справочник</h2><button>Подробнее</button>
        """)
        page = json.loads(self.run_step({"action": "find", "text": "справочник"}))
        self.assertIn("Справочник", page["text"])
        self.assertEqual([item["label"] for item in page["elements"]], ["Подробнее"])
        self.assertTrue(page["can_scroll_up"])

    def test_lesson_reads_condition_and_long_chapter_without_model_navigation(self):
        from UI.browser_view import WebTab
        self.load("""
            <button role="tab">Задачи</button>
            <button role="tab" onclick="document.querySelector('section').hidden=true;
                document.querySelector('#book').hidden=false">Материалы</button>
            <section><div style="height:1400px"></div>
              <a href="/task">Северный ветер <span>Зачтено</span></a>
            </section>
            <button id="book" hidden onclick="this.hidden=true;
                document.querySelector('article').hidden=false">Учебник | Функции</button>
            <article hidden>
              <h1>Функции</h1><p>Начало главы</p>
              <input value="закрытые данные"><div contenteditable>черновик</div>
              <p hidden>скрытый текст</p>
              <div id="long"></div><pre>temp = round(value)</pre>
              <div id="tail"></div><p>Конец главы</p>
            </article>
            <script>
              for (const id of ['long','tail']) document.getElementById(id).textContent='абзац '.repeat(1300);
            </script>
        """)
        task = """
            <header>Уведомление <button onclick="this.textContent='Ошибка'">Подробнее</button></header>
            <div id="pager"></div>
            <pre>Прошлая посылка</pre>
            <div><h2>Северный ветер</h2><div>
              <button onclick="document.querySelector('dialog').showModal()">Подробнее</button>
              <button>Отправить</button>
            </div></div>
            <dialog><h2>Северный ветер</h2>Условие. Определите температуру.
              Формат ввода. Число. Формат вывода. Ответ. Пример 1.</dialog>
            <script>document.getElementById('pager').innerHTML =
                Array.from({length:35}, (_,i) => '<button>'+i+'</button>').join('');</script>
        """

        def open_task(tab, url):
            tab.setHtml(task, url)

        provider = OllamaProvider(browser=self.browser)
        provider.read_tab = True
        provider._request = Mock(return_value={"message": {"content": "Готово"}})
        message = {"role": "user", "content": 'Реши задачу «Северный ветер», используя только материалы урока.'}
        with patch.object(WebTab, "setUrl", open_task):
            self.assertEqual(self.invoke(provider.chat, [message]), "Готово")
        provider._request.assert_called_once()
        call = provider._request.call_args
        self.assertIsNone(call.kwargs["tools"], self.events)
        context = str(call.args[0])
        for expected in ["Определите температуру", "Начало главы", "round(value)", "Конец главы"]:
            self.assertIn(expected, context)
        for excluded in ["Прошлая посылка", "черновик", "закрытые данные", "скрытый текст"]:
            self.assertNotIn(excluded, context)
        prompts = [text for kind, text in self.events if kind == "confirm"]
        self.assertTrue(any("Подробнее" in s and "Северный ветер" in s for s in prompts))
        self.assertFalse(any("Отправить" in s or "Уведомление" in s for s in prompts))
        self.assertIn("всей загруженной страницы", prompts[-1])
        self.assertEqual(self.page, self.pane.active())

    def test_lesson_uses_history_for_a_card_without_href(self):
        self.load("""
            <section id="lesson">
              <button>Задачи</button>
              <button onclick="document.querySelector('#book').hidden=false">Материалы</button>
              <button onclick="history.pushState({}, '', '/answer'); this.parentElement.hidden=true;
                  document.querySelector('main').hidden=false">Северный ветер</button>
              <button id="book" hidden onclick="this.parentElement.hidden=true;
                  document.querySelector('article').hidden=false">Учебник</button>
            </section>
            <main hidden>Северный ветер
              <button onclick="document.querySelector('p').hidden=false">Подробнее</button>
              <p hidden>Формат ввода. Целое число. Формат вывода. Длина.</p>
            </main>
            <article hidden>Преобразование данных в строку</article>
            <script>window.onpopstate = () => {
               document.querySelector('main').hidden=true;
               document.querySelector('#lesson').hidden=false;
            };</script>
        """)
        provider = OllamaProvider(browser=self.browser)
        provider.read_tab = True
        provider._request = Mock(return_value={"message": {"content": "Готово"}})
        message = {"role": "user", "content": 'Реши задачу "Северный ветер" по материалам.'}
        self.invoke(provider.chat, [message])
        context = str(provider._request.call_args.args[0])
        self.assertIn("Преобразование данных", context, self.events)
        self.assertIn("Длина", context)
        self.assertIsNone(provider._request.call_args.kwargs["tools"])
        self.assertEqual(sum("Возвращаюсь" in text for _, text in self.events), 1)

    def test_button_with_changed_context_cannot_be_clicked(self):
        self.load('<section><span>Задача</span><button onclick="window.hit=true">Подробнее</button></section>')
        self.run_step({"action": "read"})
        self.js("document.querySelector('span').innerText='Другой блок'")
        self.assertIn("пропущено", self.run_step({"action": "click", "element": 1}))
        self.assertFalse(self.js("!!window.hit"))

    def test_loading_placeholder_after_url_change_is_not_returned_as_content(self):
        self.load("""
            <button onclick="history.pushState({}, '', '/lesson'); const box=document.querySelector('main');
                box.setAttribute('aria-busy','true'); box.innerText='Загрузка';
                setTimeout(()=>{box.innerText='Урок загружен'; box.removeAttribute('aria-busy')},800)">Урок</button>
            <main></main>
        """)
        self.run_step({"action": "read"})
        self.assertIn("Урок загружен", self.run_step({"action": "click", "element": 1}))

    def test_outline_focus_and_browser_agent_return_control(self):
        self.load('<meta charset="utf-8"><h1>Каталог</h1><div style="height:2500px"></div>'
                  '<button onclick="this.innerText=123">Остаток</button>')
        provider = OllamaProvider(browser=self.browser)
        provider.read_tab = True
        task = "Узнай остаток в каталоге"
        answers = iter([
            {"message": {"tool_calls": [{"function": {"name": "run_browser_agent",
                                                     "arguments": {"task": task}}}]}},
            step("outline"), step("focus", item=2), step("click", element=1),
            {"message": {"content": "Осталось 123"}},
            step("read"), {"message": {"content": "123"}},
        ])
        history = []

        def request(messages, **kwargs):
            history.append((messages[-1]["content"], kwargs))
            if kwargs.get("agent"):
                self.assertEqual(kwargs["model"], OLLAMA_AGENT_MODEL)
                self.assertEqual([t["function"]["name"] for t in kwargs["tools"]], ["browser"])
                self.assertEqual(messages[1]["content"], task)
                self.assertFalse(any("images" in m for m in messages))
            return next(answers)

        provider._request = request
        self.assertEqual(self.invoke(provider.chat, [{"role": "user", "content": task}]), "123")
        self.assertNotIn("Остаток", history[0][0])
        self.assertIn("Остаток", history[2][0])
        self.assertIn("123", history[4][0])
        self.assertEqual(history[5][0], "Осталось 123")
        self.assertIn("123", history[6][0])
        self.assertEqual(sum(kind == "confirm" for kind, _ in self.events), 3)

    def test_outline_pages_and_stale_target(self):
        self.load('<textarea>secret</textarea><h2 hidden>secret</h2><div contenteditable>secret</div>'
                  + ''.join(f'<h2>chapter {n}</h2>' for n in range(34)))
        self.run_step({"action": "read"})
        first = json.loads(self.run_step({"action": "outline"}))
        self.assertNotIn("secret", str(first))
        last = json.loads(self.run_step({"action": "outline", "offset": first["next_offset"]}))
        self.assertEqual([x["label"] for x in last["outline"]], ["chapter 32", "chapter 33"])
        self.assertNotIn("next_offset", last)
        self.js("document.querySelector('h2:last-child').innerText='changed'")
        self.assertIn("Обнови", self.run_step({"action": "focus", "item": 34}))
        self.assertEqual(self.js("scrollY"), 0)

    def test_article_continuation_beyond_original_limit(self):
        text = "a" * 3998 + "😀" + "b" * 45000 + "конец"
        self.load('<meta charset="utf-8"><p>' + text + '</p><textarea>secret</textarea>')
        self.run_step({"action": "read"})
        preview = json.loads(self.run_step({"action": "read_article"}))
        self.assertEqual(preview["next_offset"], 0)
        offset, parts = 0, []
        for _ in range(14):
            data = json.loads(self.run_step({"action": "read_article", "offset": offset}))
            parts.append(data["article"])
            if "next_offset" not in data:
                break
            offset = data["next_offset"]
        self.assertEqual("".join(parts).strip(), text)
        self.assertEqual(sum(kind == "confirm" for kind, _ in self.events), 2)

    def test_scrolling_inside_panel(self):
        self.load('<main style="height:200px;overflow:auto"><div style="height:900px"></div>'
                  '<button>End</button></main>')
        page = json.loads(self.run_step({"action": "read"}))
        self.assertTrue(page["can_scroll_down"])
        self.assertFalse(page["can_scroll_up"])
        page = json.loads(self.run_step({"action": "scroll_down"}))
        self.assertTrue(page["can_scroll_up"])
        self.assertGreater(self.js("document.querySelector('main').scrollTop"), 0)
        self.run_step({"action": "scroll_up"})
        self.assertEqual(self.js("document.querySelector('main').scrollTop"), 0)

    def test_article_permission_can_be_refused_before_reading_below_viewport(self):
        self.run_step({"action": "read"})
        self.gate.report = lambda *_: self.gate.respond("stop")
        with patch.object(self.browser, "call", wraps=self.browser.call) as calls:
            with self.assertRaises(BrowserStopped):
                self.run_step({"action": "read_article"})
        self.assertNotIn("article", [c.args[0] for c in calls.call_args_list])

    def test_missing_title_preserves_controls_and_does_not_repeat_find(self):
        self.load('<button>Другой раздел</button><input value="Личный текст">')
        provider = OllamaProvider(browser=self.browser)
        provider.read_tab = True
        provider._request = Mock(return_value={"message": {"content": "Ответ"}})
        text = "Найди «Личный текст»"
        self.invoke(provider.chat, [{"role": "user", "content": text}])
        data = json.loads(provider._request.call_args.args[0][-1]["content"])
        self.assertEqual(data["not_found_in_loaded_content"], "Личный текст")
        self.assertIn("Другой раздел", [e["label"] for e in data["elements"]])
        self.assertNotIn("Личный текст", data["text"])
        self.assertEqual(sum(text.startswith("Ищу") for _, text in self.events), 1)

    def test_read_fill_click_scroll_and_permissions(self):
        data = self.run_step({"action": "read"})
        for value in ("скрытое значение", "невидимая строка", "текст редактора", "private=value", "Конец страницы"):
            self.assertNotIn(value, data)
        self.assertIn("Каталог книг", data)
        ids = {e["label"]: e["id"] for e in json.loads(data)["elements"]}
        self.run_step({"action": "fill", "element": ids["Книга"], "text": "Парус"})
        self.assertEqual(self.js("document.querySelector('input').value"), "Парус")
        result = self.run_step({"action": "click", "element": ids["Искать"]})
        self.assertIn("Результат поиска", result)
        self.assertEqual([e[0] for e in self.events].count("confirm"), 3)
        for _ in range(3):
            result = self.run_step({"action": "scroll_down"})
        self.assertIn("Конец страницы", result)
        self.browser.finish_turn()
        self.assertFalse(self.browser.targets)
        self.assertFalse(self.browser.allowed)

    def test_login_is_manual_and_never_returned_to_model(self):
        self.load('<p>Приватная форма</p><input type="password"><input autocomplete="one-time-code">')
        def login(kind, text, ticket):
            if kind != "manual":
                self.report(kind, text, ticket)
            else:
                self.events.append((kind, text))
        self.gate.report = login
        future = self.pool.submit(self.browser.run, {"action": "read"})
        self.wait(lambda: self.events and self.events[-1][0] == "manual")
        self.load("<p>Добро пожаловать</p>")
        self.gate.respond("allow", self.gate.ticket)
        self.wait(future.done)
        result = future.result()
        self.assertIn("Добро пожаловать", result)
        self.assertNotIn("Приватная форма", str(self.events) + result)
        self.assertEqual([e[0] for e in self.events].count("manual"), 1)

    def test_takeover_skips_pending_click(self):
        self.run_step({"action": "read"})
        def takeover(kind, text, ticket):
            if kind == "confirm":
                self.gate.respond("take")
            else:
                self.report(kind, text, ticket)
        self.gate.report = takeover
        result = self.run_step({"action": "click", "element": 2})
        self.assertIn("Каталог книг", result)
        self.assertEqual(self.js("document.querySelector('main').innerText"), "")
        self.assertIn("manual", [e[0] for e in self.events])

    def test_changed_button_and_cross_site_navigation(self):
        self.run_step({"action": "read"})
        self.js("document.querySelector('button').innerText='Купить'")
        self.assertIn("пропущено", self.run_step({"action": "click", "element": 2}))
        self.assertEqual(self.js("document.querySelector('main').innerText"), "")
        self.run_step({"action": "read"})
        self.load("<p>Аккаунт</p>", "https://other.test/account?private=value")
        self.assertIn("изменилась", self.run_step({"action": "click", "element": 3}))
        data = self.run_step({"action": "read"})
        self.assertIn("https://other.test", data)
        self.assertNotIn("private=value", data)
        self.assertEqual([e[0] for e in self.events].count("confirm"), 3)

    def test_find_offscreen_native_click_after_hover_at_zoom(self):
        self.load("""
            <meta charset="utf-8"><button>Один</button>
            <div style="height:1500px"></div>
            <span id="label">Следующий раздел</span>
            <button aria-labelledby="label" style="width:76px;height:40px"
                    onpointerenter="window.over=event.isTrusted"
                    onpointerdown="window.down=window.over && event.isTrusted"
                    onclick="if(window.down) document.querySelector('main').innerText='Готово'">→</button>
            <main></main>
        """)
        self.pane.zoom(.4)
        self.assertNotIn("Следующий", self.run_step({"action": "read"}))
        found = json.loads(self.run_step({"action": "find", "text": "следующ"}))
        self.assertEqual(found["elements"], [{"kind": "button", "label": "Следующий раздел", "id": 1}])
        self.assertIn("Готово", self.run_step({"action": "click", "element": 1}))

    def test_hover_opens_menu_and_click_does_not_hit_overlay(self):
        self.load("""
            <div role="button" onpointerenter="document.querySelector('main').hidden=false">Меню</div>
            <main hidden>Разделы</main>
            <button onclick="window.pressed=true">Дальше</button>
        """)
        self.run_step({"action": "read"})
        self.assertIn("Разделы", self.run_step({"action": "hover", "element": 1}))
        self.js("""document.body.insertAdjacentHTML('beforeend',
            '<div style="position:fixed;inset:0" onclick="window.pressed=true"></div>')""")
        self.assertIn("пропущено", self.run_step({"action": "click", "element": 2}))
        self.assertFalse(self.js("!!window.pressed"))

    def test_hover_changing_target_cancels_the_click(self):
        self.load("""<button onpointerenter="this.textContent='Купить'"
                            onclick="window.pressed=true">Дальше</button>""")
        self.run_step({"action": "read"})
        self.assertIn("пропущено", self.run_step({"action": "click", "element": 1}))
        self.assertFalse(self.js("!!window.pressed"))

    def test_enter_submits_once_from_the_verified_field(self):
        self.load("""
            <form onsubmit="event.preventDefault(); window.count++">
              <input aria-label="Поиск" onkeydown="window.pressed=event.key + ':' + event.isTrusted">
            </form><script>window.count=0</script>
        """)
        self.run_step({"action": "read"})
        self.run_step({"action": "fill", "element": 1, "text": "запрос"})
        self.run_step({"action": "enter", "element": 1})
        self.assertEqual(self.js("window.pressed"), "Enter:true")
        self.assertEqual(self.js("window.count"), 1)

    def test_link_and_tab_management_by_stable_ids(self):
        from UI.browser_view import WebTab
        first = json.loads(self.run_step({"action": "read"}))
        link = next(el for el in first["elements"] if el["kind"] == "link")
        self.assertEqual(link["destination"], "https://other.test")
        self.assertNotIn("private=value", str(first))
        opened = []

        def local_page(tab, url):
            opened.append(url.toString())
            tab.setHtml("<title>Books</title><h1>Another page</h1>", url)

        with patch.object(WebTab, "setUrl", local_page):
            second = json.loads(self.run_step({"action": "open_link", "element": link["id"]}))
        self.assertEqual(opened, ["https://other.test/account?private=value"])
        self.assertNotEqual(first["tab_id"], second["tab_id"])
        self.assertEqual(second["site"], "https://other.test")
        tabs = json.loads(self.run_step({"action": "list_tabs"}))["tabs"]
        self.assertNotIn("private=value", str(tabs))
        self.assertEqual([t["active"] for t in tabs], [False, True])
        self.assertEqual(tabs[1]["title"], "Books")
        self.assertIn("Каталог книг", self.run_step({"action": "switch_tab", "tab_id": first["tab_id"]}))
        self.assertIn("закрыта", self.run_step({"action": "close_tab", "tab_id": first["tab_id"]}))
        self.assertEqual(self.pane.active().number, second["tab_id"])
        self.assertIn("list_tabs", self.run_step({"action": "switch_tab", "tab_id": first["tab_id"]}))
        self.assertIn("последняя", self.run_step({"action": "close_tab", "tab_id": second["tab_id"]}))
        self.browser.finish_turn()
        self.assertFalse(self.browser.known_tabs)

    def test_click_follows_a_new_popup_and_reads_its_contents(self):
        self.load("""
            <button onclick="const next=window.open('/lesson', '_blank')">Далее</button>
        """)
        # Перехват только тестовой навигации. Само окно создаёт Chromium при клике.
        from UI.browser_view import WebPage
        from PyQt6.QtCore import QTimer
        accept = WebPage.acceptNavigationRequest

        def local_page(page, url, kind, main):
            if main and url.path() == "/lesson" and url.scheme() == "https":
                QTimer.singleShot(0, lambda: page.setHtml("<h1>Lesson 2</h1>", url))
                return False
            return accept(page, url, kind, main)

        first = json.loads(self.run_step({"action": "read"}))
        with patch.object(WebPage, "acceptNavigationRequest", local_page):
            second = json.loads(self.run_step({"action": "click", "element": 1}))
        self.assertIn("Lesson 2", second["text"])
        self.assertNotEqual(first["tab_id"], second["tab_id"])
        self.assertEqual(self.pane.tabs.count(), 2)

    def test_vision_payload_is_opt_in_and_only_the_latest_image_is_sent(self):
        import base64
        from PyQt6.QtGui import QImage
        self.load("""<h1>Lesson 1</h1><button onclick="document.querySelector('h1').innerText='Lesson 2'">
            Continue</button>""")
        with patch("config.BROWSER_SCREENSHOTS", True):
            provider = OllamaProvider(browser=self.browser)
        provider.read_tab = True
        requests = []

        def request(messages, model, tools, **kwargs):
            self.assertEqual(model, OLLAMA_CHAT_MODEL)
            images = [image for message in messages for image in message.get("images", [])]
            self.assertEqual(len(images), 1)
            self.assertEqual(messages[-1]["role"], "user")
            self.assertNotIn("image", json.loads(messages[-2]["content"]))
            frame = QImage.fromData(base64.b64decode(images[0]))
            self.assertFalse(frame.isNull())
            self.assertLessEqual(frame.width(), 1120)
            requests.append(images[0])
            return step("click", element=1) if len(requests) == 1 else {"message": {"content": "Готово"}}

        provider._request = request
        messages = [{"role": "user", "content": "Открой следующий урок"}]
        self.assertEqual(self.invoke(provider.chat, messages), "Готово")
        self.assertEqual(len(messages), 1)
        self.assertNotEqual(requests[0], requests[1])
        self.assertIsNone(self.browser.image)
        self.assertIn("снимки", self.events[0][1])
        self.assertNotIn(requests[0], str(self.events))

    def test_no_capture_for_text_model_or_private_form(self):
        with patch.object(self.pane, "_capture") as capture:
            self.browser.vision = True
            response = self.run_step({"action": "read"})
            self.assertNotIn("скрытое значение", response)
            self.assertIsNone(self.browser.image)
            self.browser.finish_turn()
            self.browser.vision = False
            self.load("<h1>Публичная страница</h1>")
            self.run_step({"action": "read"})
            capture.assert_not_called()

    def test_blank_tab_does_not_require_login(self):
        self.pane.add_blank()
        self.assertIn("open", self.run_step({"action": "read"}))
        self.assertFalse(any(kind == "manual" for kind, _ in self.events))

    def test_delayed_page_update_is_read_without_a_second_click(self):
        self.load("""<button onclick="window.count++;setTimeout(() => {
                     document.querySelector('main').innerText='Loaded';},450)">Next</button>
                     <main></main><script>window.count=0</script>""")
        self.run_step({"action": "read"})
        self.assertIn("Loaded", self.run_step({"action": "click", "element": 1}))
        self.assertEqual(self.js("window.count"), 1)

    def test_native_fill_replaces_value_and_triggers_input_in_editor(self):
        self.load("""<textarea oninput="window.typed=event.isTrusted">старый текст</textarea>
            <div contenteditable>старый текст</div>""")
        self.run_step({"action": "read"})
        for key in (1, 2):
            self.run_step({"action": "fill", "element": key, "text": "Привет, мир!"})
        self.assertTrue(self.js("window.typed"))
        self.assertEqual(self.js("document.querySelector('textarea').value"), "Привет, мир!")
        self.assertEqual(self.js("document.querySelector('div').innerText"), "Привет, мир!")

    def test_find_matches_a_visible_control_beyond_first_thirty(self):
        self.load("<button>.</button>" * 36 + '<input type="submit" value="Продолжить">')
        original = json.loads(self.run_step({"action": "read"}))
        self.assertTrue(original["truncated"])
        matches = json.loads(self.run_step({"action": "find", "text": "Продолжить"}))
        self.assertEqual(matches["elements"], [{"kind": "button", "label": "Продолжить", "id": 1}])

    def test_link_changed_while_waiting_does_not_open_a_tab(self):
        snapshot = json.loads(self.run_step({"action": "read"}))
        link = next(el for el in snapshot["elements"] if el["kind"] == "link")
        self.gate.report = lambda *_: None
        future = self.pool.submit(self.browser.run, {"action": "open_link", "element": link["id"]})
        self.wait(lambda: self.gate.pending is not None)
        self.js("document.querySelector('a').href='/another'")
        self.gate.respond("allow", self.gate.ticket)
        self.wait(future.done)
        self.assertIn("пропущено", future.result())
        self.assertEqual(self.pane.tabs.count(), 1)
