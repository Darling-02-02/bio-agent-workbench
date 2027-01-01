import { useEffect, useMemo, useRef, useState } from "react";
import { api, del, post, put } from "../api";
import type { Session, Skill, SkillsBundle, ToastItem } from "../types";
import { getSkillZh } from "../utils/skillZh";
import DistillSkillModal from "./DistillSkillModal";

type Props = {
  data: SkillsBundle;
  session: Session | null;
  sessions: Session[];
  onRefresh: () => Promise<void>;
  onToggleSkill: (skillId: string) => void;
  notify: (text: string, type?: ToastItem["type"]) => void;
};

export default function SkillsView({ data, session, sessions, onRefresh, onToggleSkill, notify }: Props) {
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("");
  const [onlyMine, setOnlyMine] = useState(false);
  const [activeId, setActiveId] = useState<string>(data.skills[0]?.id || "");
  const [detail, setDetail] = useState<Skill | null>(null);
  const [showCreate, setShowCreate] = useState(false);
  const [distillOpen, setDistillOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  const [editForm, setEditForm] = useState({ name: "", category: "通用科研工具", description: "", tags: "", body: "" });
  const [limit, setLimit] = useState(120);
  const [form, setForm] = useState({ name: "", category: "通用科研工具", author: "", description: "", tags: "", body: "" });
  const fileRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    setLimit(120);
  }, [query, category, onlyMine]);

  useEffect(() => {
    setEditing(false);
  }, [activeId]);

  useEffect(() => {
    if (!activeId && data.skills[0]) setActiveId(data.skills[0].id);
  }, [data.skills, activeId]);

  useEffect(() => {
    if (!activeId) {
      setDetail(null);
      return;
    }
    let cancelled = false;
    (async () => {
      try {
        const r = await api<{ skill: Skill }>(`/api/skills/${activeId}`);
        if (!cancelled) setDetail(r.skill);
      } catch (e: any) {
        if (!cancelled) notify("加载技能详情失败：" + (e?.message || String(e)), "bad");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [activeId, notify]);

  const myCount = useMemo(() => data.skills.filter((s) => !s.builtin).length, [data.skills]);

  // 为每条技能预计算一句中文说明，列表展示、详情展示与搜索共用，避免重复计算。
  const zhById = useMemo(() => {
    const map = new Map<string, string>();
    for (const s of data.skills) map.set(s.id, getSkillZh(s));
    return map;
  }, [data.skills]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return data.skills.filter((s) => {
      if (onlyMine && s.builtin) return false;
      if (category && s.category !== category) return false;
      if (!q) return true;
      const zh = zhById.get(s.id) || "";
      return (s.name + " " + zh + " " + s.description + " " + s.tags.join(" ") + " " + s.category).toLowerCase().includes(q);
    });
  }, [data.skills, zhById, query, category, onlyMine]);

  function startEdit() {
    if (!detail || detail.builtin) return;
    setEditForm({
      name: detail.name,
      category: detail.category || "通用科研工具",
      description: detail.description || "",
      tags: (detail.tags || []).join(", "),
      body: detail.body || "",
    });
    setEditing(true);
  }

  async function saveEdit() {
    if (!detail) return;
    if (!editForm.name.trim() || !editForm.body.trim()) {
      notify("技能名和正文不能为空", "warn");
      return;
    }
    try {
      const r = await put<{ skill: Skill }>(`/api/skills/${detail.id}`, editForm);
      setDetail(r.skill);
      setEditing(false);
      notify("技能已更新", "ok");
      await onRefresh();
    } catch (e: any) {
      notify("更新失败：" + (e?.message || String(e)), "bad");
    }
  }

  function exportSkill(s: Skill) {
    const slug = (s.name || "skill").replace(/[^A-Za-z0-9_\-\u4e00-\u9fff]+/g, "-").replace(/^-|-$/g, "");
    const md = `---\nname: ${s.name}\ncategory: ${s.category}\ndescription: ${s.description}\ntags: [${s.tags.join(", ")}]\n---\n\n${s.body || ""}`;
    const blob = new Blob([md], { type: "text/markdown;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `${slug || "SKILL"}.md`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    notify("已导出 " + (slug || "SKILL") + ".md", "ok");
  }

  async function createSkill() {
    if (!form.name.trim() || !form.body.trim()) {
      notify("技能名和正文不能为空", "warn");
      return;
    }
    try {
      const r = await post<{ skill: Skill }>("/api/skills", form);
      notify("技能已创建：" + r.skill.name, "ok");
      setShowCreate(false);
      setForm({ name: "", category: "通用科研工具", author: "", description: "", tags: "", body: "" });
      await onRefresh();
      setActiveId(r.skill.id);
    } catch (e: any) {
      notify("创建失败：" + (e?.message || String(e)), "bad");
    }
  }

  async function uploadSkill(file: File) {
    try {
      const fd = new FormData();
      fd.append("file", file);
      const r = await post<{ created: Skill[] }>("/api/skills/upload", fd);
      notify("已导入 " + r.created.length + " 个技能", "ok");
      await onRefresh();
      if (r.created[0]) setActiveId(r.created[0].id);
    } catch (e: any) {
      notify("导入失败：" + (e?.message || String(e)), "bad");
    }
  }

  async function forkSkill(id: string) {
    try {
      const r = await post<{ skill: Skill }>(`/api/skills/${id}/fork`);
      notify("已另存为我的：" + r.skill.name, "ok");
      await onRefresh();
      setActiveId(r.skill.id);
    } catch (e: any) {
      notify("另存失败：" + (e?.message || String(e)), "bad");
    }
  }

  async function deleteSkill(id: string) {
    try {
      await del(`/api/skills/${id}`);
      notify("技能已删除");
      await onRefresh();
      if (activeId === id) setActiveId("");
    } catch (e: any) {
      notify("删除失败：" + (e?.message || String(e)), "bad");
    }
  }

  const selected = new Set(session?.selected_skills || []);

  return (
    <div className="page skills-page">
      <div className="page-head">
        <div>
          <h2>技能库</h2>
          <p className="muted">
            共 {data.total} 条 · 当前筛选 {filtered.length} 条 · 已挂载 {selected.size} 条
            {!session && <span className="warn-text"> · 请先选择会话</span>}
          </p>
        </div>
        <div className="head-actions">
          <button type="button" className="btn primary" onClick={() => setDistillOpen(true)} disabled={sessions.length === 0}>
            ✨ 从对话蒸馏
          </button>
          <button type="button" className="btn" onClick={() => fileRef.current?.click()}>上传技能包</button>
          <input
            ref={fileRef}
            type="file"
            accept=".md,.txt,.zip"
            style={{ display: "none" }}
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) uploadSkill(f);
              e.target.value = "";
            }}
          />
          <button type="button" className="btn" onClick={() => setShowCreate((v) => !v)}>{showCreate ? "收起表单" : "＋ 新建技能"}</button>
        </div>
      </div>

      {showCreate && (
        <div className="card create-card">
          <div className="form-grid">
            <label>技能名<input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="如：my-rnaseq-flow" /></label>
            <label>分类
              <select value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value })}>
                {(data.categories.length ? data.categories.map((c) => c.name) : ["通用科研工具"]).map((c) => <option key={c} value={c}>{c}</option>)}
              </select>
            </label>
            <label>作者<input value={form.author} onChange={(e) => setForm({ ...form, author: e.target.value })} placeholder="留空使用当前账号" /></label>
            <label>标签<input value={form.tags} onChange={(e) => setForm({ ...form, tags: e.target.value })} placeholder="逗号分隔：RNA-seq, DESeq2" /></label>
          </div>
          <label>简介<input value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} placeholder="一句话说明技能用途" /></label>
          <label>技能正文（SKILL.md）
            <textarea rows={7} value={form.body} onChange={(e) => setForm({ ...form, body: e.target.value })} placeholder="# 技能名&#10;&#10;步骤、输入、输出、约束…" />
          </label>
          <div className="row">
            <button className="btn primary" onClick={createSkill}>保存技能</button>
            <button className="btn" onClick={() => setShowCreate(false)}>取消</button>
          </div>
        </div>
      )}

      <div className="skills-layout">
        <div className="card skills-list-card">
          <div className="filter-row">
            <input className="search" placeholder="搜索技能名 / 简介 / 标签…" value={query} onChange={(e) => setQuery(e.target.value)} />
            <select value={category} onChange={(e) => setCategory(e.target.value)}>
              <option value="">全部分类</option>
              {data.categories.map((c) => <option key={c.name} value={c.name}>{c.name} · {c.count}</option>)}
            </select>
          </div>
          <div className="cat-chips">
            <button type="button" className={"chip-btn" + (!category && !onlyMine ? " on" : "")} onClick={() => { setCategory(""); setOnlyMine(false); }}>全部</button>
            <button type="button" className={"chip-btn" + (onlyMine ? " on" : "")} onClick={() => setOnlyMine((v) => !v)}>⭐ 我的技能 · {myCount}</button>
            {data.categories.map((c) => (
              <button type="button" key={c.name} className={"chip-btn" + (category === c.name ? " on" : "")} onClick={() => setCategory(c.name)}>
                {c.name} · {c.count}
              </button>
            ))}
          </div>
          <div className="skill-list">
            {filtered.slice(0, limit).map((s) => (
              <div key={s.id} className={"skill-row" + (s.id === activeId ? " active" : "")} onClick={() => setActiveId(s.id)}>
                <input
                  type="checkbox"
                  checked={selected.has(s.id)}
                  onClick={(e) => e.stopPropagation()}
                  onChange={() => onToggleSkill(s.id)}
                  title="挂载到当前会话"
                />
                <div className="skill-main">
                  <div className="skill-name">
                    {s.name}
                    <span className={"chip" + (s.builtin ? "" : " ok")}>{s.builtin ? "内置" : "我的"}</span>
                    <span className="chip">{s.category}</span>

                  </div>
                  <div className="skill-zh" title="中文说明">{zhById.get(s.id) || getSkillZh(s)}</div>
                  <div className="skill-desc" title={s.description}>{s.description}</div>
                  <div className="skill-tags">
                    {s.tags.map((t) => <span key={t} className="tag">{t}</span>)}
                  </div>
                </div>
                <button className="link-btn" onClick={(e) => { e.stopPropagation(); setActiveId(s.id); }}>查看</button>
              </div>
            ))}
            {filtered.length === 0 && <div className="empty">没有匹配的技能。</div>}
            {filtered.length > limit && (
              <button className="btn" style={{ margin: "8px auto", display: "block" }} onClick={() => setLimit((v) => v + 240)}>
                加载更多（已显示 {Math.min(limit, filtered.length)} / {filtered.length}）
              </button>
            )}
          </div>
        </div>

        <div className="card skill-detail-card">
          {!detail && <div className="empty">选择左侧一条技能查看正文。</div>}
          {detail && (
            <>
              <div className="detail-head">
                <div>
                  <h3>{detail.name}</h3>
                  <div className="row wrap">
                    <span className="chip">{detail.author}</span>
                    <span className="chip">{detail.category}</span>

                  </div>
                </div>
                <div className="row wrap">
                  <button type="button" className="btn primary sm" onClick={() => onToggleSkill(detail.id)}>
                    {selected.has(detail.id) ? "已挂载 ✓" : "挂载到当前会话"}
                  </button>
                  {!detail.builtin && !editing && <button type="button" className="btn sm" onClick={startEdit}>编辑</button>}
                  <button type="button" className="btn sm" onClick={() => exportSkill(detail)}>⬇ 导出 .md</button>
                  <button type="button" className="btn sm" onClick={() => forkSkill(detail.id)}>另存为我的</button>
                  {!detail.builtin && <button type="button" className="btn danger sm" onClick={() => deleteSkill(detail.id)}>删除</button>}
                </div>
              </div>
              {editing ? (
                <div style={{ marginTop: 10 }}>
                  <div className="form-grid">
                    <label>技能名<input value={editForm.name} onChange={(e) => setEditForm({ ...editForm, name: e.target.value })} /></label>
                    <label>分类
                      <select value={editForm.category} onChange={(e) => setEditForm({ ...editForm, category: e.target.value })}>
                        {(data.categories.length ? data.categories.map((c) => c.name) : ["通用科研工具"]).map((c) => <option key={c} value={c}>{c}</option>)}
                      </select>
                    </label>
                    <label>标签<input value={editForm.tags} onChange={(e) => setEditForm({ ...editForm, tags: e.target.value })} /></label>
                    <label>简介<input value={editForm.description} onChange={(e) => setEditForm({ ...editForm, description: e.target.value })} /></label>
                  </div>
                  <label>正文（SKILL.md）
                    <textarea rows={12} style={{ fontFamily: "var(--mono)", fontSize: 12.5 }} value={editForm.body} onChange={(e) => setEditForm({ ...editForm, body: e.target.value })} />
                  </label>
                  <div className="row wrap">
                    <button type="button" className="btn primary sm" onClick={saveEdit}>保存修改</button>
                    <button type="button" className="btn sm" onClick={() => setEditing(false)}>取消</button>
                  </div>
                </div>
              ) : (
                <>
                  <div className="skill-zh-detail">{zhById.get(detail.id) || getSkillZh(detail)}</div>
                  <p className="muted skill-desc-original">{detail.description}</p>
                  <div className="skill-body">
                    <pre>{detail.body || "（无正文）"}</pre>
                  </div>
                  <div className="small muted">标签：{detail.tags.length ? detail.tags.join(" · ") : "无"}</div>
                </>
              )}
            </>
          )}
        </div>
      </div>

      <DistillSkillModal
        open={distillOpen}
        sessions={sessions}
        defaultSessionId={session?.id || sessions[0]?.id || ""}
        categories={data.categories.map((c) => c.name)}
        onClose={() => setDistillOpen(false)}
        notify={notify}
        onSaved={async (skill, mount) => {
          await onRefresh();
          setOnlyMine(true);
          setActiveId(skill.id);
          if (mount && session) {
            onToggleSkill(skill.id);
          }
        }}
      />
    </div>
  );
}
