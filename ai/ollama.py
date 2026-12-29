import json
import re
import urllib.request
from collections.abc import Callable
from datetime import datetime

from config import (
    OLLAMA_URL,
    OLLAMA_CHAT_MODEL,
    OLLAMA_AGENT_MODEL,
    CHAT_TEMPERATURE,
    AGENT_TEMPERATURE,
    CHAT_NUM_CTX,
    AGENT_NUM_CTX,
    SHOW_TOKEN_USAGE,
    OLLAMA_TIMEOUT,
)
from ai.action_context import ActionContext
from ai.provider import AIProvider
from ai.prompts.loader import load_prompt
from ai.stream import GenerationStopped, OllamaStream
from ai.tool_schemas import BROWSER_TOOL, RUN_AGENT_TOOL, SEARCH_MEMORY_TOOL, TOOLS, WEB_SEARCH_TOOL
from core.events import emit
from tools.browser import BrowserStopped, BrowserUnavailable
from tools.web_search import web_search
from tools.office import create_docx, create_xlsx, create_pptx
from tools.python_file import write_python_file
from tools.skills import draft_skill
from tools.files import list_workspace_files, rename_workspace_file


def _insert_docx_image(**kwargs):
    from tools.docx_images import add_image_to_docx
    return add_image_to_docx(**kwargs)


def _insert_pptx_image(**kwargs):
    from tools.pptx_images import add_image_to_pptx
    return add_image_to_pptx(**kwargs)


TOOL_FUNCTIONS = {
    "web_search": web_search,
    "create_docx": create_docx,
    "create_xlsx": create_xlsx,
    "create_pptx": create_pptx,
    "write_python_file": write_python_file,
    "draft_skill": draft_skill,
    "rename_workspace_file": rename_workspace_file,
    "list_workspace_files": list_workspace_files,
    "add_image_to_docx": _insert_docx_image,
    "add_image_to_pptx": _insert_pptx_image,
}
TOOL_PARAMS = {tool["function"]["name"]: tool["function"]["parameters"] for tool in TOOLS}

# Сколько кругов может сделать агент (qwen3:14b) на одну задачу.
# Защита от зацикливания.
MAX_AGENT_ROUNDS = 5

# Ограничиваем циклы вызовов инструментов в рамках одного ответа.
MAX_CHAT_TOOL_ROUNDS = 3
MAX_BROWSER_STEPS = 10

# Перезапись файла разрешена, только если об этом прямо сказано в задаче
# (например, "перезапись существующего файла разрешена"). "Не" или "без"
# перед словом отменяют разрешение. Проверяет это код, а не модель.
OVERWRITE_PERMISSION = re.compile(
    r"(?<!не )(?<!без )перезапи[сш]", re.IGNORECASE
)
OVERWRITE_DENIAL = re.compile(r"нельзя|запрещ|не разреш", re.IGNORECASE)


def overwrite_allowed(task: str) -> bool:
    return bool(
        OVERWRITE_PERMISSION.search(task)
        and not OVERWRITE_DENIAL.search(task)
    )


class OllamaProvider(AIProvider):

    def __init__(self, browser=None, stream: OllamaStream | None = None):
        self.browser = browser
        self.read_tab = False
        self.stream = stream

    def _check_stop(self):
        if self.stream is not None:
            self.stream.check()

    def chat(
        self, messages: list[dict], *, actions: ActionContext | None = None,
        search_memory: Callable[[str], list[str]] | None = None,
    ) -> str:
        """Чат ищет в сети и памяти, в режиме окна также управляет браузером."""
        actions = actions or ActionContext()
        working_messages = list(messages)
        tools = [WEB_SEARCH_TOOL, RUN_AGENT_TOOL]
        if search_memory is not None:
            tools.append(SEARCH_MEMORY_TOOL)
        if self.browser is not None:
            tools.append(BROWSER_TOOL)
        # Кэш живёт один ответ. Личные записи и веб-выдача не смешиваются.
        searches = {"web_search": {}, "search_memory": {}}

        browser_steps = 0
        snapshots = []
        for turn in range(MAX_CHAT_TOOL_ROUNDS + MAX_BROWSER_STEPS):
            if (not browser_steps and turn >= MAX_CHAT_TOOL_ROUNDS) or browser_steps >= MAX_BROWSER_STEPS:
                break
            if turn == 0 and self.read_tab and self.browser is not None:
                # Обрабатываем обязательное чтение тем же путём, что и вызов
                # модели. Сохраняются подтверждение, остановка и изоляция сайта.
                message = {"role": "assistant", "content": "", "tool_calls": [
                    {"function": {"name": "browser", "arguments": {"action": "read"}}}
                ]}
            else:
                result = self._request(
                    working_messages,
                    model=OLLAMA_CHAT_MODEL,
                    tools=tools,
                    temperature=CHAT_TEMPERATURE,
                    num_ctx=CHAT_NUM_CTX
                )
                message = result["message"]
            self._check_stop()
            if self.browser is not None and self.browser.gate.cancelled:
                return "Работа в браузере остановлена."

            tool_calls = message.get("tool_calls")

            if not tool_calls:
                return message["content"]

            working_messages.append(message)

            for call in tool_calls:
                self._check_stop()
                function = call.get("function", {})
                name = function.get("name")
                arguments = function.get("arguments", {})
                if name == "browser" and self.browser is not None:
                    browser_steps += 1
                    # После чтения сайта его текст не должен запускать агента или новый внешний поиск.
                    tools = [BROWSER_TOOL]
                    if len(tool_calls) != 1:
                        content = "Вызови только один шаг браузера и дождись нового списка элементов."
                    else:
                        try:
                            content = self.browser.run(arguments)
                        except BrowserStopped:
                            self._check_stop()
                            return "Работа в браузере остановлена."
                        except BrowserUnavailable as error:
                            return str(error)
                        self._check_stop()
                        if self.browser.gate.cancelled:
                            return "Работа в браузере остановлена."
                        self.browser.gate.report("thinking", "Обдумываю результат", 0)
                elif browser_steps:
                    content = "Заверши задачу в браузере без других инструментов."
                elif name == "web_search" or (name == "search_memory" and search_memory is not None):
                    content = self._chat_search(name, arguments, searches[name], search_memory)
                elif name == "run_agent":
                    content = self._delegate(call, actions)
                else:
                    content = f"Неизвестный инструмент: {name}"
                working_messages.append({
                    "role": "tool",
                    "tool_name": name,
                    "content": content,
                })
                if name == "browser":
                    self._remember_snapshot(snapshots, working_messages[-1])

        # Последний запрос без инструментов, чтобы исключить зацикливание.
        result = self._request(
            working_messages,
            model=OLLAMA_CHAT_MODEL,
            tools=None,
            temperature=CHAT_TEMPERATURE,
            num_ctx=CHAT_NUM_CTX
        )
        if self.browser is not None and self.browser.gate.cancelled:
            return "Работа в браузере остановлена."
        return result["message"]["content"]

    @staticmethod
    def _remember_snapshot(snapshots, latest):
        # Для сравнения страниц оставляем короткие выдержки без старых номеров.
        if snapshots:
            previous = snapshots[-1]
            try:
                data = json.loads(previous["content"])
            except (TypeError, ValueError):
                data = {}
            if isinstance(data, dict) and data.get("text"):
                previous["content"] = json.dumps(
                    {"site": data.get("site"), "excerpt": data["text"][:500]}, ensure_ascii=False
                )
            if len(snapshots) >= 4:
                snapshots.pop(0)["content"] = "Предыдущий снимок заменён."
        snapshots.append(latest)

    def _chat_search(self, name, arguments, cache, search_memory):
        query = arguments.get("query") if isinstance(arguments, dict) else None
        if not isinstance(query, str) or not query.strip():
            return "Укажи непустую тему поиска в query."
        query = " ".join(query.split())
        key = query.casefold()
        if key in cache:
            return cache[key]
        if len(cache) >= MAX_CHAT_TOOL_ROUNDS:
            return "Лимит поиска исчерпан. Ответь по имеющимся данным."

        online = name == "web_search"
        title = "Поиск в интернете" if online else "Поиск в долговременной памяти"
        emit("tools", title, name=name)
        emit("status", "web_search" if online else "recall")
        try:
            if online:
                result = web_search(query)
            else:
                result = json.dumps({"facts": search_memory(query)}, ensure_ascii=False)
        except Exception as error:
            emit("tools" if online else "memory", f"{title} не удался: {error}", level="warning")
            result = f"{title} недоступен. Не придумывай результаты."
        finally:
            emit("status", "thinking")
        cache[key] = result
        return result

    def _delegate(self, call: dict, actions: ActionContext) -> str:
        arguments = call["function"].get("arguments", {})
        task = arguments.get("task") if isinstance(arguments, dict) else None
        if not isinstance(task, str) or not task.strip():
            return "Задача пустая. Опиши, что именно должен сделать агент."
        task = task.strip()

        emit(
            "agent",
            f"Задача для агента ({OLLAMA_AGENT_MODEL}):\n{task}\n",
            task=task
        )
        emit("status", "agent")

        try:
            report = self._run_agent(task, actions)
        except GenerationStopped:
            raise
        except Exception as error:
            emit("agent", f"Агент не справился: {error}", level="error")
            emit("status", "thinking")

            return f"Агент не смог выполнить задачу: {error}"

        emit("agent", f"Отчёт агента: {report[:800]}\n", report=report)
        emit("status", "thinking")

        return report

    def _run_agent(self, task: str, actions: ActionContext) -> str:
        """Агент получает задачу и краткую сводку действий этого чата."""
        now = datetime.now().strftime("%d.%m.%Y, %H:%M")

        working_messages = [
            {
                "role": "system",
                "content": (
                    f"{load_prompt('agent')}\n\n"
                    f"Текущие дата и время: {now}."
                )
            },
            {"role": "user", "content": actions.with_history(task)}
        ]

        # Предыдущие действия не дают права повторной перезаписи.
        allow_overwrite = overwrite_allowed(task)
        tool_log = []

        for _ in range(MAX_AGENT_ROUNDS):
            result = self._request(
                working_messages,
                model=OLLAMA_AGENT_MODEL,
                tools=TOOLS,
                temperature=AGENT_TEMPERATURE,
                num_ctx=AGENT_NUM_CTX,
                agent=True,
            )
            message = result["message"]

            tool_calls = message.get("tool_calls")

            if not tool_calls:
                return self._compose_report(message, tool_log)

            working_messages.append(message)

            for call in tool_calls:
                self._check_stop()
                tool_result = self._run_tool(call, allow_overwrite)

                function = call.get("function", {})
                name = function.get("name")
                actions.record(name, function.get("arguments", {}), tool_result)
                tool_log.append((name, tool_result))

                working_messages.append({
                    "role": "tool",
                    "content": tool_result
                })

        # Если агент зациклился на вызовах инструментов — просим
        # итоговый отчёт без права снова вызвать инструмент.
        result = self._request(
            working_messages,
            model=OLLAMA_AGENT_MODEL,
            tools=None,
            temperature=AGENT_TEMPERATURE,
            num_ctx=AGENT_NUM_CTX,
            agent=True,
        )
        return self._compose_report(result["message"], tool_log)

    def _compose_report(self, message: dict, tool_log: list) -> str:
        """
        Отчёт агента для чат-модели: его текст плюс результаты
        инструментов. Результаты — это факты: даже если агент ничего не
        написал или приукрасил, чат-модель знает, что было на самом деле.
        """
        text = (message.get("content") or "").strip()

        if not text:
            emit(
                "agent",
                f"Агент вернул пустой текст. Поля ответа: {sorted(message.keys())}",
                level="warning"
            )

            text = "Агент не написал текстовый отчёт."

        if not tool_log:
            return text

        lines = [
            f"- {name}: {str(result)[:300]}"
            for name, result in tool_log
        ]

        return (
            f"{text}\n\nРезультаты вызовов инструментов "
            f"(это факты, опирайся на них):\n" + "\n".join(lines)
        )

    def _run_tool(self, call: dict, allow_overwrite: bool = False) -> str:
        function = call.get("function", {})
        name = function.get("name")
        arguments = function.get("arguments", {})

        if not isinstance(name, str) or name not in TOOL_FUNCTIONS:
            return f"Неизвестный инструмент: {name}"
        if not isinstance(arguments, dict):
            return "Передай аргументы инструмента объектом JSON."

        params = TOOL_PARAMS[name]
        for field in params.get("required", ()):
            if arguments.get(field) in (None, ""):
                return f"Не задан обязательный параметр {field}."
        # Передаём только объявленные параметры. Строка "false" не даёт разрешения.
        arguments = {
            key: value for key, value in arguments.items()
            if key in params["properties"] and value is not None
        }
        for key, value in arguments.items():
            if params["properties"][key]["type"] == "boolean" and not isinstance(value, bool):
                return f"Параметр {key} принимает true или false без кавычек."

        if arguments.get("overwrite") and not allow_overwrite:
            emit(
                "agent",
                "В задаче нет разрешения на перезапись — "
                "игнорирую overwrite=true.",
                level="warning"
            )
            arguments = {**arguments, "overwrite": False}

        emit(
            "tools",
            f"Вызываю: {name}({arguments})",
            name=name,
            arguments=arguments
        )

        try:
            return TOOL_FUNCTIONS[name](**arguments)
        except Exception as error:
            return f"Ошибка при выполнении {name}: {error}"

    def _request(
        self,
        messages: list[dict],
        model: str,
        tools: list = None,
        temperature: float = None,
        num_ctx: int = None,
        *,
        agent: bool = False,
    ) -> dict:
        data = {
            "model": model,
            "messages": messages,
            "stream": False
        }

        if tools:
            data["tools"] = tools

        options = {}

        if temperature is not None:
            options["temperature"] = temperature

        if num_ctx is not None:
            options["num_ctx"] = num_ctx

        if options:
            data["options"] = options

        if self.stream is not None:
            if model.split(":")[0] == "qwen3":
                data["think"] = True
            result = self.stream.request(OLLAMA_URL, data, OLLAMA_TIMEOUT, agent=agent)
        else:
            request = urllib.request.Request(
                f"{OLLAMA_URL}/api/chat",
                data=json.dumps(data, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST"
            )
            with urllib.request.urlopen(request, timeout=OLLAMA_TIMEOUT) as response:
                result = json.loads(response.read().decode("utf-8"))

        self._report_usage(model, result, num_ctx)

        return result

    def _report_usage(self, model: str, result: dict, num_ctx: int):
        """Показывает, сколько места в окне контекста заняла работа."""
        prompt_tokens = result.get("prompt_eval_count")
        answer_tokens = result.get("eval_count") or 0

        if not SHOW_TOKEN_USAGE or prompt_tokens is None:
            return

        line = (
            f"{model}: запрос {prompt_tokens} ток., "
            f"ответ {answer_tokens} ток."
        )

        if num_ctx:
            line += f" (окно {num_ctx})"

        emit(
            "ollama",
            line,
            level="debug",
            model=model,
            prompt_tokens=prompt_tokens,
            answer_tokens=answer_tokens
        )

        if num_ctx and prompt_tokens + answer_tokens >= num_ctx * 0.9:
            emit(
                "ollama",
                "ВНИМАНИЕ: окно контекста почти заполнено, "
                "ответ может обрезаться. Увеличь *_NUM_CTX в config.py.",
                level="warning"
            )
