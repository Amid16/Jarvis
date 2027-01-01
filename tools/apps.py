"""Запуск разрешённых приложений Windows без аргументов от модели."""

import os
from pathlib import Path
import re
import subprocess
from threading import Thread

import config
from tools import ToolSuccess
from tools.terminal import WINDOWS, _system_dir


_SYSTEM = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "paint": "mspaint.exe",
    "explorer": "explorer.exe",
}
_PROGRAMS = {
    "chrome": ("Google/Chrome/Application/chrome.exe",),
    "edge": ("Microsoft/Edge/Application/msedge.exe",),
    "firefox": ("Mozilla Firefox/firefox.exe",),
    "vscode": ("Microsoft VS Code/Code.exe",),
    "steam": ("Steam/steam.exe",),
    "vlc": ("VideoLAN/VLC/vlc.exe",),
    **{app: tuple(f"Microsoft Office/{base}/{exe}.exe" for base in ("root/Office16", "Office16"))
       for app, exe in (("word", "WINWORD"), ("excel", "EXCEL"), ("powerpoint", "POWERPNT"))},
}
_USER = {
    "telegram": ("APPDATA", "Telegram Desktop/Telegram.exe"),
    "vscode": ("LOCALAPPDATA", "Programs/Microsoft VS Code/Code.exe"),
    "chrome": ("LOCALAPPDATA", "Google/Chrome/Application/chrome.exe"),
}


def app_names():
    extra = {key for key in config.AGENT_APP_PATHS if re.fullmatch(r"[\w-]{1,48}", key)}
    return sorted(set(_SYSTEM) | set(_PROGRAMS) | set(_USER) | extra)


def _paths(app):
    if app in config.AGENT_APP_PATHS:
        yield Path(config.AGENT_APP_PATHS[app])
        return
    if app in _SYSTEM:
        system = _system_dir()
        yield (system.parent if app == "explorer" else system) / _SYSTEM[app]
        return
    for root in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
        if os.environ.get(root):
            for path in _PROGRAMS.get(app, ()):
                yield Path(os.environ[root]) / path
    if app in _USER:
        root, path = _USER[app]
        if os.environ.get(root):
            yield Path(os.environ[root]) / path


def _executable(app):
    for path in _paths(app):
        if (not path.is_absolute() or path.suffix.lower() != ".exe"
                or str(path).startswith(("\\\\", "//")) or ".." in path.parts):
            continue
        if not path.is_file() or path.resolve(strict=True) != path:
            continue
        if path.is_relative_to(Path(config.WORKSPACE_DIR).resolve()):
            continue
        info = path.stat()
        return path, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns
    return None


def open_app(app, *, approve=None, cancelled=None):
    if not config.AGENT_APPS_ENABLED or approve is None:
        return "Запуск приложений отключён или недоступно подтверждение."
    if not isinstance(app, str) or app not in app_names():
        return "Приложение отсутствует в списке разрешённых."
    if not WINDOWS:
        return "Запуск приложений доступен только в Windows."
    if cancelled and cancelled.is_set():
        return "Запуск отменён."
    try:
        selected = _executable(app)
        if selected is None:
            return f"Программа «{app}» не найдена по разрешённому пути. Проверьте AGENT_APP_PATHS."
        path = selected[0]
        prompt = (f"Открыть приложение «{app}»?\n\nПрограмма: {path}\n\n"
                  "Запуск без аргументов. Приложение останется открытым после ответа.")
        if approve(prompt) is not True:
            return "Пользователь не разрешил запуск приложения. Не повторяй запрос."
        if not config.AGENT_APPS_ENABLED or selected != _executable(app):
            return "Программа изменилась или запуск отключён. Запуск отменён."
        if cancelled and cancelled.is_set():
            return "Запуск отменён."
        process = subprocess.Popen([str(path)], executable=str(path), cwd=path.parent,
                                   shell=False, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, ValueError):
        return "Не удалось проверить или запустить приложение."
    # Не блокируем чат на всё время жизни приложения.
    Thread(target=process.wait, daemon=True).start()
    return ToolSuccess(f"Windows приняла запуск «{app}». Появление окна не проверялось.")
