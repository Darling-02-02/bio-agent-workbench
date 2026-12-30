import ProviderSettings from "./ProviderSettings";
import { useEffect, useState } from "react";
import { api, patch, post, put } from "../api";
import type { ModelInfo, PromptItem, ToastItem, User } from "../types";
import {
  DEFAULT_BRAND_NAME,
  readBrandLogo,
  readBrandName,
  saveBrandLogo,
  saveBrandName,
} from "../theme";

type SystemInfo = {
  os: string;
  platform: string;
  python: string;
  python_path: string;
  r_available: boolean;
  node_available: boolean;
  conda_available: boolean;
};

type VersionInfo = {
  version: string;
  channel: string;
  repo: string;
  latest_version?: string;
  has_update: boolean;
  release_url: string;
  checked: boolean;
};

type GhStatus = {
  oauth_configured: boolean;
  client_id: string;
  redirect_uri: string;
  client_secret_set: boolean;
  local_gh_available: boolean;
  local_gh_login: string;
};

type Props = {
  user: User | null;
  models: ModelInfo[];
  settings: Record<string, string>;
  prompts: PromptItem[];
  onRefreshMeta: () => Promise<void>;
  onRefreshUser: () => Promise<void>;
  notify: (text: string, type?: ToastItem["type"]) => void;
  onOpenBridge: () => void;
};

export default function SettingsView({ user, models, settings, prompts = [], onRefreshMeta, onRefreshUser, notify, onOpenBridge }: Props) {
  const [form, setForm] = useState({
    default_model: settings.default_model || "group/smart-split",
    default_compute: settings.default_compute || "local",
    pubmed_email: settings.pubmed_email || "",
  });
  const [system, setSystem] = useState<SystemInfo | null>(null);
  const isAdmin = !!user?.is_admin;
  const [activePromptId, setActivePromptId] = useState<number | null>(prompts[0]?.id ?? null);
  const [promptDraft, setPromptDraft] = useState({ label: "", body: "" });
  const [newPrompt, setNewPrompt] = useState({ scene: "chat", key: "", label: "", body: "" });
  const [authTab, setAuthTab] = useState<"none" | "login" | "register">("none");
  const [authForm, setAuthForm] = useState({ name: "", email: "", password: "" });
  const [authBusy, setAuthBusy] = useState(false);
  const isDemo = user?.email === "demo@local";
  const [editOpen, setEditOpen] = useState(false);
  const [editForm, setEditForm] = useState({ name: "", email: "", current_password: "", new_password: "" });
  const [editBusy, setEditBusy] = useState(false);
  const [brandLogo, setBrandLogo] = useState<string>(readBrandLogo);
  const [brandName, setBrandName] = useState<string>(readBrandName);
  const [versionInfo, setVersionInfo] = useState<VersionInfo | null>(null);
  const [checkingUpdate, setCheckingUpdate] = useState(false);
  const [ghStatus, setGhStatus] = useState<GhStatus | null>(null);
  const [ghPanelOpen, setGhPanelOpen] = useState(false);
  const [ghConfig, setGhConfig] = useState({ client_id: "", client_secret: "", redirect_uri: "" });
  const [ghPat, setGhPat] = useState("");
  const [ghBusy, setGhBusy] = useState("");

  async function loadGhStatus() {
    try {
      const r = await api<GhStatus>("/api/auth/github/status");
      setGhStatus(r);
      setGhConfig((prev) => ({
        client_id: prev.client_id || r.client_id || "",
        client_secret: prev.client_secret,
        redirect_uri: prev.redirect_uri || r.redirect_uri || "",
      }));
    } catch {
      setGhStatus(null);
    }
  }

  async function ghLocalLogin() {
    setGhBusy("local");
    try {
      const r = await post<{ ok: boolean; user: User }>("/api/auth/github/local-cli", {});
      await onRefreshUser();
      await onRefreshMeta();
      await loadGhStatus();
      notify(`GitHub 登录成功：@${r.user?.github_login || ghStatus?.local_gh_login || "gh"}`, "ok");
    } catch (e: any) {
      notify("GitHub 登录失败：" + (e?.message || String(e)), "bad");
    } finally {
      setGhBusy("");
    }
  }

  function ghStartOAuth() {
    if (ghStatus?.oauth_configured) {
      window.location.href = "/api/auth/github/start";
      return;
    }
    setGhPanelOpen(true);
  }

  async function saveGhConfig() {
    const clientId = ghConfig.client_id.trim();
    if (!clientId) {
      notify("请填写 GitHub OAuth Client ID", "warn");
      return;
    }
    setGhBusy("config");
    try {
      const payload: Record<string, string> = { client_id: clientId };
      if (ghConfig.client_secret.trim()) payload.client_secret = ghConfig.client_secret.trim();
      if (ghConfig.redirect_uri.trim()) payload.redirect_uri = ghConfig.redirect_uri.trim();
      await put("/api/auth/github/config", payload);
      await loadGhStatus();
      setGhConfig((prev) => ({ ...prev, client_secret: "" }));
      notify("GitHub OAuth 配置已保存", "ok");
    } catch (e: any) {
      notify("保存失败：" + (e?.message || String(e)), "bad");
    } finally {
      setGhBusy("");
    }
  }

  async function loginWithPat() {
    const token = ghPat.trim();
    if (!token) {
      notify("请粘贴 GitHub PAT", "warn");
      return;
    }
    setGhBusy("pat");
    try {
      const r = await post<{ ok: boolean; user: User }>("/api/auth/github/token", { token: token });
      setGhPat("");
      await onRefreshUser();
      await onRefreshMeta();
      await loadGhStatus();
      notify(`GitHub 登录成功：@${r.user?.github_login || "GitHub"}`, "ok");
    } catch (e: any) {
      notify("PAT 登录失败：" + (e?.message || String(e)), "bad");
    } finally {
      setGhBusy("");
    }
  }

  function notifyBrandChanged() {
    window.dispatchEvent(new Event("bio-brand-changed"));
  }

  function handleBrandLogoUpload(file: File | null) {
    if (!file) return;
    if (!/^image\/(png|jpeg|svg\+xml|webp)$/.test(file.type)) {
      notify("请选择 PNG / JPG / SVG / WebP 图片", "warn");
      return;
    }
    if (file.size > 2 * 1024 * 1024) {
      notify("Logo 超过 2MB，请压缩后再上传", "warn");
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      const dataUrl = typeof reader.result === "string" ? reader.result : "";
      if (!dataUrl) return;
      if (!saveBrandLogo(dataUrl)) {
        notify("Logo 未能保存，请换一张更小的图片", "warn");
        return;
      }
      setBrandLogo(dataUrl);
      notifyBrandChanged();
      notify("品牌 Logo 已更新", "ok");
    };
    reader.readAsDataURL(file);
  }

  function resetBrandLogo() {
    saveBrandLogo("");
    setBrandLogo("");
    notifyBrandChanged();
    notify("已恢复默认 Logo", "ok");
  }

  function updateBrandName(value: string) {
    setBrandName(value);
    if (value.trim()) saveBrandName(value);
  }

  function commitBrandName() {
    const clean = saveBrandName(brandName);
    setBrandName(clean);
    notifyBrandChanged();
  }

  function openProfileEdit() {
    if (!editOpen) {
      setEditForm({
        name: user?.name || "",
        email: user?.email || "",
        current_password: "",
        new_password: "",
      });
    }
    setEditOpen((v) => !v);
  }

  async function saveProfile() {
    const payload: Record<string, string> = {};
    const name = editForm.name.trim();
    const email = editForm.email.trim();
    if (name && name !== (user?.name || "")) payload.name = name;
    if (!isDemo && email && email !== (user?.email || "")) payload.email = email;
    if (!isDemo && (editForm.current_password || editForm.new_password)) {
      if (!editForm.current_password || !editForm.new_password) {
        notify("修改密码需同时填写当前密码和新密码", "warn");
        return;
      }
      if (editForm.new_password.length < 8) {
        notify("新密码至少 8 位字符", "warn");
        return;
      }
      payload.current_password = editForm.current_password;
      payload.new_password = editForm.new_password;
    }
    if (!Object.keys(payload).length) {
      notify("没有需要保存的修改", "info");
      setEditOpen(false);
      return;
    }
    setEditBusy(true);
    try {
      const r = await patch<{ user: User }>("/api/auth/me", payload);
      await onRefreshUser();
      setEditForm({
        name: r.user?.name || "",
        email: r.user?.email || "",
        current_password: "",
        new_password: "",
      });
      setEditOpen(false);
      notify("个人资料已更新", "ok");
    } catch (e: any) {
      notify("保存失败：" + (e?.message || String(e)), "bad");
    } finally {
      setEditBusy(false);
    }
  }

  async function checkUpdate() {
    setCheckingUpdate(true);
    try {
      const r = await api<VersionInfo>("/api/app/version?check=1");
      setVersionInfo(r);
      if (r.has_update) notify(`发现新版本${r.latest_version ? " v" + r.latest_version : ""}`, "info");
      else notify("当前已是最新版本", "ok");
    } catch (e: any) {
      notify("检查更新失败：" + (e?.message || String(e)), "bad");
    } finally {
      setCheckingUpdate(false);
    }
  }

  async function submitAuth(mode: "login" | "register") {
    if (!authForm.email.trim() || !authForm.password) {
      notify("请填写邮箱和密码", "warn");
      return;
    }
    setAuthBusy(true);
    try {
      if (mode === "register") {
        await post("/api/auth/register", {
          name: authForm.name.trim() || "科研用户",
          email: authForm.email.trim(),
          password: authForm.password,
        });
        notify("注册并登录成功", "ok");
      } else {
        await post("/api/auth/login", { email: authForm.email.trim(), password: authForm.password });
        notify("登录成功", "ok");
      }
      setAuthForm({ name: "", email: "", password: "" });
      setAuthTab("none");
      await onRefreshUser();
      await onRefreshMeta();
    } catch (e: any) {
      notify((mode === "register" ? "注册失败：" : "登录失败：") + (e?.message || String(e)), "bad");
    } finally {
      setAuthBusy(false);
    }
  }

  async function claimLocalAdmin() {
    setAuthBusy(true);
    try {
      await post("/api/auth/claim-local-admin", {});
      notify("已设为本机管理员，全局默认设置与系统提示词已解锁", "ok");
      await onRefreshUser();
      await onRefreshMeta();
    } catch (e: any) {
      notify("设置失败：" + (e?.message || String(e)), "bad");
    } finally {
      setAuthBusy(false);
    }
  }

  useEffect(() => {
    setForm({
      default_model: settings.default_model || "group/smart-split",
      default_compute: settings.default_compute || "local",
      pubmed_email: settings.pubmed_email || "",
    });
  }, [settings]);

  useEffect(() => {
    api<{ system: SystemInfo }>("/api/settings").then((r) => setSystem(r.system)).catch(() => {});
    api<VersionInfo>("/api/app/version").then((r) => setVersionInfo(r)).catch(() => {});
    void loadGhStatus();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const syncBrand = () => {
      setBrandLogo(readBrandLogo());
      setBrandName(readBrandName());
    };
    window.addEventListener("bio-brand-changed", syncBrand);
    return () => window.removeEventListener("bio-brand-changed", syncBrand);
  }, []);

  useEffect(() => {
    const p = prompts.find((x) => x.id === activePromptId) || prompts[0];
    if (p) {
      setActivePromptId(p.id);
      setPromptDraft({ label: p.label, body: p.body });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [prompts]);

  async function saveSettings() {
    try {
      await put("/api/settings", form);
      notify("设置已保存", "ok");
      await onRefreshMeta();
    } catch (e: any) {
      notify("保存失败：" + (e?.message || String(e)), "bad");
    }
  }

  async function savePrompt() {
    if (activePromptId == null) return;
    try {
      await put(`/api/admin/prompts/${activePromptId}`, promptDraft);
      notify("提示词已保存", "ok");
      await onRefreshMeta();
    } catch (e: any) {
      notify("保存失败：" + (e?.message || String(e)), "bad");
    }
  }

  async function addPrompt() {
    if (!newPrompt.label.trim() || !newPrompt.body.trim()) {
      notify("标签和正文不能为空", "warn");
      return;
    }
    try {
      const r = await post<{ prompt: PromptItem }>("/api/admin/prompts", newPrompt);
      notify("提示词已新增", "ok");
      setNewPrompt({ scene: "chat", key: "", label: "", body: "" });
      await onRefreshMeta();
      setActivePromptId(r.prompt.id);
    } catch (e: any) {
      notify("新增失败：" + (e?.message || String(e)), "bad");
    }
  }

  const activePrompt = prompts.find((p) => p.id === activePromptId) || null;

  return (
    <div className="page settings-page">
      <div className="page-head">
        <div>
          <h2>设置</h2>
        </div>
        <button className="btn" onClick={onOpenBridge}>打开双向 Agent 桥接 ↗</button>
      </div>

      <div className="two-col">
        <div className="card">
          <div className="section-heading">
            <h3>账号</h3>
            <span className={"chip " + (isAdmin ? "ok" : user?.email === "demo@local" ? "warn" : "")}>
              {isAdmin ? "本机管理员" : user?.email === "demo@local" ? "本地访客" : "个人账号"}
            </span>
          </div>
          <div className="kv"><span>昵称</span><b>{user?.name || "—"}</b></div>
          <div className="kv"><span>邮箱</span><b>{user?.email || "—"}</b></div>
          {(user?.github_login || user?.avatar_url) && (
            <div className="gh-identity">
              {user?.avatar_url && (
                <img
                  className="user-avatar lg"
                  src={user.avatar_url}
                  alt={user.github_login || "GitHub"}
                  referrerPolicy="no-referrer"
                />
              )}
              {user?.github_login && <span className="gh-login-chip">@{user.github_login}</span>}
              {user?.auth_provider && <span className="chip">{user.auth_provider}</span>}
            </div>
          )}
          <div className="gh-box">
            <div className="section-heading">
              <b>GitHub 登录</b>
              <div className="row">
                {ghStatus && (
                  <span className={"chip " + (ghStatus.oauth_configured ? "ok" : "warn")}>
                    {ghStatus.oauth_configured ? "OAuth 已配置" : "OAuth 未配置"}
                  </span>
                )}
                <button className="link-btn" onClick={() => setGhPanelOpen((v) => !v)}>
                  {ghPanelOpen ? "收起配置" : "配置 GitHub OAuth"}
                </button>
              </div>
            </div>
            <div className="row wrap">
              {ghStatus?.local_gh_available && (
                <button className="btn primary gh-btn" disabled={!!ghBusy} onClick={ghLocalLogin}>
                  {ghBusy === "local" ? "登录中…" : `GitHub 一键登录 (@${ghStatus.local_gh_login || "本机 gh"})`}
                </button>
              )}
              <button className="btn gh-btn" disabled={!!ghBusy} onClick={ghStartOAuth}>
                GitHub OAuth 登录
              </button>
            </div>
            {ghPanelOpen && (
              <div className="gh-panel">
                <div className="small muted" style={{ marginBottom: 6 }}>OAuth 应用凭据（在 GitHub → Settings → Developer settings 创建）</div>
                <label>Client ID
                  <input
                    className="mono"
                    value={ghConfig.client_id}
                    onChange={(e) => setGhConfig({ ...ghConfig, client_id: e.target.value })}
                    placeholder="Iv1.xxxxxxxxxxxx"
                  />
                </label>
                <label>Client Secret
                  <input
                    type="password"
                    autoComplete="new-password"
                    value={ghConfig.client_secret}
                    onChange={(e) => setGhConfig({ ...ghConfig, client_secret: e.target.value })}
                    placeholder={ghStatus?.client_secret_set ? "已保存，留空保持不变" : "GitHub OAuth Client Secret"}
                  />
                </label>
                <label>回调地址
                  <input
                    className="mono"
                    value={ghConfig.redirect_uri}
                    onChange={(e) => setGhConfig({ ...ghConfig, redirect_uri: e.target.value })}
                    placeholder={ghStatus?.redirect_uri || "http://127.0.0.1:8000/api/auth/github/callback"}
                  />
                </label>
                <div className="row">
                  <button className="btn primary sm" disabled={!!ghBusy} onClick={saveGhConfig}>
                    {ghBusy === "config" ? "保存中…" : "保存 OAuth 配置"}
                  </button>
                </div>
                <div className="divider" style={{ margin: "10px 0" }} />
                <div className="small muted" style={{ marginBottom: 6 }}>或粘贴 GitHub PAT 直接登录</div>
                <div className="row">
                  <input
                    className="grow mono"
                    type="password"
                    autoComplete="off"
                    value={ghPat}
                    onChange={(e) => setGhPat(e.target.value)}
                    placeholder="ghp_… / github_pat_…"
                  />
                  <button className="btn sm" disabled={!!ghBusy} onClick={loginWithPat}>
                    {ghBusy === "pat" ? "登录中…" : "用 PAT 登录"}
                  </button>
                </div>
              </div>
            )}
          </div>
          <div className="row wrap" style={{ marginTop: 10 }}>
            <button className="btn sm" onClick={onRefreshUser} disabled={authBusy}>刷新账号</button>
            <button className={"btn sm" + (editOpen ? " active" : "")} onClick={openProfileEdit}>编辑资料</button>
            <button className={"btn sm" + (authTab === "register" ? " active" : "")} onClick={() => setAuthTab(authTab === "register" ? "none" : "register")}>
              注册个人账号
            </button>
            <button className={"btn sm" + (authTab === "login" ? " active" : "")} onClick={() => setAuthTab(authTab === "login" ? "none" : "login")}>
              登录已有账号
            </button>
            {!isAdmin && user && user.email !== "demo@local" && (
              <button className="btn sm primary" onClick={claimLocalAdmin} disabled={authBusy}>
                设为本机管理员（解锁编辑）
              </button>
            )}
          </div>

          {editOpen && (
            <div className="banner" style={{ marginTop: 10 }}>
              <b>编辑个人资料</b>
              <div style={{ marginTop: 8 }}>
                <label>昵称
                  <input value={editForm.name} maxLength={40} onChange={(e) => setEditForm({ ...editForm, name: e.target.value })} placeholder="显示名称" />
                </label>
                <label>邮箱
                  <input type="email" value={editForm.email} disabled={isDemo} onChange={(e) => setEditForm({ ...editForm, email: e.target.value })} placeholder="you@example.com" />
                  {isDemo && <small className="muted">访客不可改邮箱</small>}
                </label>
                {!isDemo && (
                  <>
                    <div className="small muted" style={{ margin: "8px 0 4px" }}>修改密码（可选，新密码至少 8 位）</div>
                    <label>当前密码
                      <input type="password" value={editForm.current_password} onChange={(e) => setEditForm({ ...editForm, current_password: e.target.value })} placeholder="不修改密码可留空" />
                    </label>
                    <label>新密码
                      <input type="password" value={editForm.new_password} onChange={(e) => setEditForm({ ...editForm, new_password: e.target.value })} placeholder="至少 8 位字符" />
                    </label>
                  </>
                )}
                <div className="row">
                  <button className="btn primary sm" disabled={editBusy} onClick={saveProfile}>{editBusy ? "保存中…" : "保存资料"}</button>
                  <button className="btn sm" onClick={() => setEditOpen(false)}>取消</button>
                </div>
              </div>
            </div>
          )}

          {authTab !== "none" && (
            <div className="banner" style={{ marginTop: 10 }}>
              <b>{authTab === "register" ? "注册个人账号" : "登录已有账号"}</b>
              <div style={{ marginTop: 8 }}>
                {authTab === "register" && (
                  <label>昵称
                    <input value={authForm.name} onChange={(e) => setAuthForm({ ...authForm, name: e.target.value })} placeholder="如：你的名字" />
                  </label>
                )}
                <label>邮箱
                  <input type="email" value={authForm.email} onChange={(e) => setAuthForm({ ...authForm, email: e.target.value })} placeholder="you@example.com" />
                </label>
                <label>密码（至少 8 位）
                  <input type="password" value={authForm.password} onChange={(e) => setAuthForm({ ...authForm, password: e.target.value })} placeholder="至少 8 位字符" />
                </label>
                <div className="row">
                  <button className="btn primary sm" disabled={authBusy} onClick={() => submitAuth(authTab)}>
                    {authBusy ? "提交中…" : authTab === "register" ? "注册并登录" : "立即登录"}
                  </button>
                  <button className="btn sm" onClick={() => setAuthTab("none")}>取消</button>
                </div>
              </div>
            </div>
          )}

          <h3 style={{ marginTop: 18 }}>模型与 PubMed</h3>
          {!isAdmin && <div className="small muted">只读 · 设为管理员后可编辑</div>}
          <label>默认模型
            <select disabled={!isAdmin} value={form.default_model} onChange={(e) => setForm({ ...form, default_model: e.target.value })}>
              {models.filter(m => !m.id.startsWith("api:")).map((m) => <option key={m.id} value={m.id}>{m.label || m.id}</option>)}
            </select>
          </label>
          <label>默认算力
            <select disabled={!isAdmin} value={form.default_compute} onChange={(e) => setForm({ ...form, default_compute: e.target.value })}>
              <option value="local">local · 本机 Python/R</option>
              <option value="venv">venv · 本机 venv</option>
            </select>
          </label>
          <label>PubMed 联系邮箱（NCBI E-utilities）
            <input disabled={!isAdmin} value={form.pubmed_email} onChange={(e) => setForm({ ...form, pubmed_email: e.target.value })} placeholder="you@example.com" />
          </label>
          {isAdmin && <button className="btn primary" onClick={saveSettings}>保存设置</button>}
        </div>

        <div className="card">
          <div className="section-heading">
            <h3>系统信息</h3>
            <span className="chip">{versionInfo ? `v${versionInfo.version}` : "版本 —"}</span>
          </div>
          <div className="kv"><span>当前版本</span><b>{versionInfo ? `v${versionInfo.version}` : "—"}</b></div>
          {versionInfo?.channel && <div className="kv"><span>更新通道</span><b>{versionInfo.channel}</b></div>}
          <div className="row wrap" style={{ marginBottom: 10 }}>
            <button className="btn sm" onClick={checkUpdate} disabled={checkingUpdate}>{checkingUpdate ? "检查中…" : "检查更新"}</button>
            {versionInfo?.checked && !versionInfo.has_update && <span className="chip ok">已是最新</span>}
            {versionInfo?.has_update && (
              <a className="chip warn" href={versionInfo.release_url} target="_blank" rel="noreferrer">
                新版本{versionInfo.latest_version ? ` v${versionInfo.latest_version}` : ""} · 查看 Release ↗
              </a>
            )}
          </div>
          {!system && <div className="muted small">加载中…</div>}
          {system && (
            <>
              <div className="kv"><span>OS</span><b>{system.os}</b></div>
              <div className="kv"><span>Platform</span><b>{system.platform}</b></div>
              <div className="kv"><span>Python</span><b>{system.python}</b></div>
              <div className="kv"><span>Python 路径</span><b className="mono small">{system.python_path}</b></div>
              <div className="kv"><span>R</span><b>{system.r_available ? "可用" : "未检测到"}</b></div>
              <div className="kv"><span>Node</span><b>{system.node_available ? "可用" : "未检测到"}</b></div>
              <div className="kv"><span>conda</span><b>{system.conda_available ? "可用" : "未检测到"}</b></div>
            </>
          )}
        </div>
      </div>

      <div className="card">
        <div className="section-heading">
          <h3>品牌外观（Logo / 名称）</h3>
        </div>
        <div className="row wrap" style={{ alignItems: "center" }}>
          {brandLogo ? <img className="brand-logo-img" src={brandLogo} alt="品牌 Logo" /> : <span className="brand-preview-logo">◈</span>}
          <label className="btn sm" style={{ cursor: "pointer", marginBottom: 0 }}>
            上传 Logo
            <input
              type="file"
              accept="image/png,image/jpeg,image/svg+xml,image/webp"
              style={{ display: "none" }}
              onChange={(e) => {
                handleBrandLogoUpload(e.target.files?.[0] || null);
                e.target.value = "";
              }}
            />
          </label>
          {brandLogo && <button className="btn sm" onClick={resetBrandLogo}>重置 Logo</button>}
          <label className="small" style={{ marginBottom: 0, minWidth: 220, flex: 1 }}>
            品牌名称
            <input
              value={brandName}
              maxLength={40}
              placeholder={DEFAULT_BRAND_NAME}
              onChange={(e) => updateBrandName(e.target.value)}
              onBlur={commitBrandName}
              onKeyDown={(e) => {
                if (e.key === "Enter") (e.target as HTMLInputElement).blur();
              }}
            />
          </label>
        </div>
      </div>

      <ProviderSettings />
      <div className="card">
        <div className="row wrap">
          <h3 style={{ margin: 0 }}>系统提示词</h3>
        </div>
        {!isAdmin && <div className="banner">仅管理员可编辑系统提示词。</div>}
        <div className="prompt-layout" hidden={!isAdmin}>
          <div className="prompt-list">
            {prompts.map((p) => (
              <button key={p.id} className={"prompt-item" + (p.id === activePromptId ? " active" : "")} onClick={() => { setActivePromptId(p.id); setPromptDraft({ label: p.label, body: p.body }); }}>
                <span className="chip">{p.scene}</span>
                <span>{p.label}</span>
              </button>
            ))}
          </div>
          <div className="prompt-editor">
            {activePrompt && (
              <>
                <div className="muted small">key: {activePrompt.key} · scene: {activePrompt.scene}</div>
                <label>标签<input value={promptDraft.label} onChange={(e) => setPromptDraft({ ...promptDraft, label: e.target.value })} /></label>
                <label>正文<textarea rows={9} value={promptDraft.body} onChange={(e) => setPromptDraft({ ...promptDraft, body: e.target.value })} /></label>
                <button className="btn primary" onClick={savePrompt}>保存当前提示词</button>
              </>
            )}
          </div>
        </div>

        {isAdmin && <>
        <div className="divider" />
        <h3>新增提示词片段</h3>
        <div className="form-grid">
          <label>场景
            <select value={newPrompt.scene} onChange={(e) => setNewPrompt({ ...newPrompt, scene: e.target.value })}>
              <option value="chat">chat</option>
              <option value="auto">auto</option>
            </select>
          </label>
          <label>key（可空）<input value={newPrompt.key} onChange={(e) => setNewPrompt({ ...newPrompt, key: e.target.value })} placeholder="custom" /></label>
          <label>标签<input value={newPrompt.label} onChange={(e) => setNewPrompt({ ...newPrompt, label: e.target.value })} /></label>
        </div>
        <label>正文<textarea rows={4} value={newPrompt.body} onChange={(e) => setNewPrompt({ ...newPrompt, body: e.target.value })} /></label>
        <button className="btn" onClick={addPrompt}>新增片段</button>
        </>}
      </div>
    </div>
  );
}
