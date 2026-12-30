export type ThemeId = "custom" | "genome" | "dark" | "light" | "sunny" | "ocean" | "forest" | "biologist";
export type DayNightMode = "auto_system" | "auto_time" | "day" | "night";
export type Appearance = "day" | "night";

export const DEFAULT_CUSTOM_BG = "/themes/custom-default.jpg";
export const GENOME_BG = "/themes/genome-helix.jpg";
export const BIOLOGIST_BG = "/themes/biologist-lab.jpg";

export const WALLPAPER_PRESETS: { id: string; label: string; url: string; theme: ThemeId }[] = [
  { id: "biologist-lab", label: "🧬 暗夜实验室", url: BIOLOGIST_BG, theme: "biologist" },
  { id: "genome", label: "🧬 基因序列", url: GENOME_BG, theme: "genome" },
  { id: "custom", label: "晴空插画", url: DEFAULT_CUSTOM_BG, theme: "custom" },
];

export const THEMES: { id: ThemeId; label: string; hint: string; kind: "adaptive" | "day" | "night" }[] = [
  { id: "genome", label: "🧬 基因序列", hint: "DNA 双螺旋科研壁纸 · 自动适配日间冰蓝 / 夜间荧光深海", kind: "adaptive" },
  { id: "biologist", label: "🧬 暗夜实验室", hint: "生物学家大肥鱼实验室壁纸 · 自动适配日间冰蓝 / 夜间荧光深海", kind: "adaptive" },
  { id: "custom", label: "自定义壁纸", hint: "定制插画壁纸 · 自动适配日间晴空 / 夜间深空玻璃态", kind: "adaptive" },
  { id: "sunny", label: "晴日", hint: "日间 · 沙滩暖色 · 海蓝 · 珊瑚红", kind: "day" },
  { id: "light", label: "浅色", hint: "日间 · 清爽白底", kind: "day" },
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
const BLUR_KEY = "ycfs-custom-blur";
const DN_MODE_KEY = "ycfs-day-night-mode";
const DAY_THEME_KEY = "ycfs-day-theme";
const NIGHT_THEME_KEY = "ycfs-night-theme";
const BRAND_LOGO_KEY = "bio-brand-logo";
const BRAND_NAME_KEY = "bio-brand-name";

export const DEFAULT_BRAND_NAME = "灵敏度加满的工作台";

function isTheme(v: string | null): v is ThemeId {
  return v === "custom" || v === "genome" || v === "dark" || v === "light" || v === "sunny" || v === "ocean" || v === "forest" || v === "biologist";
}

function isBrandImage(v: string): boolean {
  return (
    v.startsWith("data:image/") ||
    v.startsWith("/") ||
    v.startsWith("https://") ||
    v.startsWith("http://")
  );
}

export function readBrandLogo(): string {
  try {
    const v = localStorage.getItem(BRAND_LOGO_KEY);
    if (v && isBrandImage(v)) return v;
  } catch {
    /* ignore */
  }
  return "";
}

export function saveBrandLogo(dataUrl: string): boolean {
  try {
    if (!dataUrl) {
      localStorage.removeItem(BRAND_LOGO_KEY);
    } else {
      if (!isBrandImage(dataUrl)) return false;
      localStorage.setItem(BRAND_LOGO_KEY, dataUrl);
    }
    applyBrandToDocument(readBrandName(), dataUrl || "");
    return true;
  } catch {
    return false;
  }
}

export function readBrandName(): string {
  try {
    const v = localStorage.getItem(BRAND_NAME_KEY);
    if (v && v.trim()) return v.trim();
  } catch {
    /* ignore */
  }
  return DEFAULT_BRAND_NAME;
}

export function saveBrandName(name: string): string {
  const clean = (name || "").trim().slice(0, 40) || DEFAULT_BRAND_NAME;
  try {
    if (clean === DEFAULT_BRAND_NAME) {
      localStorage.removeItem(BRAND_NAME_KEY);
    } else {
      localStorage.setItem(BRAND_NAME_KEY, clean);
    }
    applyBrandToDocument(clean, readBrandLogo());
  } catch {
    /* ignore */
  }
  return clean;
}

function defaultFaviconDataUrl(): string {
  const svg =
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">' +
    '<rect width="64" height="64" rx="14" fill="#22c55e"/>' +
    '<text x="32" y="47" font-size="40" text-anchor="middle" fill="#04120a" font-family="Segoe UI Symbol, sans-serif">◈</text>' +
    "</svg>";
  return "data:image/svg+xml," + encodeURIComponent(svg);
}

export function applyBrandToDocument(name?: string, logoDataUrl?: string): void {
  const brandName = (name ?? readBrandName()).trim() || DEFAULT_BRAND_NAME;
  const logo = logoDataUrl ?? readBrandLogo();
  try {
    document.title = brandName;
  } catch {
    /* ignore */
  }
  try {
    let link = document.querySelector<HTMLLinkElement>('link[rel="icon"]');
    if (!link) {
      link = document.createElement("link");
      link.rel = "icon";
      document.head.appendChild(link);
    }
    if (logo) {
      link.type = logo.startsWith("data:image/svg") ? "image/svg+xml" : logo.startsWith("data:image/") ? logo.slice(5, logo.indexOf(";")) : "image/png";
      link.href = logo;
    } else {
      link.type = "image/svg+xml";
      link.href = defaultFaviconDataUrl();
    }
  } catch {
    /* ignore */
  }
}

function isAdaptiveTheme(id: ThemeId): boolean {
  return id === "custom" || id === "genome" || id === "biologist";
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
  return "genome";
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
  let dayTheme: ThemeId = "genome";
  let nightTheme: ThemeId = "genome";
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
  if (isAdaptiveTheme(selectedTheme)) {
    return { theme: selectedTheme, appearance };
  }
  if (mode === "auto_time" || mode === "auto_system") {
    const p = pair || readPairThemes();
    const mapped = appearance === "day" ? p.dayTheme : p.nightTheme;
    if (!isAdaptiveTheme(mapped)) return { theme: mapped, appearance };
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
    if (Number.isFinite(raw) && raw >= 0.2 && raw <= 0.94) return raw;
  } catch {
    /* ignore */
  }
  return 0.84;
}

export function saveCustomAlpha(alpha: number): void {
  const clamped = Math.max(0.2, Math.min(0.94, alpha));
  try {
    localStorage.setItem(ALPHA_KEY, String(clamped));
  } catch {
    /* ignore */
  }
  applyCustomVisuals(undefined, clamped, undefined);
}

export function readCustomBlur(): number {
  try {
    const raw = Number(localStorage.getItem(BLUR_KEY));
    if (Number.isFinite(raw) && raw >= 0 && raw <= 24) return raw;
  } catch {
    /* ignore */
  }
  return 6;
}

export function saveCustomBlur(blur: number): void {
  const clamped = Math.max(0, Math.min(24, Math.round(blur)));
  try {
    localStorage.setItem(BLUR_KEY, String(clamped));
  } catch {
    /* ignore */
  }
  applyCustomVisuals(undefined, undefined, clamped);
}

export function applyCustomVisuals(bg?: string, alpha?: number, blur?: number): void {
  const img = bg ?? readCustomBg();
  const a = alpha ?? readCustomAlpha();
  const b = blur ?? readCustomBlur();
  const root = document.documentElement;
  const escaped = img.replace(/\\/g, "\\\\").replace(/"/g, '\\"');
  root.style.setProperty("--custom-bg-image", `url("${escaped}")`);
  root.style.setProperty("--custom-alpha", a.toFixed(2));
  root.style.setProperty("--custom-alpha-strong", Math.max(0.82, Math.min(0.96, a + 0.1)).toFixed(2));
  root.style.setProperty("--custom-alpha-soft", Math.max(0.24, a - 0.12).toFixed(2));
  root.style.setProperty("--custom-blur", `${b}px`);
}

export function applyTheme(id: ThemeId, appearance: Appearance = "day") {
  document.documentElement.dataset.theme = id;
  document.documentElement.dataset.appearance = appearance;
  if (isAdaptiveTheme(id)) applyCustomVisuals();
  try {
    localStorage.setItem(KEY, id);
  } catch {
    /* ignore */
  }
}
