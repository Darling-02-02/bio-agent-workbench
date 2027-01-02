"""Local CLI profiles. Registration never runs the selected program."""
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading

from . import config

_lock = threading.Lock()
_ID = re.compile(r"[a-z][a-z0-9_-]{0,47}")
_SHELLS = {"cmd", "powershell", "pwsh", "bash", "sh", "zsh", "wscript", "cscript", "mshta", "rundll32"}


def _file():
    return config.DATA_DIR / "local-agents.json"


def _read():
    try:
        items = json.loads(_file().read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise ValueError("无法读取本机 Agent 配置") from exc
    if not isinstance(items, dict):
        raise ValueError("本机 Agent 配置格式错误")
    return items


def _save(items):
    path = _file()
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as f:
        tmp = Path(f.name)
        json.dump(items, f, ensure_ascii=False, indent=2)
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def native_command(executable):
    """Unwrap npm launchers so user text never passes through cmd.exe."""
    path = Path(executable)
    if os.name != "nt" or path.suffix.lower() == ".exe":
        return [str(path)]
    if path.suffix.lower() not in (".cmd", ".bat"):
        return []
    try:
        with path.open("rb") as f:
            body = f.read(8192).decode("utf-8", "ignore")
        match = re.search(r'"%dp0%[\\/](node_modules[\\/][^"%\r\n]+\.(?:[cm]?js|exe))"\s+%\*', body, re.I)
        if match:
            target = (path.parent / match[1]).resolve()
            if not target.is_file():
                return []
            if target.suffix.lower() == ".exe":
                return [str(target)]
            node = path.with_name("node.exe")
            runtime = str(node) if node.is_file() else shutil.which("node.exe")
            if runtime:
                return [runtime, str(target)]
    except (OSError, ValueError):
        pass
    return []


def _profile(raw, lookup, *, saving=False):
    if not isinstance(raw, dict):
        raise ValueError("配置格式错误")
    label, command = raw.get("label"), raw.get("command")
    args, mode = raw.get("args", []), raw.get("mode", "pipe")
    if not isinstance(label, str) or not 1 <= len(label.strip()) <= 64:
        raise ValueError("请填写 Agent 名称")
    if not isinstance(command, str) or not command.strip() or "\0" in command or len(command) > 4096:
        raise ValueError("请填写本机命令或可执行文件绝对路径")
    if mode not in ("pipe", "dash", "argument"):
        raise ValueError("请选择输入方式")
    if not isinstance(args, list) or len(args) > 32 or any(
            not isinstance(arg, str) or len(arg) > 1024 or "\0" in arg for arg in args):
        raise ValueError("启动参数无效")
    command = command.strip()
    if command.startswith(("\\\\", "//")):
        raise ValueError("仅支持本机可执行文件")
    path = Path(command).expanduser()
    if not path.is_absolute():
        if not re.fullmatch(r"[\w.+-]+", command):
            raise ValueError("请使用命令名或绝对路径")
        found = lookup([command])
        if not found:
            raise ValueError("找不到该命令")
        path = Path(found)
    path = path.resolve()
    if path.stem.lower() in _SHELLS or path.is_relative_to(config.DATA_DIR.resolve()):
        raise ValueError("请选择安装在工作台数据目录之外的 Agent 程序")
    if saving and (not path.is_file() or not os.access(path, os.X_OK) or not native_command(path)):
        raise ValueError("找不到可执行程序，请使用原生 CLI 或 npm 启动器")
    return dict(label=label.strip(), command=str(path), args=args, mode=mode)


def definitions(builtins, lookup):
    result = {}
    try:
        items = _read()
    except ValueError:
        return result
    for key, raw in items.items():
        if not _ID.fullmatch(key) or key in builtins:
            continue
        try:
            item = _profile(raw, lookup)
        except (OSError, ValueError, RuntimeError):
            continue
        result[key] = dict(label=item["label"], bins=[item["command"]], args=item["args"],
                           stdin=None if item["mode"] == "argument" else item["mode"],
                           hint="自定义 CLI", custom=True, profile=item)
    return result


def update(key, payload, builtins, lookup):
    if not _ID.fullmatch(key) or key in builtins:
        raise ValueError("标识已保留或格式错误，请用小写字母开头，可包含数字、下划线和短横线")
    with _lock:
        items = _read()
        if payload is None:
            if key not in items:
                raise KeyError(key)
            del items[key]
        else:
            if key not in items and len(items) >= 64:
                raise ValueError("最多可配置 64 个自定义 Agent")
            items[key] = _profile(payload, lookup, saving=True)
        _save(items)


def candidates(search_path, known):
    """Suggest command names only. Never execute unknown programs or recurse."""
    results = set()
    for part in search_path.split(os.pathsep):
        if not os.path.isabs(part) or part.startswith(("\\\\", "//")):
            continue
        if os.name == "nt" and Path(part).is_relative_to(Path(os.environ.get("SystemRoot", r"C:\Windows"))):
            continue
        try:
            with os.scandir(part) as entries:
                for entry in entries:
                    stem, ext = os.path.splitext(entry.name)
                    if os.name == "nt" and ext.lower() not in {".cmd", ".exe"}:
                        continue
                    name = stem if os.name == "nt" else entry.name
                    if name.lower() in known or not re.search(
                            r"(?:^|[-_.])(?:agents?|llm|ollama|claude|codex|opencode|claw|ai|gpt|chat|gemini|kimi|hermes|grok|amp|kiro|omp)(?:[-_.]|$)", name, re.I):
                        continue
                    if re.search(r"ssh-agent|winpty-agent|hook|runner|desktop|native-host", name, re.I):
                        continue
                    if entry.is_file() and os.access(entry.path, os.X_OK):
                        results.add(name)
                    if len(results) >= 80:
                        break
        except OSError:
            continue
    return sorted(results)[:80]
