import { useEffect, useMemo, useRef, useState } from "react";
import { api, post, put, del, ApiError } from "../api";
import type { ToastItem } from "../types";
import ExecutionGate from "./ExecutionGate";
import { BIO_STRUCT_TOOLS, QUICK_TOOLS } from "./mcpTools";
import AgentBridgePanel, { type AgentBridgeProps } from "./AgentBridgePanel";

type Server = {id:string;name:string;description:string;builtin:boolean;status:string;error?:string;tools:number};
type Preset = {id:string;name:string;description:string;runtime:string;status:"configured"|"ready"|"missing_runtime"|string;runtime_available:boolean;configured:boolean;install_url:string;doc_url?:string;optional_env?:string[]};
type RuntimeInfo = {name:string;label:string;available:boolean;path:string;install_url:string;install_hint?:string};
type PresetScan = {presets:Preset[];runtimes:Record<string,RuntimeInfo>;configured_ids:string[];builtin_servers?:string[];external_servers?:string[]};
type Spec = {type?:string;default?:unknown;description?:string;enum?:unknown[]};
type Tool = {server:string;name:string;description:string;inputSchema:{properties?:Record<string,Spec>;required?:string[]}};
type BioConfig = {tbtools_jar:string;java_path:string;extra_bio_dirs:string[];pymol_path:string;vina_path:string};
type Status = {java_available:boolean;java_path:string;java_version:string;tbtools_found:boolean;tbtools_jar:string};
const keyOf = (t:Tool) => t.server + ":" + t.name;
function defaults(t:Tool) {return Object.fromEntries(Object.entries(t.inputSchema.properties || {}).filter(([,s]) => s.default !== undefined).map(([k,s]) => [k,s.default]));}
function pretty(text:string) {try {return JSON.stringify(JSON.parse(text),null,2);} catch {return text;}}
export default function McpView({notify, ...bridgeProps}: AgentBridgeProps) {
  const [section, setSection] = useState(() => sessionStorage.getItem("bio-mcp-section") === "bridge" ? "bridge" : "mcp");
  const [servers,setServers] = useState<Server[]>([]), [tools,setTools] = useState<Tool[]>([]);
  const [filter,setFilter] = useState("all"), [query,setQuery] = useState("");
  const [activeKey,setActiveKey] = useState("");
  const [argsText,setArgsText] = useState("{}"), [jsonMode,setJsonMode] = useState(false);
  const [result,setResult] = useState(""), [ok,setOk] = useState<boolean|null>(null), [elapsed,setElapsed] = useState(0);
  const [invalidFields,setInvalidFields] = useState<string[]>([]);
  const [busy,setBusy] = useState(false), [gate,setGate] = useState(false);
  const [config,setConfig] = useState<BioConfig>({tbtools_jar:"",java_path:"",extra_bio_dirs:[],pymol_path:"",vina_path:""}), [status,setStatus] = useState<Status|null>(null);
  const [configs,setConfigs] = useState<Record<string,string>>({});
  const [external,setExternal] = useState({id:"",name:"",description:"",command:"",args:"",env:""});
  const [presets,setPresets] = useState<Preset[]>([]), [runtimes,setRuntimes] = useState<Record<string,RuntimeInfo>>({});
  const [scanning,setScanning] = useState(false), [installing,setInstalling] = useState("");
  const invoker = useRef<HTMLDivElement>(null);
  const active = tools.find(t => keyOf(t) === activeKey);
  let values: Record<string,unknown> = {}; let jsonValid = true;
  try {values = JSON.parse(argsText); if(!values || typeof values !== "object" || Array.isArray(values)) throw new Error();} catch {jsonValid = false;}
  async function act(fn:()=>Promise<void>) {setBusy(true);setGate(false); try {await fn();} catch(e) {if(e instanceof ApiError && e.status===403)setGate(true);notify(e instanceof Error ? e.message : String(e),"bad");} finally {setBusy(false);}}
  async function load() {const [s,t] = await Promise.all([api<{servers:Server[]}>("/api/mcp/servers"),api<{tools:Tool[]}>("/api/mcp/tools")]);setServers(s.servers);setTools(t.tools);setActiveKey(k => t.tools.some(t => keyOf(t)===k) ? k : t.tools[0] ? keyOf(t.tools[0]) : "");}
  async function loadBio() {const r = await api<{config:BioConfig;status:Status}>("/api/mcp/bio-tools/config");setConfig(r.config);setStatus(r.status);}
  function applyScan(r:PresetScan) {setPresets(r.presets);setRuntimes(r.runtimes);}
  async function scanPresets() {setScanning(true); try {const r = await post<PresetScan & {ok:boolean}>("/api/mcp/scan",{});applyScan(r);notify("扫描完成","ok");} catch(e) {notify(e instanceof Error ? e.message : String(e),"bad");} finally {setScanning(false);}}
  async function installPreset(p:Preset) {
    setInstalling(p.id);
    try {
      const r = await post<{ok:boolean;error?:string;message?:string;scan?:PresetScan}>("/api/mcp/presets/"+encodeURIComponent(p.id)+"/install",{});
      if(r.scan) applyScan(r.scan);
      if(!r.ok) {notify(r.message || "接入失败","bad");return;}
      notify(p.name+" 已一键接入","ok");
      await load();
    } catch(e) {if(e instanceof ApiError && e.status===403)setGate(true);notify(e instanceof Error ? e.message : String(e),"bad");}
    finally {setInstalling("");}
  }
  async function removePreset(p:Preset) {await act(async()=>{await del("/api/mcp/servers/"+encodeURIComponent(p.id));await load();applyScan(await api<PresetScan>("/api/mcp/presets"));notify(p.name+" 已移除","ok");});}
  useEffect(() => {void act(async () => {const results = await Promise.allSettled([load(),loadBio(),api<{configs:Record<string,string>}>("/api/mcp/client-configs").then(r=>setConfigs(r.configs)),api<PresetScan>("/api/mcp/presets").then(applyScan)]); for(const r of results) if(r.status==="rejected") notify(String(r.reason),"bad");});},[]);
  const matches = (server:string) => filter === "all" || filter === server || (filter === "external" && !["bio","bio-tools","bio-struct"].includes(server));
  const filteredTools = useMemo(() => tools.filter(t => matches(t.server) && (t.name+" "+t.description).toLowerCase().includes(query.toLowerCase())),[tools,filter,query]);
  function choose(t:Tool) {setInvalidFields([]);setActiveKey(keyOf(t));setArgsText(JSON.stringify(defaults(t),null,2));setResult("");setOk(null);}
  function setField(k:string,v:unknown) {const next={...values};if(v===undefined)delete next[k];else next[k]=v;setArgsText(JSON.stringify(next,null,2));}
  async function copy(text:string) {try {await navigator.clipboard.writeText(text);notify("已复制","ok");} catch {notify("复制失败，请手动选择文本复制","warn");}}
  async function call() {
    if(!active || !jsonValid || invalidFields.length) {notify("参数必须是合法 JSON 对象","warn");return;}
    const missing=(active.inputSchema.required||[]).filter(k => values[k]===undefined || values[k]==="");
    if(missing.length) {notify("请填写必填参数："+missing.join(", "),"warn");return;}
    await act(async () => {const start=performance.now(); setResult("");setOk(null);try {const r = await post<{ok:boolean;is_error?:boolean;text:string}>("/api/mcp/call",{server:active.server,tool:active.name,arguments:values});setResult(pretty(r.text));setOk(r.ok && !r.is_error);} catch(e) {setOk(false);setResult(e instanceof Error ? e.message : String(e));throw e;} finally {setElapsed(Math.round(performance.now()-start));}});
  }
  return <div className="page mcp-page">
    <div className="page-head"><div><h2>生信 MCP & TBtools 软件中心</h2></div>{section === "mcp" && <button className="btn" disabled={busy} onClick={()=>act(async()=>{await post("/api/mcp/refresh",{});await load();await loadBio();})}>{busy ? "处理中…" : "刷新服务"}</button>}</div>
    <div className="mode-tabs" role="group" aria-label="MCP 中心子页">{[["mcp", "生信 MCP"], ["bridge", "双向 Agent 互控"]].map(([id, label]) => <button key={id} className={"btn " + (section === id ? "active" : "")} aria-pressed={section === id} onClick={() => { setSection(id); sessionStorage.setItem("bio-mcp-section", id); }}>{label}</button>)}</div>
    {section === "bridge" && <AgentBridgePanel {...bridgeProps} notify={notify} />}
    <div hidden={section !== "mcp"}>
    {gate && <ExecutionGate />}
    <section className="card">
      <div className="section-heading">
        <h3>一键接入推荐 MCP</h3>
        <div className="row wrap">
          {(["npx","uvx","python"] as const).map(name => {const rt = runtimes[name];return <span key={name} className={"chip "+(rt?.available?"ok":"warn")} title={rt?.path || rt?.install_hint || ""}>{name} {rt ? (rt.available ? "已就绪" : "未检测到") : "检测中…"}</span>;})}
          <button className="btn sm" disabled={scanning} onClick={()=>void scanPresets()}>{scanning ? "扫描中…" : "刷新扫描"}</button>
        </div>
      </div>
      <p className="muted small">打开页面时自动检测本机运行环境与已配置 MCP；一键接入只写入 mcp-servers.json，不会删除已有服务器。</p>
      <div className="server-grid">
        {presets.map(p=><section className="card" key={p.id}>
          <div className="section-heading"><h3>{p.name}</h3><span className={"chip "+(p.status==="configured"?"ok":p.status==="ready"?"":"bad")}>{p.status==="configured"?"已接入":p.status==="ready"?"可一键接入":"缺少运行环境"}</span></div>
          <p className="muted small">{p.description}</p>
          <div className="row wrap">
            <span className="chip">{p.runtime}</span>
            {p.optional_env?.length ? <span className="chip" title={p.optional_env.join(", ")}>可选变量：{p.optional_env.join(", ")}</span> : null}
            {p.status==="configured" && <><button className="btn sm" disabled>已接入</button>{p.configured && <button className="btn danger sm" disabled={busy} onClick={()=>void removePreset(p)}>移除</button>}</>}
            {p.status==="ready" && <button className="btn primary sm" disabled={installing===p.id} onClick={()=>void installPreset(p)}>{installing===p.id ? "安装并接入中…" : "一键安装并接入"}</button>}
            {p.status==="missing_runtime" && <a className="btn sm" href={p.install_url || runtimes[p.runtime]?.install_url || "#"} target="_blank" rel="noreferrer">去安装环境 ↗</a>}
          </div>
        </section>)}
        {!presets.length && <div className="empty">正在后台扫描推荐 MCP…</div>}
      </div>
    </section>
    <div className="mode-tabs">{[["all","全部"],["bio","数据库 MCP"],["bio-tools","TBtools & BioCLI"],["bio-struct","结构生物 & PyMOL"],["external","外部 MCP"]].map(([id,label])=><button className={"btn "+(filter===id?"active":"")} key={id} onClick={()=>setFilter(id)}>{label}</button>)}</div>
    <div className="server-grid">{servers.filter(s=>matches(s.id)).map(s=><section className="card" key={s.id}><div className="section-heading"><h3>{s.name}</h3><span className={"chip "+(s.status==="ready"?"ok":s.status==="error"?"bad":"")}>{s.status}</span></div><div className="row wrap"><span className="chip">{s.tools} 工具</span><span className="chip">{s.builtin?"内置":"外部"}</span>{!s.builtin&&<button className="btn danger sm" disabled={busy} onClick={()=>act(async()=>{await del(`/api/mcp/servers/${encodeURIComponent(s.id)}`);await load();})}>删除</button>}</div>{s.error&&<p className="bad-text">{s.error}</p>}</section>)}</div>
    <details className="card"><summary>＋ 添加外部 MCP</summary><form onSubmit={e=>{e.preventDefault();void act(async()=>{const args = external.args.trim().startsWith("[") ? JSON.parse(external.args) : external.args.trim().split(/\s+/).filter(Boolean);if(!Array.isArray(args)||args.some(a=>typeof a!=="string")) throw new Error("args 必须是字符串数组"); const env:Record<string,string>={};for(const line of external.env.split("\n").filter(l=>l.trim())) {const at=line.indexOf("=");if(at<1) throw new Error("环境变量请使用 KEY=VALUE");env[line.slice(0,at).trim()]=line.slice(at+1);} await post("/api/mcp/servers",{...external,args,env});await load();notify("外部 MCP 已保存","ok");});}}><div className="form-grid">{(["id","name","description","command"] as const).map(k=><label key={k}>{k}<input required={k==="id"||k==="command"} value={external[k]} onChange={e=>setExternal({...external,[k]:e.target.value})}/></label>)}</div><label>参数（空格 / 换行分隔，含空格的参数请使用 JSON 数组）<textarea value={external.args} onChange={e=>setExternal({...external,args:e.target.value})}/></label><label>环境变量（KEY=VALUE，每行一项）<textarea value={external.env} onChange={e=>setExternal({...external,env:e.target.value})}/></label><button className="btn primary" disabled={busy}>保存外部 MCP</button></form></details>
    <section className="card"><div className="section-heading"><h3>TBtools & Bio-Software 配置</h3><div className="row wrap"><span className={"chip "+(status?.java_available?"ok":"warn")}>Java {status?.java_available?"已检测":"未检测"}</span><span className={"chip "+(status?.tbtools_found?"ok":"warn")}>TBtools JAR {status?.tbtools_found?"已找到":"未找到"}</span></div></div><p className="muted mono">{status?.java_version} {status?.java_path}</p><p className="muted mono">{status?.tbtools_jar}</p><div className="form-grid"><label>TBtools JAR 路径<input placeholder="D:\TBtools\TBtools_jre1.6.jar" value={config.tbtools_jar} onChange={e=>setConfig({...config,tbtools_jar:e.target.value})}/></label><label>Java 路径（可选）<input value={config.java_path} onChange={e=>setConfig({...config,java_path:e.target.value})}/></label><label>PyMOL 路径（可选）<input placeholder="C:\Program Files\PyMOL\PyMOL.exe" value={config.pymol_path} onChange={e=>setConfig({...config,pymol_path:e.target.value})}/></label><label>AutoDock Vina 路径（可选）<input placeholder="C:\Tools\vina.exe" value={config.vina_path} onChange={e=>setConfig({...config,vina_path:e.target.value})}/></label><label>额外生信软件目录（每行一个）<textarea value={config.extra_bio_dirs.join("\n")} onChange={e=>setConfig({...config,extra_bio_dirs:e.target.value.split("\n")})}/></label></div><button className="btn primary" disabled={busy} onClick={()=>act(async()=>{const r=await put<{config:BioConfig;status:Status}>("/api/mcp/bio-tools/config",{...config,extra_bio_dirs:config.extra_bio_dirs.map(v=>v.trim()).filter(Boolean)});setConfig(r.config);setStatus(r.status);notify("配置已保存","ok");})}>保存配置</button><h4>零依赖 Python 生信分析 · 快速开始</h4><div className="row wrap">{QUICK_TOOLS.map(name=><button className="chip-btn" key={name} onClick={()=>{const t=tools.find(t=>t.server==="bio-tools"&&t.name===name);if(t){choose(t);setFilter("bio-tools");setQuery("");invoker.current?.scrollIntoView({behavior:"smooth",block:"start"});}else notify("工具尚未加载，请刷新服务","warn");}}>{name} ↗</button>)}</div><h4>结构生物 & PyMOL · 快速开始</h4><div className="row wrap">{BIO_STRUCT_TOOLS.map(name=><button className="chip-btn" key={name} onClick={()=>{const t=tools.find(t=>t.server==="bio-struct"&&t.name===name);if(t){choose(t);setFilter("bio-struct");setQuery("");invoker.current?.scrollIntoView({behavior:"smooth",block:"start"});}else notify("工具尚未加载，请刷新服务","warn");}}>{name} ↗</button>)}</div></section>
    <div className="workspace-grid"><section className="card"><h3>工具目录</h3><input className="full-width" aria-label="搜索 MCP 工具" placeholder="搜索名称或描述…" value={query} onChange={e=>setQuery(e.target.value)}/><p className="muted small">{filteredTools.length} 个匹配工具</p><div className="mcp-tools">{filteredTools.map(t=><button key={keyOf(t)} className={"mcp-tool "+(activeKey===keyOf(t)?"on":"")} onClick={()=>choose(t)}><b>{t.name}</b><small>{t.server} · {t.description}</small></button>)}{!filteredTools.length&&<div className="empty">没有匹配工具</div>}</div></section>
    <section className="card" ref={invoker}>{active?<><div className="section-heading"><h3>{active.name}</h3><span className="chip">{active.server}</span></div><div className="row wrap mode-tabs"><button className={"btn "+(!jsonMode?"active":"")} disabled={!jsonValid} onClick={()=>setJsonMode(false)}>表单模式</button><button className={"btn "+(jsonMode?"active":"")} disabled={invalidFields.length > 0} onClick={()=>setJsonMode(true)}>JSON 编辑模式</button></div>
    {jsonMode?<label>参数 JSON<textarea className="mono" rows={12} value={argsText} onChange={e=>setArgsText(e.target.value)}/>{!jsonValid&&<span className="bad-text">请输入 JSON 对象；修复后可返回表单模式。</span>}</label>:Object.entries(active.inputSchema.properties||{}).map(([k,s])=><label key={activeKey+k}>{k}{active.inputSchema.required?.includes(k)?" *":""}<small>{s.description}</small>{s.type==="boolean"?<input type="checkbox" checked={Boolean(values[k])} onChange={e=>setField(k,e.target.checked)}/>:s.enum?<select value={String(values[k]??"")} onChange={e=>setField(k,e.target.value)}><option value="">请选择</option>{s.enum.map(v=><option key={String(v)} value={String(v)}>{String(v)}</option>)}</select>:s.type==="array"||s.type==="object"?<JsonField type={s.type} value={values[k]} onInvalid={invalid=>setInvalidFields(old=>invalid ? Array.from(new Set([...old,k])) : old.filter(v=>v!==k))} onChange={v=>setField(k,v)}/>:s.type==="number"||s.type==="integer"?<input type="number" step={s.type==="integer"?1:"any"} value={String(values[k]??"")} onChange={e=>setField(k,e.target.value===""?undefined:Number(e.target.value))}/>: /text|fasta|gff|table/.test(k)?<textarea rows={6} value={String(values[k]??"")} onChange={e=>setField(k,e.target.value||undefined)}/>:<input value={String(values[k]??"")} onChange={e=>setField(k,e.target.value||undefined)}/>}</label>)}
    <div className="row wrap"><button className="btn primary" disabled={busy||!jsonValid||invalidFields.length > 0} onClick={call}>{busy?"调用中…":"调用工具"}</button>{ok!==null&&<><span className={"chip "+(ok?"ok":"bad")}>{ok?"成功":"失败"}</span><span className="chip">{elapsed} ms</span></>}</div>{result&&<><div className="section-heading"><h4>工具输出</h4><button className="btn sm" onClick={()=>copy(result)}>复制结果</button></div><pre className="log-box">{result}</pre></>}</>:<div className="empty">选择左侧工具开始分析</div>}</section></div>
    <details className="card"><summary>客户端配置导出 · Claude Code / Codex / Cursor / DSH</summary>{Object.keys(configs).length?Object.entries(configs).map(([k,v])=><section key={k}><div className="section-heading"><h4>{({claude_code:"Claude Code",codex:"Codex (TOML)",cursor:"Cursor",dsh:"DSH (YAML)"} as Record<string,string>)[k]||k}</h4><button className="btn sm" onClick={()=>copy(v)}>复制配置</button></div><pre className="log-box">{v}</pre></section>):<button className="btn" onClick={()=>act(async()=>setConfigs((await api<{configs:Record<string,string>}>("/api/mcp/client-configs")).configs))}>加载配置</button>}</details>
    </div>
  </div>;
}
function JsonField({value,onChange,onInvalid,type}: {value:unknown;onChange:(v:unknown)=>void;onInvalid:(invalid:boolean)=>void;type:string}) {
  const [text,setText]=useState(value===undefined?"":JSON.stringify(value,null,2));const [invalid,setInvalid]=useState(false);
  useEffect(()=>{setText(value===undefined?"":JSON.stringify(value,null,2));setInvalid(false);},[value]);
  return <><textarea className="mono" value={text} rows={4} onChange={e=>{setText(e.target.value);try {const v=e.target.value.trim()?JSON.parse(e.target.value):undefined;if(v!==undefined && (type==="array" ? !Array.isArray(v) : !v || typeof v!=="object" || Array.isArray(v))) throw new Error();onChange(v);setInvalid(false);onInvalid(false);} catch {setInvalid(true);onInvalid(true);}}}/>{invalid&&<span className="bad-text">请填写合法的 {type} JSON；修复后才可调用或切换模式。</span>}</>;
}
