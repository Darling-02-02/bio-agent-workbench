import MarkdownView from "./MarkdownView";
import DistillSkillModal from "./DistillSkillModal";
import ExportReportModal from "./ExportReportModal";
import WorkspaceDrawer from "./WorkspaceDrawer";
import { buildRefPlotCodePrompt } from "./bioTemplates";
import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { api, post } from "../api";
import type { ComputeInfo, Message, ModelInfo, Session, Skill, ToastItem, User } from "../types";

type Props = {
  user: User | null;
  session: Session | null;
  sessions: Session[];
  models: ModelInfo[];
  computes: ComputeInfo[];
  skills: Skill[];
  onSelectSession: (id: string) => void;
  onNewSession: () => void;
  onDeleteSession: (id: string) => void;
  onUpdateSession: (id: string, body: Partial<Session>) => Promise<Session | null>;
  onToggleSkill: (skillId: string) => void;
  onRefreshSessions: () => Promise<Session[]>;
  onRefreshSkills?: () => Promise<void>;
  skillCategories?: string[];
  onRefreshUser: () => Promise<void>;
  notify: (text: string, type?: ToastItem["type"]) => void;
  onOpenWorkspace: () => void;
  onSendToCoder: (code: string, language: string) => void;
  onNavigate: (view: string) => void;
  pendingPrompt: string;
  pendingAttachments?: string[];
  onConsumePendingPrompt: () => void;
};

function fmtTime(s?: string) {
  if (!s) return "";
  try {
    return new Date(s).toLocaleString("zh-CN", { hour12: false, month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
  } catch {
    return s.slice(0, 16);
  }
}

type ChatMessage = Message & { attachments?: string[] };
const fileBasename = (path: string) => path.split(/[\\/]/).pop() || path;

export default function ChatView(props: Props) {
  const { session, sessions, models, computes, skills, notify } = props;
  const [attachments, setAttachments] = useState<string[]>([]);
  const [useRag, setUseRag] = useState(false);
  const [fileOpen, setFileOpen] = useState(false);
  const [files, setFiles] = useState<{path: string; name: string}[]>([]);
  const [recommendations, setRecommendations] = useState<(Skill & {matched_terms: string[]})[]>([]);
  const [report, setReport] = useState<{markdown: string; path: string | null} | null>(null);
  const [reportBusy, setReportBusy] = useState(false);
  const [recommendBusy, setRecommendBusy] = useState(false);
  const [distillOpen, setDistillOpen] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(() => (typeof window !== "undefined" ? window.innerWidth >= 1060 : true));
  const [drawerTick, setDrawerTick] = useState(0);
  const [editingSessionId, setEditingSessionId] = useState<string | null>(null);
  const [editingTitle, setEditingTitle] = useState("");
  const [sessionCtxMenu, setSessionCtxMenu] = useState<{ id: string; x: number; y: number } | null>(null);
  useEffect(() => {
    if (!sessionCtxMenu) return;
    const close = () => setSessionCtxMenu(null);
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setSessionCtxMenu(null); };
    window.addEventListener("click", close);
    window.addEventListener("contextmenu", close);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("click", close);
      window.removeEventListener("contextmenu", close);
      window.removeEventListener("keydown", onKey);
    };
  }, [sessionCtxMenu]);
  async function commitRename(sid: string) {
    const clean = editingTitle.trim().slice(0, 60);
    setEditingSessionId(null);
    if (!clean) return;
    const orig = sessions.find((x) => x.id === sid);
    if (orig && orig.title !== clean) {
      await props.onUpdateSession(sid, { title: clean });
    }
  }
  const uploadRef = useRef<HTMLInputElement>(null);
  const refImgUploadRef = useRef<HTMLInputElement>(null);
  const workspaceScope = `${session?.id}:${session?.effective_work_dir || session?.work_dir}`;
  const activeWorkspace = useRef(workspaceScope);
  activeWorkspace.current = workspaceScope;
  // The API returns message IDs but does not persist attachment display metadata.
  // Keep that metadata on this device, scoped to the account and conversation.
  const sentFiles = useRef<Record<string, Record<string, string[]>>>({});
  function attachmentHistory(sid: string) {
    const key = `chat-attachments:${props.user?.id ?? "local"}:${sid}`;
    if (!sentFiles.current[key]) {
      try {
        const stored = JSON.parse(localStorage.getItem(key) || "{}");
        sentFiles.current[key] = Object.fromEntries(Object.entries(stored || {}).filter(([, paths]) =>
          Array.isArray(paths) && paths.every(p => typeof p === "string")
        )) as Record<string, string[]>;
      } catch { sentFiles.current[key] = {}; }
    }
    return { key, files: sentFiles.current[key] };
  }
  function withAttachments(sid: string, items: Message[]): ChatMessage[] {
    const { files } = attachmentHistory(sid);
    return items.map(m => m.role === "user" ? { ...m, attachments: files[m.id] || [] } : m);
  }
  useEffect(() => { setAttachments([]); setFiles([]); setFileOpen(false); setReport(null); setRecommendations([]); }, [session?.id, session?.effective_work_dir]);
  async function loadFiles() {
    if (!session) return;
    try { const r = await api<{files: {path: string; name: string}[]}>(`/api/files?session_id=${encodeURIComponent(session.id)}`); setFiles(r.files); }
    catch (e: any) { notify(e.message, "bad"); }
  }
  function toggleAttachment(path: string) { setAttachments(a => a.includes(path) ? a.filter(p => p !== path) : a.length < 20 ? [...a, path] : a); }
  async function uploadFile(file: File) {
    if (!session) return;
    if (activeWorkspace.current !== workspaceScope) return;
    if (attachments.length >= 20) { notify("最多添加 20 个附件", "warn"); return; }
    try {
      const fd = new FormData();
      fd.append("file", file);
      const uploaded = await post<{file: {name: string; rel_path?: string}}>(`/api/files/upload?session_id=${encodeURIComponent(session.id)}`, fd);
      if (activeWorkspace.current !== workspaceScope) return;
      const path = uploaded.file.rel_path || ("uploads/" + uploaded.file.name);
      setAttachments(a => a.includes(path) || a.length >= 20 ? a : [...a, path]);
      setDrawerTick(n => n + 1);
      notify("已保存到当前工作区", "ok");
    }
    catch (e: any) { notify(e.message, "bad"); }
  }
  async function uploadRefPlotImage(file: File) {
    if (!session) return;
    if (!file.type.startsWith("image/") && !/\.(png|jpe?g|webp|gif|svg)$/i.test(file.name)) {
      notify("请选择图片文件（PNG / JPG / WebP / SVG）", "warn");
      return;
    }
    try {
      const fd = new FormData();
      fd.append("file", file, file.name || `ref_${Date.now()}.png`);
      const uploaded = await post<{file: {name: string; rel_path?: string; raw_url?: string}}>(`/api/files/upload?session_id=${encodeURIComponent(session.id)}`, fd);
      const relPath = uploaded.file.rel_path || ("uploads/" + uploaded.file.name);
      const rawUrl = uploaded.file.raw_url || `/api/files/raw?session_id=${encodeURIComponent(session.id)}&path=${encodeURIComponent(relPath)}`;
      setAttachments((a) => (a.includes(relPath) || a.length >= 20 ? a : [...a, relPath]));
      const tpl = buildRefPlotCodePrompt({ relPath, rawUrl });
      setInput((cur) => (cur.trim() ? `${cur.trim()}\n\n${tpl}` : tpl));
      await loadFiles();
      notify("已上传参考图并填入「纯代码复现」指令（严禁 AI 生图），直接发送即可", "ok");
    } catch (e: any) {
      notify("上传参考图失败：" + (e?.message || String(e)), "bad");
    }
  }
  async function recommend() {
    setRecommendBusy(true);
    try { const r = await post<{skills: (Skill & {matched_terms: string[]})[]}>("/api/skills/recommend", {query: input, limit: 6}); setRecommendations(r.skills); if (!r.skills.length) notify("没有匹配的技能", "info"); }
    catch (e: any) { notify(e.message, "bad"); } finally { setRecommendBusy(false); }
  }
  async function saveCode(content: string, lang: string) {
    if (!session) return;
    const defaults: Record<string,string> = {python: "scripts/analysis.py", r: "scripts/plot.R", bash: "scripts/run.sh", javascript: "scripts/analysis.js"};
    const path = window.prompt("保存到当前工作区（相对路径；已有文件将覆盖）", defaults[lang] || "scripts/code.txt");
    if (!path) return;
    try { const r = await post<{path: string}>("/api/files/save-text", {session_id: session.id, path, content}); notify("已保存：" + r.path, "ok"); }
    catch (e: any) { notify(e.status === 403 ? "保存被执行开关拦截：请启用本地执行权限。" : e.message, "bad"); }
  }
  async function generateReport() {
    if (!session) return;
    setReportBusy(true);
    try { setReport(await post(`/api/sessions/${encodeURIComponent(session.id)}/report`, {format: "markdown", save_to_workspace: true})); }
    catch (e: any) { notify(e.message, "bad"); } finally { setReportBusy(false); }
  }
  async function copyText(text: string) { try { await navigator.clipboard.writeText(text); notify("已复制", "ok"); } catch { notify("复制失败，请检查剪贴板权限", "bad"); } }
  const workspacePath = session?.effective_work_dir || session?.work_dir || "默认工作区";
  const workspaceBase = (workspacePath.replace(/[\\/]+$/, "").split(/[\\/]/).pop() || workspacePath).replace(/^session-/, "");
  const workspaceName = workspaceBase.length > 12 ? workspaceBase.slice(0, 10) + "…" : workspaceBase;
  const workspaceButton = <button className="btn sm primary" disabled={!session} title={workspacePath} onClick={props.onOpenWorkspace} >📁 工作区 · {workspaceName}</button>;
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [running, setRunning] = useState(false);
  const [runId, setRunId] = useState("");
  const [tick, setTick] = useState(0);
  const [loading, setLoading] = useState(false);
  const [model, setModel] = useState((session?.model && !session.model.startsWith("api:") ? session.model : models.find(m => !m.id.startsWith("api:"))?.id) || "dsh");
  const [compute, setCompute] = useState(session?.compute || "local");
  const [auto, setAuto] = useState(!!session?.agent_auto);
  const [skillOpen, setSkillOpen] = useState(false);
  const [skillQuery, setSkillQuery] = useState("");
  const [skillCategory, setSkillCategory] = useState("");
  const [selectedOnly, setSelectedOnly] = useState(false);
  const [skillLimit, setSkillLimit] = useState(60);
  const filteredSkills = useMemo(() => skills.filter(s => (!skillCategory || s.category === skillCategory) && (!selectedOnly || session?.selected_skills.includes(s.id)) && (s.name + " " + s.description + " " + s.tags.join(" ")).toLowerCase().includes(skillQuery.toLowerCase())), [skills, skillQuery, skillCategory, selectedOnly, session?.selected_skills]);
  useEffect(() => setRecommendations([]), [input]);
  useEffect(() => setSkillLimit(60), [skillQuery, skillCategory, selectedOnly]);
  const esRef = useRef<EventSource | null>(null);
  const endRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!session) return;
    setModel((!session.model?.startsWith("api:") && session.model) || models.find(m => !m.id.startsWith("api:"))?.id || "dsh");
    setCompute(session.compute || "local");
    setAuto(!!session.agent_auto);
  }, [session?.id, session?.model, session?.compute, session?.agent_auto, models]);

  async function loadMessages(sid: string) {
    setLoading(true);
    try {
      const st = await api<{ messages: Message[]; running: boolean; run_id: string | null; tick: number }>(
        `/api/chat/state?session_id=${encodeURIComponent(sid)}`
      );
      setMessages(withAttachments(sid, st.messages));
      setTick(st.tick || 0);
      if (st.running && st.run_id) {
        setRunning(true);
        setRunId(st.run_id);
        attachStream(st.run_id, sid);
      } else {
        setRunning(false);
        setRunId("");
      }
    } catch (e: any) {
      notify("加载会话失败：" + (e?.message || String(e)), "bad");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    closeStream();
    setMessages([]);
    setRunning(false);
    setRunId("");
    setTick(0);
    if (session?.id) loadMessages(session.id);
    return () => closeStream();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session?.id]);

  useEffect(() => {
    if (props.pendingPrompt) {
      setInput(props.pendingPrompt);
      if (props.pendingAttachments && props.pendingAttachments.length > 0) {
        setAttachments((prev) => {
          const next = [...prev];
          for (const p of props.pendingAttachments!) {
            if (!next.includes(p) && next.length < 20) next.push(p);
          }
          return next;
        });
      }
      props.onConsumePendingPrompt();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [props.pendingPrompt]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages, running]);

  useEffect(() => {
    if (!running || !session) return;
    const t = window.setInterval(async () => {
      try {
        const st = await api<{ tick: number; running: boolean }>(`/api/chat/state?session_id=${encodeURIComponent(session.id)}`);
        setTick(st.tick || 0);
      } catch {
        /* ignore */
      }
    }, 1000);
    return () => window.clearInterval(t);
  }, [running, session?.id]);

  function closeStream() {
    if (esRef.current) {
      esRef.current.close();
      esRef.current = null;
    }
  }

  function upsertAssistant(updater: (m: ChatMessage) => ChatMessage) {
    setMessages((prev) => {
      const next = [...prev];
      for (let i = next.length - 1; i >= 0; i--) {
        if (next[i].role === "assistant") {
          next[i] = updater(next[i]);
          return next;
        }
      }
      return next;
    });
  }

  function attachStream(rid: string, sid: string) {
    closeStream();
    const es = new EventSource(`/api/stream?run_id=${encodeURIComponent(rid)}&start=0`);
    esRef.current = es;
    let finished = false;
    es.onmessage = (e) => {
      let ev: any;
      try {
        ev = JSON.parse(e.data);
      } catch {
        return;
      }
      if (ev.type === "thinking") {
        upsertAssistant((m) => ({ ...m, thinking: (m.thinking || "") + ev.data }));
      } else if (ev.type === "content") {
        upsertAssistant((m) => ({ ...m, content: (m.content || "") + ev.data }));
      } else if (ev.type === "sessions_changed") {
        void props.onRefreshSessions();
      } else if (ev.type === "error") {
        notify("模型错误：" + String(ev.data), "bad");
      } else if (ev.type === "done") {
        finished = true;
        closeStream();
        setRunning(false);
        refreshAfterRun(sid);
      }
    };
    es.onerror = () => {
      if (finished) return;
      if (es.readyState === EventSource.CLOSED) {
        closeStream();
        setRunning(false);
        refreshAfterRun(sid);
      }
    };
  }

  async function refreshAfterRun(sid: string) {
    try {
      const r = await api<{ messages: Message[] }>(`/api/sessions/${sid}`);
      setMessages(withAttachments(sid, r.messages));
      setDrawerTick((n) => n + 1);
      await props.onRefreshSessions();
      await props.onRefreshUser();
    } catch {
      /* ignore */
    }
  }

function extractQuickChoices(text: string): { key: string; label: string; summary: string }[] {
  if (!text) return [];
  const lines = text.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
  const tail = lines.slice(-24);
  const re = /^(?:[-*]\s*)?(?:\*\*)?(?:选项\s*)?([1-9]|[A-F])[\.\)、\):：]\s*(.+)$/;
  const raw: { key: string; isAlpha: boolean; body: string }[] = [];
  for (const line of tail) {
    const m = line.match(re);
    if (m) {
      const body = m[2].replace(/\*\*/g, "").replace(/`/g, "").trim();
      if (body.length >= 3 && body.length <= 220) {
        raw.push({ key: m[1], isAlpha: /^[A-F]$/.test(m[1]), body });
      }
    }
  }
  if (raw.length < 2) return [];
  // Only take the final contiguous group of the same key kind (all A/B/C or all 1/2/3)
  const wantAlpha = raw[raw.length - 1].isAlpha;
  const seen = new Set<string>();
  const picked: { key: string; label: string; summary: string }[] = [];
  for (let i = raw.length - 1; i >= 0 && picked.length < 4; i--) {
    const item = raw[i];
    if (item.isAlpha !== wantAlpha) break;
    if (seen.has(item.key)) break;
    seen.add(item.key);
    const parts = item.body.split(/[：:——\-]{1,2}/);
    const cleaned = (parts[0] || item.body).replace(/[（(][^）)]*[）)]?.*$/, "").trim();
    const base = cleaned || (parts[0] || item.body).trim();
    const label = base.length > 14 ? base.slice(0, 12) + "…" : base;
    picked.unshift({ key: item.key, label, summary: "" });
  }
  // Reject form fill-in fields ending with a trailing colon
  if (picked.every((p) => p.label.length <= 6 && /[址口名式录径]$/.test(p.label))) return [];
  return picked.length >= 2 ? picked : [];
}

  async function send(overrideText?: string) {
    if (!session) {
      notify("请先新建一个会话", "warn");
      return;
    }
    const text = (typeof overrideText === "string" ? overrideText : input).trim();
    if (!text) {
      notify("请输入分析需求", "warn");
      return;
    }
    if (running) {
      notify("上一条回复仍在生成，请稍候或先停止", "warn");
      return;
    }
    if (typeof overrideText !== "string") setInput("");
    const now = new Date().toISOString();
    const sentAttachments = [...attachments];
    const optimisticId = -Date.now();
    setMessages((prev) => [
      ...prev,
      { id: optimisticId, role: "user", content: text, thinking: "", created_at: now, attachments: sentAttachments },
      { id: -Date.now() - 1, role: "assistant", content: "", thinking: "", model, created_at: now },
    ]);
    setRunning(true);
    setTick(0);
    try {
      const r = await post<{ run_id: string; user_message_id: number }>("/api/chat", {
        session_id: session.id,
        message: text,
        model,
        compute,
        skills: session.selected_skills,
        agent_auto: auto,
        attachments: sentAttachments,
        use_rag: useRag,
      });
      if (sentAttachments.length) {
        const history = attachmentHistory(session.id);
        history.files[r.user_message_id] = sentAttachments;
        try { localStorage.setItem(history.key, JSON.stringify(history.files)); } catch { /* Keep in memory if storage is unavailable. */ }
      }
      setMessages(prev => prev.map(m => m.id === optimisticId ? { ...m, id: r.user_message_id } : m));
      setAttachments(prev => prev.filter(path => !sentAttachments.includes(path)));
      setRunId(r.run_id);
      attachStream(r.run_id, session.id);
      props.onRefreshSessions();
    } catch (e: any) {
      setRunning(false);
      notify("发送失败：" + (e?.message || String(e)), "bad");
      refreshAfterRun(session.id);
    }
  }

  async function stop() {
    if (!session) return;
    try {
      await post("/api/chat/stop", { run_id: runId, session_id: session.id });
    } catch {
      /* ignore */
    }
    closeStream();
    setRunning(false);
    window.setTimeout(() => refreshAfterRun(session.id), 500);
  }

  async function changeModel(v: string) {
    setModel(v);
    if (session) await props.onUpdateSession(session.id, { model: v });
  }
  async function changeCompute(v: string) {
    setCompute(v);
    if (session) await props.onUpdateSession(session.id, { compute: v });
  }
  async function toggleAuto() {
    const v = !auto;
    setAuto(v);
    if (session) await props.onUpdateSession(session.id, { agent_auto: v });
  }

  // Group spawned child sessions cleanly right under their parent session in the left sidebar
  const orderedSessions = useMemo(() => {
    const byId = new Map(sessions.map((s) => [s.id, s]));
    const childrenByParent = new Map<string, Session[]>();
    const roots: Session[] = [];
    for (const s of sessions) {
      const pid = s.parent_session_id || "";
      if (pid && byId.has(pid)) {
        const list = childrenByParent.get(pid) || [];
        list.push(s);
        childrenByParent.set(pid, list);
      } else {
        roots.push(s);
      }
    }
    const flat: { session: Session; depth: number }[] = [];
    const visited = new Set<string>();
    const visit = (node: Session, depth: number) => {
      if (visited.has(node.id)) return;
      visited.add(node.id);
      flat.push({ session: node, depth });
      for (const ch of childrenByParent.get(node.id) || []) {
        visit(ch, Math.min(depth + 1, 2));
      }
    };
    for (const r of roots) visit(r, 0);
    for (const s of sessions) if (!visited.has(s.id)) flat.push({ session: s, depth: 0 });
    return flat;
  }, [sessions]);

  const parentSession = useMemo(
    () => (session?.parent_session_id ? sessions.find((s) => s.id === session.parent_session_id) || null : null),
    [sessions, session?.parent_session_id]
  );

  const selectedSkillObjects = useMemo(() => {
    const ids = new Set(session?.selected_skills || []);
    return skills.filter((s) => ids.has(s.id));
  }, [skills, session?.selected_skills]);

  const modelOptions = useMemo(() => {
    const list = models.filter(m => !m.id.startsWith("api:"));
    if (session?.model && !session.model.startsWith("api:") && !list.some((m) => m.id === session.model)) {
      list.unshift({ id: session.model, label: session.model });
    }
    return list;
  }, [models, session?.model]);

  return (
    <div className="chat-layout">
      {exportOpen && session && <ExportReportModal key={session.id} sessionId={session.id} onClose={() => setExportOpen(false)} />}
      {report && <div className="enhancement-modal-backdrop" onClick={() => setReport(null)}><section className="card enhancement-modal" role="dialog" aria-modal="true" aria-label="科研报告预览" onClick={e => e.stopPropagation()}><div className="row wrap"><h2>科研报告预览</h2><button className="btn" onClick={() => setReport(null)}>关闭</button><button className="btn" onClick={() => copyText(report.markdown)}>复制全文</button><button className="btn primary" onClick={() => {const url = URL.createObjectURL(new Blob([report.markdown], {type:"text/markdown;charset=utf-8"})); const a = document.createElement("a"); a.href=url; a.download=report.path?.split("/").pop() || "report.md"; a.click(); window.setTimeout(() => URL.revokeObjectURL(url),1000);}}>下载 Markdown</button></div><p className="muted">保存路径：{report.path || "未保存"}</p><MarkdownView sessionId={session?.id} text={report.markdown} onSendToCoder={props.onSendToCoder} onSaveToWorkspace={saveCode} /></section></div>}
      <DistillSkillModal
        open={distillOpen}
        sessions={sessions}
        defaultSessionId={session?.id || ""}
        categories={props.skillCategories}
        onClose={() => setDistillOpen(false)}
        notify={notify}
        onSaved={async (skill, mount) => {
          await props.onRefreshSkills?.();
          if (mount && session) {
            props.onToggleSkill(skill.id);
          }
        }}
      />

      <aside className="session-side">
        <div className="side-head">
          <button className="btn primary" onClick={props.onNewSession}>＋ 新建对话</button>
        </div>
        <div className="session-list">
          {orderedSessions.map(({ session: s, depth }) => (
            <div
              key={s.id}
              className={
                "session-item" +
                (s.id === session?.id ? " active" : "") +
                (depth > 0 || s.parent_session_id ? " is-child" : "")
              }
              onClick={() => {
                if (editingSessionId !== s.id) props.onSelectSession(s.id);
              }}
              onContextMenu={(e) => {
                e.preventDefault();
                e.stopPropagation();
                const mx = Math.min(e.clientX, window.innerWidth - 168);
                const my = Math.min(e.clientY, window.innerHeight - 138);
                setSessionCtxMenu({ id: s.id, x: Math.max(8, mx), y: Math.max(8, my) });
              }}
              title="右键打开菜单（重命名 / 复制 / 删除），双击也可重命名"
            >
              <div className="session-title">
                {editingSessionId === s.id ? (
                  <input
                    autoFocus
                    value={editingTitle}
                    onClick={(e) => e.stopPropagation()}
                    onChange={(e) => setEditingTitle(e.target.value)}
                    onBlur={() => void commitRename(s.id)}
                    onKeyDown={(e) => {
                      e.stopPropagation();
                      if (e.key === "Enter") void commitRename(s.id);
                      if (e.key === "Escape") setEditingSessionId(null);
                    }}
                    style={{ width: "100%", padding: "2px 6px", fontSize: 12.5 }}
                  />
                ) : (
                  <>
                    <span
                      title="右键或双击重命名"
                      onDoubleClick={(e) => {
                        e.stopPropagation();
                        setEditingSessionId(s.id);
                        setEditingTitle(s.title || "");
                      }}
                    >
                      {s.title || "未命名"}
                    </span>
                    <span className="row" style={{ gap: 2 }}>
                      <button
                        className="icon-btn"
                        title="重命名会话"
                        onClick={(e) => {
                          e.stopPropagation();
                          setEditingSessionId(s.id);
                          setEditingTitle(s.title || "");
                        }}
                      >
                        ✎
                      </button>
                      <button
                        className="icon-btn"
                        title="删除会话"
                        onClick={(e) => {
                          e.stopPropagation();
                          props.onDeleteSession(s.id);
                        }}
                      >
                        ×
                      </button>
                    </span>
                  </>
                )}
              </div>
              <div className="session-meta">
                {(depth > 0 || s.parent_session_id) && <span className="child-agent-badge">↳ 子智能体</span>}
                <span>{fmtTime(s.updated_at)} · {s.model}</span>
              </div>
            </div>
          ))}
          {sessions.length === 0 && <div className="empty">还没有会话，点上方新建。</div>}
        </div>
        {sessionCtxMenu && (() => {
          const target = sessions.find((x) => x.id === sessionCtxMenu.id);
          if (!target) return null;
          return createPortal(
            <div
              className="session-ctx-menu"
              onClick={(e) => e.stopPropagation()}
              onContextMenu={(e) => { e.preventDefault(); e.stopPropagation(); }}
              style={{
                position: "fixed",
                left: sessionCtxMenu.x,
                top: sessionCtxMenu.y,
                zIndex: 99999,
              }}
            >
              <button
                type="button"
                className="ctx-menu-item"
                onClick={() => {
                  setSessionCtxMenu(null);
                  setEditingSessionId(target.id);
                  setEditingTitle(target.title || "");
                }}
              >
                <span>✎</span><span>重命名</span>
              </button>
              <button
                type="button"
                className="ctx-menu-item"
                onClick={() => {
                  setSessionCtxMenu(null);
                  void copyText(target.title || "未命名");
                }}
              >
                <span>📄</span><span>复制标题</span>
              </button>
              <button
                type="button"
                className="ctx-menu-item danger"
                onClick={() => {
                  setSessionCtxMenu(null);
                  props.onDeleteSession(target.id);
                }}
              >
                <span>×</span><span>删除对话</span>
              </button>
            </div>,
            document.body
          );
        })()}
        <div className="side-foot">
          <div className="muted small">账号：{props.user?.name || "—"}</div>
        </div>
      </aside>

      <section className="chat-main">
        <div className="chat-head">
          <div className="row wrap">
            <b>{session?.title || "Only for you Bio"}</b>
            {parentSession && (
              <button
                type="button"
                className="chip-btn on"
                onClick={() => props.onSelectSession(parentSession.id)}
                title={`返回父对话：${parentSession.title}`}
              >
                ↳ 子智能体 · 返回「{parentSession.title}」
              </button>
            )}
            <span className="muted small"> · {model} · {compute === "local" ? "本机" : compute}</span>
          </div>
          <div className="chat-head-right">{workspaceButton}<label className="ctrl-label">Agent / 模型<select value={model} onChange={e => changeModel(e.target.value)}>{modelOptions.map(m => <option key={m.id} value={m.id} disabled={m.available === false}>{m.label || m.id}</option>)}</select></label>
            <label className="ctrl-label">算力<select value={compute} onChange={e => changeCompute(e.target.value)}>{computes.map(c => <option key={c.id} value={c.id}>{c.label}</option>)}</select></label><button className="btn sm" onClick={() => setSkillOpen(v => !v)}>技能 {selectedSkillObjects.length}</button><label className="check-label"><input type="checkbox" checked={useRag} onChange={e => setUseRag(e.target.checked)} />知识库 RAG</label><label className="check-label"><input type="checkbox" checked={auto} onChange={toggleAuto} />自动执行</label><span className="chip">tick #{tick}</span>{compute.startsWith("ssh:") && <span className="chip ok">{computes.find(c => c.id === compute)?.label || "SSH"}</span>}
            <span className={"chip " + (running ? "warn" : "ok")}>{running ? "SSE streaming…" : "idle"}</span>
            <button
              type="button"
              className={"btn sm" + (drawerOpen ? " active" : "")}
              onClick={() => setDrawerOpen((v) => !v)}
              title="展开/收起右侧文件夹窗口"
            >
              📁 文件栏
            </button>
          </div>
        </div>

        <div className="messages">
          {loading && <div className="empty">加载消息中…</div>}
          {!loading && messages.length === 0 && (
            <div className="empty chat-empty chat-empty-bare">
              <div className="dna-hero-wrap" aria-hidden="true">
                <svg className="dna-hero-svg" viewBox="0 0 280 86" width="260" height="80" fill="none">
                  <defs>
                    <linearGradient id="dnaWaveA" x1="10" y1="43" x2="270" y2="43" gradientUnits="userSpaceOnUse">
                      <stop offset="0%" stopColor="#38bdf8" stopOpacity="0.25" />
                      <stop offset="28%" stopColor="#67e8f9" />
                      <stop offset="68%" stopColor="#34d399" />
                      <stop offset="100%" stopColor="#60a5fa" stopOpacity="0.25" />
                    </linearGradient>
                    <linearGradient id="dnaWaveB" x1="10" y1="43" x2="270" y2="43" gradientUnits="userSpaceOnUse">
                      <stop offset="0%" stopColor="#34d399" stopOpacity="0.25" />
                      <stop offset="35%" stopColor="#60a5fa" />
                      <stop offset="72%" stopColor="#67e8f9" />
                      <stop offset="100%" stopColor="#34d399" stopOpacity="0.25" />
                    </linearGradient>
                    <filter id="dnaGlow" x="-20%" y="-40%" width="140%" height="180%">
                      <feGaussianBlur stdDeviation="2.8" result="blur" />
                      <feMerge>
                        <feMergeNode in="blur" />
                        <feMergeNode in="SourceGraphic" />
                      </feMerge>
                    </filter>
                  </defs>
                  <g filter="url(#dnaGlow)">
                    {Array.from({ length: 19 }).map((_, i) => {
                      const x = 18 + i * 13.5;
                      const ph = (i / 18) * Math.PI * 3;
                      const y1 = 43 + Math.sin(ph) * 24;
                      const y2 = 43 - Math.sin(ph) * 24;
                      const op = Math.sin((i / 18) * Math.PI) * 0.85 + 0.12;
                      return (
                        <g key={i} opacity={op}>
                          <line x1={x} y1={y1} x2={x} y2={y2} stroke={i % 2 === 0 ? "#67e8f9" : "#34d399"} strokeWidth="1.7" strokeOpacity="0.72" strokeLinecap="round" />
                          <circle cx={x} cy={y1} r={i % 3 === 0 ? 3.0 : 2.1} fill="#e0f2fe" />
                          <circle cx={x} cy={y2} r={i % 3 === 0 ? 2.8 : 2.0} fill="#d1fae5" />
                        </g>
                      );
                    })}
                    <path
                      stroke="url(#dnaWaveA)"
                      strokeWidth="3.2"
                      strokeLinecap="round"
                      d={Array.from({ length: 73 }).map((_, i) => {
                        const x = 12 + (i / 72) * 256;
                        const y = 43 + Math.sin((i / 72) * Math.PI * 3) * 24;
                        return `${i === 0 ? "M" : "L"} ${x.toFixed(1)},${y.toFixed(1)}`;
                      }).join(" ")}
                    />
                    <path
                      stroke="url(#dnaWaveB)"
                      strokeWidth="3.2"
                      strokeLinecap="round"
                      d={Array.from({ length: 73 }).map((_, i) => {
                        const x = 12 + (i / 72) * 256;
                        const y = 43 - Math.sin((i / 72) * Math.PI * 3) * 24;
                        return `${i === 0 ? "M" : "L"} ${x.toFixed(1)},${y.toFixed(1)}`;
                      }).join(" ")}
                    />
                  </g>
                </svg>
              </div>
              <h3 className="chat-empty-title">Only for you Bio</h3>
            </div>
          )}
          {messages.map((m, idx) => {
            const isLastAssistant = m.role === "assistant" && idx === messages.length - 1 && !running && Boolean(m.content);
            const quickChoices = isLastAssistant ? extractQuickChoices(m.content) : [];
            return (
              <div key={m.id} className={"msg " + m.role}>
                <div className="avatar">{m.role === "user" ? "你" : "B"}</div>
                <div className="bubble">
                  <div className="msg-meta">
                    {m.role === "user" ? "你" : "生信科研助手"}
                    {m.model ? " · " + m.model : ""}
                  </div>
                  {m.role === "assistant" && (m.thinking || (running && !m.content)) && (
                    <details className="thinking">
                      <summary>{running && !m.content ? "正在思考…" : "查看思考过程"}</summary>
                      <pre style={{ maxHeight: 160, overflow: "auto" }}>{m.thinking || "思考中…"}</pre>
                    </details>
                  )}
                  <div className="msg-content">
                    {m.role === "assistant" ? <MarkdownView sessionId={session?.id} compute={compute} onSendToCoder={props.onSendToCoder} onSaveToWorkspace={saveCode} text={m.content || (running ? "正在生成…" : "")} /> : m.content}
                  </div>
                  {m.role === "user" && !!m.attachments?.length && (
                    <div className="chat-attachment-chips" aria-label="本条消息的附件">
                      {m.attachments.map(path => <span className="chat-attachment-chip" key={path} title={path}>{fileBasename(path)}</span>)}
                    </div>
                  )}
                  {quickChoices.length >= 2 && (
                    <div
                      style={{
                        marginTop: 10,
                        paddingTop: 8,
                        borderTop: "1px solid rgba(148,163,184,0.22)",
                        display: "flex",
                        flexWrap: "wrap",
                        gap: 8,
                      }}
                    >
                      {quickChoices.map((c) => (
                        <button
                          key={c.key}
                          type="button"
                          className="btn sm"
                          style={{
                            padding: "6px 12px",
                            whiteSpace: "nowrap",
                            maxWidth: "100%",
                            overflow: "hidden",
                            textOverflow: "ellipsis",
                          }}
                          title={c.label}
                          onClick={() => void send(`我选择方案 ${c.key}：${c.label}`)}
                        >
                          {c.key}. {c.label}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            );
          })}
          <div ref={endRef} />
        </div>

        <div className="composer">
          <div className="ctrl-bar">
            {workspaceButton}
            <label className="ctrl-label">
              Agent / 模型
              <select value={model} onChange={(e) => changeModel(e.target.value)}>
                {modelOptions.map(m => <option key={m.id} value={m.id} disabled={m.available === false}>{m.label || m.id}</option>)}
              </select>
            </label>
            <label className="ctrl-label">
              算力
              <select value={compute} onChange={(e) => changeCompute(e.target.value)}>
                {[false, true].map(remote => <optgroup key={String(remote)} label={remote ? "个人 SSH 主机" : "本机算力"}>{computes.filter(c => c.id.startsWith("ssh:") === remote).map(c => <option key={c.id} value={c.id}>{c.label}</option>)}</optgroup>)}
              </select>
            </label>
            <div className="skill-picker-wrap">
              <button className={"btn sm" + (selectedSkillObjects.length ? " active" : "")} onClick={() => setSkillOpen((v) => !v)}>
                技能 {selectedSkillObjects.length}
              </button>
              {skillOpen && (
                <div className="skill-pop">
                  <div className="pop-head">
                    <b>按对话挂载技能</b>
                    <button className="link-btn" onClick={() => setSkillOpen(false)}>关闭</button>
                  </div>
                  <div className="skill-filters"><input aria-label="搜索技能" placeholder="搜索技能名称、描述或标签" value={skillQuery} onChange={e => setSkillQuery(e.target.value)} /><select aria-label="技能分类" value={skillCategory} onChange={e => setSkillCategory(e.target.value)}><option value="">全部分类</option>{Array.from(new Set(skills.map(s => s.category))).sort().map(c => <option key={c}>{c}</option>)}</select><label className="check-label"><input type="checkbox" checked={selectedOnly} onChange={e => setSelectedOnly(e.target.checked)} />仅已选</label><small>{filteredSkills.length} 项匹配</small></div>
                  <div className="pop-list">
                    {filteredSkills.slice(0,skillLimit).map((s) => {
                      const on = session?.selected_skills.includes(s.id);
                      return (
                        <label key={s.id} className="pop-item">
                          <input type="checkbox" checked={!!on} onChange={() => props.onToggleSkill?.(s.id)} />
                          <span>
                            <b>{s.name}</b>
                            <small>{s.category} · {s.author}</small>
                          </span>
                        </label>
                      );
                    })}
                    {filteredSkills.length > skillLimit && <button className="btn" onClick={() => setSkillLimit(v => v + 60)}>显示更多（剩余 {filteredSkills.length - skillLimit}）</button>}
                    {!filteredSkills.length && <div className="empty">没有匹配技能</div>}
                  </div>
                </div>
              )}
            </div>
            <label className="check-label"><input type="checkbox" checked={useRag} onChange={e => setUseRag(e.target.checked)} / >知识库 RAG</label>
            <label className="check-label">
              <input type="checkbox" checked={auto} onChange={toggleAuto} />
              自动执行
            </label>
          </div>

          <div className="row wrap attachment-tools">
            <button type="button" className="btn sm" disabled={!session} onClick={() => {setFileOpen(!fileOpen); if (!fileOpen) loadFiles();}}>📎 工作区文件</button>
            <button type="button" className="btn sm" disabled={!session} onClick={() => uploadRef.current?.click()}>↑ 上传文件</button>
            <button type="button" className="btn sm primary" disabled={!session} onClick={() => refImgUploadRef.current?.click()} title="上传参考图并生成强制纯代码复现指令（严禁 AI 生图）">🎯 上传参考图（代码复现）</button>
            <input hidden type="file" ref={uploadRef} onChange={e => {const file = e.target.files?.[0]; if (file) uploadFile(file); e.target.value = "";}} />
            <input hidden type="file" accept="image/*,.png,.jpg,.jpeg,.webp,.svg" ref={refImgUploadRef} onChange={e => {const file = e.target.files?.[0]; if (file) uploadRefPlotImage(file); e.target.value = "";}} />
            {input.trim() && <button type="button" className="btn sm" disabled={recommendBusy} onClick={recommend}>{recommendBusy ? "推荐中…" : "✨ 推荐技能"}</button>}
          </div>
          {fileOpen && <div className="attachment-list">{files.filter(f => !/(^|[\\/])_run_[0-9a-f]{8,}\./i.test(f.path)).map(f => <label key={f.path} className="check-label"><input type="checkbox" checked={attachments.includes(f.path)} disabled={!attachments.includes(f.path) && attachments.length >= 20} onChange={() => toggleAttachment(f.path)} />{f.path}</label>)}{!files.some(f => !/(^|[\\/])_run_[0-9a-f]{8,}\./i.test(f.path)) && <div className="muted">当前工作区没有可引用文件</div>}</div>}
          {!!attachments.length && <div className="chat-attachment-chips" aria-label="待发送附件">
            {attachments.map(path => <span className="chat-attachment-chip" key={path} title={path}>
              <span className="chat-attachment-name">{fileBasename(path)}</span>
              <button type="button" className="chat-attachment-remove" onClick={() => toggleAttachment(path)} aria-label={`移除附件 ${fileBasename(path)}`}>×</button>
            </span>)}
          </div>}
          <div className="row wrap">{recommendations.map(s => <button type="button" className={"chip-btn" + (session?.selected_skills.includes(s.id) ? " on" : "")} key={s.id} title={s.description} onClick={() => props.onToggleSkill(s.id)}>{session?.selected_skills.includes(s.id) ? "✓ " : "+ "}{s.name} · {s.matched_terms.join("、")}</button>)}</div>
          <textarea
            className="composer-input"
            rows={2}
            value={input}
            onChange={(e) => {
              setInput(e.target.value);
              const el = e.currentTarget;
              el.style.height = "auto";
              el.style.height = `${Math.min(260, Math.max(48, el.scrollHeight))}px`;
            }}
            ref={(el) => {
              if (!el) return;
              if (!input) el.style.height = "48px";
            }}
            placeholder="描述分析需求，或 Ctrl+V 粘贴文件…"
            onPaste={(e) => {
              const pastedFiles = Array.from(e.clipboardData.files);
              if (pastedFiles.length && session) {
                e.preventDefault();
                void (async () => {
                  for (const file of pastedFiles) await uploadFile(file);
                })();
              }
            }}
            onKeyDown={(e) => {
              if (e.nativeEvent.isComposing || e.keyCode === 229) return;
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                send();
              }
            }}
          />

          <div className="composer-foot">
            <div className="quick-btns">
              <button type="button" className="quick" onClick={() => props.onNavigate("coder")}>生信工坊</button>
              <button type="button" className="quick" onClick={() => props.onNavigate("tasks")}>任务</button>
              <button type="button" className="quick" onClick={() => setDistillOpen(true)} disabled={!session}>✨ 蒸馏为 Skill</button>
              <button type="button" className="quick" onClick={() => setExportOpen(true)} disabled={!session}>📄 导出科研报告</button>
              <button type="button" className="quick" onClick={generateReport} disabled={!session || reportBusy}>{reportBusy ? "生成报告中…" : "📄 总结并生成报告"}</button>
              <button type="button" className="quick" onClick={() => props.onNavigate("literature")}>参考文献速递</button>
            </div>
            <div className="composer-actions">
              {running ? (
                <button className="btn danger" onClick={stop}>停止</button>
              ) : (
                <button className="btn primary" onClick={() => void send()} disabled={!session}>发送</button>
              )}
            </div>
          </div>
          <div className="selected-skills small muted">
            当前会话技能：{selectedSkillObjects.length ? selectedSkillObjects.map((s) => s.name).join("、") : "无"}
          </div>
        </div>
      </section>

      {drawerOpen && (
        <WorkspaceDrawer
          session={session}
          attachments={attachments}
          onToggleAttachment={toggleAttachment}
          onOpenWorkspace={props.onOpenWorkspace}
          onSendToChat={(p) => setInput(p)}
          onClose={() => setDrawerOpen(false)}
          refreshTick={drawerTick}
          notify={notify}
        />
      )}
    </div>
  );
}
