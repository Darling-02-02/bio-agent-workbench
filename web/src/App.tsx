import { useCallback, useEffect, useMemo, useState } from "react";
import { api, patch, post } from "./api";
import type { ComputeInfo, ModelInfo, PromptItem, Session, ToastItem, User, SkillsBundle } from "./types";
import { DEFAULT_PLUGIN_ID, PLUGINS, type PluginCtx } from "./plugins";
import {
  DAY_NIGHT_MODES,
  DEFAULT_BRAND_NAME,
  DEFAULT_CUSTOM_BG,
  THEMES,
  WALLPAPER_PRESETS,
  applyBrandToDocument,
  applyCustomVisuals,
  applyTheme,
  readBrandLogo,
  readBrandName,
  readCustomAlpha,
  readCustomBg,
  readCustomBlur,
  readDayNightMode,
  readPairThemes,
  readTheme,
  resolveEffectiveTheme,
  saveBrandLogo,
  saveBrandName,
  saveCustomAlpha,
  saveCustomBg,
  saveCustomBlur,
  saveDayNightMode,
  savePairThemes,
  type DayNightMode,
  type ThemeId,
} from "./theme";
import WorkspaceModal from "./components/WorkspaceModal";
import { groupWorkspaces, workspaceKey } from "./workspaces";
import { AccountAvatar, PetAvatar, PET_PORTRAIT } from "./components/Avatars";
import BioPetOverlay, {
  clampBioPetSize,
  readBioPetEnabled,
  readBioPetSize,
  saveBioPetEnabled,
  saveBioPetSize,
} from "./components/BioPetOverlay";

export type ViewId = string;

export default function App() {
  const [collapsed, setCollapsed] = useState(false);
  const [mcpCount, setMcpCount] = useState<number | null>(null);
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [view, setView] = useState<ViewId>(DEFAULT_PLUGIN_ID);
  const [models, setModels] = useState<ModelInfo[]>([]);
  const [computes, setComputes] = useState<ComputeInfo[]>([]);
  const [sessions, setSessions] = useState<Session[]>([]);
  const [currentSessionId, setCurrentSessionId] = useState("");
  const [skillsData, setSkillsData] = useState<SkillsBundle>({ total: 0, categories: [], skills: [] });
  const [settings, setSettings] = useState<Record<string, string>>({});
  const [prompts, setPrompts] = useState<PromptItem[]>([]);
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const [pendingCode, setPendingCode] = useState<{code: string; language: string} | null>(null);
  const [pendingPrompt, setPendingPrompt] = useState("");
  const [pendingAttachments, setPendingAttachments] = useState<string[]>([]);
  const [statusText, setStatusText] = useState("连接中…");
  const [theme, setTheme] = useState<ThemeId>(readTheme);
  const [dnMode, setDnMode] = useState<DayNightMode>(readDayNightMode);
  const [pairThemes, setPairThemes] = useState<{ dayTheme: ThemeId; nightTheme: ThemeId }>(readPairThemes);
  const [dnTick, setDnTick] = useState(0);
  const [themePopOpen, setThemePopOpen] = useState(false);
  const [wsMode, setWsMode] = useState<"new" | "switch" | "edit" | null>(null);
  const [customAlpha, setCustomAlpha] = useState<number>(readCustomAlpha);
  const [customBlur, setCustomBlur] = useState<number>(readCustomBlur);
  const [isCustomDefaultBg, setIsCustomDefaultBg] = useState<boolean>(() => readCustomBg() === DEFAULT_CUSTOM_BG);
  const [brandLogo, setBrandLogo] = useState<string>(readBrandLogo);
  // Account avatars come from /api/auth/me, never from another user's browser storage.
  const accountLogo = user?.avatar_url || brandLogo || PET_PORTRAIT;
  const [brandName, setBrandName] = useState<string>(readBrandName);
  const [petEnabled, setPetEnabled] = useState<boolean>(readBioPetEnabled);
  const [petSize, setPetSize] = useState<number>(readBioPetSize);
  const [authRequired, setAuthRequired] = useState(false);
  const [authMode, setAuthMode] = useState<"login" | "register">("login");
  const [authEmail, setAuthEmail] = useState("");
  const [authPassword, setAuthPassword] = useState("");
  const [authName, setAuthName] = useState("");
  const [authBusy, setAuthBusy] = useState(false);
  const [userMenuOpen, setUserMenuOpen] = useState(false);
  useEffect(() => {
    if (!userMenuOpen) return;
    const close = () => setUserMenuOpen(false);
    window.addEventListener("click", close);
    return () => window.removeEventListener("click", close);
  }, [userMenuOpen]);
  async function logoutAndSwitchAccount() {
    setUserMenuOpen(false);
    try {
      await post("/api/auth/logout", {});
    } catch {
      /* ignore */
    }
    setUser(null);
    setWsMode(null);
    setSessions([]);
    setCurrentSessionId("");
    setAuthMode("login");
    setAuthPassword("");
    setAuthRequired(true);
    setStatusText("请登录");
    notify("已退出当前账号，请选择新账号登录", "info");
  }

  useEffect(() => {
    const syncBrand = () => {
      setBrandName(readBrandName());
      setBrandLogo(readBrandLogo());
    };
    syncBrand();
    window.addEventListener("bio-brand-changed", syncBrand);
    return () => window.removeEventListener("bio-brand-changed", syncBrand);
  }, []);

  useEffect(() => {
    applyBrandToDocument(brandName, accountLogo);
  }, [brandName, accountLogo]);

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
      window.dispatchEvent(new Event("bio-brand-changed"));
      notify("品牌 Logo 已更新", "ok");
    };
    reader.readAsDataURL(file);
  }

  function resetBrandLogo() {
    saveBrandLogo("");
    window.dispatchEvent(new Event("bio-brand-changed"));
    notify("已恢复默认 Logo", "ok");
  }

  function updateBrandName(value: string) {
    setBrandName(value);
    if (value.trim()) saveBrandName(value);
  }

  function commitBrandName() {
    const clean = saveBrandName(brandName);
    setBrandName(clean);
    window.dispatchEvent(new Event("bio-brand-changed"));
  }

  function updatePetEnabled(next: boolean) {
    setPetEnabled(next);
    saveBioPetEnabled(next);
  }

  function updatePetSize(next: number) {
    const clean = clampBioPetSize(next);
    setPetSize(clean);
    saveBioPetSize(clean);
  }

  const resolvedTheme = useMemo(
    () => resolveEffectiveTheme(theme, dnMode, pairThemes),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [theme, dnMode, pairThemes, dnTick]
  );

  useEffect(() => {
    applyTheme(resolvedTheme.theme, resolvedTheme.appearance);
    try {
      localStorage.setItem("ycfs-theme", theme);
    } catch {
      /* ignore */
    }
  }, [theme, resolvedTheme.theme, resolvedTheme.appearance]);

  useEffect(() => {
    saveDayNightMode(dnMode);
    if (dnMode === "auto_time") {
      const timer = window.setInterval(() => setDnTick((n) => n + 1), 60_000);
      return () => window.clearInterval(timer);
    }
    if (dnMode === "auto_system" && window.matchMedia) {
      const mq = window.matchMedia("(prefers-color-scheme: dark)");
      const handler = () => setDnTick((n) => n + 1);
      mq.addEventListener?.("change", handler);
      return () => mq.removeEventListener?.("change", handler);
    }
  }, [dnMode]);

  function cycleDayNight() {
    const order: DayNightMode[] = ["auto_time", "day", "night", "auto_system"];
    const next = order[(order.indexOf(dnMode) + 1) % order.length];
    setDnMode(next);
    const meta = DAY_NIGHT_MODES.find((m) => m.id === next);
    if (meta) notify(`昼夜模式：${meta.label}`);
  }

  function handleCustomImageUpload(file: File | null) {
    if (!file) return;
    if (!file.type.startsWith("image/")) {
      notify("请选择图片文件（PNG / JPG / WebP）", "warn");
      return;
    }
    if (file.size > 4.5 * 1024 * 1024) {
      notify("图片超过 4.5MB，请压缩后再上传", "warn");
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      const dataUrl = typeof reader.result === "string" ? reader.result : "";
      if (!dataUrl) return;
      const saved = saveCustomBg(dataUrl);
      if (!saved) {
        applyCustomVisuals(dataUrl, customAlpha);
        notify("图片较大未能持久化，仅在本次会话生效", "warn");
      } else {
        setIsCustomDefaultBg(false);
        setTheme("custom");
        notify("自定义壁纸已更新", "ok");
      }
    };
    reader.readAsDataURL(file);
  }

  function resetWallpaper() {
    saveCustomBg(DEFAULT_CUSTOM_BG);
    setIsCustomDefaultBg(true);
    setTheme("custom");
    notify("已恢复默认自定义主题壁纸", "ok");
  }

  const notify = useCallback((text: string, type: ToastItem["type"] = "info") => {
    const id = Date.now() + Math.random();
    setToasts((prev) => [...prev, { id, text, type }]);
    window.setTimeout(() => setToasts((prev) => prev.filter((t) => t.id !== id)), 3200);
  }, []);

  useEffect(() => {
    const url = new URL(window.location.href);
    if (url.searchParams.get("github_login") === "ok") {
      notify("GitHub 登录成功", "ok");
      url.searchParams.delete("github_login");
      window.history.replaceState({}, "", url.pathname + url.search + url.hash);
    }
  }, [notify]);

  const refreshSessions = useCallback(async () => {
    const r = await api<{ sessions: Session[] }>("/api/sessions");
    setSessions(r.sessions);
    setCurrentSessionId((cur) => (cur && r.sessions.some((s) => s.id === cur) ? cur : r.sessions[0]?.id || ""));
    return r.sessions;
  }, []);

  const refreshSkills = useCallback(async () => {
    const r = await api<SkillsBundle>("/api/skills");
    setSkillsData({ total: r.total, categories: r.categories, skills: r.skills });
  }, []);

  const refreshMeta = useCallback(async () => {
    const [m, st] = await Promise.all([
      api<{ models: ModelInfo[]; computes: ComputeInfo[]; default: string }>("/api/models"),
      api<{ settings: Record<string, string>; prompts: PromptItem[] }>("/api/settings"),
    ]);
    api<{ tools: unknown[] }>("/api/mcp/tools").then(r => setMcpCount(r.tools.length)).catch(() => setMcpCount(null));
    setModels(m.models);
    setComputes(m.computes);
    setSettings(st.settings);
    setPrompts(st.prompts ?? []);
  }, []);

  const refreshUser = useCallback(async () => {
    const r = await api<{ user: User }>("/api/auth/me");
    setUser(r.user);
    if (r.user.id !== user?.id) {
      // A settings-page login can change the authenticated account in place.
      setSessions([]);
      setCurrentSessionId("");
      setSettings({});
      setPrompts([]);
      setSkillsData({ total: 0, categories: [], skills: [] });
      setPendingPrompt("");
      setPendingAttachments([]);
      setPendingCode(null);
      setWsMode(null);
      await Promise.all([refreshSessions(), refreshMeta(), refreshSkills()]);
    }
  }, [user?.id, refreshSessions, refreshMeta, refreshSkills]);

  const bootstrapAuthed = useCallback(async () => {
    const me = await api<{ user: User }>("/api/auth/me");
    setUser(me.user);
    setAuthRequired(false);
    await refreshMeta();
    await refreshSkills();
    await refreshSessions();
    setStatusText("已连接");
  }, [refreshMeta, refreshSessions, refreshSkills]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        try {
          await api("/api/auth/me");
        } catch (e: any) {
          if (e?.status === 401) {
            if (!cancelled) {
              setAuthRequired(true);
              setStatusText("请登录");
            }
            return;
          }
          throw e;
        }
        if (cancelled) return;
        await bootstrapAuthed();
      } catch (e: any) {
        if (!cancelled) {
          setStatusText("连接失败");
          notify("初始化失败：" + (e?.message || String(e)), "bad");
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [bootstrapAuthed, notify]);

  async function submitAuthGate(e: React.FormEvent) {
    e.preventDefault();
    setAuthBusy(true);
    try {
      const payload = authMode === "register"
        ? { email: authEmail.trim(), password: authPassword, name: authName.trim() }
        : { email: authEmail.trim(), password: authPassword };
      await post(authMode === "register" ? "/api/auth/register" : "/api/auth/login", payload);
      await bootstrapAuthed();
      setAuthPassword("");
      notify(authMode === "register" ? "注册并登录成功" : "登录成功", "ok");
    } catch (err: any) {
      notify(err?.message || "认证失败，请检查输入", "bad");
    } finally {
      setAuthBusy(false);
    }
  }

  const currentSession = sessions.find((s) => s.id === currentSessionId) || null;

  function openCreatedSession(created: Session) {
    setSessions(prev => [created, ...prev.filter(s => s.id !== created.id)]);
    setCurrentSessionId(created.id);
    setView("chat");
  }

  async function createSession(source?: Session) {
    if (!source) {
      setWsMode("new");
      return;
    }
    try {
      const r = await post<{ session: Session }>("/api/sessions", { workspace_session_id: source.id });
      openCreatedSession(r.session);
    } catch (e: any) {
      notify("新建会话失败：" + (e?.message || String(e)), "bad");
    }
  }

  async function deleteSession(id: string) {
    try {
      await api(`/api/sessions/${id}`, { method: "DELETE" });
      const rest = sessions.filter((s) => s.id !== id);
      setSessions(rest);
      if (currentSession?.id === id) {
        const sibling = rest.find(s => workspaceKey(s) === workspaceKey(currentSession));
        setCurrentSessionId(sibling?.id || rest[0]?.id || "");
      }
      notify("已删除会话");
    } catch (e: any) {
      notify("删除失败：" + (e?.message || String(e)), "bad");
    }
  }

  async function updateSession(id: string, body: Partial<Session>) {
    try {
      const r = await patch<{ session: Session }>(`/api/sessions/${id}`, body);
      setSessions((prev) => prev.map((s) => (s.id === id ? r.session : s)));
      return r.session;
    } catch (e: any) {
      notify("更新会话失败：" + (e?.message || String(e)), "bad");
      return null;
    }
  }

  async function toggleSkill(skillId: string) {
    if (!currentSession) {
      notify("请先新建/选择一个会话", "warn");
      return;
    }
    const has = currentSession.selected_skills.includes(skillId);
    const next = has ? currentSession.selected_skills.filter((x) => x !== skillId) : [...currentSession.selected_skills, skillId];
    await updateSession(currentSession.id, { selected_skills: next });
    notify(has ? "已取消技能挂载" : "已挂载到当前会话");
  }

  function sendToChat(prompt: string, extraAttachments?: string[]) {
    void refreshSessions();
    if (!currentSession) setWsMode("new");
    setPendingPrompt(prompt);
    setPendingAttachments(extraAttachments && extraAttachments.length ? extraAttachments : []);
    setView("chat");
  }

  const ctx: PluginCtx = useMemo(
    () => ({
      user,
      session: currentSession,
      sessions,
      models,
      computes,
      skills: skillsData.skills,
      skillsData,
      settings,
      prompts,
      notify,
      selectSession: setCurrentSessionId,
      newSession: createSession,
      deleteSession,
      updateSession,
      toggleSkill,
      refreshSessions,
      refreshUser,
      refreshSkills,
      refreshMeta,
      sendToChat,
      openWorkspacePicker: () => setWsMode(currentSession ? "edit" : "new"),
      sendToCoder: (code, language) => { setPendingCode({code, language}); setView("coder"); },
      navigate: setView,
      pendingCode,
      consumePendingCode: () => setPendingCode(null),
      pendingPrompt,
      pendingAttachments,
      consumePendingPrompt: () => {
        setPendingPrompt("");
        setPendingAttachments([]);
      },
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [user, currentSession, sessions, models, computes, skillsData, settings, prompts, notify, refreshSessions, refreshUser, refreshSkills, refreshMeta, pendingPrompt, pendingAttachments, pendingCode]
  );

  const workspaces = useMemo(() => groupWorkspaces(sessions), [sessions]);
  const wsLabel = currentSession ? workspaces.find(g => g.key === workspaceKey(currentSession))?.name : "选择工作区";

  const dnInfo = DAY_NIGHT_MODES.find((m) => m.id === dnMode) || DAY_NIGHT_MODES[0];

  const active = PLUGINS.find((p) => p.id === view) || PLUGINS[0];

  if (loading) {
    return (
      <div className="center-screen">
        <div className="boot-card">
          {brandLogo ? <img className="logo big brand-logo-img" src={brandLogo} alt={brandName} /> : <PetAvatar className="big brand-logo-img" />}
          <h2>{brandName}</h2>
          <p>连接中…</p>
        </div>
      </div>
    );
  }

  async function quickGithubLogin() {
    setAuthBusy(true);
    try {
      await post("/api/auth/github/local-cli", {});
      await bootstrapAuthed();
      notify("GitHub 快捷登录成功", "ok");
    } catch {
      window.location.href = "/api/auth/github/start";
    } finally {
      setAuthBusy(false);
    }
  }

  if (authRequired) {
    return (
      <div className="center-screen">
        <form className="boot-card" style={{ maxWidth: 380, width: "92%", textAlign: "left", padding: "28px 26px" }} onSubmit={submitAuthGate}>
          <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 10, marginBottom: 18 }}>
            {brandLogo ? (
              <img className="logo big brand-logo-img" src={brandLogo} alt={brandName} />
            ) : (
              <PetAvatar className="big brand-logo-img" />
            )}
            <h2 style={{ margin: 0, fontSize: 22 }}>{brandName}</h2>
          </div>

          <button
            type="button"
            className="btn primary"
            style={{ width: "100%", display: "flex", alignItems: "center", justifyContent: "center", gap: 8, padding: "10px 14px", marginBottom: 14 }}
            disabled={authBusy}
            onClick={() => void quickGithubLogin()}
          >
            <svg viewBox="0 0 16 16" width="16" height="16" fill="currentColor" aria-hidden="true">
              <path d="M8 0C3.58 0 0 3.58 0 8a8 8 0 0 0 5.47 7.59c.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82A7.65 7.65 0 0 1 8 3.87c.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.01 8.01 0 0 0 16 8c0-4.42-3.58-8-8-8z" />
            </svg>
            <span>{authBusy ? "正在连接…" : "GitHub 快捷登录"}</span>
          </button>

          <div className="row" style={{ gap: 8, marginBottom: 12, display: "none" }}></div>
          <details style={{ marginTop: 4 }}>
            <summary className="small muted" style={{ cursor: "pointer", textAlign: "center", padding: "4px 0" }}>
              其他登录方式
            </summary>
            <div style={{ marginTop: 10 }}>
              <div className="row" style={{ gap: 8, marginBottom: 12 }}>
                <button type="button" className={"btn sm" + (authMode === "login" ? " primary" : "")} style={{ flex: 1 }} onClick={() => setAuthMode("login")}>
                  邮箱登录
                </button>
                <button type="button" className={"btn sm" + (authMode === "register" ? " primary" : "")} style={{ flex: 1 }} onClick={() => setAuthMode("register")}>
                  注册
                </button>
              </div>
              {authMode === "register" && (
                <label style={{ display: "block", marginBottom: 10 }}>
                  <span className="small" style={{ display: "block", marginBottom: 4 }}>昵称</span>
                  <input style={{ width: "100%", boxSizing: "border-box" }} value={authName} maxLength={40} onChange={(e) => setAuthName(e.target.value)} placeholder="显示名称" required />
                </label>
              )}
              <label style={{ display: "block", marginBottom: 10 }}>
                <span className="small" style={{ display: "block", marginBottom: 4 }}>邮箱</span>
                <input style={{ width: "100%", boxSizing: "border-box" }} type="email" value={authEmail} onChange={(e) => setAuthEmail(e.target.value)} placeholder="you@example.com" required />
              </label>
              <label style={{ display: "block", marginBottom: 14 }}>
                <span className="small" style={{ display: "block", marginBottom: 4 }}>密码</span>
                <input style={{ width: "100%", boxSizing: "border-box" }} type="password" value={authPassword} onChange={(e) => setAuthPassword(e.target.value)} placeholder={authMode === "register" ? "至少 8 位" : "密码"} required minLength={authMode === "register" ? 8 : 1} />
              </label>
              <button className="btn" style={{ width: "100%" }} type="submit" disabled={authBusy}>
                {authBusy ? "正在验证…" : authMode === "register" ? "注册" : "登录"}
              </button>
            </div>
          </details>
        </form>
      </div>
    );
  }

  return (
    <div className="app">
      <header className="topbar">
        <div
          className="brand"
          role="button"
          tabIndex={0}
          onClick={() => setThemePopOpen(true)}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              setThemePopOpen(true);
            }
          }}
          title="点击设置品牌 Logo 与名称"
        >
          {brandLogo ? (
            <img
              className="brand-logo-img"
              src={brandLogo}
              alt={brandName}
              referrerPolicy="no-referrer"
            />
          ) : (
            <PetAvatar className="brand-logo-img" />
          )}
          <div className="brand-label">
            <b>{user?.github_login ? `${user.github_login} · 科研工作台` : brandName}</b>
          </div>
        </div>
        <div className="top-right top-actions">
          <button
            className={"balance-pill ws-pill" + (currentSession?.work_dir ? " active" : "")}
            onClick={() => setWsMode(currentSession ? "switch" : "new")}
            title={"切换工作区\n" + (currentSession?.effective_work_dir || "选择工作区")}
          >
            📁 {wsLabel}
          </button>
          <button className="balance-pill compute-pill" onClick={() => setView("envs")}>{computes.find(c => c.id === currentSession?.compute)?.label || "本机 (local)"}</button>
          <button className="balance-pill" onClick={() => {setView("mcp"); api<{tools: unknown[]}>("/api/mcp/tools").then(r => setMcpCount(r.tools.length)).catch(() => {});}}>MCP · {mcpCount ?? "—"} 工具</button>
          <div className="theme-picker-wrap">
            <select className="theme-select" value={theme} onChange={(e) => setTheme(e.target.value as ThemeId)} title="切换主题">
              {THEMES.map((t) => (
                <option key={t.id} value={t.id}>{t.label}</option>
              ))}
            </select>
            <button
              className="btn sm dn-btn"
              onClick={cycleDayNight}
              title={`当前：${dnInfo.label}（生效：${resolvedTheme.appearance === "day" ? "白天" : "黑夜"}），点击切换`}
            >
              {resolvedTheme.appearance === "day" ? "☀" : "🌙"} {dnInfo.short}
            </button>
            <button
              className={"btn sm theme-cfg-btn" + (themePopOpen ? " active" : "")}
              onClick={() => setThemePopOpen((v) => !v)}
              title="壁纸与白天/黑夜适配设置"
            >
              外观
            </button>
            {themePopOpen && (
              <div className="theme-pop">
                <div className="pop-head">
                  <b>白天 / 黑夜适配与壁纸</b>
                  <button className="link-btn" onClick={() => setThemePopOpen(false)}>关闭</button>
                </div>
                <label className="small">
                  昼夜适配方式（当前：{resolvedTheme.appearance === "day" ? "☀ 白天" : "🌙 黑夜"}）
                  <select value={dnMode} onChange={(e) => setDnMode(e.target.value as DayNightMode)}>
                    {DAY_NIGHT_MODES.map((m) => (
                      <option key={m.id} value={m.id}>{m.icon} {m.label}</option>
                    ))}
                  </select>
                </label>
                {(dnMode === "auto_time" || dnMode === "auto_system") && (
                  <div className="form-grid" style={{ gap: 8, marginBottom: 8 }}>
                    <label className="small" style={{ marginBottom: 0 }}>
                      白天主题
                      <select
                        value={pairThemes.dayTheme}
                        onChange={(e) => {
                          const next = { ...pairThemes, dayTheme: e.target.value as ThemeId };
                          setPairThemes(next);
                          savePairThemes(next.dayTheme, next.nightTheme);
                        }}
                      >
                        {THEMES.filter((t) => t.kind !== "night").map((t) => (
                          <option key={t.id} value={t.id}>{t.label}</option>
                        ))}
                      </select>
                    </label>
                    <label className="small" style={{ marginBottom: 0 }}>
                      黑夜主题
                      <select
                        value={pairThemes.nightTheme}
                        onChange={(e) => {
                          const next = { ...pairThemes, nightTheme: e.target.value as ThemeId };
                          setPairThemes(next);
                          savePairThemes(next.dayTheme, next.nightTheme);
                        }}
                      >
                        {THEMES.filter((t) => t.kind !== "day").map((t) => (
                          <option key={t.id} value={t.id}>
                            {t.id === "custom" ? "插画·暗夜" : t.id === "genome" ? "🧬 基因序列·暗夜" : t.label}
                          </option>
                        ))}
                      </select>
                    </label>
                  </div>
                )}
                <div className="divider" style={{ margin: "8px 0" }} />
                <div className="small muted" style={{ marginBottom: 5 }}>品牌 Logo 与名称</div>
                <div className="row" style={{ marginBottom: 6 }}>
                  <label className="btn sm grow" style={{ textAlign: "center", cursor: "pointer", marginBottom: 0 }}>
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
                  {brandLogo && (
                    <button className="btn sm" onClick={resetBrandLogo}>重置 Logo</button>
                  )}
                </div>
                <label className="small" style={{ marginBottom: 4 }}>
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
                <div className="divider" style={{ margin: "8px 0" }} />
                <div className="small muted" style={{ marginBottom: 5 }}>内置壁纸主题快捷切换</div>
                <div className="wallpaper-presets" style={{ marginBottom: 8 }}>
                  {WALLPAPER_PRESETS.map((wp) => (
                    <button
                      key={wp.id}
                      className={"btn sm grow" + (theme === wp.theme ? " active" : "")}
                      onClick={() => {
                        setTheme(wp.theme);
                        notify(`已切换壁纸主题：${wp.label}`, "ok");
                      }}
                    >
                      {wp.label}
                    </button>
                  ))}
                </div>
                <label className="small biopet-pref-row">
                  <span>🧬 生物学家桌宠 (BioPet)</span>
                  <input
                    type="checkbox"
                    checked={petEnabled}
                    onChange={(e) => updatePetEnabled(e.target.checked)}
                  />
                </label>
                <label className="small">
                  桌宠大小（{petSize}px）
                  <input
                    type="range"
                    min={88}
                    max={200}
                    step={2}
                    value={petSize}
                    disabled={!petEnabled}
                    onChange={(e) => updatePetSize(Number(e.target.value))}
                  />
                </label>
                <div className="divider" style={{ margin: "8px 0" }} />
                <label className="small">
                  壁纸卡片磨砂透明度（{Math.round(customAlpha * 100)}%）
                  <input
                    type="range"
                    min={0.2}
                    max={0.94}
                    step={0.02}
                    value={customAlpha}
                    onChange={(e) => {
                      const next = Number(e.target.value);
                      setCustomAlpha(next);
                      saveCustomAlpha(next);
                    }}
                  />
                </label>
                <label className="small">
                  背景模糊度（{customBlur}px）
                  <input
                    type="range"
                    min={0}
                    max={24}
                    step={1}
                    value={customBlur}
                    onChange={(e) => {
                      const next = Number(e.target.value);
                      setCustomBlur(next);
                      saveCustomBlur(next);
                    }}
                  />
                </label>
                <label className="btn sm full-width" style={{ textAlign: "center", cursor: "pointer", marginBottom: 6 }}>
                  更换本地图片壁纸
                  <input
                    type="file"
                    accept="image/*"
                    style={{ display: "none" }}
                    onChange={(e) => {
                      handleCustomImageUpload(e.target.files?.[0] || null);
                      e.target.value = "";
                    }}
                  />
                </label>
                {!isCustomDefaultBg && (
                  <button className="btn sm full-width" onClick={resetWallpaper}>
                    恢复默认插画
                  </button>
                )}
              </div>
            )}
          </div>
          <button className="balance-pill" title="已检测本地 Agent CLI，点击前往设置" onClick={() => setView("settings")}>
            ◉ {models.length} 个 Agent
          </button>
          <div style={{ position: "relative" }} onClick={(e) => e.stopPropagation()}>
            <button
              className="user-pill"
              onClick={() => setUserMenuOpen((v) => !v)}
              title={(user?.github_login ? "@" + user.github_login + " · " : "") + "点击切换账号或设置"}
            >
              <AccountAvatar user={user} className="user-avatar" />
              <span className="user-pill-name">{user?.name || "账号"}</span>
            </button>
            {userMenuOpen && (
              <div
                className="session-ctx-menu"
                style={{ position: "absolute", right: 0, top: "calc(100% + 6px)", zIndex: 9999, minWidth: 164 }}
              >
                <div className="small muted" style={{ padding: "4px 10px 6px", borderBottom: "1px solid rgba(148,163,184,0.2)", marginBottom: 4 }}>
                  {user?.github_login ? `@${user.github_login}` : (user?.email || "当前账号")}
                </div>
                <button
                  type="button"
                  className="ctx-menu-item"
                  onClick={() => { setUserMenuOpen(false); setView("settings"); }}
                >
                  <span>⚙</span><span>账号与设置</span>
                </button>
                <button
                  type="button"
                  className="ctx-menu-item danger"
                  onClick={() => void logoutAndSwitchAccount()}
                >
                  <span>⇄</span><span>更换账号 / 退出</span>
                </button>
              </div>
            )}
          </div>
        </div>
      </header>

      <div className={"shell-body" + (collapsed ? " rail-collapsed" : "")}>
        <nav className="navigation-rail" aria-label="工作台导航">
          <button className="rail-toggle btn sm" onClick={() => setCollapsed(v => !v)} aria-label={collapsed ? "展开导航" : "收起导航"}>{collapsed ? "☰" : "☰ 收起导航"}</button>
          {[{label:"核心工作台",ids:["chat","teams","coder"]},{label:"能力与工具",ids:["skills","mcp","literature","frontier"]},{label:"算力与资产",ids:["envs","files","tasks"]},{label:"系统",ids:["settings"]}].map(group => <div className="nav-group" key={group.label}><div className="nav-group-label">{group.label}</div>{group.ids.map(id => {const n=PLUGINS.find(p => p.id===id); if (!n) return null; return <button key={n.id} aria-current={view===n.id?"page":undefined} className={"nav-tab"+(view===n.id?" active":"")} onClick={()=>setView(n.id)} title={n.label+" · "+n.description}><span className="ico">{n.icon}</span><span className="nav-label">{n.label}</span></button>;})}</div>)}
        </nav>
        <main key={user?.id ?? "anonymous"} className={"main view-" + view}>{active.render(ctx)}</main>
      </div>

      <footer className="statusbar">
        <span className={"dot " + (statusText === "已连接" ? "ok" : "bad")} /> {statusText}
      </footer>

      {wsMode && <WorkspaceModal
        mode={wsMode}
        workspaces={workspaces}
        session={currentSession}
        onClose={() => setWsMode(null)}
        onSelect={(s) => { setCurrentSessionId(s.id); setView("chat"); }}
        onUpdated={wsMode === "edit" ? (updated) => setSessions(prev => prev.map(s => s.id === updated.id ? updated : s)) : openCreatedSession}
        notify={notify}
      />}

      <BioPetOverlay
        onNavigate={setView}
        onSendToChat={sendToChat}
        enabled={petEnabled}
        size={petSize}
        onToggleEnabled={updatePetEnabled}
        onSizeChange={updatePetSize}
      />

      <div className="toasts">
        {toasts.map((t) => (
          <div key={t.id} className={"toast " + (t.type || "info")}>{t.text}</div>
        ))}
      </div>
    </div>
  );
}
