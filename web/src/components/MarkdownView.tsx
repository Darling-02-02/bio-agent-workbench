import { Fragment, useState, type ReactNode } from "react";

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
  onSendToCoder?: (code: string, lang: string) => void;
  onSaveToWorkspace?: (code: string, lang: string) => void;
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

function CodeBlock({ language, code, onSendToCoder, onSaveToWorkspace }: { language: string; code: string } & Actions) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="markdown-code">
      <div className="section-heading">
        <span>{language || "text"}</span>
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
          <button className="btn sm" onClick={() => onSendToCoder(code, normalizeLanguage(language))}>
            ▶ 送到生信工坊
          </button>
        )}
        {onSaveToWorkspace && (
          <button className="btn sm" onClick={() => onSaveToWorkspace(code, normalizeLanguage(language))}>
            💾 保存到工作区
          </button>
        )}
      </div>
      <pre>
        <code>{code}</code>
      </pre>
    </div>
  );
}

export default function MarkdownView({ text, sessionId, ...actions }: { text: string } & Actions) {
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
      blocks.push(<CodeBlock {...actions} key={key} language={language} code={content.join("\n")} />);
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
