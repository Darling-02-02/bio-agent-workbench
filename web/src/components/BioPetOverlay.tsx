import { useEffect, useRef, useState } from "react";
import type { CSSProperties, PointerEvent as ReactPointerEvent } from "react";
import { api } from "../api";

const KEY_ENABLED = "bio-pet-enabled";
const KEY_SIZE = "bio-pet-size";
const KEY_POS = "bio-pet-pos";
const KEY_AFFINITY = "bio-pet-affinity";
const KEY_MODE = "bio-pet-mode";
const KEY_SKIN = "bio-pet-skin-v2";
const KEY_COSTUME = "bio-pet-costume";
const KEY_AUTO_COSTUME = "bio-pet-auto-costume";

type CostumeId =
  | "default"
  | "idle_calm_2"
  | "glasses_reading"
  | "pcr_pipette"
  | "clean_bench"
  | "running_gel_plate"
  | "inspect_petri"
  | "microscope_look"
  | "gel_electrophoresis"
  | "late_night_coffee"
  | "centrifuge_spin";

const COSTUMES: { id: CostumeId; label: string; short: string; src: string; webm?: string; scale: number; line: string }[] = [
  { id: "default", label: "日常待机 A", short: "待机A", src: "/pet/biologist-chibi.png?v=2", webm: "/pet/webm/biopet_idle_cdance20.webm", scale: 1.0, line: "又是被导师叫来补实验的一天，先跑个 DEG 压压惊…" },
  { id: "idle_calm_2", label: "日常待机 B", short: "待机B", src: "/pet/biologist-chibi.png?v=2", webm: "/pet/webm/biopet_idle_cdance25.webm", scale: 1.0, line: "静静等你发需求，随时可以跑分析…" },
  { id: "glasses_reading", label: "戴眼镜看书", short: "看文献", src: "/pet/costumes/glasses_reading_alpha.png", webm: "/pet/webm/biopet_glasses_reading_cd20.webm", scale: 1.481, line: "这篇 CNS 方法写得像天书，先扫个雷防撤稿！" },
  { id: "pcr_pipette", label: "做 PCR 加样", short: "做PCR", src: "/pet/costumes/pcr_pipette_alpha.png", webm: "/pet/webm/biopet_pcr_pipette_cd20.webm", scale: 1.487, line: "祈祷这锅 PCR 别再不出条带了，8 连排盖紧！" },
  { id: "clean_bench", label: "超净台操作", short: "超净台", src: "/pet/costumes/clean_bench_alpha.png", webm: "/pet/webm/biopet_clean_bench_wan3.webm", scale: 1.504, line: "75% 酒精猛喷，今日许愿细胞和菌都不污染 🙏" },
  { id: "running_gel_plate", label: "摇菌小跑", short: "摇菌", src: "/pet/costumes/running_gel_plate_alpha.png", webm: "/pet/webm/biopet_running_gel_plate_wan3.webm", scale: 1.562, line: "37℃ 220rpm 狂摇中！赶在组会前送测序！" },
  { id: "inspect_petri", label: "看培养皿", short: "培养皿", src: "/pet/costumes/inspect_petri_alpha.png", webm: "/pet/webm/biopet_inspect_petri_wan3.webm", scale: 1.504, line: "终于长阳性克隆了！快拍下来发给师兄保平安 ✨" },
  { id: "microscope_look", label: "看荧光显微镜", short: "显微镜", src: "/pet/costumes/microscope_look_alpha.png", webm: "/pet/webm/biopet_microscope_look_cd20.webm", scale: 0.955, line: "这视野荧光信号超亮！快截 300 dpi 放进 Figure 1！" },
  { id: "gel_electrophoresis", label: "跑电泳看胶", short: "电泳胶", src: "/pet/costumes/gel_electrophoresis_alpha.png", webm: "/pet/webm/biopet_gel_electrophoresis_cd20.webm", scale: 0.907, line: "哇！条带超亮超单一，无杂带无引物二聚体！" },
  { id: "late_night_coffee", label: "熬夜写论文", short: "续命咖", src: "/pet/costumes/late_night_coffee_alpha.png", webm: "/pet/webm/biopet_late_night_coffee_cd20.webm", scale: 0.922, line: "凌晨两点冰美式续命，改完这段就睡觉（才怪）" },
  { id: "centrifuge_spin", label: "高速离心配平", short: "离心机", src: "/pet/costumes/centrifuge_spin_alpha.png", webm: "/pet/webm/biopet_centrifuge_spin_cd20.webm", scale: 0.926, line: "EP 管必须严格对称配平，不然离心机要起飞了！" },
];

function readCostume(): CostumeId {
  try {
    const raw = localStorage.getItem(KEY_COSTUME) as CostumeId | null;
    if (raw && COSTUMES.some((c) => c.id === raw)) return raw;
  } catch {
    /* ignore */
  }
  return "default";
}

function saveCostume(id: CostumeId): void {
  try {
    localStorage.setItem(KEY_COSTUME, id);
  } catch {
    /* ignore */
  }
}

export type BioPetMode = "chibi" | "companion" | "minimized";
type PetSkin = "live2d" | "chibi";
type PetState = "idle" | "working";
type DisplayState = PetState | "celebrate";

type Pos = { right: number; bottom: number };

export type BioPetStatus = {
  ok: boolean;
  dsh_pet_detected: boolean;
  dsh_memories: number;
  webm_available?: boolean;
  available_clips?: string[];
  running_runs: number;
  state: PetState;
};

export type BioPetOverlayProps = {
  enabled: boolean;
  size: number;
  onNavigate: (view: string) => void;
  onSendToChat: (prompt: string) => void;
  onToggleEnabled: (enabled: boolean) => void;
  onSizeChange?: (next: number) => void;
};

const DEFAULT_POS: Pos = { right: 24, bottom: 24 };
export const BIO_PET_DEFAULT_SIZE = 152;
export const BIO_PET_MIN_SIZE = 88;
export const BIO_PET_MAX_SIZE = 320;

export function clampBioPetSize(value: number): number {
  const n = Number.isFinite(value) ? Math.round(value) : BIO_PET_DEFAULT_SIZE;
  return Math.max(BIO_PET_MIN_SIZE, Math.min(BIO_PET_MAX_SIZE, n));
}

export function readBioPetEnabled(): boolean {
  try {
    const raw = localStorage.getItem(KEY_ENABLED);
    if (raw === null) return true;
    return raw !== "0" && raw !== "false";
  } catch {
    return true;
  }
}

export function saveBioPetEnabled(value: boolean): void {
  try {
    localStorage.setItem(KEY_ENABLED, value ? "1" : "0");
  } catch {
    /* ignore */
  }
}

export function readBioPetSize(): number {
  try {
    const raw = Number(localStorage.getItem(KEY_SIZE));
    if (Number.isFinite(raw) && raw > 0) return clampBioPetSize(raw);
  } catch {
    /* ignore */
  }
  return BIO_PET_DEFAULT_SIZE;
}

export function saveBioPetSize(value: number): void {
  try {
    localStorage.setItem(KEY_SIZE, String(clampBioPetSize(value)));
  } catch {
    /* ignore */
  }
}

function isMode(value: string | null): value is BioPetMode {
  return value === "chibi" || value === "companion" || value === "minimized";
}

function readMode(): BioPetMode {
  try {
    const raw = localStorage.getItem(KEY_MODE);
    if (isMode(raw)) return raw;
  } catch {
    /* ignore */
  }
  return "chibi";
}

function saveMode(mode: BioPetMode): void {
  try {
    localStorage.setItem(KEY_MODE, mode);
  } catch {
    /* ignore */
  }
}

function readSkin(): PetSkin {
  try {
    const raw = localStorage.getItem(KEY_SKIN);
    if (raw === "chibi" || raw === "live2d") return raw;
  } catch {
    /* ignore */
  }
  return "chibi";
}

function saveSkin(skin: PetSkin): void {
  try {
    localStorage.setItem(KEY_SKIN, skin);
  } catch {
    /* ignore */
  }
}

function readAffinity(): number {
  try {
    const raw = Number(localStorage.getItem(KEY_AFFINITY));
    if (Number.isFinite(raw) && raw >= 0) return Math.round(raw);
  } catch {
    /* ignore */
  }
  return 0;
}

function saveAffinity(value: number): void {
  try {
    localStorage.setItem(KEY_AFFINITY, String(Math.max(0, Math.round(value))));
  } catch {
    /* ignore */
  }
}

function readPos(): Pos {
  try {
    const raw = localStorage.getItem(KEY_POS);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<Pos>;
      if (typeof parsed?.right === "number" && Number.isFinite(parsed.right) && typeof parsed?.bottom === "number" && Number.isFinite(parsed.bottom)) {
        return { right: Math.max(6, Math.round(parsed.right)), bottom: Math.max(6, Math.round(parsed.bottom)) };
      }
    }
  } catch {
    /* ignore */
  }
  return { ...DEFAULT_POS };
}

function savePos(pos: Pos): void {
  try {
    localStorage.setItem(KEY_POS, JSON.stringify({ right: Math.round(pos.right), bottom: Math.round(pos.bottom) }));
  } catch {
    /* ignore */
  }
}

function clampPos(pos: Pos, width: number, height: number): Pos {
  const vw = typeof window !== "undefined" ? window.innerWidth : 1280;
  const vh = typeof window !== "undefined" ? window.innerHeight : 800;
  const maxRight = Math.max(6, vw - Math.max(40, width) - 6);
  const maxBottom = Math.max(6, vh - Math.max(40, height) - 6);
  return {
    right: Math.max(6, Math.min(maxRight, Math.round(pos.right))),
    bottom: Math.max(6, Math.min(maxBottom, Math.round(pos.bottom))),
  };
}

const SPEECH_LINES = [
  "p < 0.001？先别笑，看看 padj 过不过 0.05",
  "组会 PPT 还没做？快导出 300 dpi SVG 救命！",
  "Reviewer 2 又让补三个生物学重复了…",
  "参考文献先过一遍 geng-skills，别踩撤稿雷",
  "师兄说“就改个配色”，我改到凌晨两点",
  "进化树导 iTOL 前记得先查 Newick 括号配对！",
  "别拿 AI 生图充数，咱纯代码出图硬气得多",
  "毕设查重和 AIGC 率记得留时间降味哦",
  "共享服务器千万别跑 find /，会拖垮同组师姐！",
];

const WORKING_LINES = ["服务器跑批中，祈祷别 OOM…", "正在吭哧吭哧出 300 dpi 顶刊图…", "疯狂比对测序数据中，喝口水歇会儿…"];
const FLING_LINES = ["呜哇——起飞啦！PCR 管要撒啦！", "别甩别甩！要错过组会啦！🚀", "大肥鱼火箭发射，直奔毕业！", "救命，离心机也没这么晃啊！"];

function readAutoCostume(): boolean {
  try {
    const raw = localStorage.getItem(KEY_AUTO_COSTUME);
    if (raw === null) return true;
    return raw !== "0" && raw !== "false";
  } catch {
    return true;
  }
}

function saveAutoCostume(on: boolean): void {
  try {
    localStorage.setItem(KEY_AUTO_COSTUME, on ? "1" : "0");
  } catch {
    /* ignore */
  }
}

type DragState = {
  startX: number;
  startY: number;
  startRight: number;
  startBottom: number;
  width: number;
  height: number;
  moved: boolean;
  lastX: number;
  lastY: number;
  lastTime: number;
  vx: number;
  vy: number;
};

export default function BioPetOverlay({ enabled, size, onNavigate, onSendToChat, onSizeChange }: BioPetOverlayProps) {
  const [mode, setMode] = useState<BioPetMode>(readMode);
  const [skin, setSkin] = useState<PetSkin>(readSkin);
  const [videoFailed, setVideoFailed] = useState(false);
  const [pos, setPos] = useState<Pos>(readPos);
  const [affinity, setAffinity] = useState<number>(readAffinity);
  const [blinking, setBlinking] = useState(false);
  const [costume, setCostume] = useState<CostumeId>("default");
  const [autoCostume, setAutoCostume] = useState<boolean>(readAutoCostume);
  const [menuOpen, setMenuOpen] = useState(false);
  const [flying, setFlying] = useState(false);
  const [flightAngle, setFlightAngle] = useState(0);
  const [localSize, setLocalSize] = useState<number>(() => clampBioPetSize(size));
  const [sizeHint, setSizeHint] = useState("");
  const sizeHintTimer = useRef<number | null>(null);
  const flingRaf = useRef<number | null>(null);
  const idleLoopsRef = useRef(0);
  const IDLE_IDS: CostumeId[] = ["default", "idle_calm_2"];
  const bagRef = useRef<CostumeId[]>([]);

  function pickNextActionCostume(): CostumeId {
    if (bagRef.current.length === 0) {
      const pool = COSTUMES.map((c) => c.id).filter((id) => !IDLE_IDS.includes(id));
      // Fisher-Yates shuffle across all 9 research actions
      for (let i = pool.length - 1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i + 1));
        [pool[i], pool[j]] = [pool[j], pool[i]];
      }
      bagRef.current = pool;
    }
    return bagRef.current.shift()!;
  }

  function advanceCostume() {
    setCostume((prev) => {
      // Relaxed cadence: stay calmly in idle for 5 loops (~30s), alternating between 2 calm idle clips
      if (IDLE_IDS.includes(prev)) {
        idleLoopsRef.current += 1;
        if (idleLoopsRef.current < 5) {
          const nextIdle: CostumeId = prev === "default" ? "idle_calm_2" : "default";
          saveCostume(nextIdle);
          return nextIdle;
        }
        idleLoopsRef.current = 0;
        const nextAction = pickNextActionCostume();
        saveCostume(nextAction);
        return nextAction;
      }
      const backIdle: CostumeId = Math.random() < 0.5 ? "default" : "idle_calm_2";
      saveCostume(backIdle);
      return backIdle;
    });
  }
  const [status, setStatus] = useState<BioPetStatus>({
    ok: true,
    dsh_pet_detected: false,
    dsh_memories: 0,
    webm_available: false,
    available_clips: [],
    running_runs: 0,
    state: "idle",
  });
  const [tilt, setTilt] = useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const [speech, setSpeech] = useState("");
  const [celebrate, setCelebrate] = useState(false);
  const [overrideState, setOverrideState] = useState<PetState | null>(null);
  const [workIdx, setWorkIdx] = useState(0);
  const [prompt, setPrompt] = useState("");

  const chibiRef = useRef<HTMLDivElement | null>(null);
  const cardRef = useRef<HTMLDivElement | null>(null);
  const latestPosRef = useRef<Pos>(pos);
  const lineIdxRef = useRef(0);
  const dragRef = useRef<DragState | null>(null);
  const speechTimer = useRef<number | null>(null);
  const celebrateTimer = useRef<number | null>(null);
  const overrideTimer = useRef<number | null>(null);

  const baseState: PetState = overrideState ?? status.state;
  const displayState: DisplayState = celebrate ? "celebrate" : baseState;

  function switchMode(next: BioPetMode) {
    setMode(next);
    saveMode(next);
  }

  function toggleSkin() {
    const next: PetSkin = skin === "live2d" ? "chibi" : "live2d";
    setSkin(next);
    setVideoFailed(false);
    saveSkin(next);
  }

  function bumpAffinity(delta = 1) {
    setAffinity((prev) => {
      const next = Math.max(0, prev + delta);
      saveAffinity(next);
      return next;
    });
  }

  function showSpeech(text: string, duration = 3800) {
    setSpeech(text);
    if (speechTimer.current !== null) window.clearTimeout(speechTimer.current);
    speechTimer.current = window.setTimeout(() => {
      setSpeech("");
      speechTimer.current = null;
    }, duration);
  }

  function triggerCelebrate(duration = 1800, text?: string) {
    setCelebrate(true);
    if (celebrateTimer.current !== null) window.clearTimeout(celebrateTimer.current);
    celebrateTimer.current = window.setTimeout(() => {
      setCelebrate(false);
      celebrateTimer.current = null;
    }, duration);
    if (text) showSpeech(text);
  }

  function cycleCostume() {
    const idx = COSTUMES.findIndex((c) => c.id === costume);
    const next = COSTUMES[(idx + 1) % COSTUMES.length];
    setCostume(next.id);
    saveCostume(next.id);
    bumpAffinity(1);
    triggerCelebrate(1400, next.line);
  }

  function toggleAutoCostume() {
    setAutoCostume((prev) => {
      const next = !prev;
      saveAutoCostume(next);
      showSpeech(next ? "已开启随机不重复动作轮播" : "已固定当前造型循环");
      return next;
    });
  }

  function handlePetClick() {
    bumpAffinity(1);
    const meta = COSTUMES.find((c) => c.id === costume);
    const line =
      costume !== "default" && meta && lineIdxRef.current % 2 === 0
        ? meta.line
        : SPEECH_LINES[lineIdxRef.current % SPEECH_LINES.length];
    lineIdxRef.current += 1;
    showSpeech(line);
    triggerCelebrate(1800);
  }

  function stopFling() {
    if (flingRaf.current !== null) {
      window.cancelAnimationFrame(flingRaf.current);
      flingRaf.current = null;
    }
    setFlying(false);
    setFlightAngle(0);
  }

  function startFling(initVx: number, initVy: number, width: number, height: number) {
    stopFling();
    // Convert screen pointer velocity (px/s) into right/bottom coordinate velocity
    let rvx = -Math.max(-2400, Math.min(2400, initVx));
    let bvy = -Math.max(-2400, Math.min(2400, initVy));
    let cur = { ...latestPosRef.current };
    let lastT = performance.now();
    const gravity = 1450; // pulls bottom coordinate toward 6px floor
    const bounce = 0.62;
    const minEdge = 6;
    const maxR = Math.max(minEdge, (window.innerWidth || 1280) - Math.max(40, width) - minEdge);
    const maxB = Math.max(minEdge, (window.innerHeight || 800) - Math.max(40, height) - minEdge);

    setFlying(true);
    triggerCelebrate(1600, FLING_LINES[Math.floor(Math.random() * FLING_LINES.length)]);

    const step = (now: number) => {
      const dt = Math.min(0.032, Math.max(0.004, (now - lastT) / 1000));
      lastT = now;

      bvy -= gravity * dt;
      rvx *= Math.pow(0.92, dt * 60);
      cur.right += rvx * dt;
      cur.bottom += bvy * dt;

      if (cur.right < minEdge) {
        cur.right = minEdge;
        rvx = Math.abs(rvx) * bounce;
      } else if (cur.right > maxR) {
        cur.right = maxR;
        rvx = -Math.abs(rvx) * bounce;
      }

      if (cur.bottom < minEdge) {
        cur.bottom = minEdge;
        bvy = Math.abs(bvy) * bounce;
        rvx *= 0.84;
      } else if (cur.bottom > maxB) {
        cur.bottom = maxB;
        bvy = -Math.abs(bvy) * bounce;
      }

      const next = { right: Math.round(cur.right), bottom: Math.round(cur.bottom) };
      latestPosRef.current = next;
      setPos(next);
      setFlightAngle(Math.max(-28, Math.min(28, -rvx * 0.022)));

      const settled = cur.bottom <= minEdge + 2 && Math.abs(bvy) < 95 && Math.abs(rvx) < 55;
      if (settled) {
        flingRaf.current = null;
        setFlying(false);
        setFlightAngle(0);
        savePos(latestPosRef.current);
        return;
      }
      flingRaf.current = window.requestAnimationFrame(step);
    };
    flingRaf.current = window.requestAnimationFrame(step);
  }

  function beginDrag(e: ReactPointerEvent<HTMLElement>, el: HTMLElement | null, petClick = false) {
    if (e.pointerType === "mouse" && e.button !== 0) return;
    const target = e.target as HTMLElement | null;
    if (target?.closest("button, input, textarea, select, a")) return;
    if (dragRef.current) return;
    stopFling();

    const rect = el?.getBoundingClientRect();
    const width = el?.offsetWidth || rect?.width || (mode === "companion" ? 340 : localSize);
    const height = el?.offsetHeight || rect?.height || (mode === "companion" ? 380 : localSize * 1.25);
    const startPos = latestPosRef.current;
    const now0 = performance.now();
    const drag: DragState = {
      startX: e.clientX,
      startY: e.clientY,
      startRight: startPos.right,
      startBottom: startPos.bottom,
      width,
      height,
      moved: false,
      lastX: e.clientX,
      lastY: e.clientY,
      lastTime: now0,
      vx: 0,
      vy: 0,
    };
    dragRef.current = drag;
    if (petClick) e.preventDefault();

    const onMove = (ev: PointerEvent) => {
      const dx = ev.clientX - drag.startX;
      const dy = ev.clientY - drag.startY;
      if (!drag.moved && Math.hypot(dx, dy) > 5) drag.moved = true;
      if (!drag.moved) return;
      const now = performance.now();
      const dt = Math.max(0.008, (now - drag.lastTime) / 1000);
      const instVx = (ev.clientX - drag.lastX) / dt;
      const instVy = (ev.clientY - drag.lastY) / dt;
      drag.vx = drag.vx * 0.45 + instVx * 0.55;
      drag.vy = drag.vy * 0.45 + instVy * 0.55;
      drag.lastX = ev.clientX;
      drag.lastY = ev.clientY;
      drag.lastTime = now;
      const next = clampPos({ right: drag.startRight - dx, bottom: drag.startBottom - dy }, drag.width, drag.height);
      latestPosRef.current = next;
      setPos(next);
    };
    const onCancel = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onCancel);
      dragRef.current = null;
    };
    const onUp = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onCancel);
      const moved = drag.moved;
      const speed = Math.hypot(drag.vx, drag.vy);
      const vx = drag.vx;
      const vy = drag.vy;
      dragRef.current = null;
      if (moved) {
        if (petClick && speed > 420) {
          startFling(vx, vy, drag.width, drag.height);
        } else {
          savePos(latestPosRef.current);
        }
      } else if (petClick) {
        handlePetClick();
      }
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onCancel);
  }

  function submitPrompt() {
    const text = prompt.trim();
    if (!text) return;
    setPrompt("");
    bumpAffinity(1);
    triggerCelebrate(1400);
    onSendToChat(text);
  }

  // Light status polling: never blocks the workbench if the bridge is unavailable.
  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    const load = async () => {
      try {
        const next = await api<BioPetStatus>("/api/pet/status");
        if (!cancelled && next && next.ok) setStatus(next);
      } catch {
        /* keep last known state */
      }
    };
    load();
    const timer = window.setInterval(load, 4000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [enabled]);

  // Instant reactions from the workbench via window event `bio-pet-event`.
  useEffect(() => {
    if (!enabled) return;
    const onPetEvent = (ev: Event) => {
      const detail = (ev as CustomEvent<unknown>).detail;
      let type = "";
      let text = "";
      if (typeof detail === "string") {
        type = detail;
      } else if (detail && typeof detail === "object") {
        const obj = detail as Record<string, unknown>;
        type = String(obj.type ?? obj.state ?? obj.event ?? "");
        if (typeof obj.text === "string") text = obj.text;
        else if (typeof obj.message === "string") text = obj.message;
      }
      const kind = type.toLowerCase();
      if (["celebrate", "task-done", "task_done", "done", "finish", "finished", "success"].includes(kind)) {
        triggerCelebrate(2200, text || "任务完成！顶刊图已就绪 ✨");
      } else if (["working", "busy", "start", "started", "running"].includes(kind)) {
        setOverrideState("working");
        if (overrideTimer.current !== null) window.clearTimeout(overrideTimer.current);
        overrideTimer.current = window.setTimeout(() => {
          setOverrideState(null);
          overrideTimer.current = null;
        }, 6000);
        if (text) showSpeech(text);
      } else if (["idle", "ready", "stop", "stopped"].includes(kind)) {
        setOverrideState("idle");
        if (overrideTimer.current !== null) window.clearTimeout(overrideTimer.current);
        overrideTimer.current = window.setTimeout(() => {
          setOverrideState(null);
          overrideTimer.current = null;
        }, 4000);
        if (text) showSpeech(text);
      } else if (text) {
        showSpeech(text);
      }
    };
    window.addEventListener("bio-pet-event", onPetEvent as EventListener);
    return () => window.removeEventListener("bio-pet-event", onPetEvent as EventListener);
  }, [enabled]);

  // Cursor parallax, throttled to one update per animation frame.
  useEffect(() => {
    if (!enabled) return;
    let raf: number | null = null;
    let target = { x: 0, y: 0 };
    const onPointerMove = (ev: PointerEvent) => {
      const vw = window.innerWidth || 1;
      const vh = window.innerHeight || 1;
      target = {
        x: Math.max(-1, Math.min(1, (ev.clientX / vw - 0.5) * 2)),
        y: Math.max(-1, Math.min(1, (ev.clientY / vh - 0.5) * 2)),
      };
      if (raf === null) {
        raf = window.requestAnimationFrame(() => {
          raf = null;
          setTilt(target);
        });
      }
    };
    window.addEventListener("pointermove", onPointerMove, { passive: true });
    return () => {
      window.removeEventListener("pointermove", onPointerMove);
      if (raf !== null) window.cancelAnimationFrame(raf);
    };
  }, [enabled]);

  // Keep the pet and the draggable card inside the viewport on resize.
  useEffect(() => {
    if (!enabled) return;
    const handleResize = () => {
      const el = mode === "companion" ? cardRef.current : mode === "chibi" ? chibiRef.current : null;
      const width = el?.offsetWidth || (mode === "companion" ? 340 : size);
      const height = el?.offsetHeight || (mode === "companion" ? 360 : Math.round(size * 1.46));
      const next = clampPos(latestPosRef.current, width, height);
      latestPosRef.current = next;
      setPos(next);
      savePos(next);
    };
    handleResize();
    window.addEventListener("resize", handleResize);
    return () => window.removeEventListener("resize", handleResize);
  }, [enabled, mode, size]);

  useEffect(() => {
    if (baseState !== "working") {
      setWorkIdx(0);
      return;
    }
    const timer = window.setInterval(() => setWorkIdx((i) => (i + 1) % WORKING_LINES.length), 3200);
    return () => window.clearInterval(timer);
  }, [baseState]);

  function applySize(next: number) {
    const clean = clampBioPetSize(next);
    setLocalSize(clean);
    saveBioPetSize(clean);
    onSizeChange?.(clean);
    setSizeHint(`${clean}px`);
    if (sizeHintTimer.current !== null) window.clearTimeout(sizeHintTimer.current);
    sizeHintTimer.current = window.setTimeout(() => {
      setSizeHint("");
      sizeHintTimer.current = null;
    }, 1100);
  }

  useEffect(() => {
    setLocalSize(clampBioPetSize(size));
  }, [size]);

  // Close right-click menu on outside click or Escape
  useEffect(() => {
    if (!menuOpen) return;
    const onDocClick = (ev: MouseEvent) => {
      if (!(ev.target as HTMLElement | null)?.closest(".biopet-actionbar")) {
        setMenuOpen(false);
      }
    };
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") setMenuOpen(false);
    };
    window.addEventListener("pointerdown", onDocClick);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("pointerdown", onDocClick);
      window.removeEventListener("keydown", onKey);
    };
  }, [menuOpen]);

  // Preload all 10 live WebMs metadata lightly; idle <-> action switching is driven by video `onEnded`!
  useEffect(() => {
    if (!enabled) return;
    COSTUMES.forEach((c) => {
      const img = new Image();
      img.src = c.src;
    });
  }, [enabled]);

  useEffect(
    () => () => {
      if (speechTimer.current !== null) window.clearTimeout(speechTimer.current);
      if (celebrateTimer.current !== null) window.clearTimeout(celebrateTimer.current);
      if (overrideTimer.current !== null) window.clearTimeout(overrideTimer.current);
      if (sizeHintTimer.current !== null) window.clearTimeout(sizeHintTimer.current);
      if (flingRaf.current !== null) window.cancelAnimationFrame(flingRaf.current);
    },
    []
  );

  if (!enabled) return null;

  const working = baseState === "working";
  const bubbleText = speech || (working ? WORKING_LINES[workIdx % WORKING_LINES.length] : "");
  const availableClips = status.available_clips || [];
  const useLive2d = false;
  const resolvedClip = "idle";
  const activeCostume = COSTUMES.find((c) => c.id === costume) || COSTUMES[0];
  // Smoothly switch to dynamic airborne running pose while flung through the air!
  const spriteSrc = flying
    ? "/pet/costumes/running_gel_plate_alpha.png"
    : activeCostume.src;
  const mediaScale = flying ? 1.562 : activeCostume.scale;
  const heroTransform =
    `translate3d(${(-tilt.x * 7).toFixed(2)}px, ${(-tilt.y * 5).toFixed(2)}px, 0) scale(1.06)`;
  const chibiTransform = flying
    ? `rotate(${flightAngle.toFixed(1)}deg) scale(${(mediaScale * 1.04).toFixed(3)}, ${(mediaScale * 0.96).toFixed(3)})`
    : `perspective(720px) rotateY(${(tilt.x * 14).toFixed(2)}deg) rotateX(${(-tilt.y * 10).toFixed(2)}deg) ` +
      `translate3d(${(tilt.x * 6).toFixed(2)}px, ${(tilt.y * 5).toFixed(2)}px, 0) scale(${mediaScale.toFixed(3)})`;

  return (
    <div className="biopet-layer">
      {mode === "chibi" && (
        <div className="biopet-anchor" style={{ right: pos.right, bottom: pos.bottom }}>
          <div
            ref={chibiRef}
            className={"biopet-chibi " + displayState + (flying ? " flying" : "") + (menuOpen ? " menu-open" : "")}
            style={{ "--pet-size": `${localSize}px` } as CSSProperties}
            role="button"
            tabIndex={0}
            aria-label="生物学家大肥鱼桌宠，左键点击互动，拖动甩飞，滚轮调大小，右键打开菜单"
            onContextMenu={(e) => {
              e.preventDefault();
              e.stopPropagation();
              setMenuOpen((v) => !v);
            }}
            onWheel={(e) => {
              e.preventDefault();
              e.stopPropagation();
              applySize(localSize + (e.deltaY < 0 ? 14 : -14));
            }}
            onPointerDown={(e) => beginDrag(e, chibiRef.current, true)}
            onDoubleClick={(e) => {
              e.preventDefault();
              bumpAffinity(2);
              triggerCelebrate(2200, "白大褂大肥鱼已锁定！随时开工～");
            }}
            onKeyDown={(e) => {
              if (e.target !== e.currentTarget) return;
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                handlePetClick();
              }
            }}
          >
            {(sizeHint || bubbleText) && (
              <div key={sizeHint || bubbleText} className={"biopet-bubble" + (working && !speech && !sizeHint ? " working" : "")}>
                {sizeHint ? `大小：${sizeHint}` : bubbleText}
              </div>
            )}
            <div className="biopet-aura" aria-hidden="true" />
            {celebrate && (
              <svg className="biopet-dna-ring" viewBox="0 0 220 220" aria-hidden="true">
                <defs>
                  <linearGradient id="petHelixA" x1="0" y1="0" x2="220" y2="220" gradientUnits="userSpaceOnUse">
                    <stop offset="0%" stopColor="#67e8f9" />
                    <stop offset="50%" stopColor="#38bdf8" />
                    <stop offset="100%" stopColor="#34d399" />
                  </linearGradient>
                  <linearGradient id="petHelixB" x1="220" y1="0" x2="0" y2="220" gradientUnits="userSpaceOnUse">
                    <stop offset="0%" stopColor="#34d399" />
                    <stop offset="50%" stopColor="#22d3ee" />
                    <stop offset="100%" stopColor="#60a5fa" />
                  </linearGradient>
                  <filter id="petHelixGlow" x="-30%" y="-30%" width="160%" height="160%">
                    <feGaussianBlur stdDeviation="2.4" result="b" />
                    <feMerge><feMergeNode in="b" /><feMergeNode in="SourceGraphic" /></feMerge>
                  </filter>
                </defs>
                <g filter="url(#petHelixGlow)">
                  {Array.from({ length: 24 }).map((_, i) => {
                    const a = (i / 24) * Math.PI * 2;
                    const wave = Math.sin(i * 1.05) * 10;
                    const r1 = 88 + wave;
                    const r2 = 88 - wave;
                    const x1 = 110 + Math.cos(a) * r1;
                    const y1 = 110 + Math.sin(a) * r1;
                    const x2 = 110 + Math.cos(a) * r2;
                    const y2 = 110 + Math.sin(a) * r2;
                    return (
                      <g key={i}>
                        <line x1={x1} y1={y1} x2={x2} y2={y2} stroke={i % 2 === 0 ? "rgba(103,232,249,0.72)" : "rgba(52,211,153,0.72)"} strokeWidth="1.8" strokeLinecap="round" />
                        <circle cx={x1} cy={y1} r={i % 3 === 0 ? 2.8 : 1.9} fill="#cffafe" />
                        <circle cx={x2} cy={y2} r={i % 3 === 0 ? 2.6 : 1.8} fill="#a7f3d0" />
                      </g>
                    );
                  })}
                  <path
                    fill="none"
                    stroke="url(#petHelixA)"
                    strokeWidth="2.4"
                    d={Array.from({ length: 97 }).map((_, i) => {
                      const a = (i / 96) * Math.PI * 2;
                      const r = 88 + Math.sin(a * 4) * 10;
                      return `${i === 0 ? "M" : "L"} ${(110 + Math.cos(a) * r).toFixed(1)},${(110 + Math.sin(a) * r).toFixed(1)}`;
                    }).join(" ") + " Z"}
                  />
                  <path
                    fill="none"
                    stroke="url(#petHelixB)"
                    strokeWidth="2.4"
                    d={Array.from({ length: 97 }).map((_, i) => {
                      const a = (i / 96) * Math.PI * 2;
                      const r = 88 - Math.sin(a * 4) * 10;
                      return `${i === 0 ? "M" : "L"} ${(110 + Math.cos(a) * r).toFixed(1)},${(110 + Math.sin(a) * r).toFixed(1)}`;
                    }).join(" ") + " Z"}
                  />
                </g>
              </svg>
            )}
            <div
              key={flying ? "flying" : costume === "default" || costume === "idle_calm_2" ? "idle-group" : costume}
              className={"biopet-chibi-figure" + (!flying && costume !== "default" && costume !== "idle_calm_2" ? " swap-in" : "")}
            >
              {!flying && costume !== "default" && costume !== "idle_calm_2" && (
                <div className="biopet-morph-fx" aria-hidden="true" />
              )}
              {flying ? (
                <video
                  className="biopet-chibi-video"
                  src="/pet/webm/biopet_running_gel_plate_wan3.webm"
                  autoPlay
                  loop
                  muted
                  playsInline
                  style={{ transform: chibiTransform }}
                />
              ) : activeCostume.webm ? (
                <video
                  key={activeCostume.webm}
                  className="biopet-chibi-video"
                  src={activeCostume.webm}
                  autoPlay
                  loop={!autoCostume}
                  muted
                  playsInline
                  onEnded={() => {
                    if (autoCostume && !flying) advanceCostume();
                  }}
                  style={{ transform: chibiTransform }}
                />
              ) : (
                <img
                  className="biopet-chibi-img"
                  src={spriteSrc}
                  alt={activeCostume.label}
                  draggable={false}
                  style={{ transform: chibiTransform }}
                />
              )}
            </div>
            <div className={"biopet-actionbar" + (menuOpen ? " open" : "")} role="menu" aria-label="桌宠右键菜单">
              <div className="biopet-size-row">
                <button type="button" className="biopet-act biopet-act-sz" onClick={() => applySize(localSize - 24)} title="缩小桌宠（也可直接滚动鼠标滚轮）">
                  －
                </button>
                <span className="biopet-sz-val">{localSize}</span>
                <button type="button" className="biopet-act biopet-act-sz" onClick={() => applySize(localSize + 24)} title="放大桌宠（也可直接滚动鼠标滚轮）">
                  ＋
                </button>
              </div>
              <button type="button" className="biopet-act" onClick={cycleCostume} title="手动切换下一套科研装扮">
                🥼 {activeCostume.short}
              </button>
              <button type="button" className="biopet-act" onClick={toggleAutoCostume} title="开启 / 关闭 10 套科研装扮自动轮换">
                {autoCostume ? "🔄 自动" : "📌 固定"}
              </button>
              <button type="button" className="biopet-act" onClick={() => switchMode("companion")} title="打开生物学家大肥鱼伴读卡片">
                🔬 伴读
              </button>
              <button type="button" className="biopet-act" onClick={() => onNavigate("chat")} title="前往对话">
                💬 对话
              </button>
              <button type="button" className="biopet-act" onClick={() => onNavigate("coder")} title="前往 SOP 工作台">
                🧪 SOP
              </button>
              <button type="button" className="biopet-act" onClick={() => onNavigate("literature")} title="前往文献扫雷">
                💣 扫雷
              </button>
              <button type="button" className="biopet-act biopet-act-min" onClick={() => switchMode("minimized")} title="收起为小挂件" aria-label="收起为小挂件">
                —
              </button>
            </div>
          </div>
        </div>
      )}

      {mode === "companion" && (
        <div className="biopet-anchor" style={{ right: pos.right, bottom: pos.bottom }}>
          <div ref={cardRef} className={"biopet-card " + (working ? "working" : "idle")}>
            <div className="biopet-card-head" onPointerDown={(e) => beginDrag(e, cardRef.current)}>
              <span className="biopet-card-title">
                🐟 大肥鱼 <em>生物学家伴读</em>
              </span>
              <div className="biopet-card-head-btns">
                <button type="button" className="biopet-head-btn" onClick={() => switchMode("chibi")} title="切回 Live2D 桌宠">
                  Live2D桌宠
                </button>
                <button type="button" className="biopet-head-btn" onClick={() => switchMode("minimized")} title="收起">
                  收起
                </button>
              </div>
            </div>
            <div className="biopet-hero">
              <img src="/pet/biologist-hero.jpg" alt="暗夜实验室里的生物学家大肥鱼" draggable={false} style={{ transform: heroTransform }} />
              <div className="biopet-hero-scan" aria-hidden="true" />
            </div>
            <div className="biopet-card-body">
              <div className="biopet-card-meta">
                <span className={"biopet-badge " + (working ? "working" : "idle")}>
                  <i className="biopet-dot" />
                  {working ? "分析中…" : "待机中"}
                </span>
                {status.dsh_pet_detected && (
                  <span className="biopet-chip">
                    {status.webm_available ? "dsh-pet Live2D 已接管" : "dsh-pet 已联动"}
                  </span>
                )}
                <span className="biopet-affinity">✨ 灵感 {affinity}</span>
              </div>
              <form
                className="biopet-chat"
                onSubmit={(e) => {
                  e.preventDefault();
                  submitPrompt();
                }}
              >
                <input
                  value={prompt}
                  onChange={(e) => setPrompt(e.target.value)}
                  placeholder="问问生物学家大肥鱼…"
                  aria-label="快速对话"
                  autoComplete="off"
                />
                <button type="submit" className="biopet-send" title="发送到对话" aria-label="发送到对话">
                  ➤
                </button>
              </form>
            </div>
          </div>
        </div>
      )}

      {mode === "minimized" && (
        <button
          type="button"
          className={"biopet-pill" + (working ? " working" : "") + (celebrate ? " celebrate" : "")}
          onClick={() => switchMode("chibi")}
          title="展开生物学家桌宠"
          aria-label="展开生物学家桌宠"
        >
          <img src={activeCostume.src} alt="" draggable={false} />
          <span className="biopet-pill-mark">🧬</span>
          {working && <i className="biopet-pill-dot" />}
        </button>
      )}
    </div>
  );
}
