import { useEffect, useState } from "react";
import { post } from "../api";
import type { Session, Skill, ToastItem } from "../types";

type DistillResponse = {
  ok: boolean;
  used_mode: "fast" | "ai";
  fallback_reason?: string;
  draft: {
    name: string;
    category: string;
    tags: string[];
    description: string;
    body: string;
  };
  stats: { messages: number; code_blocks: number; tasks: number; files: number };
};

const DEFAULT_CATEGORIES = [
  "转录组与表达",
  "单细胞与空间",
  "基因组与变异",
  "蛋白结构",
  "药物发现",
  "表观与多组学",
  "文献写作",
  "通用科研工具",
];

type Props = {
  open: boolean;
  sessions: Session[];
  defaultSessionId: string;
  categories?: string[];
  onClose: () => void;
  onSaved: (skill: Skill, mount: boolean) => Promise<void> | void;
  notify: (text: string, type?: ToastItem["type"]) => void;
};

export default function DistillSkillModal({
  open,
  sessions,
  defaultSessionId,
  categories,
  onClose,
  onSaved,
  notify,
}: Props) {
  const [sid, setSid] = useState(defaultSessionId || sessions[0]?.id || "");
  const [focus, setFocus] = useState("");
  const [busyMode, setBusyMode] = useState<"" | "fast" | "ai">("");
  const [saving, setSaving] = useState(false);
  const [usedMode, setUsedMode] = useState<"" | "fast" | "ai">("");
  const [stats, setStats] = useState<DistillResponse["stats"] | null>(null);
  const [draft, setDraft] = useState({
    name: "",
    category: "通用科研工具",
    tags: "",
    description: "",
    body: "",
  });

  const catList = Array.from(new Set([...(categories || []), ...DEFAULT_CATEGORIES]));

  useEffect(() => {
    if (!open) return;
    const target = defaultSessionId || sessions[0]?.id || "";
    setSid(target);
    if (target) {
      void runDistill("fast", target);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, defaultSessionId]);

  if (!open) return null;

  async function runDistill(mode: "fast" | "ai", overrideSid?: string) {
    const targetSid = overrideSid || sid;
    if (!targetSid) {
      notify("请先选择一个会话", "warn");
      return;
    }
    setBusyMode(mode);
    try {
      const r = await post<DistillResponse>(`/api/sessions/${encodeURIComponent(targetSid)}/distill-skill`, {
        mode,
        focus,
        include_notebook: true,
        include_tasks: true,
      });
      setUsedMode(r.used_mode);
      setStats(r.stats);
      setDraft({
        name: r.draft.name || "",
        category: r.draft.category || "通用科研工具",
        tags: (r.draft.tags || []).join(", "),
        description: r.draft.description || "",
        body: r.draft.body || "",
      });
      if (r.fallback_reason) {
        notify(r.fallback_reason, "warn");
      } else if (mode === "ai") {
        notify("AI 智能蒸馏完成，可直接微调并保存", "ok");
      }
    } catch (e: any) {
      notify("蒸馏失败：" + (e?.message || String(e)), "bad");
    } finally {
      setBusyMode("");
    }
  }

  async function save(mount: boolean) {
    if (!draft.name.trim() || !draft.body.trim()) {
      notify("技能名和正文不能为空", "warn");
      return;
    }
    setSaving(true);
    try {
      const r = await post<{ skill: Skill }>("/api/skills", {
        name: draft.name.trim(),
        category: draft.category || "通用科研工具",
        tags: draft.tags,
        description: draft.description.trim(),
        body: draft.body.trim(),
      });
      await onSaved(r.skill, mount);
      notify(mount ? `已保存并挂载：${r.skill.name}` : `已保存到我的技能：${r.skill.name}`, "ok");
      onClose();
    } catch (e: any) {
      notify("保存失败：" + (e?.message || String(e)), "bad");
    } finally {
      setSaving(false);
    }
  }

  function exportSkillMd() {
    if (!draft.body.trim()) return;
    const slug = (draft.name || "custom-skill").replace(/[^A-Za-z0-9_\-\u4e00-\u9fff]+/g, "-").replace(/^-|-$/g, "");
    const front = [
      "---",
      `name: ${draft.name}`,
      `category: ${draft.category}`,
      `description: ${draft.description}`,
      `tags: [${draft.tags}]`,
      "---",
      "",
      draft.body,
    ].join("\n");
    const blob = new Blob([front], { type: "text/markdown;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `${slug || "SKILL"}.md`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    notify("已导出 SKILL.md", "ok");
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" style={{ width: "min(820px, 96vw)" }} onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true" aria-label="蒸馏流程为 Skill">
        <div className="section-heading" style={{ marginBottom: 10 }}>
          <h3 style={{ margin: 0 }}>✨ 蒸馏分析流程为 Skill</h3>
          <button type="button" className="btn sm" onClick={onClose}>关闭</button>
        </div>

        <div className="form-row" style={{ marginBottom: 8 }}>
          <label>
            来源会话
            <select
              value={sid}
              onChange={(e) => {
                setSid(e.target.value);
                void runDistill("fast", e.target.value);
              }}
            >
              {sessions.map((s) => (
                <option key={s.id} value={s.id}>{s.title} ({s.model})</option>
              ))}
            </select>
          </label>
          <label>
            侧重点（可选）
            <input value={focus} onChange={(e) => setFocus(e.target.value)} placeholder="如：保留差异阈值、画图代码与报错避坑" />
          </label>
        </div>

        <div className="row wrap" style={{ marginBottom: 12 }}>
          <button type="button" className="btn sm" disabled={!!busyMode || !sid} onClick={() => runDistill("fast")}>
            {busyMode === "fast" ? "提炼中…" : "⚡ 极速提炼"}
          </button>
          <button type="button" className="btn sm primary" disabled={!!busyMode || !sid} onClick={() => runDistill("ai")}>
            {busyMode === "ai" ? "AI 蒸馏中…" : "🤖 AI 智能蒸馏（调用当前 Agent）"}
          </button>
          {stats && (
            <span className="chip">
              已采集：对话 {stats.messages} · 代码 {stats.code_blocks} · 任务 {stats.tasks} · 文件 {stats.files}
            </span>
          )}
          {usedMode && <span className="chip ok">{usedMode === "ai" ? "AI 精炼" : "规则提炼"}</span>}
        </div>

        <div className="form-grid" style={{ marginBottom: 8 }}>
          <label>
            技能名
            <input value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} placeholder="如：Bulk RNA-seq 差异火山图 SOP" />
          </label>
          <label>
            分类
            <select value={draft.category} onChange={(e) => setDraft({ ...draft, category: e.target.value })}>
              {catList.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
          </label>
          <label>
            标签（逗号分隔）
            <input value={draft.tags} onChange={(e) => setDraft({ ...draft, tags: e.target.value })} placeholder="RNA-seq, DESeq2, Volcano" />
          </label>
          <label>
            简介
            <input value={draft.description} onChange={(e) => setDraft({ ...draft, description: e.target.value })} placeholder="一句话说明适用场景" />
          </label>
        </div>

        <label>
          SKILL.md 正文（可自由编辑）
          <textarea
            rows={12}
            style={{ fontFamily: "var(--mono)", fontSize: 12.5 }}
            value={draft.body}
            onChange={(e) => setDraft({ ...draft, body: e.target.value })}
          />
        </label>

        <div className="row wrap" style={{ justifyContent: "space-between", marginTop: 10 }}>
          <button type="button" className="btn sm" onClick={exportSkillMd} disabled={!draft.body.trim()}>
            ⬇ 导出 SKILL.md
          </button>
          <div className="row wrap">
            <button type="button" className="btn" onClick={onClose}>取消</button>
            <button type="button" className="btn" disabled={saving || !!busyMode} onClick={() => save(false)}>
              💾 保存到我的技能
            </button>
            <button type="button" className="btn primary" disabled={saving || !!busyMode} onClick={() => save(true)}>
              {saving ? "保存中…" : "💾 保存并挂载到当前会话"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
