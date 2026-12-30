import hashlib
import json
import os
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from . import config, skill_library
from .seed import LEGACY_DEFAULT_PROMPT_BODIES, LEGACY_DEFAULT_PROMPT_PREFIXES, SEED_LEDGER, SEED_PROMPTS, SEED_TASKS


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def connect() -> sqlite3.Connection:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(config.DB_PATH), timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


SCHEMA = """
CREATE TABLE IF NOT EXISTS bridge_links (
 id TEXT PRIMARY KEY, user_id INTEGER NOT NULL,
 direction TEXT NOT NULL CHECK(direction IN ('inbound','outbound')),
 peer_kind TEXT NOT NULL, peer_ref TEXT NOT NULL DEFAULT '', session_id TEXT NOT NULL DEFAULT '',
 title TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'ready', work_dir TEXT NOT NULL DEFAULT '',
 prompt_preview TEXT NOT NULL DEFAULT '', output_preview TEXT NOT NULL DEFAULT '',
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS bridge_user_updated ON bridge_links(user_id, updated_at);

CREATE TABLE IF NOT EXISTS daily_digest_configs (
 user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
 enabled INTEGER NOT NULL DEFAULT 0,
 push_time TEXT NOT NULL DEFAULT '08:30',
 journal_groups TEXT NOT NULL DEFAULT '["cns","nature_bio","bioinfo_top"]',
 keywords TEXT NOT NULL DEFAULT 'bioinformatics OR single-cell OR transcriptomics OR genomics OR AI',
 max_items INTEGER NOT NULL DEFAULT 8,
 days_back INTEGER NOT NULL DEFAULT 14,
 wechat_mp_appid TEXT NOT NULL DEFAULT '',
 wechat_mp_secret TEXT NOT NULL DEFAULT '',
 wechat_thumb_media_id TEXT NOT NULL DEFAULT '',
 webhook_type TEXT NOT NULL DEFAULT 'none',
 webhook_target TEXT NOT NULL DEFAULT '',
 auto_push_channel TEXT NOT NULL DEFAULT 'none',
 updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS daily_digest_issues (
 id TEXT PRIMARY KEY,
 user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 issue_date TEXT NOT NULL,
 title TEXT NOT NULL,
 groups_json TEXT NOT NULL,
 keywords TEXT NOT NULL,
 items_json TEXT NOT NULL,
 markdown_body TEXT NOT NULL,
 wechat_html TEXT NOT NULL,
 push_status TEXT NOT NULL DEFAULT '',
 created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS digest_user_date ON daily_digest_issues(user_id,issue_date);
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT UNIQUE NOT NULL,
  name TEXT NOT NULL,
  password_hash TEXT NOT NULL,
  salt TEXT NOT NULL,
  balance REAL NOT NULL DEFAULT 10.0,
  is_admin INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_sessions (
  token TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  title TEXT NOT NULL,
  model TEXT NOT NULL,
  compute TEXT NOT NULL DEFAULT 'local',
  agent_auto INTEGER NOT NULL DEFAULT 0,
  selected_skills TEXT NOT NULL DEFAULT '[]',
  sub_agents TEXT NOT NULL DEFAULT '[]',
  parent_session_id TEXT NOT NULL DEFAULT '',
  work_dir TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT NOT NULL,
  role TEXT NOT NULL,
  content TEXT NOT NULL DEFAULT '',
  thinking TEXT NOT NULL DEFAULT '',
  model TEXT,
  created_at TEXT NOT NULL,
  FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS chat_runs (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL,
  user_id INTEGER NOT NULL,
  model TEXT NOT NULL,
  status TEXT NOT NULL,
  created_at TEXT NOT NULL,
  finished_at TEXT
);
CREATE TABLE IF NOT EXISTS skills (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  category TEXT NOT NULL DEFAULT '通用科研工具',
  author TEXT NOT NULL DEFAULT '本地用户',
  builtin INTEGER NOT NULL DEFAULT 0,
  price REAL NOT NULL DEFAULT 0,
  tags TEXT NOT NULL DEFAULT '[]',
  description TEXT NOT NULL DEFAULT '',
  body TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS session_skills (
  session_id TEXT NOT NULL,
  skill_id TEXT NOT NULL,
  PRIMARY KEY(session_id, skill_id),
  FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE,
  FOREIGN KEY(skill_id) REFERENCES skills(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS files (
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  session_id TEXT,
  name TEXT NOT NULL,
  path TEXT NOT NULL,
  size INTEGER NOT NULL DEFAULT 0,
  mime TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS envs (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'venv',
  langs TEXT NOT NULL DEFAULT '[]',
  path TEXT,
  status TEXT NOT NULL DEFAULT 'ready',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ssh_hosts (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  host TEXT NOT NULL,
  port INTEGER NOT NULL DEFAULT 22,
  username TEXT NOT NULL DEFAULT '',
  identity_file TEXT NOT NULL DEFAULT '',
  work_dir TEXT NOT NULL DEFAULT '',
  conda_env TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  auth_type TEXT NOT NULL DEFAULT 'agent',
  proxy_jump TEXT NOT NULL DEFAULT '',
  password_enc TEXT NOT NULL DEFAULT '',
  passphrase_enc TEXT NOT NULL DEFAULT '',
  private_key_enc TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  session_id TEXT,
  name TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT '待执行',
  kind TEXT NOT NULL DEFAULT 'code',
  started_at TEXT NOT NULL,
  finished_at TEXT,
  duration TEXT,
  env TEXT,
  log TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS usage_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  kind TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bit_ledger (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  kind TEXT NOT NULL,
  amount REAL NOT NULL,
  balance_after REAL NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS prompts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  scene TEXT NOT NULL,
  key TEXT NOT NULL,
  label TEXT NOT NULL,
  body TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(scene, key)
);
CREATE TABLE IF NOT EXISTS literature_projects (
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  name TEXT NOT NULL,
  keywords TEXT NOT NULL DEFAULT '[]',
  mode TEXT NOT NULL DEFAULT '精读',
  count INTEGER NOT NULL DEFAULT 5,
  years TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT '已完成',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS literature_reports (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  pmid TEXT,
  title TEXT NOT NULL,
  authors TEXT NOT NULL DEFAULT '',
  journal TEXT NOT NULL DEFAULT '',
  year TEXT NOT NULL DEFAULT '',
  abstract TEXT NOT NULL DEFAULT '',
  summary TEXT NOT NULL DEFAULT '',
  methods TEXT NOT NULL DEFAULT '',
  findings TEXT NOT NULL DEFAULT '[]',
  boundary TEXT NOT NULL DEFAULT '',
  url TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  FOREIGN KEY(project_id) REFERENCES literature_projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS rag_docs (
 id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, title TEXT NOT NULL, source_type TEXT NOT NULL,
 source_ref TEXT NOT NULL DEFAULT '', char_count INTEGER NOT NULL DEFAULT 0, chunk_count INTEGER NOT NULL DEFAULT 0,
 created_at TEXT NOT NULL, FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS rag_chunks (
 id INTEGER PRIMARY KEY AUTOINCREMENT, doc_id TEXT NOT NULL, chunk_index INTEGER NOT NULL, text TEXT NOT NULL,
 tokens TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, FOREIGN KEY(doc_id) REFERENCES rag_docs(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS rag_docs_user ON rag_docs(user_id);
CREATE INDEX IF NOT EXISTS rag_chunks_doc ON rag_chunks(doc_id);
CREATE TABLE IF NOT EXISTS api_providers (
 id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, name TEXT NOT NULL, base_url TEXT NOT NULL, api_key TEXT NOT NULL,
 model TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL,
 FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_teams (
 id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, title TEXT NOT NULL,
 work_dir TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'idle',
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS team_agents (
 id TEXT PRIMARY KEY, team_id TEXT NOT NULL, name TEXT NOT NULL,
 role_type TEXT NOT NULL DEFAULT 'worker', agent_id TEXT NOT NULL,
 persona TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'idle',
 last_summary TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
 FOREIGN KEY(team_id) REFERENCES agent_teams(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS team_messages (
 id INTEGER PRIMARY KEY AUTOINCREMENT, team_id TEXT NOT NULL,
 from_node_id TEXT NOT NULL, from_name TEXT NOT NULL, to_node_id TEXT NOT NULL,
 to_name TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'chat', content TEXT NOT NULL DEFAULT '',
 created_at TEXT NOT NULL,
 FOREIGN KEY(team_id) REFERENCES agent_teams(id) ON DELETE CASCADE
);
"""


def hash_password(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000).hex()


def verify_password(password: str, salt: str, expected: str) -> bool:
    return secrets.compare_digest(hash_password(password, salt), expected)


def create_user(conn: sqlite3.Connection, email: str, name: str, password: str, is_admin: bool = False) -> sqlite3.Row:
    salt = secrets.token_hex(16)
    cur = conn.execute(
        "INSERT INTO users(email, name, password_hash, salt, balance, is_admin, created_at) VALUES(?,?,?,?,?,?,?)",
        (email.lower(), name, hash_password(password, salt), salt, 10.0, 1 if is_admin else 0, now()),
    )
    conn.commit()
    return conn.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone()


def add_usage(conn: sqlite3.Connection, user_id: int, kind: str, detail: str = "") -> None:
    conn.execute(
        "INSERT INTO usage_log(user_id, kind, detail, created_at) VALUES(?,?,?,?)",
        (user_id, kind, detail, now()),
    )
    conn.commit()


def add_ledger(conn: sqlite3.Connection, user_id: int, kind: str, amount: float, note: str = "") -> float:
    row = conn.execute("SELECT balance FROM users WHERE id=?", (user_id,)).fetchone()
    balance = round(float(row["balance"]) + float(amount), 4)
    conn.execute("UPDATE users SET balance=? WHERE id=?", (balance, user_id))
    conn.execute(
        "INSERT INTO bit_ledger(user_id, kind, amount, balance_after, note, created_at) VALUES(?,?,?,?,?,?)",
        (user_id, kind, round(float(amount), 4), balance, note, now()),
    )
    conn.commit()
    return balance


def init_db() -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    config.WORKSPACES_DIR.mkdir(parents=True, exist_ok=True)
    config.ENVS_DIR.mkdir(parents=True, exist_ok=True)
    config.UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    conn = connect()
    conn.executescript(SCHEMA)
    for column, default in [('github_login', "''"), ('avatar_url', "''"), ('auth_provider', "'local'")]:
        if column not in {r['name'] for r in conn.execute('PRAGMA table_info(users)')}:
            conn.execute(f"ALTER TABLE users ADD COLUMN {column} TEXT NOT NULL DEFAULT {default}")
    conn.executescript(SOP_SCHEMA)

    ssh_columns = {r['name'] for r in conn.execute('PRAGMA table_info(ssh_hosts)')}
    for column, default in (
        ('work_dir', "''"),
        ('conda_env', "''"),
        ('note', "''"),
        ('auth_type', "'agent'"),
        ('proxy_jump', "''"),
        ('password_enc', "''"),
        ('passphrase_enc', "''"),
        ('private_key_enc', "''"),
    ):
        if column not in ssh_columns:
            conn.execute(f"ALTER TABLE ssh_hosts ADD COLUMN {column} TEXT NOT NULL DEFAULT {default}")
    session_columns = {r['name'] for r in conn.execute('PRAGMA table_info(sessions)')}
    if 'work_dir' not in session_columns:
        conn.execute("ALTER TABLE sessions ADD COLUMN work_dir TEXT NOT NULL DEFAULT ''")
    if 'sub_agents' not in session_columns:
        conn.execute("ALTER TABLE sessions ADD COLUMN sub_agents TEXT NOT NULL DEFAULT '[]'")
    if 'parent_session_id' not in session_columns:
        conn.execute("ALTER TABLE sessions ADD COLUMN parent_session_id TEXT NOT NULL DEFAULT ''")
    conn.commit()
    # Every skill is included and usable: no paid tiers, no bit pricing.
    conn.execute("UPDATE skills SET price=0 WHERE price<>0")
    # Additive migration for existing local databases.
    columns = {r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
    if "is_admin" not in columns:
        conn.execute("ALTER TABLE users ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0")
        conn.commit()
    # Promote only the explicitly configured account. Never promote the demo identity.
    if config.ADMIN_EMAIL and config.ADMIN_EMAIL != "demo@local":
        conn.execute("UPDATE users SET is_admin=CASE WHEN email=? THEN 1 ELSE is_admin END WHERE email=?", (config.ADMIN_EMAIL, config.ADMIN_EMAIL))
        conn.commit()
    # Demo identity is never promoted. The bootstrap administrator must be configured explicitly.
    if not conn.execute("SELECT 1 FROM users WHERE email='demo@local'").fetchone():
        user = create_user(conn, "demo@local", "灵敏度加满", "ycfs123456")
        # replace default seed ledger
        conn.execute("DELETE FROM bit_ledger WHERE user_id=?", (user["id"],))
        conn.execute("UPDATE users SET balance=0.0 WHERE id=?", (user["id"],))
        for kind, amount, note in SEED_LEDGER:
            add_ledger(conn, user["id"], kind, amount, note)
    # skills: the bundled bioinformatics library (2436 skills, all included)
    skill_library.sync(conn)
    # prompts (seed new DBs and gently upgrade untouched legacy default prompts)
    if not conn.execute("SELECT 1 FROM prompts LIMIT 1").fetchone():
        for p in SEED_PROMPTS:
            conn.execute(
                "INSERT INTO prompts(scene,key,label,body,updated_at) VALUES(?,?,?,?,?)",
                (p["scene"], p["key"], p["label"], p["body"], now()),
            )
    else:
        for p in SEED_PROMPTS:
            existing = conn.execute(
                "SELECT id, body FROM prompts WHERE scene=? AND key=?",
                (p["scene"], p["key"]),
            ).fetchone()
            if existing is None:
                conn.execute(
                    "INSERT INTO prompts(scene,key,label,body,updated_at) VALUES(?,?,?,?,?)",
                    (p["scene"], p["key"], p["label"], p["body"], now()),
                )
            elif existing["body"].strip() in {b.strip() for b in LEGACY_DEFAULT_PROMPT_BODIES} or existing["body"].strip() in {b.strip() for b in LEGACY_DEFAULT_PROMPT_PREFIXES}:
                conn.execute(
                    "UPDATE prompts SET label=?, body=?, updated_at=? WHERE id=?",
                    (p["label"], p["body"], now(), existing["id"]),
                )
    # tasks
    if not conn.execute("SELECT 1 FROM tasks LIMIT 1").fetchone():
        user = conn.execute("SELECT id FROM users WHERE email='demo@local'").fetchone()
        for name, status, kind, log in SEED_TASKS:
            conn.execute(
                "INSERT INTO tasks(id,user_id,session_id,name,status,kind,started_at,finished_at,duration,env,log) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "task-" + secrets.token_hex(4),
                    user["id"],
                    None,
                    name,
                    status,
                    kind,
                    now(),
                    now() if status in ("成功", "失败") else None,
                    "已归档" if status in ("成功", "失败") else None,
                    "local",
                    log,
                ),
            )
    conn.commit()
    conn.close()


def get_setting(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )
    conn.commit()


SOP_SCHEMA = """
CREATE TABLE IF NOT EXISTS sop_projects (
 id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), name TEXT NOT NULL,
 ssh_host_id TEXT NOT NULL, remote_root TEXT NOT NULL, local_work_dir TEXT NOT NULL,
 sop_template TEXT NOT NULL, isolation_mode TEXT NOT NULL, env_spec TEXT NOT NULL,
 max_mem_gb INTEGER NOT NULL, max_threads INTEGER NOT NULL, max_pull_mb INTEGER NOT NULL,
 auto_plot_prompt TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sop_jobs (
 id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES sop_projects(id) ON DELETE CASCADE,
 user_id INTEGER NOT NULL REFERENCES users(id), stage TEXT NOT NULL, status TEXT NOT NULL,
 command_preview TEXT NOT NULL, wrapped_command TEXT NOT NULL, deliverables_json TEXT NOT NULL DEFAULT '[]',
 synced_files_json TEXT NOT NULL DEFAULT '[]', log_tail TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
"""
