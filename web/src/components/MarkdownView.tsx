import { Fragment, useEffect, useRef, useState, type ReactNode } from "react";

function resolveImageSrc(raw: string, sessionId?: string): string | null {
  const src = (raw || "").trim();
  if (!src) return null;
  if (src.startsWith("/api/files/raw?")) return src;
  if (src.startsWith("https://") || src.startsWith("http://") || src.startsWith("data:image/")) return src;
  if (/^[a-zA-Z]+:/.test(src) || src.includes("..")) return null;
  if (!sessionId) return null;
  const rel = src.replace(/^\.\/+/, "").replace(/^\/+/, "");
  return `/api/files/raw?session_id=${encodeURIComponent(sessionId)}&path=${encodeURIComponent(rel)}`;
}

const EXPORT_FORMATS = [
  { id: "png", label: "PNG" },
  { id: "svg", label: "SVG" },
  { id: "pdf", label: "PDF" },
  { id: "tiff", label: "TIFF" },
  { id: "eps", label: "EPS" },
  { id: "jpg", label: "JPG" },
  { id: "webp", label: "WebP" },
] as const;

function exportImageUrl(rawUrl: string, fmt: string): string | null {
  if (!rawUrl.startsWith("/api/files/raw?")) return null;
  return rawUrl.replace("/api/files/raw?", "/api/files/export-image?") + `&fmt=${encodeURIComponent(fmt)}&dpi=300`;
}

function ImageFigure({ alt, rawSrc, sessionId }: { alt: string; rawSrc: string; sessionId?: string }) {
  const url = resolveImageSrc(rawSrc, sessionId);
  if (!url) return <code>![{alt}]({rawSrc})</code>;
  const isWorkspaceImg = url.startsWith("/api/files/raw?");
  const downloadUrl = isWorkspaceImg ? url.replace("/api/files/raw?", "/api/files/download?") : url;
  return (
    <figure className="md-figure">
      <a href={url} target="_blank" rel="noreferrer" title="点击在新标签页查看原图">
        <img src={url} alt={alt || "生信图表"} loading="lazy" />
      </a>
      <figcaption className="row wrap" style={{ justifyContent: "space-between", gap: 6 }}>
        <span>{alt || rawSrc}</span>
        <span className="row wrap" style={{ gap: 6, alignItems: "center" }}>
          <a className="link-btn" href={url} target="_blank" rel="noreferrer">原图 ↗</a>
          {isWorkspaceImg ? (
            EXPORT_FORMATS.map((f) => (
              <a
                key={f.id}
                className="chip-btn"
                style={{ padding: "2px 7px", fontSize: 11, textDecoration: "none" }}
                href={exportImageUrl(url, f.id) || downloadUrl}
                download
                title={`保存为 ${f.label}（300 dpi）`}
              >
                {f.label}
              </a>
            ))
          ) : (
            <a className="link-btn" href={downloadUrl} download>保存</a>
          )}
        </span>
      </figcaption>
    </figure>
  );
}

function inline(text: string, sessionId?: string): ReactNode[] {
  return text.split(/(!\[[^\]]*\]\([^)]+\)|`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*)/g).map((part, i) => {
    const img = /^!\[([^\]]*)\]\(([^)]+)\)$/.exec(part);
    if (img) return <ImageFigure key={i} alt={img[1]} rawSrc={img[2]} sessionId={sessionId} />;
    if (part.startsWith("`")) return <code key={i}>{part.slice(1, -1)}</code>;
    if (part.startsWith("**")) return <strong key={i}>{part.slice(2, -2)}</strong>;
    if (part.startsWith("*")) return <em key={i}>{part.slice(1, -1)}</em>;
    return <Fragment key={i}>{part}</Fragment>;
  });
}

type Actions = {
  sessionId?: string;
  compute?: string;
  onSendToCoder?: (code: string, lang: string) => void;
  onSaveToWorkspace?: (code: string, lang: string) => void;
};

const RUNNABLE_LANGS = new Set(["python", "r", "bash", "javascript", "powershell", "pwsh", "cmd", "sh"]);

type TermResult = {
  ok: boolean;
  exit_code?: number;
  stdout?: string;
  stderr?: string;
  duration_ms?: number;
  cwd?: string;
  error?: string;
};

export function normalizeLanguage(lang: string) {
  return (
    ({
      py: "python",
      python3: "python",
      R: "r",
      sh: "bash",
      shell: "bash",
      js: "javascript",
      node: "javascript",
    } as Record<string, string>)[lang] || lang.toLowerCase()
  );
}

type TermEntry = {
  id: number;
  cmd: string;
  ok?: boolean;
  exit_code?: number;
  output: string;
  duration_ms?: number;
  running: boolean;
  error?: string;
};

function CodeBlock({ language, code: initialCode, sessionId, compute, onSendToCoder, onSaveToWorkspace }: { language: string; code: string } & Actions) {
  const [code, setCode] = useState(initialCode);
  const [copied, setCopied] = useState(false);
  const [entries, setEntries] = useState<TermEntry[]>([]);
  const [followCmd, setFollowCmd] = useState("");
  const [cmdHistory, setCmdHistory] = useState<string[]>([]);
  const [histIdx, setHistIdx] = useState(-1);
  const [draftCmd, setDraftCmd] = useState("");
  const [running, setRunning] = useState(false);
  const [abortCtrl, setAbortCtrl] = useState<AbortController | null>(null);
  const logBoxRef = useRef<HTMLDivElement | null>(null);
  const followInputRef = useRef<HTMLInputElement | null>(null);
  const norm = normalizeLanguage(language);
  const canRun = Boolean(sessionId) && (!norm || norm === "text" || RUNNABLE_LANGS.has(norm));
  const execLang = norm === "sh" ? "bash" : norm === "pwsh" ? "powershell" : norm || "bash";

  useEffect(() => {
    const el = logBoxRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [entries]);

  async function execCommand(cmdText: string, langToUse = execLang) {
    if (!sessionId || running || !cmdText.trim()) return;
    setCmdHistory((prev) => (prev[prev.length - 1] === cmdText.trim() ? prev : [...prev.slice(-49), cmdText.trim()]));
    setHistIdx(-1);
    setDraftCmd("");
    const id = Date.now() + Math.floor(Math.random() * 1000);
    setEntries((prev) => [
      ...prev,
      { id, cmd: cmdText, output: "", running: true },
    ]);
    const ctrl = new AbortController();
    setAbortCtrl(ctrl);
    setRunning(true);
    try {
      const resp = await fetch("/api/coder/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        signal: ctrl.signal,
        body: JSON.stringify({
          session_id: sessionId,
          language: langToUse,
          code: cmdText,
          compute: compute || "local",
          timeout: 60,
        }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        const msg = data?.detail || data?.error || `HTTP ${resp.status}`;
        setEntries((prev) => prev.map((e) => (e.id === id ? { ...e, running: false, ok: false, error: msg } : e)));
      } else {
        const r = data as TermResult;
        const out = [r.stdout || "", r.stderr || ""].filter(Boolean).join(r.stdout && r.stderr ? "\n" : "");
        setEntries((prev) =>
          prev.map((e) =>
            e.id === id
              ? { ...e, running: false, ok: r.ok, exit_code: r.exit_code, duration_ms: r.duration_ms, output: e.output + out }
              : e
          )
        );
      }
    } catch (e: unknown) {
      const aborted = e instanceof DOMException && e.name === "AbortError";
      setEntries((prev) =>
        prev.map((en) =>
          en.id === id
            ? { ...en, running: false, ok: false, error: aborted ? "已停止" : e instanceof Error ? e.message : String(e) }
            : en
        )
      );
    } finally {
      setRunning(false);
      setAbortCtrl(null);
    }
  }

  function stopRun() {
    abortCtrl?.abort();
  }

  const lineCount = Math.max(2, Math.min(18, code.split("\n").length));

  return (
    <div className="markdown-code">
      <div className="section-heading">
        <span>{language || "text"}</span>
        {canRun && !running && (
          <button
            className="btn sm primary"
            onClick={() => void execCommand(code)}
            title={compute && compute.startsWith("ssh:") ? "在所选 SSH 主机直接运行 (Ctrl+Enter)" : "在本机当前工作区直接运行 (Ctrl+Enter)"}
          >
            ▶ 直接运行
          </button>
        )}
        {running && (
          <button className="btn sm danger" onClick={stopRun}>
            ■ 停止
          </button>
        )}
        <button
          className="btn sm"
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(code);
              setCopied(true);
              window.setTimeout(() => setCopied(false), 2000);
            } catch {
              setCopied(false);
            }
          }}
        >
          {copied ? "已复制" : "复制代码"}
        </button>
        {onSendToCoder && (
          <button className="btn sm" onClick={() => onSendToCoder(code, norm)}>
            送到工坊
          </button>
        )}
        {onSaveToWorkspace && (
          <button className="btn sm" onClick={() => onSaveToWorkspace(code, norm)}>
            保存
          </button>
        )}
      </div>
      <textarea
        value={code}
        onChange={(e) => setCode(e.target.value)}
        onKeyDown={(e) => {
          if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && canRun) {
            e.preventDefault();
            void execCommand(code);
          }
        }}
        rows={lineCount}
        spellCheck={false}
        style={{
          width: "100%",
          boxSizing: "border-box",
          resize: "vertical",
          border: "none",
          outline: "none",
          background: "#0b1220",
          color: "#f1f5f9",
          fontFamily: "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace",
          fontSize: 13,
          lineHeight: 1.5,
          padding: "10px 12px",
          display: "block",
        }}
      />
      {(entries.length > 0 || canRun) && (
        <div
          style={{
            borderTop: "1px solid rgba(148,163,184,0.28)",
            background: "#0f172a",
            color: "#e2e8f0",
            borderBottomLeftRadius: 8,
            borderBottomRightRadius: 8,
            padding: "8px 12px",
            fontFamily: "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace",
            fontSize: 12,
          }}
        >
          {entries.length > 0 && (
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
              <span style={{ color: "#94a3b8", fontSize: 11 }}>
                交互终端 · {compute && compute.startsWith("ssh:") ? compute : "本机工作区"}
              </span>
              {!running && (
                <button type="button" className="link-btn" style={{ color: "#94a3b8", fontSize: 11 }} onClick={() => setEntries([])}>
                  清空
                </button>
              )}
            </div>
          )}
          {entries.length > 0 && (
            <div ref={logBoxRef} style={{ maxHeight: 280, overflow: "auto", display: "flex", flexDirection: "column", gap: 8, marginBottom: 8 }}>
              {entries.map((en) => (
                <div key={en.id} style={{ borderLeft: `2px solid ${en.running ? "#60a5fa" : en.ok ? "#4ade80" : "#f87171"}`, paddingLeft: 8 }}>
                  <div style={{ color: "#93c5fd", whiteSpace: "pre-wrap", wordBreak: "break-all" }}>
                    $ {en.cmd.split("\n")[0]}{en.cmd.includes("\n") ? " …" : ""}
                  </div>
                  <div style={{ color: en.running ? "#93c5fd" : en.ok ? "#86efac" : "#fca5a5", fontSize: 11, marginBottom: 2 }}>
                    {en.running
                      ? "● 执行中…"
                      : en.ok
                        ? `● 退出码 ${en.exit_code ?? 0}${en.duration_ms != null ? ` · ${(en.duration_ms / 1000).toFixed(2)}s` : ""}`
                        : `● ${en.error || `失败（退出码 ${en.exit_code ?? -1}）`}`}
                  </div>
                  {(en.output || (!en.running && !en.error)) && (
                    <pre style={{ margin: 0, whiteSpace: "pre-wrap", wordBreak: "break-word", background: "transparent", padding: 0, color: "#e2e8f0" }}>
                      {en.output || "（无输出）"}
                    </pre>
                  )}
                </div>
              ))}
            </div>
          )}
          {canRun && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const c = followCmd.trim();
                if (!c || running) return;
                setFollowCmd("");
                void execCommand(c, compute && compute.startsWith("ssh:") ? "bash" : execLang);
              }}
              style={{ display: "flex", alignItems: "center", gap: 6 }}
            >
              <span style={{ color: "#4ade80", fontWeight: 700 }}>&gt;</span>
              <input
                ref={followInputRef}
                value={followCmd}
                onChange={(e) => {
                  setFollowCmd(e.target.value);
                  if (histIdx !== -1) setHistIdx(-1);
                }}
                onKeyDown={(e) => {
                  if (e.key === "ArrowUp") {
                    if (!cmdHistory.length) return;
                    e.preventDefault();
                    if (histIdx === -1) {
                      setDraftCmd(followCmd);
                      const next = cmdHistory.length - 1;
                      setHistIdx(next);
                      setFollowCmd(cmdHistory[next]);
                    } else if (histIdx > 0) {
                      const next = histIdx - 1;
                      setHistIdx(next);
                      setFollowCmd(cmdHistory[next]);
                    }
                  } else if (e.key === "ArrowDown") {
                    if (histIdx === -1) return;
                    e.preventDefault();
                    if (histIdx < cmdHistory.length - 1) {
                      const next = histIdx + 1;
                      setHistIdx(next);
                      setFollowCmd(cmdHistory[next]);
                    } else {
                      setHistIdx(-1);
                      setFollowCmd(draftCmd);
                    }
                  }
                }}
                onContextMenu={async (e) => {
                  if (running) return;
                  e.preventDefault();
                  try {
                    const clip = await navigator.clipboard.readText();
                    if (!clip) return;
                    const inp = followInputRef.current;
                    const s = inp?.selectionStart ?? followCmd.length;
                    const en = inp?.selectionEnd ?? followCmd.length;
                    const merged = followCmd.slice(0, s) + clip.replace(/\r?\n/g, " ") + followCmd.slice(en);
                    setFollowCmd(merged);
                    window.requestAnimationFrame(() => {
                      inp?.focus();
                      const pos = s + clip.length;
                      inp?.setSelectionRange(pos, pos);
                    });
                  } catch {
                    // Fallback quietly if clipboard API is denied
                  }
                }}
                disabled={running}
                placeholder={running ? "运行中…" : "输入命令回车运行（↑↓ 历史 · 右键粘贴）"}
                style={{
                  flex: 1,
                  background: "transparent",
                  border: "none",
                  outline: "none",
                  color: "#f8fafc",
                  fontFamily: "inherit",
                  fontSize: 12,
                  padding: "3px 0",
                }}
              />
            </form>
          )}
        </div>
      )}
    </div>
  );
}

export default function MarkdownView({ text, sessionId, compute, ...actions }: { text: string } & Actions) {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  const cells = (s: string) => s.trim().replace(/^\||\|$/g, "").split("|").map((v) => v.trim());
  for (let i = 0; i < lines.length; ) {
    const line = lines[i];
    const key = i;
    if (!line.trim()) {
      i++;
      continue;
    }
    if (line.startsWith("```")) {
      const language = line.slice(3).trim();
      const content: string[] = [];
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) content.push(lines[i++]);
      if (i < lines.length) i++;
      blocks.push(<CodeBlock {...actions} sessionId={sessionId} compute={compute} key={key} language={language} code={content.join("\n")} />);
      continue;
    }
    const standaloneImg = /^!\[([^\]]*)\]\(([^)]+)\)\s*$/.exec(line.trim());
    if (standaloneImg) {
      blocks.push(<ImageFigure key={key} alt={standaloneImg[1]} rawSrc={standaloneImg[2]} sessionId={sessionId} />);
      i++;
      continue;
    }
    const heading = /^(#{1,3})\s+(.+)$/.exec(line);
    if (heading) {
      blocks.push(
        heading[1].length === 1 ? (
          <h1 key={key}>{inline(heading[2], sessionId)}</h1>
        ) : heading[1].length === 2 ? (
          <h2 key={key}>{inline(heading[2], sessionId)}</h2>
        ) : (
          <h3 key={key}>{inline(heading[2], sessionId)}</h3>
        )
      );
      i++;
      continue;
    }
    if (line.includes("|") && i + 1 < lines.length && /^\s*\|?\s*:?-{3,}/.test(lines[i + 1])) {
      const headers = cells(line);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && lines[i].includes("|")) rows.push(cells(lines[i++]));
      blocks.push(
        <div className="table-scroll" key={key}>
          <table className="data-table">
            <thead>
              <tr>
                {headers.map((v, j) => (
                  <th key={j}>{inline(v, sessionId)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r, j) => (
                <tr key={j}>
                  {r.map((v, k) => (
                    <td key={k}>{inline(v, sessionId)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
      continue;
    }
    if (/^\s*([-*+] |\d+\. )/.test(line)) {
      const ordered = /^\s*\d+\./.test(line);
      const items: ReactNode[] = [];
      const pattern = ordered ? /^\s*\d+\.\s+/ : /^\s*[-*+]\s+/;
      while (i < lines.length && pattern.test(lines[i])) {
        items.push(<li key={i}>{inline(lines[i++].replace(pattern, ""), sessionId)}</li>);
      }
      blocks.push(ordered ? <ol key={key}>{items}</ol> : <ul key={key}>{items}</ul>);
      continue;
    }
    if (/^>\s?/.test(line)) {
      const quote: string[] = [];
      while (i < lines.length && /^>/.test(lines[i])) quote.push(lines[i++].replace(/^>\s?/, ""));
      blocks.push(<blockquote key={key}>{inline(quote.join("\n"), sessionId)}</blockquote>);
      continue;
    }
    blocks.push(<p key={key}>{inline(line, sessionId)}</p>);
    i++;
  }
  return <div className="markdown-view">{blocks}</div>;
}
