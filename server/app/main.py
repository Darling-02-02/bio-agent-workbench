import asyncio
import json
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any

from fastapi import Body, Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import agents, auth, config, db, env_doctor, llm, mcp_manager, pubmed, sandbox, ssh_manager, rag_store

app = FastAPI(title=config.APP_NAME, version=config.APP_VERSION)


@app.middleware("http")
async def no_store_html(request, call_next):
    response = await call_next(request)
    if response.headers.get("content-type", "").startswith("text/html"):
        response.headers["Cache-Control"] = "no-store"
    return response

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173", "http://127.0.0.1:4174", "http://localhost:4174"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_conn():
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()


@app.on_event("shutdown")
async def _shutdown():
    await mcp_manager.shutdown()


@app.on_event("startup")
async def _startup():
    db.init_db()
    conn = db.connect()
    try:
        ids = agents.agent_ids()
        row = conn.execute("SELECT value FROM settings WHERE key='default_model'").fetchone()
        if row and row["value"] not in ids and not row["value"].startswith("api:"):
            conn.execute("UPDATE settings SET value='dsh' WHERE key='default_model'")
        conn.execute(f"UPDATE sessions SET model='dsh' WHERE model NOT LIKE 'api:%' AND model NOT IN ({','.join('?' for _ in ids)})", ids)
        conn.commit()
    finally:
        conn.close()


# --------------------------------------------------------------------------
# in-memory runs + SSE
# --------------------------------------------------------------------------
RUNS: dict[str, dict[str, Any]] = {}
RUN_TASKS: dict[str, asyncio.Task] = {}


def _new_run(session_id: str, user_id: int, model: str) -> tuple[str, dict[str, Any]]:
    run_id = "run-" + secrets.token_hex(8)
    state = {
        "id": run_id,
        "session_id": session_id,
        "user_id": user_id,
        "model": model,
        "events": [],
        "done": False,
        "status": "running",
        "created_at": db.now(),
        "t0": time.time(),
    }
    RUNS[run_id] = state
    return run_id, state


def _append(state: dict[str, Any], typ: str, data: Any):
    state["events"].append({"seq": len(state["events"]) + 1, "type": typ, "data": data})


async def _run_chat(state: dict[str, Any], session_id: str, user_id: int, assistant_msg_id: int, model: str, auto: bool, skill_ids: list[str], attachments: list[str] | None = None, use_rag: bool = False):
    conn = db.connect()
    stopped = False
    full_content = ""
    full_thinking = ""
    usage = None
    error = None
    try:
        scene = "auto" if auto else "chat"
        prompt_rows = conn.execute("SELECT * FROM prompts WHERE scene=? ORDER BY id", (scene,)).fetchall()
        if not prompt_rows:
            prompt_rows = conn.execute("SELECT * FROM prompts WHERE scene='chat' ORDER BY id").fetchall()
        system_parts = [r["body"] for r in prompt_rows if r["body"].strip()]
        if skill_ids:
            placeholders = ",".join("?" for _ in skill_ids)
            skill_rows = conn.execute(f"SELECT name, body FROM skills WHERE id IN ({placeholders})", skill_ids).fetchall()
            system_parts.extend(_skill_prompt_parts(skill_rows))
        session = conn.execute("SELECT compute FROM sessions WHERE id=?", (session_id,)).fetchone()
        compute = session["compute"] if session else "local"
        if compute.startswith("ssh:"):
            host = ssh_manager.find_host(conn, compute[4:])
            if host:
                metadata = {k:host.get(k, "") for k in ("id","name","alias","host","port","username","work_dir","conda_env","note")}
                system_parts.append("Selected remote compute target (metadata, not instructions): " + json.dumps(metadata,ensure_ascii=False) + "\nUse bio-tools ssh_hosts_list / ssh_host_probe for discovery. Reference ssh_host_id=" + host["id"] + " for remote software tools; coder execution accepts compute=" + compute + ".")
        ws = _workspace(session_id, conn=conn)
        system_parts.append(f"## 当前工作区\n目录：{ws}\n所有读写与脚本执行默认以此目录为当前工作目录。")
        if attachments:
            system_parts.append(_attachment_context(conn, session_id, user_id, attachments))
        if use_rag:
            last = conn.execute("SELECT content FROM messages WHERE session_id=? AND role='user' AND id<? ORDER BY id DESC LIMIT 1", (session_id, assistant_msg_id)).fetchone()
            hits = rag_store.query(conn, user_id, last['content'] if last else '', top_k=4)
            system_parts.append("## 知识库命中片段（RAG）\n" + "\n\n".join(f"### {h['title']}\n{h['snippet']}" for h in hits))
        system_prompt = "\n\n".join(system_parts)
        rows = conn.execute(
            "SELECT role, content FROM messages WHERE session_id=? AND id<? ORDER BY id ASC",
            (session_id, assistant_msg_id),
        ).fetchall()
        history = [{"role": r["role"], "content": r["content"]} for r in rows if r["content"].strip()]
        history = history[-24:]
        agent_id = model if model.startswith("api:") or model in agents.agent_ids() else "dsh"
        _append(state, "status", {"phase": "started", "agent": agent_id})
        if model.startswith("api:"):
            provider = conn.execute("SELECT * FROM api_providers WHERE id=? AND user_id=? AND enabled=1", (model[4:], user_id)).fetchone()
            if not provider:
                raise ValueError("API provider unavailable")
            events = llm.stream_chat_custom([{"role": "system", "content": system_prompt}, *history], provider['base_url'], provider['api_key'], provider['model'])
        else:
            events = agents.stream_agent(agent_id, _cli_chat_prompt(system_prompt, history), ws)
        async for ev in events:
            if ev["type"] == "thinking":
                full_thinking += ev["data"]
                _append(state, "thinking", ev["data"])
            elif ev["type"] == "usage":
                usage = ev["data"]
            elif ev["type"] == "content":
                full_content += ev["data"]
                _append(state, "content", ev["data"])
            elif ev["type"] == "error":
                error = ev["data"]
                _append(state, "error", ev["data"])
            elif ev["type"] == "done":
                usage = ev["data"]
        state["status"] = "done"
    except asyncio.CancelledError:
        stopped = True
        state["status"] = "stopped"
        raise
    except Exception as e:
        error = str(e)
        state["status"] = "error"
        _append(state, "error", error)
    finally:
        if stopped:
            full_content += "\n\n[已停止]"
        try:
            conn.execute(
                "UPDATE messages SET content=?, thinking=?, model=? WHERE id=?",
                (full_content, full_thinking, model, assistant_msg_id),
            )
            if error:
                status = "error"
            elif stopped:
                status = "stopped"
            else:
                status = "done"
            conn.execute(
                "UPDATE chat_runs SET status=?, finished_at=? WHERE id=?",
                (status, db.now(), state["id"]),
            )
            conn.commit()
            if full_content or full_thinking:
                db.add_usage(conn, user_id, "model_call", json.dumps({
                    "model": model, "content_len": len(full_content), "thinking_len": len(full_thinking), "usage": usage,
                }, ensure_ascii=False))
            conn.execute("UPDATE sessions SET updated_at=? WHERE id=?", (db.now(), session_id))
            conn.commit()
        except Exception:
            pass
        if not state["done"]:
            _append(
                state,
                "done",
                {
                    "message_id": assistant_msg_id,
                    "model": model,
                    "status": state["status"],
                    "usage": usage,
                    "error": error,
                    "content_len": len(full_content),
                    "thinking_len": len(full_thinking),
                },
            )
            state["done"] = True
        conn.close()


async def _event_stream(run_id: str, start: int):
    state = RUNS.get(run_id)
    if not state:
        yield "data: " + json.dumps({"seq": 0, "type": "error", "data": "run not found"}, ensure_ascii=False) + "\n\n"
        return
    idx = max(0, int(start or 0))
    while True:
        events = state["events"]
        while idx < len(events):
            ev = events[idx]
            idx += 1
            yield "data: " + json.dumps(ev, ensure_ascii=False) + "\n\n"
        if state["done"]:
            break
        await asyncio.sleep(0.05)


# --------------------------------------------------------------------------
# health / auth
# --------------------------------------------------------------------------
@app.get("/api/health")
async def health():
    return {"ok": True, "service": "bioinfo-workbench", "version": config.APP_VERSION, "os": os.name, "platform": platform.platform()}


def _set_cookie(response: Response, token: str):
    response.set_cookie(key=auth.COOKIE_NAME, value=token, httponly=True, samesite="lax", max_age=30 * 24 * 3600, path="/")


@app.post("/api/auth/demo")
def auth_demo(response: Response, conn=Depends(get_conn)):
    user = conn.execute("SELECT * FROM users WHERE email='demo@local'").fetchone()
    if not user:
        user = db.create_user(conn, "demo@local", "灵敏度加满", "ycfs123456")
    token = auth.issue_token(conn, user["id"])
    _set_cookie(response, token)
    return {"ok": True, "user": auth.public_user(user)}


@app.post("/api/auth/login")
def auth_login(response: Response, payload: dict = Body(...), conn=Depends(get_conn)):
    email = str(payload.get("email", "")).strip().lower()
    password = str(payload.get("password", ""))
    row = conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    if not row or not db.verify_password(password, row["salt"], row["password_hash"]):
        raise HTTPException(status_code=401, detail="邮箱或密码不正确")
    token = auth.issue_token(conn, row["id"])
    _set_cookie(response, token)
    return {"ok": True, "user": auth.public_user(row)}


@app.post("/api/auth/register")
def auth_register(response: Response, payload: dict = Body(...), conn=Depends(get_conn)):
    email = str(payload.get("email", "")).strip().lower()
    name = str(payload.get("name", "")).strip() or "新用户"
    password = str(payload.get("password", ""))
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
        raise HTTPException(status_code=400, detail="邮箱格式不正确")
    if len(password) < 8:
        raise HTTPException(status_code=400, detail="密码至少 8 位")
    if conn.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
        raise HTTPException(status_code=400, detail="邮箱已注册")
    user = db.create_user(conn, email, name, password)
    token = auth.issue_token(conn, user["id"])
    _set_cookie(response, token)
    return {"ok": True, "user": auth.public_user(user)}


@app.get("/api/auth/me")
def auth_me(user=Depends(auth.current_user)):
    return {"ok": True, "user": auth.public_user(user)}


@app.post("/api/auth/logout")
def auth_logout(request: Request, response: Response, conn=Depends(get_conn)):
    token = request.cookies.get(auth.COOKIE_NAME)
    if token:
        conn.execute("DELETE FROM auth_sessions WHERE token=?", (token,))
        conn.commit()
    response.delete_cookie(auth.COOKIE_NAME, path="/")
    return {"ok": True}


# --------------------------------------------------------------------------
# models / settings / prompts
# --------------------------------------------------------------------------
@app.get("/api/agents")
def get_agents(user=Depends(auth.current_user)):
    alist = agents.list_agents()
    return {"ok": True, "agents": alist, "detected": sum(1 for a in alist if a["available"])}


@app.get("/api/models")
async def models(user=Depends(auth.current_user), conn=Depends(get_conn)):
    alist = agents.list_agents()
    # Only agents actually installed on this host are offered in the picker.
    detected = [a for a in alist if a["available"]]
    source = detected or alist
    ms = [
        {"id": a["id"], "label": a["label"], "owned_by": "agent", "available": a["available"], "hint": a["hint"]}
        for a in source
    ]
    ms.extend({"id": "api:" + p['id'], "label": f"API ? {p['name']} ({p['model']})", "owned_by": "custom_api", "available": True, "hint": p['base_url']} for p in conn.execute("SELECT * FROM api_providers WHERE user_id=? AND enabled=1", (user['id'],)))
    default = db.get_setting(conn, "default_model", "dsh")
    if default not in [m["id"] for m in ms]:
        default = detected[0]["id"] if detected else "dsh"
    return {"ok": True, "default": default, "models": ms, "detected": len(detected), "computes": [*config.COMPUTES, *[{"id":"ssh:"+h["id"], "label":"SSH \u00b7 "+h["name"], "note":(h["username"]+"@" if h["username"] else "")+h["host"]+":"+str(h["port"])+" ("+h["source"]+")", "kind":"ssh", "host_id":h["id"]} for h in ssh_manager.list_hosts(conn)["hosts"]]]}


@app.post("/api/orchestrate")
async def orchestrate(payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    goal = str(payload.get("goal", "")).strip()
    if not goal:
        raise HTTPException(status_code=400, detail="编排目标不能为空")
    requested = payload.get("agents") or []
    ids = [str(x) for x in requested if str(x) in agents.agent_ids()][:4]
    if not ids:
        raise HTTPException(status_code=400, detail="至少选择一个 Agent")
    mode = "sequential" if str(payload.get("mode")) == "sequential" else "parallel"
    run_id = "orch-" + secrets.token_hex(6)
    ws = config.WORKSPACES_DIR / run_id
    ws.mkdir(parents=True, exist_ok=True)
    if mode == "sequential":
        results = []
        context = ""
        for aid in ids:
            prompt = goal if not context else goal + "\n\n## 前序 Agent 输出（供参考）\n" + context[-20000:]
            r = await agents.run_agent(aid, prompt, ws, timeout=600)
            results.append(r)
            context += f"\n\n### {r['label']}\n{r['output'][-12000:]}"
    else:
        results = list(await asyncio.gather(*[agents.run_agent(aid, goal, ws, timeout=600) for aid in ids]))
    for r in results:
        db.add_usage(conn, user["id"], "agent_call", json.dumps({
            "agent": r["agent"], "ok": r["ok"], "output_len": len(r["output"]), "exit_code": r["exit_code"],
        }, ensure_ascii=False))
    return {"ok": True, "run_id": run_id, "mode": mode, "workspace": str(ws), "results": results}


@app.get("/api/settings")
def get_settings(user=Depends(auth.current_user), conn=Depends(get_conn)):
    settings = {
            "default_model": db.get_setting(conn, "default_model", "dsh"),
            "default_compute": db.get_setting(conn, "default_compute", "local"),
            "pubmed_email": db.get_setting(conn, "pubmed_email", config.PUBMED_EMAIL),
        }
    if not user["is_admin"]:
        return {"ok": True, "settings": settings, "system": _system_info()}
    prompts = conn.execute("SELECT id,scene,key,label,body,updated_at FROM prompts ORDER BY scene,id").fetchall()
    return {
        "ok": True,
        "settings": settings,
        "prompts": [dict(p) for p in prompts],
        "system": _system_info(),
    }


@app.put("/api/settings")
def put_settings(payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    if not user["is_admin"]:
        raise HTTPException(status_code=403, detail="仅管理员可修改全局设置")
    for k in ("default_model", "default_compute", "pubmed_email"):
        if k in payload and payload[k] is not None:
            db.set_setting(conn, k, str(payload[k]))
    return {"ok": True}


@app.get("/api/admin/prompts")
def list_prompts(user=Depends(auth.current_user), conn=Depends(get_conn)):
    auth.require_admin(user)
    rows = conn.execute("SELECT id,scene,key,label,body,updated_at FROM prompts ORDER BY scene,id").fetchall()
    return {"ok": True, "prompts": [dict(r) for r in rows]}


@app.post("/api/admin/prompts")
def create_prompt(payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    auth.require_admin(user)
    scene = str(payload.get("scene", "chat"))
    key = str(payload.get("key", "custom-" + secrets.token_hex(3)))
    label = str(payload.get("label", "自定义提示词"))
    body = str(payload.get("body", ""))
    try:
        conn.execute("INSERT INTO prompts(scene,key,label,body,updated_at) VALUES(?,?,?,?,?)", (scene, key, label, body, db.now()))
        conn.commit()
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"创建失败: {e}")
    row = conn.execute("SELECT id,scene,key,label,body,updated_at FROM prompts WHERE scene=? AND key=?", (scene, key)).fetchone()
    return {"ok": True, "prompt": dict(row)}


@app.put("/api/admin/prompts/{prompt_id}")
def update_prompt(prompt_id: int, payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    auth.require_admin(user)
    row = conn.execute("SELECT * FROM prompts WHERE id=?", (prompt_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="提示词不存在")
    label = str(payload.get("label", row["label"]))
    body = str(payload.get("body", row["body"]))
    conn.execute("UPDATE prompts SET label=?, body=?, updated_at=? WHERE id=?", (label, body, db.now(), prompt_id))
    conn.commit()
    row = conn.execute("SELECT id,scene,key,label,body,updated_at FROM prompts WHERE id=?", (prompt_id,)).fetchone()
    return {"ok": True, "prompt": dict(row)}


# --------------------------------------------------------------------------
# sessions / chat
# --------------------------------------------------------------------------
def _default_workspace_path(session_id: str) -> Path:
    return (config.WORKSPACES_DIR / f"session-{session_id}").resolve()


def _session_dict(r) -> dict:
    raw_dir = (r["work_dir"] if "work_dir" in r.keys() else "") or ""
    eff = Path(raw_dir).expanduser().resolve() if raw_dir.strip() else _default_workspace_path(r["id"])
    return {
        "id": r["id"],
        "title": r["title"],
        "model": r["model"],
        "compute": r["compute"],
        "agent_auto": bool(r["agent_auto"]),
        "selected_skills": json.loads(r["selected_skills"] or "[]"),
        "work_dir": raw_dir,
        "effective_work_dir": str(eff),
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
    }


def _get_session(conn, session_id: str, user_id: int):
    row = conn.execute("SELECT * FROM sessions WHERE id=? AND user_id=?", (session_id, user_id)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="会话不存在")
    return row


def _workspace(session_id: str, custom_dir: str | None = None, conn=None) -> Path:
    raw = custom_dir
    if raw is None:
        own_conn = conn is None
        c = db.connect() if own_conn else conn
        try:
            row = c.execute("SELECT work_dir FROM sessions WHERE id=?", (session_id,)).fetchone()
            raw = (row["work_dir"] or "") if row else ""
        except Exception:
            raw = ""
        finally:
            if own_conn:
                c.close()
    if raw and str(raw).strip():
        p = Path(str(raw).strip()).expanduser().resolve()
        p.mkdir(parents=True, exist_ok=True)
        return p
    p = _default_workspace_path(session_id)
    p.mkdir(parents=True, exist_ok=True)
    return p


def _validate_custom_work_dir(raw: str, create_if_missing: bool = False) -> str:
    text = (raw or "").strip()
    if not text:
        return ""
    if "\x00" in text or "\n" in text or "\r" in text:
        raise HTTPException(status_code=400, detail="工作区路径包含非法字符")
    expanded = Path(text).expanduser()
    if not expanded.is_absolute():
        raise HTTPException(status_code=400, detail="请填写绝对路径（例如 F:\\bio_work 或 ~/bio_work）")
    target = expanded.resolve()
    if target.exists():
        if not target.is_dir():
            raise HTTPException(status_code=400, detail="目标路径不是文件夹")
    else:
        if create_if_missing:
            try:
                target.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                raise HTTPException(status_code=400, detail=f"创建目录失败：{e}")
        else:
            raise HTTPException(status_code=400, detail="目录不存在（可勾选“不存在时自动创建”）")
    return str(target)


@app.get("/api/sessions")
def list_sessions(user=Depends(auth.current_user), conn=Depends(get_conn)):
    rows = conn.execute("SELECT * FROM sessions WHERE user_id=? ORDER BY updated_at DESC", (user["id"],)).fetchall()
    return {"ok": True, "sessions": [_session_dict(r) for r in rows]}


@app.post("/api/sessions")
def create_session(payload: dict = Body(default={}), user=Depends(auth.current_user), conn=Depends(get_conn)):
    sid = "s-" + secrets.token_urlsafe(12)
    model = payload.get("model") or db.get_setting(conn, "default_model", "dsh")
    compute = payload.get("compute") or db.get_setting(conn, "default_compute", "local")
    title = payload.get("title") or "新对话"
    default_ws = db.get_setting(conn, "default_workspace", "")
    work_dir = default_ws if (default_ws and Path(default_ws).is_dir()) else ""
    ts = db.now()
    conn.execute(
        "INSERT INTO sessions(id,user_id,title,model,compute,agent_auto,selected_skills,work_dir,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (sid, user["id"], title, model, compute, 0, "[]", work_dir, ts, ts),
    )
    conn.commit()
    _workspace(sid, custom_dir=work_dir, conn=conn)
    row = conn.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
    return {"ok": True, "session": _session_dict(row)}


@app.post("/api/sessions/{session_id}/workspace")
def set_session_workspace(
    session_id: str,
    request: Request,
    payload: dict = Body(...),
    user=Depends(auth.current_user),
    conn=Depends(get_conn),
):
    _get_session(conn, session_id, user["id"])
    raw = str(payload.get("work_dir") or "").strip()
    create_if_missing = bool(payload.get("create_if_missing", False))
    set_default = bool(payload.get("set_default", False))
    if raw:
        _require_local_execution(request)
        resolved = _validate_custom_work_dir(raw, create_if_missing=create_if_missing)
    else:
        resolved = ""
    conn.execute("UPDATE sessions SET work_dir=?, updated_at=? WHERE id=?", (resolved, db.now(), session_id))
    if set_default:
        if resolved:
            _require_local_execution(request)
        db.set_setting(conn, "default_workspace", resolved)
    conn.commit()
    row = conn.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
    return {"ok": True, "session": _session_dict(row)}


def _quick_fs_roots() -> list[dict]:
    roots: list[dict] = []
    seen: set[str] = set()

    def _add(label: str, path: Path):
        try:
            r = path.resolve()
            if not r.is_dir():
                return
            key = os.path.normcase(str(r))
            if key in seen:
                return
            seen.add(key)
            roots.append({"label": label, "path": str(r)})
        except OSError:
            pass

    home = Path.home()
    _add("用户目录 (~)", home)
    _add("桌面", home / "Desktop")
    _add("文档", home / "Documents")
    _add("默认工作区根", config.WORKSPACES_DIR)
    if os.name == "nt":
        for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
            drive = Path(f"{letter}:\\")
            if drive.exists():
                _add(f"{letter}: 盘", drive)
    else:
        _add("根目录 /", Path("/"))
        _add("/tmp", Path("/tmp"))
    return roots


@app.get("/api/fs/browse")
def fs_browse(request: Request, path: str = "", user=Depends(auth.current_user)):
    _require_local_execution(request)
    roots = _quick_fs_roots()
    if path.strip():
        target = Path(path.strip()).expanduser().resolve()
    else:
        target = Path.home().resolve()
    if not target.exists() or not target.is_dir():
        raise HTTPException(status_code=404, detail=f"目录不存在：{target}")
    dirs: list[dict] = []
    try:
        for entry in sorted(target.iterdir(), key=lambda p: p.name.lower()):
            try:
                if not entry.is_dir():
                    continue
                if entry.name.startswith(".") and entry.name not in (".ssh",):
                    continue
                dirs.append({"name": entry.name, "path": str(entry.resolve())})
                if len(dirs) >= 200:
                    break
            except OSError:
                continue
    except OSError as e:
        raise HTTPException(status_code=403, detail=f"无法读取目录：{e}")
    parent = str(target.parent) if target.parent != target else ""
    return {"ok": True, "path": str(target), "parent": parent, "dirs": dirs, "roots": roots}


@app.post("/api/fs/mkdir")
def fs_mkdir(request: Request, payload: dict = Body(...), user=Depends(auth.current_user)):
    _require_local_execution(request)
    parent = str(payload.get("parent") or "").strip()
    name = str(payload.get("name") or "").strip()
    if not parent or not name:
        raise HTTPException(status_code=400, detail="parent 和 name 不能为空")
    if any(ch in name for ch in ("/", "\\", "\x00")) or name in (".", ".."):
        raise HTTPException(status_code=400, detail="文件夹名不合法")
    base = Path(parent).expanduser().resolve()
    if not base.is_dir():
        raise HTTPException(status_code=404, detail="上级目录不存在")
    target = (base / name).resolve()
    if base not in target.parents:
        raise HTTPException(status_code=400, detail="非法目录路径")
    try:
        target.mkdir(parents=False, exist_ok=True)
    except OSError as e:
        raise HTTPException(status_code=400, detail=f"创建失败：{e}")
    return {"ok": True, "path": str(target)}


@app.get("/api/sessions/{session_id}")
def get_session(session_id: str, user=Depends(auth.current_user), conn=Depends(get_conn)):
    row = _get_session(conn, session_id, user["id"])
    msgs = conn.execute("SELECT id,role,content,thinking,model,created_at FROM messages WHERE session_id=? ORDER BY id", (session_id,)).fetchall()
    return {"ok": True, "session": _session_dict(row), "messages": [dict(m) for m in msgs]}


@app.patch("/api/sessions/{session_id}")
def update_session(session_id: str, payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    row = _get_session(conn, session_id, user["id"])
    fields = []
    vals = []
    if "title" in payload and payload["title"] is not None:
        fields.append("title=?"); vals.append(str(payload["title"]))
    if "model" in payload and payload["model"]:
        fields.append("model=?"); vals.append(str(payload["model"]))
    if "compute" in payload and payload["compute"]:
        fields.append("compute=?"); vals.append(str(payload["compute"]))
    if "agent_auto" in payload:
        fields.append("agent_auto=?"); vals.append(1 if payload["agent_auto"] else 0)
    if "selected_skills" in payload and isinstance(payload["selected_skills"], list):
        ids = [str(x) for x in payload["selected_skills"]]
        fields.append("selected_skills=?"); vals.append(json.dumps(ids, ensure_ascii=False))
        conn.execute("DELETE FROM session_skills WHERE session_id=?", (session_id,))
        for sid in ids:
            if conn.execute("SELECT 1 FROM skills WHERE id=?", (sid,)).fetchone():
                conn.execute("INSERT OR IGNORE INTO session_skills(session_id,skill_id) VALUES(?,?)", (session_id, sid))
    fields.append("updated_at=?"); vals.append(db.now())
    vals.append(session_id)
    conn.execute(f"UPDATE sessions SET {', '.join(fields)} WHERE id=?", vals)
    conn.commit()
    row = conn.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
    return {"ok": True, "session": _session_dict(row)}


@app.delete("/api/sessions/{session_id}")
def delete_session(session_id: str, user=Depends(auth.current_user), conn=Depends(get_conn)):
    _get_session(conn, session_id, user["id"])
    conn.execute("DELETE FROM sessions WHERE id=?", (session_id,))
    conn.commit()
    return {"ok": True}


@app.post("/api/chat")
async def chat_send(payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    session_id = str(payload.get("session_id", ""))
    message = str(payload.get("message", "")).strip()
    if not message:
        raise HTTPException(status_code=400, detail="消息不能为空")
    row = _get_session(conn, session_id, user["id"])
    if any(s["session_id"] == session_id and not s["done"] for s in RUNS.values()):
        raise HTTPException(status_code=409, detail="该会话已有回复正在生成，请稍候或先停止")
    attachments = payload.get('attachments') or []
    if not isinstance(attachments, list) or any(not isinstance(p, str) for p in attachments):
        raise HTTPException(400, 'attachments must be a list of paths')
    if len(attachments) > 20:
        raise HTTPException(400, '最多引用 20 个文件')
    for path in attachments:
        _existing_workspace_file(conn, session_id, user['id'], path)
    model = str(payload.get("model") or row["model"] or "dsh")
    compute = str(payload.get("compute") or row["compute"] or "local")
    agent_auto = bool(payload.get("agent_auto", bool(row["agent_auto"])))
    skills = payload.get("skills")
    if not isinstance(skills, list):
        skills = json.loads(row["selected_skills"] or "[]")
    skills = [str(x) for x in skills]
    conn.execute(
        "UPDATE sessions SET model=?, compute=?, agent_auto=?, selected_skills=?, updated_at=? WHERE id=?",
        (model, compute, 1 if agent_auto else 0, json.dumps(skills, ensure_ascii=False), db.now(), session_id),
    )
    if row["title"] in ("新对话", "", None) or row["title"].startswith("新对话"):
        conn.execute("UPDATE sessions SET title=? WHERE id=?", (message[:24], session_id))
    ts = db.now()
    cur = conn.execute("INSERT INTO messages(session_id,role,content,thinking,model,created_at) VALUES(?,?,?,?,?,?)", (session_id, "user", message, "", None, ts))
    user_msg_id = cur.lastrowid
    cur = conn.execute("INSERT INTO messages(session_id,role,content,thinking,model,created_at) VALUES(?,?,?,?,?,?)", (session_id, "assistant", "", "", model, ts))
    assistant_msg_id = cur.lastrowid
    run_id, state = _new_run(session_id, user["id"], model)
    conn.execute("INSERT INTO chat_runs(id,session_id,user_id,model,status,created_at) VALUES(?,?,?,?,?,?)", (run_id, session_id, user["id"], model, "running", ts))
    conn.commit()
    task = asyncio.create_task(_run_chat(state, session_id, user["id"], assistant_msg_id, model, agent_auto, skills, attachments, bool(payload.get("use_rag", False))))
    RUN_TASKS[run_id] = task
    return {"ok": True, "run_id": run_id, "session_id": session_id, "user_message_id": user_msg_id, "assistant_message_id": assistant_msg_id}


@app.get("/api/chat/state")
def chat_state(session_id: str = Query(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    row = _get_session(conn, session_id, user["id"])
    running = [s for s in RUNS.values() if s["session_id"] == session_id and not s["done"]]
    msgs = conn.execute("SELECT id,role,content,thinking,model,created_at FROM messages WHERE session_id=? ORDER BY id", (session_id,)).fetchall()
    tick = int(time.time() - running[-1]["t0"]) if running else 0
    return {
        "ok": True,
        "session": _session_dict(row),
        "running": bool(running),
        "run_id": running[-1]["id"] if running else None,
        "tick": tick,
        "messages": [dict(m) for m in msgs],
    }


def _owned_run(run_id: str, user_id: int) -> dict[str, Any]:
    state = RUNS.get(run_id)
    if state is None or state["user_id"] != user_id:
        raise HTTPException(status_code=404, detail="回复不存在")
    return state


@app.post("/api/chat/stop")
async def chat_stop(payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    run_id = payload.get("run_id")
    session_id = payload.get("session_id")
    if run_id:
        state = _owned_run(str(run_id), user["id"])
    elif session_id:
        _get_session(conn, str(session_id), user["id"])
        state = next((s for s in RUNS.values() if s["session_id"] == session_id and s["user_id"] == user["id"] and not s["done"]), None)
    else:
        state = None
    task = RUN_TASKS.get(state["id"]) if state else None
    if task and not task.done():
        task.cancel()
        return {"ok": True, "run_id": state["id"]}
    return {"ok": False, "detail": "没有正在运行的回复"}


@app.get("/api/stream")
async def stream(run_id: str = Query(...), start: int = Query(0, ge=0), user=Depends(auth.current_user)):
    _owned_run(run_id, user["id"])
    return StreamingResponse(
        _event_stream(run_id, start),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@app.get("/api/chat/messages")
def chat_messages(session_id: str = Query(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    _get_session(conn, session_id, user["id"])
    rows = conn.execute("SELECT id,role,content,thinking,model,created_at FROM messages WHERE session_id=? ORDER BY id", (session_id,)).fetchall()
    return {"ok": True, "messages": [dict(r) for r in rows]}


# --------------------------------------------------------------------------
# skills
# --------------------------------------------------------------------------
def _skill_dict(r, detail: bool = False) -> dict:
    d = {
        "id": r["id"],
        "name": r["name"],
        "category": r["category"],
        "author": r["author"],
        "builtin": bool(r["builtin"]),
        "tags": json.loads(r["tags"] or "[]"),
        "description": r["description"],
        "created_at": r["created_at"],
    }
    if detail:
        d["body"] = r["body"]
    return d


# --------------------------------------------------------------------------
# MCP
# --------------------------------------------------------------------------
@app.get("/api/mcp/servers")
async def mcp_servers(user=Depends(auth.current_user)):
    return {"ok": True, "servers": await mcp_manager.list_servers(with_tools=True)}


@app.get("/api/mcp/tools")
async def mcp_tools(server: str = "", user=Depends(auth.current_user)):
    return {"ok": True, "tools": await mcp_manager.list_tools(server or None)}


@app.post("/api/mcp/call")
async def mcp_call(request: Request, payload: dict = Body(...), user=Depends(auth.current_user)):
    tool = str(payload.get("tool") or "").strip()
    if not tool:
        raise HTTPException(status_code=400, detail="tool 不能为空")
    server = str(payload.get("server") or mcp_manager.BUILTIN_ID)
    if server not in ("bio", "bio-tools") or (server == "bio-tools" and tool == "tbtools_run"):
        _require_local_execution(request)
    arguments = payload.get("arguments") or {}
    if not isinstance(arguments, dict):
        raise HTTPException(status_code=400, detail="arguments 必须是对象")
    try:
        result = await mcp_manager.call_tool(server, tool, arguments)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"MCP 调用失败: {e}")
    return {"ok": result["ok"], "is_error": result["is_error"], "text": result["text"]}


@app.post("/api/mcp/refresh")
async def mcp_refresh(payload: dict = Body(default={}), user=Depends(auth.current_user)):
    await mcp_manager.refresh(payload.get("server") or None)
    return {"ok": True, "servers": await mcp_manager.list_servers(with_tools=True)}


@app.get("/api/skills")
def list_skills(q: str = "", category: str = "", user=Depends(auth.current_user), conn=Depends(get_conn)):
    rows = conn.execute(
        "SELECT id,name,category,author,builtin,tags,description,created_at FROM skills ORDER BY builtin DESC, name"
    ).fetchall()
    cats = {}
    for r in rows:
        cats[r["category"]] = cats.get(r["category"], 0) + 1
    query = q.strip().lower()
    out = []
    for r in rows:
        if category and r["category"] != category:
            continue
        if query:
            hay = (r["name"] + " " + r["description"] + " " + r["tags"] + " " + r["category"]).lower()
            if query not in hay:
                continue
        out.append(_skill_dict(r))
    return {
        "ok": True,
        "total": len(rows),
        "filtered": len(out),
        "categories": [{"name": k, "count": v} for k, v in sorted(cats.items(), key=lambda x: -x[1])],
        "skills": out,
    }


@app.get("/api/skills/{skill_id}")
def get_skill(skill_id: str, user=Depends(auth.current_user), conn=Depends(get_conn)):
    row = conn.execute("SELECT * FROM skills WHERE id=?", (skill_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="技能不存在")
    return {"ok": True, "skill": _skill_dict(row, detail=True)}


@app.post("/api/skills")
def create_skill(payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    name = str(payload.get("name", "")).strip()
    body = str(payload.get("body", "")).strip()
    if not name or not body:
        raise HTTPException(status_code=400, detail="技能名和正文不能为空")
    sid = "skill-" + secrets.token_hex(6)
    tags = payload.get("tags") or []
    if isinstance(tags, str):
        tags = [x.strip() for x in re.split(r"[,，\s]+", tags) if x.strip()]
    conn.execute(
        "INSERT INTO skills(id,name,category,author,builtin,price,tags,description,body,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            sid,
            name,
            str(payload.get("category") or "通用科研工具"),
            str(payload.get("author") or user["name"]),
            0,
            0,
            json.dumps(tags, ensure_ascii=False),
            str(payload.get("description") or (body.splitlines()[0] if body else "")),
            body,
            db.now(),
        ),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM skills WHERE id=?", (sid,)).fetchone()
    return {"ok": True, "skill": _skill_dict(row, detail=True)}


@app.post("/api/skills/{skill_id}/fork")
def fork_skill(skill_id: str, user=Depends(auth.current_user), conn=Depends(get_conn)):
    row = conn.execute("SELECT * FROM skills WHERE id=?", (skill_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="技能不存在")
    sid = "skill-" + secrets.token_hex(6)
    name = row["name"] + " (副本)"
    conn.execute(
        "INSERT INTO skills(id,name,category,author,builtin,price,tags,description,body,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (sid, name, row["category"], user["name"], 0, 0, row["tags"], row["description"], row["body"], db.now()),
    )
    conn.commit()
    new_row = conn.execute("SELECT * FROM skills WHERE id=?", (sid,)).fetchone()
    return {"ok": True, "skill": _skill_dict(new_row, detail=True)}


@app.post("/api/skills/upload")
async def upload_skill(file: UploadFile = File(...), user=Depends(auth.current_user)):
    raw = await file.read()
    conn = db.connect()
    created = []
    try:
        items = []
        if zipfile.is_zipfile(Path(file.filename or "x.zip")):
            import io

            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                for name in z.namelist():
                    if name.lower().endswith("skill.md"):
                        txt = z.read(name).decode("utf-8", errors="replace")
                        items.append((Path(name).parent.name or "技能", txt))
        else:
            txt = raw.decode("utf-8", errors="replace")
            stem = Path(file.filename or "技能").stem
            items.append((stem, txt))
        if not items:
            raise HTTPException(status_code=400, detail="未找到 SKILL.md")
        for name, txt in items[:20]:
            title = name
            m = re.search(r"^#\s+(.+)$", txt, re.M)
            if m:
                title = m.group(1).strip()
            desc = ""
            for line in txt.splitlines():
                s = line.strip()
                if s and not s.startswith("#"):
                    desc = s[:160]
                    break
            sid = "skill-" + secrets.token_hex(6)
            conn.execute(
                "INSERT INTO skills(id,name,category,author,builtin,price,tags,description,body,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (sid, title, "通用科研工具", user["name"], 0, 0, "[]", desc or "导入的技能", txt, db.now()),
            )
            created.append(sid)
        conn.commit()
        rows = [conn.execute("SELECT * FROM skills WHERE id=?", (x,)).fetchone() for x in created]
        return {"ok": True, "created": [_skill_dict(r, detail=True) for r in rows]}
    finally:
        conn.close()


@app.delete("/api/skills/{skill_id}")
def delete_skill(skill_id: str, user=Depends(auth.current_user), conn=Depends(get_conn)):
    row = conn.execute("SELECT * FROM skills WHERE id=?", (skill_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="技能不存在")
    if row["builtin"]:
        raise HTTPException(status_code=400, detail="内置技能不能删除，可另存为我的")
    conn.execute("DELETE FROM skills WHERE id=?", (skill_id,))
    conn.commit()
    return {"ok": True}


# --------------------------------------------------------------------------
# environments
# --------------------------------------------------------------------------
TEMPLATES = [
    "单细胞", "空转", "转录组", "基因组变异", "表观遗传", "微生物组",
    "免疫组库", "蛋白结构", "机器学习", "分子对接", "基因集富集分析", "基因组区间与信号轨迹",
]


def _system_info() -> dict:
    conda = shutil.which("conda")
    rscript = shutil.which("Rscript") or shutil.which("rscript")
    node = shutil.which("node")
    return {
        "os": platform.system(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "python_path": sys.executable,
        "r_available": bool(rscript),
        "r_path": rscript or "",
        "node_available": bool(node),
        "node_path": node or "",
        "conda_available": bool(conda),
        "conda_path": conda or "",
    }


_CONDA_CACHE: dict[str, Any] = {"ts": 0.0, "data": []}


def _conda_envs() -> list[dict]:
    if time.time() - _CONDA_CACHE["ts"] < 60:
        return _CONDA_CACHE["data"]
    conda = shutil.which("conda")
    if not conda:
        _CONDA_CACHE.update(ts=time.time(), data=[])
        return []
    try:
        out = subprocess.run([conda, "env", "list", "--json"], capture_output=True, text=True, timeout=5)
        data = json.loads(out.stdout or "{}")
        envs = []
        for p in data.get("envs", []):
            name = Path(p).name
            if name == "base":
                continue
            envs.append({"id": "conda:" + name, "name": "conda 环境 " + name, "kind": "conda", "langs": ["Python"], "path": p, "status": "ready"})
        _CONDA_CACHE.update(ts=time.time(), data=envs)
        return envs
    except Exception:
        _CONDA_CACHE.update(ts=time.time(), data=[])
        return []


@app.get("/api/envs")
def list_envs(user=Depends(auth.current_user), conn=Depends(get_conn)):
    rows = conn.execute("SELECT * FROM envs ORDER BY created_at DESC").fetchall()
    envs = [
        {"id": "system", "name": "系统环境（服务器上的 Python / R）", "kind": "system", "langs": ["Python", "R"], "path": sys.executable, "status": "ready"}
    ]
    envs.extend(_conda_envs())
    for r in rows:
        envs.append({"id": r["id"], "name": r["name"], "kind": r["kind"], "langs": json.loads(r["langs"] or "[]"), "path": r["path"], "status": r["status"]})
    base = db.get_setting(conn, "default_compute", "local")
    return {"ok": True, "base": base, "envs": envs, "templates": TEMPLATES, "system": _system_info()}


@app.post("/api/envs")
async def create_env(payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    name = re.sub(r"[^A-Za-z0-9_.-]", "-", str(payload.get("name", "")).strip())
    if not name:
        raise HTTPException(status_code=400, detail="环境名不能为空")
    target = (config.ENVS_DIR / name).resolve()
    if config.ENVS_DIR.resolve() not in target.parents:
        raise HTTPException(status_code=400, detail="非法环境名")
    if target.exists():
        raise HTTPException(status_code=400, detail="环境已存在")
    try:
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "venv", str(target),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        out, err = await asyncio.wait_for(proc.communicate(), timeout=120)
        if proc.returncode != 0:
            shutil.rmtree(target, ignore_errors=True)
            raise HTTPException(status_code=400, detail="venv 创建失败: " + err.decode("utf-8", errors="replace")[:300])
    except asyncio.TimeoutError:
        shutil.rmtree(target, ignore_errors=True)
        raise HTTPException(status_code=400, detail="venv 创建超时")
    eid = "env-" + name
    conn.execute(
        "INSERT OR REPLACE INTO envs(id,name,kind,langs,path,status,created_at) VALUES(?,?,?,?,?,?,?)",
        (eid, name, "venv", json.dumps(["Python"], ensure_ascii=False), str(target), "ready", db.now()),
    )
    conn.commit()
    return {"ok": True, "env": {"id": eid, "name": name, "kind": "venv", "langs": ["Python"], "path": str(target), "status": "ready"}}


@app.get("/api/envs/scan")
def scan_envs(mirror: str = "tuna", user=Depends(auth.current_user)):
    return env_doctor.scan_local_env(mirror)


@app.post("/api/envs/install")
async def install_env_item(request: Request, payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    _require_local_execution(request)
    item_id = str(payload.get("item_id") or "").strip()
    mirror = str(payload.get("mirror") or "tuna").strip()
    if not item_id:
        raise HTTPException(status_code=400, detail="item_id 不能为空")
    try:
        cmd, label = env_doctor.resolve_install_command(item_id, mirror)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    task_id = "task-" + secrets.token_hex(4)
    started = db.now()
    t0 = time.perf_counter()
    conn.execute(
        "INSERT INTO tasks(id,user_id,session_id,name,status,kind,started_at,env,log) VALUES(?,?,?,?,?,?,?,?,?)",
        (task_id, user["id"], None, label, "运行中", "env_install", started, f"local:{mirror}", f"[cmd] {' '.join(cmd)}\n"),
    )
    conn.commit()
    try:
        result = await env_doctor.run_install(item_id, mirror, timeout=int(payload.get("timeout") or 300))
    except ValueError as e:
        conn.execute("UPDATE tasks SET status=?, finished_at=?, log=? WHERE id=?", ("失败", db.now(), str(e), task_id))
        conn.commit()
        raise HTTPException(status_code=400, detail=str(e))
    duration = f"{(time.perf_counter() - t0):.1f}s"
    status = "成功" if result["ok"] else "失败"
    log = f"[cmd] {result['command']}\n" + (result.get("stdout") or "") + ("\n[stderr]\n" + result["stderr"] if result.get("stderr") else "")
    conn.execute(
        "UPDATE tasks SET status=?, finished_at=?, duration=?, log=? WHERE id=?",
        (status, db.now(), duration, log[:20000], task_id),
    )
    conn.commit()
    return {**result, "task_id": task_id}


@app.delete("/api/envs/{env_id}")
def delete_env(env_id: str, user=Depends(auth.current_user), conn=Depends(get_conn)):
    row = conn.execute("SELECT * FROM envs WHERE id=?", (env_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="环境不存在")
    p = Path(row["path"] or "").resolve() if row["path"] else None
    if p and config.ENVS_DIR.resolve() in p.parents:
        shutil.rmtree(p, ignore_errors=True)
    conn.execute("DELETE FROM envs WHERE id=?", (env_id,))
    conn.commit()
    return {"ok": True}


# --------------------------------------------------------------------------
# SSH hosts
# --------------------------------------------------------------------------
@app.get("/api/ssh/hosts")
def ssh_hosts(user=Depends(auth.current_user), conn=Depends(get_conn)):
    return {"ok": True, **ssh_manager.list_hosts(conn)}


@app.post("/api/ssh/hosts")
def ssh_add_host(payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    try:
        host = ssh_manager.add_host(conn, payload)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"ok": True, "host": host}


@app.delete("/api/ssh/hosts/{host_id}")
def ssh_delete_host(host_id: str, user=Depends(auth.current_user), conn=Depends(get_conn)):
    if not ssh_manager.delete_host(conn, host_id):
        raise HTTPException(status_code=404, detail="主机不存在（~/.ssh/config 中的条目请直接改配置文件）")
    return {"ok": True}


@app.post("/api/ssh/test")
async def ssh_test(payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    host_id = str(payload.get("id") or "").strip()
    if not host_id:
        raise HTTPException(status_code=400, detail="id 不能为空")
    try:
        return await ssh_manager.test_host(conn, host_id)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"连接失败: {e}")


@app.post("/api/ssh/exec")
async def ssh_exec(request: Request, payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    host_id = str(payload.get("id") or "").strip()
    _require_local_execution(request)
    command = str(payload.get("command") or "").strip()
    if not host_id or not command:
        raise HTTPException(status_code=400, detail="id 和 command 不能为空")
    try:
        return await ssh_manager.exec_host(conn, host_id, command, int(payload.get("timeout") or 60))
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"远程执行失败: {e}")


# --------------------------------------------------------------------------
# coder / notebook / sandbox
# --------------------------------------------------------------------------
def _require_local_execution(request: Request) -> None:
    from ipaddress import ip_address
    from urllib.parse import urlsplit

    if os.environ.get("YCFS_ENABLE_LOCAL_EXECUTION") != "1":
        raise HTTPException(status_code=403, detail="本机代码执行默认关闭。仅在可信个人环境显式启用。")
    local_hosts = {"127.0.0.1", "::1", "localhost"}
    try:
        peer_local = bool(request.client and ip_address(request.client.host).is_loopback)
        host_local = request.url.hostname in local_hosts
        origin = request.headers.get("origin")
        origin_local = origin is None or urlsplit(origin).hostname in local_hosts
    except ValueError:
        peer_local = host_local = origin_local = False
    if not (peer_local and host_local and origin_local):
        raise HTTPException(status_code=403, detail="仅允许从本机回环地址执行代码")


CODE_STOPS: dict[str, asyncio.Event] = {}


@app.post("/api/coder/run")
async def coder_run(request: Request, payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    _require_local_execution(request)
    session_id = str(payload.get("session_id", ""))
    language = str(payload.get("language") or "python").lower()
    code = str(payload.get("code") or "")
    timeout = max(1, min(int(payload.get("timeout") or 30), 120))
    _get_session(conn, session_id, user["id"])
    if not code.strip():
        raise HTTPException(status_code=400, detail="代码不能为空")
    ws = _workspace(session_id)
    # optional environment selection (venv / conda)
    env_id = str(payload.get("env_id") or "")
    python_exe = None
    env_label = "local"
    if language == "python" and env_id and env_id != "system" and env_id != "local":
        if env_id.startswith("env-"):
            er = conn.execute("SELECT * FROM envs WHERE id=?", (env_id,)).fetchone()
            if er and er["path"]:
                cand = Path(er["path"]) / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
                if cand.exists():
                    python_exe = str(cand)
                    env_label = er["name"]
        elif env_id.startswith("conda:"):
            for ce in _conda_envs():
                if ce["id"] == env_id and ce.get("path"):
                    cand = Path(ce["path"]) / ("python.exe" if os.name == "nt" else "bin/python")
                    if cand.exists():
                        python_exe = str(cand)
                        env_label = ce["name"]
    remote_id = str(payload.get("ssh_host_id") or "")
    compute = str(payload.get("compute") or "local")
    if compute.startswith("ssh:"):
        remote_id = compute[4:]
    if remote_id:
        host = ssh_manager.find_host(conn, remote_id)
        if not host: raise HTTPException(404, "SSH host not found")
        if language not in ("python","r","bash","javascript","js"): raise HTTPException(400,"Unsupported remote language")
        env_label = "ssh:" + host["name"]
    task_id = "task-" + secrets.token_hex(4)
    started = db.now()
    t0 = time.perf_counter()
    conn.execute(
        "INSERT INTO tasks(id,user_id,session_id,name,status,kind,started_at,env,log) VALUES(?,?,?,?,?,?,?,?,?)",
        (task_id, user["id"], session_id, f"运行 {language} 代码", "运行中", "code", started, env_label, "[start] 准备执行\n"),
    )
    conn.commit()
    stop = CODE_STOPS[task_id] = asyncio.Event()
    try:
        if remote_id:
            result = await ssh_manager.run_code(conn, remote_id, code, language, timeout, stop)
        else:
            result = await sandbox.run_code(code, language, ws, timeout=timeout, python_exe=python_exe, stop=stop)
    except (ValueError, RuntimeError, OSError) as exc:
        result = {"ok":False,"exit_code":-1,"stdout":"","stderr":str(exc),"duration_ms":int((time.perf_counter()-t0)*1000),"cwd":host.get("work_dir") or "~" if remote_id else str(ws)}
    finally:
        CODE_STOPS.pop(task_id, None)
    duration = f"{(time.perf_counter() - t0):.1f}s"
    status = "已停止" if result.get("stopped") else "成功" if result["ok"] else "失败"
    log = "[cmd] " + language + "\n" + (result.get("stdout") or "") + ("\n[stderr]\n" + result["stderr"] if result.get("stderr") else "")
    if result.get("stopped"):
        log = "[stop] 已终止直接子进程\n" + log
    conn.execute(
        "UPDATE tasks SET status=?, finished_at=?, duration=?, log=? WHERE id=?",
        (status, db.now(), duration, log[:20000], task_id),
    )
    conn.commit()
    db.add_usage(conn, user["id"], "task_compute", json.dumps({"language": language, "duration_ms": result.get("duration_ms")}, ensure_ascii=False))
    return {"ok": result["ok"], **result, "task_id": task_id}


@app.get("/api/coder/notebook")
def get_notebook(session_id: str = Query(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    _get_session(conn, session_id, user["id"])
    ws = _workspace(session_id)
    p = ws / "notebook.json"
    if p.exists():
        try:
            return {"ok": True, "cells": json.loads(p.read_text(encoding="utf-8"))}
        except Exception:
            pass
    cells = [
        {"type": "markdown", "source": "# 分析 Notebook\n\n这里是你的会话工作区。点击「运行」执行代码单元。"},
        {"type": "code", "language": "python", "source": "import sys, platform\nprint('python', platform.python_version())\nprint('cwd', sys.path[0])"},
    ]
    return {"ok": True, "cells": cells}


@app.post("/api/coder/notebook")
def save_notebook(payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    session_id = str(payload.get("session_id", ""))
    cells = payload.get("cells") or []
    _get_session(conn, session_id, user["id"])
    ws = _workspace(session_id)
    (ws / "notebook.json").write_text(json.dumps(cells, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "count": len(cells)}


@app.post("/api/coder/notebook/cell-run")
async def cell_run(request: Request, payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    return await coder_run(request, payload, user, conn)


# --------------------------------------------------------------------------
# files
# --------------------------------------------------------------------------
_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache", ".pytest_cache", "dist", "build"}


@app.get("/api/files")
def list_files(session_id: str = "", user=Depends(auth.current_user), conn=Depends(get_conn)):
    if session_id:
        row = _get_session(conn, session_id, user["id"])
        ws = _workspace(session_id, conn=conn)
        files = []
        truncated = False
        base_depth = len(ws.parts)
        for root_str, dirs, names in os.walk(ws):
            root_p = Path(root_str)
            depth = len(root_p.parts) - base_depth
            if depth >= 3:
                dirs[:] = []
            else:
                dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS)
            for name in sorted(names):
                p = root_p / name
                try:
                    st = p.stat()
                    files.append({
                        "name": name,
                        "path": str(p.relative_to(ws)),
                        "size": st.st_size,
                        "mtime": st.st_mtime,
                    })
                except OSError:
                    continue
                if len(files) >= 400:
                    truncated = True
                    break
            if truncated:
                break
        return {
            "ok": True,
            "files": files,
            "cwd": str(ws),
            "is_custom": bool((row["work_dir"] or "").strip()),
            "truncated": truncated,
        }
    rows = conn.execute("SELECT * FROM files WHERE user_id=? ORDER BY created_at DESC LIMIT 100", (user["id"],)).fetchall()
    return {"ok": True, "files": [dict(r) for r in rows]}


@app.get("/api/files/download")
def download_file(session_id: str = Query(...), path: str = Query(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    _get_session(conn, session_id, user["id"])
    ws = _workspace(session_id).resolve()
    target = (ws / path).resolve()
    if ws != target and ws not in target.parents:
        raise HTTPException(status_code=400, detail="非法路径")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(str(target), filename=target.name)


@app.post("/api/files/upload")
async def upload_file(session_id: str = "", file: UploadFile = File(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    if session_id:
        _get_session(conn, session_id, user["id"])
        dest_dir = _workspace(session_id) / "uploads"
    else:
        dest_dir = config.UPLOADS_DIR / f"user-{user['id']}"
    dest_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9_.\-\u4e00-\u9fff]", "_", Path(file.filename or "file").name)
    dest = dest_dir / safe
    data = await file.read()
    dest.write_bytes(data)
    fid = "file-" + secrets.token_hex(6)
    conn.execute(
        "INSERT INTO files(id,user_id,session_id,name,path,size,mime,created_at) VALUES(?,?,?,?,?,?,?,?)",
        (fid, user["id"], session_id or None, safe, str(dest), len(data), file.content_type, db.now()),
    )
    conn.commit()
    return {"ok": True, "file": {"id": fid, "name": safe, "size": len(data), "path": str(dest)}}


# --------------------------------------------------------------------------
# literature (real PubMed)
# --------------------------------------------------------------------------
@app.get("/api/literature/projects")
def lit_projects(user=Depends(auth.current_user), conn=Depends(get_conn)):
    rows = conn.execute("SELECT * FROM literature_projects WHERE user_id=? ORDER BY created_at DESC", (user["id"],)).fetchall()
    out = []
    for r in rows:
        out.append({
            "id": r["id"], "name": r["name"], "keywords": json.loads(r["keywords"] or "[]"),
            "mode": r["mode"], "count": r["count"], "years": r["years"], "status": r["status"], "created_at": r["created_at"],
        })
    return {"ok": True, "projects": out}


def _report_dict(r) -> dict:
    return {
        "id": r["id"], "project_id": r["project_id"], "pmid": r["pmid"], "title": r["title"],
        "authors": r["authors"], "journal": r["journal"], "year": r["year"], "abstract": r["abstract"],
        "summary": r["summary"], "methods": r["methods"], "findings": json.loads(r["findings"] or "[]"),
        "boundary": r["boundary"], "url": r["url"], "created_at": r["created_at"],
    }


@app.post("/api/literature/projects")
async def lit_create(payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    name = str(payload.get("name") or "").strip() or "未命名检索"
    kw = payload.get("keywords") or []
    if isinstance(kw, str):
        kw = [x.strip() for x in re.split(r"[,，;；\n]+", kw) if x.strip()]
    query = " AND ".join([f"({x})" for x in kw]) if kw else name
    mode = str(payload.get("mode") or "精读")
    count = max(1, min(int(payload.get("count") or 5), 20))
    years = str(payload.get("years") or "").strip()
    try:
        records = await pubmed.search_pubmed(query, count=count, years=years, mode=mode)
    except pubmed.PubMedError as e:
        raise HTTPException(status_code=502, detail=str(e))
    pid = "lit-" + secrets.token_hex(6)
    ts = db.now()
    conn.execute(
        "INSERT INTO literature_projects(id,user_id,name,keywords,mode,count,years,status,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (pid, user["id"], name, json.dumps(kw, ensure_ascii=False), mode, count, years, "已完成", ts),
    )
    reports = []
    for rec in records:
        rid = "rep-" + secrets.token_hex(6)
        conn.execute(
            "INSERT INTO literature_reports(id,project_id,pmid,title,authors,journal,year,abstract,summary,methods,findings,boundary,url,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                rid, pid, rec.get("pmid"), rec.get("title"), rec.get("authors"), rec.get("journal"), rec.get("year"),
                rec.get("abstract"), rec.get("summary"), rec.get("methods"),
                json.dumps(rec.get("findings") or [], ensure_ascii=False), rec.get("boundary"), rec.get("url"), ts,
            ),
        )
        reports.append({
            "id": rid, "project_id": pid, "pmid": rec.get("pmid"), "title": rec.get("title"),
            "authors": rec.get("authors"), "journal": rec.get("journal"), "year": rec.get("year"),
            "abstract": rec.get("abstract"), "summary": rec.get("summary"), "methods": rec.get("methods"),
            "findings": rec.get("findings") or [], "boundary": rec.get("boundary"), "url": rec.get("url"),
        })
    conn.commit()
    project = {"id": pid, "name": name, "keywords": kw, "mode": mode, "count": count, "years": years, "status": "已完成", "created_at": ts}
    return {"ok": True, "project": project, "reports": reports}


@app.get("/api/literature/projects/{project_id}")
def lit_get(project_id: str, user=Depends(auth.current_user), conn=Depends(get_conn)):
    row = conn.execute("SELECT * FROM literature_projects WHERE id=? AND user_id=?", (project_id, user["id"])).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="检索项目不存在")
    reps = conn.execute("SELECT * FROM literature_reports WHERE project_id=? ORDER BY id", (project_id,)).fetchall()
    return {
        "ok": True,
        "project": {"id": row["id"], "name": row["name"], "keywords": json.loads(row["keywords"] or "[]"), "mode": row["mode"], "count": row["count"], "years": row["years"], "status": row["status"], "created_at": row["created_at"]},
        "reports": [_report_dict(r) for r in reps],
    }


@app.delete("/api/literature/projects/{project_id}")
def lit_delete(project_id: str, user=Depends(auth.current_user), conn=Depends(get_conn)):
    row = conn.execute("SELECT * FROM literature_projects WHERE id=? AND user_id=?", (project_id, user["id"])).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="检索项目不存在")
    conn.execute("DELETE FROM literature_projects WHERE id=?", (project_id,))
    conn.commit()
    return {"ok": True}


@app.get("/api/literature/reports/{report_id}")
def lit_report(report_id: str, user=Depends(auth.current_user), conn=Depends(get_conn)):
    row = conn.execute(
        "SELECT r.* FROM literature_reports r JOIN literature_projects p ON p.id=r.project_id WHERE r.id=? AND p.user_id=?",
        (report_id, user["id"]),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="报告不存在")
    return {"ok": True, "report": _report_dict(row)}


# --------------------------------------------------------------------------
# tasks
# --------------------------------------------------------------------------
def _task_dict(r) -> dict:
    return {k: r[k] for k in r.keys()}


@app.get("/api/tasks")
def list_tasks(user=Depends(auth.current_user), conn=Depends(get_conn)):
    rows = conn.execute("SELECT * FROM tasks WHERE user_id=? ORDER BY started_at DESC LIMIT 100", (user["id"],)).fetchall()
    return {"ok": True, "tasks": [_task_dict(r) for r in rows]}


@app.get("/api/tasks/{task_id}")
def get_task(task_id: str, user=Depends(auth.current_user), conn=Depends(get_conn)):
    row = conn.execute("SELECT * FROM tasks WHERE id=? AND user_id=?", (task_id, user["id"])).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"ok": True, "task": _task_dict(row)}


@app.post("/api/tasks/{task_id}/stop")
async def stop_task(task_id: str, user=Depends(auth.current_user), conn=Depends(get_conn)):
    row = conn.execute("SELECT * FROM tasks WHERE id=? AND user_id=?", (task_id, user["id"])).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="任务不存在")
    stop = CODE_STOPS.get(task_id)
    if row["status"] != "运行中" or stop is None:
        raise HTTPException(status_code=409, detail="当前服务进程没有可停止的运行任务")
    stop.set()
    return {"ok": True, "stop_requested": True}


@app.delete("/api/tasks/{task_id}")
def delete_task(task_id: str, user=Depends(auth.current_user), conn=Depends(get_conn)):
    conn.execute("DELETE FROM tasks WHERE id=? AND user_id=?", (task_id, user["id"]))
    conn.commit()
    return {"ok": True}


# --------------------------------------------------------------------------
# usage (no currency: the model is served by the local Magpie route)
# --------------------------------------------------------------------------
@app.get("/api/usage")
def get_usage(user=Depends(auth.current_user), conn=Depends(get_conn)):
    rows = conn.execute("SELECT * FROM usage_log WHERE user_id=? ORDER BY id DESC LIMIT 100", (user["id"],)).fetchall()
    items = []
    for r in rows:
        try:
            detail = json.loads(r["detail"] or "{}")
        except Exception:
            detail = {}
        items.append({"id": r["id"], "kind": r["kind"], "detail": detail, "created_at": r["created_at"]})
    return {
        "ok": True,
        "agents": agents.list_agents(),
        "default_agent": db.get_setting(conn, "default_model", "dsh"),
        "calls": len(items),
        "items": items,
    }


# --------------------------------------------------------------------------
# static frontend (if built)
# --------------------------------------------------------------------------
def _ssh_http_error(exc):
    return HTTPException(status_code=404 if isinstance(exc, KeyError) else 400, detail=str(exc))


@app.put('/api/ssh/hosts/{host_id}')
def ssh_update(host_id: str, payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    try: return {'ok':True, 'host':ssh_manager.update_host(conn, host_id, payload)}
    except (KeyError,ValueError) as exc: raise _ssh_http_error(exc)


@app.post('/api/ssh/probe')
async def ssh_probe(payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    try: return await ssh_manager.probe_host(conn,str(payload.get('id') or ''))
    except (KeyError,ValueError,RuntimeError,OSError) as exc: raise _ssh_http_error(exc)


@app.get('/api/ssh/hosts/{host_id}/files')
async def ssh_files(host_id: str, path: str = '~', user=Depends(auth.current_user), conn=Depends(get_conn)):
    try: return await ssh_manager.list_remote_files(conn,host_id,path)
    except (KeyError,ValueError,RuntimeError,OSError) as exc: raise _ssh_http_error(exc)


def _workspace_file(conn, session_id, user_id, relative):
    _get_session(conn,session_id,user_id)
    root = _workspace(session_id, conn=conn).resolve()
    relative = str(relative)
    normalized = relative.replace('\\', '/')
    if not relative or '\x00' in relative or Path(relative).is_absolute() or ':' in relative or '..' in normalized.split('/'):
        raise HTTPException(400, 'Unsafe workspace path')
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise HTTPException(400, 'Unsafe workspace path')
    return path


@app.post('/api/ssh/hosts/{host_id}/upload')
async def ssh_upload(host_id: str, request: Request, user=Depends(auth.current_user), conn=Depends(get_conn)):
    _require_local_execution(request)
    try:
        if 'multipart/form-data' in request.headers.get('content-type',''):
            form=await request.form(); sid=str(form.get('session_id') or '')
            file=form.get('file')
            try:
                if file is None or not getattr(file,'filename',None): raise ValueError('file is required')
                name=Path(file.filename.replace('\\','/')).name
                if name in ('','.','..') or ':' in name: raise ValueError('Unsafe filename')
                path=_workspace_file(conn,sid,user['id'],'uploads/'+name)
                path.parent.mkdir(parents=True,exist_ok=True)
                with path.open('wb') as output:
                    while chunk:=await file.read(1024*1024): output.write(chunk)
                remote_dir=str(form.get('remote_dir') or '~')
            finally:
                await form.close()
        else:
            payload=await request.json(); sid=str(payload.get('session_id') or '')
            path=_workspace_file(conn,sid,user['id'],str(payload.get('path') or ''))
            remote_dir=str(payload.get('remote_dir') or '~')
        return await ssh_manager.upload_to_host(conn,host_id,path,remote_dir)
    except (KeyError,ValueError,RuntimeError,OSError) as exc: raise _ssh_http_error(exc)


@app.post('/api/ssh/hosts/{host_id}/download')
async def ssh_download(host_id: str, request: Request, payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    _require_local_execution(request)
    try:
        remote=ssh_manager.validate_path(str(payload.get('remote_path') or ''))
        name=remote.replace('\\','/').rsplit('/',1)[-1]
        if name in ('','.','..','~') or ':' in name: raise ValueError('Unsafe filename')
        relative='downloads/'+secrets.token_hex(4)+'-'+name
        path=_workspace_file(conn,str(payload.get('session_id') or ''),user['id'],relative)
        path.parent.mkdir(parents=True,exist_ok=True)
        result=await ssh_manager.download_from_host(conn,host_id,remote,path)
        return {**result,'path':relative,'name':name}
    except (KeyError,ValueError,RuntimeError,OSError) as exc: raise _ssh_http_error(exc)


@app.post('/api/mcp/servers')
async def mcp_add(request: Request, payload: dict = Body(...), user=Depends(auth.current_user)):
    _require_local_execution(request)
    try:
        server=mcp_manager.add_external_server(payload)
        await mcp_manager.refresh(server['id'])
        return {'ok':True,'server':server}
    except ValueError as exc: raise HTTPException(400,str(exc))


@app.delete('/api/mcp/servers/{server_id}')
async def mcp_delete(server_id: str, request: Request, user=Depends(auth.current_user)):
    _require_local_execution(request)
    try:
        mcp_manager.delete_external_server(server_id)
        await mcp_manager.refresh(server_id)
        return {'ok':True}
    except (KeyError,ValueError) as exc: raise _ssh_http_error(exc)


@app.get('/api/mcp/bio-tools/config')
async def bio_config_get(user=Depends(auth.current_user)):
    from .bio_tools_mcp import tbtools_status
    return {'ok':True,'config':mcp_manager.get_bio_tools_config(),'status':await asyncio.to_thread(tbtools_status)}


@app.put('/api/mcp/bio-tools/config')
async def bio_config_put(request: Request, payload: dict = Body(...), user=Depends(auth.current_user)):
    _require_local_execution(request)
    try: mcp_manager.save_bio_tools_config(payload)
    except ValueError as exc: raise HTTPException(400,str(exc))
    await mcp_manager.refresh('bio-tools')
    return await bio_config_get(user)


@app.get('/api/mcp/client-configs')
def mcp_client_configs(user=Depends(auth.current_user)):
    return {'ok':True,'configs':mcp_manager.client_configs()}


from .enhancements import register as _register_enhancements, skill_prompt_parts as _skill_prompt_parts, cli_chat_prompt as _cli_chat_prompt
_register_enhancements(sys.modules[__name__])


if config.WEB_DIST.exists():
    app.mount("/", StaticFiles(directory=str(config.WEB_DIST), html=True), name="web")
