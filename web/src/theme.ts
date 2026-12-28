export type ThemeId = "custom" | "dark" | "light" | "sunny" | "ocean" | "forest";
export type DayNightMode = "auto_system" | "auto_time" | "day" | "night";
export type Appearance = "day" | "night";

export const DEFAULT_CUSTOM_BG = "/themes/custom-default.jpg";

export const THEMES: { id: ThemeId; label: string; hint: string; kind: "adaptive" | "day" | "night" }[] = [
  { id: "custom", label: "自定义壁纸", hint: "定制插画壁纸 · 自动适配日间晴空 / 夜间深空玻璃态", kind: "adaptive" },
  { id: "sunny", label: "晴日", hint: "日间 · 沙滩暖色 · 海蓝 · 珊瑚红", kind: "day" },
  { id: "light", label: "浅色", hint: "日间 · 清爽白底 · 适合演示", kind: "day" },
  { id: "dark", label: "深色", hint: "夜间 · 绿松石强调", kind: "night" },
  { id: "ocean", label: "海洋", hint: "夜间 · 深蓝底 · 青色强调", kind: "night" },
  { id: "forest", label: "森林", hint: "夜间 · 墨绿底 · 暖绿强调", kind: "night" },
];

export const DAY_NIGHT_MODES: { id: DayNightMode; label: string; short: string; icon: string }[] = [
  { id: "auto_time", label: "自动昼夜（07:00–19:00 白天）", short: "昼夜自动", icon: "◐" },
  { id: "auto_system", label: "跟随系统深浅色", short: "跟随系统", icon: "◑" },
  { id: "day", label: "始终白天模式", short: "白天", icon: "☀" },
  { id: "night", label: "始终黑夜模式", short: "黑夜", icon: "🌙" },
];

const KEY = "ycfs-theme";
const BG_KEY = "ycfs-custom-bg";
const ALPHA_KEY = "ycfs-custom-alpha";
const DN_MODE_KEY = "ycfs-day-night-mode";
const DAY_THEME_KEY = "ycfs-day-theme";
const NIGHT_THEME_KEY = "ycfs-night-theme";

function isTheme(v: string | null): v is ThemeId {
  return v === "custom" || v === "dark" || v === "light" || v === "sunny" || v === "ocean" || v === "forest";
}

function isDayNightMode(v: string | null): v is DayNightMode {
  return v === "auto_system" || v === "auto_time" || v === "day" || v === "night";
}

export function readTheme(): ThemeId {
  try {
    const fromUrl = new URL(window.location.href).searchParams.get("theme");
    if (isTheme(fromUrl)) {
      localStorage.setItem(KEY, fromUrl);
      return fromUrl;
    }
    const v = localStorage.getItem(KEY);
    if (isTheme(v)) return v;
  } catch {
    /* ignore */
  }
  return "custom";
}

export function readDayNightMode(): DayNightMode {
  try {
    const fromUrl = new URL(window.location.href).searchParams.get("mode");
    if (isDayNightMode(fromUrl)) {
      localStorage.setItem(DN_MODE_KEY, fromUrl);
      return fromUrl;
    }
    const v = localStorage.getItem(DN_MODE_KEY);
    if (isDayNightMode(v)) return v;
  } catch {
    /* ignore */
  }
  return "auto_time";
}

export function saveDayNightMode(mode: DayNightMode): void {
  try {
    localStorage.setItem(DN_MODE_KEY, mode);
  } catch {
    /* ignore */
  }
}

export function readPairThemes(): { dayTheme: ThemeId; nightTheme: ThemeId } {
  let dayTheme: ThemeId = "custom";
  let nightTheme: ThemeId = "custom";
  try {
    const d = localStorage.getItem(DAY_THEME_KEY);
    const n = localStorage.getItem(NIGHT_THEME_KEY);
    if (isTheme(d)) dayTheme = d;
    if (isTheme(n)) nightTheme = n;
  } catch {
    /* ignore */
  }
  return { dayTheme, nightTheme };
}

export function savePairThemes(dayTheme: ThemeId, nightTheme: ThemeId): void {
  try {
    localStorage.setItem(DAY_THEME_KEY, dayTheme);
    localStorage.setItem(NIGHT_THEME_KEY, nightTheme);
  } catch {
    /* ignore */
  }
}

export function resolveAppearance(mode: DayNightMode): Appearance {
  if (mode === "day") return "day";
  if (mode === "night") return "night";
  if (mode === "auto_system") {
    try {
      return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "night" : "day";
    } catch {
      return "day";
    }
  }
  const hour = new Date().getHours();
  return hour >= 7 && hour < 19 ? "day" : "night";
}

export function resolveEffectiveTheme(
  selectedTheme: ThemeId,
  mode: DayNightMode,
  pair?: { dayTheme: ThemeId; nightTheme: ThemeId }
): { theme: ThemeId; appearance: Appearance } {
  const appearance = resolveAppearance(mode);
  if (selectedTheme === "custom") {
    return { theme: "custom", appearance };
  }
  if (mode === "auto_time" || mode === "auto_system") {
    const p = pair || readPairThemes();
    const mapped = appearance === "day" ? p.dayTheme : p.nightTheme;
    if (mapped !== "custom") return { theme: mapped, appearance };
    // If user explicitly picked a non-custom palette, switch cleanly between light/dark families
    if (appearance === "day" && (selectedTheme === "dark" || selectedTheme === "ocean" || selectedTheme === "forest")) {
      return { theme: "sunny", appearance };
    }
    if (appearance === "night" && (selectedTheme === "sunny" || selectedTheme === "light")) {
      return { theme: "dark", appearance };
    }
    return { theme: selectedTheme, appearance };
  }
  if (mode === "day" && (selectedTheme === "dark" || selectedTheme === "ocean" || selectedTheme === "forest")) {
    return { theme: "sunny", appearance: "day" };
  }
  if (mode === "night" && (selectedTheme === "sunny" || selectedTheme === "light")) {
    return { theme: "dark", appearance: "night" };
  }
  return { theme: selectedTheme, appearance };
}

export function readCustomBg(): string {
  try {
    const v = localStorage.getItem(BG_KEY);
    if (v && (v.startsWith("data:image/") || v.startsWith("/") || v.startsWith("https://") || v.startsWith("http://"))) {
      return v;
    }
  } catch {
    /* ignore */
  }
  return DEFAULT_CUSTOM_BG;
}

export function saveCustomBg(urlOrData: string): boolean {
  try {
    if (!urlOrData || urlOrData === DEFAULT_CUSTOM_BG) {
      localStorage.removeItem(BG_KEY);
    } else {
      localStorage.setItem(BG_KEY, urlOrData);
    }
    applyCustomVisuals();
    return true;
  } catch {
    return false;
  }
}

export function readCustomAlpha(): number {
  try {
    const raw = Number(localStorage.getItem(ALPHA_KEY));
    if (Number.isFinite(raw) && raw >= 0.45 && raw <= 0.94) return raw;
  } catch {
    /* ignore */
  }
  return 0.78;
}

export function saveCustomAlpha(alpha: number): void {
  const clamped = Math.max(0.45, Math.min(0.94, alpha));
  try {
    localStorage.setItem(ALPHA_KEY, String(clamped));
  } catch {
    /* ignore */
  }
  applyCustomVisuals(undefined, clamped);
}

export function applyCustomVisuals(bg?: string, alpha?: number): void {
  const img = bg ?? readCustomBg();
  const a = alpha ?? readCustomAlpha();
  const root = document.documentElement;
  const escaped = img.replace(/\\/g, "\\\\").replace(/"/g, '\\"');
  root.style.setProperty("--custom-bg-image", `url("${escaped}")`);
  root.style.setProperty("--custom-alpha", a.toFixed(2));
  root.style.setProperty("--custom-alpha-strong", Math.min(0.96, a + 0.1).toFixed(2));
  root.style.setProperty("--custom-alpha-soft", Math.max(0.32, a - 0.12).toFixed(2));
}

export function applyTheme(id: ThemeId, appearance: Appearance = "day") {
  document.documentElement.dataset.theme = id;
  document.documentElement.dataset.appearance = appearance;
  if (id === "custom") applyCustomVisuals();
  try {
    localStorage.setItem(KEY, id);
  } catch {
    /* ignore */
  }
}
