import { useEffect, useRef, useState } from "react";
import { api, patch, post } from "../api";
import { scientificError, scientificFileUrl } from "./scientificFiles";

type Input = { name: string; label?: string; required?: boolean; type?: string; default?: unknown };
type Stage = { step: number; title: string; purpose: string; qc_gate: string };
type ParamMeta = { label?: string; hint?: string; options?: string[] };
type Pipeline = {
  id: string;
  name: string;
  category: string;
  description: string;
  upstream_prerequisite?: string;
  scientific_notes?: string;
  stages?: Stage[];
  param_meta?: Record<string, ParamMeta>;
  inputs: Input[];
  outputs: string[];
  default_params: Record<string, unknown>;
};
type Run = {
  ok: boolean;
  run_dir: string;
  manifest_path: string;
  qc_summary: Record<string, unknown>;
  tables: string[];
  figures: { path: string; svg_path?: string; audit?: { similarity_score?: number; passed?: boolean; issues?: unknown[] } }[];
};

const TITLES: Record<string, string> = {
  bulk_rnaseq_deg: "Bulk RNA-seq 差异表达",
  pathway_enrichment_sop: "差异基因通路富集 ORA",
  survival_clinical_sop: "KM 生存分析",
  singlecell_qc_sop: "单细胞 QC & Marker",
};

const CATEGORY_ZH: Record<string, string> = {
  transcriptomics: "转录组",
  pathways: "通路富集",
  clinical: "临床生存",
  singlecell: "单细胞",
};

const OPTION_ZH: Record<string, string> = {
  all: "全部显著基因 (all)",
  up: "仅上调基因 (up)",
  down: "仅下调基因 (down)",
  median: "中位数切分 (median)",
  quartile: "上下四分位切分 (quartile)",
};

export default function BioPipelinesPanel({ sessionId, onSendToChat }: {
  sessionId: string;
  onSendToChat: (prompt: string, attachments?: string[]) => void;
}) {
  const [catalog, setCatalog] = useState<Pipeline[]>([]);
  const [selected, setSelected] = useState<Pipeline | null>(null);
  const [values, setValues] = useState<Record<string, string>>({});
  const [files, setFiles] = useState<{ path: string; name: string }[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [fileError, setFileError] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<Run | null>(null);
  const alive = useRef(true);
  const lock = useRef(false);
  const [reload, setReload] = useState(0);

  function select(pipeline: Pipeline) {
    setSelected(pipeline);
    const initial = { ...pipeline.default_params };
    pipeline.inputs.forEach(input => { if (initial[input.name] === undefined) initial[input.name] = input.default ?? ""; });
    setValues(Object.fromEntries(Object.entries(initial).map(([key, value]) => [key, typeof value === "string" ? value : JSON.stringify(value) ?? ""])));
    setResult(null);
    setError("");
  }

  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError("");
    api<{ pipelines: Pipeline[] }>("/api/pipelines/catalog").then(r => {
      if (cancelled) return;
      if (r.pipelines.some(p => !p.inputs.every(i => i && typeof i === "object" && typeof i.name === "string"))) throw new Error("SOP 目录输入格式不兼容，请更新后端");
      setCatalog(r.pipelines);
      if (r.pipelines[0]) select(r.pipelines[0]);
    }).catch(e => { if (!cancelled) setError(scientificError(e)); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [reload]);

  useEffect(() => {
    if (!sessionId) return;
    let cancelled = false;
    setFileError("");
    api<{ files: { path: string; name: string }[] }>(`/api/files?session_id=${encodeURIComponent(sessionId)}`).then(r => {
      if (!cancelled) setFiles(r.files.filter(f => /\.(tsv|csv|gmt)$/i.test(f.path)));
    }).catch(e => { if (!cancelled) setFileError(scientificError(e)); });
    return () => { cancelled = true; };
  }, [sessionId, reload, result]);

  const fields: Input[] = selected ? [
    ...selected.inputs,
    ...Object.keys(selected.default_params).filter(name => !selected.inputs.some(i => i.name === name)).map(name => ({ name })),
  ] : [];

  async function run() {
    if (!selected || !sessionId || lock.current) return;
    setError("");
    const params: Record<string, unknown> = { ...selected.default_params };
    try {
      for (const input of fields) {
        const value = values[input.name] ?? "";
        if (input.required && !value.trim()) throw new Error(`请填写 ${input.label || selected.param_meta?.[input.name]?.label || input.name}`);
        if (!value.trim()) { if (!input.required) delete params[input.name]; continue; }
        const fallback = selected.default_params[input.name] ?? input.default;
        if (["number", "integer", "float", "int"].includes(input.type || "") || typeof fallback === "number") {
          const number = Number(value);
          if (!Number.isFinite(number) || (["integer", "int"].includes(input.type || "") && !Number.isInteger(number))) throw new Error(`${input.label || selected.param_meta?.[input.name]?.label || input.name} 需要有效数字`);
          params[input.name] = number;
        } else if (input.type === "boolean" || typeof fallback === "boolean") params[input.name] = value === "true";
        else if (["array", "object", "json"].includes(input.type || "") || (fallback !== null && typeof fallback === "object")) params[input.name] = JSON.parse(value);
        else params[input.name] = value;
      }
      lock.current = true;
      setBusy(true);
      setResult(null);
      const r = await post<Run>("/api/pipelines/run", { session_id: sessionId, pipeline_id: selected.id, params });
      if (!r.ok) throw new Error("SOP 运行失败，请检查参数与执行环境");
      if (alive.current) setResult(r);
    } catch (e) { if (alive.current) setError(scientificError(e)); }
    finally { lock.current = false; if (alive.current) setBusy(false); }
  }

  const raw = (path: string) => scientificFileUrl(sessionId, path);
  async function guideInChat() {
    if (!selected || !sessionId || lock.current) return;
    lock.current = true;
    setBusy(true);
    setError("");
    try {
      await patch(`/api/sessions/${encodeURIComponent(sessionId)}`, { sop_id: selected.id });
      onSendToChat(`请按标准 SOP「${selected.name}」逐步引导我。先核对当前数据阶段（若为原始测序数据则从上游开始），每一步开始前询问并等待我的确认。以下只是待核对的参数草稿，不代表已确认或已执行：\n${JSON.stringify(values, null, 2)}`);
    } catch (e) { if (alive.current) setError(scientificError(e)); }
    finally { lock.current = false; if (alive.current) setBusy(false); }
  }

  return <section className="card scientific-panel" aria-label="标准 SOP 流水线">
    <div className="row wrap scientific-heading"><b>🧪 标准 SOP 流水线</b><button className="btn sm" disabled={busy || loading} onClick={() => setReload(v => v + 1)}>刷新目录与文件</button></div>
    {loading && <div className="muted" role="status">加载 SOP…</div>}
    <div className="sop-catalog">{catalog.map(p => <button key={p.id} className={`sop-choice ${selected?.id === p.id ? "active" : ""}`} disabled={busy} onClick={() => select(p)} aria-pressed={selected?.id === p.id} title={p.scientific_notes || p.description}><b>{TITLES[p.id] || p.name}</b><span className="muted small">{CATEGORY_ZH[p.category] || p.category}</span></button>)}</div>
    {!loading && !catalog.length && !error && <div className="muted">暂无可用 SOP</div>}
    {selected && (
      <>
        {(selected.upstream_prerequisite || selected.scientific_notes || (selected.stages && selected.stages.length > 0)) && (
          <div className="sop-brief">
            {selected.upstream_prerequisite && (
              <div className="sop-brief-note">
                <b>上游前置：</b>
                <span>{selected.upstream_prerequisite}</span>
              </div>
            )}
            {selected.stages && selected.stages.length > 0 && (
              <ol className="sop-stages">
                {selected.stages.map(st => (
                  <li key={st.step} className="sop-stage">
                    <div className="sop-stage-head">
                      <span className="sop-stage-num">{st.step}</span>
                      <b>{st.title}</b>
                    </div>
                    <div className="small muted">{st.purpose}</div>
                    <div className="sop-stage-gate">质控：{st.qc_gate}</div>
                  </li>
                ))}
              </ol>
            )}
            {selected.scientific_notes && (
              <div className="small muted">{selected.scientific_notes}</div>
            )}
          </div>
        )}
        <form className="scientific-stack" onSubmit={e => { e.preventDefault(); void run(); }}>
          <div className="scientific-fields">{fields.map(input => {
            const fallback = selected.default_params[input.name] ?? input.default;
            const meta = selected.param_meta?.[input.name];
            const boolean = input.type === "boolean" || typeof fallback === "boolean";
            const options = meta?.options;
            const file = /path|file|matrix|counts|metadata|table/i.test(input.name) || input.type === "file" || input.type === "path";
            const fieldLabel = input.label || meta?.label || input.name;
            return <label className="scientific-field" key={input.name} title={meta?.hint || ""}>
              <span>{fieldLabel}{input.required ? " *" : ""}</span>
              {boolean ? (
                <select disabled={busy} value={values[input.name] || "false"} onChange={e => setValues(v => ({ ...v, [input.name]: e.target.value }))}>
                  <option value="true">是</option>
                  <option value="false">否</option>
                </select>
              ) : options && options.length > 0 ? (
                <select disabled={busy} value={values[input.name] || options[0]} onChange={e => setValues(v => ({ ...v, [input.name]: e.target.value }))}>
                  {options.map(opt => <option key={opt} value={opt}>{OPTION_ZH[opt] || opt}</option>)}
                </select>
              ) : (
                <input disabled={busy} required={input.required} value={values[input.name] || ""} onChange={e => setValues(v => ({ ...v, [input.name]: e.target.value }))} />
              )}
              {meta?.hint && <small className="muted">{meta.hint}</small>}
              {file && files.length > 0 && <div className="scientific-file-picks">{files.map(f => <button type="button" className="chip-btn" key={f.path} disabled={busy} title={f.path} onClick={() => setValues(v => ({ ...v, [input.name]: f.path }))}>{f.name || f.path}</button>)}</div>}
            </label>;
          })}</div>
          {fileError && <div className="small muted" role="status">工作区文件：{fileError}</div>}
          {!sessionId && <div className="muted">请先选择会话</div>}
          <div className="row wrap"><button type="button" className="btn primary" disabled={busy || !sessionId} onClick={() => void guideInChat()}>💬 在对话中逐步运行</button><button className="btn" disabled={busy || !sessionId}>{busy ? "SOP 处理中…" : "▶ 直接运行标准 SOP"}</button>{selected.outputs.map(o => <span className="chip" key={o}>{o}</span>)}</div>
        </form>
      </>
    )}
    {error && <div className="scientific-error" role="alert">{error}</div>}
    {result && <div className="scientific-stack" aria-live="polite">
      <div className="row wrap"><span className="chip ok">SOP 已完成</span><span className="mono small">{result.run_dir}</span></div>
      {Array.isArray(result.qc_summary?.qc_warnings) && (result.qc_summary.qc_warnings as string[]).map((w, i) => (
        <div className="banner" key={i}>⚠ {w}</div>
      ))}
      {typeof result.qc_summary?.id_hint === "string" && result.qc_summary.id_hint && (
        <div className="banner">💡 {result.qc_summary.id_hint}</div>
      )}
      <div className="artifact-grid">{result.figures.map(f => <article className="artifact-card" key={f.path}>
        <a href={raw(f.path)} target="_blank" rel="noreferrer"><img className="scientific-figure" src={raw(f.path)} alt={f.path} loading="lazy" /></a>
        <div className="row wrap"><span className={`chip ${f.audit?.passed ? "ok" : ""}`} title={JSON.stringify(f.audit?.issues || [])}>plot_critic · {f.audit?.similarity_score ?? "待评估"}{f.audit?.similarity_score != null ? " 分" : ""}{f.audit?.passed ? " ✓" : ""}</span><a className="btn sm" href={raw(f.path)} download>PNG</a>{f.svg_path && <a className="btn sm" href={raw(f.svg_path)} download>SVG</a>}</div>
      </article>)}</div>
      <div className="row wrap">{[...result.tables, result.manifest_path].filter(Boolean).map(path => <a className="chip-btn" key={path} href={raw(path)} target="_blank" rel="noreferrer" title={path}>{path.split("/").pop()} ↗</a>)}</div>
      <button className="btn" onClick={() => onSendToChat(`请解读标准 SOP「${selected?.name}」的结果、QC 与生物学结论。\n运行目录：${result.run_dir}\nQC：${JSON.stringify(result.qc_summary)}\n清单：${result.manifest_path}`, [...result.figures.map(f => f.path), ...result.tables, result.manifest_path].filter(Boolean))}>💬 送入对话解读</button>
    </div>}
  </section>;
}
