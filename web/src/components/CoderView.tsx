import ExecutionGate from "./ExecutionGate";
import { useEffect, useRef, useState } from "react";
import { api, post } from "../api";
import type { ComputeInfo, EnvInfo, Session, ToastItem } from "../types";

type Cell = { type: "code" | "markdown"; language?: string; source: string; output?: string; failure?: {result: RunResult; code: string; language: string; compute: string; workspace: string} };
type RunResult = { ok: boolean; exit_code: number; stdout: string; stderr: string; duration_ms: number; cwd: string; task_id?: string };

const SAMPLES: Record<string, string> = {
  python: "import sys, platform\nprint('python', platform.python_version())\nprint('hello from bioinformatics workbench')\n",
  r: "cat('hello from R\\n')\nprint(sessionInfo()$R.version$version.string)\n",
  bash: "echo hello from bash\nuname -a 2>/dev/null || echo Windows\n",
  javascript: "console.log('hello from node');\nconsole.log(1 + 2);\n",
};

const LANG_LABEL: Record<string, string> = { python: "Python", r: "R", bash: "Bash", javascript: "JavaScript" };

function prettyResult(r: RunResult) {
  const lines = [
    `[exit] ${r.exit_code} · ${r.duration_ms} ms · ${r.ok ? "OK" : "FAILED"}`,
    `[cwd] ${r.cwd}`,
  ];
  if (r.stdout) lines.push("--- stdout ---", r.stdout);
  if (r.stderr) lines.push("--- stderr ---", r.stderr);
  return lines.join("\n");
}

export default function CoderView({
  session,
  computes,
  notify,
  onRefreshUser,
  onOpenWorkspace,
  pendingCode, consumePendingCode, onSendToChat,
}: {
  pendingCode: {code: string; language: string} | null;
  consumePendingCode: () => void;
  onSendToChat: (prompt: string) => void;
  session: Session | null;
  computes: ComputeInfo[];
  notify: (text: string, type?: ToastItem["type"]) => void;
  onRefreshUser: () => Promise<void>;
  onOpenWorkspace?: () => void;
}) {
  const [failure, setFailure] = useState<Cell["failure"]>();
  const cellLock = useRef(false);
  const [cellRunning, setCellRunning] = useState(false);
  const [allRunning, setAllRunning] = useState(false);
  function debug(f: NonNullable<Cell["failure"]>) {
    onSendToChat(`请定位并修复以下脚本，解释原因并返回可运行的完整代码。不要自动运行。
语言：${f.language}
工作区：${f.workspace}
算力：${f.compute}
退出码：${f.result.exit_code}
代码：
${f.code}
stdout：
${f.result.stdout}
stderr：
${f.result.stderr}`);
  }
  useEffect(() => { if (pendingCode) { const aliases: Record<string,string> = {py:"python", R:"r", sh:"bash", shell:"bash", js:"javascript"}; const lang = aliases[pendingCode.language] || pendingCode.language.toLowerCase(); setCode(pendingCode.code); setLanguage(LANG_LABEL[lang] ? lang : "python"); setFailure(undefined); consumePendingCode(); } }, [pendingCode]);
  const [compute, setCompute] = useState(session?.compute || "local");
  const [gated, setGated] = useState(false);
  useEffect(() => { setCompute(session?.compute || "local"); }, [session?.id, session?.compute]);
  const [language, setLanguage] = useState("python");
  const [code, setCode] = useState(SAMPLES.python);
  const [output, setOutput] = useState("// 运行结果将显示在这里。\n// 真实执行：本机 Python / R / Node / Bash（取决于系统是否安装）。");
  const [running, setRunning] = useState(false);
  const [cells, setCells] = useState<Cell[]>([]);
  const [saving, setSaving] = useState(false);
  const [envs, setEnvs] = useState<EnvInfo[]>([]);
  const [envId, setEnvId] = useState("local");

  useEffect(() => {
    let cancelled = false;
    api<{ envs: EnvInfo[] }>("/api/envs")
      .then((r) => {
        if (cancelled) return;
        setEnvs(r.envs || []);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!session?.id) return;
    (async () => {
      try {
        const r = await api<{ cells: Cell[] }>(`/api/coder/notebook?session_id=${encodeURIComponent(session.id)}`);
        setCells(r.cells || []);
      } catch (e: any) {
      if (e?.status === 403) setGated(true);
        notify("加载 Notebook 失败：" + (e?.message || String(e)), "bad");
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session?.id]);

  async function runCode() {
    if (!session) {
      notify("请先选择会话", "warn");
      return;
    }
    if (!code.trim()) {
      notify("代码不能为空", "warn");
      return;
    }
    setRunning(true);
    setOutput("运行中…");
    setFailure(undefined);
    try {
      const r = await post<RunResult>("/api/coder/run", { session_id: session.id, language, code, timeout: 30, compute, env_id: compute.startsWith("ssh:") ? undefined : envId });
      setOutput(prettyResult(r));
      setFailure(r.ok ? undefined : {result:r,code,language,compute,workspace:session.effective_work_dir || session.work_dir || "默认工作区"});
      notify(r.ok ? "运行完成" : "运行失败，查看输出", r.ok ? "ok" : "warn");
      onRefreshUser();
    } catch (e: any) {
      if (e?.status === 403) setGated(true);
      setOutput("运行失败：" + (e?.message || String(e)));
      notify("运行失败：" + (e?.message || String(e)), "bad");
    } finally {
      setRunning(false);
    }
  }

  async function saveNotebook() {
    if (!session) return;
    setSaving(true);
    try {
      await post("/api/coder/notebook", { session_id: session.id, cells });
      notify("Notebook 已保存", "ok");
    } catch (e: any) {
      if (e?.status === 403) setGated(true);
      notify("保存失败：" + (e?.message || String(e)), "bad");
    } finally {
      setSaving(false);
    }
  }

  async function runCell(index: number) {
    if (!session) {
      notify("请先选择会话", "warn");
      return;
    }
    if (cellLock.current) return;
    const cell = cells[index];
    if (cell.type !== "code") return;
    cellLock.current = true;
    setCellRunning(true);
    setCells((prev) => prev.map((c, i) => (i === index ? { ...c, output: "运行中…", failure: undefined } : c)));
    try {
      const r = await post<RunResult>("/api/coder/notebook/cell-run", {
        session_id: session.id,
        language: cell.language || "python",
        code: cell.source,
        timeout: 30,
        compute,
        env_id: compute.startsWith("ssh:") ? undefined : envId,
      });
      setCells((prev) => prev.map((c, i) => (i === index ? { ...c, output: prettyResult(r), failure: r.ok ? undefined : {result:r,code:cell.source,language:cell.language || "python",compute,workspace:session.effective_work_dir || session.work_dir || "默认工作区"} } : c)));
      onRefreshUser();
    } catch (e: any) {
      if (e?.status === 403) setGated(true);
      setCells((prev) => prev.map((c, i) => (i === index ? { ...c, output: "失败：" + (e?.message || String(e)) } : c)));
    } finally { cellLock.current = false; setCellRunning(false); }
  }

  function updateCell(index: number, patch: Partial<Cell>) {
    setCells((prev) => prev.map((c, i) => (i === index ? { ...c, ...patch } : c)));
  }

  return (
    <div className="page coder-page">
      <div className="page-head">
        <div>
          <h2>代码者</h2>
          <p className="muted">真实代码执行：会话工作区 + 子进程 + 超时。支持 Python / R / Node / Bash（按系统可用性）。</p>
        </div>
        <div className="row wrap">
          <span className="chip">会话：{session?.title || "—"}</span>
          <span className="chip" title={session?.effective_work_dir || ""}>
            工作区：{session?.effective_work_dir || `server/data/workspaces/session-${session?.id?.slice(0, 8) || "…"}`}
          </span>
          {onOpenWorkspace && (
            <button className="btn sm" onClick={onOpenWorkspace} disabled={!session}>指定工作区</button>
          )}
        </div>
      </div>

      {gated && <ExecutionGate />}
      <div className="coder-layout">
        <div className="card coder-card">
          <div className="row wrap">
            <select value={language} onChange={(e) => { setLanguage(e.target.value); setCode(SAMPLES[e.target.value] || ""); }}>
              {Object.entries(LANG_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
            <label>计算目标<select value={compute} onChange={(e) => setCompute(e.target.value)}><option value="local">本机 (local)</option>{computes.filter(c => c.id.startsWith("ssh:")).map(c => <option key={c.id} value={c.id}>{c.label}</option>)}</select></label>
            {compute.startsWith("ssh:") && <span className="chip ok">远端执行 · 使用主机配置目录/Conda</span>}
            <select disabled={compute.startsWith("ssh:")} value={envId} onChange={(e) => setEnvId(e.target.value)} title="Python 执行环境">
              <option value="local">本机系统 Python</option>
              {envs.filter((e) => e.kind !== "system").map((e) => (
                <option key={e.id} value={e.id}>{e.name}</option>
              ))}
            </select>
            <button className="btn primary" onClick={runCode} disabled={running || allRunning || cellRunning}>{running ? "运行中…" : "▶ 运行"}</button>
            <button className="btn" onClick={() => setCode(SAMPLES[language] || "")}>重置示例</button>
            <span className="muted small">超时 30s · 真实执行</span>
          </div>
          <textarea className="code-editor" spellCheck={false} value={code} onChange={(e) => setCode(e.target.value)} />
          {failure && <button className="btn" onClick={() => debug(failure)}>🔧 让 Agent 自动修错</button>}
          <pre className="output-box">{output}</pre>
        </div>

        <div className="card notebook-card">
          <div className="row wrap">
            <b>Notebook</b>
            <button className="btn sm primary" disabled={allRunning || running || cellRunning || !session} onClick={async () => {setAllRunning(true); try {for(let i=0;i<cells.length;i++) if(cells[i].type === "code") await runCell(i);} finally {setAllRunning(false);}}}>{allRunning ? "运行中…" : "▶ 运行全部单元"}</button>
            <button className="btn sm" onClick={() => setCells((p) => [...p, { type: "code", language: "python", source: "# new cell\nprint('hello')" }])}>＋ 代码单元</button>
            <button className="btn sm" onClick={() => setCells((p) => [...p, { type: "markdown", source: "## 新 Markdown 单元\n\n说明文字" }])}>＋ Markdown</button>
            <button className="btn sm" onClick={saveNotebook} disabled={saving || !session}>{saving ? "保存中…" : "保存"}</button>
          </div>
          <div className="notebook-cells">
            {cells.map((c, i) => (
              <div key={i} className="nb-cell">
                <div className="nb-head">
                  <span>{c.type === "markdown" ? "MD" : "CODE"} · {i + 1}</span>
                  {c.type === "code" && (
                    <>
                      <select value={c.language || "python"} onChange={(e) => updateCell(i, { language: e.target.value })}>
                        {Object.entries(LANG_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                      </select>
                      <button className="btn sm" disabled={allRunning || running || cellRunning} onClick={() => runCell(i)}>▶ 运行</button>
                    </>
                  )}
                </div>
                <textarea
                  className="nb-source"
                  spellCheck={false}
                  rows={c.type === "markdown" ? 3 : 4}
                  value={c.source}
                  onChange={(e) => updateCell(i, { source: e.target.value })}
                />
                {c.failure && <button className="btn sm" onClick={() => debug(c.failure!)}>🔧 让 Agent 自动修错</button>}
                {c.type === "code" && <pre className="nb-out">{c.output || "（未运行）"}</pre>}
              </div>
            ))}
            {cells.length === 0 && <div className="empty">Notebook 为空，点上方添加单元。</div>}
          </div>
        </div>
      </div>
    </div>
  );
}
