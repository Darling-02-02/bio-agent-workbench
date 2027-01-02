import MarkdownView from "./MarkdownView";
import { AccountAvatar, PetAvatar } from "./Avatars";
import DistillSkillModal from "./DistillSkillModal";
import ExportReportModal from "./ExportReportModal";
import WorkspaceDrawer from "./WorkspaceDrawer";
import { groupWorkspaces, workspaceKey } from "../workspaces";
import { buildRefPlotCodePrompt } from "./bioTemplates";
import { getSkillZh } from "../utils/skillZh";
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
  onNewSession: (source?: Session) => void;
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
  const [historyOpen, setHistoryOpen] = useState(false);
  useEffect(() => {
    const compact = window.matchMedia("(max-width: 1059px)");
    const resize = () => {
      setHistoryOpen(false);
      if (compact.matches) setDrawerOpen(false);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape" && compact.matches) resize();
    };
    compact.addEventListener("change", resize);
    document.addEventListener("keydown", escape);
    return () => {
      compact.removeEventListener("change", resize);
      document.removeEventListener("keydown", escape);
    };
  }, []);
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
    try {
      const r = await api<{files: {path: string; name: string}[]}>(`/api/files?session_id=${encodeURIComponent(session.id)}`);
      if (activeWorkspace.current === workspaceScope) setFiles(r.files);
    }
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
      if (activeWorkspace.current !== workspaceScope) return;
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
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const input = drafts[workspaceScope] || "";
  function setInput(value: string | ((current: string) => string)) {
    setDrafts(prev => ({
      ...prev,
      [workspaceScope]: typeof value === "function" ? value(prev[workspaceScope] || "") : value,
    }));
  }
  const [sendError, setSendError] = useState("");
  const [running, setRunning] = useState(false);
  const [runId, setRunId] = useState("");
  const [toolsOpen, setToolsOpen] = useState(false);
  const toolsRef = useRef<HTMLDivElement>(null);
  const [loadedScope, setLoadedScope] = useState("");
  const loading = !!session && loadedScope !== workspaceScope;
  const [model, setModel] = useState((session?.model && !session.model.startsWith("api:") ? session.model : models.find(m => !m.id.startsWith("api:"))?.id) || "dsh");
  const [compute, setCompute] = useState(session?.compute || "local");
  const [auto, setAuto] = useState(!!session?.agent_auto);
  const [skillOpen, setSkillOpen] = useState(false);
  const [skillQuery, setSkillQuery] = useState("");
  const [skillCategory, setSkillCategory] = useState("");
  const [selectedOnly, setSelectedOnly] = useState(false);
  const [skillLimit, setSkillLimit] = useState(60);
  const filteredSkills = useMemo(() => {
    const q = skillQuery.trim().toLowerCase();
    return skills.filter((s) => {
      if (skillCategory && s.category !== skillCategory) return false;
      if (selectedOnly && !session?.selected_skills.includes(s.id)) return false;
      if (!q) return true;
      return (s.name + " " + getSkillZh(s) + " " + s.description + " " + s.tags.join(" ")).toLowerCase().includes(q);
    });
  }, [skills, skillQuery, skillCategory, selectedOnly, session?.selected_skills]);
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

  async function loadMessages(sid: string, signal: AbortSignal) {
    try {
      const st = await api<{ messages: Message[]; running: boolean; run_id: string | null; tick: number }>(
        `/api/chat/state?session_id=${encodeURIComponent(sid)}`, { signal }
      );
      if (signal.aborted || activeWorkspace.current !== workspaceScope) return;
      setMessages(withAttachments(sid, st.messages));
      if (st.running && st.run_id) {
        setRunning(true);
        setRunId(st.run_id);
        attachStream(st.run_id, sid);
      } else {
        setRunning(false);
        setRunId("");
      }
    } catch (e: any) {
      if (!signal.aborted && activeWorkspace.current === workspaceScope) notify("加载会话失败：" + (e?.message || String(e)), "bad");
    } finally {
      if (!signal.aborted && activeWorkspace.current === workspaceScope) setLoadedScope(workspaceScope);
    }
  }

  useEffect(() => {
    closeStream();
    activeWorkspace.current = workspaceScope;
    const controller = new AbortController();
    setLoadedScope("");
    setSendError("");
    setMessages([]);
    setRunning(false);
    setRunId("");
    if (session?.id) loadMessages(session.id, controller.signal);
    return () => { controller.abort(); activeWorkspace.current = ""; closeStream(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [workspaceScope]);

  useEffect(() => {
    if (session && props.pendingPrompt) {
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
  }, [props.pendingPrompt, session?.id]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages, running]);

  useEffect(() => {
    if (!toolsOpen && !skillOpen && !fileOpen) return;
    const close = () => { setToolsOpen(false); setSkillOpen(false); setFileOpen(false); };
    const outside = (event: PointerEvent) => {
      const target = event.target as HTMLElement;
      if (!toolsRef.current?.contains(target)) setToolsOpen(false);
      if (!target.closest(".skill-picker-wrap")) setSkillOpen(false);
      if (!target.closest(".attachment-list, .attachment-tools")) setFileOpen(false);
    };
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape") close(); };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [toolsOpen, skillOpen, fileOpen]);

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
    let lastSeq = 0;
    es.onmessage = (e) => {
      if (esRef.current !== es) return;
      let ev: any;
      try {
        ev = JSON.parse(e.data);
      } catch {
        return;
      }
      // EventSource reconnects can replay buffered events from start=0.
      if (typeof ev.seq === "number") {
        if (ev.seq <= lastSeq) return;
        lastSeq = ev.seq;
      }
      if (ev.type === "progress") {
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
      if (finished || esRef.current !== es) return;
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
      if (activeWorkspace.current !== workspaceScope) return;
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
    if (loading) return;
    if (!session) {
      props.onNewSession();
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
    setSendError("");
    const now = new Date().toISOString();
    const sentAttachments = [...attachments];
    const optimisticId = -Date.now();
    const optimisticAssistantId = optimisticId - 1;
    setMessages((prev) => [
      ...prev,
      { id: optimisticId, role: "user", content: text, thinking: "", created_at: now, attachments: sentAttachments },
      { id: optimisticAssistantId, role: "assistant", content: "", thinking: "", model, created_at: now },
    ]);
    setRunning(true);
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
      if (activeWorkspace.current !== workspaceScope) return;
      setMessages(prev => prev.map(m => m.id === optimisticId ? { ...m, id: r.user_message_id } : m));
      setAttachments(prev => prev.filter(path => !sentAttachments.includes(path)));
      setRunId(r.run_id);
      attachStream(r.run_id, session.id);
      props.onRefreshSessions();
    } catch (e: any) {
      if (activeWorkspace.current !== workspaceScope) return;
      setRunning(false);
      setMessages(prev => prev.filter(m => m.id !== optimisticId && m.id !== optimisticAssistantId));
      setInput(prev => prev || text);
      const message = "发送失败：" + (e?.status === 404 ? "当前会话已失效，请选择或新建会话后重试。" : (e?.message || String(e)));
      setSendError(message);
      notify(message, "bad");
      if (e?.status === 404) void props.onRefreshSessions().catch(() => {});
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

  const activeGroup = session ? workspaceKey(session) : "";
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  useEffect(() => {
    if (activeGroup) setExpanded(prev => ({ ...prev, [activeGroup]: true }));
  }, [activeGroup, session?.id]);

  // Preserve child-agent nesting inside each workspace.
  const groups = useMemo(() => groupWorkspaces(sessions).map(group => {
    const sessions = group.items;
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
    return { ...group, flat };
  }), [sessions]);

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
      list.unshift({ id: session.model, label: session.model + " · 未找到", available: false });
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

      <aside className={"session-side" + (historyOpen ? " history-open" : "")}>
        <div className="side-head">
          <button className="btn history-toggle" aria-expanded={historyOpen} onClick={() => setHistoryOpen(v => !v)}>
            {historyOpen ? "收起对话" : "历史对话"}
          </button>
          <button className="btn primary" onClick={() => { setHistoryOpen(false); props.onNewSession(); }}>＋ 新建对话</button>
        </div>
        <div className="session-list">
          {groups.map(group => {
            const open = expanded[group.key] ?? group.key === activeGroup;
            return <section className="workspace-group" key={group.key}>
              <div className={"workspace-heading" + (group.key === activeGroup ? " current" : "")}>
                <button className="workspace-toggle" title={group.path} aria-expanded={open}
                  onClick={() => setExpanded(prev => ({ ...prev, [group.key]: !open }))}>
                  <span aria-hidden="true">{open ? "▾" : "▸"}</span>
                  <b>{group.name}</b><small>{group.items.length}</small>
                </button>
                <button className="icon-btn" title={"在「" + group.name + "」新建对话"}
                  onClick={() => { setHistoryOpen(false); props.onNewSession(group.items[0]); }}>＋</button>
              </div>
              {open && group.flat.map(({ session: s, depth }) => (
                <div
                  key={s.id}
                  className={
                    "session-item" +
                    (s.id === session?.id ? " active" : "") +
                    (depth > 0 || s.parent_session_id ? " is-child" : "")
                  }
                  onClick={() => {
                    if (editingSessionId !== s.id) {
                      setHistoryOpen(false);
                      props.onSelectSession(s.id);
                    }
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
            </section>;
          })}
          {sessions.length === 0 && <div className="empty">暂无对话</div>}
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
      </aside>

      <section className="chat-main">
        <div className="chat-head">
          <div className="row wrap">
            <b>{session?.title || "Only for your Bio"}</b>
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
            {running && <span className="chip ok" role="status">生成中</span>}
            {session?.sop_id && <button className="chip-btn on" disabled={running} title="点击取消当前 SOP 提示层" onClick={() => props.onUpdateSession(session.id, { sop_id: "" })}>SOP · {({ bulk_rnaseq_deg: "Bulk RNA-seq 差异表达", pathway_enrichment_sop: "通路富集 ORA", survival_clinical_sop: "KM 生存分析", singlecell_qc_sop: "单细胞 QC & Marker" } as Record<string, string>)[session.sop_id] || session.sop_id} ×</button>}
          </div>
          <div className="chat-head-right">
            <div ref={toolsRef} className="chat-tools">
              <button className="btn sm" aria-expanded={toolsOpen} onClick={() => setToolsOpen(v => !v)} disabled={!session}>对话工具 ▾</button>
              {toolsOpen && <div className="chat-tools-list" onClick={() => setToolsOpen(false)}>
                <button onClick={() => setDistillOpen(true)}>蒸馏为技能</button>
                <button onClick={generateReport} disabled={reportBusy}>{reportBusy ? "生成中…" : "生成报告"}</button>
                <button onClick={() => setExportOpen(true)}>导出报告</button>
                <button onClick={props.onOpenWorkspace}>更改工作区</button>
              </div>}
            </div>
            <button
              type="button"
              className={"btn sm" + (drawerOpen ? " active" : "")}
              aria-expanded={drawerOpen}
              onClick={() => { setHistoryOpen(false); setDrawerOpen((v) => !v); }}
              title="展开/收起右侧文件夹窗口"
            >
              文件栏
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
              <h3 className="chat-empty-title">Only for your Bio</h3>
              {!session && <button type="button" className="btn primary" onClick={() => props.onNewSession()}>选择工作区</button>}
            </div>
          )}
          {messages.map((m, idx) => {
            const isLastAssistant = m.role === "assistant" && idx === messages.length - 1 && !running && Boolean(m.content);
            const quickChoices = isLastAssistant ? extractQuickChoices(m.content) : [];
            return (
              <div key={m.id} className={"msg " + m.role}>
                {m.role === "user" ? <AccountAvatar user={props.user} className="avatar" /> : <PetAvatar className="avatar" />}
                <div className="bubble">
                  <div className="msg-meta">
                    {m.role === "user" ? "你" : "肥鱼科研助手"}
                    {m.model ? " · " + m.model : ""}
                  </div>
                  {m.role === "assistant" && (m.thinking || (running && !m.content)) && (
                    <details className="thinking">
                      <summary>{running ? "正在分析 · 查看进度" : "查看分析摘要与进度"}</summary>
                      <pre style={{ maxHeight: 160, overflow: "auto" }}>{m.thinking || "正在准备当前步骤…"}</pre>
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
                        borderTop: "1px solid var(--line2)",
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
            <label className="ctrl-label">
              <select aria-label="Agent 模型" disabled={!session || running} value={model} onChange={(e) => changeModel(e.target.value)}>
                {modelOptions.map(m => <option key={m.id} value={m.id} disabled={m.available === false}>{m.label || m.id}</option>)}
              </select>
            </label>
            <label className="ctrl-label">
              <select aria-label="算力" disabled={!session || running} value={compute} onChange={(e) => changeCompute(e.target.value)}>
                {[false, true].map(remote => <optgroup key={String(remote)} label={remote ? "个人 SSH 主机" : "本机算力"}>{computes.filter(c => c.id.startsWith("ssh:") === remote).map(c => <option key={c.id} value={c.id}>{c.label}</option>)}</optgroup>)}
              </select>
            </label>
            <div className="skill-picker-wrap">
              <button className={"btn sm" + (selectedSkillObjects.length ? " active" : "")} disabled={!session} aria-expanded={skillOpen} onClick={() => setSkillOpen((v) => !v)}>
                技能{selectedSkillObjects.length ? " · " + selectedSkillObjects.length : ""}
              </button>
              {skillOpen && (
                <div className="skill-pop">
                  <div className="pop-head">
                    <b>对话技能</b>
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
                            <small>{getSkillZh(s)}</small>
                            <small>{s.category} · {s.author}</small>
                          </span>
                        </label>
                      );
                    })}
                    {filteredSkills.length > skillLimit && <button className="btn" onClick={() => setSkillLimit(v => v + 60)}>显示更多（剩余 {filteredSkills.length - skillLimit}）</button>}
                    {!filteredSkills.length && <div className="empty">无匹配技能</div>}
                  </div>
                </div>
              )}
            </div>
            <label className="check-label"><input type="checkbox" checked={useRag} disabled={!session} onChange={e => setUseRag(e.target.checked)} />知识库</label>
            <label className="check-label">
              <input type="checkbox" checked={auto} disabled={!session || running} onChange={toggleAuto} />
              自动执行
            </label>
          </div>

          {fileOpen && <div className="attachment-list">{files.filter(f => !/(^|[\\/])_run_[0-9a-f]{8,}\./i.test(f.path)).map(f => <label key={f.path} className="check-label"><input type="checkbox" checked={attachments.includes(f.path)} disabled={!attachments.includes(f.path) && attachments.length >= 20} onChange={() => toggleAttachment(f.path)} />{f.path}</label>)}{!files.some(f => !/(^|[\\/])_run_[0-9a-f]{8,}\./i.test(f.path)) && <div className="muted">暂无文件</div>}</div>}
          {!!attachments.length && <div className="chat-attachment-chips" aria-label="待发送附件">
            {attachments.map(path => <span className="chat-attachment-chip" key={path} title={path}>
              <span className="chat-attachment-name">{fileBasename(path)}</span>
              <button type="button" className="chat-attachment-remove" onClick={() => toggleAttachment(path)} aria-label={`移除附件 ${fileBasename(path)}`}>×</button>
            </span>)}
          </div>}
          <div className="row wrap">{recommendations.map(s => <button type="button" className={"chip-btn" + (session?.selected_skills.includes(s.id) ? " on" : "")} key={s.id} title={s.description} onClick={() => props.onToggleSkill(s.id)}>{session?.selected_skills.includes(s.id) ? "✓ " : "+ "}{s.name} · {s.matched_terms.join("、")}</button>)}</div>
          {sendError && <div className="scientific-error" role="alert">{sendError}</div>}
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
            placeholder={session ? "输入消息或粘贴文件…" : "请先选择工作区…"}
            disabled={!session || loading}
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
          <div className="row wrap attachment-tools">
            <button type="button" className="btn sm" disabled={!session} onClick={() => {setFileOpen(!fileOpen); if (!fileOpen) loadFiles();}}>工作区文件</button>
            <button type="button" className="btn sm" disabled={!session} onClick={() => uploadRef.current?.click()}>＋ 上传</button>
            <button type="button" className="btn sm" disabled={!session} onClick={() => refImgUploadRef.current?.click()} title="上传参考图，用代码复现">参考图复现</button>
            <input hidden type="file" ref={uploadRef} onChange={e => {const file = e.target.files?.[0]; if (file) uploadFile(file); e.target.value = "";}} />
            <input hidden type="file" accept="image/*,.png,.jpg,.jpeg,.webp,.svg" ref={refImgUploadRef} onChange={e => {const file = e.target.files?.[0]; if (file) uploadRefPlotImage(file); e.target.value = "";}} />
            {input.trim() && <button type="button" className="btn sm" disabled={recommendBusy} onClick={recommend}>{recommendBusy ? "推荐中…" : "推荐技能"}</button>}
          </div>
            <div className="composer-actions">
              {running ? (
                <button className="btn danger" onClick={stop}>停止</button>
              ) : (
                <button className="btn primary" onClick={() => void send()} disabled={!session || loading || !input.trim()}>发送</button>
              )}
            </div>
          </div>
          {!!selectedSkillObjects.length && <div className="selected-skills small muted">
            {selectedSkillObjects.map(s => s.name).join(" · ")}
          </div>}
        </div>
      </section>

      {drawerOpen && (
        <WorkspaceDrawer
          key={activeGroup}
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
