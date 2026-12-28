import { useCallback, useEffect, useMemo, useState } from "react";
import { api, patch, post } from "./api";
import type { ComputeInfo, ModelInfo, PromptItem, Session, ToastItem, User, SkillsBundle } from "./types";
import { DEFAULT_PLUGIN_ID, PLUGINS, type PluginCtx } from "./plugins";
import {
  DAY_NIGHT_MODES,
  DEFAULT_CUSTOM_BG,
  THEMES,
  applyCustomVisuals,
  applyTheme,
  readCustomAlpha,
  readCustomBg,
  readDayNightMode,
  readPairThemes,
  readTheme,
  resolveEffectiveTheme,
  saveCustomAlpha,
  saveCustomBg,
  saveDayNightMode,
  savePairThemes,
  type DayNightMode,
  type ThemeId,
} from "./theme";
import WorkspaceModal from "./components/WorkspaceModal";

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
  const [statusText, setStatusText] = useState("连接中…");
  const [theme, setTheme] = useState<ThemeId>(readTheme);
  const [dnMode, setDnMode] = useState<DayNightMode>(readDayNightMode);
  const [pairThemes, setPairThemes] = useState<{ dayTheme: ThemeId; nightTheme: ThemeId }>(readPairThemes);
  const [dnTick, setDnTick] = useState(0);
  const [themePopOpen, setThemePopOpen] = useState(false);
  const [wsModalOpen, setWsModalOpen] = useState(false);
  const [customAlpha, setCustomAlpha] = useState<number>(readCustomAlpha);
  const [isCustomDefaultBg, setIsCustomDefaultBg] = useState<boolean>(() => readCustomBg() === DEFAULT_CUSTOM_BG);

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

  const refreshUser = useCallback(async () => {
    try {
      const r = await api<{ user: User }>("/api/auth/me");
      setUser(r.user);
    } catch {
      /* ignore */
    }
  }, []);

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

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        try {
          await api("/api/auth/me");
        } catch (e: any) {
          if (e?.status === 401) await post("/api/auth/demo");
          else throw e;
        }
        const me = await api<{ user: User }>("/api/auth/me");
        if (cancelled) return;
        setUser(me.user);
        await refreshMeta();
        await refreshSkills();
        const ss = await refreshSessions();
        if (ss.length === 0) {
          const created = await post<{ session: Session }>("/api/sessions", {});
          if (!cancelled) {
            setSessions([created.session]);
            setCurrentSessionId(created.session.id);
          }
        }
        setStatusText("已连接");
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
  }, [notify, refreshMeta, refreshSessions, refreshSkills]);

  const currentSession = sessions.find((s) => s.id === currentSessionId) || null;

  async function createSession() {
    try {
      const r = await post<{ session: Session }>("/api/sessions", {});
      setSessions((prev) => [r.session, ...prev]);
      setCurrentSessionId(r.session.id);
      setView("chat");
    } catch (e: any) {
      notify("新建会话失败：" + (e?.message || String(e)), "bad");
    }
  }

  async function deleteSession(id: string) {
    try {
      await api(`/api/sessions/${id}`, { method: "DELETE" });
      const rest = sessions.filter((s) => s.id !== id);
      setSessions(rest);
      if (currentSessionId === id) setCurrentSessionId(rest[0]?.id || "");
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

  function sendToChat(prompt: string) {
    setPendingPrompt(prompt);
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
      openWorkspacePicker: () => setWsModalOpen(true),
      sendToCoder: (code, language) => { setPendingCode({code, language}); setView("coder"); },
      navigate: setView,
      pendingCode,
      consumePendingCode: () => setPendingCode(null),
      pendingPrompt,
      consumePendingPrompt: () => setPendingPrompt(""),
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [user, currentSession, sessions, models, computes, skillsData, settings, prompts, notify, refreshSessions, refreshUser, refreshSkills, refreshMeta, pendingPrompt, pendingCode]
  );

  const wsLabel = useMemo(() => {
    const raw = currentSession?.work_dir || "";
    if (!raw) return "默认工作区";
    const parts = raw.replace(/[\\/]+$/, "").split(/[\\/]/);
    return parts[parts.length - 1] || raw;
  }, [currentSession?.work_dir]);

  const dnInfo = DAY_NIGHT_MODES.find((m) => m.id === dnMode) || DAY_NIGHT_MODES[0];

  const active = PLUGINS.find((p) => p.id === view) || PLUGINS[0];

  if (loading) {
    return (
      <div className="center-screen">
        <div className="boot-card">
          <div className="logo big">◈</div>
          <h2>灵敏度加满的工作台</h2>
          <p>正在连接 FastAPI 后端 / Agent CLI / PubMed…</p>
        </div>
      </div>
    );
  }

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="logo">◈</span>
          <div>
            <b>灵敏度加满的工作台</b>
            <small>生信分析 · 插件化工作台</small>
          </div>
        </div>
        <div className="top-right">
          <button
            className={"balance-pill ws-pill" + (currentSession?.work_dir ? " active" : "")}
            onClick={() => setWsModalOpen(true)}
            title={"点击指定工作区目录\n当前：" + (currentSession?.effective_work_dir || "默认工作区")}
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
                          <option key={t.id} value={t.id}>{t.id === "custom" ? "壁纸·暗夜" : t.label}</option>
                        ))}
                      </select>
                    </label>
                  </div>
                )}
                <div className="divider" style={{ margin: "8px 0" }} />
                <label className="small">
                  壁纸卡片磨砂透明度（{Math.round(customAlpha * 100)}%）
                  <input
                    type="range"
                    min={0.45}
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
          <button className="balance-pill" title="已检测本地 Agent CLI，点击查看用量" onClick={() => setView("usage")}>
            ◉ {models.length} 个 Agent
          </button>
          <button
            className="user-pill"
            onClick={() => setView("settings")}
            title={(user?.email ? user.email + " · " : "") + "点击前往账号与设置"}
          >
            {user?.name || "账号"}
          </button>
        </div>
      </header>

      <div className={"shell-body" + (collapsed ? " rail-collapsed" : "")}>
        <nav className="navigation-rail" aria-label="工作台导航">
          <button className="rail-toggle btn sm" onClick={() => setCollapsed(v => !v)} aria-label={collapsed ? "展开导航" : "收起导航"}>{collapsed ? "☰" : "☰ 收起导航"}</button>
          {[{label:"核心工作台",ids:["chat","orchestrate","coder"]},{label:"能力与工具",ids:["skills","mcp","literature"]},{label:"算力与资产",ids:["envs","files","tasks"]},{label:"系统",ids:["usage","settings"]}].map(group => <div className="nav-group" key={group.label}><div className="nav-group-label">{group.label}</div>{group.ids.map(id => {const n=PLUGINS.find(p => p.id===id)!;return <button key={n.id} aria-current={view===n.id?"page":undefined} className={"nav-tab"+(view===n.id?" active":"")} onClick={()=>setView(n.id)} title={n.label+" · "+n.description}><span className="ico">{n.icon}</span><span className="nav-label">{n.label}</span></button>;})}</div>)}
        </nav>
        <main className={"main view-" + view}>{active.render(ctx)}</main>
      </div>

      <footer className="statusbar">
        <span className={"dot " + (statusText === "已连接" ? "ok" : "bad")} /> {statusText}
      </footer>

      <WorkspaceModal
        open={wsModalOpen}
        session={currentSession}
        onClose={() => setWsModalOpen(false)}
        onUpdated={(updated) => setSessions((prev) => prev.map((s) => (s.id === updated.id ? updated : s)))}
        notify={notify}
      />

      <div className="toasts">
        {toasts.map((t) => (
          <div key={t.id} className={"toast " + (t.type || "info")}>{t.text}</div>
        ))}
      </div>
    </div>
  );
}
