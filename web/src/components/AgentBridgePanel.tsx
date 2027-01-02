import { useEffect, useState } from "react";
import { api, post } from "../api";
import type { Session, ToastItem } from "../types";

type BridgeLink = {
  id: string;
  direction: "inbound" | "outbound";
  peer_kind: string;
  peer_ref: string;
  session_id?: string;
  title: string;
  status: "ready" | "running" | "done" | "failed";
  work_dir: string;
  prompt_preview: string;
  output_preview: string;
  created_at: string;
  updated_at: string;
};
type Snippet = "powershell" | "curl" | "python" | "mcp";
type BridgeInfo = {
  ok: boolean;
  base_url: string;
  token: string;
  token_file: string;
  local_exec_enabled: boolean;
  orca_cli_available: boolean;
  orca_cli_path: string;
  available_targets: string[];
  snippets: Record<Snippet, string>;
  links_count: number;
};
export type AgentBridgeProps = {
  session: Session | null;
  selectSession: (id: string) => void;
  navigate: (view: string) => void;
  refreshSessions: () => Promise<Session[]>;
  notify: (text: string, type?: ToastItem["type"]) => void;
};

export default function AgentBridgePanel({ session, selectSession, navigate, refreshSessions, notify }: AgentBridgeProps) {
  const [info, setInfo] = useState<BridgeInfo | null>(null);
  const [links, setLinks] = useState<BridgeLink[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [showToken, setShowToken] = useState(false);
  const [rotating, setRotating] = useState(false);
  const [spawning, setSpawning] = useState(false);
  const [opening, setOpening] = useState("");
  const [snippet, setSnippet] = useState<Snippet>("powershell");
  const [filter, setFilter] = useState<"all" | BridgeLink["direction"]>("all");
  const [target, setTarget] = useState("");
  const [title, setTitle] = useState("");
  const [task, setTask] = useState("");
  const [callback, setCallback] = useState(true);

  async function loadInfo() {
    const next = await api<BridgeInfo>("/api/bridge/info");
    if (!next.ok) throw new Error("Bridge 暂未就绪");
    setInfo(next);
    setTarget(old => next.available_targets.includes(old) ? old : next.available_targets[0] || "");
  }
  async function refresh() {
    setLoading(true);
    setError("");
    const results = await Promise.allSettled([
      loadInfo(),
      api<{ ok: boolean; links: BridgeLink[] }>("/api/bridge/links").then(r => {
        if (!r.ok) throw new Error("读取桥接记录失败");
        setLinks(r.links);
      }),
    ]);
    const failures = results.filter(r => r.status === "rejected");
    setError(failures.map(r => String(r.reason instanceof Error ? r.reason.message : r.reason)).join("；"));
    setLoading(false);
  }
  useEffect(() => { void refresh(); }, []);

  async function copy(value: string) {
    try { await navigator.clipboard.writeText(value); notify("已复制", "ok"); }
    catch { notify("复制失败，请手动选择文本复制", "warn"); }
  }
  async function rotateToken() {
    if (!info) return;
    setRotating(true);
    try {
      const r = await post<{ ok: boolean; token: string }>("/api/bridge/token/rotate");
      if (!r.ok) throw new Error("Token 轮换失败");
      // Immediately invalidate old examples, even if fetching the new ones fails.
      setInfo({ ...info, token: r.token, snippets: { powershell: "", curl: "", python: "", mcp: "" } });
      setShowToken(false);
      notify("Token 已轮换", "ok");
      await loadInfo();
    } catch (e) { notify(e instanceof Error ? e.message : String(e), "bad"); }
    finally { setRotating(false); }
  }
  async function spawn() {
    if (!task.trim() || !target) return;
    setSpawning(true);
    try {
      const r = await post<{ ok: boolean; link: BridgeLink }>("/api/bridge/outbound/spawn", {
        target, title: title.trim() || undefined, task: task.trim(),
        work_dir: session?.effective_work_dir || session?.work_dir || undefined,
        session_id: session?.id, callback_to_session: callback && !!session, wait: false,
      });
      if (!r.ok) throw new Error("反向新建会话失败");
      setLinks(old => [r.link, ...old.filter(link => link.id !== r.link.id)]);
      notify(r.link.status === "failed" ? "外部会话启动失败，请查看记录" : "外部会话已派发", r.link.status === "failed" ? "bad" : "ok");
      await refresh();
      await refreshSessions();
    } catch (e) { notify(e instanceof Error ? e.message : String(e), "bad"); }
    finally { setSpawning(false); }
  }
  async function openSession(id: string) {
    setOpening(id);
    try { await refreshSessions(); selectSession(id); navigate("chat"); }
    catch (e) { notify(e instanceof Error ? e.message : String(e), "bad"); }
    finally { setOpening(""); }
  }

  return <div className="agent-bridge">
    <h3>双向 Agent 互控桥接 (Bridge API)</h3>
    {error && <div className="banner bad-text" role="alert">{error}</div>}
    <div className="bridge-grid">
      <section className="card">
        <h3>外部本机 Agent 接入工作台（Inbound）</h3>
        <div className="row wrap bridge-badges">
          <span className={"chip " + (info?.ok ? "ok" : "warn")}>{info?.ok ? "Bridge 就绪" : loading ? "连接中…" : "Bridge 未连接"}</span>
          <span className={"chip " + (info?.orca_cli_available ? "ok" : "warn")}>{info ? `Orca CLI ${info.orca_cli_available ? "已检测" : "未检测"}` : "Orca CLI 待检测"}</span>
          <span className="chip">仅限本机回环</span>
        </div>
        <div className="muted small mono bridge-endpoint">{info?.base_url || "—"} /api/bridge/sessions</div>
        {info?.token ? <>
        <label>Bridge Token
          <input className="mono" aria-label="Bridge Token" readOnly type={showToken ? "text" : "password"} value={info?.token || ""} autoComplete="off" />
        </label>
        <div className="row wrap">
          <button className="btn sm" disabled={!info || rotating} onClick={() => setShowToken(!showToken)}>{showToken ? "隐藏" : "显示"}</button>
          <button className="btn sm" disabled={!info || rotating} onClick={() => info && void copy(info.token)}>复制 Token</button>
          <button className="btn sm" disabled={!info || rotating} onClick={rotateToken}>{rotating ? "轮换中…" : "轮换 Token"}</button>
        </div>
        <div className="section-heading bridge-snippet-heading"><div className="row wrap" role="group" aria-label="接入示例语言">
          {([["powershell", "PowerShell"], ["curl", "cURL"], ["python", "Python"], ["mcp", "MCP"]] as const).map(([id, label]) =>
            <button key={id} className={"btn sm " + (snippet === id ? "active" : "")} aria-pressed={snippet === id} onClick={() => setSnippet(id)}>{label}</button>)}
        </div><button className="btn sm" disabled={!info?.snippets[snippet] || rotating} onClick={() => info && void copy(info.snippets[snippet])}>复制代码</button></div>
        <pre className="log-box bridge-snippet" tabIndex={0}>{showToken ? info.snippets[snippet] : info.snippets[snippet]?.split(info.token).join("••••••••")}</pre>
        </> : info && <span className="muted">凭据由本机管理员管理</span>}
      </section>
      <section className="card">
        <h3>工作台反向新建外部 Agent 会话（Outbound）</h3>
        <form onSubmit={e => { e.preventDefault(); void spawn(); }}>
          <label>目标 Agent<select required value={target} disabled={!info || spawning} onChange={e => setTarget(e.target.value)}>
            {!info?.available_targets.length && <option value="">暂无可用 Agent</option>}
            {info?.available_targets.map(value => <option key={value} value={value}>{value}</option>)}
          </select></label>
          <label>标题<input value={title} disabled={spawning} onChange={e => setTitle(e.target.value)} placeholder="可选" /></label>
          <label>任务<textarea required rows={7} disabled={spawning} value={task} onChange={e => setTask(e.target.value)} placeholder="输入交给外部 Agent 的任务…" /></label>
          <label className="bridge-callback"><input type="checkbox" disabled={!session || spawning} checked={callback && !!session} onChange={e => setCallback(e.target.checked)} />完成后自动回写当前工作台会话</label>
          <div className="muted small bridge-session">{session ? `当前会话：${session.title}` : "未选择工作台会话，自动回写不可用"}</div>
          <button className="btn primary" disabled={spawning || !info || !target || !task.trim()}>{spawning ? "派发中…" : "🚀 反向新建外部会话"}</button>
        </form>
      </section>
    </div>
    <section className="card">
      <div className="section-heading"><h3>双向互控会话记录（Inbound ↔ Outbound）</h3><button className="btn sm" disabled={loading} onClick={() => void refresh()}>{loading ? "刷新中…" : "刷新"}</button></div>
      <div className="mode-tabs" role="group" aria-label="记录方向筛选">{([["all", "全部"], ["inbound", "外部连入 Inbound"], ["outbound", "反向派发 Outbound"]] as const).map(([id, label]) =>
        <button key={id} className={"btn sm " + (filter === id ? "active" : "")} aria-pressed={filter === id} onClick={() => setFilter(id)}>{label}</button>)}</div>
      <div className="bridge-links" aria-live="polite">{links.filter(link => filter === "all" || link.direction === filter).map(link =>
        <div className="bridge-link" key={link.id}>
          <div className="bridge-link-body"><div className="row wrap">
            <span className="chip">{link.direction === "inbound" ? "↙ 外部连入" : "↗ 反向派发"}</span><span className="muted small">{link.peer_kind}</span>
            <b>{link.title || link.id}</b><span className={"chip " + (link.status === "done" ? "ok" : link.status === "failed" ? "bad" : "warn")}>{link.status}</span>
          </div><div className="bridge-output muted small">{link.output_preview || link.prompt_preview || "等待输出…"}</div></div>
          {link.session_id && <button className="btn sm" disabled={!!opening} onClick={() => void openSession(link.session_id!)}>打开会话 ↗</button>}
        </div>)}
        {!links.some(link => filter === "all" || link.direction === filter) && <div className="empty">{loading ? "加载记录…" : "暂无桥接记录"}</div>}
      </div>
    </section>
  </div>;
}
