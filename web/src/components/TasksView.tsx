import { useEffect, useMemo, useState } from "react";
import { api, del, post } from "../api";
import type { TaskInfo, ToastItem } from "../types";

function statusClass(s: string) {
  if (s === "成功") return "ok";
  if (s === "运行中") return "warn";
  if (s === "失败") return "bad";
  return "";
}

type PipelineCatalogItem = {
  id: string;
  name: string;
  category?: string;
  description?: string;
  inputs?: { name: string; label?: string; required?: boolean; type?: string; default?: unknown }[];
  outputs?: string[];
  default_params?: Record<string, unknown>;
};

type FigureInfo = {
  path?: string;
  svg_path?: string | null;
  audit?: { similarity_score?: number; passed?: boolean; issues?: unknown[] };
};

type TaskMeta = {
  json: Record<string, unknown> | null;
  pipelineId: string;
  runDir: string;
  manifestPath: string;
  qcSummary: Record<string, unknown> | null;
  parameters: Record<string, unknown> | null;
  inputs: unknown;
  outputs: unknown;
  tables: string[];
  figures: FigureInfo[];
  commands: string[];
  targetPath: string;
  stdout: string;
  stderr: string;
};

const EMPTY_META: TaskMeta = {
  json: null,
  pipelineId: "",
  runDir: "",
  manifestPath: "",
  qcSummary: null,
  parameters: null,
  inputs: null,
  outputs: null,
  tables: [],
  figures: [],
  commands: [],
  targetPath: "",
  stdout: "",
  stderr: "",
};

function isRecord(v: unknown): v is Record<string, unknown> {
  return !!v && typeof v === "object" && !Array.isArray(v);
}

function asString(v: unknown): string {
  return typeof v === "string" ? v.trim() : "";
}

function fmtValue(v: unknown): string {
  if (v === null || v === undefined || v === "") return "—";
  if (typeof v === "string") return v;
  if (typeof v === "number" || typeof v === "boolean") return String(v);
  try {
    return JSON.stringify(v, null, 0);
  } catch {
    return String(v);
  }
}

function fmtTime(s?: string | null): string {
  if (!s) return "—";
  return s.replace("T", " ").replace(/(\.\d+)?([+-]\d\d:?\d\d|Z)$/, "");
}

function parseMeta(log: string): TaskMeta {
  const meta: TaskMeta = { ...EMPTY_META };
  const text = (log || "").trim();
  if (!text) return meta;

  if (text.startsWith("{") && text.endsWith("}")) {
    try {
      const parsed = JSON.parse(text);
      if (isRecord(parsed)) {
        meta.json = parsed;
        meta.pipelineId = asString(parsed.pipeline_id);
        meta.runDir = asString(parsed.run_dir);
        meta.manifestPath = asString(parsed.manifest_path);
        if (isRecord(parsed.qc_summary)) meta.qcSummary = parsed.qc_summary;
        else if (isRecord(parsed.qc)) meta.qcSummary = parsed.qc;
        if (isRecord(parsed.parameters)) meta.parameters = parsed.parameters;
        else if (isRecord(parsed.params)) meta.parameters = parsed.params;
        else if (isRecord(parsed.thresholds)) meta.parameters = parsed.thresholds;
        if (parsed.inputs !== undefined) meta.inputs = parsed.inputs;
        else if (parsed.input_files !== undefined) meta.inputs = parsed.input_files;
        if (parsed.outputs !== undefined) meta.outputs = parsed.outputs;
        else if (parsed.output_files !== undefined) meta.outputs = parsed.output_files;
        if (Array.isArray(parsed.tables)) meta.tables = parsed.tables.filter((x): x is string => typeof x === "string");
        if (Array.isArray(parsed.figures)) meta.figures = parsed.figures.filter(isRecord) as FigureInfo[];
      }
    } catch {
      /* not JSON: fall through to line parsing */
    }
  }

  const lines = text.split(/\r?\n/);
  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (!line) continue;
    if (line.startsWith("[cmd] ")) {
      meta.commands.push(line.slice(6).trim());
    } else if (line.startsWith("$ ")) {
      meta.commands.push(line.slice(2).trim());
    } else if (line.startsWith("[provision")) {
      const m = line.match(/^\[provision[^\]]*\]\s*(.+)$/);
      if (m) meta.targetPath = m[1].trim();
    }
  }
  const stderrIdx = text.indexOf("\n[stderr]\n");
  if (stderrIdx >= 0) {
    meta.stderr = text.slice(stderrIdx + "\n[stderr]\n".length).trim();
    meta.stdout = text.slice(0, stderrIdx).trim();
  } else {
    meta.stdout = text;
  }
  return meta;
}

function MetaKv({ k, v }: { k: string; v: string }) {
  return (
    <div className="task-kv">
      <span className="k">{k}</span>
      <span className="v">{v}</span>
    </div>
  );
}

export default function TasksView({ notify }: { notify: (text: string, type?: ToastItem["type"]) => void }) {
  const [tasks, setTasks] = useState<TaskInfo[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [detail, setDetail] = useState<TaskInfo | null>(null);
  const [catalog, setCatalog] = useState<PipelineCatalogItem[]>([]);

  async function load() {
    try {
      const r = await api<{ tasks: TaskInfo[] }>("/api/tasks");
      setTasks(r.tasks);
      setSelectedId((cur) => (cur && r.tasks.some((t) => t.id === cur) ? cur : r.tasks[0]?.id || ""));
    } catch (e: any) {
      notify("加载任务失败：" + (e?.message || String(e)), "bad");
    }
  }

  useEffect(() => {
    load();
    const t = window.setInterval(load, 5000);
    return () => window.clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    api<{ pipelines: PipelineCatalogItem[] }>("/api/pipelines/catalog")
      .then((r) => setCatalog(Array.isArray(r.pipelines) ? r.pipelines : []))
      .catch(() => setCatalog([]));
  }, []);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return;
    }
    api<{ task: TaskInfo }>(`/api/tasks/${selectedId}`)
      .then((r) => setDetail(r.task))
      .catch(() => setDetail(null));
  }, [selectedId, tasks]);

  async function stopTask(id: string) {
    try {
      await post(`/api/tasks/${id}/stop`, {});
      notify("已请求停止；任务退出后状态将更新");
      await load();
    } catch (e: any) {
      notify("停止失败：" + (e?.message || String(e)), "bad");
    }
  }

  async function removeTask(id: string) {
    try {
      await del(`/api/tasks/${id}`);
      notify("任务已删除");
      await load();
    } catch (e: any) {
      notify("删除失败：" + (e?.message || String(e)), "bad");
    }
  }

  const meta = useMemo<TaskMeta | null>(() => (detail ? parseMeta(detail.log || "") : null), [detail]);
  const catalogItem = meta?.pipelineId ? catalog.find((p) => p.id === meta.pipelineId) : undefined;
  const params = useMemo<Record<string, unknown>>(() => {
    const merged: Record<string, unknown> = { ...(catalogItem?.default_params || {}) };
    if (meta?.parameters) Object.assign(merged, meta.parameters);
    return merged;
  }, [catalogItem, meta]);
  const paramEntries = Object.entries(params);
  const qcEntries = meta?.qcSummary ? Object.entries(meta.qcSummary) : [];
  const catalogInputs = catalogItem?.inputs || [];

  const ZH_LABEL: Record<string, string> = {
    n_cells_input: "输入细胞数",
    n_cells_passed: "通过质控细胞",
    n_cells_filtered: "过滤细胞数",
    n_mitochondrial_genes: "线粒体基因数",
    n_hvg: "高变基因数",
    n_genes_input: "输入基因数",
    n_genes_tested: "纳入检验基因数",
    n_samples: "样本数",
    up: "上调基因",
    down: "下调基因",
    selected_genes: "入选基因数",
    tested_pathways: "检验通路数",
    significant_pathways: "显著通路数",
    background_size: "背景基因数",
    random_seed: "随机种子",
    marker_method: "差异检验方法",
    pca_explained_variance_pct: "PCA 方差占比",
    cluster_sizes: "各群细胞数",
    min_genes: "最少基因数",
    max_mt_pct: "最大线粒体占比 (%)",
    n_clusters: "聚类数",
    min_count: "最小表达计数",
    fc_cutoff: "log2FC 阈值",
    padj_cutoff: "校正 P 值阈值",
    top_label_n: "标注基因数",
    top_n: "展示通路数",
    split_method: "分组方法",
  };
  const labelOf = (k: string) => ZH_LABEL[k] || k;
  const isBulky = (k: string, v: unknown) => {
    if (k === "cell_clusters" || k === "library_sizes" || k === "sample_correlation") return true;
    if (Array.isArray(v)) return v.length > 8;
    if (isRecord(v)) return Object.keys(v).length > 10;
    return String(v ?? "").length > 140;
  };
  const fmtHuman = (k: string, v: unknown): string => {
    if (k === "pca_explained_variance_pct" && Array.isArray(v)) {
      return v.slice(0, 4).map((n, i) => `PC${i + 1} ${Number(n).toFixed(1)}%`).join(" · ");
    }
    if (k === "cluster_sizes" && isRecord(v)) {
      return Object.entries(v).map(([ck, cv]) => `${ck}: ${cv}`).join(" · ");
    }
    return fmtValue(v);
  };
  const qcCompact = qcEntries.filter(([k, v]) => !isBulky(k, v));
  const qcBulky = qcEntries.filter(([k, v]) => isBulky(k, v));

  return (
    <div className="page tasks-page">
      <div className="page-head">
        <div>
          <h2>执行历史</h2>
          <p className="muted small">任务列表与详情按全宽展示；每条任务保留可复现、可审计的结构化元数据。</p>
        </div>
        <div className="row">
          <span className="chip">{tasks.length} 条任务</span>
          <button className="btn" onClick={load}>刷新</button>
        </div>
      </div>

      <div className="tasks-stack">
        <div className="card">
          <div className="table-scroll">
            <table className="tbl tasks-full-table">
              <thead>
                <tr>
                  <th>ID</th>
                  <th>任务</th>
                  <th>状态</th>
                  <th>类型</th>
                  <th>环境</th>
                  <th>开始</th>
                  <th>耗时</th>
                </tr>
              </thead>
              <tbody>
                {tasks.map((t) => (
                  <tr key={t.id} className={t.id === selectedId ? "active" : ""} onClick={() => setSelectedId(t.id)}>
                    <td className="mono">{t.id}</td>
                    <td>{t.name}</td>
                    <td><span className={"chip " + statusClass(t.status)}>{t.status}</span></td>
                    <td>{t.kind}</td>
                    <td className="mono muted">{t.env || "—"}</td>
                    <td className="muted">{fmtTime(t.started_at)}</td>
                    <td className="muted">{t.duration || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {tasks.length === 0 && <div className="empty">暂无任务。</div>}
        </div>

        <div className="card task-detail">
          {!detail && <div className="empty">选择上方任务查看结构化元数据与执行日志。</div>}
          {detail && meta && (
            <>
              <div className="report-head">
                <div>
                  <h3>{detail.name}</h3>
                  <div className="muted small">
                    {detail.id} · {detail.kind} · {detail.env || "—"}
                  </div>
                </div>
                <div className="row">
                  <span className={"chip " + statusClass(detail.status)}>{detail.status}</span>
                  <button
                    className="btn danger sm"
                    onClick={() => stopTask(detail.id)}
                    disabled={detail.status !== "运行中"}
                  >
                    停止任务
                  </button>
                  <button className="btn sm" onClick={() => removeTask(detail.id)}>删除</button>
                </div>
              </div>

              <div className="task-meta-grid">
                <div className="task-meta-item">
                  <span className="k">任务 ID</span>
                  <b className="mono">{detail.id}</b>
                </div>
                <div className="task-meta-item">
                  <span className="k">状态</span>
                  <b>{detail.status}</b>
                </div>
                <div className="task-meta-item">
                  <span className="k">类型 / 环境</span>
                  <b>{detail.kind} · {detail.env || "—"}</b>
                </div>
                <div className="task-meta-item">
                  <span className="k">所属会话</span>
                  <b className="mono">{detail.session_id || "—"}</b>
                </div>
                <div className="task-meta-item">
                  <span className="k">开始时间</span>
                  <b>{fmtTime(detail.started_at)}</b>
                </div>
                <div className="task-meta-item">
                  <span className="k">结束时间</span>
                  <b>{fmtTime(detail.finished_at)}</b>
                </div>
                <div className="task-meta-item">
                  <span className="k">耗时</span>
                  <b>{detail.duration || "—"}</b>
                </div>
                {meta.pipelineId && (
                  <div className="task-meta-item">
                    <span className="k">SOP 流程</span>
                    <b>{catalogItem?.name || meta.pipelineId}</b>
                  </div>
                )}
              </div>

              <div className="task-io-grid">
                <section className="task-section">
                  <h4>输入</h4>
                  <div className="task-kv-grid">
                    <MetaKv k="任务" v={`${detail.name}（${detail.kind}）`} />
                    <MetaKv k="运行环境" v={detail.env || "—"} />
                    {meta.commands.map((c, i) => (
                      <MetaKv key={`cmd-${i}`} k={detail.kind === "code" && i === 0 ? "代码语言" : `执行命令 ${i + 1}`} v={c} />
                    ))}
                    {meta.inputs !== null && (
                      isRecord(meta.inputs)
                        ? Object.entries(meta.inputs).map(([k, v]) => <MetaKv key={`in-${k}`} k={k} v={fmtValue(v)} />)
                        : <MetaKv k="输入" v={fmtValue(meta.inputs)} />
                    )}
                    {catalogInputs.map((inp) => (
                      <MetaKv key={`cat-in-${inp.name}`} k={`SOP 输入项 · ${inp.label || inp.name}`} v={inp.required ? "必填" : "可选"} />
                    ))}
                    {!meta.commands.length && meta.inputs === null && !catalogInputs.length && (
                      <p className="task-empty-note">
                        该任务类型未记录结构化输入字段{meta.runDir || meta.manifestPath ? "；输入文件指纹记录在 manifest 中。" : "，执行细节见下方日志。"}
                      </p>
                    )}
                  </div>
                </section>

                <section className="task-section">
                  <h4>输出</h4>
                  <div className="task-kv-grid">
                    {meta.runDir && <MetaKv k="运行目录" v={meta.runDir} />}
                    {meta.manifestPath && <MetaKv k="Manifest 清单" v={meta.manifestPath} />}
                    {meta.targetPath && <MetaKv k="落盘位置" v={meta.targetPath} />}
                    {meta.outputs !== null && (
                      isRecord(meta.outputs)
                        ? Object.entries(meta.outputs).map(([k, v]) => <MetaKv key={`out-${k}`} k={k} v={fmtValue(v)} />)
                        : <MetaKv k="输出" v={fmtValue(meta.outputs)} />
                    )}
                    {meta.tables.length > 0 && <MetaKv k="结果表" v={meta.tables.join(" · ")} />}
                    {meta.figures.length > 0 && (
                      <MetaKv
                        k={`图表（${meta.figures.length}）`}
                        v={meta.figures
                          .map((f) => {
                            const label = f.path || "figure";
                            if (f.audit && f.audit.passed !== undefined) {
                              return `${label}（质检${f.audit.passed ? "通过" : "未通过"}${f.audit.similarity_score !== undefined ? ` · ${f.audit.similarity_score}` : ""}）`;
                            }
                            return label;
                          })
                          .join(" · ")}
                      />
                    )}
                    {meta.json && meta.json.ok === false && <MetaKv k="执行结果" v="失败（ok = false）" />}
                    {!meta.runDir && !meta.manifestPath && !meta.targetPath && meta.outputs === null && !meta.tables.length && !meta.figures.length && (
                      <p className="task-empty-note">
                        {detail.kind === "code"
                          ? "代码执行任务的标准输出记录在下方执行日志中。"
                          : "该任务类型未记录结构化输出字段，执行结果见下方日志。"}
                      </p>
                    )}
                  </div>
                </section>
              </div>

              <section className="task-section">
                <h4>关键阈值 / 参数</h4>
                {paramEntries.length > 0 ? (
                  <>
                    <div className="task-kv-grid">
                      {paramEntries.map(([k, v]) => (
                        <MetaKv key={`param-${k}`} k={labelOf(k)} v={fmtHuman(k, v)} />
                      ))}
                    </div>
                    {catalogItem && !meta.parameters && (
                      <p className="task-empty-note">
                        以上为标准 SOP 目录中的默认参数；本次运行实际使用的参数快照记录在 manifest 中。
                      </p>
                    )}
                  </>
                ) : (
                  <p className="task-empty-note">该任务类型未定义可审计的阈值 / 参数。</p>
                )}
              </section>

              <section className="task-section">
                <h4>Manifest / QC 摘要</h4>
                {qcEntries.length > 0 || meta.manifestPath ? (
                  <>
                    <div className="task-kv-grid">
                      {qcCompact.map(([k, v]) => (
                        <MetaKv key={`qc-${k}`} k={labelOf(k)} v={fmtHuman(k, v)} />
                      ))}
                    </div>
                    {(qcBulky.length > 0 || meta.manifestPath) && (
                      <details className="task-log-details" style={{ marginTop: 10 }}>
                        <summary>
                          查看完整明细（{meta.manifestPath ? `manifest 清单` : ""}{meta.manifestPath && qcBulky.length > 0 ? " · " : ""}{qcBulky.length > 0 ? `${qcBulky.length} 项明细字段` : ""}）
                        </summary>
                        <div className="task-kv-grid" style={{ marginTop: 8 }}>
                          {meta.manifestPath && <MetaKv k="Manifest 路径" v={meta.manifestPath} />}
                          {qcBulky.map(([k, v]) => (
                            <MetaKv
                              key={`qc-b-${k}`}
                              k={k}
                              v={isRecord(v) ? `共 ${Object.keys(v).length} 条记录（详见 TSV / manifest 文件）` : Array.isArray(v) ? `共 ${v.length} 项` : fmtValue(v)}
                            />
                          ))}
                        </div>
                      </details>
                    )}
                  </>
                ) : (
                  <p className="task-empty-note">该任务未生成 manifest 或 QC 摘要。</p>
                )}
              </section>

              <details className="task-section task-log-details" open={detail.status === "失败"}>
                <summary>执行日志（原始文本，用于审计）</summary>
                {detail.log ? <pre className="log-box">{detail.log}</pre> : <div className="empty">（无日志）</div>}
              </details>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
