import { useEffect, useState } from "react";
import { api, post, put, del, ApiError } from "../api";
import type { Session, SshAuthType, SshHost, SshProbe, RemoteEntry, ToastItem } from "../types";
import ExecutionGate from "./ExecutionGate";

type SshFormState = {
  name: string;
  host: string;
  port: number;
  username: string;
  auth_type: Exclude<SshAuthType, "config">;
  password: string;
  identity_file: string;
  private_key: string;
  passphrase: string;
  proxy_jump: string;
  work_dir: string;
  conda_env: string;
  note: string;
};

const empty: SshFormState = {
  name: "",
  host: "",
  port: 22,
  username: "",
  auth_type: "password",
  password: "",
  identity_file: "",
  private_key: "",
  passphrase: "",
  proxy_jump: "",
  work_dir: "",
  conda_env: "",
  note: "",
};

const AUTH_OPTIONS: { id: Exclude<SshAuthType, "config">; label: string; hint: string }[] = [
  { id: "password", label: "密码直连", hint: "用户名 + 密码（本机加密存储，无需配置密钥）" },
  { id: "key_file", label: "私钥文件", hint: "指定本机私钥路径，可选填加密私钥口令" },
  { id: "key_text", label: "粘贴私钥", hint: "直接粘贴 PEM / OpenSSH 私钥全文，内存中加载" },
  { id: "agent", label: "SSH Agent / 默认密钥", hint: "使用系统 ssh-agent 或 ~/.ssh/id_* 免密登录" },
];

const AUTH_BADGE: Record<string, string> = {
  password: "密码",
  key_file: "私钥文件",
  key_text: "粘贴私钥",
  agent: "Agent/默认密钥",
  config: "ssh config",
};

type Result = {
  ok: boolean;
  latency_ms?: number;
  stdout?: string;
  stderr?: string;
  output?: string;
  error?: string;
  exit_code?: number;
  path?: string;
  name?: string;
};

function buildSshChatPrompt(h: SshHost, authLabel: string): string {
  const addr = `${h.username ? h.username + "@" : ""}${h.host}:${h.port}`;
  const jump = h.proxy_jump || h.proxyjump || "";
  const lines = [
    "请把下面这台个人 SSH 主机接入本次生信分析，并严格按顺序执行：",
    "",
    "【SSH 主机信息】",
    `- 主机名称：${h.name}`,
    `- 连接地址：${addr}`,
    `- 认证方式：${authLabel}（凭据已保存在本机 Orca，请不要输出或复述任何密码/私钥）`,
    `- 远端工作目录：${h.work_dir || "未填写（请先向我确认）"}`,
    `- Conda / venv 环境：${h.conda_env || "未填写（请先向我确认）"}`,
  ];
  if (jump) lines.push(`- 跳板机 ProxyJump：${jump}`);
  if (h.note) lines.push(`- 备注：${h.note}`);
  lines.push(
    "",
    "【执行要求】",
    "1. 先确认 SSH 主机、远端数据路径（输入/输出目录）与 conda/venv 环境名称；如有缺失或不确定，先列出需要我补充的信息。",
    "2. 确认后先做 SSH 连通性与环境可用性检查：只允许只读轻量命令（如 uname -a、nproc、df -h、单层 ls、conda env list / python --version）；不要做重 I/O、全盘 find、du -sh 递归、递归 grep 或批量读写大数据集，也不要写入或删除远端文件。",
    "3. 把只读检查结果汇总给我；在我明确确认后，才按标准化 SOP 流程（数据与样本检查 → 环境确认 → 标准化上游分析 → QC 与 manifest → 结果解读）继续执行。"
  );
  return lines.join("\n");
}

export default function SshWorkbench({
  session,
  onRefreshMeta,
  notify,
  sendToChat,
}: {
  session: Session | null;
  onRefreshMeta: () => Promise<void>;
  notify: (text: string, type?: ToastItem["type"]) => void;
  sendToChat?: (prompt: string, attachments?: string[]) => void;
}) {
  const [hosts, setHosts] = useState<SshHost[]>([]);
  const [available, setAvailable] = useState(false);
  const [paramikoAvailable, setParamikoAvailable] = useState(false);
  const [id, setId] = useState("");
  const [editing, setEditing] = useState("");
  const [editingHost, setEditingHost] = useState<SshHost | null>(null);
  const [form, setForm] = useState<SshFormState>(empty);
  const [quickCmd, setQuickCmd] = useState("");
  const [tests, setTests] = useState<Record<string, Result>>({});
  const [probe, setProbe] = useState<SshProbe | null>(null);
  const [command, setCommand] = useState("uname -a && nproc");
  const [timeout, setTimeoutValue] = useState(60);
  const [output, setOutput] = useState("");
  const [path, setPath] = useState("~");
  const [listedPath, setListedPath] = useState("~");
  const [entries, setEntries] = useState<RemoteEntry[] | null>(null);
  const [link, setLink] = useState("");
  const [busy, setBusy] = useState("");
  const [gate, setGate] = useState(false);
  const [isoEngine, setIsoEngine] = useState<"uv" | "conda" | "docker">("uv");
  const [isoPreset, setIsoPreset] = useState("bio-core");
  const [isoMirror, setIsoMirror] = useState("tuna");
  const [isoWorkDir, setIsoWorkDir] = useState("");
  const [isoName, setIsoName] = useState("bio-env");
  const [isoPkgs, setIsoPkgs] = useState("biopython pandas numpy scipy matplotlib seaborn statsmodels");
  const [isoImage, setIsoImage] = useState("python:3.11-slim");
  const [isoMemGb, setIsoMemGb] = useState(4);
  const [isoCpus, setIsoCpus] = useState(2);
  const [isoOut, setIsoOut] = useState("");

  const host = hosts.find((h) => h.id === id);

  async function sendHostToChat(h: SshHost) {
    const authLabel = AUTH_BADGE[h.auth_type || h.source] || h.source;
    const prompt = buildSshChatPrompt(h, authLabel);
    if (sendToChat) {
      sendToChat(prompt);
      notify(`已将「${h.name}」交给对话，先做只读连通与环境检查`, "ok");
      return;
    }
    try {
      await navigator.clipboard.writeText(prompt);
      notify("当前入口未接入对话，已将结构化提示词复制到剪贴板，可直接粘贴到对话中发送", "ok");
    } catch {
      notify("当前入口未接入对话，且剪贴板不可用", "warn");
    }
  }

  async function load() {
    const r = await api<{ hosts: SshHost[]; available: boolean; paramiko_available?: boolean }>("/api/ssh/hosts");
    setHosts(r.hosts);
    setAvailable(r.available);
    setParamikoAvailable(!!r.paramiko_available);
    setId((v) => (r.hosts.some((h) => h.id === v) ? v : r.hosts[0]?.id || ""));
  }

  async function act(key: string, fn: () => Promise<void>) {
    setBusy(key);
    setGate(false);
    try {
      await fn();
    } catch (e) {
      if (e instanceof ApiError && e.status === 403) setGate(true);
      notify(e instanceof Error ? e.message : String(e), "bad");
    } finally {
      setBusy("");
    }
  }

  useEffect(() => {
    void act("load", load);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    setProbe(null);
    setEntries(null);
    setLink("");
    setOutput("");
    setIsoOut("");
    setPath(host?.work_dir || "~");
    setIsoWorkDir(host?.work_dir || "");
  }, [id, host?.work_dir]);

  const PRESET_PKGS: Record<string, { uv: string; conda: string; docker: string }> = {
    "bio-core": {
      uv: "biopython pandas numpy scipy matplotlib seaborn statsmodels",
      conda: "python=3.11 biopython pandas numpy scipy matplotlib seaborn statsmodels",
      docker: "python:3.11-slim",
    },
    scrna: {
      uv: "scanpy anndata pandas numpy scipy matplotlib seaborn",
      conda: "python=3.11 scanpy anndata pandas matplotlib seaborn",
      docker: "python:3.11-slim",
    },
    "bio-cli": {
      uv: "biopython pandas",
      conda: "python=3.11 samtools seqkit fastp",
      docker: "quay.io/biocontainers/samtools:1.19.2--h50ea8bc_1",
    },
  };

  function selectIsoPreset(nextPreset: string, nextEngine = isoEngine) {
    setIsoPreset(nextPreset);
    const p = PRESET_PKGS[nextPreset];
    if (!p) return;
    if (nextEngine === "docker") setIsoImage(p.docker);
    else setIsoPkgs(nextEngine === "conda" ? p.conda : p.uv);
    setIsoName(`bio-${nextPreset}`);
  }

  async function runProvision(dryRun: boolean) {
    if (!isoWorkDir.trim()) {
      notify("请先填写指定远端工作目录（如 /home/你的用户名/project/workbench）", "warn");
      return;
    }
    await act(dryRun ? "provision_dry" : "provision", async () => {
      const r = await post<{
        ok: boolean;
        dry_run?: boolean;
        target_path?: string;
        command_preview?: string;
        exit_code?: number;
        stdout?: string;
        stderr?: string;
        duration_ms?: number;
      }>("/api/ssh/provision-env", {
        id,
        engine: isoEngine,
        preset: isoPreset,
        mirror: isoMirror,
        work_dir: isoWorkDir.trim(),
        env_name: isoName.trim() || `bio-${isoEngine}`,
        packages: isoEngine === "docker" ? [] : isoPkgs,
        docker_image: isoImage.trim(),
        mem_limit_gb: isoMemGb,
        cpu_limit: isoCpus,
        dry_run: dryRun,
      });
      if (dryRun) {
        setIsoOut(`[安全命令预览 · 未执行]\n落盘位置：${r.target_path}\n\n${r.command_preview}`);
        notify("已生成防刷 IO / 防 OOM 命令预览", "ok");
      } else {
        setIsoOut(
          `[${r.ok ? "构建成功" : "构建失败"} · exit ${r.exit_code ?? "—"} · ${((r.duration_ms || 0) / 1000).toFixed(1)}s]\n` +
            `落盘位置：${r.target_path}\n\n${r.stdout || ""}${r.stderr ? "\n[stderr]\n" + r.stderr : ""}`
        );
        notify(r.ok ? `隔离环境已就绪：${r.target_path}` : "远端环境构建失败，请查看输出日志", r.ok ? "ok" : "bad");
      }
    });
  }

  async function browse(next: string) {
    const r = await api<{ ok: boolean; path: string; entries: RemoteEntry[]; error?: string }>(
      `/api/ssh/hosts/${encodeURIComponent(id)}/files?path=${encodeURIComponent(next)}`
    );
    if (!r.ok) throw new Error(r.error || "目录读取失败");
    setEntries(r.entries);
    setPath(r.path);
    setListedPath(r.path);
  }

  async function parseQuickCommand() {
    if (!quickCmd.trim()) return;
    await act("parse", async () => {
      const r = await post<{ parsed: Partial<SshFormState> }>("/api/ssh/parse", { command: quickCmd });
      setForm((prev) => ({
        ...prev,
        ...r.parsed,
        name: prev.name || r.parsed.name || r.parsed.host || "",
        auth_type: (r.parsed.auth_type as SshFormState["auth_type"]) || prev.auth_type,
      }));
      notify("已解析 ssh 命令并填入表单", "ok");
    });
  }

  function startEdit(h: SshHost) {
    setEditing(h.id);
    setEditingHost(h);
    const auth: SshFormState["auth_type"] =
      h.auth_type === "password" || h.auth_type === "key_file" || h.auth_type === "key_text" || h.auth_type === "agent"
        ? h.auth_type
        : h.identity_file
          ? "key_file"
          : "agent";
    setForm({
      name: h.name,
      host: h.host,
      port: h.port,
      username: h.username,
      auth_type: auth,
      password: "",
      identity_file: h.identity_file || "",
      private_key: "",
      passphrase: "",
      proxy_jump: h.proxy_jump || h.proxyjump || "",
      work_dir: h.work_dir || "",
      conda_env: h.conda_env || "",
      note: h.note || "",
    });
  }

  function resetForm() {
    setEditing("");
    setEditingHost(null);
    setForm(empty);
    setQuickCmd("");
  }

  const remotePath = (name: string) => listedPath.replace(/\/$/, "") + "/" + name;
  const activeAuthMeta = AUTH_OPTIONS.find((o) => o.id === form.auth_type) || AUTH_OPTIONS[0];

  return (
    <div className="ssh-workbench">
      {gate && <ExecutionGate />}
      <div className="workspace-grid">
        <aside className="card host-list">
          <div className="section-heading">
            <h3>SSH 个人主机</h3>
            <button className="btn sm" disabled={!!busy} onClick={() => act("load", load)}>
              刷新
            </button>
          </div>
          <div className="row wrap" style={{ marginBottom: 6 }}>
            <span className={"chip " + (available ? "ok" : "bad")}>
              {available ? "OpenSSH 可用" : "未检测到 OpenSSH"}
            </span>
            <span className={"chip " + (paramikoAvailable ? "ok" : "warn")}>
              {paramikoAvailable ? "密码 / 私钥引擎就绪" : "仅本机密钥"}
            </span>
          </div>

          {hosts.map((h) => (
            <div key={h.id} className={"host-card " + (id === h.id ? "selected" : "")}>
              <button className="host-select" disabled={!!busy} onClick={() => setId(h.id)}>
                <b>{h.name}</b>
                <span className="chip">{AUTH_BADGE[h.auth_type || h.source] || h.source}</span>
                <small>
                  {h.username ? h.username + "@" : ""}
                  {h.host}:{h.port}
                </small>
                <small>
                  目录 {h.work_dir || "默认"} · Conda {h.conda_env || "默认"}
                </small>
                {h.note && <small>{h.note}</small>}
                {(h.proxy_jump || h.proxyjump) && <small>跳板机 · {h.proxy_jump || h.proxyjump}</small>}
              </button>
              <div className="row wrap">
                <button
                  className="btn sm primary"
                  disabled={!!busy}
                  title="把该主机信息与只读检查要求整理成结构化提示词发送到对话"
                  onClick={() => void sendHostToChat(h)}
                >
                  交给对话测试与调用
                </button>
                <button
                  className="btn sm"
                  disabled={!!busy}
                  onClick={() =>
                    act("test", async () => {
                      const r = await post<Result>("/api/ssh/test", { id: h.id });
                      setTests((v) => ({ ...v, [h.id]: r }));
                      if (r.ok) notify(`连接成功：${h.name} (${r.latency_ms} ms)`, "ok");
                      else notify(`连接失败：${r.error || "请检查认证信息"}`, "bad");
                    })
                  }
                >
                  检查连通
                </button>
                {tests[h.id] && (
                  <span
                    title={tests[h.id].error || tests[h.id].output}
                    className={"chip " + (tests[h.id].ok ? "ok" : "bad")}
                  >
                    {tests[h.id].ok ? `${tests[h.id].latency_ms} ms` : "连接失败"}
                  </span>
                )}
                {h.source === "manual" && (
                  <>
                    <button className="btn sm" onClick={() => startEdit(h)}>
                      编辑
                    </button>
                    <button
                      className="btn sm danger"
                      disabled={!!busy}
                      onClick={() =>
                        act("delete", async () => {
                          await del(`/api/ssh/hosts/${encodeURIComponent(h.id)}`);
                          await load();
                          await onRefreshMeta();
                          if (editing === h.id) resetForm();
                        })
                      }
                    >
                      删除
                    </button>
                  </>
                )}
              </div>
            </div>
          ))}
          {!hosts.length && <div className="empty">添加第一台个人主机，或配置 ~/.ssh/config。</div>}

          <details open={!!editing || !hosts.length}>
            <summary>{editing ? "编辑手动主机" : "＋ 新建主机"}</summary>

            <div style={{ marginBottom: 10 }}>
              <label className="small" style={{ marginBottom: 4 }}>
                快捷导入（粘贴 ssh 命令自动解析）
              </label>
              <div className="row">
                <input
                  className="grow mono"
                  value={quickCmd}
                  onChange={(e) => setQuickCmd(e.target.value)}
                  placeholder="ssh -p 2222 user@192.168.1.10"
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      void parseQuickCommand();
                    }
                  }}
                />
                <button type="button" className="btn sm" disabled={!!busy || !quickCmd.trim()} onClick={parseQuickCommand}>
                  解析
                </button>
              </div>
            </div>

            <form
              onSubmit={(e) => {
                e.preventDefault();
                void act("save", async () => {
                  const payload: Record<string, unknown> = {
                    name: form.name,
                    host: form.host,
                    port: form.port,
                    username: form.username,
                    auth_type: form.auth_type,
                    identity_file: form.identity_file,
                    proxy_jump: form.proxy_jump,
                    work_dir: form.work_dir,
                    conda_env: form.conda_env,
                    note: form.note,
                  };
                  if (form.password) payload.password = form.password;
                  if (form.passphrase) payload.passphrase = form.passphrase;
                  if (form.private_key.trim()) payload.private_key = form.private_key;
                  const r = editing
                    ? await put<{ host: SshHost }>(`/api/ssh/hosts/${encodeURIComponent(editing)}`, payload)
                    : await post<{ host: SshHost }>("/api/ssh/hosts", payload);
                  await load();
                  await onRefreshMeta();
                  setId(r.host.id);
                  resetForm();
                  notify("主机已保存", "ok");
                });
              }}
            >
              <label>
                连接 / 认证方式
                <select
                  value={form.auth_type}
                  onChange={(e) => setForm({ ...form, auth_type: e.target.value as SshFormState["auth_type"] })}
                >
                  {AUTH_OPTIONS.map((opt) => (
                    <option key={opt.id} value={opt.id}>
                      {opt.label}
                    </option>
                  ))}
                </select>
                <small className="muted">{activeAuthMeta.hint}</small>
              </label>

              <label>
                名称
                <input
                  value={form.name}
                  onChange={(e) => setForm({ ...form, name: e.target.value })}
                  placeholder="如：实验室 GPU 服务器"
                />
              </label>
              <label>
                主机地址
                <input
                  required
                  value={form.host}
                  onChange={(e) => setForm({ ...form, host: e.target.value })}
                  placeholder="192.168.1.10 或 server.edu.cn"
                />
              </label>
              <div className="form-grid" style={{ gap: 8 }}>
                <label style={{ marginBottom: 8 }}>
                  端口
                  <input
                    type="number"
                    min={1}
                    max={65535}
                    value={form.port}
                    onChange={(e) => setForm({ ...form, port: Number(e.target.value) })}
                  />
                </label>
                <label style={{ marginBottom: 8 }}>
                  用户名
                  <input
                    value={form.username}
                    onChange={(e) => setForm({ ...form, username: e.target.value })}
                    placeholder="如：root / bio"
                  />
                </label>
              </div>

              {form.auth_type === "password" && (
                <label>
                  登录密码 {editingHost?.has_password ? "（已加密保存，留空保持不变）" : ""}
                  <input
                    type="password"
                    autoComplete="new-password"
                    value={form.password}
                    onChange={(e) => setForm({ ...form, password: e.target.value })}
                    placeholder={editingHost?.has_password ? "••••••••（留空不修改）" : "输入 SSH 登录密码"}
                  />
                </label>
              )}

              {form.auth_type === "key_file" && (
                <>
                  <label>
                    私钥文件路径
                    <input
                      value={form.identity_file}
                      onChange={(e) => setForm({ ...form, identity_file: e.target.value })}
                      placeholder="~/.ssh/id_ed25519 或 C:\Users\...\lab.pem"
                    />
                  </label>
                  <label>
                    私钥口令 Passphrase（可选{editingHost?.has_passphrase ? "，已保存，留空不变" : ""}）
                    <input
                      type="password"
                      autoComplete="new-password"
                      value={form.passphrase}
                      onChange={(e) => setForm({ ...form, passphrase: e.target.value })}
                      placeholder="私钥未加密则留空"
                    />
                  </label>
                </>
              )}

              {form.auth_type === "key_text" && (
                <>
                  <label>
                    私钥全文（PEM / OpenSSH{editingHost?.has_private_key ? " · 已加密保存，留空保持不变" : ""}）
                    <textarea
                      rows={4}
                      spellCheck={false}
                      className="mono"
                      value={form.private_key}
                      onChange={(e) => setForm({ ...form, private_key: e.target.value })}
                      placeholder="-----BEGIN OPENSSH PRIVATE KEY-----&#10;..."
                    />
                  </label>
                  <label>
                    私钥口令 Passphrase（可选）
                    <input
                      type="password"
                      autoComplete="new-password"
                      value={form.passphrase}
                      onChange={(e) => setForm({ ...form, passphrase: e.target.value })}
                      placeholder="私钥未加密则留空"
                    />
                  </label>
                </>
              )}

              <label>
                跳板机 ProxyJump（可选）
                <input
                  value={form.proxy_jump}
                  onChange={(e) => setForm({ ...form, proxy_jump: e.target.value })}
                  placeholder="如：user@bastion.edu.cn:22"
                />
              </label>

              <label>
                默认远端工作目录
                <input
                  value={form.work_dir}
                  onChange={(e) => setForm({ ...form, work_dir: e.target.value })}
                  placeholder="如：~/bio_projects"
                />
              </label>
              <label>
                默认 Conda 环境
                <input
                  value={form.conda_env}
                  onChange={(e) => setForm({ ...form, conda_env: e.target.value })}
                  placeholder="如：scrna / rnaseq"
                />
              </label>
              <label>
                备注
                <input
                  value={form.note}
                  onChange={(e) => setForm({ ...form, note: e.target.value })}
                  placeholder="如：4090 GPU · 256G 内存"
                />
              </label>

              <div className="row">
                <button className="btn primary" disabled={!!busy}>
                  保存主机
                </button>
                <button type="button" className="btn" onClick={resetForm}>
                  新建 / 清空
                </button>
              </div>
            </form>
          </details>
        </aside>

        <div className="workspace-detail">
          {host ? (
            <>
              <section className="card">
                <div className="section-heading">
                  <div>
                    <h3>{host.name} · 生信环境</h3>
                    <span className="muted">
                      {host.username ? host.username + "@" : ""}
                      {host.host}:{host.port} · {AUTH_BADGE[host.auth_type || host.source] || host.source}
                    </span>
                  </div>
                  <button
                    className="btn primary"
                    disabled={!!busy}
                    onClick={() =>
                      act("probe", async () => {
                        const r = await post<SshProbe>("/api/ssh/probe", { id });
                        setProbe(r);
                      })
                    }
                  >
                    {busy === "probe" ? "探测中…" : "探测生信环境"}
                  </button>
                </div>
                {!probe && <p className="empty">点击右上角探测远端生信环境</p>}
                {probe && (
                  <>
                    {probe.guards && (
                      <div className="row wrap" style={{ marginBottom: 10 }}>
                        <span className="chip ok">零全局扫描</span>
                        <span className={"chip " + (probe.guards.hdd_run ? "ok" : probe.guards.ionice ? "ok" : "")}>
                          防刷盘：{probe.guards.hdd_run ? "hdd_run 就绪" : probe.guards.ionice ? "ionice+nice 就绪" : "nice 限流"}
                        </span>
                        <span className={"chip " + (probe.guards.uv ? "ok" : "")}>uv {probe.guards.uv ? "可用" : "未装"}</span>
                        <span className={"chip " + (probe.guards.conda || probe.guards.mamba ? "ok" : "")}>
                          {probe.guards.mamba ? "mamba 可用" : probe.guards.conda ? "conda 可用" : "conda 未装"}
                        </span>
                        <span className={"chip " + (probe.guards.docker ? "ok" : "")}>docker {probe.guards.docker ? "可用" : "未装"}</span>
                        {(!probe.guards.uv || !(probe.guards.conda || probe.guards.mamba) || !probe.guards.docker) && (
                          <button
                            type="button"
                            className="btn sm primary"
                            onClick={() => {
                              const missing: string[] = [];
                              if (!probe.guards?.uv) missing.push("uv");
                              if (!(probe.guards?.conda || probe.guards?.mamba)) missing.push("conda/miniforge");
                              if (!probe.guards?.docker) missing.push("docker（仅说明权限/安装建议，不改动系统级服务）");
                              const guard = probe.guards?.hdd_run ? "hdd_run" : probe.guards?.ionice ? "ionice -c 3 nice -n 15" : "nice -n 15";
                              const msg =
                                `请帮我在远端 SSH 主机「${host?.name || id}」（${host?.username || ""}@${host?.host || ""}:${host?.port || 22}）上准备生信独立运行环境并创建工作台：\n` +
                                `- 探测到缺少：${missing.join("、")}\n` +
                                `- 已有：${[probe.guards?.uv ? "uv" : "", probe.guards?.mamba ? "mamba" : probe.guards?.conda ? "conda" : "", probe.guards?.docker ? "docker" : ""].filter(Boolean).join("、") || "无"}\n` +
                                `- 硬件概览：${probe.system.cpu || "—"} 核 / ${probe.system.memory || "—"} / ${probe.system.gpu || "无 GPU"}\n` +
                                `请按安全规范分步向我确认：\n` +
                                `1) 先问我允许写入的目标工作目录（例如 ~/bio_work）；\n` +
                                `2) 确认只在用户目录与独立环境内安装（推荐优先安装轻量 uv 或 Miniforge，严禁碰系统目录和其他用户文件），并全程用 ${guard} 单任务串行执行；\n` +
                                `3) 安装完成后做只读自检，再同步回当前对话准备后续上游→下游 SOP 流程。`;
                              if (sendToChat) {
                                sendToChat(msg);
                                notify("已将环境创建任务同步到对话", "ok");
                              } else {
                                navigator.clipboard?.writeText(msg).then(
                                  () => notify("已复制环境创建指令，请粘贴到对话中发送", "ok"),
                                  () => notify("未能直接发送，请手动切换到对话页", "bad")
                                );
                              }
                            }}
                          >
                            一键创建缺失环境并同步对话
                          </button>
                        )}
                      </div>
                    )}
                    <div className="stat-grid">
                      {Object.entries(probe.system).map(([k, v]) => (
                        <div className="stat-card" key={k}>
                          <span className="stat-k">{k}</span>
                          <b>{v || "未检测到"}</b>
                        </div>
                      ))}
                    </div>
                    <div className="row wrap">
                      {probe.tools.map((t) => (
                        <span title={t.path || "未安装"} key={t.name} className={"chip " + (t.available ? "ok" : "")}>
                          {t.name}
                        </span>
                      ))}
                    </div>
                    <h4>Conda 环境</h4>
                    <div className="row wrap">
                      {probe.conda_envs.map((v) => (
                        <span className="chip" key={v}>
                          {v}
                        </span>
                      ))}
                    </div>
                    <h4>TBtools JAR</h4>
                    {probe.tbtools_jars.length ? (
                      probe.tbtools_jars.map((v) => (
                        <p className="mono" key={v}>
                          {v}
                        </p>
                      ))
                    ) : (
                      <p className="muted">未发现 JAR</p>
                    )}
                    {probe.raw_error && <div className="banner bad-text">{probe.raw_error}</div>}
                  </>
                )}
              </section>

              <section className="card">
                <div className="section-heading">
                  <h3>安全隔离环境构建（uv / Conda / Docker）</h3>
                </div>
                <div className="form-grid" style={{ gap: 10 }}>
                  <label>
                    隔离引擎
                    <select
                      value={isoEngine}
                      onChange={(e) => {
                        const next = e.target.value as "uv" | "conda" | "docker";
                        setIsoEngine(next);
                        selectIsoPreset(isoPreset, next);
                      }}
                    >
                      <option value="uv">uv 轻量 Python 隔离（推荐 · 极速低内存）</option>
                      <option value="conda">Conda / Mamba 指定目录隔离（--prefix · 支持生信 CLI）</option>
                      <option value="docker">Docker 资源限额容器（硬性内存/CPU 上限）</option>
                    </select>
                  </label>
                  <label>
                    国内镜像源
                    <select value={isoMirror} onChange={(e) => setIsoMirror(e.target.value)}>
                      <option value="tuna">清华大学 TUNA（推荐）</option>
                      <option value="aliyun">阿里云镜像</option>
                      <option value="ustc">中科大 USTC</option>
                      <option value="bfsu">北外 BFSU</option>
                    </select>
                  </label>
                  <label>
                    预设生信套件
                    <select value={isoPreset} onChange={(e) => selectIsoPreset(e.target.value)}>
                      <option value="bio-core">生信基础 Python 套件</option>
                      <option value="scrna">单细胞转录组（Scanpy）</option>
                      <option value="bio-cli">测序 CLI（samtools / seqkit / fastp）</option>
                    </select>
                  </label>
                </div>
                <div className="form-grid" style={{ gap: 10 }}>
                  <label>
                    指定远端工作目录（必填，环境将建在 <code>&lt;目录&gt;/.envs/&lt;环境名&gt;</code>）
                    <input
                      className="mono"
                      value={isoWorkDir}
                      onChange={(e) => setIsoWorkDir(e.target.value)}
                      placeholder="/home/你的用户名/project/workbench"
                    />
                  </label>
                  <label>
                    环境名
                    <input value={isoName} onChange={(e) => setIsoName(e.target.value)} placeholder="如：bio-core" />
                  </label>
                </div>
                {isoEngine === "docker" ? (
                  <div className="form-grid" style={{ gap: 10 }}>
                    <label>
                      Docker 镜像
                      <input className="mono" value={isoImage} onChange={(e) => setIsoImage(e.target.value)} />
                    </label>
                    <label>
                      内存硬上限（GB · 防 OOM）
                      <input type="number" min={1} max={16} value={isoMemGb} onChange={(e) => setIsoMemGb(Number(e.target.value))} />
                    </label>
                    <label>
                      CPU 核数上限
                      <input type="number" min={1} max={4} value={isoCpus} onChange={(e) => setIsoCpus(Number(e.target.value))} />
                    </label>
                  </div>
                ) : (
                  <label>
                    待安装包列表（空格分隔）
                    <input className="mono" value={isoPkgs} onChange={(e) => setIsoPkgs(e.target.value)} />
                  </label>
                )}
                <div className="row wrap">
                  <button className="btn" disabled={!!busy} onClick={() => void runProvision(true)}>
                    预览安全命令（不执行）
                  </button>
                  <button className="btn primary" disabled={!!busy} onClick={() => void runProvision(false)}>
                    {busy === "provision" ? "串行安全构建中…" : "⚡ 在指定工作区安全构建"}
                  </button>
                </div>
                {isoOut && <pre className="log-box">{isoOut}</pre>}
              </section>

              <section className="card">
                <h3>远程命令</h3>
                <div className="row wrap" style={{ marginBottom: 8 }}>
                  {["uname -a && nproc", "nvidia-smi", "df -h ~", "conda env list", "squeue -u $USER"].map((c) => (
                    <button className="chip-btn" key={c} onClick={() => setCommand(c)}>
                      {c}
                    </button>
                  ))}
                </div>
                <label>
                  命令
                  <textarea value={command} rows={3} onChange={(e) => setCommand(e.target.value)} spellCheck={false} />
                </label>
                <div className="row">
                  <select aria-label="命令超时" value={timeout} onChange={(e) => setTimeoutValue(Number(e.target.value))}>
                    {[15, 30, 60, 120, 300].map((t) => (
                      <option key={t} value={t}>
                        {t} 秒
                      </option>
                    ))}
                  </select>
                  <button
                    className="btn primary"
                    disabled={!!busy || !command.trim()}
                    onClick={() =>
                      act("exec", async () => {
                        const r = await post<Result>("/api/ssh/exec", { id, command, timeout });
                        setOutput(
                          `$ ${command}\n[exit ${r.exit_code ?? "—"}]\n${r.stdout || r.output || ""}\n${r.stderr || r.error || ""}`
                        );
                      })
                    }
                  >
                    {busy === "exec" ? "执行中…" : "执行命令"}
                  </button>
                </div>
                <pre className="log-box">{output || "等待命令输出"}</pre>
              </section>

              <section className="card">
                <h3>远程文件与传输</h3>
                <div className="row wrap">
                  <input
                    aria-label="远端路径"
                    className="grow"
                    value={path}
                    onChange={(e) => setPath(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") void act("files", () => browse(path));
                    }}
                  />
                  <button className="btn" disabled={!!busy} onClick={() => act("files", () => browse(path))}>
                    浏览目录
                  </button>
                  <button
                    className="btn"
                    disabled={!!busy || !entries}
                    onClick={() =>
                      act("files", () => browse(listedPath === "~" ? "~" : listedPath.replace(/\/?[^/]+\/?$/, "") || "/"))
                    }
                  >
                    .. 上级
                  </button>
                </div>
                <label className="upload-label">
                  上传文件到当前目录
                  <input
                    type="file"
                    disabled={!!busy || !session || !entries}
                    onChange={(e) => {
                      const file = e.target.files?.[0];
                      if (!file || !session) return;
                      const data = new FormData();
                      data.append("session_id", session.id);
                      data.append("remote_dir", listedPath);
                      data.append("file", file);
                      void act("upload", async () => {
                        const r = await post<Result>(`/api/ssh/hosts/${encodeURIComponent(id)}/upload`, data);
                        if (!r.ok) throw new Error(r.stderr || "上传失败");
                        await browse(listedPath);
                        notify("上传完成", "ok");
                      });
                      e.target.value = "";
                    }}
                  />
                </label>
                {!session && <p className="muted">请先创建会话以启用传输。</p>}
                <div className="table-scroll">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>名称</th>
                        <th>大小</th>
                        <th>权限</th>
                        <th>操作</th>
                      </tr>
                    </thead>
                    <tbody>
                      {entries?.map((f) => (
                        <tr key={f.name}>
                          <td>
                            {f.is_dir ? (
                              <button className="link-btn" disabled={!!busy} onClick={() => act("files", () => browse(remotePath(f.name)))}>
                                ▸ {f.name}
                              </button>
                            ) : (
                              f.name
                            )}
                          </td>
                          <td>{f.is_dir ? "目录" : `${f.size.toLocaleString()} B`}</td>
                          <td className="mono">{f.perms}</td>
                          <td>
                            {!f.is_dir && (
                              <button
                                className="btn sm"
                                disabled={!!busy || !session}
                                onClick={() =>
                                  act("download", async () => {
                                    const r = await post<Result>(`/api/ssh/hosts/${encodeURIComponent(id)}/download`, {
                                      session_id: session!.id,
                                      remote_path: remotePath(f.name),
                                    });
                                    if (!r.ok || !r.path) throw new Error(r.stderr || "拉取失败");
                                    setLink(
                                      `/api/files/download?session_id=${encodeURIComponent(session!.id)}&path=${encodeURIComponent(r.path)}`
                                    );
                                  })
                                }
                              >
                                拉取到工作区
                              </button>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {entries?.length === 0 && <div className="empty">空目录</div>}
                {link && (
                  <a className="btn active" href={link}>
                    下载已拉取文件 ↗
                  </a>
                )}
              </section>
            </>
          ) : (
            <div className="card empty">选择或新建主机后开始。</div>
          )}
        </div>
      </div>
    </div>
  );
}
