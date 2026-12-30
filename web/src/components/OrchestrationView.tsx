import { useEffect, useRef, useState } from "react";
import { api, del, post } from "../api";
import type { AgentInfo, ModelInfo, Session, ToastItem } from "../types";
import MarkdownView from "./MarkdownView";

type TeamAgent = {
  id: string;
  team_id: string;
  name: string;
  role_type: "master" | "worker";
  agent_id: string;
  persona: string;
  status: "idle" | "running" | "done" | "error";
  last_summary: string;
  created_at: string;
};

type TeamMessage = {
  id: number;
  team_id: string;
  from_node_id: string;
  from_name: string;
  to_node_id: string;
  to_name: string;
  kind: "user" | "dispatch" | "reply" | "report" | "command" | "system";
  content: string;
  created_at: string;
};

type TeamSummary = {
  id: string;
  title: string;
  work_dir: string;
  status: string;
  master_name: string;
  worker_count: number;
  message_count: number;
  running: boolean;
  created_at: string;
  updated_at: string;
};

type TeamDetail = {
  id: string;
  title: string;
  work_dir: string;
  status: string;
  running: boolean;
  agents: TeamAgent[];
  messages: TeamMessage[];
  created_at: string;
  updated_at: string;
};

type DraftAgent = { name: string; agent_id: string; persona: string };
type Draft = { title: string; work_dir: string; master: DraftAgent; workers: DraftAgent[] };

const FALLBACK_AGENTS = ["codex", "dsh", "claude", "opencode"];

const KIND_LABEL: Record<TeamMessage["kind"], string> = {
  user: "指令",
  dispatch: "派单",
  reply: "回复",
  report: "汇报",
  command: "命令",
  system: "系统",
};

const STATUS_LABEL: Record<TeamAgent["status"], string> = {
  idle: "待命",
  running: "执行中",
  done: "完成",
  error: "异常",
};

function emptyDraft(workDir: string): Draft {
  return {
    title: "",
    work_dir: workDir,
    master: { name: "主控", agent_id: "", persona: "" },
    workers: [{ name: "", agent_id: "", persona: "" }],
  };
}

function fmtTime(s: string): string {
  if (!s) return "";
  const d = new Date(s);
  if (Number.isNaN(d.getTime())) return s;
  return d.toLocaleTimeString("zh-CN", { hour12: false });
}

function AgentSelect({
  value,
  onChange,
  agents,
  models,
  listId,
}: {
  value: string;
  onChange: (v: string) => void;
  agents: AgentInfo[];
  models: ModelInfo[];
  listId: string;
}) {
  const knownIds = agents.length ? agents.map((a) => a.id) : FALLBACK_AGENTS;
  const isKnown = knownIds.includes(value);
  const [custom, setCustom] = useState(!isKnown && !!value);

  useEffect(() => {
    if (isKnown) setCustom(false);
  }, [isKnown]);

  return (
    <div className="team-agent-pick">
      <select
        value={custom || !isKnown ? "__custom__" : value}
        onChange={(e) => {
          if (e.target.value === "__custom__") {
            setCustom(true);
            onChange("");
          } else {
            setCustom(false);
            onChange(e.target.value);
          }
        }}
      >
        <option value="">选择 Agent…</option>
        {(agents.length ? agents : FALLBACK_AGENTS.map((id) => ({ id, label: id, available: true } as AgentInfo))).map((a) => (
          <option key={a.id} value={a.id}>
            {a.label}
            {a.available ? "" : "（未安装）"}
          </option>
        ))}
        <option value="__custom__">自定义 API / 模型…</option>
      </select>
      {(custom || !isKnown) && (
        <input
          list={listId}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder="Agent / 模型 ID"
        />
      )}
      {models.length > 0 && (
        <datalist id={listId}>
          {models.map((m) => (
            <option key={m.id} value={m.id}>
              {m.label}
            </option>
          ))}
        </datalist>
      )}
    </div>
  );
}

export default function OrchestrationView({
  session,
  models,
  notify,
}: {
  session: Session | null;
  models: ModelInfo[];
  notify: (text: string, type?: ToastItem["type"]) => void;
}) {
  const [agents, setAgents] = useState<AgentInfo[]>([]);
  const [detected, setDetected] = useState(0);
  const [teams, setTeams] = useState<TeamSummary[]>([]);
  const [activeId, setActiveId] = useState("");
  const [activeTeam, setActiveTeam] = useState<TeamDetail | null>(null);
  const [showCreate, setShowCreate] = useState(false);
  const [draft, setDraft] = useState<Draft>(() => emptyDraft(""));
  const [creating, setCreating] = useState(false);
  const [viewFilter, setViewFilter] = useState("all");
  const [target, setTarget] = useState("");
  const [maxRounds, setMaxRounds] = useState(2);
  const [content, setContent] = useState("");
  const [sending, setSending] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [addOpen, setAddOpen] = useState(false);
  const [addDraft, setAddDraft] = useState<DraftAgent>({ name: "", agent_id: "", persona: "" });
  const [adding, setAdding] = useState(false);
  const feedRef = useRef<HTMLDivElement | null>(null);

  const defaultWorkDir = session?.effective_work_dir || session?.work_dir || "";

  async function loadAgents(announce = false) {
    try {
      const r = await api<{ ok: boolean; agents: AgentInfo[]; detected?: number }>("/api/agents");
      const list = r.agents || [];
      setAgents(list);
      const n = typeof r.detected === "number" ? r.detected : list.filter((a) => a.available).length;
      setDetected(n);
      if (announce) notify(`已重新识别：${n} 个 Agent`, "ok");
    } catch (e: any) {
      notify("加载 Agent 失败：" + (e?.message || String(e)), "bad");
    }
  }

  async function loadTeams(selectId?: string) {
    try {
      const r = await api<{ ok: boolean; teams: TeamSummary[] }>("/api/teams");
      const list = r.teams || [];
      setTeams(list);
      const nextId = selectId ?? activeId ?? (list[0]?.id || "");
      if (nextId && list.some((t) => t.id === nextId)) {
        await openTeam(nextId);
      } else if (!nextId && list[0]) {
        await openTeam(list[0].id);
      } else if (!list.length) {
        setActiveId("");
        setActiveTeam(null);
      }
    } catch (e: any) {
      notify("加载协同组失败：" + (e?.message || String(e)), "bad");
    }
  }

  async function openTeam(id: string) {
    setActiveId(id);
    setViewFilter("all");
    setTarget("");
    setAddOpen(false);
    try {
      const r = await api<{ ok: boolean; team: TeamDetail }>(`/api/teams/${id}`);
      setActiveTeam(r.team);
    } catch (e: any) {
      notify("加载协同组失败：" + (e?.message || String(e)), "bad");
    }
  }

  useEffect(() => {
    loadAgents();
    loadTeams();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (showCreate && !draft.work_dir) {
      setDraft((d) => ({ ...d, work_dir: defaultWorkDir }));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [showCreate]);

  // Live polling while the active team is running.
  useEffect(() => {
    const id = activeTeam?.id;
    const running = activeTeam?.running;
    if (!id || !running) return;
    let cancelled = false;
    const timer = window.setInterval(async () => {
      try {
        const r = await api<{ ok: boolean; team: TeamDetail }>(`/api/teams/${id}`);
        if (cancelled) return;
        setActiveTeam(r.team);
        if (!r.team.running) {
          window.clearInterval(timer);
          setTeams((prev) =>
            prev.map((t) =>
              t.id === r.team.id
                ? { ...t, running: false, status: r.team.status, updated_at: r.team.updated_at }
                : t
            )
          );
        }
      } catch {
        /* transient poll errors are ignored */
      }
    }, 1500);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [activeTeam?.id, activeTeam?.running]);

  const messageCount = activeTeam?.messages.length ?? 0;
  useEffect(() => {
    const el = feedRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messageCount, viewFilter]);

  // Keep target pointing at a mounted agent.
  useEffect(() => {
    if (!activeTeam) return;
    if (target && !activeTeam.agents.some((a) => a.id === target && a.role_type === "worker")) {
      setTarget("");
    }
  }, [activeTeam, target]);

  function preset(name: string) {
    const avail = agents.filter((a) => a.available).map((a) => a.id);
    const usable = avail.length ? avail : FALLBACK_AGENTS;
    const used = new Set<string>();
    const pick = (preferred: string) => {
      if (usable.includes(preferred) && !used.has(preferred)) {
        used.add(preferred);
        return preferred;
      }
      const alt = usable.find((x) => !used.has(x)) || preferred;
      used.add(alt);
      return alt;
    };
    const m = pick(name === "codex-master" ? "codex" : "claude");
    const w1 = pick(name === "codex-master" ? "dsh" : "codex");
    const w2 = pick(name === "codex-master" ? "claude" : "dsh");
    setDraft((d) => ({
      title: name === "codex-master" ? "Codex 主控 × DSH 执行" : "Claude 主控 × Codex + DSH",
      work_dir: d.work_dir || defaultWorkDir,
      master: { name: "主控", agent_id: m, persona: "拆解任务、派单、汇总结果" },
      workers:
        name === "codex-master"
          ? [
              { name: "脏活执行手", agent_id: w1, persona: "执行具体改动与命令" },
              { name: "审阅核验", agent_id: w2, persona: "审阅产出并核验" },
            ]
          : [
              { name: "编码手", agent_id: w1, persona: "编码实现" },
              { name: "批处理手", agent_id: w2, persona: "批处理与数据任务" },
            ],
    }));
    setShowCreate(true);
  }

  async function createTeam() {
    if (!draft.master.name.trim() || !draft.master.agent_id.trim()) {
      notify("请填写主智能体名称与 Agent", "warn");
      return;
    }
    const workers = draft.workers
      .filter((w) => w.name.trim() && w.agent_id.trim())
      .map((w) => ({ name: w.name.trim(), agent_id: w.agent_id.trim(), persona: w.persona.trim() }));
    setCreating(true);
    try {
      const r = await post<{ ok: boolean; team: TeamDetail }>("/api/teams", {
        title: draft.title.trim() || undefined,
        work_dir: draft.work_dir.trim() || undefined,
        master: {
          name: draft.master.name.trim(),
          agent_id: draft.master.agent_id.trim(),
          persona: draft.master.persona.trim(),
        },
        workers,
      });
      setShowCreate(false);
      setDraft(emptyDraft(defaultWorkDir));
      setActiveId(r.team.id);
      setActiveTeam(r.team);
      setViewFilter("all");
      setTarget("");
      await loadTeams(r.team.id);
      notify("协同组已创建", "ok");
    } catch (e: any) {
      notify("创建失败：" + (e?.message || String(e)), "bad");
    } finally {
      setCreating(false);
    }
  }

  async function removeTeam(id: string) {
    try {
      await del<{ ok: boolean }>(`/api/teams/${id}`);
      if (activeId === id) {
        setActiveId("");
        setActiveTeam(null);
      }
      const r = await api<{ ok: boolean; teams: TeamSummary[] }>("/api/teams");
      const list = r.teams || [];
      setTeams(list);
      if (activeId === id || !activeTeam) {
        if (list[0]) await openTeam(list[0].id);
      }
    } catch (e: any) {
      notify("删除失败：" + (e?.message || String(e)), "bad");
    }
  }

  async function addWorker() {
    if (!activeTeam) return;
    if (!addDraft.name.trim() || !addDraft.agent_id.trim()) {
      notify("请填写子智能体名称与 Agent", "warn");
      return;
    }
    setAdding(true);
    try {
      const r = await post<{ ok: boolean; agent: TeamAgent }>(`/api/teams/${activeTeam.id}/agents`, {
        name: addDraft.name.trim(),
        agent_id: addDraft.agent_id.trim(),
        role_type: "worker",
        persona: addDraft.persona.trim(),
      });
      setActiveTeam((t) => (t ? { ...t, agents: [...t.agents, r.agent] } : t));
      setAddDraft({ name: "", agent_id: "", persona: "" });
      setAddOpen(false);
      notify("已挂载子智能体", "ok");
    } catch (e: any) {
      notify("挂载失败：" + (e?.message || String(e)), "bad");
    } finally {
      setAdding(false);
    }
  }

  async function removeWorker(nodeId: string) {
    if (!activeTeam) return;
    try {
      await del<{ ok: boolean }>(`/api/teams/${activeTeam.id}/agents/${nodeId}`);
      setActiveTeam((t) => (t ? { ...t, agents: t.agents.filter((a) => a.id !== nodeId) } : t));
      if (target === nodeId) setTarget("");
      if (viewFilter === nodeId) setViewFilter("all");
    } catch (e: any) {
      notify("移除失败：" + (e?.message || String(e)), "bad");
    }
  }

  async function send() {
    if (!activeTeam) return;
    const text = content.trim();
    if (!text) {
      notify("请输入指令", "warn");
      return;
    }
    setSending(true);
    try {
      const r = await post<{ ok: boolean; team: TeamDetail }>(`/api/teams/${activeTeam.id}/send`, {
        content: text,
        target_node_id: target || undefined,
        max_rounds: maxRounds,
      });
      setContent("");
      setActiveTeam(r.team);
      setTeams((prev) =>
        prev.map((t) =>
          t.id === r.team.id ? { ...t, running: r.team.running, status: r.team.status, message_count: r.team.messages.length } : t
        )
      );
    } catch (e: any) {
      notify("发送失败：" + (e?.message || String(e)), "bad");
    } finally {
      setSending(false);
    }
  }

  async function stop() {
    if (!activeTeam) return;
    setStopping(true);
    try {
      await post<{ ok: boolean }>(`/api/teams/${activeTeam.id}/stop`);
      const r = await api<{ ok: boolean; team: TeamDetail }>(`/api/teams/${activeTeam.id}`);
      setActiveTeam(r.team);
      notify("已停止协同", "info");
    } catch (e: any) {
      notify("停止失败：" + (e?.message || String(e)), "bad");
    } finally {
      setStopping(false);
    }
  }

  function filterTarget(nodeId: string) {
    setViewFilter((v) => (v === nodeId ? "all" : nodeId));
  }

  const master = activeTeam?.agents.find((a) => a.role_type === "master") || null;
  const workers = (activeTeam?.agents || []).filter((a) => a.role_type === "worker");
  const orderedAgents = master ? [master, ...workers] : workers;
  const messages = (activeTeam?.messages || []).filter((m) =>
    viewFilter === "all"
      ? true
      : m.from_node_id === viewFilter || m.to_node_id === viewFilter
  );

  return (
    <div className="page team-page">
      <div className="page-head">
        <h2>主从智能体协同</h2>
        <div className="row">
          <button className="btn" onClick={() => setShowCreate((v) => !v)}>
            ＋ 新建协同组
          </button>
          <button className="btn" onClick={() => loadAgents(true)}>
            重新识别 Agent
          </button>
          <span className="chip">已识别 {detected} 个 Agent</span>
        </div>
      </div>

      {showCreate && (
        <div className="card team-create">
          <div className="team-presets">
            <button className="chip-btn" onClick={() => preset("codex-master")}>
              Codex 主控 + DSH 脏活执行
            </button>
            <button className="chip-btn" onClick={() => preset("claude-master")}>
              Claude 主控 + Codex 编码 + DSH 批处理
            </button>
          </div>

          <div className="team-form-grid">
            <label>
              协同组名称
              <input
                value={draft.title}
                onChange={(e) => setDraft((d) => ({ ...d, title: e.target.value }))}
                placeholder="例如：后端重构小组"
              />
            </label>
            <label>
              工作区目录
              <input
                value={draft.work_dir}
                onChange={(e) => setDraft((d) => ({ ...d, work_dir: e.target.value }))}
                placeholder="默认当前会话工作区"
              />
            </label>
          </div>

          <div className="team-form-grid team-master-row">
            <label>
              主智能体名称
              <input
                value={draft.master.name}
                onChange={(e) =>
                  setDraft((d) => ({ ...d, master: { ...d.master, name: e.target.value } }))
                }
                placeholder="主控"
              />
            </label>
            <label>
              Agent
              <AgentSelect
                value={draft.master.agent_id}
                onChange={(v) => setDraft((d) => ({ ...d, master: { ...d.master, agent_id: v } }))}
                agents={agents}
                models={models}
                listId="team-master-models"
              />
            </label>
            <label>
              职责
              <input
                value={draft.master.persona}
                onChange={(e) =>
                  setDraft((d) => ({ ...d, master: { ...d.master, persona: e.target.value } }))
                }
                placeholder="拆解、派单、汇总"
              />
            </label>
          </div>

          <div className="team-sub-title">子智能体</div>
          {draft.workers.map((w, i) => (
            <div key={i} className="team-form-grid team-worker-row">
              <label>
                名称
                <input
                  value={w.name}
                  onChange={(e) =>
                    setDraft((d) => ({
                      ...d,
                      workers: d.workers.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)),
                    }))
                  }
                  placeholder="例如：脏活执行手"
                />
              </label>
              <label>
                Agent
                <AgentSelect
                  value={w.agent_id}
                  onChange={(v) =>
                    setDraft((d) => ({
                      ...d,
                      workers: d.workers.map((x, j) => (j === i ? { ...x, agent_id: v } : x)),
                    }))
                  }
                  agents={agents}
                  models={models}
                  listId={`team-worker-models-${i}`}
                />
              </label>
              <label>
                职责
                <input
                  value={w.persona}
                  onChange={(e) =>
                    setDraft((d) => ({
                      ...d,
                      workers: d.workers.map((x, j) => (j === i ? { ...x, persona: e.target.value } : x)),
                    }))
                  }
                  placeholder="职责"
                />
              </label>
              <button
                className="btn sm danger team-row-del"
                title="删除该子智能体"
                onClick={() =>
                  setDraft((d) => ({ ...d, workers: d.workers.filter((_, j) => j !== i) }))
                }
              >
                ×
              </button>
            </div>
          ))}

          <div className="row team-create-actions">
            <button
              className="link-btn"
              onClick={() =>
                setDraft((d) => ({
                  ...d,
                  workers: [...d.workers, { name: "", agent_id: "", persona: "" }],
                }))
              }
            >
              ＋ 添加子智能体
            </button>
            <span style={{ flex: 1 }} />
            <button className="btn" onClick={() => setShowCreate(false)}>
              取消
            </button>
            <button className="btn primary" onClick={createTeam} disabled={creating}>
              {creating ? "创建中…" : "创建协同组"}
            </button>
          </div>
        </div>
      )}

      <div className="team-layout">
        {/* Left rail: teams + topology */}
        <aside className="team-rail">
          <div className="team-panel">
            <div className="team-panel-head">协同组</div>
            {teams.length === 0 && <div className="team-empty">暂无协同组</div>}
            <div className="team-list">
              {teams.map((t) => (
                <div
                  key={t.id}
                  className={"team-list-item" + (t.id === activeId ? " active" : "")}
                  onClick={() => openTeam(t.id)}
                >
                  <span className={"team-dot" + (t.running ? " running" : "")} />
                  <div className="team-list-main">
                    <div className="team-list-title">{t.title || "未命名协同组"}</div>
                    <div className="team-list-meta">
                      {t.master_name || "主控"} · {t.worker_count} 子 · {t.message_count} 消息
                    </div>
                  </div>
                  <button
                    className="team-x"
                    title="删除协同组"
                    onClick={(e) => {
                      e.stopPropagation();
                      removeTeam(t.id);
                    }}
                  >
                    ×
                  </button>
                </div>
              ))}
            </div>
          </div>

          {activeTeam && (
            <div className="team-panel">
              <div className="team-panel-head">主从拓扑</div>
              {master && (
                <div
                  className={"team-node team-node-master" + (viewFilter === master.id ? " on" : "")}
                  onClick={() => filterTarget(master.id)}
                >
                  <div className="team-node-top">
                    <span className="team-badge master">👑 主控</span>
                    <span className="team-cli">{master.agent_id}</span>
                    <span className={"team-status " + master.status}>{STATUS_LABEL[master.status] || master.status}</span>
                  </div>
                  <div className="team-node-name">{master.name}</div>
                  {master.persona && <div className="team-node-persona">{master.persona}</div>}
                </div>
              )}

              <div className="team-branch">
                {workers.map((w) => (
                  <div
                    key={w.id}
                    className={"team-node team-node-worker" + (viewFilter === w.id ? " on" : "") + (target === w.id ? " targeted" : "")}
                    onClick={() => filterTarget(w.id)}
                  >
                    <div className="team-node-top">
                      <span className="team-badge worker">⚙ 子智能体</span>
                      <span className="team-cli">{w.agent_id}</span>
                      <span className={"team-status " + w.status}>{STATUS_LABEL[w.status] || w.status}</span>
                    </div>
                    <div className="team-node-row">
                      <span className="team-node-name">{w.name}</span>
                      <span className="team-node-actions">
                        <button
                          className={"chip-btn" + (target === w.id ? " on" : "")}
                          title="将指令直接派给该子智能体"
                          onClick={(e) => {
                            e.stopPropagation();
                            setTarget(w.id);
                          }}
                        >
                          派单
                        </button>
                        <button
                          className="team-x"
                          title="移除子智能体"
                          onClick={(e) => {
                            e.stopPropagation();
                            removeWorker(w.id);
                          }}
                        >
                          ×
                        </button>
                      </span>
                    </div>
                    {w.persona && <div className="team-node-persona">{w.persona}</div>}
                  </div>
                ))}
              </div>

              {addOpen ? (
                <div className="team-add-form">
                  <input
                    value={addDraft.name}
                    onChange={(e) => setAddDraft((d) => ({ ...d, name: e.target.value }))}
                    placeholder="名称"
                  />
                  <AgentSelect
                    value={addDraft.agent_id}
                    onChange={(v) => setAddDraft((d) => ({ ...d, agent_id: v }))}
                    agents={agents}
                    models={models}
                    listId="team-add-models"
                  />
                  <input
                    value={addDraft.persona}
                    onChange={(e) => setAddDraft((d) => ({ ...d, persona: e.target.value }))}
                    placeholder="职责"
                  />
                  <div className="row">
                    <button className="btn sm primary" onClick={addWorker} disabled={adding}>
                      {adding ? "挂载中…" : "挂载"}
                    </button>
                    <button className="btn sm" onClick={() => setAddOpen(false)}>
                      取消
                    </button>
                  </div>
                </div>
              ) : (
                <button
                  className="chip-btn team-add-toggle"
                  onClick={() => setAddOpen(true)}
                >
                  ＋ 挂载子智能体
                </button>
              )}
            </div>
          )}
        </aside>

        {/* Main area: shared bus + composer */}
        <section className="team-main">
          {!activeTeam ? (
            <div className="team-panel team-blank">
              <div className="team-empty">选择或新建一个协同组</div>
            </div>
          ) : (
            <>
              <div className="team-toolbar">
                <div className="team-filters">
                  <button
                    className={"chip-btn" + (viewFilter === "all" ? " on" : "")}
                    onClick={() => setViewFilter("all")}
                  >
                    🌐 全部互通记录
                  </button>
                  {orderedAgents.map((a) => (
                    <button
                      key={a.id}
                      className={"chip-btn" + (viewFilter === a.id ? " on" : "")}
                      onClick={() => filterTarget(a.id)}
                    >
                      {a.role_type === "master" ? "👑" : "⚙"} {a.name}
                    </button>
                  ))}
                </div>
                {activeTeam.running && (
                  <div className="team-live">
                    <span className="team-live-pill">● 协同运行中…</span>
                    <button className="btn sm danger" onClick={stop} disabled={stopping}>
                      停止
                    </button>
                  </div>
                )}
              </div>

              <div className="team-feed" ref={feedRef}>
                {messages.length === 0 && <div className="team-empty">暂无消息</div>}
                {messages.map((m) => {
                  const from = m.from_name || (m.kind === "user" ? "你" : "系统");
                  const to = m.to_name || (m.kind === "user" ? master?.name || "主控" : "");
                  const arrow = m.kind === "dispatch" ? "⇢" : m.kind === "system" ? "·" : "→";
                  return (
                    <div key={m.id} className={"team-msg team-msg-" + m.kind}>
                      <div className="team-msg-head">
                        <span className="team-route">
                          {from} {arrow} {to}
                        </span>
                        {m.kind !== "reply" && (
                          <span className={"team-kind team-kind-" + m.kind}>{KIND_LABEL[m.kind] || m.kind}</span>
                        )}
                        <span className="team-time">{fmtTime(m.created_at)}</span>
                      </div>
                      <div className="team-msg-body">
                        <MarkdownView text={m.content} />
                      </div>
                    </div>
                  );
                })}
              </div>

              <div className="team-composer">
                <div className="team-composer-row">
                  <select
                    value={target}
                    onChange={(e) => setTarget(e.target.value)}
                    disabled={activeTeam.running}
                  >
                    <option value="">发给主智能体（自动拆解并派单）</option>
                    {workers.map((w) => (
                      <option key={w.id} value={w.id}>
                        直接指派给：{w.name}
                      </option>
                    ))}
                  </select>
                  <select
                    value={maxRounds}
                    onChange={(e) => setMaxRounds(Number(e.target.value))}
                    disabled={activeTeam.running}
                  >
                    <option value={1}>自动派单轮次：1 轮</option>
                    <option value={2}>自动派单轮次：2 轮</option>
                    <option value={3}>自动派单轮次：3 轮</option>
                  </select>
                </div>
                <div className="team-composer-row">
                  <textarea
                    rows={2}
                    value={content}
                    onChange={(e) => setContent(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && !e.shiftKey) {
                        e.preventDefault();
                        if (!sending && !activeTeam.running) send();
                      }
                    }}
                    disabled={activeTeam.running}
                    placeholder={activeTeam.running ? "协同运行中…" : "输入指令，Enter 发送，Shift+Enter 换行"}
                  />
                  <button
                    className="btn primary team-send"
                    onClick={send}
                    disabled={sending || activeTeam.running || !content.trim()}
                  >
                    {activeTeam.running ? "运行中…" : sending ? "发送中…" : "发送指令"}
                  </button>
                </div>
              </div>
            </>
          )}
        </section>
      </div>
    </div>
  );
}
