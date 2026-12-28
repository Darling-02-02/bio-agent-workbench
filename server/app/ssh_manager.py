"""SSH host discovery, connection testing and remote command execution.

Uses the system OpenSSH client (``ssh`` / ``ssh.exe``), so keys, ssh-agent and
``~/.ssh/config`` already configured by the user keep working. Secrets are never
stored or typed into the workbench: password prompts are disabled (BatchMode).
"""

import asyncio
import hashlib
from datetime import datetime, timezone
import os
import re
import shutil
import signal
import shlex
import json
import subprocess
import time
from pathlib import Path

SSH_CONFIG = Path.home() / ".ssh" / "config"


def validate_path(value, allow_empty=False):
    value = str(value)
    if (not value and not allow_empty) or value.startswith('-') or re.search(r'[\x00-\x1f\x7f`$;&|<>\"\'{}()*?!]', value):
        raise ValueError('Unsafe SSH value or path')
    return value


def remote_shell_path(value):
    validate_path(value)
    if value == '~':
        return '"$HOME"'
    if value.startswith('~/'):
        return '"$HOME"/' + shlex.quote(value[2:])
    return shlex.quote(value)


def update_host(conn, host_id, payload):
    host = find_host(conn, host_id)
    if not host:
        raise KeyError('SSH host not found')
    if host['source'] != 'manual':
        raise ValueError('SSH config entries are read-only; edit ~/.ssh/config')
    data = _validate_host_payload({**host, **payload})
    conn.execute('UPDATE ssh_hosts SET ' + ','.join(k+'=?' for k in data) + ' WHERE id=?', [*data.values(), host_id])
    conn.commit()
    return find_host(conn, host_id)


def require_host(conn, host_id):
    host = find_host(conn, host_id)
    if not host:
        raise KeyError('SSH host not found')
    return host


BIO_PROGRAMS = 'python3 Rscript java conda mamba samtools bcftools bedtools blastn blastp diamond seqkit fastp hisat2 STAR bowtie2 bwa salmon featureCounts macs2 iqtree mafft hmmer nextflow snakemake'.split()


async def probe_host(conn, host_id):
    host = require_host(conn, host_id)
    # Tagged sections avoid depending on Python being installed remotely.
    commands = {'hostname': 'hostname', 'os': 'uname -srm', 'cpu': 'nproc',
                'memory': 'free -h 2>/dev/null || cat /proc/meminfo', 'disk': 'df -h ~',
                'gpu': 'command -v nvidia-smi >/dev/null && nvidia-smi --query-gpu=name,memory.total --format=csv,noheader',
                'conda_envs': 'command -v conda >/dev/null && conda env list',
                'tbtools_jars': 'find "$HOME" -maxdepth 2 -type f -iname "TBtools*.jar" 2>/dev/null | head -40'}
    script = '\n'.join('printf "\\n__YCFS_'+key+'__\\n"; '+cmd+'; true' for key, cmd in commands.items())
    script += '\nprintf "\\n__YCFS_tools__\\n"\n'
    script += '\n'.join('p=$(command -v '+name+' 2>/dev/null || true); printf "'+name+'\\t%s\\n" "$p"' for name in BIO_PROGRAMS)
    started = time.perf_counter()
    res = await _run(build_command(host, script, use_environment=False), 30)
    sections = {}
    key = None
    for line in res['stdout'].splitlines():
        m = re.fullmatch(r'__YCFS_(\w+)__', line)
        if m:
            key = m[1]; sections[key] = []
        elif key:
            sections[key].append(line)
    values = {k: '\n'.join(v).strip() for k, v in sections.items()}
    tools = []
    for line in sections.get('tools', []):
        name, _, path = line.partition('\t')
        if name in BIO_PROGRAMS:
            tools.append({'name': name, 'available': bool(path.strip()), 'path': path.strip()})
    envs = [ln.split()[0] for ln in sections.get('conda_envs', []) if ln.strip() and not ln.startswith('#')]
    return {'ok': res['exit_code'] == 0 and not res['timed_out'] and bool(sections), 'host_id': host_id,
            'target': host.get('alias') or host['host'], 'latency_ms': int((time.perf_counter()-started)*1000),
            'system': {k: values.get(k, '') for k in ('hostname','os','cpu','memory','disk','gpu')},
            'tools': tools, 'conda_envs': envs, 'tbtools_jars': sections.get('tbtools_jars', []), 'raw_error': res['stderr'][-8000:]}


async def list_remote_files(conn, host_id, path='~'):
    host = require_host(conn, host_id)
    path = validate_path(path)
    # GNU find uses NUL delimiters, preserving spaces and newlines in filenames.
    command = 'find ' + remote_shell_path(path) + ' -mindepth 1 -maxdepth 1 -printf "%f\\0%y\\0%s\\0%T@\\0%M\\0"'
    res = await _run(build_command(host, command, use_environment=False), 20)
    fields = res['stdout'].split('\0')
    entries = [{'name': fields[i], 'is_dir': fields[i+1]=='d', 'size': int(fields[i+2]), 'mtime': float(fields[i+3]), 'perms': fields[i+4]} for i in range(0,len(fields)-1,5)]
    return {'ok': res['exit_code']==0 and not res['timed_out'], 'path': path, 'entries': entries, 'error': res['stderr']}


def build_scp_command(host, local_path, remote_path, download=False):
    _validate_host_payload({**host, 'host': host.get('host') or host.get('alias')})
    remote_path = validate_path(remote_path)
    exe = shutil.which('scp')
    if not exe:
        raise RuntimeError('OpenSSH scp is unavailable')
    target = host.get('alias') if host.get('source')=='config' else ((host.get('username')+'@') if host.get('username') else '') + host['host']
    validate_path(target)
    cmd = [exe, *_OPTS]
    if host.get('source') != 'config':
        cmd += ['-P', str(host.get('port') or 22)]
    if host.get('identity_file') and host.get('source')!='config':
        cmd += ['-i', os.path.expanduser(host['identity_file'])]
    remote = target + ':' + remote_path
    local = str(Path(local_path).resolve())
    return cmd + ([remote, local] if download else [local, remote])


async def upload_to_host(conn, host_id, local_path, remote_dir):
    if not Path(local_path).is_file():
        raise ValueError('Local upload file not found')
    remote_dir = validate_path(remote_dir).rstrip('/') + '/'
    res = await _run(build_scp_command(require_host(conn, host_id), local_path, remote_dir), 120)
    return {'ok': res['exit_code']==0 and not res['timed_out'], **res}


async def download_from_host(conn, host_id, remote_path, local_dest):
    res = await _run(build_scp_command(require_host(conn, host_id), local_dest, remote_path, True), 120)
    return {'ok': res['exit_code']==0 and not res['timed_out'], **res}


async def run_code(conn, host_id, code, language, timeout=30, stop=None):
    host = require_host(conn, host_id)
    command = {'python':'python3 -', 'r':'Rscript -', 'bash':'bash -s', 'javascript':'node -', 'js':'node -'}.get(language)
    if not command:
        raise ValueError('Unsupported remote language')
    started = time.perf_counter()
    proc = await asyncio.create_subprocess_exec(*build_command(host, command), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=os.name!='nt')
    io = asyncio.create_task(proc.communicate(code.encode('utf-8')))
    signal_task = asyncio.create_task(stop.wait()) if stop else None
    timed_out = stopped = False
    try:
        done, _ = await asyncio.wait({io, *([signal_task] if signal_task else [])}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        if io not in done:
            stopped = bool(signal_task and signal_task in done); timed_out = not stopped
            _kill_tree(proc)
        out, err = await io
    finally:
        if signal_task: signal_task.cancel()
        if proc.returncode is None: _kill_tree(proc)
    return {'ok': proc.returncode==0 and not (timed_out or stopped), 'exit_code': proc.returncode, 'stdout': out.decode('utf-8',errors='replace')[-20000:], 'stderr': err.decode('utf-8',errors='replace')[-20000:], 'duration_ms': int((time.perf_counter()-started)*1000), 'cwd': host.get('work_dir') or '~', 'timed_out': timed_out, 'stopped': stopped}

_OPTS = [
    "-o", "BatchMode=yes",
    "-o", "ConnectTimeout=8",
    "-o", "StrictHostKeyChecking=accept-new",
]
_PROBE_COMMAND = "echo YCFS_OK && whoami && hostname"


def ssh_path() -> str | None:
    return shutil.which("ssh")


def parse_ssh_config(text: str) -> list[dict]:
    """Extract concrete Host aliases (ignoring wildcard/negated patterns)."""
    hosts: list[dict] = []
    current: list[dict] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = re.split(r"\s+", line, maxsplit=1)
        if len(parts) < 2:
            continue
        key, value = parts[0].lower(), parts[1].strip()
        if key == "host":
            current = []
            for alias in value.split():
                if not alias or any(ch in alias for ch in "*?!"):
                    continue
                entry = {"alias": alias, "hostname": "", "user": "", "port": 22, "identity_file": ""}
                hosts.append(entry)
                current.append(entry)
            continue
        if key == "match":
            current = []
            continue
        for entry in current:
            if key == "hostname":
                entry["hostname"] = value
            elif key == "user":
                entry["user"] = value
            elif key == "port":
                try:
                    entry["port"] = int(value)
                except ValueError:
                    pass
            elif key == "proxyjump":
                entry["proxyjump"] = value
            elif key == "identityfile":
                entry["identity_file"] = os.path.expanduser(value.strip('"'))
    return hosts


def _config_hosts() -> list[dict]:
    if not SSH_CONFIG.is_file():
        return []
    try:
        text = SSH_CONFIG.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out = []
    for h in parse_ssh_config(text):
        alias = h["alias"]
        out.append({
            "id": "ssh-cfg-" + hashlib.sha1(alias.lower().encode("utf-8")).hexdigest()[:10],
            "name": alias,
            "alias": alias,
            "host": h["hostname"] or alias,
            "port": h["port"],
            "username": h["user"],
            "identity_file": h["identity_file"],
            "source": "config", "proxyjump": h.get("proxyjump", ""),
            "work_dir": "", "conda_env": "", "note": "",
        })
    return out


def _manual_hosts(conn) -> list[dict]:
    rows = conn.execute("SELECT * FROM ssh_hosts ORDER BY created_at ASC").fetchall()
    return [
        {
            "id": r["id"],
            "name": r["name"],
            "alias": "",
            "host": r["host"],
            "port": int(r["port"] or 22),
            "username": r["username"] or "",
            "identity_file": r["identity_file"] or "",
            "source": "manual",
            **{k: r[k] for k in ("work_dir", "conda_env", "note")},
            "created_at": r["created_at"],
        }
        for r in rows
    ]


def list_hosts(conn) -> dict:
    ssh = ssh_path()
    config_hosts = _config_hosts()
    manual = _manual_hosts(conn)
    return {
        "available": bool(ssh),
        "ssh_path": ssh or "",
        "config_path": str(SSH_CONFIG),
        "config_exists": SSH_CONFIG.is_file(),
        "config_count": len(config_hosts),
        "hosts": [*manual, *config_hosts],
    }


def find_host(conn, host_id: str) -> dict | None:
    for h in [*_manual_hosts(conn), *_config_hosts()]:
        if h["id"] == host_id:
            return h
    return None


def _validate_host_payload(payload: dict) -> dict:
    name = str(payload.get("name") or "").strip()
    host = str(payload.get("host") or "").strip()
    username = str(payload.get("username") or "").strip()
    identity_file = str(payload.get("identity_file") or "").strip()
    try:
        port = int(payload.get("port") or 22)
    except (TypeError, ValueError):
        port = 0
    if not host:
        raise ValueError("主机地址不能为空")
    if host.startswith("-") or any(ch.isspace() for ch in host):
        raise ValueError("主机地址不合法")
    if port < 1 or port > 65535:
        raise ValueError("端口必须在 1-65535 之间")
    if username.startswith("-") or any(ch.isspace() for ch in username):
        raise ValueError("用户名不合法")
    if identity_file and identity_file.startswith("-"):
        raise ValueError("密钥路径不合法")
    for value in (host, username, identity_file, str(payload.get("work_dir") or "").strip(), str(payload.get("conda_env") or "").strip()):
        validate_path(value, allow_empty=True)
    if not re.fullmatch(r"[A-Za-z0-9_.:@%\[\]-]+", host) or (username and not re.fullmatch(r"[A-Za-z0-9_.-]+", username)):
        raise ValueError("Invalid SSH host or username")
    return {
        **{k: str(payload.get(k) or "").strip() for k in ("work_dir", "conda_env", "note")},
        "name": name or host,
        "host": host,
        "port": port,
        "username": username,
        "identity_file": identity_file,
    }


def add_host(conn, payload: dict) -> dict:
    data = _validate_host_payload(payload)
    hid = "ssh-" + os.urandom(4).hex()
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "INSERT INTO ssh_hosts(id,name,host,port,username,identity_file,created_at,work_dir,conda_env,note) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (hid, data["name"], data["host"], data["port"], data["username"], data["identity_file"], now, data["work_dir"], data["conda_env"], data["note"]),
    )
    conn.commit()
    return {
        **data,
        "id": hid,
        "name": data["name"],
        "alias": "",
        "host": data["host"],
        "port": data["port"],
        "username": data["username"],
        "identity_file": data["identity_file"],
        "source": "manual",
        "created_at": now,
    }


def delete_host(conn, host_id: str) -> bool:
    cur = conn.execute("DELETE FROM ssh_hosts WHERE id=?", (host_id,))
    conn.commit()
    return cur.rowcount > 0


def build_command(host: dict, remote_command: str, use_environment: bool = True) -> list[str]:
    _validate_host_payload({**host, "host": host.get("host") or host.get("alias")})
    if host.get("alias"):
        validate_path(host["alias"])
    if use_environment:
        if host.get("conda_env"):
            remote_command = "conda run --no-capture-output -n " + shlex.quote(host["conda_env"]) + " " + remote_command
        if host.get("work_dir"):
            remote_command = "cd " + remote_shell_path(host["work_dir"]) + " && " + remote_command
    ssh = ssh_path()
    if not ssh:
        raise RuntimeError("未检测到 ssh 客户端（OpenSSH）")
    cmd = [ssh, *_OPTS]
    if host.get("source") == "config" and host.get("alias"):
        target = host["alias"]
    else:
        port = int(host.get("port") or 22)
        if port != 22:
            cmd += ["-p", str(port)]
        identity = str(host.get("identity_file") or "").strip()
        if identity:
            cmd += ["-i", os.path.expanduser(identity)]
        username = str(host.get("username") or "").strip()
        address = str(host.get("host") or "").strip()
        target = f"{username}@{address}" if username else address
    cmd.append(target)
    cmd.append(remote_command)
    return cmd


def _kill_tree(proc) -> None:
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=5)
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


async def _run(cmd: list[str], timeout: int) -> dict:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=(os.name != "nt"),
    )
    out_task = asyncio.create_task(proc.stdout.read())
    err_task = asyncio.create_task(proc.stderr.read())
    timed_out = False
    try:
        async with asyncio.timeout(timeout):
            code = await proc.wait()
    except TimeoutError:
        timed_out = True
        _kill_tree(proc)
        try:
            code = await asyncio.wait_for(proc.wait(), timeout=5)
        except TimeoutError:
            code = None
    out = b""
    err = b""
    for task, target in ((out_task, "out"), (err_task, "err")):
        try:
            data = await asyncio.wait_for(task, timeout=2)
        except (TimeoutError, asyncio.CancelledError):
            task.cancel()
            data = b""
        if target == "out":
            out = data
        else:
            err = data
    return {
        "exit_code": code,
        "stdout": out.decode("utf-8", errors="replace"),
        "stderr": err.decode("utf-8", errors="replace"),
        "timed_out": timed_out,
    }


async def test_host(conn, host_id: str) -> dict:
    host = find_host(conn, host_id)
    if not host:
        raise KeyError("SSH 主机不存在")
    cmd = build_command(host, _PROBE_COMMAND)
    started = time.perf_counter()
    res = await _run(cmd, timeout=15)
    latency = int((time.perf_counter() - started) * 1000)
    stdout = res["stdout"].strip()
    stderr = res["stderr"].strip()
    ok = (not res["timed_out"]) and res["exit_code"] == 0 and "YCFS_OK" in stdout
    error = ""
    if not ok:
        if res["timed_out"]:
            error = "连接超时（15s）"
        else:
            lines = [ln.strip() for ln in (stderr or stdout).splitlines() if ln.strip()]
            error = lines[-1][-500:] if lines else f"ssh 退出码 {res['exit_code']}"
    return {
        "ok": ok,
        "host_id": host_id,
        "target": host.get("alias") or (f"{host.get('username')}@{host.get('host')}" if host.get("username") else host.get("host")),
        "exit_code": res["exit_code"],
        "latency_ms": latency,
        "output": stdout[-4000:],
        "error": error,
    }


async def exec_host(conn, host_id: str, command: str, timeout: int = 60) -> dict:
    host = find_host(conn, host_id)
    if not host:
        raise KeyError("SSH 主机不存在")
    command = (command or "").strip()
    if not command:
        raise ValueError("远程命令不能为空")
    timeout = max(5, min(int(timeout or 60), 300))
    cmd = build_command(host, command)
    started = time.perf_counter()
    res = await _run(cmd, timeout=timeout)
    latency = int((time.perf_counter() - started) * 1000)
    return {
        "ok": (not res["timed_out"]) and res["exit_code"] == 0,
        "host_id": host_id,
        "target": host.get("alias") or (f"{host.get('username')}@{host.get('host')}" if host.get("username") else host.get("host")),
        "exit_code": res["exit_code"],
        "stdout": res["stdout"][-30000:],
        "stderr": res["stderr"][-8000:],
        "timed_out": res["timed_out"],
        "duration_ms": latency,
    }
