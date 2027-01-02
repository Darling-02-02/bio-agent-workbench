"""Multi-agent adapters with host auto-discovery.

The workbench does not hard-code which agents exist: at request time it scans
PATH (plus common install directories that an Explorer-launched app may miss)
for known agent CLIs and reports what is actually installed.

DSH never runs against the desktop home: it gets an isolated DSH_HOME under our
data dir, and the user's existing DSH model config and credentials are copied in
read-only (see ``_bootstrap_dsh_home``).
"""

import asyncio
import codecs
import json
import os
import re
import shutil
import signal
import sys
import time
from pathlib import Path
from typing import AsyncIterator

from . import config, agent_registry
from .agent_events import EventDecoder


# Which prompt transport each CLI understands:
#   "dash"  -> pass ``-`` as the prompt argument and write the prompt to stdin
#   "pipe"  -> no prompt argument; write the prompt to stdin
#   None    -> pass the prompt as the last argument
AGENT_DEFS = {
    "dsh": {
        "label": "DeepSeek Harness",
        "bins": ["dsh"],
        "args": ["headless", "--json", "--approval-policy", "never"],
        "stdin": "dash",
        "hint": "dsh headless（隔离 DSH_HOME，只读复用本机模型配置）",
    },
    "codex": {
        "label": "Codex",
        "bins": ["codex"],
        "args": ["exec", "--json", "--skip-git-repo-check", "--sandbox", "workspace-write"],
        "stdin": "dash",
        "hint": "codex exec（stdin 传提示词）",
    },
    "claude": {
        "label": "Claude",
        "bins": ["claude"],
        "args": ["-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages"],
        "stdin": "pipe",
        "hint": "claude -p（stdin 传提示词）",
    },
    "qoder": {
        "label": "Qoder",
        "bins": ["qoder", "qodercli"],
        "args": ["-p"],
        "stdin": None,
        "hint": "qoder -p（非交互）",
    },
    "opencode": {
        "label": "OpenCode",
        "bins": ["opencode"],
        "args": ["run"],
        "stdin": None,
        "hint": "opencode run",
    },
    "pi": {
        "label": "Pi", "bins": ["pi"], "args": ["--print", "--no-session"],
        "stdin": "pipe", "hint": "Pi Coding Agent",
    },
    "antigravity": {
        "label": "Antigravity", "bins": ["agy"], "args": ["--print"],
        "stdin": None, "hint": "Antigravity CLI",
    },
    "openclaw": {
        "label": "OpenClaw", "bins": ["openclaw"], "args": ["agent", "--local"],
        "stdin": None, "hint": "OpenClaw 本机模式",
    },
    "muse": {
        "label": "Muse", "bins": ["muse"], "args": ["exec"],
        "stdin": None, "hint": "Muse CLI",
    },
    "gemini": {
        "label": "Gemini CLI",
        "bins": ["gemini"],
        "args": ["-p"],
        "stdin": None,
        "hint": "gemini -p",
    },
    "qwen": {
        "label": "Qwen Code",
        "bins": ["qwen"],
        "args": ["-p"],
        "stdin": None,
        "hint": "qwen -p",
    },
    "copilot": {
        "label": "GitHub Copilot CLI",
        "bins": ["copilot"],
        "args": ["-p"],
        "stdin": None,
        "hint": "copilot -p（非交互）",
    },
    "cursor-agent": {
        "label": "Cursor Agent",
        "bins": ["cursor-agent"],
        "args": ["-p"],
        "stdin": None,
        "hint": "cursor-agent -p",
    },
    "aider": {
        "label": "Aider",
        "bins": ["aider"],
        "args": ["--no-auto-commits", "--message"],
        "stdin": None,
        "hint": "aider --message",
    },
    "goose": {
        "label": "Goose",
        "bins": ["goose"],
        "args": ["run", "-t"],
        "stdin": None,
        "hint": "goose run -t",
    },
    "crush": {
        "label": "Crush",
        "bins": ["crush"],
        "args": ["run"],
        "stdin": None,
        "hint": "crush run",
    },
    "droid": {
        "label": "Factory Droid",
        "bins": ["droid"],
        "args": ["exec"],
        "stdin": None,
        "hint": "droid exec",
    },
}

# Files copied read-only from the user's DSH home into the isolated home so the
# model routes they already configured keep working. Never written back.
DSH_BOOTSTRAP_FILES = [
    ".credentials.yaml",
    ".env",
    "settings.yaml",
    "cordis.patch.yml",
    "profiles/headless/cordis.patch.yml",
    "profiles/headless/package.json",
]

_search_path_cache: tuple[float, str] | None = None


def _extra_bin_dirs() -> list[Path]:
    """Directories an agent CLI commonly installs into but Explorer PATH lacks."""
    env = os.environ
    home = Path.home()
    dirs: list[Path] = []
    if os.name == "nt":
        raw = [
            env.get("APPDATA", "") and Path(env["APPDATA"]) / "npm",
            env.get("LOCALAPPDATA", "") and Path(env["LOCALAPPDATA"]) / "agy" / "bin",
            env.get("LOCALAPPDATA", "") and Path(env["LOCALAPPDATA"]) / "Programs" / "muse",
            env.get("LOCALAPPDATA", "") and Path(env["LOCALAPPDATA"]) / "Programs" / "Ollama",
            env.get("LOCALAPPDATA", "") and Path(env["LOCALAPPDATA"]) / "Programs",
            env.get("LOCALAPPDATA", "") and Path(env["LOCALAPPDATA"]) / "Microsoft" / "WinGet" / "Links",
            env.get("LOCALAPPDATA", "") and Path(env["LOCALAPPDATA"]) / "pnpm",
            env.get("NVM_HOME", "") or None,
            env.get("NVM_SYMLINK", "") or None,
            env.get("ProgramFiles", "") and Path(env["ProgramFiles"]) / "nodejs",
            env.get("ProgramFiles(x86)", "") and Path(env["ProgramFiles(x86)"]) / "nodejs",
            env.get("ChocolateyInstall", "") and Path(env["ChocolateyInstall"]) / "bin",
            home / ".local" / "bin",
            home / ".bun" / "bin",
            home / ".cargo" / "bin",
            home / ".volta" / "bin",
            home / "scoop" / "shims",
        ]
    else:
        raw = [
            home / ".local" / "bin",
            home / ".bun" / "bin",
            home / ".npm-global" / "bin",
            home / ".cargo" / "bin",
            home / ".volta" / "bin",
            Path("/usr/local/bin"),
            Path("/opt/homebrew/bin"),
        ]
    for item in raw:
        if item:
            dirs.append(Path(str(item)))
    extra = env.get("YCFS_AGENT_SEARCH_DIRS", "")
    for part in extra.split(os.pathsep):
        if part.strip():
            dirs.append(Path(part.strip()))
    return dirs


def _search_path() -> str:
    """PATH plus common CLI install dirs, cached briefly."""
    global _search_path_cache
    now = time.monotonic()
    if _search_path_cache and now - _search_path_cache[0] < 5:
        return _search_path_cache[1]
    parts: list[str] = []
    seen: set[str] = set()
    for item in os.environ.get("PATH", "").split(os.pathsep):
        if os.path.isabs(item) and os.path.normcase(item) not in seen:
            seen.add(os.path.normcase(item))
            parts.append(item)
    for d in _extra_bin_dirs():
        try:
            if not d.is_dir():
                continue
        except OSError:
            continue
        key = os.path.normcase(str(d))
        if key not in seen:
            seen.add(key)
            parts.append(str(d))
    path = os.pathsep.join(parts)
    _search_path_cache = (now, path)
    return path


def _find_binary(bins: list[str]) -> str | None:
    path = _search_path()
    for name in bins:
        exe = shutil.which(name, path=path)
        if exe:
            return exe
    return None


def definitions():
    return {**AGENT_DEFS, **agent_registry.definitions(AGENT_DEFS, _find_binary)}


def agent_ids() -> list[str]:
    return list(definitions())


def refresh_discovery():
    global _search_path_cache
    _search_path_cache = None


def _resolve(agent_id: str, registry=None) -> dict | None:
    spec = (registry if registry is not None else definitions()).get(agent_id)
    if not spec:
        return None
    exe = _find_binary(spec["bins"])
    if agent_id == "muse" and exe and exe.lower().endswith(".cmd"):
        # The Muse launcher delegates to a versioned native executable.
        folder = Path(exe).parent
        try:
            version = (folder / ".muse-version").read_text("utf-8").strip()
            if re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", version):
                binary = folder / f"muse-bin-{version}.exe"
                if binary.is_file():
                    exe = str(binary)
        except OSError:
            pass
    prefix = agent_registry.native_command(exe) if exe else []
    if exe and not prefix and spec["stdin"] and not spec.get("custom") and exe.lower().endswith((".cmd", ".bat")):
        # Fixed built-in arguments only. All prompt text travels over stdin.
        prefix = ["cmd.exe", "/d", "/c", exe]
    return {**spec, "id": agent_id, "path": exe or "", "prefix": prefix, "available": bool(prefix)}


def list_agents() -> list[dict]:
    registry = definitions()
    items = []
    for aid in registry:
        r = _resolve(aid, registry)
        items.append({k: r[k] for k in ("id", "label", "available", "hint", "path")} |
                     {"custom": bool(r.get("custom"))})
    return items


def detected_agents() -> list[dict]:
    return [a for a in list_agents() if a["available"]]


def _bootstrap_dsh_home(home: Path) -> None:
    """Copy the user's DSH config into our isolated home (source is read-only)."""
    if os.environ.get("YCFS_AGENT_BOOTSTRAP_DSH", "1") == "0":
        return
    src = Path(os.environ.get("YCFS_DSH_SOURCE_HOME", str(Path.home() / ".dsh"))).resolve()
    if src == home or not src.is_dir():
        return
    for rel in DSH_BOOTSTRAP_FILES:
        s = src / rel
        if not s.is_file():
            continue
        d = home / rel
        try:
            if d.exists() and d.stat().st_mtime >= s.stat().st_mtime:
                continue
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(s, d)
        except OSError:
            continue


def _sanitize_dsh_patch(path: Path) -> None:
    """Drop Orca-managed hook blocks: the isolated home does not install them."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return
    cleaned = re.sub(
        r"# >>> orca-managed[^\n]*>>>.*?# <<< orca-managed[^\n]*<<<\s*",
        "",
        text,
        flags=re.S,
    )
    if cleaned != text:
        try:
            path.write_text(cleaned, encoding="utf-8")
        except OSError:
            pass


def _mcp_stdio_command(tools=False, struct=False) -> tuple[str, list[str]]:
    """Command that starts the bundled bioinformatics MCP server over stdio."""
    if struct:
        from . import mcp_manager
        command, _ = mcp_manager._builtin_command("bio-struct")
        return command[0], command[1:]
    if getattr(sys, "frozen", False):
        return sys.executable, ["--mcp-tools" if tools else "--mcp-bio"]
    return sys.executable, [str(Path(__file__).resolve().parent / ("bio_tools_mcp.py" if tools else "bio_mcp.py"))]


def _ensure_dsh_bio_mcp(home: Path) -> None:
    """Append our bioinformatics MCP server to the isolated DSH config."""
    path = home / "cordis.patch.yml"
    try:
        text = path.read_text(encoding="utf-8") if path.exists() else ""
    except OSError:
        text = ""
    text = re.sub(
        r"# >>> ycfs-managed-bio-mcp >>>.*?# <<< ycfs-managed-bio-mcp <<<\s*",
        "",
        text,
        flags=re.S,
    )
    cmd, args = _mcp_stdio_command()
    block = (
        "# >>> ycfs-managed-bio-mcp >>>\n"
        "- insert:\n"
        "    - id: ycfs-bio-mcp\n"
        "      name: '@deepseek-ai/dsh-mcp-client'\n"
        "      config:\n"
        "        serverName: bio\n"
        "        transport: stdio\n"
        f"        command: {json.dumps(cmd)}\n"
        f"        args: {json.dumps(args)}\n"
        f"        env: {json.dumps({'YCFS_DATA_DIR': str(config.DATA_DIR)})}\n"
        "# <<< ycfs-managed-bio-mcp <<<\n"
    )
    tools_cmd, tools_args = _mcp_stdio_command(True)
    block = block.replace("# <<< ycfs-managed-bio-mcp <<<", "    - id: ycfs-bio-tools-mcp\n      name: '@deepseek-ai/dsh-mcp-client'\n      config:\n        serverName: bio-tools\n        transport: stdio\n        command: " + json.dumps(tools_cmd) + "\n        args: " + json.dumps(tools_args) + "\n# <<< ycfs-managed-bio-mcp <<<")
    block = block.replace('# <<< ycfs-managed-bio-mcp <<<', '        env: ' + json.dumps({'YCFS_DATA_DIR':str(config.DATA_DIR)}) + '\n# <<< ycfs-managed-bio-mcp <<<')
    struct_cmd, struct_args = _mcp_stdio_command(struct=True)
    struct_block = ("    - id: ycfs-bio-struct-mcp\n      name: '@deepseek-ai/dsh-mcp-client'\n      config:\n        serverName: bio-struct\n        transport: stdio\n        command: " + json.dumps(struct_cmd) + "\n        args: " + json.dumps(struct_args) + "\n        env: " + json.dumps({'YCFS_DATA_DIR':str(config.DATA_DIR)}) + "\n")
    block = block.replace('# <<< ycfs-managed-bio-mcp <<<', struct_block + '# <<< ycfs-managed-bio-mcp <<<')
    try:
        path.write_text(text.rstrip() + "\n" + block, encoding="utf-8")
    except OSError:
        pass


def _ensure_claude_mcp_config() -> Path:
    """Write the MCP config that Claude Code should load for our bio server."""
    path = config.DATA_DIR / "mcp-claude.json"
    cmd, args = _mcp_stdio_command()
    try:
        tools_cmd, tools_args = _mcp_stdio_command(True)
        data = {"mcpServers": {"bio": {"command": cmd, "args": args}, "bio-tools": {"command":tools_cmd,"args":tools_args}}}
        struct_cmd, struct_args = _mcp_stdio_command(struct=True)
        data['mcpServers']['bio-struct'] = {'command':struct_cmd, 'args':struct_args}
        for server in data['mcpServers'].values():
            server['env'] = {'YCFS_DATA_DIR':str(config.DATA_DIR)}
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass
    return path


def _prepare_dsh_home() -> Path:
    home = Path(os.environ.get("YCFS_AGENT_DSH_HOME", str(config.DATA_DIR / "agent-dsh-home"))).resolve()
    home.mkdir(parents=True, exist_ok=True)
    _bootstrap_dsh_home(home)
    _sanitize_dsh_patch(home / "cordis.patch.yml")
    _sanitize_dsh_patch(home / "profiles" / "headless" / "cordis.patch.yml")
    _ensure_dsh_bio_mcp(home)
    return home


def _env_for(agent_id: str) -> dict:
    env = os.environ.copy()
    for key in ("BIO_BRIDGE_TOKEN", "GITHUB_CLIENT_SECRET", "GH_TOKEN", "GITHUB_TOKEN", "PUBMED_API_KEY"):
        env.pop(key, None)
    if agent_id == "dsh":
        home = _prepare_dsh_home()
        env["DSH_HOME"] = str(home)
        env["DSH_CUSTOMER_HOME"] = str(home)
        env.pop("YCFS_ENABLE_LOCAL_EXECUTION", None)
    return env


def _command(agent_id: str, prompt: str, spec=None) -> list[str] | None:
    r = spec if spec is not None else _resolve(agent_id)
    if not r or not r["available"]:
        return None
    args = list(r["args"])
    if agent_id == "claude":
        args += ["--mcp-config", str(_ensure_claude_mcp_config())]
    if agent_id == "openclaw":
        from uuid import uuid4
        args += ["--session-id", str(uuid4()), "--message"]
    mode = r.get("stdin")
    if mode == "dash":
        args.append("-")
    elif mode is None:
        args.append(prompt)
    return [*r["prefix"], *args]


async def _drain(stream) -> str:
    parts: list[str] = []
    while True:
        line = await stream.readline()
        if not line:
            break
        parts.append(line.decode("utf-8", errors="replace"))
    return "".join(parts)


async def _kill_tree(proc) -> None:
    """Kill the wrapper and any grandchildren holding our pipes open."""
    if os.name == "nt":
        try:
            helper = await asyncio.create_subprocess_exec(
                "taskkill", "/F", "/T", "/PID", str(proc.pid),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.wait_for(helper.wait(), timeout=5)
        except Exception:
            pass
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except Exception:
            pass
    try:
        proc.kill()
    except ProcessLookupError:
        pass


async def stream_agent(agent_id: str, prompt: str, cwd: Path, timeout: int = 300, extra_env: dict | None = None) -> AsyncIterator[dict]:
    spec = _resolve(agent_id) or {}
    cmd = _command(agent_id, prompt, spec)
    if not cmd:
        yield {"type": "error", "data": f"Agent 不可用: {agent_id}"}
        return
    use_stdin = spec.get("stdin") in ("dash", "pipe")
    cwd.mkdir(parents=True, exist_ok=True)
    new_session = os.name != "nt"
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(cwd),
            env={**_env_for(agent_id), **(extra_env or {})},
            stdin=asyncio.subprocess.PIPE if use_stdin else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=new_session,
        )
    except (OSError, ValueError) as exc:
        yield {"type": "error", "data": f"{agent_id} 启动失败，请检查程序路径和启动参数（{type(exc).__name__}）"}
        yield {"type": "done", "data": {"exit_code": None}}
        return
    if use_stdin and proc.stdin is not None:
        try:
            proc.stdin.write(prompt.encode("utf-8"))
            await proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            try:
                proc.stdin.close()
            except (BrokenPipeError, ConnectionResetError):
                pass
    err_task = asyncio.create_task(_drain(proc.stderr))
    started = time.perf_counter()
    error = None
    err_text = ""
    structured = agent_id in ('dsh', 'codex', 'claude')
    decoder = EventDecoder(agent_id)
    utf8 = codecs.getincrementaldecoder('utf-8')(errors='replace')
    pending = ''
    try:
        try:
            async with asyncio.timeout(timeout):
                while True:
                    chunk = await proc.stdout.read(4096)
                    if not chunk:
                        break
                    text = utf8.decode(chunk)
                    if structured:
                        pending += text
                        while '\n' in pending:
                            line, pending = pending.split('\n', 1)
                            for event in decoder.decode(line):
                                yield event
                        if len(pending) > 8 * 1024 * 1024:
                            raise ValueError('Agent event exceeds 8 MiB')
                    elif text:
                        yield {"type": "content", "data": text}
                tail = utf8.decode(b'', final=True)
                if structured:
                    if pending or tail:
                        for event in decoder.decode(pending + tail):
                            yield event
                elif tail:
                    yield {'type': 'content', 'data': tail}
                code = await proc.wait()
        except TimeoutError:
            error = f"Agent 超时（{timeout}s）"
            await _kill_tree(proc)
            try:
                code = await asyncio.wait_for(proc.wait(), timeout=5)
            except TimeoutError:
                code = None
            yield {"type": "error", "data": error}
        except (asyncio.CancelledError, GeneratorExit):
            await _kill_tree(proc)
            raise
        except Exception:
            await _kill_tree(proc)
            raise
    finally:
        try:
            err_text = await asyncio.wait_for(err_task, timeout=2)
        except (TimeoutError, asyncio.CancelledError):
            err_task.cancel()
            err_text = ""
    if error is None and code != 0:
        tail = [ln.strip() for ln in err_text.splitlines() if ln.strip()]
        error = f'Agent 退出失败（exit={code}），请检查本机运行记录。' if structured else (tail[-1][-600:] if tail else f'Agent 退出失败（exit={code}）')
        if agent_id == 'qoder' and any(s in err_text.lower() for s in ('auth', 'login', 'sign in')):
            error = "Qoder 鉴权失败，请在本机运行 qoder login 后重试。"
        yield {"type": "error", "data": error}
    yield {"type": "done", "data": {"exit_code": code, "duration_ms": int((time.perf_counter() - started) * 1000)}}


async def run_agent(agent_id: str, prompt: str, cwd: Path, timeout: int = 300) -> dict:
    parts: list[str] = []
    exit_code = None
    error = None
    async for ev in stream_agent(agent_id, prompt, cwd, timeout=timeout):
        if ev["type"] == "content":
            parts.append(ev["data"])
        elif ev["type"] == "error":
            error = ev["data"]
        elif ev["type"] == "done":
            exit_code = ev["data"].get("exit_code")
    output = "".join(parts)
    if error is None and exit_code != 0:
        tail = [ln.strip() for ln in output.splitlines() if ln.strip()]
        if tail:
            error = tail[-1][-400:]
    return {
        "agent": agent_id,
        "label": definitions().get(agent_id, {}).get("label", agent_id),
        "ok": error is None and exit_code == 0,
        "exit_code": exit_code,
        "error": error,
        "output": output[-50000:],
    }
