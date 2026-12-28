import { Fragment, useState, type ReactNode } from "react";

function inline(text: string): ReactNode[] {
  return text.split(/(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*)/g).map((part,i) => part.startsWith("`") ? <code key={i}>{part.slice(1,-1)}</code> : part.startsWith("**") ? <strong key={i}>{part.slice(2,-2)}</strong> : part.startsWith("*") ? <em key={i}>{part.slice(1,-1)}</em> : <Fragment key={i}>{part}</Fragment>);
}
type Actions = {onSendToCoder?: (code: string, lang: string) => void; onSaveToWorkspace?: (code: string, lang: string) => void};
export function normalizeLanguage(lang: string) { return ({py:"python", python3:"python", R:"r", sh:"bash", shell:"bash", js:"javascript", node:"javascript"} as Record<string,string>)[lang] || lang.toLowerCase(); }
function CodeBlock({language, code, onSendToCoder, onSaveToWorkspace}: {language: string; code: string} & Actions) {
  const [copied,setCopied] = useState(false);
  return <div className="markdown-code"><div className="section-heading"><span>{language || "text"}</span><button className="btn sm" onClick={async () => {try {await navigator.clipboard.writeText(code); setCopied(true); window.setTimeout(() => setCopied(false),2000);} catch {setCopied(false);}}}>{copied ? "已复制" : "复制代码"}</button>{onSendToCoder && <button className="btn sm" onClick={() => onSendToCoder(code, normalizeLanguage(language))}>▶ 送到代码者</button>}{onSaveToWorkspace && <button className="btn sm" onClick={() => onSaveToWorkspace(code, normalizeLanguage(language))}>💾 保存到工作区</button>}</div><pre><code>{code}</code></pre></div>;
}
export default function MarkdownView({text, ...actions}: {text: string} & Actions) {
  const lines = text.replace(/\r\n/g,"\n").split("\n"); const blocks: ReactNode[] = [];
  const cells = (s: string) => s.trim().replace(/^\||\|$/g, "").split("|").map(v => v.trim());
  for(let i=0;i<lines.length;) {
    const line = lines[i]; const key=i;
    if(!line.trim()) {i++; continue;}
    if(line.startsWith("```")) {const language=line.slice(3).trim(); const content: string[]=[]; i++; while(i<lines.length && !lines[i].startsWith("```")) content.push(lines[i++]); if(i<lines.length)i++; blocks.push(<CodeBlock {...actions} key={key} language={language} code={content.join("\n")} />); continue;}
    const heading = /^(#{1,3})\s+(.+)$/.exec(line);
    if(heading) {blocks.push(heading[1].length===1 ? <h1 key={key}>{inline(heading[2])}</h1> : heading[1].length===2 ? <h2 key={key}>{inline(heading[2])}</h2> : <h3 key={key}>{inline(heading[2])}</h3>); i++; continue;}
    if(line.includes("|") && i+1<lines.length && /^\s*\|?\s*:?-{3,}/.test(lines[i+1])) {const headers=cells(line); i+=2; const rows: string[][]=[]; while(i<lines.length && lines[i].includes("|")) rows.push(cells(lines[i++])); blocks.push(<div className="table-scroll" key={key}><table className="data-table"><thead><tr>{headers.map((v,j)=><th key={j}>{inline(v)}</th>)}</tr></thead><tbody>{rows.map((r,j)=><tr key={j}>{r.map((v,k)=><td key={k}>{inline(v)}</td>)}</tr>)}</tbody></table></div>); continue;}
    if(/^\s*([-*+] |\d+\. )/.test(line)) {const ordered=/^\s*\d+\./.test(line); const items: ReactNode[]=[]; const pattern=ordered ? /^\s*\d+\.\s+/ : /^\s*[-*+]\s+/; while(i<lines.length && pattern.test(lines[i])) {items.push(<li key={i}>{inline(lines[i++].replace(pattern,""))}</li>);} blocks.push(ordered ? <ol key={key}>{items}</ol> : <ul key={key}>{items}</ul>); continue;}
    if(/^>\s?/.test(line)) {const quote: string[]=[]; while(i<lines.length && /^>/.test(lines[i])) quote.push(lines[i++].replace(/^>\s?/,"")); blocks.push(<blockquote key={key}>{inline(quote.join("\n"))}</blockquote>); continue;}
    blocks.push(<p key={key}>{inline(line)}</p>); i++;
  }
  return <div className="markdown-view">{blocks}</div>;
}
