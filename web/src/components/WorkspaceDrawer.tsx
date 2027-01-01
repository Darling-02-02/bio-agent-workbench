import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, post } from "../api";
import type { Session, ToastItem } from "../types";
import FilePreview from "./FilePreview";

type LocalFile = { name: string; path: string; size: number; mtime: number };
type SshHost = { id: string; name: string; host: string; port: number; username: string; work_dir?: string };
type RemoteEntry = { name: string; path: string; kind: "dir" | "file" | "link" | "other"; size: number };

function fmtSize(n: number) {
  if (!n) return "0 B";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

function fileIcon(name: string) {
  const low = name.toLowerCase();
  if (/\.(png|jpe?g|webp|svg|gif)$/.test(low)) return "🖼";
  if (/\.(csv|tsv|tab|xlsx?)$/.test(low)) return "📊";
  if (/\.(py|r|sh|js|ts|tsx)$/.test(low)) return "📜";
  if (/\.(pdf|docx?|md|txt)$/.test(low)) return "📄";
  if (/\.(fa|fasta|fq|fastq|gff3?|gtf|vcf|bed|bam|gz)$/.test(low)) return "🧬";
  return "▪";
}

const DRAWER_WIDTH_KEY = "bio-drawer-width";
const DRAWER_DEFAULT_WIDTH = 300;
const DRAWER_MIN_WIDTH = 220;
const DRAWER_MAX_WIDTH = 620;

function clampDrawerWidth(width: number) {
  const vwLimit = typeof window === "undefined" ? DRAWER_MAX_WIDTH : Math.floor(window.innerWidth * 0.55);
  return Math.max(DRAWER_MIN_WIDTH, Math.min(DRAWER_MAX_WIDTH, vwLimit, width));
}

function readDrawerWidth() {
  try {
    const raw = window.localStorage.getItem(DRAWER_WIDTH_KEY);
    const parsed = raw == null ? NaN : Number(raw);
    return Number.isFinite(parsed) ? clampDrawerWidth(parsed) : DRAWER_DEFAULT_WIDTH;
  } catch {
    return DRAWER_DEFAULT_WIDTH;
  }
}

type Props = {
  session: Session | null;
  attachments: string[];
  onToggleAttachment: (path: string) => void;
  onOpenWorkspace: () => void;
  onSendToChat: (prompt: string) => void;
  onClose: () => void;
  refreshTick: number;
  notify: (text: string, type?: ToastItem["type"]) => void;
};

export default function WorkspaceDrawer({
  session,
  attachments,
  onToggleAttachment,
  onOpenWorkspace,
  onSendToChat,
  onClose,
  refreshTick,
  notify,
}: Props) {
  const [tab, setTab] = useState<"local" | "ssh">("local");
  const [files, setFiles] = useState<LocalFile[]>([]);
  const [cwd, setCwd] = useState("");
  const [loading, setLoading] = useState(false);
  const [filter, setFilter] = useState("");
  const [previewPath, setPreviewPath] = useState("");
  const [drawerWidth, setDrawerWidth] = useState(readDrawerWidth);
  const widthRef = useRef(drawerWidth);
  widthRef.current = drawerWidth;
  const stopResizeRef = useRef<(() => void) | null>(null);

  const stopResize = useCallback(() => {
    stopResizeRef.current?.();
    stopResizeRef.current = null;
  }, []);

  useEffect(() => () => stopResize(), [stopResize]);

  useEffect(() => {
    const handleWindowResize = () => setDrawerWidth(clampDrawerWidth(widthRef.current));
    window.addEventListener("resize", handleWindowResize);
    return () => window.removeEventListener("resize", handleWindowResize);
  }, []);

  function handleResizeStart(e: React.MouseEvent<HTMLDivElement>) {
    if (e.button !== 0) return;
    e.preventDefault();
    stopResize();
    const startX = e.clientX;
    const startWidth = widthRef.current;
    document.body.style.userSelect = "none";
    document.body.style.cursor = "col-resize";

    const onMouseMove = (ev: MouseEvent) => {
      const next = clampDrawerWidth(startWidth + (startX - ev.clientX));
      widthRef.current = next;
      setDrawerWidth(next);
    };
    const finish = () => {
      try {
        window.localStorage.setItem(DRAWER_WIDTH_KEY, String(widthRef.current));
      } catch {
        /* ignore */
      }
      stopResize();
    };
    const cleanup = () => {
      window.removeEventListener("mousemove", onMouseMove);
      window.removeEventListener("mouseup", finish);
      window.removeEventListener("blur", finish);
      document.body.style.userSelect = "";
      document.body.style.cursor = "";
    };
    stopResizeRef.current = cleanup;
    window.addEventListener("mousemove", onMouseMove);
    window.addEventListener("mouseup", finish);
    window.addEventListener("blur", finish);
  }

  function resetDrawerWidth() {
    stopResize();
    widthRef.current = DRAWER_DEFAULT_WIDTH;
    setDrawerWidth(DRAWER_DEFAULT_WIDTH);
    try {
      window.localStorage.setItem(DRAWER_WIDTH_KEY, String(DRAWER_DEFAULT_WIDTH));
    } catch {
      /* ignore */
    }
  }

  // Remote SSH explorer state
  const [hosts, setHosts] = useState<SshHost[]>([]);
  const [hostId, setHostId] = useState("");
  const [remotePath, setRemotePath] = useState("~");
  const [remoteEntries, setRemoteEntries] = useState<RemoteEntry[]>([]);
  const [remoteLoading, setRemoteLoading] = useState(false);
  const [pullingPath, setPullingPath] = useState("");

  async function loadLocal() {
    if (!session?.id) {
      setFiles([]);
      setCwd("");
      return;
    }
    setLoading(true);
    try {
      const r = await api<{ files: LocalFile[]; cwd: string }>(`/api/files?session_id=${encodeURIComponent(session.id)}`);
      setFiles(r.files || []);
      setCwd(r.cwd || session.effective_work_dir || "");
    } catch {
      /* ignore */
    } finally {
      setLoading(false);
    }
  }

  async function loadHosts() {
    try {
      const r = await api<{ hosts: SshHost[] }>("/api/ssh/hosts");
      const list = r.hosts || [];
      setHosts(list);
      const preferred = session?.compute?.startsWith("ssh:") ? session.compute.slice(4) : "";
      const chosen = list.find((h) => h.id === preferred) || list.find((h) => h.id === hostId) || list[0];
      if (chosen) {
        setHostId(chosen.id);
        setRemotePath(chosen.work_dir || "~");
      }
    } catch {
      /* ignore */
    }
  }

  async function loadRemote(hid: string, path: string) {
    if (!hid) return;
    setRemoteLoading(true);
    try {
      const r = await api<{ path: string; entries: RemoteEntry[] }>(
        `/api/ssh/hosts/${encodeURIComponent(hid)}/files?path=${encodeURIComponent(path || "~")}`
      );
      setRemotePath(r.path || path);
      setRemoteEntries(r.entries || []);
    } catch (e: any) {
      notify("读取远端目录失败：" + (e?.message || String(e)), "bad");
    } finally {
      setRemoteLoading(false);
    }
  }

  useEffect(() => {
    void loadLocal();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session?.id, session?.effective_work_dir, refreshTick]);

  useEffect(() => {
    if (tab === "ssh") {
      void loadHosts();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, session?.compute]);

  useEffect(() => {
    if (tab === "ssh" && hostId) {
      void loadRemote(hostId, remotePath);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, hostId]);

  async function openInExplorer(relPath?: string, select = false) {
    if (!session) return;
    try {
      await post("/api/fs/open-explorer", {
        session_id: session.id,
        path: relPath || "",
        select,
      });
    } catch (e: any) {
      notify("打开资源管理器失败：" + (e?.message || String(e)), "bad");
    }
  }

  async function pullRemoteAndOpen(entry: RemoteEntry, openExplorer: boolean) {
    if (!session || !hostId) return;
    setPullingPath(entry.path);
    try {
      const r = await post<{ path: string; name: string }>(`/api/ssh/hosts/${encodeURIComponent(hostId)}/download`, {
        session_id: session.id,
        remote_path: entry.path,
      });
      notify(`已拉取到本地工作区：${r.path}`, "ok");
      await loadLocal();
      if (openExplorer) {
        await openInExplorer(r.path, true);
      }
    } catch (e: any) {
      notify("拉取失败：" + (e?.message || String(e)), "bad");
    } finally {
      setPullingPath("");
    }
  }

  function goRemoteParent() {
    const clean = (remotePath || "~").replace(/\/+$/, "");
    if (!clean || clean === "~" || clean === "/") return;
    const idx = clean.lastIndexOf("/");
    const parent = idx <= 0 ? "/" : clean.slice(0, idx);
    void loadRemote(hostId, parent);
  }

  const groupedLocal = useMemo(() => {
    const q = filter.trim().toLowerCase();
    const list = files
      .map((f) => ({ ...f, normPath: f.path.replace(/\\/g, "/") }))
      .filter((f) => (!q ? true : f.normPath.toLowerCase().includes(q)));
    const map = new Map<string, (LocalFile & { normPath: string })[]>();
    for (const f of list) {
      const slash = f.normPath.indexOf("/");
      const grp = slash === -1 ? "根目录" : f.normPath.slice(0, slash) + "/";
      const arr = map.get(grp) || [];
      arr.push(f);
      map.set(grp, arr);
    }
    return Array.from(map.entries()).sort((a, b) => {
      const rank = (k: string) => (k === "results/" ? 0 : k === "uploads/" ? 1 : k === "downloads/" ? 2 : k === "根目录" ? 3 : 4);
      return rank(a[0]) - rank(b[0]) || a[0].localeCompare(b[0]);
    });
  }, [files, filter]);

  const folderName = (cwd || session?.effective_work_dir || "默认工作区").replace(/[\\/]+$/, "").split(/[\\/]/).pop() || "工作区";

  return (
    <aside className="workspace-drawer" style={{ width: drawerWidth }} aria-label="工作区文件浏览器">
      <div
        className="drawer-resizer"
        role="separator"
        aria-orientation="vertical"
        aria-label="调整文件栏宽度"
        onMouseDown={handleResizeStart}
        onDoubleClick={resetDrawerWidth}
      />
      <div className="drawer-head">
        <div className="drawer-tabs">
          <button type="button" className={"chip-btn" + (tab === "local" ? " on" : "")} onClick={() => setTab("local")}>
            📁 工作区
          </button>
          <button type="button" className={"chip-btn" + (tab === "ssh" ? " on" : "")} onClick={() => setTab("ssh")}>
            🖥 SSH
          </button>
        </div>
        <div className="row" style={{ gap: 4 }}>
          <button
            type="button"
            className="icon-btn"
            title="刷新"
            onClick={() => (tab === "local" ? loadLocal() : loadRemote(hostId, remotePath))}
          >
            ↻
          </button>
          <button type="button" className="icon-btn" title="收起文件栏" onClick={onClose}>
            ×
          </button>
        </div>
      </div>

      {tab === "local" ? (
        <div className="drawer-body">
          <div className="drawer-bar">
            <span className="drawer-path" title={cwd}>{folderName}</span>
            <div className="row" style={{ gap: 4 }}>
              <button
                type="button"
                className="btn sm primary"
                disabled={!session}
                onClick={() => openInExplorer("", false)}
                title="在 Windows 资源管理器中打开此目录"
              >
                📂 资源管理器
              </button>
              <button type="button" className="btn sm" disabled={!session} onClick={onOpenWorkspace} title="切换工作区目录">
                换目录
              </button>
            </div>
          </div>

          <input
            className="drawer-filter"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            placeholder="筛选文件…"
          />

          <div className="drawer-list">
            {loading && files.length === 0 && <div className="empty">加载中…</div>}
            {!loading && groupedLocal.length === 0 && <div className="empty">暂无文件</div>}
            {groupedLocal.map(([grp, items]) => (
              <div key={grp} className="drawer-group">
                <div className="drawer-group-title">{grp} ({items.length})</div>
                {items.map((f) => {
                  const attached = attachments.includes(f.normPath) || attachments.includes(f.path);
                  return (
                    <div key={f.normPath} className={"drawer-item" + (attached ? " attached" : "")}>
                      <button
                        type="button"
                        className="drawer-file-btn"
                        title={`${f.normPath} (${fmtSize(f.size)})`}
                        onClick={() => setPreviewPath(f.normPath)}
                      >
                        <span>{fileIcon(f.name)}</span>
                        <span className="drawer-file-name">{f.name}</span>
                      </button>
                      <div className="drawer-item-acts">
                        <button
                          type="button"
                          className={"icon-btn" + (attached ? " on" : "")}
                          title={attached ? "移除附件" : "添加到对话附件"}
                          onClick={() => onToggleAttachment(f.normPath)}
                        >
                          📎
                        </button>
                        <button
                          type="button"
                          className="icon-btn"
                          title="在资源管理器中定位该文件"
                          onClick={() => openInExplorer(f.normPath, true)}
                        >
                          📂
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            ))}
          </div>
        </div>
      ) : (
        <div className="drawer-body">
          {hosts.length === 0 ? (
            <div className="empty">未配置 SSH 主机</div>
          ) : (
            <>
              <div className="row" style={{ gap: 6, marginBottom: 6 }}>
                <select
                  style={{ flex: 1, minWidth: 0 }}
                  value={hostId}
                  onChange={(e) => {
                    const nextId = e.target.value;
                    const h = hosts.find((x) => x.id === nextId);
                    setHostId(nextId);
                    setRemotePath(h?.work_dir || "~");
                  }}
                >
                  {hosts.map((h) => (
                    <option key={h.id} value={h.id}>{h.name} ({h.host})</option>
                  ))}
                </select>
                <button
                  type="button"
                  className="btn sm"
                  title="打开本地工作区资源管理器"
                  disabled={!session}
                  onClick={() => openInExplorer("", false)}
                >
                  📂 本地
                </button>
              </div>
              <div className="row" style={{ gap: 4, marginBottom: 6 }}>
                <button type="button" className="btn sm" onClick={goRemoteParent} title="上一级">↑</button>
                <input
                  style={{ flex: 1, minWidth: 0, fontSize: 11.5, padding: "4px 6px" }}
                  value={remotePath}
                  onChange={(e) => setRemotePath(e.target.value)}
                  onKeyDown={(e) => { if (e.key === "Enter") void loadRemote(hostId, remotePath); }}
                />
                <button type="button" className="btn sm" onClick={() => loadRemote(hostId, remotePath)}>跳转</button>
              </div>
              <div className="drawer-list">
                {remoteLoading && <div className="empty">读取远端目录…</div>}
                {!remoteLoading && remoteEntries.length === 0 && <div className="empty">空目录</div>}
                {!remoteLoading && remoteEntries.map((ent) => (
                  <div key={ent.path} className="drawer-item">
                    {ent.kind === "dir" ? (
                      <button
                        type="button"
                        className="drawer-file-btn"
                        title={ent.path}
                        onClick={() => void loadRemote(hostId, ent.path)}
                      >
                        <span>📁</span>
                        <span className="drawer-file-name">{ent.name}/</span>
                      </button>
                    ) : (
                      <>
                        <div className="drawer-file-btn" title={`${ent.path} (${fmtSize(ent.size)})`}>
                          <span>{fileIcon(ent.name)}</span>
                          <span className="drawer-file-name">{ent.name}</span>
                        </div>
                        <div className="drawer-item-acts">
                          <button
                            type="button"
                            className="icon-btn"
                            disabled={!!pullingPath || !session}
                            title="拉取到本地并在资源管理器定位"
                            onClick={() => void pullRemoteAndOpen(ent, true)}
                          >
                            {pullingPath === ent.path ? "…" : "📂↓"}
                          </button>
                        </div>
                      </>
                    )}
                  </div>
                ))}
              </div>
            </>
          )}
        </div>
      )}

      {previewPath && session && (
        <div className="enhancement-modal-backdrop" onClick={() => setPreviewPath("")}>
          <div className="card enhancement-modal" onClick={(e) => e.stopPropagation()}>
            <div className="row wrap" style={{ justifyContent: "space-between", marginBottom: 8 }}>
              <b className="mono small">{previewPath}</b>
              <div className="row">
                <button type="button" className="btn sm" onClick={() => openInExplorer(previewPath, true)}>
                  📂 在资源管理器中定位
                </button>
                <button type="button" className="btn sm" onClick={() => setPreviewPath("")}>关闭</button>
              </div>
            </div>
            <FilePreview
              sessionId={session.id}
              path={previewPath}
              notify={notify}
              onSendToChat={(p) => {
                setPreviewPath("");
                onSendToChat(p);
              }}
            />
          </div>
        </div>
      )}
    </aside>
  );
}
