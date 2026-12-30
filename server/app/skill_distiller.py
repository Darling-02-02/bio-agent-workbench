"""Distill a user's analysis session (chat + executed scripts + notebook + workspace files)
into a structured, reusable bioinformatics Skill (SKILL.md).

Supports two modes:
- "fast": deterministic, instant local extraction from session messages, tasks, notebook, and files.
- "ai": asks the session's active Agent CLI / custom API to synthesize a clean SOP Skill,
        falling back gracefully to "fast" if the model times out or returns unparseable output.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path
from typing import Any

from . import agents, llm

FENCE_RE = re.compile(r"```([A-Za-z0-9_+-]*)\n([\s\S]*?)```", re.MULTILINE)

CATEGORY_RULES: list[tuple[str, str]] = [
    ("单细胞与空间", r"scRNA|single[- ]cell|scanpy|seurat|umap|spatial|visium|stereo-seq|pseudotime|cellchat|拟时序|单细胞|空间转录组"),
    ("转录组与表达", r"rna-?seq|deseq2|edger|limma|volcano|heatmap|deg\b|fpkm|tpm|差异表达|火山图|热图|富集|kegg|\bgo\b|gsea"),
    ("基因组与变异", r"gwas|vcf|gatk|snp|indel|gff3|fasta|motif|promoter|tbtools|wgs|wes|manhattan|基因组|启动子|顺式元件"),
    ("蛋白结构", r"alphafold|plddt|pae\b|uniprot|pdb\b|protein|esmfold|docking|蛋白结构"),
    ("药物发现", r"drug|compound|docking|smiles|rdkit|ic50|virtual cell|perturbation|药物|虚拟细胞|扰动"),
    ("表观与多组学", r"atac-?seq|chip-?seq|cut&tag|methylation|multi-?omics|bigwig|表观|多组学"),
    ("文献写作", r"pubmed|citation|manuscript|rebuttal|abstract|文献|润色|扫雷|综述"),
]

TAG_CANDIDATES = [
    "RNA-seq", "scRNA-seq", "Spatial", "DESeq2", "edgeR", "Scanpy", "Seurat",
    "CellChat", "Monocle3", "GWAS", "ATAC-seq", "ChIP-seq", "AlphaFold",
    "TBtools", "KEGG", "GO", "GSEA", "Volcano", "Heatmap", "UMAP", "PCA",
    "Survival", "Python", "R", "matplotlib", "ggplot2", "scipy", "pandas",
]

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".envs"}


def collect_session_materials(
    conn,
    session_id: str,
    ws: Path,
    *,
    include_notebook: bool = True,
    include_tasks: bool = True,
) -> dict[str, Any]:
    """Gather messages, code blocks, executed tasks, notebook cells, and workspace files."""
    msg_rows = conn.execute(
        "SELECT id, role, content, model, created_at FROM messages WHERE session_id=? ORDER BY id ASC",
        (session_id,),
    ).fetchall()
    messages = [
        {"role": r["role"], "content": str(r["content"] or "").strip(), "model": r["model"] or ""}
        for r in msg_rows
        if str(r["content"] or "").strip()
    ]

    code_blocks: list[dict[str, str]] = []
    seen_code: set[str] = set()
    for m in messages:
        for lang, body in FENCE_RE.findall(m["content"]):
            cleaned = body.strip()
            if len(cleaned) < 20:
                continue
            sig = re.sub(r"\s+", " ", cleaned)[:180]
            if sig in seen_code:
                continue
            seen_code.add(sig)
            code_blocks.append({
                "source": f"chat:{m['role']}",
                "language": (lang or "python").lower(),
                "code": cleaned[:4000],
            })

    notebook_md: list[str] = []
    if include_notebook and ws.is_dir():
        nb_file = ws / "notebook.json"
        if nb_file.is_file():
            try:
                cells = json.loads(nb_file.read_text(encoding="utf-8"))
                if isinstance(cells, list):
                    for idx, c in enumerate(cells):
                        if not isinstance(c, dict):
                            continue
                        src = str(c.get("source") or "").strip()
                        if not src:
                            continue
                        if c.get("type") == "markdown":
                            notebook_md.append(src[:1200])
                        elif c.get("type") == "code" and len(src) >= 20:
                            sig = re.sub(r"\s+", " ", src)[:180]
                            if sig not in seen_code:
                                seen_code.add(sig)
                                code_blocks.append({
                                    "source": f"notebook:cell-{idx + 1}",
                                    "language": str(c.get("language") or "python").lower(),
                                    "code": src[:4000],
                                })
            except Exception:
                pass

    tasks: list[dict[str, str]] = []
    if include_tasks:
        trows = conn.execute(
            "SELECT name, status, kind, env, duration, log FROM tasks WHERE session_id=? ORDER BY id DESC LIMIT 12",
            (session_id,),
        ).fetchall()
        for t in trows:
            tasks.append({
                "name": str(t["name"] or ""),
                "status": str(t["status"] or ""),
                "kind": str(t["kind"] or ""),
                "env": str(t["env"] or ""),
                "duration": str(t["duration"] or ""),
                "log_excerpt": str(t["log"] or "")[:800],
            })

    files: list[str] = []
    if ws.is_dir():
        base_depth = len(ws.parts)
        for root_str, dirs, names in os.walk(ws):
            rp = Path(root_str)
            depth = len(rp.parts) - base_depth
            if depth >= 2:
                dirs[:] = []
            else:
                dirs[:] = [d for d in sorted(dirs) if d not in SKIP_DIRS]
            for nm in sorted(names):
                if nm == "notebook.json":
                    continue
                rel = str((rp / nm).relative_to(ws)).replace("\\", "/")
                files.append(rel)
                if len(files) >= 40:
                    break
            if len(files) >= 40:
                break

    return {
        "messages": messages,
        "code_blocks": code_blocks[:8],
        "notebook_md": notebook_md[:6],
        "tasks": tasks,
        "files": files,
    }


def _infer_category_and_tags(text: str) -> tuple[str, list[str]]:
    category = "通用科研工具"
    for cat, pat in CATEGORY_RULES:
        if re.search(pat, text, re.IGNORECASE):
            category = cat
            break
    tags: list[str] = []
    low = text.lower()
    for t in TAG_CANDIDATES:
        if re.search(rf"(?<![a-z0-9]){re.escape(t.lower())}(?![a-z0-9])", low):
            tags.append(t)
        if len(tags) >= 6:
            break
    if not tags:
        tags = ["生信流程", "工作流蒸馏"]
    return category, tags


def _strip_code_fences(text: str) -> str:
    return FENCE_RE.sub("", text).strip()


def heuristic_distill(
    session_title: str,
    materials: dict[str, Any],
    *,
    focus: str = "",
) -> dict[str, Any]:
    """Build a crisp, immediately editable SKILL.md draft from session materials."""
    messages = materials.get("messages") or []
    code_blocks = materials.get("code_blocks") or []
    notebook_md = materials.get("notebook_md") or []
    tasks = materials.get("tasks") or []
    files = materials.get("files") or []

    all_text = "\n".join(
        [session_title, focus]
        + [m["content"] for m in messages[-12:]]
        + [cb["code"] for cb in code_blocks[:4]]
        + notebook_md
    )
    category, tags = _infer_category_and_tags(all_text)

    user_msgs = [m["content"] for m in messages if m["role"] == "user"]
    asst_msgs = [_strip_code_fences(m["content"]) for m in messages if m["role"] == "assistant"]
    asst_msgs = [a for a in asst_msgs if a]

    clean_title = (session_title or "").strip()
    if not clean_title or clean_title in ("新对话", "未命名会话"):
        first_q = (user_msgs[0].splitlines()[0] if user_msgs else "生信分析流程").strip()
        first_q = re.sub(r"[#>*`\[\]()]+", "", first_q).strip()[:32]
        clean_title = first_q or "自定义生信分析流程"
    skill_name = f"{clean_title} · SOP" if not clean_title.endswith("SOP") else clean_title

    desc_src = focus.strip() or (user_msgs[0].splitlines()[0] if user_msgs else clean_title)
    description = re.sub(r"\s+", " ", desc_src).strip()[:140]

    body_lines: list[str] = [f"# {skill_name}", ""]

    body_lines.append("## 1. 适用场景与分析目标")
    if focus.strip():
        body_lines.append(f"- 蒸馏侧重点：{focus.strip()}")
    if user_msgs:
        for q in user_msgs[:4]:
            snippet = re.sub(r"\s+", " ", _strip_code_fences(q))[:220]
            if snippet:
                body_lines.append(f"- 用户需求：{snippet}")
    else:
        body_lines.append(f"- 围绕「{clean_title}」的可复现生信分析与可视化标准流程。")
    body_lines.append("")

    if files:
        uploads = [f for f in files if f.startswith("uploads/")]
        results = [f for f in files if f.startswith("results/") or f.endswith((".png", ".svg", ".pdf", ".csv", ".tsv"))]
        body_lines.append("## 2. 输入数据与产物约定")
        if uploads:
            body_lines.append("- 输入文件示例：" + "、".join(f"`{u}`" for u in uploads[:8]))
        if results:
            body_lines.append("- 预期输出产物：" + "、".join(f"`{r}`" for r in results[:10]))
        if not uploads and not results:
            body_lines.append("- 工作区文件：" + "、".join(f"`{f}`" for f in files[:10]))
        body_lines.append("")

    body_lines.append("## 3. 核心分析步骤与参数规范")
    if asst_msgs:
        # Extract key bullet/heading lines from assistant replies
        step_lines: list[str] = []
        for a in asst_msgs[-4:]:
            for ln in a.splitlines():
                s = ln.strip()
                if not s or len(s) < 6:
                    continue
                if s.startswith(("#", "-", "*", "1.", "2.", "3.", "4.", "5.")):
                    step_lines.append(s[:220])
                elif len(step_lines) < 6:
                    step_lines.append(f"- {s[:220]}")
                if len(step_lines) >= 14:
                    break
            if len(step_lines) >= 14:
                break
        body_lines.extend(step_lines or ["- 按会话验证的参数与质控顺序执行分析，并输出高分辨率 PNG + SVG 与统计表。"])
    elif notebook_md:
        for md in notebook_md[:3]:
            body_lines.append(md[:600])
    else:
        body_lines.append("- 读取并校验输入表结构、缺失值与分组信息。")
        body_lines.append("- 运行统计/生信核心分析，记录方法版本、关键阈值与多重检验校正方式。")
        body_lines.append("- 输出 300 dpi PNG + SVG 矢量图与可复现结果表至 `results/`。")
    body_lines.append("")

    if code_blocks:
        body_lines.append("## 4. 已验证参考代码模板")
        for idx, cb in enumerate(code_blocks[:3], 1):
            body_lines.append(f"### 脚本 {idx}（来源：{cb['source']}）")
            body_lines.append(f"```{cb['language']}")
            body_lines.append(cb["code"])
            body_lines.append("```")
            body_lines.append("")

    if tasks:
        ok_cnt = sum(1 for t in tasks if t["status"] == "成功")
        fail_tasks = [t for t in tasks if t["status"] == "失败"]
        body_lines.append("## 5. 执行记录与避坑提示")
        body_lines.append(f"- 本会话共执行 {len(tasks)} 次脚本/任务（成功 {ok_cnt} 次）。")
        for ft in fail_tasks[:2]:
            err_line = next((ln.strip() for ln in ft["log_excerpt"].splitlines() if "error" in ln.lower() or "traceback" in ln.lower()), "")
            if err_line:
                body_lines.append(f"- 历史报错避坑（{ft['name']}）：`{err_line[:180]}`")
        body_lines.append("- 复现时优先检查依赖包版本、路径相对当前工作区以及样本/基因名匹配。")

    return {
        "name": skill_name,
        "category": category,
        "tags": tags,
        "description": description,
        "body": "\n".join(body_lines).strip(),
    }


def _parse_ai_json(raw: str) -> dict[str, Any] | None:
    text = (raw or "").strip()
    if not text:
        return None
    m = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text, re.IGNORECASE)
    cand = m.group(1) if m else text
    if not cand.startswith("{"):
        start = cand.find("{")
        end = cand.rfind("}")
        if start != -1 and end > start:
            cand = cand[start : end + 1]
    try:
        obj = json.loads(cand)
        if isinstance(obj, dict) and obj.get("name") and obj.get("body"):
            tags = obj.get("tags") or []
            if isinstance(tags, str):
                tags = [x.strip() for x in re.split(r"[,，\s]+", tags) if x.strip()]
            return {
                "name": str(obj["name"]).strip()[:80],
                "category": str(obj.get("category") or "通用科研工具").strip()[:40],
                "tags": [str(x).strip() for x in tags if str(x).strip()][:8],
                "description": str(obj.get("description") or "").strip()[:200],
                "body": str(obj["body"]).strip(),
            }
    except Exception:
        return None
    return None


async def distill_session_skill(
    conn,
    session_row,
    user_id: int,
    ws: Path,
    *,
    mode: str = "fast",
    model: str = "",
    include_notebook: bool = True,
    include_tasks: bool = True,
    focus: str = "",
) -> dict[str, Any]:
    session_id = session_row["id"]
    session_title = str(session_row["title"] or "新对话")
    materials = collect_session_materials(
        conn,
        session_id,
        ws,
        include_notebook=include_notebook,
        include_tasks=include_tasks,
    )
    stats = {
        "messages": len(materials["messages"]),
        "code_blocks": len(materials["code_blocks"]),
        "tasks": len(materials["tasks"]),
        "files": len(materials["files"]),
    }

    fallback_draft = heuristic_distill(session_title, materials, focus=focus)
    if mode != "ai":
        return {"ok": True, "used_mode": "fast", "fallback_reason": "", "draft": fallback_draft, "stats": stats}

    # Build compact material digest for AI distillation
    digest_parts = [f"会话标题：{session_title}"]
    if focus.strip():
        digest_parts.append(f"用户指定的蒸馏侧重点：{focus.strip()}")
    if materials["files"]:
        digest_parts.append("工作区文件：" + ", ".join(materials["files"][:25]))
    if materials["messages"]:
        convo = "\n\n".join(
            f"[{m['role']}]\n{m['content'][:1600]}" for m in materials["messages"][-12:]
        )[:11000]
        digest_parts.append("## 对话记录\n" + convo)
    if materials["code_blocks"]:
        cbs = "\n\n".join(
            f"### {cb['source']} ({cb['language']})\n```{cb['language']}\n{cb['code'][:1800]}\n```"
            for cb in materials["code_blocks"][:4]
        )[:6000]
        digest_parts.append("## 关键代码\n" + cbs)
    if materials["tasks"]:
        ts = "\n".join(
            f"- {t['name']} | {t['status']} | {t['duration']} | {t['log_excerpt'][:220].replace(chr(10), ' ')}"
            for t in materials["tasks"][:6]
        )
        digest_parts.append("## 运行记录\n" + ts)

    sys_prompt = (
        "你是生信工作流知识工程专家。请把下面一次真实分析会话（用户需求、Agent 解答、脚本与报错修复）"
        "蒸馏成一份可直接复用的标准生信 Skill（SOP）。\n"
        "必须只输出一个合法 JSON 对象（不要输出多余解释），字段严格如下：\n"
        '{"name":"简洁中文或英文技能名","category":"转录组与表达|单细胞与空间|基因组与变异|蛋白结构|药物发现|表观与多组学|文献写作|通用科研工具",'
        '"tags":["标签1","标签2"],"description":"一句话描述适用场景与价值",'
        '"body":"完整 Markdown 正文，包含：## 适用场景与输入数据、## 标准分析步骤与关键参数、## 已验证代码模板、## 避坑清单与质控标准"}\n'
        "要求：提炼可迁移的通用方法与参数，去除一次性的闲聊寒暄；保留真实有效代码和报错避坑经验。"
    )
    user_prompt = "\n\n".join(digest_parts)
    chosen_model = (model or session_row["model"] or "dsh").strip()

    try:
        chunks: list[str] = []
        if chosen_model.startswith("api:"):
            raise ValueError(llm.LOCAL_AGENT_ONLY_MESSAGE)
        agent_id = chosen_model if chosen_model in agents.agent_ids() else "dsh"
        ev_stream = agents.stream_agent(agent_id, sys_prompt + "\n\n" + user_prompt, ws)

        async def _collect():
            async for ev in ev_stream:
                if ev["type"] == "content":
                    chunks.append(ev["data"])
                elif ev["type"] == "error":
                    raise RuntimeError(str(ev["data"]))

        await asyncio.wait_for(_collect(), timeout=90)
        raw_out = "".join(chunks).strip()
        parsed = _parse_ai_json(raw_out)
        if parsed:
            return {"ok": True, "used_mode": "ai", "fallback_reason": "", "draft": parsed, "stats": stats}
        if len(raw_out) >= 80:
            # Agent returned clean Markdown instead of JSON -> wrap nicely
            merged = dict(fallback_draft)
            merged["body"] = raw_out
            return {"ok": True, "used_mode": "ai", "fallback_reason": "", "draft": merged, "stats": stats}
        return {
            "ok": True,
            "used_mode": "fast",
            "fallback_reason": "AI 输出为空，已自动回退为极速规则蒸馏",
            "draft": fallback_draft,
            "stats": stats,
        }
    except Exception as exc:
        return {
            "ok": True,
            "used_mode": "fast",
            "fallback_reason": f"AI 蒸馏未完成（{exc}），已自动回退为极速规则蒸馏",
            "draft": fallback_draft,
            "stats": stats,
        }
