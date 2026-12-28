import { useEffect, useState } from "react";
import { api, post, put, del, ApiError } from "../api";
import type { Session, SshHost, SshProbe, RemoteEntry, ToastItem } from "../types";
import ExecutionGate from "./ExecutionGate";

const empty = { name: "", host: "", port: 22, username: "", identity_file: "", work_dir: "", conda_env: "", note: "" };
type Result = {ok: boolean; latency_ms?: number; stdout?: string; stderr?: string; output?: string; error?: string; exit_code?: number; path?: string; name?: string};
export default function SshWorkbench({session, onRefreshMeta, notify}: {session: Session | null; onRefreshMeta: () => Promise<void>; notify: (text: string, type?: ToastItem["type"]) => void}) {
  const [hosts, setHosts] = useState<SshHost[]>([]);
  const [available, setAvailable] = useState(false);
  const [id, setId] = useState("");
  const [editing, setEditing] = useState("");
  const [form, setForm] = useState(empty);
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
  const host = hosts.find(h => h.id === id);
  async function load() {
    const r = await api<{hosts: SshHost[]; available: boolean}>("/api/ssh/hosts");
    setHosts(r.hosts); setAvailable(r.available);
    setId(v => r.hosts.some(h => h.id === v) ? v : r.hosts[0]?.id || "");
  }
  async function act(key: string, fn: () => Promise<void>) {
    setBusy(key); setGate(false);
    try { await fn(); } catch(e) { if(e instanceof ApiError && e.status === 403) setGate(true); notify(e instanceof Error ? e.message : String(e), "bad"); }
    finally { setBusy(""); }
  }
  useEffect(() => { void act("load", load); }, []);
  useEffect(() => { setProbe(null); setEntries(null); setLink(""); setOutput(""); setPath(host?.work_dir || "~"); }, [id, host?.work_dir]);
  async function browse(next: string) {
    const r = await api<{ok: boolean; path: string; entries: RemoteEntry[]; error?: string}>(`/api/ssh/hosts/${encodeURIComponent(id)}/files?path=${encodeURIComponent(next)}`);
    if (!r.ok) throw new Error(r.error || "目录读取失败");
    setEntries(r.entries); setPath(r.path); setListedPath(r.path);
  }
  const remotePath = (name: string) => listedPath.replace(/\/$/, "") + "/" + name;
  return <div className="ssh-workbench">
    {gate && <ExecutionGate />}
    <div className="workspace-grid">
      <aside className="card host-list">
        <div className="section-heading"><h3>SSH 个人主机</h3><button className="btn sm" disabled={!!busy} onClick={() => act("load", load)}>刷新</button></div>
        <span className={"chip " + (available ? "ok" : "bad")}>{available ? "OpenSSH 可用" : "未检测到 OpenSSH"}</span>
        <p className="muted small">读取 ~/.ssh/config 与手动配置，使用本机密钥登录。</p>
        {hosts.map(h => <div key={h.id} className={"host-card " + (id === h.id ? "selected" : "")}>
          <button className="host-select" disabled={!!busy} onClick={() => setId(h.id)}><b>{h.name}</b><span className="chip">{h.source === "manual" ? "手动" : "config"}</span><small>{h.username ? h.username + "@" : ""}{h.host}:{h.port}</small><small>目录 {h.work_dir || "默认"} · Conda {h.conda_env || "默认"}</small>{h.note && <small>{h.note}</small>}{h.proxyjump && <small>ProxyJump · {h.proxyjump}</small>}</button>
          <div className="row wrap"><button className="btn sm" disabled={!!busy} onClick={() => act("test", async () => { const r = await post<Result>("/api/ssh/test", {id: h.id}); setTests(v => ({...v, [h.id]: r})); })}>测试连接</button>{tests[h.id] && <span title={tests[h.id].error || tests[h.id].output} className={"chip " + (tests[h.id].ok ? "ok" : "bad")}>{tests[h.id].ok ? `${tests[h.id].latency_ms} ms` : "连接失败"}</span>}
          {h.source === "manual" && <><button className="btn sm" onClick={() => {setEditing(h.id); setForm({...empty, ...h});}}>编辑</button><button className="btn sm danger" disabled={!!busy} onClick={() => act("delete", async () => { await del(`/api/ssh/hosts/${encodeURIComponent(h.id)}`); await load(); await onRefreshMeta(); if(editing === h.id) {setEditing(""); setForm(empty);} })}>删除</button></>}</div>
        </div>)}
        {!hosts.length && <div className="empty">添加第一台个人主机，或配置 ~/.ssh/config。</div>}
        <details open={!!editing}><summary>{editing ? "编辑手动主机" : "＋ 新建主机"}</summary>
          <form onSubmit={e => {e.preventDefault(); void act("save", async () => {const r = editing ? await put<{host: SshHost}>(`/api/ssh/hosts/${encodeURIComponent(editing)}`, form) : await post<{host: SshHost}>("/api/ssh/hosts", form); await load(); await onRefreshMeta(); setId(r.host.id); setEditing(""); setForm(empty); notify("主机已保存", "ok");});}}>
          {Object.entries({name:"名称",host:"主机地址",port:"端口",username:"用户名",identity_file:"私钥路径",work_dir:"工作目录",conda_env:"Conda 环境",note:"备注"}).map(([key,label]) => <label key={key}>{label}<input required={key === "host"} type={key === "port" ? "number" : "text"} min={key === "port" ? 1 : undefined} max={key === "port" ? 65535 : undefined} value={form[key as keyof typeof empty]} onChange={e => setForm({...form, [key]: key === "port" ? Number(e.target.value) : e.target.value})} /></label>)}
          <div className="row"><button className="btn primary" disabled={!!busy}>保存主机</button><button type="button" className="btn" onClick={() => {setEditing(""); setForm(empty);}}>新建 / 清空</button></div></form>
        </details>
      </aside>
      <div className="workspace-detail">{host ? <>
        <section className="card"><div className="section-heading"><div><h3>{host.name} · 生信环境</h3><span className="muted">{host.username}@{host.host}:{host.port}</span></div><button className="btn primary" disabled={!!busy} onClick={() => act("probe", async () => {const r = await post<SshProbe>("/api/ssh/probe", {id}); setProbe(r);})}>{busy === "probe" ? "探测中…" : "探测生信环境"}</button></div>
          {!probe && <p className="empty">探测硬件、CLI 工具、Conda 环境与 TBtools JAR。</p>}
          {probe && <><div className="stat-grid">{Object.entries(probe.system).map(([k,v]) => <div className="stat-card" key={k}><span className="stat-k">{k}</span><b>{v || "未检测到"}</b></div>)}</div><div className="row wrap">{probe.tools.map(t => <span title={t.path || "未安装"} key={t.name} className={"chip " + (t.available ? "ok" : "")}>{t.name}</span>)}</div><h4>Conda 环境</h4><div className="row wrap">{probe.conda_envs.map(v => <span className="chip" key={v}>{v}</span>)}</div><h4>TBtools JAR</h4>{probe.tbtools_jars.length ? probe.tbtools_jars.map(v => <p className="mono" key={v}>{v}</p>) : <p className="muted">未发现 JAR</p>}{probe.raw_error && <div className="banner bad-text">{probe.raw_error}</div>}</>}
        </section>
        <section className="card"><h3>远程命令</h3><div className="row wrap">{["uname -a && nproc", "nvidia-smi", "df -h ~", "conda env list", "squeue -u $USER"].map(c => <button className="chip-btn" key={c} onClick={() => setCommand(c)}>{c}</button>)}</div><label>命令<textarea value={command} rows={3} onChange={e => setCommand(e.target.value)} spellCheck={false} /></label><div className="row"><select aria-label="命令超时" value={timeout} onChange={e => setTimeoutValue(Number(e.target.value))}>{[15,30,60,120,300].map(t => <option key={t} value={t}>{t} 秒</option>)}</select><button className="btn primary" disabled={!!busy || !command.trim()} onClick={() => act("exec", async () => {const r = await post<Result>("/api/ssh/exec", {id,command,timeout}); setOutput(`$ ${command}\n[exit ${r.exit_code ?? "—"}]\n${r.stdout || r.output || ""}\n${r.stderr || r.error || ""}`);})}>{busy === "exec" ? "执行中…" : "执行命令"}</button></div><pre className="log-box">{output || "等待命令输出"}</pre></section>
        <section className="card"><h3>远程文件与传输</h3><div className="row wrap"><input aria-label="远端路径" className="grow" value={path} onChange={e => setPath(e.target.value)} onKeyDown={e => {if(e.key === "Enter") void act("files", () => browse(path));}}/><button className="btn" disabled={!!busy} onClick={() => act("files", () => browse(path))}>浏览目录</button><button className="btn" disabled={!!busy || !entries} onClick={() => act("files", () => browse(listedPath === "~" ? "~" : listedPath.replace(/\/?[^/]+\/?$/, "") || "/"))}>.. 上级</button></div>
          <label className="upload-label">上传文件到当前目录<input type="file" disabled={!!busy || !session || !entries} onChange={e => {const file = e.target.files?.[0]; if (!file || !session) return; const data = new FormData(); data.append("session_id", session.id); data.append("remote_dir", listedPath); data.append("file", file); void act("upload", async () => {const r = await post<Result>(`/api/ssh/hosts/${encodeURIComponent(id)}/upload`,data); if(!r.ok) throw new Error(r.stderr || "上传失败"); await browse(listedPath); notify("上传完成", "ok");}); e.target.value = "";}} /></label>{!session && <p className="muted">请先创建会话以启用传输。</p>}
          <div className="table-scroll"><table className="data-table"><thead><tr><th>名称</th><th>大小</th><th>权限</th><th>操作</th></tr></thead><tbody>{entries?.map(f => <tr key={f.name}><td>{f.is_dir ? <button className="link-btn" disabled={!!busy} onClick={() => act("files", () => browse(remotePath(f.name)))}>▸ {f.name}</button> : f.name}</td><td>{f.is_dir ? "目录" : `${f.size.toLocaleString()} B`}</td><td className="mono">{f.perms}</td><td>{!f.is_dir && <button className="btn sm" disabled={!!busy || !session} onClick={() => act("download", async () => {const r = await post<Result>(`/api/ssh/hosts/${encodeURIComponent(id)}/download`, {session_id:session!.id,remote_path:remotePath(f.name)}); if(!r.ok || !r.path) throw new Error(r.stderr || "拉取失败"); setLink(`/api/files/download?session_id=${encodeURIComponent(session!.id)}&path=${encodeURIComponent(r.path)}`);})}>拉取到工作区</button>}</td></tr>)}</tbody></table></div>{entries?.length === 0 && <div className="empty">空目录</div>}{link && <a className="btn active" href={link}>下载已拉取文件 ↗</a>}
        </section>
      </> : <div className="card empty">选择或新建主机后开始。</div>}</div>
    </div>
  </div>;
}
