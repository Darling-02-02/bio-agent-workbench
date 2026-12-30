import { useEffect, useRef, useState } from "react";
import { api, post } from "../api";
import { scientificError, scientificFileUrl } from "./scientificFiles";

type Reproduction = {
  ok: boolean; passed: boolean; best_round: number; best_score: number;
  final_png: string; final_svg: string; final_script: string;
  visual_spec: { aspect_ratio?: number; palette_hex?: string[]; background_type?: string };
  rounds: { round: number; similarity_score?: number; passed: boolean; exec_ok: boolean; error?: string; audit?: { issues?: unknown[] } }[];
};

export default function AutoReproducePanel({ sessionId, referencePath, dataPath, userPrompt, disabled, onOpenScript, onSendToChat }: {
  sessionId: string; referencePath: string; dataPath: string; userPrompt: string; disabled: boolean;
  onOpenScript: (code: string) => void;
  onSendToChat: (prompt: string, attachments?: string[]) => void;
}) {
  const [maxRounds, setMaxRounds] = useState(3);
  const [agent, setAgent] = useState("codex");
  const [busy, setBusy] = useState(false);
  const [opening, setOpening] = useState(false);
  const [result, setResult] = useState<Reproduction | null>(null);
  const [error, setError] = useState("");
  const alive = useRef(true);
  const lock = useRef(false);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const raw = (path: string) => scientificFileUrl(sessionId, path);

  async function reproduce() {
    if (disabled || lock.current || !referencePath || !sessionId) return;
    lock.current = true;
    setBusy(true); setError(""); setResult(null);
    try {
      const r = await post<Reproduction>("/api/plot/auto-reproduce", {
        session_id: sessionId, reference_path: referencePath,
        data_path: dataPath.trim() || undefined, user_prompt: userPrompt.trim() || undefined,
        agent_id: agent, max_rounds: maxRounds, pass_score: 85,
      });
      if (!r.ok) throw new Error("自动复现失败，请检查 Agent 与运行环境");
      if (alive.current) setResult(r);
    } catch (e) { if (alive.current) setError(scientificError(e)); }
    finally { lock.current = false; if (alive.current) setBusy(false); }
  }

  async function openScript() {
    if (!result?.final_script || opening) return;
    setOpening(true); setError("");
    try {
      const code = await api<string>(raw(result.final_script));
      if (alive.current) onOpenScript(code);
    } catch (e) { if (alive.current) setError(scientificError(e)); }
    finally { if (alive.current) setOpening(false); }
  }

  return <div className="scientific-stack auto-reproduce-panel">
    <div className="row wrap">
      <label className="small">最大轮次 <select aria-label="最大轮次" value={maxRounds} disabled={busy} onChange={e => setMaxRounds(Number(e.target.value))}>{[1, 2, 3, 4, 5].map(n => <option key={n} value={n}>{n}</option>)}</select></label>
      <label className="small">Agent <select aria-label="复现 Agent" value={agent} disabled={busy} onChange={e => setAgent(e.target.value)}>{["codex", "dsh", "claude"].map(a => <option key={a} value={a}>{a}</option>)}</select></label>
      <button type="button" className="btn primary" disabled={disabled || busy || !referencePath || !sessionId} onClick={() => void reproduce()}>{busy ? "多轮自检中…" : "🔁 多轮自动复现"}</button>
    </div>
    {busy && <span className="muted small" role="status">执行、审图与修正中 · 最多 {maxRounds} 轮</span>}
    {error && <div className="scientific-error" role="alert">{error}</div>}
    {result && <div className="scientific-stack" aria-live="polite">
      <div className="row wrap"><span className={`chip ${result.passed ? "ok" : ""}`}>{result.passed ? "通过自检 ✓" : "未达阈值"} · 最佳 R{result.best_round} · {result.best_score} 分</span><span className="chip">长宽比 {result.visual_spec?.aspect_ratio ?? "—"}</span>
        {result.visual_spec?.palette_hex?.map((color, i) => <span className="palette-color" key={`${color}-${i}`}><i style={{ backgroundColor: /^#[0-9a-f]{3,8}$/i.test(color) ? color : "transparent" }} />{color}</span>)}
      </div>
      <div className="row wrap" aria-label="各轮自检结果">{result.rounds.map((r, i) => <span className="row" key={r.round}>{i > 0 && <span aria-hidden="true">→</span>}<span className={`chip ${r.passed ? "ok" : ""}`} title={r.error || JSON.stringify(r.audit?.issues || [])}>R{r.round}: {r.exec_ok ? `${r.similarity_score ?? "—"}分` : "执行失败"}{r.passed ? " ✓" : ""}</span></span>)}</div>
      {result.rounds.filter(r => r.error).map(r => <div className="scientific-error small" key={r.round}>R{r.round}：{r.error}</div>)}
      {result.final_png && <a href={raw(result.final_png)} target="_blank" rel="noreferrer"><img className="scientific-figure" src={raw(result.final_png)} alt="最佳轮次复现图" /></a>}
      <div className="row wrap">
        {result.final_png && <a className="btn sm" href={raw(result.final_png)} download>下载 PNG</a>}
        {result.final_svg && <a className="btn sm" href={raw(result.final_svg)} download>下载 SVG</a>}
        <button type="button" className="btn sm" disabled={!result.final_script || opening} onClick={() => void openScript()}>{opening ? "加载脚本…" : "打开脚本到编辑器"}</button>
        <button type="button" className="btn sm" onClick={() => onSendToChat(`请解读参考图自动复现结果，并检查科学表达与剩余差异。\n最佳轮次：R${result.best_round}，${result.best_score} 分，${result.passed ? "通过" : "未达阈值"}。\n${JSON.stringify(result.rounds)}\n脚本：${result.final_script}`, [referencePath, result.final_png, result.final_svg, result.final_script].filter(Boolean))}>发送到对话</button>
      </div>
    </div>}
  </div>;
}
