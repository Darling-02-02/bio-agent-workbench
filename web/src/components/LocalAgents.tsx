import { useEffect, useState } from "react";
import { api, del, put } from "../api";
import type { AgentInfo, ToastItem } from "../types";

type Profile = {
  label: string;
  command: string;
  args: string[];
  mode: "pipe" | "dash" | "argument";
};
type Inventory = {
  agents: AgentInfo[];
  can_manage: boolean;
  candidates?: string[];
  profiles?: Record<string, Profile>;
};
type Props = {
  onRefreshMeta: () => Promise<void>;
  notify: (text: string, type?: ToastItem["type"]) => void;
};
const blank: Profile = { label: "", command: "", args: [], mode: "pipe" };

export default function LocalAgents({ onRefreshMeta, notify }: Props) {
  const [data, setData] = useState<Inventory>();
  const [editing, setEditing] = useState<string | null>(null);
  const [id, setId] = useState("");
  const [draft, setDraft] = useState(blank);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const cancel = new AbortController();
    api<Inventory>("/api/agents?manage=true", { signal: cancel.signal }).then(setData)
      .catch(e => { if (!cancel.signal.aborted) setError(e.message); });
    return () => cancel.abort();
  }, []);

  function edit(key: string) {
    setId(key);
    setDraft(data?.profiles?.[key] ?? blank);
    setEditing(key);
    setError("");
  }

  async function refresh(change?: "save" | "delete") {
    if (busy) return;
    setError("");
    setBusy(true);
    try {
      if (change) {
        const path = "/api/agents/" + encodeURIComponent(id.trim());
        if (change === "save") {
          if (!editing && data?.agents.some(a => a.id === id.trim())) {
            setError("标识已存在");
            return;
          }
          await put(path, { ...draft, args: draft.args.filter(Boolean) });
        } else {
          if (!window.confirm("移除「" + draft.label + "」的本机配置？")) return;
          await del(path);
        }
        setEditing(null);
      }
      const next = await api<Inventory>("/api/agents?manage=true&refresh=true");
      setData(next);
      await onRefreshMeta();
      notify(change === "delete" ? "已移除" : change ? "已保存" : "已重新检测", "ok");
    } catch (e: any) {
      setError(e.message || "操作失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card local-agents">
      <div className="section-heading">
        <h3>本机 Agent</h3>
        <div className="row">
          <button className="btn sm" onClick={() => refresh()} disabled={busy}>重新检测</button>
          {data?.can_manage && <button className="btn sm primary" disabled={busy} onClick={() => edit("")}>＋ 自定义</button>}
        </div>
      </div>
      <div className="local-agent-list">
        {data?.agents?.filter(a => a.available || a.custom).map(a => (
          <div key={a.id} title={a.path || a.label}>
            <span className={"dot " + (a.available ? "ok" : "missing")} />
            <span>{a.label}</span>
            {!a.available && <small>未找到</small>}
            {a.custom && data.can_manage && <button className="link-btn" onClick={() => edit(a.id)}>编辑</button>}
          </div>
        ))}
        {data && !data.agents?.some(a => a.available || a.custom) && <span className="muted">未检测到 Agent</span>}
      </div>
      {editing !== null && data?.can_manage && (
        <form className="agent-profile" onSubmit={e => { e.preventDefault(); void refresh("save"); }}>
          <label>名称<input required maxLength={64} value={draft.label} onChange={e => setDraft({ ...draft, label: e.target.value })} /></label>
          <label>标识<input required disabled={!!editing} pattern="[a-z][a-z0-9_\-]{0,47}" title="小写字母开头，可包含数字、下划线和短横线"
            placeholder="lab-agent" value={id} onChange={e => setId(e.target.value.toLowerCase())} /></label>
          <label className="wide">命令或绝对路径
            <input required list="agent-candidates" autoComplete="off" value={draft.command} placeholder="选择本机命令或输入路径"
              onChange={e => setDraft({ ...draft, command: e.target.value })} />
            <datalist id="agent-candidates">{data.candidates?.map(c => <option value={c} key={c} />)}</datalist>
          </label>
          <label>启动参数
            <textarea rows={2} placeholder="每行一个参数" value={draft.args.join("\n")}
              onChange={e => setDraft({ ...draft, args: e.target.value.split("\n") })} />
          </label>
          <label>输入方式
            <select value={draft.mode} onChange={e => setDraft({ ...draft, mode: e.target.value as Profile["mode"] })}>
              <option value="pipe">标准输入</option>
              <option value="dash">标准输入（追加 -）</option>
              <option value="argument">末尾参数</option>
            </select>
          </label>
          <div className="wide row">
            {editing && <button type="button" className="btn danger" disabled={busy} onClick={() => refresh("delete")}>移除</button>}
            <span className="spacer" />
            <button type="button" className="btn" onClick={() => {setEditing(null); setError("");}}>取消</button>
            <button className="btn primary" disabled={busy} type="submit">保存 Agent</button>
          </div>
        </form>
      )}
      {error && <div className="warn-text" role="alert">{error}</div>}
    </section>
  );
}
