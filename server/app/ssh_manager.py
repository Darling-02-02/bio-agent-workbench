"""SSH host discovery, multi-auth connection testing, file transfer and remote execution.

Supports multiple connection & authentication modes:
- ``config``: auto-discovered from ``~/.ssh/config`` (native OpenSSH)
- ``agent``: local SSH agent / default ``~/.ssh/id_*`` keys (OpenSSH)
- ``key_file``: explicit private key path, with optional encrypted key passphrase
- ``key_text``: pasted PEM / OpenSSH private key content, with optional passphrase
- ``password``: direct username + password (and keyboard-interactive) via Paramiko
- Optional ``proxy_jump`` bastion host (e.g. ``user@bastion:22``) for any manual host

Saved credentials (password / passphrase / pasted private key) are encrypted at rest
using a local Fernet key stored under ``DATA_DIR`` and are NEVER returned in API responses.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import os
import re
import shlex
import shutil
import signal
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from . import config

try:
    import paramiko  # type: ignore
except Exception:  # pragma: no cover - optional fallback
    paramiko = None

try:
    from cryptography.fernet import Fernet  # type: ignore
except Exception:  # pragma: no cover
    Fernet = None

SSH_CONFIG = Path.home() / ".ssh" / "config"
AUTH_TYPES = ("agent", "password", "key_file", "key_text")

_OPTS = [
    "-o", "BatchMode=yes",
    "-o", "ConnectTimeout=8",
    "-o", "StrictHostKeyChecking=accept-new",
]
_PROBE_COMMAND = "echo YCFS_OK && whoami && hostname"

BIO_PROGRAMS = (
    "python3 Rscript java uv conda mamba docker samtools bcftools bedtools blastn blastp "
    "diamond seqkit fastp hisat2 STAR bowtie2 bwa salmon featureCounts macs2 "
    "iqtree mafft hmmer nextflow snakemake"
).split()

_PROVISION_LOCK = asyncio.Lock()

ENV_PRESETS: dict[str, dict] = {
    "bio-core": {
        "label": "生信基础 Python 套件",
        "uv": ["biopython", "pandas", "numpy", "scipy", "matplotlib", "seaborn", "statsmodels"],
        "conda": ["python=3.11", "biopython", "pandas", "numpy", "scipy", "matplotlib", "seaborn", "statsmodels"],
        "docker_image": "python:3.11-slim",
    },
    "scrna": {
        "label": "单细胞转录组（Scanpy）",
        "uv": ["scanpy", "anndata", "pandas", "numpy", "scipy", "matplotlib", "seaborn"],
        "conda": ["python=3.11", "scanpy", "anndata", "pandas", "matplotlib", "seaborn"],
        "docker_image": "python:3.11-slim",
    },
    "bio-cli": {
        "label": "测序常用 CLI（samtools / seqkit / fastp）",
        "uv": ["biopython", "pandas"],
        "conda": ["python=3.11", "samtools", "seqkit", "fastp"],
        "docker_image": "quay.io/biocontainers/samtools:1.19.2--h50ea8bc_1",
    },
}


# ---------------------------------------------------------------------------
# At-rest secret encryption (local Fernet key inside DATA_DIR)
# ---------------------------------------------------------------------------
def _fernet() -> "Fernet | None":
    if Fernet is None:
        return None
    key_path = config.DATA_DIR / ".ssh_secret.key"
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    if key_path.is_file():
        key = key_path.read_bytes().strip()
    else:
        key = Fernet.generate_key()
        key_path.write_bytes(key)
        try:
            os.chmod(key_path, 0o600)
        except OSError:
            pass
    return Fernet(key)


def _encrypt_secret(value: str) -> str:
    if not value:
        return ""
    f = _fernet()
    if f is None:
        raise RuntimeError("缺少 cryptography，无法安全保存 SSH 凭据")
    return "enc:" + f.encrypt(value.encode("utf-8")).decode("ascii")


def _decrypt_secret(stored: str) -> str:
    if not stored:
        return ""
    if stored.startswith("enc:"):
        f = _fernet()
        if f is None:
            return ""
        try:
            return f.decrypt(stored[4:].encode("ascii")).decode("utf-8")
        except Exception:
            return ""
    return stored


# ---------------------------------------------------------------------------
# Validation & command helpers
# ---------------------------------------------------------------------------
def validate_path(value, allow_empty=False):
    value = str(value)
    if (not value and not allow_empty) or value.startswith("-") or re.search(r'[\x00-\x1f\x7f`$;&|<>\"\'{}()*?!]', value):
        raise ValueError("Unsafe SSH value or path")
    return value


def remote_shell_path(value):
    validate_path(value)
    if value == "~":
        return '"$HOME"'
    if value.startswith("~/"):
        return '"$HOME"/' + shlex.quote(value[2:])
    return shlex.quote(value)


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


def parse_ssh_command(raw: str) -> dict:
    """Parse a pasted command like ``ssh -p 2222 -i ~/.ssh/id -J jump user@10.0.0.5``."""
    text = (raw or "").strip()
    if not text:
        raise ValueError("请输入 ssh 命令")
    try:
        tokens = shlex.split(text, posix=(os.name != "nt"))
    except ValueError:
        tokens = text.split()
    tokens = [t.strip('"').strip("'") for t in tokens if t.strip()]
    if tokens and tokens[0].lower() in ("ssh", "ssh.exe"):
        tokens = tokens[1:]
    port = 22
    identity_file = ""
    proxy_jump = ""
    username = ""
    host = ""
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == "-p" and i + 1 < len(tokens):
            try:
                port = int(tokens[i + 1])
            except ValueError:
                pass
            i += 2
            continue
        if tok == "-i" and i + 1 < len(tokens):
            identity_file = tokens[i + 1]
            i += 2
            continue
        if tok == "-J" and i + 1 < len(tokens):
            proxy_jump = tokens[i + 1]
            i += 2
            continue
        if tok == "-l" and i + 1 < len(tokens):
            username = tokens[i + 1]
            i += 2
            continue
        if tok in ("-o", "-F", "-L", "-R", "-D", "-W") and i + 1 < len(tokens):
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        if not host:
            target = tok
            if "@" in target:
                u, h = target.rsplit("@", 1)
                if u and not username:
                    username = u
                host = h
            else:
                host = target
            if host.count(":") == 1 and not host.startswith("["):
                h_part, p_part = host.rsplit(":", 1)
                if p_part.isdigit():
                    host = h_part
                    port = int(p_part)
        i += 1
    if not host:
        raise ValueError("未能从命令中识别主机地址")
    auth_type = "key_file" if identity_file else "agent"
    return {
        "name": host,
        "host": host,
        "port": port,
        "username": username,
        "identity_file": identity_file,
        "proxy_jump": proxy_jump,
        "auth_type": auth_type,
    }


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
            "source": "config",
            "auth_type": "config",
            "proxyjump": h.get("proxyjump", ""),
            "proxy_jump": h.get("proxyjump", ""),
            "has_password": False,
            "has_passphrase": False,
            "has_private_key": False,
            "work_dir": "",
            "conda_env": "",
            "note": "",
        })
    return out


def _row_get(r, key: str, default=""):
    try:
        keys = r.keys()
        if key in keys:
            val = r[key]
            return default if val is None else val
    except Exception:
        pass
    return default


def _manual_host_dict(r, include_secrets: bool = False) -> dict:
    auth_type = str(_row_get(r, "auth_type", "") or "").strip() or ("key_file" if _row_get(r, "identity_file") else "agent")
    proxy_jump = str(_row_get(r, "proxy_jump", "") or "").strip()
    pw_enc = str(_row_get(r, "password_enc", "") or "")
    pp_enc = str(_row_get(r, "passphrase_enc", "") or "")
    pk_enc = str(_row_get(r, "private_key_enc", "") or "")
    item = {
        "id": r["id"],
        "name": r["name"],
        "alias": "",
        "host": r["host"],
        "port": int(r["port"] or 22),
        "username": r["username"] or "",
        "identity_file": r["identity_file"] or "",
        "source": "manual",
        "auth_type": auth_type,
        "proxy_jump": proxy_jump,
        "proxyjump": proxy_jump,
        "has_password": bool(pw_enc),
        "has_passphrase": bool(pp_enc),
        "has_private_key": bool(pk_enc),
        "work_dir": str(_row_get(r, "work_dir", "") or ""),
        "conda_env": str(_row_get(r, "conda_env", "") or ""),
        "note": str(_row_get(r, "note", "") or ""),
        "created_at": r["created_at"],
    }
    if include_secrets:
        item["_password"] = _decrypt_secret(pw_enc)
        item["_passphrase"] = _decrypt_secret(pp_enc)
        item["_private_key"] = _decrypt_secret(pk_enc)
    return item


def _manual_hosts(conn, include_secrets: bool = False) -> list[dict]:
    rows = conn.execute("SELECT * FROM ssh_hosts ORDER BY created_at ASC").fetchall()
    return [_manual_host_dict(r, include_secrets=include_secrets) for r in rows]


def list_hosts(conn) -> dict:
    ssh = ssh_path()
    config_hosts = _config_hosts()
    manual = _manual_hosts(conn, include_secrets=False)
    return {
        "available": bool(ssh) or bool(paramiko),
        "openssh_available": bool(ssh),
        "paramiko_available": bool(paramiko),
        "ssh_path": ssh or "",
        "config_path": str(SSH_CONFIG),
        "config_exists": SSH_CONFIG.is_file(),
        "config_count": len(config_hosts),
        "hosts": [*manual, *config_hosts],
    }


def find_host(conn, host_id: str, include_secrets: bool = False) -> dict | None:
    for h in [*_manual_hosts(conn, include_secrets=include_secrets), *_config_hosts()]:
        if h["id"] == host_id:
            return h
    return None


def require_host(conn, host_id: str, include_secrets: bool = False) -> dict:
    host = find_host(conn, host_id, include_secrets=include_secrets)
    if not host:
        raise KeyError("SSH 主机不存在")
    return host


def _validate_host_payload(payload: dict) -> dict:
    name = str(payload.get("name") or "").strip()
    host = str(payload.get("host") or "").strip()
    username = str(payload.get("username") or "").strip()
    identity_file = str(payload.get("identity_file") or "").strip()
    proxy_jump = str(payload.get("proxy_jump") or payload.get("proxyjump") or "").strip()
    work_dir = str(payload.get("work_dir") or "").strip()
    conda_env = str(payload.get("conda_env") or "").strip()
    note = str(payload.get("note") or "").strip()
    raw_auth = str(payload.get("auth_type") or "").strip().lower()
    if not raw_auth:
        if payload.get("password") or payload.get("has_password"):
            raw_auth = "password"
        elif payload.get("private_key") or payload.get("has_private_key"):
            raw_auth = "key_text"
        elif identity_file:
            raw_auth = "key_file"
        else:
            raw_auth = "agent"
    if raw_auth not in AUTH_TYPES:
        raise ValueError(f"不支持的认证方式：{raw_auth}")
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
    if proxy_jump and (proxy_jump.startswith("-") or any(ch.isspace() for ch in proxy_jump)):
        raise ValueError("跳板机地址不合法")
    for value in (host, username, identity_file, proxy_jump, work_dir, conda_env):
        validate_path(value, allow_empty=True)
    if not re.fullmatch(r"[A-Za-z0-9_.:@%\[\]-]+", host) or (username and not re.fullmatch(r"[A-Za-z0-9_.-]+", username)):
        raise ValueError("Invalid SSH host or username")
    if proxy_jump and not re.fullmatch(r"[A-Za-z0-9_.:@%\[\],-]+", proxy_jump):
        raise ValueError("Invalid SSH ProxyJump")
    return {
        "name": name or host,
        "host": host,
        "port": port,
        "username": username,
        "identity_file": identity_file,
        "work_dir": work_dir,
        "conda_env": conda_env,
        "note": note,
        "auth_type": raw_auth,
        "proxy_jump": proxy_jump,
    }


def add_host(conn, payload: dict) -> dict:
    data = _validate_host_payload(payload)
    pw_enc = _encrypt_secret(str(payload.get("password") or ""))
    pp_enc = _encrypt_secret(str(payload.get("passphrase") or ""))
    pk_enc = _encrypt_secret(str(payload.get("private_key") or "").strip())
    hid = "ssh-" + os.urandom(4).hex()
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """INSERT INTO ssh_hosts(
            id,name,host,port,username,identity_file,created_at,work_dir,conda_env,note,
            auth_type,proxy_jump,password_enc,passphrase_enc,private_key_enc
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            hid, data["name"], data["host"], data["port"], data["username"], data["identity_file"],
            now, data["work_dir"], data["conda_env"], data["note"],
            data["auth_type"], data["proxy_jump"], pw_enc, pp_enc, pk_enc,
        ),
    )
    conn.commit()
    return find_host(conn, hid)


def update_host(conn, host_id: str, payload: dict) -> dict:
    existing = find_host(conn, host_id)
    if not existing:
        raise KeyError("SSH host not found")
    if existing["source"] != "manual":
        raise ValueError("SSH config entries are read-only; edit ~/.ssh/config")
    merged = {**existing, **payload}
    data = _validate_host_payload(merged)
    updates: dict = dict(data)
    # Secrets: only overwrite if explicitly sent (non-empty updates; clear_password/etc. clears)
    if payload.get("clear_password"):
        updates["password_enc"] = ""
    elif "password" in payload and str(payload.get("password") or "") != "":
        updates["password_enc"] = _encrypt_secret(str(payload["password"]))
    if payload.get("clear_passphrase"):
        updates["passphrase_enc"] = ""
    elif "passphrase" in payload and str(payload.get("passphrase") or "") != "":
        updates["passphrase_enc"] = _encrypt_secret(str(payload["passphrase"]))
    if payload.get("clear_private_key"):
        updates["private_key_enc"] = ""
    elif "private_key" in payload and str(payload.get("private_key") or "").strip() != "":
        updates["private_key_enc"] = _encrypt_secret(str(payload["private_key"]).strip())

    conn.execute(
        "UPDATE ssh_hosts SET " + ",".join(k + "=?" for k in updates) + " WHERE id=?",
        [*updates.values(), host_id],
    )
    conn.commit()
    return find_host(conn, host_id)


def delete_host(conn, host_id: str) -> bool:
    cur = conn.execute("DELETE FROM ssh_hosts WHERE id=?", (host_id,))
    conn.commit()
    return cur.rowcount > 0


# ---------------------------------------------------------------------------
# OpenSSH command builders (native path + ProxyJump)
# ---------------------------------------------------------------------------
def _wrap_remote_command(host: dict, remote_command: str, use_environment: bool = True) -> str:
    if use_environment:
        if host.get("conda_env"):
            remote_command = "conda run --no-capture-output -n " + shlex.quote(host["conda_env"]) + " " + remote_command
        if host.get("work_dir"):
            remote_command = "cd " + remote_shell_path(host["work_dir"]) + " && " + remote_command
    return remote_command


def build_command(host: dict, remote_command: str, use_environment: bool = True) -> list[str]:
    _validate_host_payload({**host, "host": host.get("host") or host.get("alias")})
    if host.get("alias"):
        validate_path(host["alias"])
    remote_command = _wrap_remote_command(host, remote_command, use_environment=use_environment)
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
        jump = str(host.get("proxy_jump") or host.get("proxyjump") or "").strip()
        if jump:
            cmd += ["-J", jump]
        username = str(host.get("username") or "").strip()
        address = str(host.get("host") or "").strip()
        target = f"{username}@{address}" if username else address
    cmd.append(target)
    cmd.append(remote_command)
    return cmd


def build_scp_command(host, local_path, remote_path, download=False):
    _validate_host_payload({**host, "host": host.get("host") or host.get("alias")})
    remote_path = validate_path(remote_path)
    exe = shutil.which("scp")
    if not exe:
        raise RuntimeError("OpenSSH scp is unavailable")
    target = (
        host.get("alias")
        if host.get("source") == "config"
        else ((host.get("username") + "@") if host.get("username") else "") + host["host"]
    )
    validate_path(target)
    cmd = [exe, *_OPTS]
    if host.get("source") != "config":
        cmd += ["-P", str(host.get("port") or 22)]
    if host.get("identity_file") and host.get("source") != "config":
        cmd += ["-i", os.path.expanduser(host["identity_file"])]
    jump = str(host.get("proxy_jump") or host.get("proxyjump") or "").strip()
    if jump and host.get("source") != "config":
        cmd += ["-o", f"ProxyJump={jump}"]
    remote = target + ":" + remote_path
    local = str(Path(local_path).resolve())
    return cmd + ([remote, local] if download else [local, remote])


# ---------------------------------------------------------------------------
# Paramiko transport (password / pasted private key / passphrase-protected key)
# ---------------------------------------------------------------------------
def _should_use_paramiko(host: dict) -> bool:
    if host.get("source") == "config":
        return False
    auth_type = str(host.get("auth_type") or "agent")
    if auth_type in ("password", "key_text"):
        return True
    if auth_type == "key_file" and (host.get("has_passphrase") or host.get("_passphrase")):
        return True
    if not ssh_path() and paramiko is not None:
        return True
    return False


def _load_pkey_from_text(key_text: str, passphrase: str | None = None):
    pw = passphrase or None
    errors = []
    for cls_name in ("Ed25519Key", "RSAKey", "ECDSAKey"):
        cls = getattr(paramiko, cls_name, None)
        if cls is None:
            continue
        try:
            return cls.from_private_key(io.StringIO(key_text), password=pw)
        except Exception as e:
            errors.append(f"{cls_name}: {e}")
    raise ValueError("无法解析私钥内容（请检查格式或私钥口令）：" + (errors[-1] if errors else "未知格式"))


def _load_pkey_from_file(path: str, passphrase: str | None = None):
    resolved = Path(os.path.expanduser(path))
    if not resolved.is_file():
        raise ValueError(f"私钥文件不存在：{resolved}")
    return _load_pkey_from_text(resolved.read_text(encoding="utf-8", errors="replace"), passphrase=passphrase)


def _parse_jump_spec(spec: str) -> tuple[str, int, str]:
    user = ""
    rest = spec.strip()
    if "@" in rest:
        user, rest = rest.rsplit("@", 1)
    port = 22
    if rest.count(":") == 1 and not rest.startswith("["):
        rest, p = rest.rsplit(":", 1)
        if p.isdigit():
            port = int(p)
    return rest, port, user


def _connect_paramiko(host: dict, timeout: int = 12):
    if paramiko is None:
        raise RuntimeError("当前 Python 环境未安装 paramiko，无法使用密码或内嵌私钥连接")
    jump_client = None
    sock = None
    jump = str(host.get("proxy_jump") or "").strip()
    if jump:
        j_host, j_port, j_user = _parse_jump_spec(jump)
        jump_client = paramiko.SSHClient()
        jump_client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        jump_client.connect(
            hostname=j_host,
            port=j_port,
            username=j_user or host.get("username") or None,
            timeout=min(timeout, 12),
            allow_agent=True,
            look_for_keys=True,
        )
        sock = jump_client.get_transport().open_channel(
            "direct-tcpip",
            (host["host"], int(host.get("port") or 22)),
            ("127.0.0.1", 0),
        )

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    auth_type = str(host.get("auth_type") or "agent")
    username = (host.get("username") or "").strip() or None
    password = host.get("_password") or ""
    passphrase = host.get("_passphrase") or ""
    private_key = host.get("_private_key") or ""

    kwargs: dict = {
        "hostname": host["host"],
        "port": int(host.get("port") or 22),
        "username": username,
        "timeout": min(timeout, 15),
        "banner_timeout": 15,
        "auth_timeout": 15,
        "sock": sock,
    }
    if auth_type == "password":
        if not password:
            raise ValueError("密码连接模式尚未填写密码，请先在编辑主机中保存密码")
        kwargs.update(password=password, look_for_keys=False, allow_agent=False)
    elif auth_type == "key_text":
        if not private_key:
            raise ValueError("粘贴私钥模式尚未填入私钥内容")
        kwargs.update(pkey=_load_pkey_from_text(private_key, passphrase or None), look_for_keys=False, allow_agent=False)
    elif auth_type == "key_file":
        identity = str(host.get("identity_file") or "").strip()
        if not identity:
            raise ValueError("私钥文件模式尚未填写私钥路径")
        kwargs.update(pkey=_load_pkey_from_file(identity, passphrase or None), look_for_keys=False, allow_agent=False)
    else:
        kwargs.update(look_for_keys=True, allow_agent=True)

    try:
        client.connect(**kwargs)
    except Exception:
        client.close()
        if jump_client:
            jump_client.close()
        raise
    return client, jump_client


def _paramiko_exec_sync(host: dict, remote_command: str, timeout: int, stdin_data: str | None = None, stop_check=None) -> dict:
    client, jump_client = _connect_paramiko(host, timeout=min(timeout, 15))
    timed_out = False
    stopped = False
    out_chunks: list[bytes] = []
    err_chunks: list[bytes] = []
    exit_code = None
    try:
        transport = client.get_transport()
        chan = transport.open_session()
        chan.exec_command(remote_command)
        if stdin_data is not None:
            chan.sendall(stdin_data.encode("utf-8"))
            chan.shutdown_write()
        deadline = time.monotonic() + timeout
        while True:
            if stop_check and stop_check():
                stopped = True
                chan.close()
                break
            while chan.recv_ready():
                out_chunks.append(chan.recv(65536))
            while chan.recv_stderr_ready():
                err_chunks.append(chan.recv_stderr(65536))
            if chan.exit_status_ready():
                while chan.recv_ready():
                    out_chunks.append(chan.recv(65536))
                while chan.recv_stderr_ready():
                    err_chunks.append(chan.recv_stderr(65536))
                exit_code = chan.recv_exit_status()
                break
            if time.monotonic() >= deadline:
                timed_out = True
                chan.close()
                break
            time.sleep(0.05)
    finally:
        client.close()
        if jump_client:
            jump_client.close()
    return {
        "exit_code": exit_code,
        "stdout": b"".join(out_chunks).decode("utf-8", errors="replace"),
        "stderr": b"".join(err_chunks).decode("utf-8", errors="replace"),
        "timed_out": timed_out,
        "stopped": stopped,
    }


def _paramiko_sftp_sync(host: dict, local_path: str, remote_path: str, download: bool) -> dict:
    client, jump_client = _connect_paramiko(host, timeout=20)
    try:
        sftp = client.open_sftp()
        try:
            home = sftp.normalize(".")
            if remote_path == "~":
                rpath = home
            elif remote_path.startswith("~/"):
                rpath = home.rstrip("/") + "/" + remote_path[2:]
            else:
                rpath = remote_path
            if download:
                sftp.get(rpath, str(Path(local_path).resolve()))
            else:
                target = rpath.rstrip("/") + "/" + Path(local_path).name if rpath.endswith("/") else rpath
                sftp.put(str(Path(local_path).resolve()), target)
        finally:
            sftp.close()
        return {"exit_code": 0, "stdout": "", "stderr": "", "timed_out": False}
    except Exception as e:
        return {"exit_code": 1, "stdout": "", "stderr": str(e), "timed_out": False}
    finally:
        client.close()
        if jump_client:
            jump_client.close()


# ---------------------------------------------------------------------------
# Subprocess runner (OpenSSH) + unified execution dispatcher
# ---------------------------------------------------------------------------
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


async def _exec_on_host(host: dict, remote_command: str, timeout: int, use_environment: bool = True) -> dict:
    if _should_use_paramiko(host):
        wrapped = _wrap_remote_command(host, remote_command, use_environment=use_environment)
        try:
            return await asyncio.to_thread(_paramiko_exec_sync, host, wrapped, timeout)
        except Exception as e:
            return {"exit_code": 1, "stdout": "", "stderr": str(e), "timed_out": False}
    return await _run(build_command(host, remote_command, use_environment=use_environment), timeout)


# ---------------------------------------------------------------------------
# Public high-level operations
# ---------------------------------------------------------------------------
async def test_host(conn, host_id: str) -> dict:
    host = require_host(conn, host_id, include_secrets=True)
    started = time.perf_counter()
    res = await _exec_on_host(host, _PROBE_COMMAND, timeout=15, use_environment=False)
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
        "auth_type": host.get("auth_type", "agent"),
        "exit_code": res["exit_code"],
        "latency_ms": latency,
        "output": stdout[-4000:],
        "error": error,
    }


async def exec_host(conn, host_id: str, command: str, timeout: int = 60) -> dict:
    host = require_host(conn, host_id, include_secrets=True)
    command = (command or "").strip()
    if not command:
        raise ValueError("远程命令不能为空")
    timeout = max(5, min(int(timeout or 60), 300))
    started = time.perf_counter()
    res = await _exec_on_host(host, command, timeout=timeout, use_environment=True)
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


async def probe_host(conn, host_id: str):
    host = require_host(conn, host_id, include_secrets=True)
    # Strictly zero global find / zero recursive disk scans:
    # only read-only metadata commands and fixed shallow glob checks for TBtools JARs.
    work_dir_check = ""
    if host.get("work_dir"):
        try:
            work_dir_check = " " + remote_shell_path(host["work_dir"]) + "/TBtools*.jar"
        except ValueError:
            work_dir_check = ""
    commands = {
        "hostname": "hostname",
        "os": "uname -srm",
        "cpu": "nproc",
        "memory": "free -h 2>/dev/null || head -n 5 /proc/meminfo",
        "disk": "df -h ~",
        "gpu": "command -v nvidia-smi >/dev/null && nvidia-smi --query-gpu=name,memory.total --format=csv,noheader",
        "conda_envs": "command -v conda >/dev/null && conda env list",
        "tbtools_jars": f'ls -1d "$HOME"/TBtools*.jar "$HOME"/tools/TBtools*.jar "$HOME"/software/TBtools*.jar{work_dir_check} 2>/dev/null | head -n 20',
        "guards": (
            'echo "hdd_run=$([ -x "$HOME/.local/bin/hdd_run" ] && echo 1 || echo 0)"; '
            'echo "ionice=$(command -v ionice >/dev/null && echo 1 || echo 0)"; '
            'echo "uv=$(command -v uv >/dev/null && echo 1 || echo 0)"; '
            'echo "conda=$(command -v conda >/dev/null && echo 1 || echo 0)"; '
            'echo "mamba=$(command -v mamba >/dev/null && echo 1 || echo 0)"; '
            'echo "docker=$(command -v docker >/dev/null && echo 1 || echo 0)"'
        ),
    }
    script = "\n".join('printf "\\n__YCFS_' + key + '__\\n"; ' + cmd + "; true" for key, cmd in commands.items())
    script += '\nprintf "\\n__YCFS_tools__\\n"\n'
    script += "\n".join('p=$(command -v ' + name + ' 2>/dev/null || true); printf "' + name + '\\t%s\\n" "$p"' for name in BIO_PROGRAMS)
    started = time.perf_counter()
    res = await _exec_on_host(host, script, timeout=30, use_environment=False)
    sections: dict[str, list[str]] = {}
    key = None
    for line in res["stdout"].splitlines():
        m = re.fullmatch(r"__YCFS_(\w+)__", line)
        if m:
            key = m[1]
            sections[key] = []
        elif key:
            sections[key].append(line)
    values = {k: "\n".join(v).strip() for k, v in sections.items()}
    tools = []
    for line in sections.get("tools", []):
        name, _, path = line.partition("\t")
        if name in BIO_PROGRAMS:
            tools.append({"name": name, "available": bool(path.strip()), "path": path.strip()})
    envs = [ln.split()[0] for ln in sections.get("conda_envs", []) if ln.strip() and not ln.startswith("#")]
    guards: dict[str, bool] = {}
    for ln in sections.get("guards", []):
        if "=" in ln:
            gk, gv = ln.split("=", 1)
            guards[gk.strip()] = gv.strip() == "1"
    return {
        "ok": res["exit_code"] == 0 and not res["timed_out"] and bool(sections),
        "host_id": host_id,
        "target": host.get("alias") or host["host"],
        "latency_ms": int((time.perf_counter() - started) * 1000),
        "system": {k: values.get(k, "") for k in ("hostname", "os", "cpu", "memory", "disk", "gpu")},
        "tools": tools,
        "conda_envs": envs,
        "tbtools_jars": [ln for ln in sections.get("tbtools_jars", []) if ln.strip()],
        "guards": guards,
        "raw_error": res["stderr"][-8000:],
    }


def _wrap_low_io(cmd: str) -> str:
    """Wrap remote heavy operations with ~/.local/bin/hdd_run or ionice+nice + low-thread/low-mem env."""
    env_prefix = (
        "OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 MKL_NUM_THREADS=2 "
        "MAKEFLAGS=-j2 PIP_NO_CACHE_DIR=1 UV_CONCURRENT_DOWNLOADS=2 UV_CONCURRENT_INSTALLS=2"
    )
    return (
        'run_safe() { if [ -x "$HOME/.local/bin/hdd_run" ]; then "$HOME/.local/bin/hdd_run" "$@"; '
        'elif command -v ionice >/dev/null 2>&1; then ionice -c 3 nice -n 15 "$@"; '
        'else nice -n 15 "$@"; fi; }; '
        f"{env_prefix} run_safe bash -lc {shlex.quote(cmd)}"
    )


def _validate_pkg_list(packages: list[str]) -> list[str]:
    clean: list[str] = []
    for raw in packages:
        tok = str(raw or "").strip()
        if not tok:
            continue
        if len(tok) > 80 or not re.fullmatch(r"[A-Za-z0-9_.-]+([=<>!~]+[A-Za-z0-9_.*-]+)?", tok):
            raise ValueError(f"不合法的包名：{tok}")
        clean.append(tok)
    return clean[:30]


def build_isolated_env_script(
    engine: str,
    work_dir: str,
    env_name: str,
    packages: list[str],
    mirror_pypi: str,
    mirror_conda_base: str,
    docker_image: str = "python:3.11-slim",
    mem_limit_gb: int = 4,
    cpu_limit: int = 2,
) -> tuple[str, str]:
    """Build a strictly workspace-scoped, IO/OOM-guarded remote shell script."""
    engine = (engine or "uv").strip().lower()
    if engine not in ("uv", "conda", "docker"):
        raise ValueError("隔离方式必须是 uv、conda 或 docker")
    work_dir = validate_path(work_dir)
    if work_dir in ("/", "."):
        raise ValueError("请指定具体的项目工作目录，不能使用根目录 /")
    env_name = (env_name or "").strip()
    if not env_name or not re.fullmatch(r"[A-Za-z0-9_.-]{1,48}", env_name):
        raise ValueError("环境名仅允许字母、数字、点、横线和下划线（1-48 字符）")
    pkgs = _validate_pkg_list(packages)
    mem_gb = max(1, min(int(mem_limit_gb or 4), 16))
    cpus = max(1, min(int(cpu_limit or 2), 4))
    ws_shell = remote_shell_path(work_dir)
    env_dir_expr = f"{ws_shell}/.envs/{shlex.quote(env_name)}"
    cache_dir_expr = f"{ws_shell}/.envs/.cache"

    if engine == "uv":
        pkg_args = " ".join(shlex.quote(p) for p in pkgs)
        install_line = (
            f'uv pip install --python "$ENV_DIR/bin/python" --index-url {shlex.quote(mirror_pypi)} --no-cache {pkg_args}'
            if pkgs
            else 'echo "No extra packages requested"'
        )
        inner = (
            f'set -euo pipefail; '
            f'WS={ws_shell}; ENV_DIR={env_dir_expr}; mkdir -p "$WS/.envs"; '
            f'if ! command -v uv >/dev/null 2>&1; then '
            f'  if [ -x "$HOME/.local/bin/uv" ]; then export PATH="$HOME/.local/bin:$PATH"; '
            f'  else echo "ERROR: 远端未安装 uv（可用 python3 -m pip install --user -i {mirror_pypi} uv 安装，或改选 conda）" >&2; exit 2; fi; '
            f'fi; '
            f'uv venv --clear "$ENV_DIR"; '
            f'{install_line}; '
            f'"$ENV_DIR/bin/python" -c "import sys; print(\'UV_ENV_READY:\', sys.executable)"'
        )
        return _wrap_low_io(inner), f"{work_dir.rstrip('/')}/.envs/{env_name}"

    if engine == "conda":
        base = mirror_conda_base.rstrip("/")
        pkg_args = " ".join(shlex.quote(p) for p in (pkgs or ["python=3.11"]))
        inner = (
            f'set -euo pipefail; '
            f'WS={ws_shell}; ENV_DIR={env_dir_expr}; CACHE_DIR={cache_dir_expr}; mkdir -p "$WS/.envs" "$CACHE_DIR"; '
            f'export CONDA_PKGS_DIRS="$CACHE_DIR/conda_pkgs"; '
            f'SOLVER=$(command -v mamba || command -v conda || true); '
            f'if [ -z "$SOLVER" ]; then echo "ERROR: 远端未检测到 conda/mamba" >&2; exit 2; fi; '
            f'"$SOLVER" create -y --prefix "$ENV_DIR" --override-channels '
            f'-c {shlex.quote(base + "/cloud/bioconda")} '
            f'-c {shlex.quote(base + "/cloud/conda-forge")} '
            f'-c {shlex.quote(base + "/pkgs/main")} '
            f'{pkg_args}; '
            f'"$ENV_DIR/bin/python" -c "import sys; print(\'CONDA_ENV_READY:\', sys.executable)" 2>/dev/null || echo "CONDA_ENV_READY: $ENV_DIR"'
        )
        return _wrap_low_io(inner), f"{work_dir.rstrip('/')}/.envs/{env_name}"

    # docker: write a resource-capped launcher script strictly mounting only work_dir, and smoke-verify docker availability
    img = (docker_image or "python:3.11-slim").strip()
    if not re.fullmatch(r"[A-Za-z0-9_./:@-]{2,140}", img) or img.startswith("-"):
        raise ValueError("Docker 镜像名不合法")
    launcher = (
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        f'exec docker run --rm --memory={mem_gb}g --memory-swap={mem_gb}g --cpus={cpus} --pids-limit=256 '
        f'-v {ws_shell}:/workspace -w /workspace {shlex.quote(img)} "$@"\n'
    )
    inner = (
        f'set -euo pipefail; '
        f'WS={ws_shell}; ENV_DIR={env_dir_expr}; mkdir -p "$ENV_DIR"; '
        f'if ! command -v docker >/dev/null 2>&1; then echo "ERROR: 远端未检测到 docker" >&2; exit 2; fi; '
        f'cat > "$ENV_DIR/run_docker.sh" <<\'YCFS_DOCKER_EOF\'\n{launcher}YCFS_DOCKER_EOF\n'
        f'chmod +x "$ENV_DIR/run_docker.sh"; '
        f'docker info --format "DOCKER_READY: Server={{{{.ServerVersion}}}} Mem={{{{.MemTotal}}}}" 2>/dev/null || docker --version; '
        f'echo "LAUNCHER_WRITTEN: $ENV_DIR/run_docker.sh"'
    )
    return _wrap_low_io(inner), f"{work_dir.rstrip('/')}/.envs/{env_name}/run_docker.sh"


async def provision_isolated_env(
    conn,
    host_id: str,
    engine: str,
    work_dir: str,
    env_name: str,
    packages: list[str],
    mirror_pypi: str,
    mirror_conda_base: str,
    docker_image: str = "python:3.11-slim",
    mem_limit_gb: int = 4,
    cpu_limit: int = 2,
    dry_run: bool = False,
    timeout: int = 300,
) -> dict:
    host = require_host(conn, host_id, include_secrets=True)
    effective_wd = (work_dir or host.get("work_dir") or "").strip()
    if not effective_wd:
        raise ValueError("必须先指定远端工作目录（如 /home/你的用户名/project/workbench），禁止在未指定目录构建")
    script, target_path = build_isolated_env_script(
        engine=engine,
        work_dir=effective_wd,
        env_name=env_name,
        packages=packages,
        mirror_pypi=mirror_pypi,
        mirror_conda_base=mirror_conda_base,
        docker_image=docker_image,
        mem_limit_gb=mem_limit_gb,
        cpu_limit=cpu_limit,
    )
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "host_id": host_id,
            "engine": engine,
            "work_dir": effective_wd,
            "target_path": target_path,
            "command_preview": script,
        }
    if _PROVISION_LOCK.locked():
        raise RuntimeError("当前已有一个远端环境构建任务正在运行（严格串行并发度=1，防止刷爆共享服务器磁盘 I/O），请等待完成后再试")
    async with _PROVISION_LOCK:
        started = time.perf_counter()
        res = await _exec_on_host(host, script, timeout=max(30, min(int(timeout or 300), 600)), use_environment=False)
        duration_ms = int((time.perf_counter() - started) * 1000)
        return {
            "ok": (not res["timed_out"]) and res["exit_code"] == 0,
            "dry_run": False,
            "host_id": host_id,
            "engine": engine,
            "work_dir": effective_wd,
            "target_path": target_path,
            "command_preview": script,
            "exit_code": res["exit_code"],
            "stdout": res["stdout"][-25000:],
            "stderr": res["stderr"][-10000:],
            "timed_out": res["timed_out"],
            "duration_ms": duration_ms,
        }


async def list_remote_files(conn, host_id: str, path: str = "~"):
    host = require_host(conn, host_id, include_secrets=True)
    path = validate_path(path)
    # Single-level only (-maxdepth 1), capped to 300 entries to prevent large-dir IO/OOM spikes.
    command = "find " + remote_shell_path(path) + ' -mindepth 1 -maxdepth 1 -printf "%f\\0%y\\0%s\\0%T@\\0%M\\0" | head -z -n 1500'
    res = await _exec_on_host(host, command, timeout=20, use_environment=False)
    fields = res["stdout"].split("\0")
    entries = [
        {"name": fields[i], "is_dir": fields[i + 1] == "d", "size": int(fields[i + 2]), "mtime": float(fields[i + 3]), "perms": fields[i + 4]}
        for i in range(0, len(fields) - 4, 5)
    ]
    return {"ok": res["exit_code"] == 0 and not res["timed_out"], "path": path, "entries": entries, "error": res["stderr"]}


async def upload_to_host(conn, host_id: str, local_path, remote_dir: str):
    if not Path(local_path).is_file():
        raise ValueError("Local upload file not found")
    remote_dir = validate_path(remote_dir).rstrip("/") + "/"
    host = require_host(conn, host_id, include_secrets=True)
    if _should_use_paramiko(host):
        res = await asyncio.to_thread(_paramiko_sftp_sync, host, str(local_path), remote_dir, False)
    else:
        res = await _run(build_scp_command(host, local_path, remote_dir), 120)
    return {"ok": res["exit_code"] == 0 and not res["timed_out"], **res}


async def download_from_host(conn, host_id: str, remote_path: str, local_dest):
    remote_path = validate_path(remote_path)
    host = require_host(conn, host_id, include_secrets=True)
    if _should_use_paramiko(host):
        res = await asyncio.to_thread(_paramiko_sftp_sync, host, str(local_dest), remote_path, True)
    else:
        res = await _run(build_scp_command(host, local_dest, remote_path, True), 120)
    return {"ok": res["exit_code"] == 0 and not res["timed_out"], **res}


async def run_code(conn, host_id: str, code: str, language: str, timeout: int = 30, stop=None):
    host = require_host(conn, host_id, include_secrets=True)
    command = {"python": "python3 -", "r": "Rscript -", "bash": "bash -s", "javascript": "node -", "js": "node -"}.get(language)
    if not command:
        raise ValueError("Unsupported remote language")
    started = time.perf_counter()
    if _should_use_paramiko(host):
        wrapped = _wrap_remote_command(host, command, use_environment=True)
        try:
            res = await asyncio.to_thread(
                _paramiko_exec_sync,
                host,
                wrapped,
                timeout,
                code,
                (lambda: bool(stop and stop.is_set())),
            )
        except Exception as e:
            res = {"exit_code": 1, "stdout": "", "stderr": str(e), "timed_out": False, "stopped": False}
        return {
            "ok": res["exit_code"] == 0 and not (res["timed_out"] or res.get("stopped")),
            "exit_code": res["exit_code"],
            "stdout": res["stdout"][-20000:],
            "stderr": res["stderr"][-20000:],
            "duration_ms": int((time.perf_counter() - started) * 1000),
            "cwd": host.get("work_dir") or "~",
            "timed_out": res["timed_out"],
            "stopped": bool(res.get("stopped")),
        }

    proc = await asyncio.create_subprocess_exec(
        *build_command(host, command),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=os.name != "nt",
    )
    io_task = asyncio.create_task(proc.communicate(code.encode("utf-8")))
    signal_task = asyncio.create_task(stop.wait()) if stop else None
    timed_out = stopped = False
    try:
        done, _ = await asyncio.wait({io_task, *([signal_task] if signal_task else [])}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        if io_task not in done:
            stopped = bool(signal_task and signal_task in done)
            timed_out = not stopped
            _kill_tree(proc)
        out, err = await io_task
    finally:
        if signal_task:
            signal_task.cancel()
        if proc.returncode is None:
            _kill_tree(proc)
    return {
        "ok": proc.returncode == 0 and not (timed_out or stopped),
        "exit_code": proc.returncode,
        "stdout": out.decode("utf-8", errors="replace")[-20000:],
        "stderr": err.decode("utf-8", errors="replace")[-20000:],
        "duration_ms": int((time.perf_counter() - started) * 1000),
        "cwd": host.get("work_dir") or "~",
        "timed_out": timed_out,
        "stopped": stopped,
    }


async def exec_on_host(conn, host_id, command, timeout=30, use_environment=False):
    """Execute the explicit SOP runner without implicit host environment activation."""
    host = require_host(conn, host_id, include_secrets=True)
    return await _exec_on_host(host, command, timeout, use_environment=use_environment)
