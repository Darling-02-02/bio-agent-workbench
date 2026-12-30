import { useEffect, useMemo, useState } from "react";
import { api, del, post } from "../api";
import type { Session, SopBlueprint, SopJob, SopProject, SshHost, ToastItem } from "../types";

type SopForm = {
  name: string;
  ssh_host_id: string;
  sop_template: string;
  remote_root: string;
  isolation_mode: string;
  env_spec: string;
  max_mem_gb: number;
  max_threads: number;
  max_pull_mb: number;
  local_work_dir: string;
};

type PullResult = {
  ok: boolean;
  pulled: string[];
  skipped: { name: string; reason: string }[];
  local_dir: string;
};

const ISOLATION_MODES: { id: string; label: string }[] = [
  { id: "conda", label: "conda · 独立前缀环境" },
  { id: "singularity", label: "singularity · 只读镜像" },
  { id: "docker", label: "docker · 资源限额容器" },
  { id: "uv", label: "uv · 轻量 Python 隔离" },
];

function blankForm(blueprints: SopBlueprint[], hosts: SshHost[], session: Session | null): SopForm {
  const bp = blueprints[0];
  return {
    name: "",
    ssh_host_id: hosts[0]?.id || "",
    sop_template: bp?.id || "",
    remote_root: "",
    isolation_mode: "conda",
    env_spec: bp?.default_env || "",
    max_mem_gb: 32,
    max_threads: 8,
    max_pull_mb: 50,
    local_work_dir: session?.effective_work_dir || session?.work_dir || "",
  };
}

function jobStatusClass(status: string) {
  const s = (status || "").toLowerCase();
  if (s === "done" || s === "succeeded" || s === "success" || s === "completed") return "ok";
  if (s === "failed" || s === "error" || s === "cancelled" || s === "timeout") return "bad";
  if (s === "running" || s === "queued" || s === "pending" || s === "submitted") return "warn";
  return "";
}

function jobLog(job: SopJob) {
  const raw =
    (typeof job.log_tail === "string" && job.log_tail) ||
    (typeof job.log === "string" && job.log) ||
    [job.stdout, job.stderr].filter((x): x is string => typeof x === "string" && !!x).join("\n");
  return raw.length > 4000 ? raw.slice(-4000) : raw;
}

function toWorkspacePath(localDir: string, name: string, session: Session | null) {
  const norm = (s: string) => s.replace(/\\/g, "/").replace(/\/+$/, "");
  const trimmed = norm(name);
  const isAbs = /^([A-Za-z]:)?\//.test(trimmed);
  const full = isAbs ? trimmed : norm(localDir) + "/" + trimmed;
  const ws = norm(session?.effective_work_dir || session?.work_dir || "");
  if (ws && full.toLowerCase().startsWith(ws.toLowerCase() + "/")) return full.slice(ws.length + 1);
  return full;
}

export default function SopSandboxPanel({
  session,
  sendToChat,
  notify,
}: {
  session: Session | null;
  sendToChat: (prompt: string, attachments?: string[]) => void;
  notify: (text: string, type?: ToastItem["type"]) => void;
}) {
  const [blueprints, setBlueprints] = useState<SopBlueprint[]>([]);
  const [projects, setProjects] = useState<SopProject[]>([]);
  const [hosts, setHosts] = useState<SshHost[]>([]);
  const [projectId, setProjectId] = useState("");
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState<SopForm>(() => blankForm([], [], null));
  const [jobs, setJobs] = useState<SopJob[]>([]);
  const [busy, setBusy] = useState("");
  const [initOut, setInitOut] = useState("");
  const [uploadPath, setUploadPath] = useState("");
  const [stage, setStage] = useState("");
  const [command, setCommand] = useState("");
  const [lastPull, setLastPull] = useState<PullResult | null>(null);

  const selected = useMemo(() => projects.find((p) => p.id === projectId) || null, [projects, projectId]);
  const selectedBlueprint = useMemo(
    () => blueprints.find((b) => b.id === (selected?.sop_template || form.sop_template)) || null,
    [blueprints, selected?.sop_template, form.sop_template]
  );

  async function load() {
    let nextBlueprints: SopBlueprint[] = [];
    let nextHosts: SshHost[] = [];
    let nextProjects: SopProject[] = [];
    try {
      const r = await api<{ blueprints: SopBlueprint[] }>("/api/sop/blueprints");
      nextBlueprints = r.blueprints || [];
      setBlueprints(nextBlueprints);
    } catch {
      /* 蓝图接口未就绪时保持空列表 */
    }
    try {
      const r = await api<{ hosts: SshHost[] }>("/api/ssh/hosts");
      nextHosts = r.hosts || [];
      setHosts(nextHosts);
    } catch {
      /* ignore */
    }
    try {
      const r = await api<{ projects: SopProject[] }>("/api/sop/projects");
      nextProjects = r.projects || [];
      setProjects(nextProjects);
    } catch (e: any) {
      notify("加载 SOP 项目失败：" + (e?.message || String(e)), "bad");
    }
    setProjectId((cur) => (nextProjects.some((p) => p.id === cur) ? cur : nextProjects[0]?.id || ""));
    setCreating((cur) => (nextProjects.length === 0 ? true : cur));
    setForm((prev) => (prev.name || prev.remote_root ? prev : blankForm(nextBlueprints, nextHosts, session)));
  }

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!projectId) {
      setJobs([]);
      return;
    }
    void loadJobs(projectId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId]);

  useEffect(() => {
    const bp = blueprints.find((b) => b.id === selected?.sop_template);
    setStage(bp?.name || "");
    setCommand(bp?.sample_command || "");
    setInitOut("");
    setLastPull(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected?.id, blueprints]);

  async function act(key: string, fn: () => Promise<void>) {
    setBusy(key);
    try {
      await fn();
    } catch (e: any) {
      notify(e?.message || String(e), "bad");
    } finally {
      setBusy("");
    }
  }

  async function loadJobs(id = projectId) {
    if (!id) return;
    const r = await api<{ jobs: SopJob[] }>(`/api/sop/projects/${encodeURIComponent(id)}/jobs`);
    setJobs(r.jobs || []);
  }

  function startCreate() {
    setCreating(true);
    setProjectId("");
    setForm(blankForm(blueprints, hosts, session));
    const bp = blueprints[0];
    setStage(bp?.name || "");
    setCommand(bp?.sample_command || "");
  }

  function selectBlueprint(id: string) {
    const bp = blueprints.find((b) => b.id === id);
    setForm((f) => ({ ...f, sop_template: id, env_spec: bp?.default_env || f.env_spec }));
    if (bp) {
      setStage(bp.name);
      setCommand(bp.sample_command);
    }
  }

  async function createProject() {
    if (!form.name.trim()) return notify("请填写项目名称", "warn");
    if (!form.ssh_host_id) return notify("请选择绑定的 SSH 主机", "warn");
    if (!form.sop_template) return notify("请选择 SOP 蓝图", "warn");
    if (!form.remote_root.trim()) return notify("请填写远端固定根目录", "warn");
    if (!form.env_spec.trim()) return notify("请填写锁定环境名 / 镜像", "warn");
    await act("create", async () => {
      const r = await post<{ ok: boolean; project: SopProject }>("/api/sop/projects", {
        name: form.name.trim(),
        ssh_host_id: form.ssh_host_id,
        remote_root: form.remote_root.trim(),
        local_work_dir: form.local_work_dir.trim() || undefined,
        sop_template: form.sop_template,
        isolation_mode: form.isolation_mode,
        env_spec: form.env_spec.trim(),
        max_mem_gb: Number(form.max_mem_gb) || 32,
        max_threads: Number(form.max_threads) || 8,
        max_pull_mb: Number(form.max_pull_mb) || 50,
      });
      setProjects((prev) => [r.project, ...prev.filter((p) => p.id !== r.project.id)]);
      setProjectId(r.project.id);
      setCreating(false);
      notify(`SOP 沙箱已锁定：${r.project.name}`, "ok");
      await loadJobs(r.project.id);
    });
  }

  async function removeProject(p: SopProject) {
    if (!window.confirm(`删除 SOP 沙箱「${p.name}」？远端已生成的文件不会被自动清理。`)) return;
    await act("delete", async () => {
      await del(`/api/sop/projects/${encodeURIComponent(p.id)}`);
      const rest = projects.filter((x) => x.id !== p.id);
      setProjects(rest);
      if (projectId === p.id) setProjectId(rest[0]?.id || "");
      if (!rest.length) startCreate();
      notify("SOP 沙箱已删除");
    });
  }

  async function initSandbox() {
    if (!selected) return;
    await act("init", async () => {
      const r = await post<{ ok: boolean; stdout: string; stderr: string }>(
        `/api/sop/projects/${encodeURIComponent(selected.id)}/init`,
        {}
      );
      setInitOut(`[初始化${r.ok ? "完成" : "失败"}]\n${r.stdout || ""}${r.stderr ? "\n[stderr]\n" + r.stderr : ""}`);
      notify(r.ok ? "5 目录沙箱已初始化" : "初始化未完全成功，请查看日志", r.ok ? "ok" : "bad");
    });
  }

  async function syncUp() {
    if (!selected) return;
    const localPath = uploadPath.trim();
    if (!localPath) return notify("请输入当前工作区内的相对路径", "warn");
    await act("sync", async () => {
      const r = await post<{ ok: boolean; remote_path: string }>(
        `/api/sop/projects/${encodeURIComponent(selected.id)}/sync-up`,
        { session_id: session?.id, local_path: localPath }
      );
      notify(`已上传至：${r.remote_path}`, "ok");
      setUploadPath("");
    });
  }

  async function submitJob() {
    if (!selected) return;
    if (!stage.trim()) return notify("请填写阶段名称", "warn");
    if (!command.trim()) return notify("请填写要执行的命令", "warn");
    await act("submit", async () => {
      const r = await post<{ ok: boolean; job: SopJob }>(
        `/api/sop/projects/${encodeURIComponent(selected.id)}/submit`,
        { stage: stage.trim(), command: command.trim() }
      );
      setJobs((prev) => [r.job, ...prev.filter((j) => j.id !== r.job.id)]);
      notify(`后台任务已提交：${r.job.stage || stage.trim()}`, "ok");
    });
  }

  async function pollJob(job: SopJob) {
    await act("poll:" + job.id, async () => {
      const r = await post<{ ok: boolean; job: SopJob }>(`/api/sop/jobs/${encodeURIComponent(job.id)}/poll`, {});
      setJobs((prev) => prev.map((j) => (j.id === r.job.id ? r.job : j)));
      notify(`任务 ${r.job.stage || r.job.id}：${r.job.status}`, jobStatusClass(r.job.status) === "bad" ? "bad" : "ok");
    });
  }

  async function pullDeliverables() {
    if (!selected) return;
    await act("pull", async () => {
      const r = await post<PullResult>(
        `/api/sop/projects/${encodeURIComponent(selected.id)}/pull-deliverables`,
        { session_id: session?.id }
      );
      setLastPull(r);
      const skipped = r.skipped?.length ? `，跳过 ${r.skipped.length} 个` : "";
      notify(`已拉取 ${r.pulled?.length || 0} 个交付文件${skipped}`, r.ok ? "ok" : "bad");
    });
  }

  function sendResultsToChat() {
    if (!selected) return;
    const pulled = lastPull?.pulled || [];
    if (!pulled.length) {
      notify("请先点击「一键拉取 03_deliverables」", "warn");
      return;
    }
    const localDir = lastPull?.local_dir || "";
    const attachments = pulled.slice(0, 20).map((p) => toWorkspacePath(localDir, p, session));
    const listing = attachments.map((p) => `- ${p}`).join("\n");
    const prompt =
      `标准化 SOP 沙箱「${selected.name}」的 03_deliverables 已拉取到本机${localDir ? `（${localDir}）` : ""}。\n` +
      `交付文件：\n${listing}\n\n` +
      `请直接读取这些结果文件，选择合适的图表（如火山图 / 热图 / 富集气泡图 / PCA 等）在本机完成绘制与解读，并说明坐标、分组和统计含义。`;
    sendToChat(prompt, attachments);
  }

  const hostName = (id: string) => hosts.find((h) => h.id === id)?.name || id || "未绑定";
  const blueprintName = (id: string) => blueprints.find((b) => b.id === id)?.name || id || "自定义";

  return (
    <div className="sop-panel">
      <div className="workspace-grid">
        <aside className="card sop-list">
          <div className="section-heading">
            <h3>锁定项目</h3>
            <button className="btn sm" disabled={!!busy} onClick={() => void act("load", load)}>
              刷新
            </button>
          </div>
          <button className={"btn sm full-width sop-new-btn" + (creating ? " active" : "")} disabled={!!busy} onClick={startCreate}>
            ＋ 新建 SOP 沙箱
          </button>

          {projects.map((p) => (
            <div key={p.id} className={"host-card " + (projectId === p.id ? "selected" : "")}>
              <button
                className="host-select"
                disabled={!!busy}
                onClick={() => {
                  setProjectId(p.id);
                  setCreating(false);
                }}
              >
                <b>{p.name}</b>
                <span className="chip">{blueprintName(p.sop_template)}</span>
                <small>{hostName(p.ssh_host_id)} · {p.remote_root}</small>
                <small>{p.isolation_mode} · {p.env_spec}</small>
              </button>
              <div className="row wrap">
                <span className="chip">RAM ≤ {p.max_mem_gb}G</span>
                <span className="chip">CPU ≤ {p.max_threads}</span>
                <span className="chip">单文件 ≤ {p.max_pull_mb}MB</span>
                <button className="btn sm danger" disabled={!!busy} onClick={() => removeProject(p)}>
                  删除
                </button>
              </div>
            </div>
          ))}
          {!projects.length && !creating && <div className="empty">还没有锁定的 SOP 沙箱。</div>}

          {(creating || !projects.length) && (
            <details open className="sop-create">
              <summary>新建 SOP 沙箱</summary>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  void createProject();
                }}
              >
                <label>
                  项目名称
                  <input
                    value={form.name}
                    onChange={(e) => setForm({ ...form, name: e.target.value })}
                    placeholder="如：rnaseq_01"
                  />
                </label>
                <label>
                  绑定 SSH 主机
                  <select value={form.ssh_host_id} onChange={(e) => setForm({ ...form, ssh_host_id: e.target.value })}>
                    <option value="">选择主机…</option>
                    {hosts.map((h) => (
                      <option key={h.id} value={h.id}>
                        {h.name} · {h.username ? h.username + "@" : ""}{h.host}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  SOP 蓝图
                  <select value={form.sop_template} onChange={(e) => selectBlueprint(e.target.value)}>
                    <option value="">选择蓝图…</option>
                    {blueprints.map((b) => (
                      <option key={b.id} value={b.id}>
                        {b.name}
                      </option>
                    ))}
                  </select>
                  {selectedBlueprint?.description && (
                    <small className="muted sop-hint">{selectedBlueprint.description}</small>
                  )}
                  {!!selectedBlueprint?.deliverables?.length && (
                    <small className="muted sop-hint">交付：{selectedBlueprint.deliverables.join(" / ")}</small>
                  )}
                </label>
                <label>
                  远端固定根目录
                  <input
                    className="mono"
                    value={form.remote_root}
                    onChange={(e) => setForm({ ...form, remote_root: e.target.value })}
                    placeholder="/home/<user>/bio_projects/rnaseq_01"
                  />
                </label>
                <div className="form-grid" style={{ gap: 8 }}>
                  <label>
                    隔离载体
                    <select value={form.isolation_mode} onChange={(e) => setForm({ ...form, isolation_mode: e.target.value })}>
                      {ISOLATION_MODES.map((m) => (
                        <option key={m.id} value={m.id}>
                          {m.label}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    锁定环境名 / 镜像（env_spec）
                    <input
                      className="mono"
                      value={form.env_spec}
                      onChange={(e) => setForm({ ...form, env_spec: e.target.value })}
                      placeholder="如：sop-rnaseq / quay.io/…"
                    />
                  </label>
                </div>
                <div className="form-grid" style={{ gap: 8 }}>
                  <label>
                    内存上限 GB
                    <input
                      type="number"
                      min={1}
                      value={form.max_mem_gb}
                      onChange={(e) => setForm({ ...form, max_mem_gb: Number(e.target.value) })}
                    />
                  </label>
                  <label>
                    线程上限
                    <input
                      type="number"
                      min={1}
                      value={form.max_threads}
                      onChange={(e) => setForm({ ...form, max_threads: Number(e.target.value) })}
                    />
                  </label>
                  <label>
                    拉取单文件上限 MB
                    <input
                      type="number"
                      min={1}
                      value={form.max_pull_mb}
                      onChange={(e) => setForm({ ...form, max_pull_mb: Number(e.target.value) })}
                    />
                  </label>
                </div>
                <label>
                  本机同步目录
                  <input
                    className="mono"
                    value={form.local_work_dir}
                    onChange={(e) => setForm({ ...form, local_work_dir: e.target.value })}
                    placeholder="默认当前会话工作区"
                  />
                </label>
                <div className="row">
                  <button className="btn primary" disabled={!!busy}>
                    {busy === "create" ? "锁定中…" : "锁定并创建沙箱"}
                  </button>
                  {!!projects.length && (
                    <button
                      type="button"
                      className="btn"
                      onClick={() => {
                        setCreating(false);
                        setProjectId(projects[0].id);
                      }}
                    >
                      取消
                    </button>
                  )}
                </div>
              </form>
            </details>
          )}
        </aside>

        <div className="workspace-detail">
          {selected ? (
            <>
              <section className="card">
                <div className="section-heading">
                  <div>
                    <h3>{selected.name}</h3>
                    <span className="muted">
                      {hostName(selected.ssh_host_id)} · <code>{selected.remote_root}</code>
                    </span>
                  </div>
                  <div className="row wrap">
                    <span className="chip ok">单环境锁定</span>
                    <span className="chip warn">RAM ≤ {selected.max_mem_gb}G</span>
                    <span className="chip warn">CPU ≤ {selected.max_threads}</span>
                    <span className="chip">串行防刷盘</span>
                  </div>
                </div>

                <div className="row wrap sop-actions">
                  <button className="btn primary" disabled={!!busy} onClick={initSandbox}>
                    {busy === "init" ? "初始化中…" : "初始化 5 目录沙箱"}
                  </button>
                  <button className="btn" disabled={!!busy} onClick={pullDeliverables}>
                    {busy === "pull" ? "拉取中…" : "一键拉取 03_deliverables"}
                  </button>
                  <button className="btn" disabled={!!busy || !(lastPull?.pulled?.length)} onClick={sendResultsToChat}>
                    带结果去对话出图 →
                  </button>
                </div>

                {initOut && <pre className="log-box sop-log">{initOut}</pre>}

                {lastPull && (
                  <div className="banner sop-pull-summary">
                    <b>已拉取 {lastPull.pulled?.length || 0} 个文件</b>
                    {lastPull.local_dir && <span className="mono"> · {lastPull.local_dir}</span>}
                    {!!lastPull.pulled?.length && (
                      <div className="row wrap" style={{ marginTop: 6 }}>
                        {lastPull.pulled.map((p) => (
                          <span className="chip ok" key={p}>
                            {p}
                          </span>
                        ))}
                      </div>
                    )}
                    {!!lastPull.skipped?.length && (
                      <div className="sop-skipped">
                        {lastPull.skipped.map((s) => (
                          <small key={s.name} className="muted">
                            跳过 {s.name}：{s.reason}
                          </small>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </section>

              <section className="card">
                <h3>受控上传 → 00_raw/</h3>
                <div className="row">
                  <input
                    className="grow mono"
                    value={uploadPath}
                    onChange={(e) => setUploadPath(e.target.value)}
                    placeholder="当前工作区内的相对路径，如 data/sample.fastq.gz"
                    onKeyDown={(e) => {
                      if (e.key === "Enter") {
                        e.preventDefault();
                        void syncUp();
                      }
                    }}
                  />
                  <button className="btn primary" disabled={!!busy || !uploadPath.trim()} onClick={syncUp}>
                    {busy === "sync" ? "上传中…" : "上传至 00_raw/"}
                  </button>
                </div>
                {!session && <p className="muted small">请先创建会话以启用工作区上传。</p>}
              </section>

              <section className="card">
                <div className="section-heading">
                  <h3>限流后台任务</h3>
                  {selectedBlueprint?.sample_command && (
                    <button className="link-btn" onClick={() => setCommand(selectedBlueprint.sample_command)}>
                      重置为蓝图示例命令
                    </button>
                  )}
                </div>
                <label>
                  阶段名
                  <input value={stage} onChange={(e) => setStage(e.target.value)} placeholder="如：01_qc" />
                </label>
                <label>
                  命令（在锁定环境内串行执行）
                  <textarea
                    className="mono"
                    rows={3}
                    spellCheck={false}
                    value={command}
                    onChange={(e) => setCommand(e.target.value)}
                    placeholder={selectedBlueprint?.sample_command || "输入要提交的命令"}
                  />
                </label>
                <div className="row">
                  <button className="btn primary" disabled={!!busy || !command.trim() || !stage.trim()} onClick={submitJob}>
                    {busy === "submit" ? "提交中…" : "提交限流后台任务"}
                  </button>
                </div>
              </section>

              <section className="card">
                <div className="section-heading">
                  <h3>任务列表</h3>
                  <button className="btn sm" disabled={!!busy} onClick={() => void act("jobs", () => loadJobs())}>
                    刷新列表
                  </button>
                </div>
                {!jobs.length && <div className="empty">暂无后台任务</div>}
                {jobs.map((job) => {
                  const log = jobLog(job);
                  return (
                    <div className="sop-job" key={job.id}>
                      <div className="sop-job-head">
                        <b>{job.stage || "未命名阶段"}</b>
                        <span className={"chip " + jobStatusClass(job.status)}>{job.status || "unknown"}</span>
                        <button className="btn sm" disabled={!!busy} onClick={() => pollJob(job)}>
                          {busy === "poll:" + job.id ? "读取中…" : "刷新状态"}
                        </button>
                      </div>
                      {job.command && <pre className="sop-job-cmd">{job.command}</pre>}
                      <details className="sop-job-log">
                        <summary>日志尾部</summary>
                        <pre className="log-box sop-log">{log || "暂无日志输出"}</pre>
                      </details>
                    </div>
                  );
                })}
              </section>
            </>
          ) : (
            <div className="card empty">请选择或新建 SOP 沙箱。</div>
          )}
        </div>
      </div>
    </div>
  );
}
