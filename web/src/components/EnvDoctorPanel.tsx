import { useEffect, useState } from "react";
import { ApiError, api, post } from "../api";
import type { ToastItem } from "../types";
import ExecutionGate from "./ExecutionGate";

type MirrorInfo = {
  id: string;
  name: string;
  pypi: string;
  conda_base: string;
  cran: string;
  bioc: string;
  npm: string;
  miniconda_url: string;
  java_url: string;
  node_url: string;
  git_url: string;
};

type DoctorItem = {
  id: string;
  category: string;
  category_label: string;
  name: string;
  desc: string;
  required: boolean;
  installed: boolean;
  version: string;
  path: string;
  can_auto_install: boolean;
  install_method: string;
  install_cmd_preview: string;
  mirror_download_url: string;
};

type BundleItem = {
  id: string;
  name: string;
  desc: string;
  missing: string[];
  can_run: boolean;
  cmd_preview: string;
};

type ScanResponse = {
  ok: boolean;
  os: string;
  platform: string;
  python_executable: string;
  winget_available: boolean;
  conda_available: boolean;
  agents_detected: number;
  mirror: MirrorInfo;
  mirrors: MirrorInfo[];
  summary: {
    total: number;
    ready: number;
    missing: number;
    required_total: number;
    required_ready: number;
    required_missing: number;
  };
  items: DoctorItem[];
  bundles: BundleItem[];
  condarc: string;
};

type InstallResponse = {
  ok: boolean;
  item_id: string;
  label: string;
  mirror: string;
  mirror_name: string;
  command: string;
  exit_code: number | null;
  stdout: string;
  stderr: string;
  timed_out: boolean;
  duration_ms: number;
  task_id?: string;
};

export default function EnvDoctorPanel({
  notify,
  onRefreshMeta,
}: {
  notify: (text: string, type?: ToastItem["type"]) => void;
  onRefreshMeta: () => Promise<void>;
}) {
  const [mirror, setMirror] = useState("tuna");
  const [scan, setScan] = useState<ScanResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [installingId, setInstallingId] = useState("");
  const [lastInstall, setLastInstall] = useState<InstallResponse | null>(null);
  const [gateBlocked, setGateBlocked] = useState(false);
  const [onlyMissing, setOnlyMissing] = useState(false);

  async function runScan(targetMirror = mirror) {
    setLoading(true);
    try {
      const r = await api<ScanResponse>(`/api/envs/scan?mirror=${encodeURIComponent(targetMirror)}`);
      setScan(r);
    } catch (e: any) {
      notify("环境扫描失败：" + (e?.message || String(e)), "bad");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    runScan(mirror);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mirror]);

  async function installItem(itemId: string, label?: string) {
    setInstallingId(itemId);
    setGateBlocked(false);
    setLastInstall(null);
    notify(`正在通过国内镜像执行：${label || itemId}…`);
    try {
      const r = await post<InstallResponse>("/api/envs/install", { item_id: itemId, mirror });
      setLastInstall(r);
      if (r.ok) {
        notify(`完成：${r.label}（${(r.duration_ms / 1000).toFixed(1)}s）`, "ok");
      } else {
        notify(`安装失败（退出码 ${r.exit_code ?? "—"}），请查看下方日志`, "bad");
      }
      await runScan(mirror);
      await onRefreshMeta();
    } catch (e: any) {
      if (e instanceof ApiError && e.status === 403) {
        setGateBlocked(true);
        notify("一键安装需要开启本机执行门控（YCFS_ENABLE_LOCAL_EXECUTION=1）", "warn");
      } else {
        notify("安装失败：" + (e?.message || String(e)), "bad");
      }
    } finally {
      setInstallingId("");
    }
  }

  async function copyText(text: string, label: string) {
    try {
      await navigator.clipboard.writeText(text);
      notify(`已复制：${label}`, "ok");
    } catch {
      notify("复制失败，请手动选中复制", "warn");
    }
  }

  const summary = scan?.summary;
  const pct = summary && summary.total > 0 ? Math.round((summary.ready / summary.total) * 100) : 0;

  const groups = [
    { key: "runtime", title: "基础运行时与系统工具" },
    { key: "bio_python", title: "生信 Python 核心库" },
    { key: "bio_software", title: "生信专业软件（TBtools / Bioconda）" },
  ];

  return (
    <div>
      {gateBlocked && <ExecutionGate />}

      <div className="card">
        <div className="section-heading">
          <div>
            <h3>本机环境自动体检 & 中国镜像一键安装</h3>
            <div className="small muted">
              {scan ? `${scan.os} · Python: ${scan.python_executable} · 已发现 ${scan.agents_detected} 个 Agent CLI` : "正在扫描本机环境…"}
            </div>
          </div>
          <div className="row wrap">
            <label className="ctrl-label small" style={{ margin: 0 }}>
              中国镜像
              <select value={mirror} onChange={(e) => setMirror(e.target.value)} disabled={!!installingId}>
                {(scan?.mirrors || [
                  { id: "tuna", name: "清华大学 TUNA（推荐）" },
                  { id: "aliyun", name: "阿里云镜像" },
                  { id: "ustc", name: "中科大 USTC" },
                  { id: "bfsu", name: "北外 BFSU" },
                ]).map((m) => (
                  <option key={m.id} value={m.id}>{m.name}</option>
                ))}
              </select>
            </label>
            <label className="check-label small">
              <input type="checkbox" checked={onlyMissing} onChange={(e) => setOnlyMissing(e.target.checked)} />
              仅看缺失项
            </label>
            <button className="btn" onClick={() => runScan(mirror)} disabled={loading || !!installingId}>
              {loading ? "扫描中…" : "重新扫描本机"}
            </button>
          </div>
        </div>

        {summary && (
          <div className="doctor-progress-wrap">
            <div className="row wrap">
              <span className="chip ok">已就绪 {summary.ready} / {summary.total}</span>
              <span className={"chip " + (summary.missing > 0 ? "warn" : "ok")}>待补充 {summary.missing} 项</span>
              <span className={"chip " + (summary.required_missing > 0 ? "bad" : "ok")}>
                必备项 {summary.required_ready} / {summary.required_total}
              </span>
              {scan?.mirror && (
                <span className="small muted mono">PyPI: {scan.mirror.pypi}</span>
              )}
            </div>
            <div className="doctor-progress" aria-label={`环境就绪度 ${pct}%`}>
              <i style={{ width: `${pct}%` }} />
            </div>
          </div>
        )}

        {scan && (
          <>
            <div className="bundle-grid">
              {scan.bundles.map((b) => (
                <div key={b.id} className="bundle-card">
                  <b>{b.name}</b>
                  <div className="small muted">{b.desc}</div>
                  <div className="doctor-item-path" title={b.cmd_preview}>
                    {b.missing.length > 0 ? `缺失：${b.missing.join(", ")}` : b.cmd_preview}
                  </div>
                  <div className="row" style={{ marginTop: "auto", paddingTop: 4 }}>
                    <button
                      className="btn primary sm"
                      disabled={!b.can_run || !!installingId}
                      onClick={() => installItem(b.id, b.name)}
                    >
                      {installingId === b.id ? "安装中…" : b.can_run ? "⚡ 一键执行（国内镜像）" : "✓ 已满足"}
                    </button>
                  </div>
                </div>
              ))}
            </div>

            {lastInstall && (
              <div className="card" style={{ marginBottom: 16 }}>
                <div className="section-heading">
                  <div className="row">
                    <b>{lastInstall.label}</b>
                    <span className={"chip " + (lastInstall.ok ? "ok" : "bad")}>
                      {lastInstall.ok ? "安装成功" : `失败 (exit ${lastInstall.exit_code ?? "—"})`}
                    </span>
                    <span className="small muted">{(lastInstall.duration_ms / 1000).toFixed(1)}s</span>
                  </div>
                  <button className="btn sm" onClick={() => setLastInstall(null)}>收起日志</button>
                </div>
                <pre className="log-box" style={{ marginTop: 8 }}>
                  {`$ ${lastInstall.command}\n\n${lastInstall.stdout || ""}${lastInstall.stderr ? "\n[stderr]\n" + lastInstall.stderr : ""}`}
                </pre>
              </div>
            )}

            {groups.map((g) => {
              const list = scan.items.filter((x) => x.category === g.key && (!onlyMissing || !x.installed));
              if (list.length === 0) return null;
              return (
                <div key={g.key} style={{ marginBottom: 18 }}>
                  <div className="section-heading">
                    <h4>{g.title}</h4>
                    <span className="small muted">
                      {list.filter((x) => x.installed).length} / {list.length} 已就绪
                    </span>
                  </div>
                  <div className="doctor-grid">
                    {list.map((item) => (
                      <div key={item.id} className={"doctor-item " + (item.installed ? "ok" : "missing")}>
                        <div className="doctor-item-head">
                          <b>{item.name}</b>
                          <div className="row" style={{ gap: 4 }}>
                            {item.required && !item.installed && <span className="chip bad">必备</span>}
                            <span className={"chip " + (item.installed ? "ok" : "warn")}>
                              {item.installed ? "已满足" : "缺失"}
                            </span>
                          </div>
                        </div>
                        <div className="small muted">{item.desc}</div>
                        {item.version && <div className="doctor-item-path">版本：{item.version}</div>}
                        {item.path && <div className="doctor-item-path" title={item.path}>路径：{item.path}</div>}
                        {!item.installed && item.install_cmd_preview && (
                          <div className="doctor-item-path" title={item.install_cmd_preview}>
                            命令：{item.install_cmd_preview}
                          </div>
                        )}
                        {!item.installed && (
                          <div className="doctor-actions">
                            {item.can_auto_install && (
                              <button
                                className="btn primary sm"
                                disabled={!!installingId}
                                onClick={() => installItem(item.id, item.name)}
                              >
                                {installingId === item.id ? "安装中…" : "⚡ 一键安装"}
                              </button>
                            )}
                            {item.install_cmd_preview && (
                              <button
                                className="btn sm"
                                onClick={() => copyText(item.install_cmd_preview, item.name + " 安装命令")}
                              >
                                复制命令
                              </button>
                            )}
                            {item.mirror_download_url && (
                              <a
                                className="btn sm"
                                href={item.mirror_download_url}
                                target="_blank"
                                rel="noreferrer"
                              >
                                中国镜像页 ↗
                              </a>
                            )}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              );
            })}

            <details>
              <summary>查看中国镜像配置参考（.condarc / CRAN / Bioconductor / npm）</summary>
              <div className="two-col">
                <div>
                  <div className="section-heading">
                    <span className="small muted">~/.condarc（{scan.mirror.name} · 含 Bioconda）</span>
                    <button className="btn sm" onClick={() => copyText(scan.condarc, ".condarc 配置")}>复制 .condarc</button>
                  </div>
                  <pre className="log-box" style={{ marginTop: 4, minHeight: 120 }}>{scan.condarc}</pre>
                </div>
                <div>
                  <div className="section-heading">
                    <span className="small muted">常用科研中国镜像地址（{scan.mirror.name}）</span>
                  </div>
                  <div className="kv"><span>PyPI 镜像</span><b className="mono">{scan.mirror.pypi}</b></div>
                  <div className="kv"><span>Conda / Bioconda</span><b className="mono">{scan.mirror.conda_base}</b></div>
                  <div className="kv"><span>R CRAN 镜像</span><b className="mono">{scan.mirror.cran}</b></div>
                  <div className="kv"><span>Bioconductor</span><b className="mono">{scan.mirror.bioc}</b></div>
                  <div className="kv"><span>npm 镜像</span><b className="mono">{scan.mirror.npm}</b></div>
                </div>
              </div>
            </details>
          </>
        )}
      </div>
    </div>
  );
}
