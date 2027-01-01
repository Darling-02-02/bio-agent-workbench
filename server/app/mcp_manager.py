"""MCP (Model Context Protocol) client manager.

Spawns the bundled bioinformatics MCP server over stdio and, optionally, any
external stdio MCP servers listed in ``<data>/mcp-servers.json``:

    [
      {"id": "my-server", "name": "My MCP", "command": "npx", "args": ["-y", "some-mcp"], "env": {}}
    ]

The workbench uses the same protocol an agent would: initialize, tools/list,
tools/call (JSON-RPC 2.0 over newline-delimited stdio).
"""

import asyncio
import json
import os
import shutil
import sys
import re
from pathlib import Path

from . import config

BUILTIN_ID = "bio"
BUILTIN_NAME = "生信数据库 · bioinfo"
BUILTIN_DESC = (
    "PubMed / GEO / Ensembl / MyGene / UniProt / PDB / AlphaFold / KEGG / Reactome / "
    "STRING / g:Profiler / ClinicalTrials / Europe PMC / InterPro"
)

_sessions: dict[str, "McpSession"] = {}
_locks: dict[str, asyncio.Lock] = {}
_last_errors: dict[str, str] = {}
_atexit_done = False


def _write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(path)


def add_external_server(payload):
    sid = str(payload.get('id') or '')
    if sid in ('bio','bio-tools','bio-struct') or not re.fullmatch(r'[A-Za-z0-9_-]+',sid):
        raise ValueError('Invalid or reserved MCP server id')
    if not isinstance(payload.get('command'),str) or not payload['command'].strip() or '\x00' in payload['command']:
        raise ValueError('command is required')
    if not isinstance(payload.get('args',[]),list) or not all(isinstance(v,str) for v in payload.get('args',[])):
        raise ValueError('args must be a list of strings')
    if not isinstance(payload.get('env',{}),dict): raise ValueError('env must be an object')
    item={k:payload[k] for k in ('id','name','description','command','args','env') if k in payload}
    servers=[s for s in _external_servers() if s['id']!=sid]+[item]
    _write_json(Path(os.environ.get('YCFS_MCP_CONFIG',str(config.DATA_DIR/'mcp-servers.json'))),servers)
    return item


def delete_external_server(server_id):
    if server_id in ('bio','bio-tools','bio-struct'): raise ValueError('Cannot delete builtin MCP server')
    servers=_external_servers(); kept=[s for s in servers if s['id']!=server_id]
    if len(servers)==len(kept): raise KeyError('MCP server not found')
    _write_json(Path(os.environ.get('YCFS_MCP_CONFIG',str(config.DATA_DIR/'mcp-servers.json'))),kept)


def get_bio_tools_config():
    path=config.DATA_DIR/'bio-tools-config.json'
    try: data=json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError): data={}
    if not isinstance(data,dict): data={}
    return {'tbtools_jar':data.get('tbtools_jar',''), 'java_path':data.get('java_path',''), 'pymol_path':data.get('pymol_path',''), 'vina_path':data.get('vina_path',''), 'extra_bio_dirs':data.get('extra_bio_dirs',[])}


def save_bio_tools_config(payload):
    data={**get_bio_tools_config(),**{k:payload[k] for k in ('tbtools_jar','java_path','pymol_path','vina_path','extra_bio_dirs') if k in payload}}
    for key in ('tbtools_jar','java_path','pymol_path','vina_path'):
        if not isinstance(data[key],str) or '\x00' in data[key] or data[key].startswith('-'): raise ValueError('Invalid '+key)
        if data[key]: data[key]=str(Path(data[key]).expanduser().resolve())
    if not isinstance(data['extra_bio_dirs'],list) or not all(isinstance(p,str) and '\x00' not in p for p in data['extra_bio_dirs']): raise ValueError('extra_bio_dirs must be a list of paths')
    _write_json(config.DATA_DIR/'bio-tools-config.json',data)
    return data


def client_configs():
    servers={}
    for sid in ('bio','bio-tools','bio-struct'):
        command,env=_builtin_command(sid)
        servers[sid]={'command':command[0],'args':command[1:],'env':{**env,'YCFS_DATA_DIR':str(config.DATA_DIR)}}
    claude=json.dumps({'mcpServers':servers},ensure_ascii=False,indent=2)
    codex='\n'.join('[mcp_servers.'+sid+']\ncommand = '+json.dumps(s['command'])+'\nargs = '+json.dumps(s['args'])+'\n[mcp_servers.'+sid+'.env]\n'+ '\n'.join(k+' = '+json.dumps(v) for k,v in s['env'].items()) for sid,s in servers.items())
    dsh='- insert:\n'+''.join('    - id: ycfs-'+sid+'-mcp\n      name: "@deepseek-ai/dsh-mcp-client"\n      config:\n        serverName: '+sid+'\n        transport: stdio\n        command: '+json.dumps(s['command'])+'\n        args: '+json.dumps(s['args'])+'\n        env: '+json.dumps(s['env'])+'\n' for sid,s in servers.items())
    return {'claude_code':claude,'cursor':claude,'codex':codex,'dsh':dsh}


def _register_atexit() -> None:
    global _atexit_done
    if _atexit_done:
        return
    _atexit_done = True

    def _cleanup():
        for s in list(_sessions.values()):
            try:
                s.proc.terminate()
            except Exception:
                pass

    import atexit

    atexit.register(_cleanup)


def _external_servers() -> list[dict]:
    path = Path(os.environ.get("YCFS_MCP_CONFIG", str(config.DATA_DIR / "mcp-servers.json")))
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    out = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict) or not item.get("id") or not item.get("command"):
            continue
        sid = str(item["id"]).strip()
        if sid in (BUILTIN_ID, "bio-tools", "bio-struct"):
            continue
        args = item.get("args") or []
        out.append(
            {
                "id": sid,
                "name": str(item.get("name") or sid),
                "description": str(item.get("description") or ""),
                "builtin": False,
                "command": str(item["command"]),
                "args": [str(a) for a in args] if isinstance(args, list) else [str(args)],
                "env": {str(k): str(v) for k, v in (item.get("env") or {}).items()},
            }
        )
    return out


def all_servers() -> list[dict]:
    return [
        {
            "id": BUILTIN_ID,
            "name": BUILTIN_NAME,
            "description": BUILTIN_DESC,
            "builtin": True,
            "command": "",
            "args": [],
            "env": {},
        },
        {"id":"bio-tools", "name":"生信软件 · TBtools & BioCLI", "description":"TBtools and offline bioinformatics", "builtin":True,"command":"","args":[],"env":{}},
        {"id":"bio-struct", "name":"结构生物 · PyMOL & 分子分析", "description":"PyMOL / ChimeraX / PDB 3D 接触与对接盒 / 蛋白理化 / 引物 / VCF / MSA / 离线富集", "builtin":True,"command":"","args":[],"env":{}},
        *_external_servers(),
    ]


BUILTIN_IDS = ("bio", "bio-tools", "bio-struct")

# Local runtimes that curated presets may rely on. ``install_url`` points at
# the official installation instructions so the UI can offer a jump link.
RUNTIME_INFO = {
    "npx": {
        "name": "npx",
        "label": "npx (Node.js)",
        "install_url": "https://nodejs.org/en/download",
        "install_hint": "安装 Node.js LTS 后自动包含 npx",
        "candidates": ("npx", "npx.cmd"),
    },
    "node": {
        "name": "node",
        "label": "node",
        "install_url": "https://nodejs.org/en/download",
        "install_hint": "安装 Node.js LTS",
        "candidates": ("node", "node.exe"),
    },
    "uvx": {
        "name": "uvx",
        "label": "uvx (uv)",
        "install_url": "https://docs.astral.sh/uv/getting-started/installation/",
        "install_hint": "安装 uv 后自动包含 uvx",
        "candidates": ("uvx", "uvx.exe"),
    },
    "uv": {
        "name": "uv",
        "label": "uv",
        "install_url": "https://docs.astral.sh/uv/getting-started/installation/",
        "install_hint": "安装 uv",
        "candidates": ("uv", "uv.exe"),
    },
    "python": {
        "name": "python",
        "label": "python",
        "install_url": "https://www.python.org/downloads/",
        "install_hint": "安装 Python 3",
        "candidates": ("python", "python3", "python.exe"),
    },
}

# Curated, official, widely-used public MCP servers. ``command`` and ``args``
# are fixed here; installation never accepts a command from the client.
# ``{workspaces_dir}`` is resolved at scan/install time.
MCP_PRESETS = [
    {
        "id": "filesystem",
        "name": "本地文件工作区",
        "description": "让 Agent 在受控目录内读写本地工作区文件，无需手工编辑 JSON。",
        "runtime": "npx",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-filesystem", "{workspaces_dir}"],
        "env": {},
        "optional_env": [],
        "doc_url": "https://github.com/modelcontextprotocol/servers/tree/main/src/filesystem",
    },
    {
        "id": "fetch",
        "name": "网页与 API 文档抓取",
        "description": "抓取网页并转换为 Markdown，方便查阅论文页面、数据库文档与 API 说明。",
        "runtime": "uvx",
        "command": "uvx",
        "args": ["mcp-server-fetch"],
        "env": {},
        "optional_env": [],
        "doc_url": "https://github.com/modelcontextprotocol/servers/tree/main/src/fetch",
    },
    {
        "id": "github",
        "name": "GitHub 仓库检索",
        "description": "检索 GitHub 仓库、Issue 与 PR，可选配置个人访问令牌访问私有内容。",
        "runtime": "npx",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-github"],
        "env": {},
        "optional_env": ["GITHUB_PERSONAL_ACCESS_TOKEN"],
        "doc_url": "https://github.com/modelcontextprotocol/servers/tree/main/src/github",
    },
    {
        "id": "memory",
        "name": "长期科研记忆图谱",
        "description": "以知识图谱形式保存长期科研记忆，跨会话复用实验结论与研究偏好。",
        "runtime": "npx",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-memory"],
        "env": {},
        "optional_env": [],
        "doc_url": "https://github.com/modelcontextprotocol/servers/tree/main/src/memory",
    },
    {
        "id": "sequential-thinking",
        "name": "分步推理与实验规划",
        "description": "通过可回溯的分步思考，辅助拆解复杂实验设计、排错流程与分析计划。",
        "runtime": "npx",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-sequential-thinking"],
        "env": {},
        "optional_env": [],
        "doc_url": "https://github.com/modelcontextprotocol/servers/tree/main/src/sequentialthinking",
    },
]


def _runtime_status(name: str) -> dict:
    info = RUNTIME_INFO.get(name) or {
        "name": name,
        "label": name,
        "install_url": "",
        "install_hint": "",
        "candidates": (name,),
    }
    path = ""
    for candidate in info["candidates"]:
        found = shutil.which(candidate)
        if found:
            path = found
            break
    if not path and name == "python":
        # The workbench itself runs on Python, so this interpreter is usable.
        path = sys.executable or ""
    return {
        "name": info["name"],
        "label": info["label"],
        "available": bool(path),
        "path": path,
        "install_url": info["install_url"],
        "install_hint": info["install_hint"],
    }


def _resolve_preset_args(preset: dict) -> list[str]:
    return [
        str(a).replace("{workspaces_dir}", str(config.WORKSPACES_DIR))
        for a in preset.get("args", [])
    ]


def _preset_public(preset: dict, runtimes: dict, configured_ids: set[str]) -> dict:
    runtime = _runtime_status(preset["runtime"]) if preset["runtime"] not in runtimes else runtimes[preset["runtime"]]
    available = bool(runtime.get("available"))
    if preset["id"] in configured_ids:
        status = "configured"
    elif available:
        status = "ready"
    else:
        status = "missing_runtime"
    return {
        "id": preset["id"],
        "name": preset["name"],
        "description": preset["description"],
        "runtime": preset["runtime"],
        "runtime_available": available,
        "configured": preset["id"] in configured_ids,
        "status": status,
        "install_url": runtime.get("install_url", ""),
        "doc_url": preset.get("doc_url", ""),
        "optional_env": list(preset.get("optional_env") or []),
        "command": preset["command"],
        "args": _resolve_preset_args(preset),
    }


def scan_mcp_environment() -> dict:
    """Read-only environment scan for the curated MCP presets.

    Only checks runtime presence via ``shutil.which`` and reads the configured
    server list; never spawns a subprocess or writes to disk.
    """
    runtimes = {name: _runtime_status(name) for name in RUNTIME_INFO}
    builtin_servers = [sid for sid in BUILTIN_IDS if any(s["id"] == sid for s in all_servers())]
    external_servers = [s["id"] for s in _external_servers()]
    configured_ids = [*builtin_servers, *external_servers]
    configured_set = set(configured_ids)
    presets = [_preset_public(p, runtimes, configured_set) for p in MCP_PRESETS]
    return {
        "presets": presets,
        "runtimes": runtimes,
        "configured_ids": configured_ids,
        "builtin_servers": builtin_servers,
        "external_servers": external_servers,
    }


def install_and_configure_preset(preset_id, args_override=None, env_override=None) -> dict:
    """Register a curated preset in ``mcp-servers.json``.

    ``preset_id`` is validated strictly against :data:`MCP_PRESETS`; the
    command always comes from the preset definition and is executed later via
    ``create_subprocess_exec`` (never a shell). Existing servers are preserved.
    """
    preset = next((p for p in MCP_PRESETS if p["id"] == preset_id), None)
    if not preset:
        raise ValueError(f"Unknown MCP preset: {preset_id}")
    if args_override is not None:
        if not isinstance(args_override, list) or not all(
            isinstance(a, str) and "\x00" not in a for a in args_override
        ):
            raise ValueError("args_override must be a list of strings")
    if env_override is not None:
        if not isinstance(env_override, dict):
            raise ValueError("env_override must be an object")
        for key, value in env_override.items():
            if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
                raise ValueError("Invalid environment variable name")
            if not isinstance(value, str) or "\x00" in value:
                raise ValueError("Invalid environment variable value")
    runtime = _runtime_status(preset["runtime"])
    if not runtime["available"]:
        return {
            "ok": False,
            "preset_id": preset["id"],
            "error": "missing_runtime",
            "missing_runtime": preset["runtime"],
            "install_url": runtime["install_url"],
            "message": f"未检测到运行环境 {preset['runtime']}，请先安装后再一键接入。",
        }
    if os.environ.get("YCFS_ENABLE_LOCAL_EXECUTION") != "1":
        return {
            "ok": False,
            "preset_id": preset["id"],
            "error": "local_execution_disabled",
            "message": "本机执行默认关闭，无法写入 MCP 服务器配置。",
        }
    args = list(args_override) if args_override is not None else _resolve_preset_args(preset)
    env = {str(k): str(v) for k, v in (preset.get("env") or {}).items()}
    if env_override:
        env.update({str(k): str(v) for k, v in env_override.items()})
    payload = {
        "id": preset["id"],
        "name": preset["name"],
        "description": preset["description"],
        "command": preset["command"],
        "args": args,
        "env": env,
    }
    server = add_external_server(payload)
    return {
        "ok": True,
        "preset_id": preset["id"],
        "server": server,
        "needs_refresh": True,
    }


def _builtin_command(server_id="bio") -> tuple[list[str], dict]:
    if getattr(sys, "frozen", False):
        return [sys.executable, {"bio":"--mcp-bio", "bio-tools":"--mcp-tools", "bio-struct":"--mcp-struct"}[server_id]], {}
    script = Path(__file__).resolve().parent / {"bio":"bio_mcp.py", "bio-tools":"bio_tools_mcp.py", "bio-struct":"bio_struct_mcp.py"}[server_id]
    env = {"PYTHONPATH": str(Path(__file__).resolve().parent.parent)}
    return [sys.executable, str(script)], env


class McpSession:
    def __init__(self, spec: dict):
        self.spec = spec
        self.id = spec["id"]
        self.proc: asyncio.subprocess.Process | None = None
        self.tools: list[dict] = []
        self._next_id = 0
        self._stderr: list[str] = []

    async def _drain_stderr(self) -> None:
        try:
            while True:
                line = await self.proc.stderr.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").rstrip()
                if text:
                    self._stderr.append(text)
                    self._stderr = self._stderr[-50:]
        except Exception:
            pass

    def alive(self) -> bool:
        return bool(self.proc and self.proc.returncode is None)

    async def start(self) -> None:
        spec = self.spec
        if spec.get("builtin"):
            cmd, extra_env = _builtin_command(spec["id"])
        else:
            cmd = [spec["command"], *spec.get("args", [])]
            extra_env = {}
        env = os.environ.copy()
        env.update(spec.get("env") or {})
        env.update(extra_env or {})
        env["YCFS_DATA_DIR"] = str(config.DATA_DIR)
        self.proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        asyncio.create_task(self._drain_stderr())
        init = await self.request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "ycfs-workbench", "version": config.APP_VERSION},
            },
            timeout=20,
        )
        await self._write({"jsonrpc": "2.0", "method": "notifications/initialized"})
        if not init:
            raise RuntimeError("MCP initialize returned no result")
        listing = await self.request("tools/list", {}, timeout=20)
        self.tools = list((listing or {}).get("tools") or [])

    async def _write(self, payload: dict) -> None:
        if not self.proc or not self.proc.stdin:
            raise RuntimeError("MCP server is not running")
        self.proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
        await self.proc.stdin.drain()

    async def request(self, method: str, params: dict, timeout: float = 30) -> dict | None:
        if not self.alive():
            raise RuntimeError("MCP server is not running")
        self._next_id += 1
        rid = self._next_id
        await self._write({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        deadline = asyncio.get_event_loop().time() + timeout
        while True:
            remaining = deadline - asyncio.get_event_loop().time()
            if remaining <= 0:
                raise TimeoutError(f"MCP request timed out: {method}")
            line = await asyncio.wait_for(self.proc.stdout.readline(), timeout=remaining)
            if not line:
                err = " | ".join(self._stderr[-3:]) if self._stderr else ""
                raise RuntimeError(f"MCP server exited ({self.proc.returncode}) {err}".strip())
            try:
                msg = json.loads(line.decode("utf-8", errors="replace"))
            except Exception:
                continue
            if msg.get("id") == rid:
                if "error" in msg:
                    raise RuntimeError(str(msg["error"].get("message") or msg["error"]))
                return msg.get("result")

    async def call_tool(self, name: str, arguments: dict) -> dict:
        result = await self.request("tools/call", {"name": name, "arguments": arguments}, timeout=130 if self.id == "bio-struct" and name == "pymol_run" else 60)
        content = (result or {}).get("content") or []
        texts = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"]
        text = "\n".join(texts)
        return {"ok": not bool((result or {}).get("isError")), "text": text[:30000], "is_error": bool((result or {}).get("isError"))}

    async def close(self) -> None:
        try:
            if self.proc and self.proc.returncode is None:
                self.proc.terminate()
                try:
                    await asyncio.wait_for(self.proc.wait(), timeout=3)
                except Exception:
                    self.proc.kill()
        except Exception:
            pass


async def _get_session(server_id: str) -> McpSession:
    lock = _locks.setdefault(server_id, asyncio.Lock())
    async with lock:
        sess = _sessions.get(server_id)
        if sess and sess.alive():
            return sess
        spec = next((s for s in all_servers() if s["id"] == server_id), None)
        if not spec:
            raise KeyError(f"未知 MCP 服务器: {server_id}")
        _register_atexit()
        sess = McpSession(spec)
        try:
            await sess.start()
        except Exception as e:
            _last_errors[server_id] = str(e)
            await sess.close()
            raise
        _sessions[server_id] = sess
        _last_errors.pop(server_id, None)
        return sess


async def list_servers(with_tools: bool = True) -> list[dict]:
    out = []
    for spec in all_servers():
        item = {
            "id": spec["id"],
            "name": spec["name"],
            "description": spec["description"],
            "builtin": spec["builtin"],
            "status": "stopped",
            "error": _last_errors.get(spec["id"], ""),
            "tools": 0,
        }
        sess = _sessions.get(spec["id"])
        if sess and sess.alive():
            item["status"] = "ready"
            item["tools"] = len(sess.tools)
        elif with_tools:
            try:
                sess = await _get_session(spec["id"])
                item["status"] = "ready"
                item["tools"] = len(sess.tools)
                item["error"] = ""
            except Exception as e:
                item["status"] = "error"
                item["error"] = str(e)[:300]
        out.append(item)
    return out


async def list_tools(server_id: str | None = None) -> list[dict]:
    targets = [s["id"] for s in all_servers() if not server_id or s["id"] == server_id]
    tools: list[dict] = []
    for sid in targets:
        try:
            sess = await _get_session(sid)
        except Exception:
            continue
        for t in sess.tools:
            tools.append(
                {
                    "server": sid,
                    "name": t.get("name", ""),
                    "description": t.get("description", ""),
                    "inputSchema": t.get("inputSchema") or {"type": "object", "properties": {}},
                }
            )
    return tools


async def call_tool(server_id: str, tool: str, arguments: dict) -> dict:
    sess = await _get_session(server_id)
    return await sess.call_tool(tool, arguments or {})


async def refresh(server_id: str | None = None) -> None:
    ids = [server_id] if server_id else list(_sessions.keys())
    for sid in ids:
        sess = _sessions.pop(sid, None)
        if sess:
            await sess.close()
        _last_errors.pop(sid, None)


async def shutdown() -> None:
    for sess in list(_sessions.values()):
        await sess.close()
    _sessions.clear()
