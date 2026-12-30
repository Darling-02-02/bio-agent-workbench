import { useEffect, useState } from "react";
import { ApiError, api, post } from "../api";
import type { Session, ToastItem } from "../types";
import ExecutionGate from "./ExecutionGate";

type BrowseResponse = {
  ok: boolean;
  path: string;
  parent: string;
  dirs: { name: string; path: string }[];
  roots: { label: string; path: string }[];
  notice?: string;
};

export default function WorkspaceModal({
  open,
  session,
  onClose,
  onUpdated,
  notify,
}: {
  open: boolean;
  session: Session | null;
  onClose: () => void;
  onUpdated: (session: Session) => void;
  notify: (text: string, type?: ToastItem["type"]) => void;
}) {
  const [pathInput, setPathInput] = useState("");
  const [createIfMissing, setCreateIfMissing] = useState(true);
  const [setDefault, setSetDefault] = useState(false);
  const [saving, setSaving] = useState(false);
  const [browse, setBrowse] = useState<BrowseResponse | null>(null);
  const [browsing, setBrowsing] = useState(false);
  const [browseError, setBrowseError] = useState("");
  const [gateBlocked, setGateBlocked] = useState(false);
  const [newFolderName, setNewFolderName] = useState("");
  const [creatingFolder, setCreatingFolder] = useState(false);

  async function loadDir(target = "", allowFallback = true) {
    setBrowsing(true);
    setGateBlocked(false);
    setBrowseError("");
    const cleaned = target.trim().replace(/^["']|["']$/g, "");
    try {
      const url = cleaned ? `/api/fs/browse?path=${encodeURIComponent(cleaned)}` : "/api/fs/browse";
      const r = await api<BrowseResponse>(url);
      setBrowse(r);
      setPathInput(r.path);
      if (r.notice) setBrowseError(r.notice);
    } catch (e: any) {
      if (e instanceof ApiError && e.status === 403) {
        setGateBlocked(true);
      } else if (allowFallback && cleaned) {
        await loadDir("", false);
        setBrowseError("无法打开指定目录，已切回默认目录浏览");
      } else {
        const msg = e?.message || String(e);
        setBrowseError("读取目录失败：" + msg);
        notify("读取目录失败：" + msg, "warn");
      }
    } finally {
      setBrowsing(false);
    }
  }

  useEffect(() => {
    if (!open) return;
    const initial = session?.work_dir || session?.effective_work_dir || "";
    setPathInput(initial);
    setNewFolderName("");
    setBrowseError("");
    void loadDir(session?.work_dir || session?.effective_work_dir || "");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, session?.id]);

  if (!open) return null;

  async function applyWorkspace(nextPath: string) {
    if (!session) {
      notify("请先选择一个会话", "warn");
      return;
    }
    const cleaned = nextPath.trim().replace(/^["']|["']$/g, "");
    setSaving(true);
    setGateBlocked(false);
    try {
      const r = await post<{ ok: boolean; session: Session }>(`/api/sessions/${session.id}/workspace`, {
        work_dir: cleaned,
        create_if_missing: createIfMissing,
        set_default: setDefault,
      });
      onUpdated(r.session);
      notify(cleaned ? "工作区已切换：" + r.session.effective_work_dir : "已恢复默认会话工作区", "ok");
      onClose();
    } catch (e: any) {
      if (e instanceof ApiError && e.status === 403) {
        setGateBlocked(true);
        notify("自定义工作区需要启用本机执行", "warn");
      } else {
        notify("切换工作区失败：" + (e?.message || String(e)), "bad");
      }
    } finally {
      setSaving(false);
    }
  }

  async function createSubfolder() {
    if (!browse?.path || !newFolderName.trim()) return;
    setCreatingFolder(true);
    try {
      const r = await post<{ ok: boolean; path: string }>("/api/fs/mkdir", {
        parent: browse.path,
        name: newFolderName.trim(),
      });
      setNewFolderName("");
      notify("已新建文件夹：" + r.path, "ok");
      await loadDir(r.path, false);
    } catch (e: any) {
      notify("新建文件夹失败：" + (e?.message || String(e)), "bad");
    } finally {
      setCreatingFolder(false);
    }
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true" aria-label="指定工作区">
        <div className="section-heading">
          <h3>指定工作区目录</h3>
          <button type="button" className="btn sm" onClick={onClose}>关闭</button>
        </div>

        <div className="banner" style={{ marginBottom: 12 }}>
          当前生效：{session?.work_dir ? <span className="chip ok">自定义</span> : <span className="chip">默认</span>}{" "}
          <code>{session?.effective_work_dir || "—"}</code>
        </div>

        {gateBlocked && <ExecutionGate />}

        <div style={{ marginBottom: 12 }}>
          <div className="small muted" style={{ marginBottom: 4 }}>
            目标工作区路径（绝对路径，例如 <code>F:\bio_projects\rnaseq</code>，按回车或点「跳转浏览」）
          </div>
          <div className="row">
            <input
              className="grow mono"
              value={pathInput}
              onChange={(e) => setPathInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  void loadDir(pathInput);
                }
              }}
              placeholder="输入或粘贴本机文件夹路径，或在下方点选"
            />
            <button type="button" className="btn" onClick={() => void loadDir(pathInput)} disabled={browsing}>
              {browsing ? "打开中…" : "跳转浏览"}
            </button>
          </div>
        </div>

        {browseError && <div className="banner" style={{ marginBottom: 10 }}>{browseError}</div>}

        {browse && (
          <>
            <div className="fs-roots">
              {browse.roots.map((r) => (
                <button type="button" key={r.path} className="chip-btn" onClick={() => void loadDir(r.path, false)} title={r.path}>
                  {r.label}
                </button>
              ))}
            </div>

            <div className="row" style={{ justifyContent: "space-between", marginBottom: 6 }}>
              <span className="small muted mono" style={{ overflowWrap: "anywhere" }}>
                浏览：{browse.path}
              </span>
              {browse.parent && (
                <button type="button" className="btn sm" onClick={() => void loadDir(browse.parent, false)} disabled={browsing}>
                  ↑ 上一级
                </button>
              )}
            </div>

            <div className="fs-dir-list">
              {browse.dirs.map((d) => (
                <button type="button" key={d.path} className="fs-dir-item" onClick={() => void loadDir(d.path, false)} title={d.path}>
                  📁 {d.name}
                </button>
              ))}
              {browse.dirs.length === 0 && <div className="small muted" style={{ padding: 8 }}>当前目录下没有子文件夹</div>}
            </div>

            <div className="row" style={{ marginBottom: 12 }}>
              <input
                className="grow"
                value={newFolderName}
                onChange={(e) => setNewFolderName(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    void createSubfolder();
                  }
                }}
                placeholder="在当前浏览目录下新建子文件夹（可选）"
              />
              <button type="button" className="btn sm" onClick={() => void createSubfolder()} disabled={!newFolderName.trim() || creatingFolder}>
                {creatingFolder ? "创建中…" : "＋ 新建文件夹"}
              </button>
            </div>
          </>
        )}

        <div className="row wrap" style={{ marginBottom: 14 }}>
          <label className="check-label small">
            <input type="checkbox" checked={createIfMissing} onChange={(e) => setCreateIfMissing(e.target.checked)} />
            目录不存在时自动创建
          </label>
          <label className="check-label small">
            <input type="checkbox" checked={setDefault} onChange={(e) => setSetDefault(e.target.checked)} />
            同时设为新建会话的默认工作区
          </label>
        </div>

        <div className="row" style={{ justifyContent: "space-between" }}>
          <button type="button" className="btn" onClick={() => void applyWorkspace("")} disabled={saving || !session?.work_dir}>
            恢复默认工作区
          </button>
          <div className="row">
            <button type="button" className="btn" onClick={onClose}>取消</button>
            <button type="button" className="btn primary" onClick={() => void applyWorkspace(pathInput)} disabled={saving || !pathInput.trim()}>
              {saving ? "应用中…" : "使用此目录作为工作区"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
