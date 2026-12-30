import { useEffect, useState } from "react";
import { api, post, put } from "../api";
import type { LitReport, ToastItem } from "../types";

type ScanFlag = {
  severity: "red" | "orange" | "yellow" | "green";
  code: string;
  source: string;
  message: string;
};

type ScanResultItem = {
  raw: string;
  level: "red" | "orange" | "yellow" | "green";
  verdict: string;
  verified: boolean;
  title: string;
  authors: string;
  journal: string;
  year: string;
  doi: string;
  pmid: string;
  cited_by: number | null;
  pubpeer_comments: number | null;
  flags: ScanFlag[];
  links: { doi: string; pubmed: string; pubpeer: string };
};

type ScanResponse = {
  ok: boolean;
  summary: { total: number; red: number; orange: number; yellow: number; green: number };
  results: ScanResultItem[];
  report_markdown: string;
};

type GengStatus = {
  available: boolean;
  script_path: string;
  deps: Record<string, boolean>;
  missing_deps: string[];
  install_hint: string;
};

type GengSignal = {
  severity: string;
  category: string;
  type?: string;
  location?: string;
  explanation?: string;
  stat?: string;
};

type GengResult = {
  ok: boolean;
  run_id: string;
  summary: { total: number; high: number; medium: number; low: number; categories?: Record<string, number> };
  signals: GengSignal[];
  references_summary?: Record<string, unknown>;
  images_summary?: Record<string, unknown>;
  artifacts?: string[];
  agent_review_prompt?: string;
  stderr_tail?: string;
};

const SEV_META: Record<"high" | "medium" | "low", { label: string; cls: string }> = {
  high: { label: "高危", cls: "red" },
  medium: { label: "中危", cls: "orange" },
  low: { label: "低危", cls: "yellow" },
};

function sevKey(sev: string): "high" | "medium" | "low" {
  const s = (sev || "").toLowerCase();
  if (s.includes("high") || s.includes("crit") || s.includes("高") || s.includes("严重")) return "high";
  if (s.includes("med") || s.includes("中")) return "medium";
  return "low";
}

function copyToClipboard(text: string): Promise<boolean> {
  if (navigator.clipboard?.writeText) {
    return navigator.clipboard.writeText(text).then(() => true).catch(() => legacyCopy(text));
  }
  return Promise.resolve(legacyCopy(text));
}

function legacyCopy(text: string): boolean {
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    return ok;
  } catch {
    return false;
  }
}

function flattenStats(obj?: Record<string, unknown>) {
  if (!obj) return [];
  const out: { k: string; v: string }[] = [];
  for (const [k, v] of Object.entries(obj)) {
    if (v === null || v === undefined || v === "") continue;
    if (Array.isArray(v)) {
      if (v.length) out.push({ k, v: `${v.length} 条` });
    } else if (typeof v === "object") {
      for (const [k2, v2] of Object.entries(v as Record<string, unknown>)) {
        if (typeof v2 === "number" || typeof v2 === "string" || typeof v2 === "boolean") {
          out.push({ k: `${k}.${k2}`, v: String(v2) });
        }
      }
    } else {
      out.push({ k, v: String(v) });
    }
  }
  return out.slice(0, 10);
}

type Props = {
  notify: (text: string, type?: ToastItem["type"]) => void;
  onSendToChat: (prompt: string) => void;
  reportsToScan?: LitReport[];
  autoScanTrigger?: number;
};

export default function RefScannerPanel({ notify, onSendToChat, reportsToScan, autoScanTrigger }: Props) {
  const [tab, setTab] = useState<"scan" | "geng">("scan");
  const [text, setText] = useState("");
  const [scanning, setScanning] = useState(false);
  const [result, setResult] = useState<ScanResponse | null>(null);
  const [onlyRisky, setOnlyRisky] = useState(false);
  const [blOpen, setBlOpen] = useState(false);
  const [blacklist, setBlacklist] = useState("");
  const [savingBl, setSavingBl] = useState(false);

  useEffect(() => {
    api<{ text: string }>("/api/literature/blacklist")
      .then((r) => setBlacklist(r.text || ""))
      .catch(() => {});
  }, []);

  async function runScan(overrideItems?: LitReport[]) {
    const itemsPayload = overrideItems?.length
      ? overrideItems.map((r) => ({ pmid: r.pmid, title: r.title, abstract: r.abstract }))
      : undefined;
    if (!itemsPayload && !text.trim()) {
      notify("请先粘贴 DOI / PMID / 参考文献列表或 BibTeX", "warn");
      return;
    }
    setScanning(true);
    try {
      const res = await post<ScanResponse>("/api/literature/scan", {
        text: itemsPayload ? "" : text,
        items: itemsPayload,
        blacklist_text: blacklist,
      });
      setResult(res);
      const { total, red, orange } = res.summary;
      notify(
        red + orange > 0
          ? `扫雷完成（${total} 篇）：发现 ${red} 篇硬雷、${orange} 篇高危`
          : `扫雷完成（${total} 篇）：暂未发现撤稿或高危文献`,
        red > 0 ? "bad" : orange > 0 ? "warn" : "ok"
      );
    } catch (e: any) {
      notify("扫雷失败：" + (e?.message || String(e)), "bad");
    } finally {
      setScanning(false);
    }
  }

  useEffect(() => {
    if (autoScanTrigger && reportsToScan && reportsToScan.length > 0) {
      void runScan(reportsToScan);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoScanTrigger]);

  async function saveBlacklist() {
    setSavingBl(true);
    try {
      const r = await put<{ count: number }>("/api/literature/blacklist", { text: blacklist });
      notify(`自定义预警期刊名单已保存（共 ${r.count} 条）`, "ok");
    } catch (e: any) {
      notify("保存失败：" + (e?.message || String(e)), "bad");
    } finally {
      setSavingBl(false);
    }
  }

  function downloadReport() {
    if (!result?.report_markdown) return;
    const blob = new Blob([result.report_markdown], { type: "text/markdown;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `reference-integrity-scan-${new Date().toISOString().slice(0, 10)}.md`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    notify("已导出参考文献扫雷报告（Markdown）", "ok");
  }

  function askReplacement(item: ScanResultItem) {
    const reasons = item.flags.map((f) => `- [${f.source}] ${f.message}`).join("\n");
    onSendToChat(
      `下面这篇参考文献在「参考文献扫雷」中被标为「${item.verdict}」，我准备将其从论文中剔除，请帮我推荐 3–5 篇同论点/同方法、高可信度且无撤稿/PubPeer 争议的顶刊替代文献（优先附带公开数据与代码库，给出精确标题、期刊、年份、DOI/PMID 及替代理由）：\n\n` +
        `- 原文献：${item.title}\n` +
        (item.journal ? `- 期刊/年份：${item.journal} (${item.year || "—"})\n` : "") +
        (item.doi ? `- DOI：${item.doi}\n` : "") +
        (reasons ? `\n命中风险证据：\n${reasons}` : "")
    );
  }

  function askDeepAudit(item: ScanResultItem) {
    onSendToChat(
      `请帮我对这篇参考文献做深度学术诚信与方法学体检（检查是否存在统计硬伤、样本量过小、生信套壳水文、缺乏独立队列验证或数据/代码不可复现等未来可能被 AI 复审核查淘汰的隐患）：\n\n` +
        `- 标题：${item.title}\n` +
        `- 期刊/年份：${item.journal || "—"} (${item.year || "—"})\n` +
        (item.doi ? `- DOI：${item.doi}\n` : "") +
        (item.pmid ? `- PMID：${item.pmid}\n` : "")
    );
  }

  const visible = (result?.results || []).filter((r) => (!onlyRisky ? true : r.level !== "green"));

  return (
    <div className="ref-scan-wrap">
      <div className="cat-chips" style={{ marginBottom: 10 }}>
        <button type="button" className={"chip-btn" + (tab === "scan" ? " on" : "")} onClick={() => setTab("scan")}>
          ⚡ 轻量引文扫雷
        </button>
        <button type="button" className={"chip-btn" + (tab === "geng" ? " on" : "")} onClick={() => setTab("geng")}>
          🔬 深度论文打假 (geng-skills)
        </button>
      </div>

      {tab === "scan" ? (
      <>
      <div className="card">
        <div className="row wrap" style={{ justifyContent: "space-between", marginBottom: 8 }}>
          <h3 style={{ margin: 0 }}>💣 参考文献扫雷</h3>
          <div className="row wrap">
            <button type="button" className="btn sm" onClick={() => setBlOpen((v) => !v)}>
              {blOpen ? "收起预警期刊名单 ▲" : "⚙ 自定义预警期刊名单"}
            </button>
          </div>
        </div>

        {blOpen && (
          <div className="ref-scan-bl">
            <div className="row wrap" style={{ justifyContent: "space-between", marginBottom: 6 }}>
              <span className="small"><b>自定义预警期刊 / 黑名单</b>（每行一个期刊或 ISSN）</span>
              <button type="button" className="btn sm primary" onClick={saveBlacklist} disabled={savingBl}>
                {savingBl ? "保存中…" : "保存名单"}
              </button>
            </div>
            <textarea
              rows={4}
              value={blacklist}
              onChange={(e) => setBlacklist(e.target.value)}
              placeholder={"每行填一个期刊名称或 ISSN（支持 # 注释），例如：\nBioengineered\n2165-5979\nJournal of Healthcare Engineering"}
            />
          </div>
        )}

        <textarea
          className="ref-scan-input"
          rows={6}
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder={"每行粘贴一条 DOI、PMID、带编号的参考文献，或直接粘贴 BibTeX（@article{...}），单次最多 50 篇。\n示例：\n10.1016/S0140-6736(97)11096-0\nPMID: 25516281\n[3] Love MI et al. Moderated estimation of fold change and dispersion for RNA-seq data with DESeq2. Genome Biology 2014. doi:10.1186/s13059-014-0550-8"}
        />

        <div className="row wrap" style={{ marginTop: 10, justifyContent: "space-between" }}>
          <div className="row wrap">
            <button type="button" className="btn primary" onClick={() => runScan()} disabled={scanning}>
              {scanning ? "正在多源扫雷中…" : "🔍 开始参考文献扫雷"}
            </button>
            {reportsToScan && reportsToScan.length > 0 && (
              <button type="button" className="btn" onClick={() => runScan(reportsToScan)} disabled={scanning}>
                💣 一键扫雷当前 PubMed 结果（{reportsToScan.length} 篇）
              </button>
            )}
            <button type="button" className="btn" onClick={() => { setText(""); setResult(null); }} disabled={scanning}>
              清空
            </button>
          </div>
          {result && result.results.length > 0 && (
            <button type="button" className="btn sm" onClick={downloadReport}>⬇ 导出扫雷报告 (.md)</button>
          )}
        </div>
      </div>

      {result && (
        <div className="card" style={{ marginTop: 14 }}>
          <div className="ref-scan-summary">
            <div className="ref-kpi"><b>{result.summary.total}</b><span>共扫描</span></div>
            <div className="ref-kpi red"><b>{result.summary.red}</b><span>🔴 硬雷（禁引）</span></div>
            <div className="ref-kpi orange"><b>{result.summary.orange}</b><span>🟠 高危（核查）</span></div>
            <div className="ref-kpi yellow"><b>{result.summary.yellow}</b><span>🟡 注意（复核）</span></div>
            <div className="ref-kpi green"><b>{result.summary.green}</b><span>🟢 通过</span></div>
            <div style={{ marginLeft: "auto" }} className="row wrap">
              <button type="button" className={`chip-btn ${!onlyRisky ? "on" : ""}`} onClick={() => setOnlyRisky(false)}>
                全部（{result.summary.total}）
              </button>
              <button type="button" className={`chip-btn ${onlyRisky ? "on" : ""}`} onClick={() => setOnlyRisky(true)}>
                仅看风险（{result.summary.total - result.summary.green}）
              </button>
            </div>
          </div>

          <div className="ref-scan-list">
            {visible.map((item, idx) => (
              <div key={`${item.doi || item.pmid || idx}-${idx}`} className={`ref-scan-item level-${item.level}`}>
                <div className="ref-scan-item-head">
                  <span className={`ref-badge ${item.level}`}>{item.verdict}</span>
                  <div className="ref-scan-title">{item.title || item.raw}</div>
                </div>
                <div className="muted small" style={{ marginTop: 4 }}>
                  {[
                    item.authors,
                    item.journal,
                    item.year,
                    item.cited_by !== null ? `被引 ${item.cited_by}` : "",
                    item.doi ? `DOI: ${item.doi}` : "",
                    item.pmid ? `PMID: ${item.pmid}` : "",
                  ].filter(Boolean).join(" · ")}
                </div>

                {item.flags.length > 0 ? (
                  <ul className="ref-flag-list">
                    {item.flags.map((f, fi) => (
                      <li key={fi} className={`flag-${f.severity}`}>
                        <span className="chip">{f.source}</span>
                        <span>{f.message}</span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <div className="small muted" style={{ marginTop: 6 }}>暂未发现撤稿或高危标记</div>
                )}

                <div className="row wrap" style={{ marginTop: 8 }}>
                  <a className="btn sm" href={item.links.pubpeer} target="_blank" rel="noreferrer">
                    🔎 PubPeer 核查{item.pubpeer_comments !== null ? ` (${item.pubpeer_comments})` : ""} ↗
                  </a>
                  {item.links.doi && <a className="btn sm" href={item.links.doi} target="_blank" rel="noreferrer">DOI 原文 ↗</a>}
                  {item.links.pubmed && <a className="btn sm" href={item.links.pubmed} target="_blank" rel="noreferrer">PubMed ↗</a>}
                  {item.level !== "green" && (
                    <button type="button" className="btn sm primary" onClick={() => askReplacement(item)}>
                      🔁 让 Agent 找安全替代文献
                    </button>
                  )}
                  <button type="button" className="btn sm" onClick={() => askDeepAudit(item)}>
                    🧠 Agent 深度体检
                  </button>
                </div>
              </div>
            ))}
            {visible.length === 0 && <div className="empty">当前筛选条件下没有风险文献 🎉</div>}
          </div>
        </div>
      )}
      </>
      ) : (
        <GengAuditPanel notify={notify} onSendToChat={onSendToChat} />
      )}
    </div>
  );
}

function GengAuditPanel({
  notify,
  onSendToChat,
}: {
  notify: (text: string, type?: ToastItem["type"]) => void;
  onSendToChat: (prompt: string) => void;
}) {
  const [status, setStatus] = useState<GengStatus | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const [mode, setMode] = useState<"full" | "refs_only">("full");
  const [onlineRefs, setOnlineRefs] = useState(false);
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<GengResult | null>(null);
  const [sevFilter, setSevFilter] = useState<"all" | "high" | "medium" | "low">("all");
  const [catFilter, setCatFilter] = useState("all");

  useEffect(() => {
    api<GengStatus>("/api/literature/geng/status")
      .then(setStatus)
      .catch(() => setStatus(null));
  }, []);

  function pickFile(f: File | null) {
    if (!f) return;
    if (!/\.(pdf|docx|tex|doc|rtf)$/i.test(f.name)) {
      notify("仅支持 .pdf / .docx / .tex / .doc / .rtf 论文文件", "warn");
      return;
    }
    setFile(f);
    setResult(null);
  }

  async function runAudit() {
    if (!file) {
      notify("请先选择论文文件（.pdf / .docx / .tex）", "warn");
      return;
    }
    setRunning(true);
    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("mode", mode);
      fd.append("online_refs", onlineRefs ? "1" : "0");
      const r = await post<GengResult>("/api/literature/geng/audit", fd);
      setResult(r);
      setSevFilter("all");
      setCatFilter("all");
      const total = r.summary?.total ?? r.signals?.length ?? 0;
      const high = r.summary?.high ?? 0;
      notify(
        high > 0 ? `深度自检完成：${total} 条信号，其中 ${high} 条高危` : `深度自检完成：${total} 条信号，未发现高危`,
        high > 0 ? "warn" : "ok"
      );
    } catch (e: any) {
      notify("深度自检失败：" + (e?.message || String(e)), "bad");
    } finally {
      setRunning(false);
    }
  }

  async function copyInstallHint() {
    const hint = status?.install_hint || "";
    if (!hint) return;
    const ok = await copyToClipboard(hint);
    notify(ok ? "已复制国内镜像安装命令" : "复制失败，请手动选择命令复制", ok ? "ok" : "warn");
  }

  function fileUrl(name: string) {
    if (!result?.run_id) return "#";
    return `/api/literature/geng/runs/${encodeURIComponent(result.run_id)}/file?name=${encodeURIComponent(name)}`;
  }

  function artifactLabel(name: string) {
    const n = name.toLowerCase();
    if (n === "report.html" || n.endsWith("/report.html")) return "打开 report.html ↗";
    if (n.endsWith("report.pdf")) return "下载 report.pdf";
    if (n.includes("geng-comments") && n.endsWith(".pdf")) return "下载批注版 PDF";
    if (n.includes("geng-comments") && n.endsWith(".docx")) return "下载批注版 DOCX";
    if (n.endsWith(".html")) return `打开 ${name} ↗`;
    return `下载 ${name}`;
  }

  const signals = result?.signals || [];
  const categories = Array.from(
    new Set([...Object.keys(result?.summary?.categories || {}), ...signals.map((s) => s.category).filter(Boolean)])
  );
  const visible = signals.filter(
    (s) => (sevFilter === "all" || sevKey(s.severity) === sevFilter) && (catFilter === "all" || s.category === catFilter)
  );
  const refStats = flattenStats(result?.references_summary);
  const imgStats = flattenStats(result?.images_summary);
  const sevCounts = {
    high: signals.filter((s) => sevKey(s.severity) === "high").length,
    medium: signals.filter((s) => sevKey(s.severity) === "medium").length,
    low: signals.filter((s) => sevKey(s.severity) === "low").length,
  };

  return (
    <div className="geng-panel">
      <div className="card">
        <div className="row wrap" style={{ justifyContent: "space-between", marginBottom: 10 }}>
          <h3 style={{ margin: 0 }}>🔬 geng-skills 深度论文打假</h3>
          <div className="row wrap">
            <span
              className={"chip " + (status ? (status.available ? "ok" : "bad") : "")}
              title={status?.script_path || "正在检测脚本与依赖"}
            >
              {status ? (status.available ? "geng-skills 就绪" : "geng-skills 未就绪") : "检测 geng-skills…"}
            </span>
            {status && status.missing_deps.length > 0 && (
              <>
                <span className="chip warn" title={status.missing_deps.join(", ")}>
                  缺少依赖：{status.missing_deps.join(" / ")}
                </span>
                <button type="button" className="btn sm" onClick={copyInstallHint} disabled={!status.install_hint}>
                  📋 复制国内镜像安装命令
                </button>
              </>
            )}
          </div>
        </div>

        {status && status.missing_deps.length > 0 && status.install_hint && (
          <pre className="geng-install">{status.install_hint}</pre>
        )}
        {status && !status.available && (
          <div className="banner bad-text">未找到 geng-skills 脚本：{status.script_path || "—"}</div>
        )}

        <label
          className={"geng-drop" + (dragOver ? " over" : "") + (file ? " has-file" : "")}
          onDragOver={(e) => {
            e.preventDefault();
            setDragOver(true);
          }}
          onDragLeave={() => setDragOver(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragOver(false);
            pickFile(e.dataTransfer.files?.[0] || null);
          }}
        >
          <input
            type="file"
            accept=".pdf,.docx,.tex,.doc,.rtf"
            style={{ display: "none" }}
            onChange={(e) => {
              pickFile(e.target.files?.[0] || null);
              e.target.value = "";
            }}
          />
          {file ? (
            <>
              <b>📄 {file.name}</b>
              <small className="muted">{(file.size / 1024).toFixed(1)} KB · 点击或拖入更换文件</small>
            </>
          ) : (
            <>
              <b>拖入论文文件，或点击选择</b>
              <small className="muted">支持 .pdf / .docx / .tex / .doc / .rtf</small>
            </>
          )}
        </label>

        <div className="row wrap" style={{ marginTop: 10 }}>
          <select
            aria-label="体检模式"
            value={mode}
            onChange={(e) => setMode(e.target.value as "full" | "refs_only")}
          >
            <option value="full">完整体检：数据/p值/表格/引文/图像</option>
            <option value="refs_only">仅参考文献与基线核查</option>
          </select>
          <label className="check-label" style={{ margin: 0 }}>
            <input type="checkbox" checked={onlineRefs} onChange={(e) => setOnlineRefs(e.target.checked)} />
            联网 Crossref 核验
          </label>
          <button type="button" className="btn primary" onClick={() => void runAudit()} disabled={running || !file}>
            {running ? "geng-skills 深度自检中…" : "开始 geng-skills 深度自检"}
          </button>
          {file && !running && (
            <button
              type="button"
              className="btn"
              onClick={() => {
                setFile(null);
                setResult(null);
              }}
            >
              清空
            </button>
          )}
        </div>
      </div>

      {result && (
        <div className="card" style={{ marginTop: 14 }}>
          <div className="ref-scan-summary">
            <div className="ref-kpi">
              <b>{result.summary?.total ?? signals.length}</b>
              <span>总信号</span>
            </div>
            <div className="ref-kpi high">
              <b>{result.summary?.high ?? sevCounts.high}</b>
              <span>高危</span>
            </div>
            <div className="ref-kpi medium">
              <b>{result.summary?.medium ?? sevCounts.medium}</b>
              <span>中危</span>
            </div>
            <div className="ref-kpi low">
              <b>{result.summary?.low ?? sevCounts.low}</b>
              <span>低危</span>
            </div>
            <div className="row wrap" style={{ marginLeft: "auto" }}>
              {result.agent_review_prompt && (
                <button
                  type="button"
                  className="btn primary"
                  onClick={() => onSendToChat(result.agent_review_prompt || "")}
                >
                  🤖 送给 Agent 深度判读
                </button>
              )}
              {(result.artifacts || []).map((name) => (
                <a key={name} className="btn sm" href={fileUrl(name)} target="_blank" rel="noreferrer">
                  {artifactLabel(name)}
                </a>
              ))}
            </div>
          </div>

          {(refStats.length > 0 || imgStats.length > 0) && (
            <div className="geng-stats">
              {refStats.length > 0 && (
                <div className="row wrap">
                  <span className="small muted">参考文献</span>
                  {refStats.map((x) => (
                    <span className="chip" key={"r-" + x.k}>
                      {x.k}：{x.v}
                    </span>
                  ))}
                </div>
              )}
              {imgStats.length > 0 && (
                <div className="row wrap">
                  <span className="small muted">图像</span>
                  {imgStats.map((x) => (
                    <span className="chip" key={"i-" + x.k}>
                      {x.k}：{x.v}
                    </span>
                  ))}
                </div>
              )}
            </div>
          )}

          <div className="row wrap" style={{ marginBottom: 10 }}>
            {(["all", "high", "medium", "low"] as const).map((k) => (
              <button
                key={k}
                type="button"
                className={"chip-btn" + (sevFilter === k ? " on" : "")}
                onClick={() => setSevFilter(k)}
              >
                {k === "all" ? `全部（${signals.length}）` : `${SEV_META[k].label}（${sevCounts[k]}）`}
              </button>
            ))}
            {categories.length > 1 && (
              <select
                aria-label="信号类别"
                value={catFilter}
                onChange={(e) => setCatFilter(e.target.value)}
                style={{ marginLeft: "auto", width: "auto" }}
              >
                <option value="all">全部类别</option>
                {categories.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            )}
          </div>

          <div className="ref-scan-list">
            {visible.map((s, i) => {
              const meta = SEV_META[sevKey(s.severity)];
              return (
                <div key={i} className={`ref-scan-item level-${meta.cls} geng-signal`}>
                  <div className="ref-scan-item-head">
                    <span className={`ref-badge ${meta.cls}`}>{meta.label}</span>
                    <span className="chip">{s.category || "general"}</span>
                    {s.type && <span className="chip">{s.type}</span>}
                    {s.location && <span className="muted small geng-loc">{s.location}</span>}
                  </div>
                  {s.explanation && <div className="geng-explain">{s.explanation}</div>}
                  {s.stat && <code className="geng-stat">{s.stat}</code>}
                </div>
              );
            })}
            {visible.length === 0 && (
              <div className="empty">
                {signals.length === 0 ? "未发现可疑信号 🎉" : "当前筛选条件下没有信号"}
              </div>
            )}
          </div>

          {result.stderr_tail && (
            <details style={{ marginTop: 10 }}>
              <summary>stderr 尾部</summary>
              <pre className="log-box">{result.stderr_tail}</pre>
            </details>
          )}
        </div>
      )}
    </div>
  );
}
