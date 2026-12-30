import { useEffect, useRef, useState } from "react";
import { post } from "../api";
import { scientificError, scientificFileUrl } from "./scientificFiles";

type Format = "html" | "docx" | "markdown";
type Report = {
  ok: boolean; title: string; generated_at: string; files: Partial<Record<Format, string>>;
  summary: { figures: number; tables: number; scripts: number; manifests: number; detected_packages: string[] };
  methods: { en: string; zh: string; availability_en: string; availability_zh: string };
  markdown_preview: string;
};
const FORMATS: { id: Format; label: string }[] = [
  { id: "html", label: "HTML 离线交互报告" }, { id: "docx", label: "Word (.docx) 论文草稿" }, { id: "markdown", label: "Markdown" },
];
const TABS = ["English Methods (Nature)", "中文方法学草稿", "Data & Code Availability"];

export default function ExportReportModal({ sessionId, onClose }: { sessionId: string; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [formats, setFormats] = useState<Format[]>(["html", "docx", "markdown"]);
  const [author, setAuthor] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<Report | null>(null);
  const [tab, setTab] = useState(0);
  const [copied, setCopied] = useState(false);
  const alive = useRef(true);
  const lock = useRef(false);
  useEffect(() => {
    alive.current = true;
    dialog.current?.showModal();
    const element = dialog.current;
    return () => { alive.current = false; element?.close(); };
  }, []);
  const preview = result ? [result.methods.en, result.methods.zh, [result.methods.availability_en, result.methods.availability_zh].filter(Boolean).join("\n\n")][tab] : "";

  async function generate() {
    if (lock.current || !formats.length) return;
    lock.current = true;
    setBusy(true); setError(""); setResult(null); setCopied(false);
    try {
      const r = await post<Report>(`/api/sessions/${encodeURIComponent(sessionId)}/export-report`, { formats, author_name: author.trim() || undefined });
      if (!r.ok) throw new Error("科研报告生成失败");
      if (alive.current) setResult(r);
    } catch (e) { if (alive.current) setError(scientificError(e)); }
    finally { lock.current = false; if (alive.current) setBusy(false); }
  }

  async function copy() {
    try { await navigator.clipboard.writeText(preview); if (alive.current) setCopied(true); }
    catch { if (alive.current) setError("复制失败，请选中下方文本复制"); }
  }

  return <dialog ref={dialog} className="card scientific-report-modal" aria-labelledby="scientific-report-title" onCancel={e => { e.preventDefault(); onClose(); }} onClick={e => { if (e.target === dialog.current) { const bounds = dialog.current.getBoundingClientRect(); if (e.clientX < bounds.left || e.clientX > bounds.right || e.clientY < bounds.top || e.clientY > bounds.bottom) onClose(); } }}>
    <div className="scientific-stack">
      <div className="row wrap scientific-heading"><h2 id="scientific-report-title">📄 导出科研报告</h2><button type="button" className="btn sm" onClick={onClose}>关闭</button></div>
      <form className="scientific-stack" onSubmit={e => { e.preventDefault(); void generate(); }}>
        <div className="row wrap">{FORMATS.map(f => <label className="check-label" key={f.id}><input type="checkbox" checked={formats.includes(f.id)} disabled={busy} onChange={e => setFormats(v => e.target.checked ? [...v, f.id] : v.filter(id => id !== f.id))} />{f.label}</label>)}</div>
        <label className="scientific-field"><span>Author Name（可选）</span><input value={author} onChange={e => setAuthor(e.target.value)} disabled={busy} placeholder="作者姓名" /></label>
        <div><button className="btn primary" disabled={busy || !formats.length}>{busy ? "正在生成报告…" : "生成科研交付报告"}</button></div>
      </form>
      {error && <div className="scientific-error" role="alert">{error}</div>}
      {result && <div className="scientific-stack" aria-live="polite">
        <div className="row wrap"><b>{result.title}</b><span className="muted small">{result.generated_at}</span></div>
        <div className="row wrap"><span className="chip">图表数 {result.summary.figures}</span><span className="chip">结果表 {result.summary.tables}</span><span className="chip">脚本 {result.summary.scripts}</span><span className="chip">清单 {result.summary.manifests}</span><span className="chip">检出真实包 {result.summary.detected_packages.length}</span></div>
        {result.summary.detected_packages.length > 0 && <div className="row wrap">{result.summary.detected_packages.map(p => <span className="chip mono" key={p}>{p}</span>)}</div>}
        <div className="row wrap">{FORMATS.filter(f => result.files[f.id]).map(f => <div className="row" key={f.id}><a className="btn primary sm" href={scientificFileUrl(sessionId, result.files[f.id]!)} download>下载 {f.id === "markdown" ? "Markdown" : f.id.toUpperCase()}</a><a className="btn sm" href={scientificFileUrl(sessionId, result.files[f.id]!)} target="_blank" rel="noreferrer">打开 ↗</a></div>)}</div>
        <div className="row wrap" role="tablist" aria-label="方法学预览">{TABS.map((label, i) => <button type="button" role="tab" aria-selected={tab === i} aria-controls="methods-preview" id={`methods-tab-${i}`} className={`chip-btn ${tab === i ? "on" : ""}`} key={label} onClick={() => { setTab(i); setCopied(false); }}>{label}</button>)}</div>
        <div role="tabpanel" id="methods-preview" aria-labelledby={`methods-tab-${tab}`}><div className="row scientific-heading"><span className="muted small">{TABS[tab]}</span><button type="button" className="btn sm" disabled={!preview} onClick={() => void copy()}>{copied ? "已复制 ✓" : "复制"}</button></div><pre className="methods-preview" tabIndex={0}>{preview || "暂无内容"}</pre></div>
      </div>}
    </div>
  </dialog>;
}
