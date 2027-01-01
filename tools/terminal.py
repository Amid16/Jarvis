"""Диагностические команды агента. Модель выбирает только готовую операцию."""

import os
from pathlib import Path
import stat
import subprocess
import sys
import threading
import time
import unicodedata

import config
from tools import ToolSuccess


COMMANDS = {
    "dir": "Показать имена файлов и папок в workspace",
    "cd": "Показать путь к рабочей папке",
    "ver": "Показать версию операционной системы",
    "date /t": "Показать текущую дату",
    "time /t": "Показать местное время",
    "python --version": "Показать версию Python, на котором работает JARVIS",
    "ollama --version": "Проверить версию локальной Ollama",
    "ollama list": "Показать установленные модели локальной Ollama",
    "ollama ps": "Показать загруженные модели локальной Ollama",
}
WINDOWS = os.name == "nt"
TIME_LIMIT = 10
OUTPUT_LIMIT = 8192


def _workspace():
    path = Path(config.WORKSPACE_DIR)
    if WINDOWS and str(path).startswith("\\\\"):
        raise ValueError("Сетевые пути для запуска команд запрещены.")
    if not path.is_absolute() or path.resolve(strict=True) != path or not path.is_dir():
        raise ValueError("Нужна обычная папка workspace без ссылок.")
    info = path.lstat()
    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("Переходы по ссылкам запрещены.")
    return path


def _system_dir():
    # Не ищем cmd.exe через PATH, текущую папку или COMSPEC.
    import ctypes
    buf = ctypes.create_unicode_buffer(32768)
    count = ctypes.windll.kernel32.GetSystemDirectoryW(buf, len(buf))
    if not 0 < count < len(buf):
        raise OSError("Не найден системный каталог.")
    return Path(buf.value)


def _plan(command):
    """Аргументы программ и рабочий каталог задаёт только приложение."""
    system = _system_dir() if WINDOWS else Path("/usr/bin")
    env = {"PATH": str(system), "LANG": "C.UTF-8"}
    if WINDOWS:
        env.update(SystemRoot=str(system.parent), WINDIR=str(system.parent))
    encoding = "utf-8"
    if command == "python --version":
        if getattr(sys, "frozen", False):
            raise ValueError("Отдельный интерпретатор Python недоступен в сборке.")
        argv = [sys.executable, "-I", "-S", "-B", "--version"]
    elif command.startswith("ollama "):
        if WINDOWS:
            paths = [Path(os.environ.get(key, "")) / suffix for key, suffix in (
                ("LOCALAPPDATA", "Programs/Ollama/ollama.exe"),
                ("ProgramFiles", "Ollama/ollama.exe"),
            )]
        else:
            paths = [Path("/usr/local/bin/ollama"), Path("/usr/bin/ollama")]
        exe = next((p for p in paths if p.is_absolute() and p.is_file()), None)
        if not exe:
            raise ValueError("Ollama не найдена в стандартной папке установки.")
        env["OLLAMA_HOST"] = "http://127.0.0.1:11434"
        env["NO_COLOR"] = "1"
        argv = [str(exe), {"ollama list": "list", "ollama ps": "ps", "ollama --version": "--version"}[command]]
    elif WINDOWS:
        # Только константы. /d отключает AutoRun, /u задаёт кодировку встроенных команд.
        builtin = {"dir": ["dir", "/b"], "cd": ["cd"], "ver": ["ver"],
                   "date /t": ["date", "/t"], "time /t": ["time", "/t"]}
        argv = [str(system / "cmd.exe"), "/d", "/u", "/c", *builtin[command]]
        encoding = "utf-16-le"
    else:
        argv = {"dir": ["/usr/bin/ls", "-1"], "cd": ["/usr/bin/pwd"],
                "ver": ["/usr/bin/uname", "-sr"], "date /t": ["/usr/bin/date", "+%F"],
                "time /t": ["/usr/bin/date", "+%R"]}[command]
    if not Path(argv[0]).is_absolute():
        raise ValueError("Не определён полный путь к программе.")
    return argv, env, encoding


def _execute(argv, env, encoding, cwd, cancelled):
    # Поток ограничивает и память, и время ожидания вывода без перевода строки.
    with subprocess.Popen(argv, cwd=cwd, env=env, shell=False, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
        output = bytearray()

        def read():
            output.extend(process.stdout.read(OUTPUT_LIMIT + 1))

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        deadline = time.monotonic() + TIME_LIMIT
        try:
            while process.poll() is None:
                if cancelled.is_set():
                    return "Выполнение остановлено."
                if time.monotonic() >= deadline:
                    return "Команда остановлена по тайм-ауту."
                if len(output) > OUTPUT_LIMIT:
                    break
                cancelled.wait(0.05)
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
            reader.join()
        text = output[:OUTPUT_LIMIT].decode(encoding, errors="replace")
        text = "".join(c for c in text if c in "\n\t" or unicodedata.category(c)[0] != "C").strip()
        if len(output) > OUTPUT_LIMIT:
            return f"Превышен лимит вывода. Показано начало:\n{text}"
        result = f"Код завершения {process.returncode}. Вывод:\n{text or '(пусто)'}"
        return ToolSuccess(result) if process.returncode == 0 else result


def run_command(command, *, approve=None, cancelled=None):
    if not config.AGENT_COMMANDS_ENABLED or approve is None:
        return "Запуск команд отключён или недоступно подтверждение."
    if not isinstance(command, str) or command not in COMMANDS:
        return "Запрещено. Выбери одну команду из списка без дополнительных аргументов."
    cancelled = cancelled or threading.Event()
    if cancelled.is_set():
        return "Запуск отменён."
    try:
        cwd = _workspace()
        argv, env, encoding = _plan(command)
        prompt = (f"{COMMANDS[command]}\n\nКоманда: {command}\n"
                  f"Запуск: {subprocess.list2cmdline(argv)}\nПапка: {cwd}\n\n"
                  "Вывод получит модель агента. Разрешить один запуск?")
        if approve(prompt) is not True:
            return "Пользователь не разрешил запуск. Не повторяй запрос."
        if cancelled.is_set() or not config.AGENT_COMMANDS_ENABLED or _workspace() != cwd:
            return "Запуск отменён."
        return _execute(argv, env, encoding, cwd, cancelled)
    except ValueError as error:
        return f"Команда отклонена. {error}"
    except OSError:
        return "Не удалось открыть рабочую папку или запустить проверенную программу."
