import { useEffect, useRef, useState, type ReactNode } from "react";
import { api, del, post, put } from "../api";
import type { ToastItem, User } from "../types";

type Language = "python" | "r" | "pymol" | "bash";
type License = "MIT" | "Apache-2.0" | "GPL-3.0" | "BSD-3-Clause" | "CC-BY-4.0";
type Visibility = "public" | "private";
export type MarketplaceItem = {
  id: string; user_id: number; author_name: string; author_github: string; author_avatar: string;
  title: string; category: string; language: Language; license: License; tags: string[];
  description: string; tutorial: string; code: string; preview_image: string; source_url: string;
  forked_from: string; forks_count: number; stars_count: number; downloads_count: number;
  github_stars?: number | null; github_stars_synced_at?: string;
  visibility: Visibility; starred_by_me: boolean; is_owner: boolean; created_at: string; updated_at: string;
};
const CATEGORIES = ["转录组", "单细胞与空间", "结构生物/PyMOL", "临床与生存", "通路富集", "表观与变异", "SOP 流水线"];
const LANGUAGES: Language[] = ["python", "r", "pymol", "bash"];
const LICENSES: License[] = ["MIT", "Apache-2.0", "GPL-3.0", "BSD-3-Clause", "CC-BY-4.0"];
type Draft = {
  id?: string; title: string; category: string; language: Language; license: License;
  visibility: Visibility; tags: string; source_url: string; description: string; tutorial: string;
  code: string; preview_image: string; preview_base64?: string;
};
type Props = {
  user: User | null;
  editorCode: string;
  editorLanguage: string;
  publishFromEditor: boolean;
  onPublishOpened: () => void;
  onLoadCode: (code: string, language: Language) => void;
  onSendToChat: (prompt: string, attachments?: string[]) => void;
  notify: (text: string, type?: ToastItem["type"]) => void;
};
const message = (e: unknown) => e instanceof Error ? e.message : String(e);
const itemPath = (id: string) => `/api/marketplace/items/${encodeURIComponent(id)}`;
function previewUrl(value: string) {
  return value.startsWith("/") || /^https?:\/\//i.test(value) ? value : `/api/marketplace/previews/${encodeURIComponent(value)}`;
}
function newDraft(code = "", language = "python"): Draft {
  return { title: "", category: CATEGORIES[0], language: LANGUAGES.includes(language as Language) ? language as Language : "python",
    license: "MIT", visibility: "public", tags: "", source_url: "", description: "", tutorial: "", code, preview_image: "" };
}

function MarketplaceDialog({ title, onClose, busy, children }: { title: string; onClose: () => void; busy: boolean; children: ReactNode }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);
  return <dialog ref={dialog} className="marketplace-dialog" aria-labelledby="marketplace-dialog-title" onCancel={e => { e.preventDefault(); if (!busy) onClose(); }}>
    <div className="section-heading"><h3 id="marketplace-dialog-title">{title}</h3><button type="button" className="btn sm" disabled={busy} onClick={onClose}>关闭</button></div>
    {children}
  </dialog>;
}

export default function BioMarketplacePanel({ user, editorCode, editorLanguage, publishFromEditor, onPublishOpened, onLoadCode, onSendToChat, notify }: Props) {
  const [items, setItems] = useState<MarketplaceItem[]>([]);
  const [scope, setScope] = useState<"all" | "mine" | "starred">("all");
  const [category, setCategory] = useState("");
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState("stars");
  const [revision, setRevision] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const lock = useRef(false);
  const autoSynced = useRef(false);
  const pendingGhReturn = useRef(false);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [formError, setFormError] = useState("");
  const [previewBusy, setPreviewBusy] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [manifest, setManifest] = useState<Record<string, unknown> | null>(null);
  const [importName, setImportName] = useState("");
  const [importError, setImportError] = useState("");
  const [reading, setReading] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true); setError("");
    const timer = window.setTimeout(async () => {
      try {
        const params = new URLSearchParams({ category, query: query.trim(), mine: scope === "mine" ? "1" : "0", starred: scope === "starred" ? "1" : "0", sort });
        const r = await api<{ ok: boolean; items: MarketplaceItem[] }>(`/api/marketplace/items?${params}`, { signal: controller.signal });
        if (!r.ok) throw new Error("集市加载失败");
        if (!controller.signal.aborted) {
          setItems(r.items);
          if (!autoSynced.current && r.items.some(i => githubUrlOf(i) && i.github_stars == null)) {
            autoSynced.current = true;
            post<{ ok: boolean; updated: number }>("/api/marketplace/sync-github-stars", { force: false })
              .then(res => { if (res.updated > 0) setRevision(v => v + 1); })
              .catch(() => {});
          }
        }
      } catch (e) {
        if (!controller.signal.aborted) { setError(message(e)); setItems([]); }
      } finally { if (!controller.signal.aborted) setLoading(false); }
    }, 250);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [scope, category, query, sort, revision, user?.id]);

  useEffect(() => {
    let alive = true;
    const syncNow = (force: boolean) => {
      post<{ ok: boolean; updated: number }>("/api/marketplace/sync-github-stars", { force })
        .then(res => { if (alive && res.updated > 0) setRevision(v => v + 1); })
        .catch(() => {});
    };
    const onFocus = () => {
      if (document.visibilityState && document.visibilityState !== "visible") return;
      const force = pendingGhReturn.current;
      pendingGhReturn.current = false;
      syncNow(force);
    };
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onFocus);
    const interval = window.setInterval(() => syncNow(false), 60_000);
    return () => {
      alive = false;
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onFocus);
      window.clearInterval(interval);
    };
  }, []);

  useEffect(() => {
    if (publishFromEditor) {
      setFormError(""); setDraft(newDraft(editorCode, editorLanguage)); onPublishOpened();
    }
  }, [publishFromEditor]);

  async function act(key: string, fn: () => Promise<void>) {
    if (lock.current) return;
    lock.current = true; setBusy(key);
    try { await fn(); }
    catch (e) { notify(message(e), "bad"); }
    finally { lock.current = false; setBusy(""); }
  }
  function edit(item?: MarketplaceItem) {
    setFormError("");
    setDraft(item ? { ...item, tags: item.tags.join(", ") } : newDraft());
  }
  function field<K extends keyof Draft>(key: K, value: Draft[K]) {
    setDraft(old => old ? { ...old, [key]: value } : old);
  }
  async function uploadPreview(file?: File) {
    if (!file) return;
    if (!["image/png", "image/jpeg", "image/webp"].includes(file.type) || file.size > 2.5 * 1024 * 1024) {
      setFormError("请选择不超过 2.5 MB 的 PNG / JPG / WebP 图片"); return;
    }
    setPreviewBusy(true); setFormError("");
    try {
      const data = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result));
        reader.onerror = () => reject(new Error("预览图读取失败"));
        reader.readAsDataURL(file);
      });
      field("preview_base64", data);
    } catch (e) { setFormError(message(e)); }
    finally { setPreviewBusy(false); }
  }
  async function save() {
    if (!draft || lock.current || previewBusy) return;
    if (!draft.title.trim() || !draft.code.trim()) { setFormError("请填写标题和代码"); return; }
    if (draft.source_url && !/^https:\/\/(www\.)?github\.com\//i.test(draft.source_url)) {
      setFormError("源码地址请填写 https://github.com/…"); return;
    }
    lock.current = true; setBusy("save"); setFormError("");
    try {
      const body = { title: draft.title.trim(), category: draft.category, language: draft.language, license: draft.license,
        visibility: draft.visibility, tags: [...new Set(draft.tags.split(/[,，]/).map(t => t.trim()).filter(Boolean))],
        source_url: draft.source_url.trim(), description: draft.description.trim(), tutorial: draft.tutorial.trim(), code: draft.code,
        preview_image: draft.preview_image, ...(draft.preview_base64 ? { preview_base64: draft.preview_base64 } : {}) };
      const r = draft.id ? await put<{ ok: boolean; item: MarketplaceItem }>(itemPath(draft.id), body)
        : await post<{ ok: boolean; item: MarketplaceItem }>("/api/marketplace/items", body);
      if (!r.ok) throw new Error("保存模板失败");
      setDraft(null); setScope("mine"); setCategory(""); setQuery(""); setRevision(v => v + 1);
      notify(draft.id ? "模板已更新" : "模板已发布", "ok");
    } catch (e) { setFormError(message(e)); }
    finally { lock.current = false; setBusy(""); }
  }
  async function readManifest(file?: File) {
    setManifest(null); setImportError(""); setImportName(file?.name || "");
    if (!file) return;
    setReading(true);
    try {
      const data: unknown = JSON.parse(await file.text());
      if (!data || typeof data !== "object" || Array.isArray(data)) throw new Error("manifest.json 顶层必须是 JSON 对象");
      setManifest(data as Record<string, unknown>);
    } catch (e) { setImportError(`无法读取 JSON：${message(e)}`); }
    finally { setReading(false); }
  }
  async function importManifest() {
    if (!manifest || lock.current) return;
    lock.current = true; setBusy("import"); setImportError("");
    try {
      const r = await post<{ ok: boolean; items: MarketplaceItem[] }>("/api/marketplace/import", { manifest });
      if (!r.ok) throw new Error("导入失败");
      notify(`已导入 ${r.items.length} 个模板`, "ok"); setImportOpen(false);
      setScope("mine"); setCategory(""); setQuery(""); setRevision(v => v + 1);
    } catch (e) { setImportError(message(e)); }
    finally { lock.current = false; setBusy(""); }
  }

const WORKBENCH_GITHUB_REPO = "https://github.com/Darling-02-02/bio-agent-workbench";
function githubUrlOf(item: MarketplaceItem) {
  if (item.source_url && /^https:\/\/(www\.)?github\.com\/[^/\s]+\/[^/\s]+/i.test(item.source_url)) return item.source_url;
  return "";
}
function githubRepoLabel(url: string) {
  const m = url.match(/^https:\/\/(?:www\.)?github\.com\/([^/\s]+\/[^/\s#?]+)/i);
  return m ? m[1].replace(/\.git$/i, "") : "GitHub";
}

  return <div className="marketplace-panel">
    <div className="section-heading marketplace-heading">
      <div className="marketplace-author-pill">
        {user?.avatar_url && <img src={user.avatar_url} alt="" className="marketplace-avatar" referrerPolicy="no-referrer" />}
        <b>{user ? user.github_login ? `@${user.github_login}` : user.name : "未登录"}</b>
      </div>
      <div className="row wrap"><button className="btn primary" disabled={!user || !!busy} onClick={() => edit()}>＋ 发布我的模板/SOP</button>
        <button className="btn" disabled={!user || !!busy} onClick={() => { setImportOpen(true); setManifest(null); setImportName(""); setImportError(""); }}>导入开源 JSON</button>
        <a className="btn" href={WORKBENCH_GITHUB_REPO} target="_blank" rel="noreferrer">⭐ 工作台仓库 ↗</a></div>
    </div>
    <section className="card marketplace-filters">
      <div className="row wrap" role="group" aria-label="集市范围">{([["all", "全部开源"], ["mine", "我的发布"], ["starred", "我的收藏 ★"]] as const).map(([id, label]) =>
        <button key={id} className={"chip-btn " + (scope === id ? "on" : "")} aria-pressed={scope === id} disabled={id !== "all" && !user} onClick={() => setScope(id)}>{label}</button>)}</div>
      <div className="marketplace-filter-row">
        <select aria-label="集市分类" value={category} onChange={e => setCategory(e.target.value)}><option value="">全部分类</option>{CATEGORIES.map(c => <option key={c}>{c}</option>)}</select>
        <input type="search" aria-label="搜索集市" placeholder="搜索模板、SOP、标签…" value={query} onChange={e => setQuery(e.target.value)} />
        <select aria-label="集市排序" value={sort} onChange={e => setSort(e.target.value)}>{[["stars", "最多 Star"], ["newest", "最新发布"], ["forks", "最多 Fork"], ["downloads", "最多下载"]].map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select>
        <button className="btn sm primary" disabled={loading || !!busy} onClick={() => void act("discover-gh", async () => {
          const r = await post<{ ok: boolean; added: number; updated: number }>("/api/marketplace/discover-github", { query: query.trim(), limit: 8 });
          setScope("all"); setRevision(v => v + 1);
          notify(`GitHub 实时同步完成：新增 ${r.added} 个、更新 ${r.updated} 个生信开源项目`, "ok");
        })}>{busy === "discover-gh" ? "拉取中…" : "🔥 实时拉取 GitHub 生信开源"}</button>
        <button className="btn sm" disabled={loading || !!busy} onClick={() => void act("sync-gh", async () => {
          const r = await post<{ ok: boolean; updated: number; repos: Record<string, number> }>("/api/marketplace/sync-github-stars", { force: true });
          setRevision(v => v + 1);
          notify(`已同步 ${Object.keys(r.repos || {}).length} 个 GitHub 仓库 Star 数`, "ok");
        })}>{busy === "sync-gh" ? "同步中…" : "同步 GitHub Star"}</button>
        <button className="btn sm" disabled={loading} onClick={() => setRevision(v => v + 1)}>刷新</button>
      </div>
    </section>
    {error && <div className="banner bad-text" role="alert">{error}</div>}
    <div className="marketplace-grid" aria-busy={loading}>
      {items.map(item => <article className="card marketplace-item" key={item.id}>
        {item.preview_image && <img className="marketplace-preview" src={previewUrl(item.preview_image)} alt={`${item.title} 预览`} loading="lazy" referrerPolicy="no-referrer" />}
        <div className="row wrap"><h3>{item.title}</h3><span className="chip">{item.license}</span><span className="chip">{item.language}</span>{item.forked_from && <span className="chip">Forked</span>}{item.visibility === "private" && <span className="chip">私有</span>}</div>
        <div className="marketplace-author muted small">{item.author_avatar && <img className="marketplace-avatar" src={item.author_avatar} alt="" loading="lazy" referrerPolicy="no-referrer" />}<span>{item.author_name}</span>
          {item.author_github && <a href={`https://github.com/${encodeURIComponent(item.author_github)}`} target="_blank" rel="noreferrer">@{item.author_github} ↗</a>}</div>
        <p className="marketplace-description muted">{item.description}</p>
        <div className="row wrap">{item.tags.map((tag, i) => <span className="chip" key={`${tag}:${i}`}>{tag}</span>)}</div>
        <div className="row wrap marketplace-actions">
          {(() => {
            const ghUrl = githubUrlOf(item);
            return <>
              <button className={"btn sm " + (item.starred_by_me ? "active" : "")} aria-label={`${item.starred_by_me ? "取消收藏" : "收藏"} ${item.title}`} title={ghUrl ? `收藏并前往 ${githubRepoLabel(ghUrl)}` : "收藏"} aria-pressed={item.starred_by_me} disabled={!user || !!busy} onClick={() => void act(`star:${item.id}`, async () => {
                const r = await post<{ ok: boolean; starred: boolean; stars_count: number }>(`${itemPath(item.id)}/star`);
                if (!r.ok) throw new Error("收藏操作失败");
                setItems(old => old.map(i => i.id === item.id ? { ...i, starred_by_me: r.starred, stars_count: r.stars_count } : i)); setRevision(v => v + 1);
                if (r.starred && ghUrl) { pendingGhReturn.current = true; window.open(ghUrl, "_blank", "noopener,noreferrer"); }
              })}>★ {item.stars_count}</button>
              {ghUrl && <a className="btn sm" href={ghUrl} target="_blank" rel="noreferrer" title={ghUrl} onClick={() => { pendingGhReturn.current = true; }}>⭐ {githubRepoLabel(ghUrl)}{item.github_stars != null ? ` · ★ ${item.github_stars.toLocaleString()}` : ""} ↗</a>}
            </>;
          })()}
          <button className="btn sm" disabled={!user || !!busy} onClick={() => void act(`fork:${item.id}`, async () => {
            const r = await post<{ ok: boolean; item: MarketplaceItem }>(`${itemPath(item.id)}/fork`, {});
            if (!r.ok) throw new Error("Fork 失败");
            setScope("mine"); setCategory(""); setQuery(""); setRevision(v => v + 1); notify("已 Fork 到我的发布", "ok");
          })}>⑂ Fork ({item.forks_count})</button>
          <button className="btn sm primary" onClick={() => onLoadCode(item.code, item.language)}>▶ 载入代码</button>
          <a className="btn sm" href={`${itemPath(item.id)}/export`} download>📦 导出开源包</a>
          <button className="btn sm" onClick={() => onSendToChat(`# ${item.title}\n\n作者：${item.author_name}${item.author_github ? ` (@${item.author_github})` : ""}\n许可证：${item.license}\n\n${item.description}\n\n${item.tutorial}\n\n\`\`\`${item.language}\n${item.code}\n\`\`\``)}>💬 送入对话</button>
          {item.is_owner && <><button className="btn sm" disabled={!!busy} onClick={() => edit(item)}>编辑</button><button className="btn sm danger" disabled={!!busy} onClick={() => {
            if (window.confirm(`删除「${item.title}」？`)) void act(`delete:${item.id}`, async () => {
              const r = await del<{ ok: boolean }>(itemPath(item.id)); if (!r.ok) throw new Error("删除失败");
              setItems(old => old.filter(i => i.id !== item.id)); setRevision(v => v + 1); notify("模板已删除", "ok");
            });
          }}>删除</button></>}
          <span className="muted small">↓ {item.downloads_count}</span>
        </div>
      </article>)}
    </div>
    {loading && <div className="empty" role="status">正在加载集市…</div>}
    {!loading && !error && !items.length && <div className="empty">暂无匹配模板</div>}

    {draft && <MarketplaceDialog title={draft.id ? "编辑模板 / SOP" : "发布模板 / SOP"} busy={!!busy || previewBusy} onClose={() => setDraft(null)}>
      <form className="marketplace-form" onSubmit={e => { e.preventDefault(); void save(); }}>
        <fieldset disabled={!!busy || previewBusy}>
          <div className="form-grid">
            <label>标题<input autoFocus required value={draft.title} onChange={e => field("title", e.target.value)} /></label>
            <label>分类<select value={draft.category} onChange={e => field("category", e.target.value)}>{!CATEGORIES.includes(draft.category) && <option>{draft.category}</option>}{CATEGORIES.map(c => <option key={c}>{c}</option>)}</select></label>
            <label>语言<select value={draft.language} onChange={e => field("language", e.target.value as Language)}>{LANGUAGES.map(l => <option key={l}>{l}</option>)}</select></label>
            <label>许可证<select value={draft.license} onChange={e => field("license", e.target.value as License)}>{LICENSES.map(l => <option key={l}>{l}</option>)}</select></label>
            <label>可见性<select value={draft.visibility} onChange={e => field("visibility", e.target.value as Visibility)}><option value="public">公开 public</option><option value="private">私有 private</option></select></label>
            <label>标签（逗号分隔）<input value={draft.tags} onChange={e => field("tags", e.target.value)} /></label>
          </div>
          <label>Source GitHub URL（可选）<input type="url" placeholder="https://github.com/…" value={draft.source_url} onChange={e => field("source_url", e.target.value)} /></label>
          <label>简介<textarea rows={2} value={draft.description} onChange={e => field("description", e.target.value)} /></label>
          <label>教程 / SOP 步骤<textarea rows={4} value={draft.tutorial} onChange={e => field("tutorial", e.target.value)} /></label>
          <label>预览图（PNG / JPG / WebP，≤ 2.5 MB）<input type="file" accept="image/png,image/jpeg,image/webp" onChange={e => { void uploadPreview(e.target.files?.[0]); e.target.value = ""; }} /></label>
          {(draft.preview_base64 || draft.preview_image) && <div className="row wrap"><img className="marketplace-upload-preview" alt="待发布预览图" src={draft.preview_base64 || previewUrl(draft.preview_image)} /><button type="button" className="btn sm" onClick={() => setDraft(old => old ? { ...old, preview_image: "", preview_base64: undefined } : old)}>移除预览图</button></div>}
          <div className="section-heading"><span>代码</span><button type="button" className="btn sm" disabled={!editorCode.trim() || !LANGUAGES.includes(editorLanguage as Language)} onClick={() => setDraft(old => old ? { ...old, code: editorCode, language: editorLanguage as Language } : old)}>从当前编辑器载入代码</button></div>
          <textarea aria-label="发布代码" required className="mono marketplace-code" spellCheck={false} rows={10} value={draft.code} onChange={e => field("code", e.target.value)} />
        </fieldset>
        {formError && <div className="bad-text" role="alert">{formError}</div>}
        {previewBusy && <div className="muted small" role="status">正在读取预览图…</div>}
        <div className="row wrap"><button className="btn primary" disabled={!!busy || previewBusy || !draft.title.trim() || !draft.code.trim()}>{busy === "save" ? "保存中…" : draft.id ? "保存修改" : "发布模板 / SOP"}</button><button type="button" className="btn" disabled={!!busy || previewBusy} onClick={() => setDraft(null)}>取消</button></div>
      </form>
    </MarketplaceDialog>}
    {importOpen && <MarketplaceDialog title="导入开源 JSON" busy={!!busy || reading} onClose={() => setImportOpen(false)}>
      <form className="marketplace-form" onSubmit={e => { e.preventDefault(); void importManifest(); }}>
        <label>选择 manifest.json<input type="file" accept=".json,application/json" disabled={!!busy || reading} onChange={e => { void readManifest(e.target.files?.[0]); e.target.value = ""; }} /></label>
        {importName && <div className="muted small">{importName}{reading ? " · 读取中…" : manifest ? " · JSON 已就绪" : ""}</div>}
        {importError && <div className="bad-text" role="alert">{importError}</div>}
        <div><button className="btn primary" disabled={!manifest || !!busy || reading}>{busy === "import" ? "导入中…" : "导入到我的发布"}</button></div>
      </form>
    </MarketplaceDialog>}
  </div>;
}
