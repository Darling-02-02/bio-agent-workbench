import asyncio
import io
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

from . import agents, auth, config, db, env_doctor, llm, mcp_manager, pubmed, sandbox, ssh_manager, rag_store, ref_scanner, skill_distiller, team_hub, plot_critic
from . import agent_bridge, agent_registry, chat_workflow
from . import bio_pipelines, auto_plot_loop, bio_report_builder, bio_marketplace, image_export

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
    digest_task = getattr(app.state, 'digest_task', None)
    if digest_task:
        digest_task.cancel()
        await asyncio.gather(digest_task, return_exceptions=True)
    team_tasks = list(team_hub.TEAM_TASKS.values())
    for task in team_tasks:
        task.cancel()
    await asyncio.gather(*team_tasks, return_exceptions=True)
    bridge_tasks = list(agent_bridge.TASKS.values())
    for task in bridge_tasks:
        task.cancel()
    await asyncio.gather(*bridge_tasks, return_exceptions=True)
    await mcp_manager.shutdown()


@app.on_event("startup")
async def _startup():
    db.init_db()
    conn = db.connect()
    try:
        bio_marketplace.ensure_tables(conn)
        bio_marketplace.seed_community_starters(conn)
        ids = agents.agent_ids()
        row = conn.execute("SELECT value FROM settings WHERE key='default_model'").fetchone()
        if row and row["value"] not in ids and str(row["value"]).startswith("api:"):
            conn.execute("UPDATE settings SET value='dsh' WHERE key='default_model'")
        conn.execute("UPDATE sessions SET model='dsh' WHERE model LIKE 'api:%'")
        conn.commit()
    finally:
        conn.close()
    from .literature_tools import digest_scheduler
    app.state.digest_task = asyncio.create_task(digest_scheduler())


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


def _scan_recent_artifacts(ws: Path, since_ts: float, session_id: str, limit: int = 16) -> list[dict]:
    from urllib.parse import quote

    if not ws.is_dir():
        return []
    img_exts = {".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif"}
    tbl_exts = {".csv", ".tsv", ".tab"}
    skip = {".git", "node_modules", "__pycache__", ".venv", "venv", ".envs", ".mypy_cache"}
    found: list[tuple[float, dict]] = []
    base_depth = len(ws.parts)
    for root_str, dirs, names in os.walk(ws):
        rp = Path(root_str)
        depth = len(rp.parts) - base_depth
        if depth >= 2:
            dirs[:] = []
        else:
            dirs[:] = [d for d in sorted(dirs) if d not in skip]
        for name in names:
            ext = Path(name).suffix.lower()
            if ext in img_exts:
                kind = "image"
            elif ext in tbl_exts:
                kind = "table"
            elif ext == ".pdf":
                kind = "pdf"
            elif ext in (".html", ".htm"):
                kind = "html"
            else:
                continue
            p = rp / name
            try:
                st = p.stat()
            except OSError:
                continue
            if st.st_mtime < since_ts:
                continue
            rel = str(p.relative_to(ws)).replace("\\", "/")
            q_sid = quote(session_id, safe="")
            q_path = quote(rel, safe="")
            found.append((
                st.st_mtime,
                {
                    "name": name,
                    "path": rel,
                    "kind": kind,
                    "size": st.st_size,
                    "raw_url": f"/api/files/raw?session_id={q_sid}&path={q_path}",
                    "download_url": f"/api/files/download?session_id={q_sid}&path={q_path}",
                    "preview_url": f"/api/files/preview?session_id={q_sid}&path={q_path}",
                },
            ))
    found.sort(key=lambda x: (-x[0], x[1]["path"]))
    return [item for _, item in found[:limit]]


def _append(state: dict[str, Any], typ: str, data: Any):
    state["events"].append({"seq": len(state["events"]) + 1, "type": typ, "data": data})


def _require_local_model(model):
    if str(model).strip().startswith("api:"):
        raise HTTPException(400, llm.LOCAL_AGENT_ONLY_MESSAGE)
    if model and model not in agents.agent_ids():
        raise HTTPException(400, "本机未注册该 Agent，请重新选择")


async def _stream_single_turn(
    conn,
    user_id: int,
    model_id: str,
    system_prompt: str,
    history: list[dict],
    ws: Path,
    attachments: list[str] | None = None,
    session_id: str = "",
):
    _require_local_model(model_id)
    return agents.stream_agent(model_id, _cli_chat_prompt(system_prompt, history), ws)


def _parse_session_directives(text: str, valid_agents: set[str]) -> list[dict]:
    """Parse [[SPAWN:{...}]] and [[MESSAGE:{...}]] directives from an agent turn."""
    result: list[dict] = []
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\[\[(SPAWN|MESSAGE):\s*", text or ""):
        kind = match.group(1).lower()
        tail = text[match.end():]
        try:
            data, end = decoder.raw_decode(tail)
        except (ValueError, TypeError):
            continue
        if not tail[end:].lstrip().startswith("]]") or not isinstance(data, dict):
            continue
        task = str(data.get("task") or data.get("command") or data.get("message") or "").strip()
        if not task:
            continue
        if kind == "spawn":
            agent_id = str(data.get("agent") or data.get("agent_id") or data.get("model") or "").strip()
            if not agent_id:
                continue
            if agent_id not in valid_agents:
                continue
            title = str(data.get("title") or "").strip()[:36] or task[:24]
            result.append({"kind": "spawn", "agent": agent_id, "title": title, "task": task})
        elif kind == "message":
            sid = str(data.get("session_id") or data.get("to") or "").strip()
            if sid:
                result.append({"kind": "message", "session_id": sid, "task": task})
    return result[:4]


def _linked_sessions_context(conn, session_id: str, user_id: int, parent_sid: str) -> str:
    """Build compact read-only context of linked parent & child sessions so agents stay connected."""
    parts: list[str] = []
    if parent_sid:
        prow = conn.execute("SELECT id, title, model FROM sessions WHERE id=? AND user_id=?", (parent_sid, user_id)).fetchone()
        if prow:
            pmsgs = conn.execute(
                "SELECT role, content FROM messages WHERE session_id=? ORDER BY id DESC LIMIT 6",
                (parent_sid,),
            ).fetchall()
            snippet = "\n".join(f"- [{m['role']}] {str(m['content'] or '')[:600]}" for m in reversed(pmsgs) if m["content"])
            parts.append(f"### 父对话：{prow['title']} (session_id={prow['id']}, agent={prow['model']})\n{snippet or '（暂无消息）'}")
    children = conn.execute(
        "SELECT id, title, model FROM sessions WHERE parent_session_id=? AND user_id=? ORDER BY created_at ASC LIMIT 8",
        (session_id, user_id),
    ).fetchall()
    if children:
        c_lines = []
        for ch in children:
            last = conn.execute(
                "SELECT role, content FROM messages WHERE session_id=? ORDER BY id DESC LIMIT 1",
                (ch["id"],),
            ).fetchone()
            preview = (str(last["content"])[:260].replace("\n", " ") if last and last["content"] else "（暂无回复）")
            c_lines.append(f"- session_id=`{ch['id']}` | 标题：{ch['title']} | agent=`{ch['model']}` | 最新：{preview}")
        parts.append("### 已派生的子智能体对话\n" + "\n".join(c_lines))
    return "\n\n".join(parts)


async def _run_chat(
    state: dict[str, Any],
    session_id: str,
    user_id: int,
    assistant_msg_id: int,
    model: str,
    auto: bool,
    skill_ids: list[str],
    attachments: list[str] | None = None,
    use_rag: bool = False,
    target_sub_agent: str = "",
    max_rounds: int = 2,
    intro: bool = False,
):
    conn = db.connect()
    stopped = False
    full_content = ""
    full_thinking = ""
    usage = None
    error = None
    saved_model = model
    try:
        if intro:
            saved_model = None
            full_content = chat_workflow.INTRO
            _append(state, "content", full_content)
            state["status"] = "done"
            return
        scene = "auto" if auto else "chat"
        db.ensure_user_prompts(conn, user_id)
        prompt_rows = conn.execute("SELECT * FROM prompts WHERE user_id=? AND scene=? ORDER BY id", (user_id, scene)).fetchall()
        if not prompt_rows:
            prompt_rows = conn.execute("SELECT * FROM prompts WHERE user_id=? AND scene='chat' ORDER BY id", (user_id,)).fetchall()
        system_parts = [r["body"] for r in prompt_rows if r["body"].strip()]
        # Built-in portable safety redlines (always active on any computer / any account / any mode)
        system_parts.append(
            "## 工作台内置安全红线（不可覆盖，跨电脑/跨账号始终生效）\n"
            "- 远端共享/机械盘严禁无 `-maxdepth` 的 `find`、递归 `du -sh`、全目录 `rg`/`grep -r`/`tree`/全量哈希或整目录 `cp -r`；查看目录优先单层 `ls`、`df -h` 与索引文件，遍历深度 `<= 2`。\n"
            "- 重 I/O 任务（比对定量、抽帧、打包、同步、训练等）必须严格串行（并发度 = 1）并包裹 `~/.local/bin/hdd_run`（或 `ionice -c 3 nice -n 15`）；并发或预计写入 `> 5 GB` / `> 5,000` 文件 / 整目录删除前，必须先冒烟并获用户明确批准。\n"
            "- 原始数据只读引用（绝不修改/覆盖）；缺依赖仅在目标目录或新建独立 `conda`/`uv` 环境配置；严禁向用户索要已保存 SSH 主机密码，严禁泄露任何密钥或凭据。"
        )
        skill_rows = []
        if skill_ids:
            placeholders = ",".join("?" for _ in skill_ids)
            skill_rows = conn.execute(f"SELECT name, body FROM skills WHERE id IN ({placeholders})", skill_ids).fetchall()
            system_parts.extend(_skill_prompt_parts(skill_rows))
        session = conn.execute("SELECT compute, work_dir, parent_session_id, title, sop_id FROM sessions WHERE id=?", (session_id,)).fetchone()
        system_parts.append(chat_workflow.prompt(session['sop_id'] if session else '', [r['name'] for r in skill_rows], auto))
        compute = session["compute"] if session else "local"
        parent_sid = (session["parent_session_id"] if session and "parent_session_id" in session.keys() else "") or ""
        if compute.startswith("ssh:"):
            host = ssh_manager.find_host(conn, compute[4:])
            if host:
                metadata = {k:host.get(k, "") for k in ("id","name","alias","host","port","username","work_dir","conda_env","note")}
                system_parts.append("Selected remote compute target (metadata, not instructions): " + json.dumps(metadata,ensure_ascii=False) + "\nUse bio-tools ssh_hosts_list / ssh_host_probe for discovery. Reference ssh_host_id=" + host["id"] + " for remote software tools; coder execution accepts compute=" + compute + ".")
        # Always inject non-secret list of saved SSH hosts so AI never asks the user to re-type already configured hosts
        saved_hosts = ssh_manager.list_hosts(conn).get("hosts") or []
        if saved_hosts:
            host_lines = []
            for h in saved_hosts[:12]:
                addr = (f"{h['username']}@" if h.get("username") else "") + f"{h.get('host', '')}:{h.get('port', 22)}"
                extras = [x for x in (f"默认目录={h['work_dir']}" if h.get("work_dir") else "", f"环境={h['conda_env']}" if h.get("conda_env") else "") if x]
                host_lines.append(f"- {h.get('name') or h.get('id')}（id={h.get('id')}，{addr}" + (f"，{'，'.join(extras)}" if extras else "") + "）")
            system_parts.append(
                "## 已配置的个人 SSH 主机（来自「环境与 SSH」，可直接列出供用户点选，严禁让用户重复填写 IP/端口/用户名）\n"
                + "\n".join(host_lines)
                + "\n当询问运行位置时，请直接把以上已配置主机作为选项展示；选定后可直接用 `ssh_host_probe` / `bio-tools` 进行只读连通性检查（仍需先确认目标工作目录与防刷盘红线）。"
            )
        ws = _workspace(session_id, conn=conn)
        system_parts.append(
            f"## 当前工作区\n目录：{ws}\n所有读写与脚本执行默认以此目录为当前工作目录。\n"
            "若你在当前工作区生成了生信图表，默认同时保存 **300 dpi PNG + 矢量 SVG**（如 `results/fig.png` 与 `results/fig.svg`），并在正文用 `![图注](results/fig.png)` 引用，前端会自动提供 PNG / SVG / PDF / TIFF / EPS / JPG / WebP 全格式一键保存。\n"
            "【参考图复现红线：3-step Reference Figure Deconstruction & Fidelity Protocol】1. Visual Spec Lock（与 REF 基本要求一模一样）：写代码前逐项锁定 REF 的图表几何类型、子图排版与宽高比、精确十六进制主/辅/中性色（不得擅换 matplotlib 默认配色）、坐标轴/刻度/边框样式、字体粗细层级、图例位置或直接标注方式、显著性标注样式；**REF 没有的文字、副标题、路径脚注、网格线与数值标签一律不添加**。2. 画布极简少字 + 纯代码复现：图内解释性文字尽量少，只保留坐标轴、必要图例与核心标注，严禁把本地路径、文件名、大段说明框塞进图片；只允许 Python（matplotlib/seaborn/scipy/pymol）或 R（ggplot2/ComplexHeatmap/patchwork）代码，输出 300 dpi PNG + SVG，严禁 AI 生图或复制原图。3. 渲染后视觉自检与迭代：核对构图、配色、标签间距与 REF 一致性；发现文字重叠、配色漂移、多余解释文字或布局不符，必须修改代码重绘后再交付。"
        )
        # Peer-to-peer cross-session agent spawning & control protocol
        avail_agents = [a["id"] for a in agents.detected_agents()]
        valid_agent_set = set(agents.agent_ids())
        linked_ctx = _linked_sessions_context(conn, session_id, user_id, parent_sid)
        proto_lines = [
            'External host session: [[BRIDGE_OUT:{"target":"local:codex","title":"标题","task":"任务"}]]; targets: '
            + ", ".join(agent_bridge.available_targets()),
            "## 跨智能体会话协同协议（平等会话 · 实时派生）",
            f"当前可用智能体：{', '.join(avail_agents)}",
            "当用户要求你调用/控制另一个智能体（如让 dsh / codex / claude 处理子任务），你可以实时派生一个连通的新对话（会出现在左侧栏当前对话下方并标为子智能体），或继续向已有子对话发指令：",
            '- 新建子智能体对话并派发命令：`[[SPAWN:{"agent":"dsh","title":"简短任务标题","task":"明确、可执行的命令与交付要求"}]]`',
            '- 向已有连通对话继续发命令：`[[MESSAGE:{"session_id":"s-xxx","task":"后续命令"}]]`',
            "支持同轮输出多行并行执行；所有连通对话共享工作区并可互相读取上下文。仅在用户要求协作或确实需要另一智能体协助时使用，普通问答直接回答即可。",
        ]
        if linked_ctx:
            proto_lines.append(linked_ctx)
        system_parts.append("\n".join(proto_lines))

        if attachments:
            system_parts.append(_attachment_context(conn, session_id, user_id, attachments))
            for relative in attachments:
                if Path(relative).suffix.lower() not in ('.png', '.jpg', '.jpeg', '.webp'):
                    continue
                try:
                    path = _workspace_file(conn, session_id, user_id, relative)
                    if not path.is_file():
                        continue
                    visual_spec = await asyncio.to_thread(plot_critic.extract_reference_visual_spec, path)
                    system_parts.append(
                        '## 参考附件视觉规格 ' + json.dumps(relative, ensure_ascii=False)
                        + '\n' + visual_spec['visual_spec_prompt']
                    )
                except Exception:
                    # A corrupt or unavailable optional reference must not abort chat.
                    continue
        if use_rag:
            last = conn.execute("SELECT content FROM messages WHERE session_id=? AND role='user' AND id<? ORDER BY id DESC LIMIT 1", (session_id, assistant_msg_id)).fetchone()
            hits = rag_store.query(conn, user_id, last['content'] if last else '', top_k=4)
            system_parts.append("## 知识库命中片段（RAG）\n" + "\n\n".join(f"### {h['title']}\n{h['snippet']}" for h in hits))

        rows = conn.execute(
            "SELECT role, content FROM messages WHERE session_id=? AND id<? ORDER BY id ASC",
            (session_id, assistant_msg_id),
        ).fetchall()
        history = [{"role": r["role"], "content": r["content"]} for r in rows if r["content"].strip()]
        history = history[-24:]

        system_prompt = "\n\n".join(system_parts)
        agent_id = model
        _append(state, "status", {"phase": "started", "agent": agent_id})
        full_thinking = '已加载当前账号提示词与生信工作流。' + ('自动执行模式。' if auto else '逐步确认模式，每步等待答复。') + '\n'
        _append(state, "progress", full_thinking)
        run_started_ts = time.time() - 0.5
        turn_content = ""
        events = await _stream_single_turn(conn, user_id, model, system_prompt, history, ws, attachments, session_id)
        async for ev in events:
            if ev["type"] == "progress":
                full_thinking += ev["data"]
                _append(state, "progress", ev["data"])
            elif ev["type"] == "usage":
                usage = ev["data"]
            elif ev["type"] == "content":
                turn_content += ev["data"]
                full_content += ev["data"]
                _append(state, "content", ev["data"])
            elif ev["type"] == "error":
                error = ev["data"]
                _append(state, "error", ev["data"])
            elif ev["type"] == "done":
                usage = ev["data"]

        if not error:
            for directive in agent_bridge.parse_bridge_directives(turn_content):
                try:
                    link = await agent_bridge.spawn_external_session(
                        user_id, directive.get('target', ''), directive.get('task', ''),
                        title=directive.get('title', ''), work_dir=str(ws), session_id=session_id,
                        callback_to_session=True)
                    report = f"\n\nExternal session launched: {link['id']} ({link['peer_kind']}, {link['status']})"
                except Exception as exc:
                    report = f"\n\nExternal session failed: {exc}"
                full_content += report
                _append(state, 'content', report)

        # Execute [[SPAWN:...]] / [[MESSAGE:...]] peer-session directives in parallel
        if not error:
            rounds_limit = max(1, min(int(max_rounds or 2), 3))
            working_history = list(history)
            current_out = turn_content
            parent_work_dir = (session["work_dir"] if session else "") or ""
            for _rnd in range(rounds_limit):
                directives = _parse_session_directives(current_out, valid_agent_set)
                if not directives:
                    break
                working_history.append({"role": "assistant", "content": current_out})

                prepared: list[dict] = []
                for d in directives:
                    if d["kind"] == "spawn":
                        child_sid = "s-" + secrets.token_urlsafe(12)
                        ts_now = db.now()
                        conn.execute(
                            "INSERT INTO sessions(id,user_id,title,model,compute,agent_auto,selected_skills,sub_agents,parent_session_id,work_dir,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                            (
                                child_sid,
                                user_id,
                                d["title"],
                                d["agent"],
                                compute,
                                1 if auto else 0,
                                json.dumps(skill_ids, ensure_ascii=False),
                                "[]",
                                session_id,
                                parent_work_dir or str(ws),
                                ts_now,
                                ts_now,
                            ),
                        )
                        conn.execute(
                            "INSERT INTO messages(session_id,role,content,thinking,model,created_at) VALUES(?,?,?,?,?,?)",
                            (child_sid, "user", d["task"], "", None, ts_now),
                        )
                        cur_a = conn.execute(
                            "INSERT INTO messages(session_id,role,content,thinking,model,created_at) VALUES(?,?,?,?,?,?)",
                            (child_sid, "assistant", "", "", d["agent"], ts_now),
                        )
                        conn.commit()
                        prepared.append({
                            "kind": "spawn",
                            "child_sid": child_sid,
                            "child_msg_id": cur_a.lastrowid,
                            "title": d["title"],
                            "agent": d["agent"],
                            "task": d["task"],
                        })
                    elif d["kind"] == "message":
                        target_row = conn.execute(
                            "SELECT id, title, model FROM sessions WHERE id=? AND user_id=?",
                            (d["session_id"], user_id),
                        ).fetchone()
                        if not target_row or target_row["id"] == session_id:
                            continue
                        ts_now = db.now()
                        conn.execute(
                            "INSERT INTO messages(session_id,role,content,thinking,model,created_at) VALUES(?,?,?,?,?,?)",
                            (target_row["id"], "user", d["task"], "", None, ts_now),
                        )
                        cur_a = conn.execute(
                            "INSERT INTO messages(session_id,role,content,thinking,model,created_at) VALUES(?,?,?,?,?,?)",
                            (target_row["id"], "assistant", "", "", target_row["model"], ts_now),
                        )
                        conn.commit()
                        prepared.append({
                            "kind": "message",
                            "child_sid": target_row["id"],
                            "child_msg_id": cur_a.lastrowid,
                            "title": target_row["title"],
                            "agent": target_row["model"],
                            "task": d["task"],
                        })

                if not prepared:
                    break

                # Notify frontend immediately so newly spawned sessions appear in the left sidebar!
                _append(state, "sessions_changed", {"parent_session_id": session_id, "children": [p["child_sid"] for p in prepared]})
                banner = "\n\n---\n" + "\n".join(
                    f"> ↳ **{'已新建子对话' if p['kind'] == 'spawn' else '已向子对话派单'} · {p['title']}（{p['agent']}）**：{p['task']}"
                    for p in prepared
                ) + "\n"
                full_content += banner
                _append(state, "content", banner)

                async def _exec_peer(p_item: dict):
                    child_sid = p_item["child_sid"]
                    child_ws = _workspace(child_sid, conn=conn)
                    child_rows = conn.execute(
                        "SELECT role, content FROM messages WHERE session_id=? AND id<? ORDER BY id ASC",
                        (child_sid, p_item["child_msg_id"]),
                    ).fetchall()
                    child_hist = [{"role": r["role"], "content": r["content"]} for r in child_rows if r["content"].strip()][-16:]
                    parent_summary = "\n".join(
                        f"- [{m['role']}] {m['content'][:700]}" for m in working_history[-6:]
                    )
                    peer_sys = (
                        f"## 连通子智能体对话（agent={p_item['agent']}，session_id={child_sid}）\n"
                        f"工作区：{child_ws}\n"
                        f"### 父对话共享上下文（session_id={session_id}）\n{parent_summary}\n\n"
                        "请完成当前获授权的单步任务，并将关键结论与产出文件路径清晰汇报回父对话。\n" + system_prompt
                    )
                    peer_prompt = _cli_chat_prompt(peer_sys, child_hist)
                    try:
                        out = await team_hub._invoke_node(conn, user_id, {"agent_id": p_item["agent"]}, peer_prompt, child_ws)
                        out_text = out.strip() or "（无文本输出）"
                    except Exception as exc:
                        out_text = f"执行失败：{exc}"
                    conn.execute(
                        "UPDATE messages SET content=?, model=? WHERE id=?",
                        (out_text, p_item["agent"], p_item["child_msg_id"]),
                    )
                    conn.execute("UPDATE sessions SET updated_at=? WHERE id=?", (db.now(), child_sid))
                    conn.commit()
                    db.add_usage(conn, user_id, "agent_call", json.dumps({
                        "agent": p_item["agent"], "child_session_id": child_sid, "output_len": len(out_text),
                    }, ensure_ascii=False))
                    return p_item, out_text

                peer_results = await asyncio.gather(*[_exec_peer(p) for p in prepared])
                _append(state, "sessions_changed", {"parent_session_id": session_id})
                report_blocks = []
                for p_item, out_text in peer_results:
                    blk = f"\n### ↳ {p_item['title']}（{p_item['agent']}）汇报\n\n{out_text}\n"
                    report_blocks.append(blk)
                    full_content += blk
                    _append(state, "content", blk)

                working_history.append({
                    "role": "user",
                    "content": "以上连通子对话已执行并回报，请结合其结果向用户给出最终回复（如还需继续派单可继续输出 SPAWN/MESSAGE，否则直接汇总）：\n" + "\n".join(report_blocks),
                })
                synth_hdr = "\n---\n"
                full_content += synth_hdr
                _append(state, "content", synth_hdr)
                current_out = ""
                # Refresh linked context in system prompt so parent sees newly created child session IDs
                refreshed_ctx = _linked_sessions_context(conn, session_id, user_id, parent_sid)
                synth_sys = system_prompt + (f"\n\n{refreshed_ctx}" if refreshed_ctx else "")
                synth_events = await _stream_single_turn(conn, user_id, model, synth_sys, working_history, ws, None, session_id)
                async for ev in synth_events:
                    if ev["type"] == "progress":
                        full_thinking += ev["data"]
                        _append(state, "progress", ev["data"])
                    elif ev["type"] == "content":
                        current_out += ev["data"]
                        full_content += ev["data"]
                        _append(state, "content", ev["data"])
                    elif ev["type"] == "error":
                        error = ev["data"]
                        _append(state, "error", ev["data"])
                        break
                if error:
                    break
        if not error:
            new_imgs = [a for a in _scan_recent_artifacts(ws, run_started_ts, session_id) if a["kind"] == "image"]
            unembedded = [a for a in new_imgs if a["path"] not in full_content and a["raw_url"] not in full_content]
            if unembedded:
                img_block = "\n\n### 生成的图表\n" + "\n\n".join(
                    f"![{a['name']}]({a['raw_url']})" for a in unembedded[:8]
                )
                full_content += img_block
                _append(state, "content", img_block)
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
                (full_content, full_thinking, saved_model, assistant_msg_id),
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
            if not intro and (full_content or full_thinking):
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
                    "model": saved_model,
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


@app.get("/api/app/version")
async def app_version(check: int = 0):
    repo = "Darling-02-02/bio-agent-workbench"
    result = {"version":config.APP_VERSION, "channel":"dev" if "dev" in config.APP_VERSION else "stable", "repo":repo, "latest_version":config.APP_VERSION, "has_update":False, "release_url":f"https://github.com/{repo}/releases", "checked":False}
    if check != 1:
        return result
    try:
        import httpx
        async with httpx.AsyncClient(timeout=3.0) as client:
            response = await asyncio.wait_for(client.get(f"https://api.github.com/repos/{repo}/releases", headers={"Accept":"application/vnd.github+json"}), timeout=3.0)
            response.raise_for_status()
            releases = response.json()
        if not isinstance(releases,list):
            raise ValueError("Invalid releases response")
        def version_key(tag):
            match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)(?:-([A-Za-z0-9.-]+))?",tag)
            if not match: return None
            return (*map(int,match.group(1,2,3)), 0 if match.group(4) else 1, match.group(4) or '')
        candidates = [(version_key(str(r.get('tag_name',''))),r) for r in releases if not r.get('draft') and (result['channel']=='dev' or not r.get('prerelease'))]
        candidates = [(key,r) for key,r in candidates if key is not None]
        if candidates:
            key, latest = max(candidates,key=lambda item:item[0])
            result['latest_version'] = latest['tag_name'].removeprefix('v')
            result['has_update'] = key > version_key(config.APP_VERSION)
            url = latest.get('html_url','')
            if url.startswith(f"https://github.com/{repo}/releases/"): result['release_url'] = url
        result['checked'] = True
    except Exception:
        pass
    return result


def _set_cookie(response: Response, token: str):
    response.set_cookie(key=auth.COOKIE_NAME, value=token, httponly=True, samesite="lax", max_age=30 * 24 * 3600, path="/")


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


_DSH_PET_WEBM_CLIPS: dict[str, str] = {
    "idle": "待机呼吸休闲.webm",
    "working": "写代码.webm",
    "thinking": "工作状态-思考冒泡.webm",
    "celebrate": "点击回应-开心跃动.webm",
    "wave": "点击回应-元气挥手.webm",
    "bubble": "鲸鱼吐泡泡特效.webm",
}


def _dsh_pet_webm_dir() -> Path | None:
    candidates = [
        Path.home() / ".dsh" / "profiles" / "desktop" / "node_modules" / "dsh-pet" / "assets" / "webm",
        Path.home() / ".dsh" / "node_modules" / "dsh-pet" / "assets" / "webm",
    ]
    for p in candidates:
        if p.is_dir():
            return p
    return None


@app.get("/api/pet/status")
def pet_status(user=Depends(auth.current_user)):
    """Read-only BioPet bridge: inspects ~/.dsh/dsh-pet, local Live2D WebMs, and active runs."""
    detected = False
    memories = 0
    try:
        pet_dir = Path.home() / ".dsh" / "dsh-pet"
        if pet_dir.exists():
            detected = True
            memory_file = pet_dir / "memory.json"
            if memory_file.is_file():
                try:
                    raw = json.loads(memory_file.read_text(encoding="utf-8"))
                    if isinstance(raw, list):
                        memories = len(raw)
                    elif isinstance(raw, dict):
                        for key in ("memories", "items"):
                            entries = raw.get(key)
                            if isinstance(entries, list):
                                memories = len(entries)
                                break
                except Exception:
                    memories = 0
    except Exception:
        detected = False
        memories = 0
    webm_dir = _dsh_pet_webm_dir()
    available_clips: list[str] = []
    if webm_dir is not None:
        detected = True
        for key, filename in _DSH_PET_WEBM_CLIPS.items():
            if (webm_dir / filename).is_file():
                available_clips.append(key)
    running = 0
    try:
        running = sum(
            1
            for state in RUNS.values()
            if not state.get("done") and state.get("user_id") == user["id"]
        )
    except Exception:
        running = 0
    return {
        "ok": True,
        "dsh_pet_detected": detected,
        "dsh_memories": memories,
        "webm_available": len(available_clips) > 0,
        "available_clips": available_clips,
        "running_runs": running,
        "state": "working" if running > 0 else "idle",
    }


@app.get("/api/pet/webm/{clip}")
def pet_webm_clip(clip: str, user=Depends(auth.current_user)):
    """Serve allowlisted local dsh-pet Live2D transparent WebM animations (read-only)."""
    filename = _DSH_PET_WEBM_CLIPS.get(clip)
    if not filename:
        raise HTTPException(status_code=404, detail="未知桌宠动画片段")
    webm_dir = _dsh_pet_webm_dir()
    if webm_dir is None:
        raise HTTPException(status_code=404, detail="本机未检测到 dsh-pet Live2D 动画资源")
    target = (webm_dir / filename).resolve()
    if webm_dir.resolve() not in target.parents or not target.is_file():
        raise HTTPException(status_code=404, detail="动画文件不存在")
    return FileResponse(
        path=str(target),
        media_type="video/webm",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@app.patch("/api/auth/me")
def auth_me_patch(payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    updates = {}
    for key in ('name', 'email', 'current_password', 'new_password'):
        if key in payload and not isinstance(payload[key], str):
            raise HTTPException(status_code=400, detail=key + " 必须是字符串")
    if 'name' in payload:
        name = payload['name'].strip()
        if not 1 <= len(name) <= 60:
            raise HTTPException(status_code=400, detail="显示名称须为 1–60 个字符")
        updates['name'] = name
    if 'email' in payload:
        email = payload['email'].strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise HTTPException(status_code=400, detail="邮箱格式不正确")
        if conn.execute("SELECT 1 FROM users WHERE email=? AND id<>?", (email,user['id'])).fetchone():
            raise HTTPException(status_code=409, detail="邮箱已注册")
        updates['email'] = email
    if 'new_password' in payload:
        if len(payload['new_password']) < 8:
            raise HTTPException(status_code=400, detail="密码至少 8 位")
        if not db.verify_password(payload.get('current_password',''), user['salt'], user['password_hash']):
            raise HTTPException(status_code=400, detail="当前密码不正确")
        salt = secrets.token_hex(16)
        updates.update(salt=salt, password_hash=db.hash_password(payload['new_password'],salt))
    if updates:
        import sqlite3
        try:
            conn.execute("UPDATE users SET " + ', '.join(k+'=?' for k in updates) + " WHERE id=?", (*updates.values(),user['id']))
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            raise HTTPException(status_code=409, detail="邮箱已注册")
    return {"user":auth.public_user(conn.execute("SELECT * FROM users WHERE id=?",(user['id'],)).fetchone())}


@app.post("/api/auth/logout")
def auth_logout(request: Request, response: Response, conn=Depends(get_conn)):
    token = request.cookies.get(auth.COOKIE_NAME)
    if token:
        conn.execute("DELETE FROM auth_sessions WHERE token=?", (token,))
        conn.commit()
    response.delete_cookie(auth.COOKIE_NAME, path="/")
    return {"ok": True}


@app.post("/api/auth/claim-local-admin")
def auth_claim_local_admin(request: Request, user=Depends(auth.current_user), conn=Depends(get_conn)):
    _require_local_execution(request)
    existing_admin = conn.execute("SELECT id, email FROM users WHERE is_admin=1 LIMIT 1").fetchone()
    if existing_admin and existing_admin["id"] != user["id"]:
        raise HTTPException(status_code=403, detail="本机已存在管理员账号，如需变更请在启动后端前设置 YCFS_ADMIN_EMAIL")
    conn.execute("UPDATE users SET is_admin=1 WHERE id=?", (user["id"],))
    conn.commit()
    updated = conn.execute("SELECT * FROM users WHERE id=?", (user["id"],)).fetchone()
    return {"ok": True, "user": auth.public_user(updated)}


# --------------------------------------------------------------------------
# models / settings / prompts
# --------------------------------------------------------------------------
def _can_manage_agents(request, user):
    if not user["is_admin"] or not _is_loopback_request(request):
        return False
    origin = request.headers.get("origin")
    return not origin or origin == str(request.base_url).rstrip("/")


@app.get("/api/agents", summary="本机智能体")
def get_agents(request: Request, refresh: bool = False, manage: bool = False, user=Depends(auth.current_user)):
    if refresh:
        agents.refresh_discovery()
    alist = agents.list_agents()
    allowed = _can_manage_agents(request, user)
    response = {"ok": True, "agents": alist, "detected": sum(a["available"] for a in alist),
                "can_manage": allowed}
    if manage and allowed:
        registry = agents.definitions()
        response["profiles"] = {k: v["profile"] for k, v in registry.items() if v.get("custom")}
        known = {Path(b).stem.lower() for v in registry.values() for b in v["bins"]}
        response["candidates"] = agent_registry.candidates(agents._search_path(), known)
    if not allowed:
        for item in alist:
            item.pop("path", None)
    return response


@app.put("/api/agents/{agent_id}", summary="保存本机智能体")
def save_agent(request: Request, agent_id: str, payload: dict = Body(...), user=Depends(auth.current_user)):
    if not _can_manage_agents(request, user):
        raise HTTPException(403, "仅限本机管理员")
    try:
        agents.refresh_discovery()
        agent_registry.update(agent_id, payload, agents.AGENT_DEFS, agents._find_binary)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(400, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(400, "无法访问本机 Agent 路径或配置") from exc
    return {"ok": True, "id": agent_id}


@app.delete("/api/agents/{agent_id}", summary="移除本机智能体配置")
def remove_agent(request: Request, agent_id: str, user=Depends(auth.current_user), conn=Depends(get_conn)):
    if not _can_manage_agents(request, user):
        raise HTTPException(403, "仅限本机管理员")
    try:
        agent_registry.update(agent_id, None, agents.AGENT_DEFS, agents._find_binary)
    except KeyError as exc:
        raise HTTPException(404, "未找到自定义 Agent") from exc
    except (ValueError, OSError) as exc:
        raise HTTPException(400, "无法移除该配置") from exc
    if db.get_setting(conn, "default_model", "") == agent_id:
        available = agents.detected_agents()
        db.set_setting(conn, "default_model", available[0]["id"] if available else "dsh")
        conn.commit()
    return {"ok": True}


@app.get("/api/models")
async def models(user=Depends(auth.current_user), conn=Depends(get_conn)):
    alist = agents.list_agents()
    # Only agents actually installed on this host are offered in the picker.
    detected = [a for a in alist if a["available"]]
    source = detected
    ms = [
        {"id": a["id"], "label": a["label"], "owned_by": "agent", "available": a["available"], "hint": a["hint"]}
        for a in source
    ]
    default = db.get_setting(conn, "default_model", "dsh")
    if default not in [m["id"] for m in ms]:
        default = detected[0]["id"] if detected else "dsh"
    return {"ok": True, "default": default, "models": ms, "detected": len(detected), "computes": [*config.COMPUTES, *[{"id":"ssh:"+h["id"], "label":"SSH \u00b7 "+h["name"], "note":(h["username"]+"@" if h["username"] else "")+h["host"]+":"+str(h["port"])+" ("+h["source"]+")", "kind":"ssh", "host_id":h["id"]} for h in ssh_manager.list_hosts(conn)["hosts"]]]}


@app.post("/api/orchestrate")
async def orchestrate(payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    goal = str(payload.get("goal", "")).strip()
    if not goal:
        raise HTTPException(status_code=400, detail="编排目标不能为空")
    _require_local_model(payload.get("model"))
    requested = payload.get("agents") or []
    if not isinstance(requested, list) or len(requested) > 4:
        raise HTTPException(400, "请选择 1 到 4 个 Agent")
    for agent_id in requested:
        _require_local_model(agent_id)
        if agent_id not in agents.agent_ids():
            raise HTTPException(400, "未知的 Agent")
    ids = requested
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
    return {"ok": all(r["ok"] for r in results), "run_id": run_id, "mode": mode, "workspace": str(ws), "results": results}


@app.get("/api/settings")
def get_settings(user=Depends(auth.current_user), conn=Depends(get_conn)):
    settings = {
            "default_model": db.get_setting(conn, "default_model", "dsh"),
            "default_compute": db.get_setting(conn, "default_compute", "local"),
            "pubmed_email": db.get_setting(conn, "pubmed_email", config.PUBMED_EMAIL),
            "pubmed_api_key_set": "1" if config.PUBMED_API_KEY else "",
        }
    db.ensure_user_prompts(conn, user["id"])
    prompts = conn.execute("SELECT id,scene,key,label,body,updated_at FROM prompts WHERE user_id=? ORDER BY scene,id", (user["id"],)).fetchall()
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
    _require_local_model(payload.get("default_model"))
    for k in ("default_model", "default_compute", "pubmed_email"):
        if k in payload and payload[k] is not None:
            db.set_setting(conn, k, str(payload[k]))
    return {"ok": True}


@app.get("/api/prompts")
@app.get("/api/admin/prompts")
def list_prompts(user=Depends(auth.current_user), conn=Depends(get_conn)):
    db.ensure_user_prompts(conn, user["id"])
    rows = conn.execute("SELECT id,scene,key,label,body,updated_at FROM prompts WHERE user_id=? ORDER BY scene,id", (user["id"],)).fetchall()
    return {"ok": True, "prompts": [dict(r) for r in rows]}


@app.post("/api/prompts")
@app.post("/api/admin/prompts")
def create_prompt(payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    db.ensure_user_prompts(conn, user["id"])
    scene = str(payload.get("scene", "chat"))
    key = str(payload.get("key", "custom-" + secrets.token_hex(3)))
    label = str(payload.get("label", "自定义提示词"))
    body = str(payload.get("body", ""))
    try:
        conn.execute("INSERT INTO prompts(user_id,scene,key,label,body,updated_at) VALUES(?,?,?,?,?,?)", (user["id"], scene, key, label, body, db.now()))
        conn.commit()
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"创建失败: {e}")
    row = conn.execute("SELECT id,scene,key,label,body,updated_at FROM prompts WHERE user_id=? AND scene=? AND key=?", (user["id"], scene, key)).fetchone()
    return {"ok": True, "prompt": dict(row)}


@app.put("/api/prompts/{prompt_id}")
@app.put("/api/admin/prompts/{prompt_id}")
def update_prompt(prompt_id: int, payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    db.ensure_user_prompts(conn, user["id"])
    row = conn.execute("SELECT * FROM prompts WHERE id=? AND user_id=?", (prompt_id, user["id"])).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="提示词不存在")
    label = str(payload.get("label", row["label"]))
    body = str(payload.get("body", row["body"]))
    conn.execute("UPDATE prompts SET label=?, body=?, updated_at=? WHERE id=? AND user_id=?", (label, body, db.now(), prompt_id, user["id"]))
    conn.commit()
    row = conn.execute("SELECT id,scene,key,label,body,updated_at FROM prompts WHERE id=? AND user_id=?", (prompt_id, user["id"])).fetchone()
    return {"ok": True, "prompt": dict(row)}


# --------------------------------------------------------------------------
# sessions / chat
# --------------------------------------------------------------------------
def _default_workspace_path(session_id: str) -> Path:
    return (config.WORKSPACES_DIR / f"session-{session_id}").resolve()


def _normalize_sub_agents(raw) -> list[dict]:
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    seen: set[str] = set()
    valid_ids = set(agents.agent_ids())
    for item in raw[:6]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()[:32]
        aid = str(item.get("agent_id") or "").strip()
        if not name or not aid:
            continue
        _require_local_model(aid)
        if aid not in valid_ids:
            continue
        sid = str(item.get("id") or "").strip() or ("sub-" + secrets.token_hex(4))
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "id": sid,
            "name": name,
            "agent_id": aid,
            "persona": str(item.get("persona") or "").strip()[:200],
        })
    return out


def _session_dict(r) -> dict:
    raw_dir = (r["work_dir"] if "work_dir" in r.keys() else "") or ""
    eff = Path(raw_dir).expanduser().resolve() if raw_dir.strip() else _default_workspace_path(r["id"])
    parent_sid = (r["parent_session_id"] if "parent_session_id" in r.keys() else "") or ""
    raw_subs = (r["sub_agents"] if "sub_agents" in r.keys() else "[]") or "[]"
    try:
        sub_agents = _normalize_sub_agents(json.loads(raw_subs))
    except Exception:
        sub_agents = []
    return {
        "id": r["id"],
        "title": r["title"],
        "model": r["model"],
        "compute": r["compute"],
        "agent_auto": bool(r["agent_auto"]),
        "selected_skills": json.loads(r["selected_skills"] or "[]"),
        "sop_id": r['sop_id'],
        "sub_agents": sub_agents,
        "parent_session_id": parent_sid,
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
def create_chat_session(request: Request, payload: dict = Body(default={}), user=Depends(auth.current_user), conn=Depends(get_conn)):
    # Resolve the destination before inserting a conversation. Only a local
    # browser may supply arbitrary paths. Named projects stay under the account.
    choices = {"workspace_name", "workspace_session_id", "work_dir"}.intersection(payload)
    if len(choices) > 1:
        raise HTTPException(400, "请只选择一个工作区")
    work_dir = None
    if "workspace_session_id" in payload:
        source = _get_session(conn, str(payload["workspace_session_id"]), user["id"])
        work_dir = _validate_custom_work_dir(_session_dict(source)["effective_work_dir"])
    elif "workspace_name" in payload:
        name = str(payload["workspace_name"] or "").strip()
        if not name or len(name) > 80 or name.endswith(".") or re.search(r'[<>:"/\\|?*\x00-\x1f]', name):
            raise HTTPException(400, "请使用合法的工作区名称，最多 80 个字符")
        root = config.WORKSPACES_DIR.resolve() / f"user-{user['id']}"
        target = (root / name).resolve()
        if target.parent != root:
            raise HTTPException(400, "工作区目录无效")
        work_dir = _validate_custom_work_dir(str(target), create_if_missing=True)
    elif "work_dir" in payload:
        _require_local_execution(request)
        work_dir = _validate_custom_work_dir(str(payload["work_dir"] or ""), bool(payload.get("create_if_missing")))
        if not work_dir:
            raise HTTPException(400, "请选择工作区目录")
    return create_session(payload, user, conn, work_dir=work_dir)


def create_session(payload, user, conn, *, work_dir=None):
    sid = "s-" + secrets.token_urlsafe(12)
    model = payload.get("model") or db.get_setting(conn, "default_model", "dsh")
    if not payload.get("model"):
        installed = [a["id"] for a in agents.detected_agents()]
        if model not in installed:
            model = installed[0] if installed else "dsh"
    _require_local_model(model)
    compute = payload.get("compute") or db.get_setting(conn, "default_compute", "local")
    title = payload.get("title") or "新对话"
    if work_dir is None:
        default_ws = db.get_setting(conn, f"default_workspace:{user['id']}", "")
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
        db.set_setting(conn, f"default_workspace:{user['id']}", resolved)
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
    raw = (path or "").strip().strip('"').strip("'")
    notice = ""
    if raw:
        if os.name == "nt" and re.fullmatch(r"[A-Za-z]:", raw):
            raw = raw + "\\"
        cand = Path(raw).expanduser()
        try:
            target = cand.resolve()
        except OSError:
            target = Path.home().resolve()
            notice = f"路径无法解析（{raw}），已定位到用户目录"
        if not target.exists() or not target.is_dir():
            fallback = None
            for p in target.parents:
                if p.exists() and p.is_dir():
                    fallback = p
                    break
            target = fallback or Path.home().resolve()
            notice = f"目录不存在（{raw}），已定位到 {target}"
    else:
        target = Path.home().resolve()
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
    return {"ok": True, "path": str(target), "parent": parent, "dirs": dirs, "roots": roots, "notice": notice}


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


@app.post("/api/fs/open-explorer")
def fs_open_explorer(request: Request, payload: dict = Body(default={}), user=Depends(auth.current_user), conn=Depends(get_conn)):
    _require_local_execution(request)
    session_id = str(payload.get("session_id") or "").strip()
    rel_path = str(payload.get("path") or "").strip()
    select = bool(payload.get("select", False))
    if session_id:
        _get_session(conn, session_id, user["id"])
        if rel_path:
            target = _workspace_file(conn, session_id, user["id"], rel_path)
            if not target.exists():
                raise HTTPException(status_code=404, detail="目标文件或目录不存在")
        else:
            target = _workspace(session_id, conn=conn).resolve()
    elif rel_path:
        cleaned = rel_path.strip().strip('"').strip("'")
        if re.fullmatch(r"[A-Za-z]:", cleaned):
            cleaned += "\\"
        target = Path(cleaned).expanduser().resolve()
        if not target.exists():
            raise HTTPException(status_code=404, detail="目标目录不存在")
    else:
        target = config.WORKSPACES_DIR.resolve()
        target.mkdir(parents=True, exist_ok=True)

    is_file = target.is_file()
    try:
        if os.name == "nt":
            if is_file or select:
                subprocess.Popen(["explorer.exe", f"/select,{str(target)}"])
            else:
                subprocess.Popen(["explorer.exe", str(target)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(target)] if (is_file or select) else ["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target.parent if is_file else target)])
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"无法打开系统资源管理器：{e}")
    return {"ok": True, "opened": str(target), "is_file": is_file}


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
    if 'sop_id' in payload:
        sop_id = payload['sop_id']
        if not isinstance(sop_id, str) or (sop_id and not chat_workflow.sop_definition(sop_id)):
            raise HTTPException(400, '未知标准 SOP')
        fields.append('sop_id=?'); vals.append(sop_id)
    if "title" in payload and payload["title"] is not None:
        fields.append("title=?"); vals.append(str(payload["title"]))
    if "model" in payload and payload["model"]:
        _require_local_model(payload["model"])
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
    if "sub_agents" in payload and isinstance(payload["sub_agents"], list):
        subs = _normalize_sub_agents(payload["sub_agents"])
        fields.append("sub_agents=?"); vals.append(json.dumps(subs, ensure_ascii=False))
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
    _require_local_model(model)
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
    task = asyncio.create_task(
        _run_chat(
            state,
            session_id,
            user["id"],
            assistant_msg_id,
            model,
            agent_auto,
            skills,
            attachments,
            bool(payload.get("use_rag", False)),
            str(payload.get("target_sub_agent") or ""),
            int(payload.get("max_rounds") or 2),
            intro=(payload.get("allow_intro", True) and not attachments
                   and not payload.get("target_sub_agent") and chat_workflow.wants_intro(message)),
        )
    )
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
    if server not in ("bio", "bio-tools", "bio-struct") or (server == "bio-tools" and tool == "tbtools_run") or (server == "bio-struct" and tool == "pymol_run"):
        _require_local_execution(request)
    arguments = payload.get("arguments") or {}
    if not isinstance(arguments, dict):
        raise HTTPException(status_code=400, detail="arguments 必须是对象")
    if server == 'bio-tools' and tool in ('sop_project_list','sop_sync_to_remote','sop_pull_deliverables'):
        _require_local_execution(request)
        conn = db.connect()
        try:
            if tool == 'sop_project_list':
                data = {'projects':[dict(r) for r in conn.execute('SELECT * FROM sop_projects WHERE user_id=?',(user['id'],))], 'blueprints':sop_sandbox.SOP_BLUEPRINTS}
            else:
                project = sop_sandbox._project(conn,user['id'],arguments.get('project_id',''))
                data = await sop_sandbox.sync_up(conn,project,arguments.get('file_path','')) if tool == 'sop_sync_to_remote' else await sop_sandbox.pull_deliverables(conn,project)
            return {'ok':True,'is_error':False,'text':json.dumps(data,ensure_ascii=False)}
        except (ValueError,KeyError) as exc:
            raise HTTPException(400,str(exc))
        finally:conn.close()
    try:
        result = await mcp_manager.call_tool(server, tool, arguments)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"MCP 调用失败: {e}")
    return {"ok": result["ok"], "is_error": result["is_error"], "text": result["text"]}


@app.post("/api/mcp/refresh")
async def mcp_refresh(payload: dict = Body(default={}), user=Depends(auth.current_user)):
    await mcp_manager.refresh(payload.get("server") or None)
    return {"ok": True, "servers": await mcp_manager.list_servers(with_tools=True)}


@app.get("/api/mcp/presets")
async def mcp_presets(user=Depends(auth.current_user)):
    return {"ok": True, **mcp_manager.scan_mcp_environment()}


@app.post("/api/mcp/scan")
async def mcp_scan(user=Depends(auth.current_user)):
    return {"ok": True, **mcp_manager.scan_mcp_environment()}


@app.post("/api/mcp/presets/{preset_id}/install")
async def mcp_preset_install(preset_id: str, request: Request, payload: dict = Body(default={}), user=Depends(auth.current_user)):
    _require_local_execution(request)
    try:
        result = mcp_manager.install_and_configure_preset(
            preset_id,
            args_override=payload.get("args_override"),
            env_override=payload.get("env_override"),
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if not result.get("ok"):
        return {**result, "scan": mcp_manager.scan_mcp_environment()}
    server = result["server"]
    await mcp_manager.refresh(server["id"])
    tools = await mcp_manager.list_tools(server["id"])
    return {**result, "tools": tools, "scan": mcp_manager.scan_mcp_environment()}


@app.get("/api/skills")
def list_skills(q: str = "", category: str = "", user=Depends(auth.current_user), conn=Depends(get_conn)):
    rows = conn.execute(
        "SELECT id,name,category,author,builtin,tags,description,created_at FROM skills ORDER BY builtin ASC, created_at DESC, name"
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


@app.put("/api/skills/{skill_id}")
def update_skill(skill_id: str, payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    row = conn.execute("SELECT * FROM skills WHERE id=?", (skill_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="技能不存在")
    if row["builtin"]:
        raise HTTPException(status_code=400, detail="内置技能不可直接修改，请先「另存为我的」再编辑")
    name = str(payload.get("name", row["name"])).strip()
    body = str(payload.get("body", row["body"])).strip()
    if not name or not body:
        raise HTTPException(status_code=400, detail="技能名和正文不能为空")
    category = str(payload.get("category") or row["category"] or "通用科研工具").strip()
    description = str(payload.get("description") if "description" in payload else row["description"]).strip()
    tags_raw = payload.get("tags")
    if tags_raw is None:
        tags_json = row["tags"] or "[]"
    elif isinstance(tags_raw, str):
        tags_json = json.dumps([x.strip() for x in re.split(r"[,，\s]+", tags_raw) if x.strip()], ensure_ascii=False)
    elif isinstance(tags_raw, list):
        tags_json = json.dumps([str(x).strip() for x in tags_raw if str(x).strip()], ensure_ascii=False)
    else:
        tags_json = row["tags"] or "[]"
    conn.execute(
        "UPDATE skills SET name=?, category=?, description=?, tags=?, body=? WHERE id=?",
        (name, category, description, tags_json, body, skill_id),
    )
    conn.commit()
    updated = conn.execute("SELECT * FROM skills WHERE id=?", (skill_id,)).fetchone()
    return {"ok": True, "skill": _skill_dict(updated, detail=True)}


@app.post("/api/sessions/{session_id}/distill-skill")
async def distill_session_to_skill(
    session_id: str,
    payload: dict = Body(default={}),
    user=Depends(auth.current_user),
    conn=Depends(get_conn),
):
    row = _get_session(conn, session_id, user["id"])
    ws = _workspace(session_id, conn=conn)
    mode = str(payload.get("mode") or "fast").strip().lower()
    if mode not in ("fast", "ai"):
        mode = "fast"
    _require_local_model(payload.get("model") or row["model"])
    return await skill_distiller.distill_session_skill(
        conn,
        row,
        user["id"],
        ws,
        mode=mode,
        model=str(payload.get("model") or ""),
        include_notebook=bool(payload.get("include_notebook", True)),
        include_tasks=bool(payload.get("include_tasks", True)),
        focus=str(payload.get("focus") or ""),
    )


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
        stream = io.BytesIO(raw)
        if zipfile.is_zipfile(stream):
            try:
                with zipfile.ZipFile(stream) as z:
                    for entry in z.infolist():
                        if entry.is_dir() or Path(entry.filename).name.lower() != "skill.md":
                            continue
                        if entry.file_size > 1024 * 1024:
                            raise HTTPException(413, "单个 SKILL.md 超过 1 MiB")
                        txt = z.read(entry).decode("utf-8", errors="replace")
                        items.append((Path(entry.filename).parent.name or "技能", txt))
                        if len(items) == 20:
                            break
            except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
                raise HTTPException(400, "无法读取技能压缩包") from exc
        elif (file.filename or "").lower().endswith(".zip"):
            raise HTTPException(400, "无效的技能压缩包")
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
    before_ts = time.time() - 0.5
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


@app.post("/api/ssh/parse")
def ssh_parse_command(payload: dict = Body(...), user=Depends(auth.current_user)):
    try:
        parsed = ssh_manager.parse_ssh_command(str(payload.get("command") or ""))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"ok": True, "parsed": parsed}


@app.get("/api/ssh/env-presets")
def ssh_env_presets(user=Depends(auth.current_user)):
    return {
        "ok": True,
        "presets": ssh_manager.ENV_PRESETS,
        "mirrors": list(env_doctor.CN_MIRRORS.values()),
    }


@app.post("/api/ssh/provision-env")
async def ssh_provision_env(request: Request, payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    host_id = str(payload.get("id") or "").strip()
    if not host_id:
        raise HTTPException(status_code=400, detail="id 不能为空")
    dry_run = bool(payload.get("dry_run", False))
    if not dry_run:
        _require_local_execution(request)
    engine = str(payload.get("engine") or "uv").strip().lower()
    work_dir = str(payload.get("work_dir") or "").strip()
    env_name = str(payload.get("env_name") or "").strip() or f"bio-{engine}"
    preset = str(payload.get("preset") or "").strip()
    raw_pkgs = payload.get("packages")
    if isinstance(raw_pkgs, str):
        packages = [x.strip() for x in re.split(r"[\s,，;；\n]+", raw_pkgs) if x.strip()]
    elif isinstance(raw_pkgs, list):
        packages = [str(x).strip() for x in raw_pkgs if str(x).strip()]
    elif preset in ssh_manager.ENV_PRESETS:
        packages = list(ssh_manager.ENV_PRESETS[preset].get(engine, []))
    else:
        packages = list(ssh_manager.ENV_PRESETS["bio-core"].get(engine, []))
    mirror = env_doctor.get_mirror(str(payload.get("mirror") or "tuna"))
    docker_image = str(payload.get("docker_image") or ssh_manager.ENV_PRESETS.get(preset, {}).get("docker_image") or "python:3.11-slim")
    mem_gb = int(payload.get("mem_limit_gb") or 4)
    cpu_lim = int(payload.get("cpu_limit") or 2)
    try:
        res = await ssh_manager.provision_isolated_env(
            conn,
            host_id=host_id,
            engine=engine,
            work_dir=work_dir,
            env_name=env_name,
            packages=packages,
            mirror_pypi=mirror["pypi"],
            mirror_conda_base=mirror["conda_base"],
            docker_image=docker_image,
            mem_limit_gb=mem_gb,
            cpu_limit=cpu_lim,
            dry_run=dry_run,
            timeout=int(payload.get("timeout") or 300),
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e))
    if not dry_run:
        tid = "task-" + secrets.token_hex(4)
        status = "成功" if res["ok"] else "失败"
        log = f"[provision {engine}] {res['target_path']}\n$ {res['command_preview']}\n" + (res.get("stdout") or "") + ("\n[stderr]\n" + res["stderr"] if res.get("stderr") else "")
        conn.execute(
            "INSERT INTO tasks(id,user_id,session_id,name,status,kind,started_at,finished_at,duration,env,log) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (tid, user["id"], None, f"远端安全构建 {engine}:{env_name}", status, "ssh_env", db.now(), db.now(), f"{res.get('duration_ms',0)/1000:.1f}s", f"ssh:{host_id}", log[:20000]),
        )
        conn.commit()
        res["task_id"] = tid
    return res


@app.delete("/api/ssh/hosts/{host_id}")
def ssh_delete_host(host_id: str, user=Depends(auth.current_user), conn=Depends(get_conn)):
    if not ssh_manager.delete_host(conn, host_id):
        raise HTTPException(status_code=404, detail="主机不存在（~/.ssh/config 中的条目请直接改配置文件）")
    return {"ok": True}


@app.post("/api/ssh/test", include_in_schema=False)
@app.post("/api/ssh/check", summary="检查 SSH 连接")
async def ssh_check(payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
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
    # Auto-route `scp [-r] ... [user@]host:/remote/dir` (with optional leading `cd "<local_dir>"`) via saved SFTP/SSH credentials
    m_scp = re.search(r'(?:^|\n|&&|;)\s*scp\s+(?:-\S+\s+)*(.+?)\s+(?:([^@\s]+)@)?([^\s:]+):([^\s"\']+)', code.strip())
    if m_scp and language in ("powershell", "pwsh", "ps1", "bash", "sh", "shell", "cmd", "bat"):
        src_tokens_raw, u_scp, h_scp, remote_root = m_scp.group(1).strip(), (m_scp.group(2) or ""), m_scp.group(3), m_scp.group(4).rstrip("/")
        matched_host = next((sh for sh in ssh_manager.list_hosts(conn).get("hosts") or [] if sh.get("host") == h_scp and (not u_scp or sh.get("username") == u_scp)), None)
        if matched_host:
            m_cd = re.search(r'^\s*cd\s+(?:"([^"]+)"|\'([^\']+)\'|([^\r\n;]+))', code.strip())
            base_dir = Path((m_cd.group(1) or m_cd.group(2) or m_cd.group(3)).strip()) if m_cd else ws
            if not base_dir.is_absolute():
                base_dir = (ws / base_dir).resolve()
            uploaded, failed = [], []
            src_tokens = [tok.strip("\"'") for tok in re.findall(r'"[^"]+"|\'[^\']+\'|\S+', src_tokens_raw)]
            for tok in src_tokens:
                lp = Path(tok) if Path(tok).is_absolute() else (base_dir / tok)
                if lp.is_file():
                    pairs = [(lp, remote_root)]
                elif lp.is_dir():
                    pairs = [(f, f"{remote_root}/{tok.rstrip('/\\\\')}/{f.parent.relative_to(lp).as_posix()}".rstrip("/.")) for f in sorted(lp.rglob("*")) if f.is_file()]
                else:
                    failed.append(f"找不到本地路径: {tok}")
                    continue
                made_dirs = set()
                for fpath, rdir in pairs:
                    rdir = rdir.rstrip("/")
                    if rdir not in made_dirs:
                        await ssh_manager.exec_host(conn, matched_host["id"], f"mkdir -p '{rdir}'", 20)
                        made_dirs.add(rdir)
                    try:
                        await ssh_manager.upload_to_host(conn, matched_host["id"], fpath, rdir)
                        uploaded.append(f"{fpath.name} -> {rdir}/{fpath.name}")
                    except Exception as exc:
                        failed.append(f"{fpath.name}: {exc}")
            duration = f"{(time.perf_counter() - t0):.1f}s"
            ok_scp = bool(uploaded) and not failed
            out_txt = "\n".join([f"已通过 SFTP 自动免密上传 {len(uploaded)} 个文件到 {matched_host['name']}:{remote_root}", *uploaded])
            err_txt = "\n".join(failed)
            conn.execute(
                "UPDATE tasks SET status=?, finished_at=?, duration=?, log=? WHERE id=?",
                ("成功" if ok_scp else "失败", db.now(), duration, (out_txt + ("\n" + err_txt if err_txt else ""))[:20000], task_id),
            )
            conn.commit()
            return {"ok": ok_scp, "exit_code": 0 if ok_scp else 1, "stdout": out_txt, "stderr": err_txt, "duration_ms": int((time.perf_counter()-t0)*1000), "cwd": str(base_dir), "task_id": task_id, "artifacts": []}
    # Auto-route & unwrap bare `ssh user@host` or `ssh user@host "cmd"` whether on local or already on ssh:*
    if language in ("powershell", "pwsh", "ps1", "bash", "sh", "shell", "cmd", "bat"):
        m_ssh = re.match(r'^\s*ssh\s+(?:-\S+\s+)*?(?:([^@\s]+)@)?([^\s"\']+)(?:\s+(?:"([\s\S]*?)"|\'([\s\S]*?)\'|(.+)))?\s*$', code.strip())
        if m_ssh:
            u_match, h_match = (m_ssh.group(1) or ""), m_ssh.group(2)
            inner_cmd = (m_ssh.group(3) or m_ssh.group(4) or m_ssh.group(5) or "").strip()
            for sh in ssh_manager.list_hosts(conn).get("hosts") or []:
                if sh.get("host") == h_match and (not u_match or sh.get("username") == u_match):
                    remote_id = sh["id"]
                    code = inner_cmd or "echo \"已直连 $(hostname) ($(whoami))，当前目录: $(pwd) — 接下来直接输入远端命令即可\""
                    language = "bash"
                    break
    if remote_id:
        if language in ("powershell", "pwsh", "ps1", "shell", "cmd", "bat", "sh"):
            language = "bash"
        host = ssh_manager.find_host(conn, remote_id)
        if not host: raise HTTPException(404, "SSH host not found")
        if language not in ("python","r","bash","javascript","js"): raise HTTPException(400,"Unsupported remote language")
        env_label = "ssh:" + host["name"]
    task_id = "task-" + secrets.token_hex(4)
    started = db.now()
    t0 = time.perf_counter()
    before_ts = time.time() - 0.5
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
    artifacts = [] if remote_id else _scan_recent_artifacts(ws, before_ts, session_id)
    return {"ok": result["ok"], **result, "task_id": task_id, "artifacts": artifacts}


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
    ws = _workspace(session_id, conn=conn).resolve()
    target = (ws / path).resolve()
    if ws != target and ws not in target.parents:
        raise HTTPException(status_code=400, detail="非法路径")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(str(target), filename=target.name)


@app.get("/api/files/export-image")
async def export_workspace_image(
    session_id: str = Query(...),
    path: str = Query(...),
    fmt: str = Query("png"),
    dpi: int = Query(300),
    user=Depends(auth.current_user),
    conn=Depends(get_conn),
):
    _get_session(conn, session_id, user["id"])
    ws = _workspace(session_id, conn=conn).resolve()
    target = (ws / path).resolve()
    if ws != target and ws not in target.parents:
        raise HTTPException(status_code=400, detail="非法路径")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="图片文件不存在")
    try:
        filename, media_type, content = await asyncio.to_thread(image_export.export_figure, target, fmt, dpi)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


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
    file_info: dict[str, Any] = {"id": fid, "name": safe, "size": len(data), "path": str(dest)}
    if session_id:
        from urllib.parse import quote

        rel = f"uploads/{safe}"
        file_info["rel_path"] = rel
        file_info["raw_url"] = f"/api/files/raw?session_id={quote(session_id, safe='')}&path={quote(rel, safe='')}"
    return {"ok": True, "file": file_info}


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


@app.get("/api/literature/blacklist")
def lit_get_blacklist(user=Depends(auth.current_user), conn=Depends(get_conn)):
    key = f"ref_blacklist_u{user['id']}"
    raw = db.get_setting(conn, key, "")
    lines = [x.strip() for x in raw.splitlines() if x.strip()]
    return {"ok": True, "text": raw, "entries": lines}


@app.put("/api/literature/blacklist")
def lit_set_blacklist(payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    text = str(payload.get("text") or "").strip()
    if len(text) > 50_000:
        raise HTTPException(status_code=400, detail="预警期刊名单内容过长（上限 50 KB）")
    key = f"ref_blacklist_u{user['id']}"
    db.set_setting(conn, key, text)
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    return {"ok": True, "text": text, "entries": lines, "count": len(lines)}


@app.post("/api/literature/scan")
async def lit_scan(payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    raw_text = str(payload.get("text") or "")
    items = payload.get("items")
    if items is not None and not isinstance(items, list):
        raise HTTPException(status_code=400, detail="items 必须是列表")
    if not raw_text.strip() and not items:
        raise HTTPException(status_code=400, detail="请粘贴参考文献、DOI/PMID、BibTeX，或选择 PubMed 检索结果")
    bl_key = f"ref_blacklist_u{user['id']}"
    bl_text = str(payload.get("blacklist_text") if "blacklist_text" in payload else db.get_setting(conn, bl_key, ""))
    bl_lines = [x.strip() for x in bl_text.splitlines() if x.strip()]
    contact = db.get_setting(conn, "pubmed_email", config.PUBMED_EMAIL)
    return await ref_scanner.scan_references(
        raw_text=raw_text,
        items=items,
        blacklist=bl_lines,
        contact_email=contact,
    )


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


@app.post('/api/plot/audit')
def plot_audit(payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    session_id = str(payload.get('session_id') or '')
    _get_session(conn, session_id, user['id'])
    paths = []
    for key in ('generated_path', 'reference_path'):
        value = payload.get(key)
        if key == 'reference_path' and value is None:
            paths.append(None)
            continue
        if not isinstance(value, str) or not value.strip():
            raise HTTPException(400, key + ' must be a nonempty workspace path')
        path = _workspace_file(conn, session_id, user['id'], value)
        if not path.is_file():
            raise HTTPException(404, key + ' not found')
        paths.append(path)
    try:
        return {'ok': True, 'audit': plot_critic.audit_generated_figure(*paths)}
    except (OSError, ValueError) as exc:
        raise HTTPException(400, 'Invalid figure: ' + str(exc)) from exc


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


def _team_call(fn, *args):
    try:
        return fn(*args)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get('/api/teams')
async def teams_list(user=Depends(auth.current_user), conn=Depends(get_conn)):
    return {'ok': True, 'teams': team_hub.list_teams(conn, user['id'])}


@app.post('/api/teams')
async def teams_create(payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    return {'ok': True, 'team': _team_call(team_hub.create_team, conn, user['id'], payload)}


@app.get('/api/teams/{team_id}')
async def teams_detail(team_id: str, user=Depends(auth.current_user), conn=Depends(get_conn)):
    return {'ok': True, 'team': _team_call(team_hub.get_team_detail, conn, team_id, user['id'])}


@app.delete('/api/teams/{team_id}')
async def teams_delete(team_id: str, user=Depends(auth.current_user), conn=Depends(get_conn)):
    _team_call(team_hub.delete_team, conn, team_id, user['id'])
    return {'ok': True}


@app.post('/api/teams/{team_id}/agents')
async def teams_add_agent(team_id: str, payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    return {'ok': True, 'agent': _team_call(team_hub.add_agent_node, conn, team_id, user['id'], payload)}


@app.delete('/api/teams/{team_id}/agents/{node_id}')
async def teams_remove_agent(team_id: str, node_id: str, user=Depends(auth.current_user), conn=Depends(get_conn)):
    _team_call(team_hub.remove_agent_node, conn, team_id, user['id'], node_id)
    return {'ok': True}


@app.post('/api/teams/{team_id}/send')
async def teams_send(team_id: str, payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
    return {'ok': True, 'team': _team_call(team_hub.start_team_run, conn, team_id, user['id'], payload)}


@app.post('/api/teams/{team_id}/stop')
async def teams_stop(team_id: str, user=Depends(auth.current_user)):
    _team_call(team_hub.stop_team_run, team_id, user['id'])
    return {'ok': True}



# GitHub authentication and controlled remote SOP endpoints.
from fastapi.responses import RedirectResponse
from urllib.parse import urlencode
from . import github_auth, sop_sandbox


def _local_execution_enabled():
    return os.environ.get('YCFS_ENABLE_LOCAL_EXECUTION') == '1'


def _is_loopback_request(request):
    from ipaddress import ip_address
    from urllib.parse import urlsplit
    try:
        hosts={'127.0.0.1','::1','localhost'}
        return bool(request.client and ip_address(request.client.host).is_loopback and request.url.hostname in hosts and (not request.headers.get('origin') or urlsplit(request.headers['origin']).hostname in hosts))
    except ValueError:return False


@app.get('/api/auth/github/status')
async def github_status():
    return await asyncio.to_thread(github_auth.public_status)


@app.put('/api/auth/github/config')
async def github_config(request: Request,payload: dict=Body(...)):
    _require_local_execution(request)
    try:github_auth.save_config(payload)
    except ValueError as exc:raise HTTPException(400,str(exc))
    return await asyncio.to_thread(github_auth.public_status)


@app.get('/api/auth/github/start')
def github_start():
    cfg=github_auth.get_oauth_config()
    if not cfg['client_id'] or not cfg['client_secret']:raise HTTPException(400,'请先配置 GitHub OAuth Client ID 和 Secret')
    state=github_auth.new_state()
    response=RedirectResponse('https://github.com/login/oauth/authorize?'+urlencode({'client_id':cfg['client_id'],'redirect_uri':cfg['redirect_uri'],'scope':'read:user user:email','state':state}))
    response.set_cookie('github_oauth_state',state,httponly=True,samesite='lax',max_age=600,path='/api/auth/github')
    return response


def _github_login_response(conn,identity,response,bootstrap):
    user=github_auth.upsert_github_user(conn,identity['login'],identity.get('name'),identity.get('email'),identity.get('avatar_url'),allow_bootstrap_admin=bootstrap)
    _set_cookie(response,auth.issue_token(conn,user['id']))
    return {'ok':True,'user':auth.public_user(user)}


@app.get('/api/auth/github/callback')
async def github_callback(request: Request,state: str='',code: str='',conn=Depends(get_conn)):
    if not code or not github_auth.consume_state(state,request.cookies.get('github_oauth_state','')):raise HTTPException(400,'GitHub state 无效、已使用或过期，请重新登录')
    try:
        identity=await github_auth.exchange_code(code)
        response=RedirectResponse('/?github_login=ok')
        _github_login_response(conn,identity,response,_is_loopback_request(request))
        response.delete_cookie('github_oauth_state',path='/api/auth/github')
        return response
    except Exception:raise HTTPException(400,'GitHub 授权失败，请重新登录')


@app.post('/api/auth/github/local-cli')
async def github_local_cli(request: Request,response: Response,conn=Depends(get_conn)):
    _require_local_execution(request)
    try:
        identity=await asyncio.to_thread(github_auth.local_gh_user)
        # gh's identity is trusted on this explicitly enabled local machine.
        return _github_login_response(conn,identity,response,True)
    except Exception:raise HTTPException(400,'GitHub CLI 未登录或身份读取失败，请运行 gh auth login')


@app.post('/api/auth/github/token')
async def github_token(request: Request,response: Response,payload: dict=Body(...),conn=Depends(get_conn)):
    # Prevent login CSRF from arbitrary web origins while allowing direct clients.
    origin=request.headers.get('origin')
    if origin:
        from urllib.parse import urlsplit
        if urlsplit(origin).netloc != request.url.netloc:raise HTTPException(403,'登录请求来源不匹配')
    try:
        identity=await github_auth.token_user(payload.get('token',''))
        return _github_login_response(conn,identity,response,_is_loopback_request(request))
    except Exception:raise HTTPException(400,'GitHub token 无效或网络不可用')


def _sop_project(conn,user,pid):
    try:return sop_sandbox._project(conn,user['id'],pid)
    except KeyError:raise HTTPException(404,'SOP 项目不存在')


@app.get('/api/sop/blueprints')
def sop_blueprints(user=Depends(auth.current_user)):
    return {'blueprints':[{'id':k,**v} for k,v in sop_sandbox.SOP_BLUEPRINTS.items()]}


@app.get('/api/sop/projects')
def sop_projects(user=Depends(auth.current_user),conn=Depends(get_conn)):
    return {'projects':[dict(r) for r in conn.execute('SELECT * FROM sop_projects WHERE user_id=? ORDER BY created_at DESC',(user['id'],))]}


@app.post('/api/sop/projects')
def sop_project_create(payload: dict=Body(...),user=Depends(auth.current_user),conn=Depends(get_conn)):
    try:return {'project':sop_sandbox.create_project(conn,user['id'],payload)}
    except (ValueError,KeyError,TypeError) as exc:raise HTTPException(400,str(exc))


@app.delete('/api/sop/projects/{project_id}')
def sop_project_delete(project_id: str,user=Depends(auth.current_user),conn=Depends(get_conn)):
    _sop_project(conn,user,project_id)
    if conn.execute("SELECT 1 FROM sop_jobs WHERE project_id=? AND status IN ('submitted','running')",(project_id,)).fetchone():raise HTTPException(409,'项目仍有运行中的任务')
    conn.execute('DELETE FROM sop_projects WHERE id=?',(project_id,));conn.commit()
    return {'ok':True}  # Metadata only; never delete remote data.


@app.post('/api/sop/projects/{project_id}/init')
async def sop_project_init(project_id: str,request: Request,user=Depends(auth.current_user),conn=Depends(get_conn)):
    _require_local_execution(request);p=_sop_project(conn,user,project_id)
    try:return await sop_sandbox.initialize(conn,p)
    except ValueError as exc:raise HTTPException(400,str(exc))


@app.post('/api/sop/projects/{project_id}/sync-up')
async def sop_project_sync(project_id: str,request: Request,payload: dict=Body(...),user=Depends(auth.current_user),conn=Depends(get_conn)):
    _require_local_execution(request);p=_sop_project(conn,user,project_id)
    try:return await sop_sandbox.sync_up(conn,p,payload.get('file_path',''))
    except ValueError as exc:raise HTTPException(400,str(exc))


@app.post('/api/sop/projects/{project_id}/submit')
async def sop_project_submit(project_id: str,request: Request,payload: dict=Body(...),user=Depends(auth.current_user),conn=Depends(get_conn)):
    _require_local_execution(request);p=_sop_project(conn,user,project_id)
    job_id='job-'+uuid.uuid4().hex;command=payload.get('command','')
    try:
        wrapped=sop_sandbox.build_fenced_detached_command(p,job_id,command)
        # Init verifies immutable environment manifest and rejects symlink folders.
        await sop_sandbox.initialize(conn,p)
        await sop_sandbox.remote_exec(conn,p,wrapped)
    except ValueError as exc:raise HTTPException(400,str(exc))
    conn.execute('INSERT INTO sop_jobs(id,project_id,user_id,stage,status,command_preview,wrapped_command,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)',(job_id,project_id,user['id'],str(payload.get('stage','analysis'))[:80],'submitted',command,wrapped,db.now(),db.now()));conn.commit()
    return {'job':dict(conn.execute('SELECT * FROM sop_jobs WHERE id=?',(job_id,)).fetchone())}


@app.get('/api/sop/projects/{project_id}/jobs')
def sop_project_jobs(project_id: str,user=Depends(auth.current_user),conn=Depends(get_conn)):
    _sop_project(conn,user,project_id)
    return {'jobs':[dict(r) for r in conn.execute('SELECT * FROM sop_jobs WHERE project_id=? AND user_id=? ORDER BY created_at DESC',(project_id,user['id']))]}


@app.post('/api/sop/jobs/{job_id}/poll')
async def sop_job_poll(job_id: str,request: Request,user=Depends(auth.current_user),conn=Depends(get_conn)):
    import shlex
    _require_local_execution(request)
    row=conn.execute('SELECT * FROM sop_jobs WHERE id=? AND user_id=?',(job_id,user['id'])).fetchone()
    if not row:raise HTTPException(404,'SOP 任务不存在')
    p=_sop_project(conn,user,row['project_id']);base=p['remote_root']+'/04_logs/'+job_id
    try:
        response=await sop_sandbox.remote_exec(conn,p,'if [ -f '+shlex.quote(base+'.status.json')+' ]; then head -c 1000000 '+shlex.quote(base+'.status.json')+'; else printf \'{"status":"submitted"}\'; fi')
        status=json.loads(response['stdout'])
        if status.get('status') not in ('submitted','running','done','failed'):raise ValueError('Invalid remote job status')
        logs=await sop_sandbox.remote_exec(conn,p,'tail -n 40 '+shlex.quote(base+'.log'))
    except (ValueError,json.JSONDecodeError) as exc:raise HTTPException(400,str(exc))
    conn.execute('UPDATE sop_jobs SET status=?,deliverables_json=?,log_tail=?,updated_at=? WHERE id=?',(status['status'],json.dumps(status.get('deliverables',[])),logs['stdout'][-20000:],db.now(),job_id));conn.commit()
    return {'job':dict(conn.execute('SELECT * FROM sop_jobs WHERE id=?',(job_id,)).fetchone()),'remote_status':status}


@app.post('/api/sop/projects/{project_id}/pull-deliverables')
async def sop_project_pull(project_id: str,request: Request,user=Depends(auth.current_user),conn=Depends(get_conn)):
    _require_local_execution(request);p=_sop_project(conn,user,project_id)
    try:result=await sop_sandbox.pull_deliverables(conn,p)
    except ValueError as exc:raise HTTPException(400,str(exc))
    conn.execute('UPDATE sop_jobs SET synced_files_json=?,updated_at=? WHERE project_id=?',(json.dumps(result['files']),db.now(),project_id));conn.commit()
    return result


def _artifact_relative(workspace: Path, value):
    """Constrain engine-returned artifacts as well as user inputs to the workspace."""
    if value is None:
        return None
    if not isinstance(value, (str, Path)) or not str(value):
        raise ValueError('Invalid artifact path')
    text = str(value).replace('\\', '/')
    if '\x00' in text or '..' in text.split('/'):
        raise ValueError('Unsafe artifact path')
    root = workspace.resolve()
    path = (root / text).resolve()
    if not path.is_relative_to(root):
        raise ValueError('Artifact path escapes workspace')
    return path.relative_to(root).as_posix()


@app.get('/api/pipelines/catalog')
def pipelines_catalog(user=Depends(auth.current_user)):
    return {'pipelines': bio_pipelines.PIPELINE_CATALOG}


@app.post('/api/pipelines/run')
async def pipelines_run(request: Request, payload: dict = Body(...),
                        user=Depends(auth.current_user), conn=Depends(get_conn)):
    _require_local_execution(request)
    session_id = str(payload.get('session_id') or '')
    _get_session(conn, session_id, user['id'])
    ws = _workspace(session_id, conn=conn)
    params = payload.get('params')
    if params is not None and not isinstance(params, dict):
        raise HTTPException(400, 'params must be an object')
    pipeline_id = str(payload.get('pipeline_id') or '')
    started_at, started = db.now(), time.monotonic()
    try:
        result = await asyncio.to_thread(bio_pipelines.run_pipeline, pipeline_id, ws, params or {})
        outputs = [_artifact_relative(ws, path) for path in result['outputs']]
        audits = result.get('figure_audits', {})
        figures = []
        for path in outputs:
            if path.lower().endswith('.png'):
                svg = str(Path(path).with_suffix('.svg')).replace('\\', '/')
                figures.append({'path': path, 'svg_path': svg if svg in outputs else None,
                                'audit': audits.get(Path(path).name, {})})
        response = {'ok': True, 'pipeline_id': pipeline_id,
                    'run_dir': _artifact_relative(ws, result['output_dir']),
                    'manifest_path': _artifact_relative(ws, result['manifest_path']),
                    'qc_summary': result.get('qc_summary', {}),
                    'tables': [path for path in outputs if Path(path).suffix.lower() in ('.csv', '.tsv')],
                    'figures': figures}
    except (ValueError, TypeError, KeyError, OSError) as exc:
        raise HTTPException(400, str(exc)) from exc
    task_id = 'task-' + secrets.token_hex(8)
    conn.execute(
        'INSERT INTO tasks(id,user_id,session_id,name,status,kind,started_at,finished_at,duration,env,log) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
        (task_id, user['id'], session_id, f'SOP: {pipeline_id}', '成功', 'pipeline', started_at,
         db.now(), f'{time.monotonic()-started:.1f}s', 'local', json.dumps(response, ensure_ascii=False)))
    conn.commit()
    return {**response, 'task_id': task_id}


@app.post('/api/plot/auto-reproduce')
async def plot_auto_reproduce(request: Request, payload: dict = Body(...),
                              user=Depends(auth.current_user), conn=Depends(get_conn)):
    _require_local_model(payload.get('agent_id'))
    _require_local_execution(request)
    session_id = str(payload.get('session_id') or '')
    _get_session(conn, session_id, user['id'])
    ws = _workspace(session_id, conn=conn)
    paths = {}
    for key in ('reference_path', 'data_path'):
        value = payload.get(key)
        if key == 'data_path' and value is None:
            paths[key] = None
            continue
        if not isinstance(value, str) or not value.strip():
            raise HTTPException(400, key + ' must be a nonempty workspace path')
        path = _workspace_file(conn, session_id, user['id'], value)
        if not path.is_file():
            raise HTTPException(400, key + ' not found')
        paths[key] = path
    try:
        max_rounds = payload.get('max_rounds', 3)
        if isinstance(max_rounds, bool) or int(max_rounds) != float(max_rounds) or not 1 <= int(max_rounds) <= 5:
            raise ValueError('max_rounds must be an integer between 1 and 5')
        pass_score = float(payload.get('pass_score', 78.))
        if not 0 <= pass_score <= 100:
            raise ValueError('pass_score must be between 0 and 100')
        for key in ('output_stem', 'user_prompt', 'agent_id'):
            if key in payload and not isinstance(payload[key], str):
                raise ValueError(key + ' must be a string')
        result = await auto_plot_loop.run_auto_plot_loop(
            work_dir=ws, reference_path=paths['reference_path'], data_path=paths['data_path'],
            output_stem=payload.get('output_stem') or 'reproduced_figure',
            user_prompt=payload.get('user_prompt') or '', agent_id=payload.get('agent_id') or 'codex',
            max_rounds=int(max_rounds), pass_score=pass_score)
        result = dict(result)
        for key in ('final_png', 'final_svg', 'final_script'):
            if key in result:
                result[key] = _artifact_relative(ws, result[key])
        result['rounds'] = [dict(r) for r in result.get('rounds', [])]
        for record in result['rounds']:
            for key in ('png_path', 'svg_path', 'script_path'):
                if key in record:
                    record[key] = _artifact_relative(ws, record[key])
        if result.get('data_schema') is not None:
            result['data_schema'] = dict(result['data_schema'])
            if result['data_schema'].get('path'):
                result['data_schema']['path'] = _artifact_relative(ws, result['data_schema']['path'])
    except (ValueError, TypeError, OSError, OverflowError) as exc:
        raise HTTPException(400, str(exc)) from exc
    return {'ok': True, **result}


@app.post('/api/sessions/{session_id}/export-report')
async def session_export_report(session_id: str, payload: dict = Body(default={}),
                                user=Depends(auth.current_user), conn=Depends(get_conn)):
    session = _get_session(conn, session_id, user['id'])
    ws = _workspace(session_id, conn=conn)
    messages = [dict(row) for row in conn.execute(
        'SELECT * FROM messages WHERE session_id=? ORDER BY id', (session_id,)).fetchall()]
    tasks = [dict(row) for row in conn.execute(
        'SELECT * FROM tasks WHERE session_id=? AND user_id=? ORDER BY started_at',
        (session_id, user['id'])).fetchall()]
    formats = payload.get('formats')
    if formats is not None and (not isinstance(formats, list) or any(not isinstance(f, str) for f in formats)):
        raise HTTPException(400, 'formats must be a list of format names')
    for key in ('author_name', 'report_slug'):
        if payload.get(key) is not None and not isinstance(payload[key], str):
            raise HTTPException(400, key + ' must be a string')
    try:
        result = await asyncio.to_thread(
            bio_report_builder.export_scientific_report, ws, session['title'], messages,
            tasks=tasks, formats=formats, author_name=payload.get('author_name') or user['name'],
            report_slug=payload.get('report_slug') or '')
        return {**result, 'files': {key: _artifact_relative(ws, path) for key, path in result['files'].items()}}
    except (ValueError, TypeError, OSError) as exc:
        raise HTTPException(400, str(exc)) from exc


def get_marketplace_conn(conn=Depends(get_conn)):
    # ASGI clients may skip lifespan startup; new databases still get the catalog.
    bio_marketplace.ensure_tables(conn)
    bio_marketplace.seed_community_starters(conn)
    return conn


def _marketplace_call(operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(404, "Marketplace item not found") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _marketplace_item_response(item):
    item = dict(item)
    preview = item.get("preview_image", "")
    if preview.startswith("marketplace_previews/"):
        item["preview_image"] = "/api/marketplace/previews/" + Path(preview).name
    return item


def _marketplace_payload(payload):
    payload = dict(payload)
    preview = payload.get("preview_image", "")
    # Editing an item sends back its public API image URL; persist the local reference.
    prefix = "/api/marketplace/previews/"
    if isinstance(preview, str) and preview.startswith(prefix):
        filename = preview[len(prefix):]
        if not re.fullmatch(r"[A-Za-z0-9._-]+", filename):
            raise HTTPException(400, "Invalid marketplace preview filename")
        payload["preview_image"] = "marketplace_previews/" + filename
    return payload


@app.get("/api/marketplace/items")
def marketplace_items(category: str = "", query: str = "", author: str = "",
                      mine: bool = False, starred: bool = False, sort: str = "stars",
                      user=Depends(auth.current_user), conn=Depends(get_marketplace_conn)):
    items = _marketplace_call(bio_marketplace.list_items, conn, user["id"], category=category,
                              query=query, author=author, mine_only=mine, starred_only=starred, sort=sort)
    return {"ok": True, "items": [_marketplace_item_response(item) for item in items]}


@app.post("/api/marketplace/items")
def marketplace_publish(payload: dict = Body(...), user=Depends(auth.current_user),
                        conn=Depends(get_marketplace_conn)):
    item = _marketplace_call(bio_marketplace.publish_item, conn, user, _marketplace_payload(payload))
    return {"ok": True, "item": _marketplace_item_response(item)}


@app.put("/api/marketplace/items/{item_id}")
def marketplace_update(item_id: str, payload: dict = Body(...), user=Depends(auth.current_user),
                       conn=Depends(get_marketplace_conn)):
    item = _marketplace_call(bio_marketplace.update_item, conn, user, item_id, _marketplace_payload(payload))
    return {"ok": True, "item": _marketplace_item_response(item)}


@app.delete("/api/marketplace/items/{item_id}")
def marketplace_delete(item_id: str, user=Depends(auth.current_user), conn=Depends(get_marketplace_conn)):
    _marketplace_call(bio_marketplace.delete_item, conn, user, item_id)
    return {"ok": True}


@app.post("/api/marketplace/items/{item_id}/star")
def marketplace_star(item_id: str, user=Depends(auth.current_user), conn=Depends(get_marketplace_conn)):
    return {"ok": True, **_marketplace_call(bio_marketplace.toggle_star, conn, user, item_id)}


@app.post("/api/marketplace/items/{item_id}/fork")
def marketplace_fork(item_id: str, payload: dict = Body(default={}), user=Depends(auth.current_user),
                     conn=Depends(get_marketplace_conn)):
    title = payload.get("title", "")
    if not isinstance(title, str):
        raise HTTPException(400, "Fork title must be text")
    item = _marketplace_call(bio_marketplace.fork_item, conn, user, item_id, title)
    return {"ok": True, "item": _marketplace_item_response(item)}


@app.get("/api/marketplace/items/{item_id}/export")
def marketplace_export(item_id: str, user=Depends(auth.current_user), conn=Depends(get_marketplace_conn)):
    filename, zip_bytes = _marketplace_call(bio_marketplace.export_open_source_bundle, conn, item_id,
                                           viewer_user_id=user["id"])
    return Response(content=zip_bytes, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@app.post("/api/marketplace/sync-github-stars")
async def marketplace_sync_github_stars(payload: dict = Body(default={}), user=Depends(auth.current_user)):
    force = bool(payload.get("force", True)) if isinstance(payload, dict) else True

    def _run():
        c = db.connect()
        try:
            bio_marketplace.seed_community_starters(c)
            res = bio_marketplace.sync_github_stars(c, force=force)
            c.commit()
            return res
        finally:
            c.close()

    return await asyncio.to_thread(_run)


@app.post("/api/marketplace/discover-github")
async def marketplace_discover_github(payload: dict = Body(default={}), user=Depends(auth.current_user)):
    query = str(payload.get("query", "")).strip() if isinstance(payload, dict) else ""
    limit = int(payload.get("limit", 8)) if isinstance(payload, dict) else 8

    def _run():
        c = db.connect()
        try:
            bio_marketplace.seed_community_starters(c)
            res = bio_marketplace.discover_github_bio_repos(c, query=query, limit=limit)
            c.commit()
            return res
        finally:
            c.close()

    try:
        return await asyncio.to_thread(_run)
    except Exception as exc:
        raise HTTPException(502, f"GitHub 实时发现失败：{exc}") from exc


@app.post("/api/marketplace/import")
def marketplace_import(payload: dict = Body(...), user=Depends(auth.current_user),
                       conn=Depends(get_marketplace_conn)):
    manifest = payload.get("manifest")
    if isinstance(manifest, list):
        manifest = [_marketplace_payload(entry) if isinstance(entry, dict) else entry for entry in manifest]
    elif isinstance(manifest, dict):
        manifest = _marketplace_payload(manifest)
    items = _marketplace_call(bio_marketplace.import_manifest_json, conn, user, manifest)
    if isinstance(items, dict):
        items = [items]
    return {"ok": True, "items": [_marketplace_item_response(item) for item in items]}


@app.get("/api/marketplace/previews/{filename}")
def marketplace_preview(filename: str, user=Depends(auth.current_user), conn=Depends(get_marketplace_conn)):
    if not re.fullmatch(r"[A-Za-z0-9._-]+", filename):
        raise HTTPException(400, "Invalid marketplace preview filename")
    root = (config.DATA_DIR / "marketplace_previews").resolve()
    target = (root / filename).resolve()
    if target.parent != root or target.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
        raise HTTPException(400, "Invalid marketplace preview path")
    visible = conn.execute(
        "SELECT 1 FROM marketplace_items WHERE preview_image=? AND (visibility='public' OR user_id=?) LIMIT 1",
        ("marketplace_previews/" + filename, user["id"])).fetchone()
    if not visible or not target.is_file():
        raise HTTPException(404, "Marketplace preview not found")
    return FileResponse(target, headers={"X-Content-Type-Options": "nosniff"})


from .literature_tools import router as literature_tools_router
app.include_router(literature_tools_router)

agent_bridge.install_routes(app)

if config.WEB_DIST.exists():
    app.mount("/", StaticFiles(directory=str(config.WEB_DIST), html=True), name="web")
