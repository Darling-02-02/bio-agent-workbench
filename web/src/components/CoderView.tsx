import ExecutionGate from "./ExecutionGate";
import BioPipelinesPanel from "./BioPipelinesPanel";
import AutoReproducePanel from "./AutoReproducePanel";
import BioMarketplacePanel from "./BioMarketplacePanel";
import ItolTreePanel from "./ItolTreePanel";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, post } from "../api";
import type { ComputeInfo, EnvInfo, Session, ToastItem, User } from "../types";
import { BIO_PLOT_TEMPLATES, buildRefPlotCodePrompt, buildTemplateGuidedPrompt, type BioPlotTemplate } from "./bioTemplates";

type Artifact = {
  name: string;
  path: string;
  kind: "image" | "table" | "pdf" | "html";
  size: number;
  raw_url: string;
  download_url: string;
  preview_url: string;
};

type Cell = {
  type: "code" | "markdown";
  language?: string;
  source: string;
  output?: string;
  artifacts?: Artifact[];
  runStamp?: number;
  failure?: { result: RunResult; code: string; language: string; compute: string; workspace: string };
};

type RunResult = {
  ok: boolean;
  exit_code: number;
  stdout: string;
  stderr: string;
  duration_ms: number;
  cwd: string;
  task_id?: string;
  artifacts?: Artifact[];
};

const SAMPLES: Record<string, string> = {
  python: "import sys, platform\nprint('python', platform.python_version())\nprint('hello from bioinformatics workbench')\n",
  r: "cat('hello from R\\n')\nprint(sessionInfo()$R.version$version.string)\n",
  bash: "echo hello from bash\nuname -a 2>/dev/null || echo Windows\n",
  javascript: "console.log('hello from node');\nconsole.log(1 + 2);\n",
  pymol: "from pymol import cmd\nprint(cmd.get_version())\n",
};

const LANG_LABEL: Record<string, string> = { python: "Python", r: "R", bash: "Bash", javascript: "JavaScript", pymol: "PyMOL" };

function fmtBytes(n: number) {
  if (!n) return "0 B";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(2)} MB`;
}

function prettyResult(r: RunResult) {
  const lines = [
    `[exit] ${r.exit_code} · ${r.duration_ms} ms · ${r.ok ? "OK" : "FAILED"}`,
    `[cwd] ${r.cwd}`,
  ];
  if (r.stdout) lines.push("--- stdout ---", r.stdout);
  if (r.stderr) lines.push("--- stderr ---", r.stderr);
  return lines.join("\n");
}

function ArtifactGallery({
  artifacts,
  stamp,
  onSendToChat,
}: {
  artifacts?: Artifact[];
  stamp?: number;
  onSendToChat: (prompt: string, attachments?: string[]) => void;
}) {
  if (!artifacts || artifacts.length === 0) return null;
  const images = artifacts.filter((a) => a.kind === "image");
  const others = artifacts.filter((a) => a.kind !== "image");
  const suffix = stamp ? `&_t=${stamp}` : "";

  return (
    <div className="coder-artifacts">
      <div className="coder-artifacts-head">
        <b>生成图表与结果文件（{artifacts.length}）</b>
      </div>
      {images.length > 0 && (
        <div className="artifact-grid">
          {images.map((a) => (
            <div key={a.path} className="artifact-card">
              <a href={`${a.raw_url}${suffix}`} target="_blank" rel="noreferrer" className="artifact-img-wrap" title="点击新窗口查看原图">
                <img src={`${a.raw_url}${suffix}`} alt={a.name} loading="lazy" />
              </a>
              <div className="artifact-meta">
                <div className="artifact-name" title={a.path}>{a.path}</div>
                <span className="muted small">{fmtBytes(a.size)}</span>
              </div>
              <div className="row wrap">
                <a className="btn sm" href={`${a.raw_url}${suffix}`} target="_blank" rel="noreferrer">查看原图 ↗</a>
                <a className="btn sm" href={a.download_url} target="_blank" rel="noreferrer">下载</a>
                <button
                  type="button"
                  className="btn sm primary"
                  onClick={() =>
                    onSendToChat(
                      `请帮我解读这张在「生信工坊」中生成的生信图，并指出关键生物学结论与图表规范建议：\n\n![${a.name}](${a.raw_url})\n\n文件路径：\`${a.path}\``,
                      [a.path]
                    )
                  }
                >
                  💬 发到对话直出
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
      {others.length > 0 && (
        <div className="artifact-files">
          {others.map((a) => (
            <div key={a.path} className="artifact-file-chip">
              <span className="mono small" title={a.path}>
                {a.kind === "table" ? "📊" : a.kind === "pdf" ? "📄" : "🌐"} {a.path}
              </span>
              <span className="muted small">{fmtBytes(a.size)}</span>
              <a className="btn sm" href={`${a.raw_url}${suffix}`} target="_blank" rel="noreferrer">查看 ↗</a>
              <a className="btn sm" href={a.download_url} target="_blank" rel="noreferrer">下载</a>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export default function CoderView({
  user,
  session,
  computes,
  notify,
  onRefreshUser,
  onOpenWorkspace,
  pendingCode, consumePendingCode, onSendToChat,
}: {
  user: User | null;
  pendingCode: {code: string; language: string} | null;
  consumePendingCode: () => void;
  onSendToChat: (prompt: string, attachments?: string[]) => void;
  session: Session | null;
  computes: ComputeInfo[];
  notify: (text: string, type?: ToastItem["type"]) => void;
  onRefreshUser: () => Promise<void>;
  onOpenWorkspace?: () => void;
}) {
  const [failure, setFailure] = useState<Cell["failure"]>();
  const [mode, setMode] = useState<"code" | "templates" | "pipelines" | "marketplace" | "notebook">("templates");
  const [marketPublish, setMarketPublish] = useState(false);
  const cellLock = useRef(false);
  const [cellRunning, setCellRunning] = useState(false);
  const [allRunning, setAllRunning] = useState(false);
  const [artifacts, setArtifacts] = useState<Artifact[]>([]);
  const [runStamp, setRunStamp] = useState<number>(Date.now());
  const [tplOpen, setTplOpen] = useState(true);
  const [tplCat, setTplCat] = useState("全部");
  const [activeTplId, setActiveTplId] = useState<string>(BIO_PLOT_TEMPLATES[0]?.id || "volcano");
  const [refImg, setRefImg] = useState<{ name: string; relPath: string; rawUrl: string } | null>(null);
  const [refUploading, setRefUploading] = useState(false);
  const [refDragging, setRefDragging] = useState(false);
  const [refLang, setRefLang] = useState<"python" | "r">("python");
  const [refDataFile, setRefDataFile] = useState("");
  const [refNote, setRefNote] = useState("");
  const refInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setRefImg(null);
  }, [session?.id, session?.effective_work_dir]);

  async function uploadReferenceImage(file: File | null | undefined) {
    if (!file) return;
    if (!session) {
      notify("请先选择会话", "warn");
      return;
    }
    if (!file.type.startsWith("image/") && !/\.(png|jpe?g|webp|gif|svg)$/i.test(file.name)) {
      notify("请上传图片格式的参考图（PNG / JPG / WebP / SVG）", "warn");
      return;
    }
    setRefUploading(true);
    try {
      const fd = new FormData();
      fd.append("file", file, file.name || `ref_${Date.now()}.png`);
      const res = await post<{ file: { name: string; rel_path?: string; raw_url?: string } }>(
        `/api/files/upload?session_id=${encodeURIComponent(session.id)}`,
        fd
      );
      const relPath = res.file.rel_path || `uploads/${res.file.name}`;
      const rawUrl = res.file.raw_url || `/api/files/raw?session_id=${encodeURIComponent(session.id)}&path=${encodeURIComponent(relPath)}`;
      setRefImg({ name: res.file.name, relPath, rawUrl });
      notify(`参考图已保存到工作区：${relPath}`, "ok");
    } catch (e: any) {
      notify("上传参考图失败：" + (e?.message || String(e)), "bad");
    } finally {
      setRefUploading(false);
    }
  }

  function sendRefImageToAgent() {
    if (!refImg) {
      notify("请先上传或粘贴一张参考图", "warn");
      return;
    }
    const prompt = buildRefPlotCodePrompt({
      relPath: refImg.relPath,
      rawUrl: refImg.rawUrl,
      language: refLang,
      dataFile: refDataFile,
      note: [
        refNote,
        "先锁定参考图的精确视觉规格（版式、长宽比、十六进制配色、脊线、字体与标签位置），图内零冗余文字/副标题/页脚，严格复现参考图、不添加 AI 风格装饰。",
      ].filter(Boolean).join("；"),
    });
    onSendToChat(prompt, [refImg.relPath]);
    notify("已将参考图与「纯代码复现」指令发送到对话，直接点击发送即可", "ok");
  }

  const categories = useMemo(
    () => ["全部", ...Array.from(new Set(BIO_PLOT_TEMPLATES.map((t) => t.category)))],
    []
  );
  const filteredTemplates = useMemo(
    () => (tplCat === "全部" ? BIO_PLOT_TEMPLATES : BIO_PLOT_TEMPLATES.filter((t) => t.category === tplCat)),
    [tplCat]
  );
  const activeTpl: BioPlotTemplate = useMemo(
    () => BIO_PLOT_TEMPLATES.find((t) => t.id === activeTplId) || BIO_PLOT_TEMPLATES[0],
    [activeTplId]
  );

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
  useEffect(() => { if (pendingCode) { const aliases: Record<string,string> = {py:"python", R:"r", sh:"bash", shell:"bash", js:"javascript"}; const lang = aliases[pendingCode.language] || pendingCode.language.toLowerCase(); setCode(pendingCode.code); setLanguage(LANG_LABEL[lang] ? lang : "python"); setFailure(undefined); setMode("code"); consumePendingCode(); } }, [pendingCode]);
  const [compute, setCompute] = useState(session?.compute || "local");
  const [gated, setGated] = useState(false);
  useEffect(() => { setCompute(session?.compute || "local"); }, [session?.id, session?.compute]);
  const [language, setLanguage] = useState("python");
  const [code, setCode] = useState(SAMPLES.python);
  const [output, setOutput] = useState("// 运行结果将显示在这里。\n// 真实执行：本机 Python / R / Node / Bash（生成的 PNG/SVG/CSV 会自动直出在下方）。");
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
    setArtifacts([]);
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

  async function runCode(overrideCode?: string, overrideLang?: string) {
    const targetCode = typeof overrideCode === "string" ? overrideCode : code;
    const targetLang = typeof overrideLang === "string" ? overrideLang : language;
    if (!session) {
      notify("请先选择会话", "warn");
      return;
    }
    if (!targetCode.trim()) {
      notify("代码不能为空", "warn");
      return;
    }
    setRunning(true);
    setOutput("运行中…（生信出图可能需要 2–10 秒）");
    setFailure(undefined);
    try {
      const r = await post<RunResult>("/api/coder/run", {
        session_id: session.id,
        language: targetLang,
        code: targetCode,
        timeout: 60,
        compute,
        env_id: compute.startsWith("ssh:") ? undefined : envId,
      });
      setOutput(prettyResult(r));
      const arts = r.artifacts || [];
      setArtifacts(arts);
      setRunStamp(Date.now());
      setFailure(r.ok ? undefined : {result:r,code:targetCode,language:targetLang,compute,workspace:session.effective_work_dir || session.work_dir || "默认工作区"});
      notify(
        r.ok
          ? (arts.length > 0 ? `运行完成，生成 ${arts.length} 个图表/结果文件` : "运行完成")
          : "运行失败，查看输出",
        r.ok ? "ok" : "warn"
      );
      onRefreshUser();
    } catch (e: any) {
      if (e?.status === 403) setGated(true);
      setOutput("运行失败：" + (e?.message || String(e)));
      notify("运行失败：" + (e?.message || String(e)), "bad");
    } finally {
      setRunning(false);
    }
  }

  function loadTemplate(tpl: BioPlotTemplate, autoRun = false) {
    setMode("code");
    setLanguage(tpl.language);
    setCode(tpl.code);
    setFailure(undefined);
    notify(`已载入模板：${tpl.title}`, "ok");
    if (autoRun) {
      void runCode(tpl.code, tpl.language);
    }
  }

  function addTemplateToNotebook(tpl: BioPlotTemplate) {
    setMode("notebook");
    const md = `## ${tpl.title}\n\n${tpl.summary}\n\n` + tpl.tutorial.map((s, idx) => `${idx + 1}. ${s}`).join("\n");
    setCells((prev) => [
      ...prev,
      { type: "markdown", source: md },
      { type: "code", language: tpl.language, source: tpl.code },
    ]);
    notify(`已将「${tpl.title}」加入 Notebook（记得点保存）`, "ok");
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
        timeout: 60,
        compute,
        env_id: compute.startsWith("ssh:") ? undefined : envId,
      });
      const stamp = Date.now();
      setCells((prev) => prev.map((c, i) => (i === index ? {
        ...c,
        output: prettyResult(r),
        artifacts: r.artifacts || [],
        runStamp: stamp,
        failure: r.ok ? undefined : {result:r,code:cell.source,language:cell.language || "python",compute,workspace:session.effective_work_dir || session.work_dir || "默认工作区"}
      } : c)));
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
          <h2>生信工坊</h2>
        </div>
        <div className="row wrap">
          <span className="chip">会话：{session?.title || "—"}</span>
          <span className="chip" title={session?.effective_work_dir || ""}>
            工作区：{session?.effective_work_dir || `server/data/workspaces/session-${session?.id?.slice(0, 8) || "…"}`}
          </span>
          {onOpenWorkspace && (
            <button type="button" className="btn sm" onClick={onOpenWorkspace} disabled={!session}>指定工作区</button>
          )}
        </div>
      </div>

      {gated && <ExecutionGate />}

      <div className="row wrap coder-mode-tabs" role="group" aria-label="工坊模式">
        {([ ["code", "代码"], ["templates", "模板"], ["pipelines", "🧪 标准 SOP 流水线"], ["marketplace", "🌐 开源集市"], ["notebook", "Notebook"] ] as const).map(([id, label]) => <button type="button" key={id} className={`chip-btn ${mode === id ? "on" : ""}`} aria-pressed={mode === id} onClick={() => setMode(id)}>{label}</button>)}
      </div>
      {mode === "marketplace" && <BioMarketplacePanel user={user} editorCode={code} editorLanguage={language}
        publishFromEditor={marketPublish} onPublishOpened={() => setMarketPublish(false)} notify={notify} onSendToChat={onSendToChat}
        onLoadCode={(source, lang) => { setCode(source); setLanguage(lang); setFailure(undefined); setMode("code"); notify("集市代码已载入", "ok"); }} />}
      <div hidden={mode !== "pipelines"}>
        <BioPipelinesPanel key={`${session?.id}:${session?.effective_work_dir}`} sessionId={session?.id || ""} onSendToChat={onSendToChat} />
      </div>

      <div className="card bio-tpl-card" hidden={mode !== "templates"}>
        <div className="row wrap" style={{ justifyContent: "space-between" }}>
          <div className="row wrap">
            <b>📊 生信出图模板与教程（{BIO_PLOT_TEMPLATES.length} 套）</b>
          </div>
          <button type="button" className="btn sm" onClick={() => setTplOpen((v) => !v)}>
            {tplOpen ? "收起模板库 ▲" : "展开模板库 ▼"}
          </button>
        </div>

        {tplOpen && (
          <div className="bio-tpl-body">
            <div className="row wrap" style={{ marginBottom: 10 }}>
              {categories.map((cat) => (
                <button
                  key={cat}
                  type="button"
                  className={`chip-btn ${tplCat === cat ? "on" : ""}`}
                  onClick={() => {
                    setTplCat(cat);
                    const nextList = cat === "全部" ? BIO_PLOT_TEMPLATES : BIO_PLOT_TEMPLATES.filter((t) => t.category === cat);
                    if (nextList.length > 0 && !nextList.some((t) => t.id === activeTplId)) {
                      setActiveTplId(nextList[0].id);
                    }
                  }}
                >
                  {cat}
                </button>
              ))}
            </div>

            <div className="bio-tpl-grid">
              <div className="bio-tpl-list">
                {filteredTemplates.map((t) => (
                  <button
                    key={t.id}
                    type="button"
                    className={`bio-tpl-item ${activeTpl?.id === t.id ? "active" : ""}`}
                    onClick={() => setActiveTplId(t.id)}
                  >
                    <img className="bio-tpl-thumb" src={t.previewImage} alt={t.title} loading="lazy" />
                    <div className="bio-tpl-item-info">
                      <div className="bio-tpl-item-title">{t.title}</div>
                      <div className="bio-tpl-item-meta">
                        <span className="chip">{t.category}</span>
                        <span className="chip">{t.language === "r" ? "R" : "Python"}</span>
                      </div>
                    </div>
                  </button>
                ))}
              </div>

              {activeTpl && (
                <div className="bio-tpl-detail">
                  <div className="row wrap" style={{ justifyContent: "space-between", marginBottom: 8 }}>
                    <b>{activeTpl.title}</b>
                    <span className="chip ok">{activeTpl.language === "r" ? "R / ggplot2" : "Python / matplotlib"}</span>
                  </div>
                  <div className="bio-tpl-detail-split">
                    <div>
                      <div className="bio-tpl-tutorial">
                        <div className="small" style={{ fontWeight: 600, marginBottom: 4 }}>📖 使用与数据替换教程</div>
                        <ol>
                          {activeTpl.tutorial.map((step, idx) => (
                            <li key={idx}>{step}</li>
                          ))}
                        </ol>
                      </div>
                      <div className="row wrap" style={{ marginTop: 10 }}>
                        <button
                          type="button"
                          className="btn primary"
                          onClick={() => onSendToChat(buildTemplateGuidedPrompt(activeTpl))}
                        >
                          💬 导入对话（确认数据 / 语言 / 阈值）
                        </button>
                        <button
                          type="button"
                          className="btn"
                          disabled={running || allRunning || cellRunning || !session}
                          onClick={() => loadTemplate(activeTpl, true)}
                        >
                          ▶ 演示数据出图
                        </button>
                        <button type="button" className="btn" onClick={() => loadTemplate(activeTpl, false)}>
                          仅载入代码
                        </button>
                        <button type="button" className="btn" onClick={() => addTemplateToNotebook(activeTpl)}>
                          ＋ 加入 Notebook
                        </button>
                      </div>
                    </div>

                    <div className="bio-tpl-preview">
                      <div className="row" style={{ justifyContent: "space-between" }}>
                        <span className="small" style={{ fontWeight: 600 }}>参考效果图（代码真实渲染）</span>
                        <a className="small" href={activeTpl.previewImage} target="_blank" rel="noreferrer">查看大图 ↗</a>
                      </div>
                      <a href={activeTpl.previewImage} target="_blank" rel="noreferrer" title="点击查看高清参考图">
                        <img src={activeTpl.previewImage} alt={activeTpl.title} loading="lazy" />
                      </a>
                    </div>
                  </div>
                </div>
              )}
            </div>

            <div style={{ marginTop: 12 }}>
              <ItolTreePanel onSendToChat={(p) => onSendToChat(p)} notify={notify} />
            </div>

            <div
              className="ref-plot-card"
              onPaste={(e) => {
                const items = Array.from(e.clipboardData?.items || []);
                const imgItem = items.find((it) => it.type.startsWith("image/"));
                if (imgItem) {
                  e.preventDefault();
                  void uploadReferenceImage(imgItem.getAsFile());
                }
              }}
            >
              <div className="row wrap" style={{ justifyContent: "space-between" }}>
                <div className="row wrap">
                  <b>🎯 上传参考图 → Agent 纯代码复现</b>
                  <span className="chip ok">Code-Only · 非 AI 生图</span>
                </div>
              </div>

              <div className="ref-plot-grid">
                <div
                  className={`ref-dropzone ${refDragging ? "drag" : ""}`}
                  onClick={() => refInputRef.current?.click()}
                  onDragOver={(e) => { e.preventDefault(); setRefDragging(true); }}
                  onDragLeave={() => setRefDragging(false)}
                  onDrop={(e) => {
                    e.preventDefault();
                    setRefDragging(false);
                    void uploadReferenceImage(e.dataTransfer.files?.[0]);
                  }}
                >
                  <input
                    hidden
                    ref={refInputRef}
                    type="file"
                    accept="image/*,.png,.jpg,.jpeg,.webp,.svg"
                    onChange={(e) => {
                      void uploadReferenceImage(e.target.files?.[0]);
                      e.target.value = "";
                    }}
                  />
                  {refImg ? (
                    <>
                      <img src={refImg.rawUrl} alt={refImg.name} />
                      <div className="mono small" title={refImg.relPath}>{refImg.relPath}</div>
                      <span className="muted small">点击或拖拽更换参考图</span>
                    </>
                  ) : (
                    <>
                      <div style={{ fontSize: 22 }}>🖼️</div>
                      <div className="small" style={{ fontWeight: 600 }}>
                        {refUploading ? "上传中…" : "点击 / 拖拽 / Ctrl+V 上传参考图"}
                      </div>
                    </>
                  )}
                </div>

                <div className="ref-form-col">
                  <div className="row wrap">
                    <label className="small">
                      复现代码语言
                      <select value={refLang} onChange={(e) => setRefLang(e.target.value as "python" | "r")} style={{ marginLeft: 6 }}>
                        <option value="python">Python（matplotlib / seaborn / scipy）</option>
                        <option value="r">R（ggplot2 / ComplexHeatmap / patchwork）</option>
                      </select>
                    </label>
                  </div>
                  <input
                    type="text"
                    value={refDataFile}
                    onChange={(e) => setRefDataFile(e.target.value)}
                    placeholder="工作区数据文件路径（可选，如 uploads/deg.tsv；留空则先用仿真数据跑通并留替换口）"
                  />
                  <input
                    type="text"
                    value={refNote}
                    onChange={(e) => setRefNote(e.target.value)}
                    placeholder="额外复现要求（可选，如 Nature 配色、标注显著性星号、英文图注、300 dpi PNG + SVG）"
                  />
                  <div className="row wrap">
                    <button
                      type="button"
                      className="btn primary"
                      disabled={!refImg || refUploading || !session}
                      onClick={sendRefImageToAgent}
                    >
                      🚀 发给 Agent 按参考图写代码复现
                    </button>
                    {refImg && (
                      <button type="button" className="btn sm" onClick={() => setRefImg(null)}>
                        清除参考图
                      </button>
                    )}
                  </div>
                  <AutoReproducePanel
                    key={`${session?.id}:${session?.effective_work_dir}:${refImg?.relPath}`}
                    sessionId={session?.id || ""}
                    referencePath={refImg?.relPath || ""}
                    dataPath={refDataFile}
                    userPrompt={refNote}
                    disabled={refUploading || !refImg}
                    onOpenScript={source => { setCode(source); setLanguage("python"); setFailure(undefined); setMode("code"); notify("复现脚本已打开", "ok"); }}
                    onSendToChat={onSendToChat}
                  />
                </div>
              </div>
            </div>
          </div>
        )}
      </div>

      <div className="coder-layout scientific-coder-layout" hidden={mode !== "code" && mode !== "notebook"}>
        <div className="card coder-card" hidden={mode !== "code"}>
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
            <button type="button" className="btn primary" onClick={() => runCode()} disabled={running || allRunning || cellRunning}>{running ? "运行中…" : "▶ 运行"}</button>
            <button type="button" className="btn" onClick={() => setCode("")}>清空</button>
            <button type="button" className="btn sm" disabled={!user || !code.trim() || !["python", "r", "pymol", "bash"].includes(language)} title="发布 Python / R / PyMOL / Bash 模板" onClick={() => { setMarketPublish(true); setMode("marketplace"); }}>🌐 发布到开源集市</button>
          </div>
          <textarea className="code-editor" spellCheck={false} value={code} onChange={(e) => setCode(e.target.value)} />
          {failure && <button type="button" className="btn" onClick={() => debug(failure)}>🔧 让 Agent 自动修错</button>}
          <pre className="output-box">{output}</pre>
          <ArtifactGallery artifacts={artifacts} stamp={runStamp} onSendToChat={onSendToChat} />
        </div>

        <div className="card notebook-card" hidden={mode !== "notebook"}>
          <div className="row wrap">
            <b>Notebook</b>
            <button type="button" className="btn sm primary" disabled={allRunning || running || cellRunning || !session} onClick={async () => {setAllRunning(true); try {for(let i=0;i<cells.length;i++) if(cells[i].type === "code") await runCell(i);} finally {setAllRunning(false);}}}>{allRunning ? "运行中…" : "▶ 运行全部单元"}</button>
            <button type="button" className="btn sm" onClick={() => setCells((p) => [...p, { type: "code", language: "python", source: "# new cell\nprint('hello')" }])}>＋ 代码单元</button>
            <button type="button" className="btn sm" onClick={() => setCells((p) => [...p, { type: "markdown", source: "## 新 Markdown 单元\n\n说明文字" }])}>＋ Markdown</button>
            <button type="button" className="btn sm" onClick={saveNotebook} disabled={saving || !session}>{saving ? "保存中…" : "保存"}</button>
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
                      <button type="button" className="btn sm" disabled={allRunning || running || cellRunning} onClick={() => runCell(i)}>▶ 运行</button>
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
                {c.failure && <button type="button" className="btn sm" onClick={() => debug(c.failure!)}>🔧 让 Agent 自动修错</button>}
                {c.type === "code" && <pre className="nb-out">{c.output || "（未运行）"}</pre>}
                {c.type === "code" && <ArtifactGallery artifacts={c.artifacts} stamp={c.runStamp} onSendToChat={onSendToChat} />}
              </div>
            ))}
            {cells.length === 0 && <div className="empty">Notebook 为空，点上方添加单元。</div>}
          </div>
        </div>
      </div>
    </div>
  );
}
