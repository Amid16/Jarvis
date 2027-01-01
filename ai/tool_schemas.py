"""Схемы для Ollama. Правила выбора инструментов находятся в системных промптах."""


from tools.apps import app_names
from tools.terminal import COMMANDS


def _tool(name, description, properties, *required):
    params = {"type": "object", "properties": properties}
    if required:
        params["required"] = list(required)
    return {
        "type": "function",
        "function": {"name": name, "description": description, "parameters": params},
    }


def _text(description):
    return {"type": "string", "description": description}


WEB_SEARCH_TOOL = _tool(
    "web_search", "Поиск актуальных сведений в интернете. Возвращает фрагменты со ссылками.",
    {"query": _text("Краткий публичный запрос")}, "query",
)
SEARCH_MEMORY_TOOL = _tool(
    "search_memory", "Найти недостающий личный факт в долговременной памяти.",
    {"query": _text("Тема в нескольких словах по-русски")}, "query",
)
RUN_AGENT_TOOL = _tool(
    "run_agent", "Работа в workspace. Создать Word, Excel, PowerPoint, Python-файл или черновик навыка, "
    "вставить картинку, показать список или переименовать файл. Проверить систему или Ollama "
    "через разрешённую диагностическую команду. Открыть приложение Windows. Поиск выполняй сам.",
    {"task": _text("Полная задача на русском с именами, форматом, содержанием и уточнениями.")}, "task",
)
BROWSER_AGENT_TOOL = _tool(
    "run_browser_agent", "Передать текущий браузер агенту для самостоятельной многошаговой работы на сайте.",
    {"task": _text("Цель пользователя, исходная вкладка, что уже сделано, ограничения и ожидаемый результат.")},
    "task",
)
BROWSER_TOOL = _tool(
    "browser", "Один шаг в браузере JARVIS. read читает текущую вкладку. open открывает URL. "
    "outline показывает заголовки и элементы всей загруженной страницы. focus прокручивает к item без клика. "
    "read_article читает текст загруженной статьи за пределами экрана с разрешения пользователя. "
    "find ищет подпись или текст во всей загруженной странице и прокручивает к совпадению. "
    "click нажимает карточку, кнопку или ссылку, hover раскрывает меню, "
    "open_link открывает ссылку по id в новой вкладке. fill вводит текст, enter нажимает Enter. "
    "list_tabs показывает вкладки, switch_tab выбирает, close_tab закрывает. handoff для ручного входа.",
    {
        "action": {"type": "string", "enum": [
            "open", "read", "outline", "focus", "read_article", "find", "click", "hover", "open_link", "fill", "enter", "scroll_down",
            "scroll_up", "back", "list_tabs", "switch_tab", "close_tab", "handoff"
        ]},
        "offset": {"type": "integer", "description": "Для outline или read_article возьми next_offset. Для полного текста начни с 0."},
        "item": {"type": "integer", "description": "Только для focus, номер из последнего outline"},
        "url": _text("Полный HTTPS-адрес для open"),
        "element": {"type": "integer", "description": "id из elements активной вкладки, для click, hover, open_link, fill, enter"},
        "tab_id": {"type": "integer", "description": "Номер вкладки из list_tabs или снимка, для switch_tab и close_tab"},
        "text": _text("Фрагмент названия или текста для find, текст ввода для fill"),
    }, "action",
)

_OVERWRITE = {"type": "boolean", "description": "true только при явном разрешении на перезапись"}
_POSITION = {
    "type": "string", "enum": ["right", "left", "bottom", "full"],
    "description": "По умолчанию right. full — фон всего слайда.",
}
_SLIDE = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "bullets": {"type": "array", "items": {"type": "string"}},
        "title_color": _text("Цвет заголовка"),
        "bullet_color": _text("Цвет текста"),
        "bg_color": _text("Фон этого слайда"),
        "font_size": {"type": "number", "description": "Размер текста в pt"},
        "image": _text("Путь к картинке внутри workspace"),
        "image_position": _POSITION,
    },
}

APP_TOOL = _tool(
    "open_app", "Открыть одно разрешённое приложение Windows с согласия пользователя. "
    "Блокнот — notepad, Калькулятор — calculator, Проводник — explorer, VS Code — vscode.",
    {"app": {"type": "string", "enum": app_names()}}, "app",
)
APP_TOOL["function"]["parameters"]["additionalProperties"] = False

COMMAND_TOOL = _tool(
    "run_command", "Выполнить одну диагностическую команду после проверки и разрешения пользователя. "
    "dir показывает содержимое workspace, cd — путь, ver — версию системы.",
    {"command": {"type": "string", "enum": list(COMMANDS)}}, "command",
)
COMMAND_TOOL["function"]["parameters"]["additionalProperties"] = False

TOOLS = [
    WEB_SEARCH_TOOL,
    COMMAND_TOOL,
    APP_TOOL,
    _tool("create_docx", "Создать документ Word.", {
        "filename": _text("Имя .docx"),
        "title": _text("Заголовок"),
        "content": _text("Весь текст. Разделяй абзацы пустой строкой. Метка картинки [[image: файл | подпись]]."),
        "overwrite": _OVERWRITE,
    }, "filename", "content"),
    _tool("create_xlsx", "Создать таблицу Excel.", {
        "filename": _text("Имя .xlsx"),
        "sheet_title": _text("Название листа"),
        "rows": {"type": "array", "items": {"type": "array", "items": {}},
                 "description": "Строки значений, первая обычно содержит заголовки."},
        "overwrite": _OVERWRITE,
    }, "filename", "rows"),
    _tool("create_pptx", "Создать PowerPoint. Цвета HEX без #, например FFFFFF. На тёмном фоне задай светлый текст.", {
        "filename": _text("Имя .pptx"),
        "background_color": _text("Общий фон"),
        "slides": {"type": "array", "items": _SLIDE},
        "overwrite": _OVERWRITE,
    }, "filename", "slides"),
    _tool("write_python_file", "Сохранить Python-код без запуска.", {
        "filename": _text("Имя .py"), "code": _text("Полный код"), "overwrite": _OVERWRITE,
    }, "filename", "code"),
    _tool("draft_skill", "Сохранить черновик нового инструмента без подключения и запуска.", {
        "filename": _text("Имя черновика"), "code": _text("Код"), "description": _text("Назначение"),
    }, "filename", "code", "description"),
    _tool("list_workspace_files", "Показать файлы workspace и уточнить их имена.", {
        "subfolder": _text("Подпапка"),
        "only_images": {"type": "boolean", "description": "Показать только изображения"},
    }),
    _tool("add_image_to_pptx", "Вставить изображение в готовую презентацию с резервной копией.", {
        "filename": _text("Имя .pptx"), "image": _text("Файл картинки"),
        "slide_number": {"type": "integer", "description": "Номер слайда от 1"},
        "position": _POSITION,
        "replace_existing": {"type": "boolean", "description": "Заменить картинки на этом слайде"},
    }, "filename", "slide_number", "image"),
    _tool("add_image_to_docx", "Вставить изображение в готовый документ Word с резервной копией.", {
        "filename": _text("Имя .docx"), "image": _text("Файл картинки"),
        "position": {"type": "string", "enum": ["start", "end"], "description": "По умолчанию end"},
        "after_text": _text("Фраза из абзаца перед картинкой. Приоритет выше position."),
        "caption": _text("Подпись"), "width_cm": {"type": "number"},
    }, "filename", "image"),
    _tool("rename_workspace_file", "Переименовать файл, сохранив расширение. Без замены другого файла.", {
        "filename": _text("Текущее имя"), "new_name": _text("Новое имя"),
    }, "filename", "new_name"),
]
