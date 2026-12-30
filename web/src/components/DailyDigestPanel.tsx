import { useEffect, useState } from "react";
import { api, post, put } from "../api";
import type { DigestConfig, DigestIssue, DigestPaper, JournalGroup, ToastItem } from "../types";

type Props = {
  notify: (text: string, type?: ToastItem["type"]) => void;
  onSendToChat: (prompt: string) => void;
  onScanPaper?: (paper: DigestPaper) => void;
};

type Draft = {
  enabled: boolean;
  push_time: string;
  journal_groups: string[];
  keywords: string;
  max_items: number;
  days_back: number;
  wechat_mp_appid: string;
  wechat_thumb_media_id: string;
  webhook_type: string;
  auto_push_channel: string;
};

const EMPTY_DRAFT: Draft = {
  enabled: false,
  push_time: "08:30",
  journal_groups: [],
  keywords: "",
  max_items: 8,
  days_back: 14,
  wechat_mp_appid: "",
  wechat_thumb_media_id: "",
  webhook_type: "none",
  auto_push_channel: "none",
};

const WEBHOOK_OPTIONS: { id: string; label: string; targetLabel: string; placeholder: string }[] = [
  { id: "none", label: "不配置", targetLabel: "", placeholder: "" },
  { id: "pushplus", label: "PushPlus（直推个人微信）", targetLabel: "PushPlus Token", placeholder: "PushPlus 用户 Token" },
  { id: "serverchan", label: "Server酱", targetLabel: "Server酱 SendKey", placeholder: "sctp… / SCT…" },
  { id: "wecom", label: "企业微信机器人", targetLabel: "企业微信 Webhook URL", placeholder: "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=…" },
  { id: "feishu", label: "飞书机器人", targetLabel: "飞书 Webhook URL", placeholder: "https://open.feishu.cn/open-apis/bot/v2/hook/…" },
  { id: "dingtalk", label: "钉钉机器人", targetLabel: "钉钉 Webhook URL", placeholder: "https://oapi.dingtalk.com/robot/send?…" },
];

function tierMeta(tier: string) {
  const t = (tier || "").toLowerCase();
  if (t.includes("cns")) return { label: "CNS", cls: "tier-cns" };
  if (t.includes("nature")) return { label: "Nature子刊", cls: "tier-nature" };
  if (t.includes("bioinfo") || t.includes("genom") || t.includes("bio")) return { label: "生信顶刊", cls: "tier-bio" };
  if (t.includes("med") || t.includes("lancet") || t.includes("nejm") || t.includes("jama") || t.includes("bmj")) {
    return { label: "医学顶刊", cls: "tier-med" };
  }
  return tier ? { label: tier, cls: "" } : { label: "顶刊", cls: "" };
}

function paperHref(p: DigestPaper) {
  if (p.url) return p.url;
  if (p.doi) return `https://doi.org/${p.doi}`;
  if (p.pmid) return `https://pubmed.ncbi.nlm.nih.gov/${p.pmid}/`;
  return "";
}

function pushStatusMeta(status: string) {
  const s = (status || "").toLowerCase();
  if (!s || s === "none" || s === "pending" || s === "unsent") return { label: "", cls: "" };
  if (s.includes("fail") || s.includes("error")) return { label: "推送失败", cls: "bad" };
  if (s.includes("part")) return { label: "部分推送", cls: "warn" };
  if (s.includes("push") || s.includes("sent") || s.includes("成功") || s.includes("ok")) return { label: "已推送", cls: "ok" };
  return { label: status, cls: "" };
}

async function copyRichHtml(html: string): Promise<boolean> {
  try {
    const holder = document.createElement("div");
    holder.contentEditable = "true";
    holder.style.position = "fixed";
    holder.style.left = "-9999px";
    holder.style.top = "0";
    holder.innerHTML = html;
    document.body.appendChild(holder);
    const range = document.createRange();
    range.selectNodeContents(holder);
    const sel = window.getSelection();
    sel?.removeAllRanges();
    sel?.addRange(range);
    const ok = document.execCommand("copy");
    sel?.removeAllRanges();
    holder.remove();
    return ok;
  } catch {
    return false;
  }
}

export default function DailyDigestPanel({ notify, onSendToChat, onScanPaper }: Props) {
  const [config, setConfig] = useState<DigestConfig | null>(null);
  const [catalog, setCatalog] = useState<JournalGroup[]>([]);
  const [draft, setDraft] = useState<Draft>(EMPTY_DRAFT);
  const [wechatSecret, setWechatSecret] = useState("");
  const [webhookTarget, setWebhookTarget] = useState("");
  const [issues, setIssues] = useState<DigestIssue[]>([]);
  const [issueId, setIssueId] = useState("");
  const [busy, setBusy] = useState("");
  const [running, setRunning] = useState(false);

  const issue = issues.find((i) => i.id === issueId) || null;
  const webhookMeta = WEBHOOK_OPTIONS.find((o) => o.id === draft.webhook_type) || WEBHOOK_OPTIONS[0];

  async function loadConfig() {
    try {
      const r = await api<{ config: DigestConfig; journal_groups_catalog: JournalGroup[] }>("/api/literature/digest/config");
      const c = r.config;
      setConfig(c);
      setCatalog(r.journal_groups_catalog || []);
      setDraft({
        enabled: !!c.enabled,
        push_time: c.push_time || "08:30",
        journal_groups: c.journal_groups || [],
        keywords: c.keywords || "",
        max_items: c.max_items || 8,
        days_back: c.days_back || 14,
        wechat_mp_appid: c.wechat_mp_appid || "",
        wechat_thumb_media_id: c.wechat_thumb_media_id || "",
        webhook_type: c.webhook_type || "none",
        auto_push_channel: c.auto_push_channel || "none",
      });
    } catch (e: any) {
      notify("加载速递配置失败：" + (e?.message || String(e)), "bad");
    }
  }

  async function loadIssues() {
    try {
      const r = await api<{ issues: DigestIssue[] }>("/api/literature/digest/issues");
      const list = r.issues || [];
      setIssues(list);
      setIssueId((cur) => (list.some((i) => i.id === cur) ? cur : list[0]?.id || ""));
    } catch (e: any) {
      notify("加载速递历史失败：" + (e?.message || String(e)), "bad");
    }
  }

  useEffect(() => {
    void loadConfig();
    void loadIssues();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function toggleGroup(id: string) {
    setDraft((d) => ({
      ...d,
      journal_groups: d.journal_groups.includes(id)
        ? d.journal_groups.filter((x) => x !== id)
        : [...d.journal_groups, id],
    }));
  }

  async function saveConfig() {
    setBusy("config");
    try {
      const payload: Record<string, unknown> = {
        ...draft,
        max_items: Number(draft.max_items) || 8,
        days_back: Number(draft.days_back) || 14,
      };
      if (wechatSecret.trim()) payload.wechat_mp_secret = wechatSecret.trim();
      if (webhookTarget.trim()) payload.webhook_target = webhookTarget.trim();
      await put("/api/literature/digest/config", payload);
      setWechatSecret("");
      setWebhookTarget("");
      await loadConfig();
      notify("订阅配置已保存", "ok");
    } catch (e: any) {
      notify("保存失败：" + (e?.message || String(e)), "bad");
    } finally {
      setBusy("");
    }
  }

  async function runDigest() {
    setRunning(true);
    try {
      const r = await post<{ ok: boolean; issue: DigestIssue; push_result?: unknown }>("/api/literature/digest/run", {
        push: false,
      });
      setIssues((prev) => [r.issue, ...prev.filter((i) => i.id !== r.issue.id)]);
      setIssueId(r.issue.id);
      notify(`今日 Top 速递已生成：${r.issue.items?.length || 0} 篇`, "ok");
    } catch (e: any) {
      notify("拉取失败：" + (e?.message || String(e)), "bad");
    } finally {
      setRunning(false);
    }
  }

  async function pushIssue(channel: "wechat_mp" | "webhook") {
    if (!issue) return;
    setBusy("push:" + channel);
    try {
      const r = await post<{ ok: boolean; message: string; detail?: unknown }>(
        `/api/literature/digest/issues/${encodeURIComponent(issue.id)}/push`,
        { channel }
      );
      notify(r.message || (r.ok ? "推送成功" : "推送失败"), r.ok ? "ok" : "bad");
      await loadIssues();
    } catch (e: any) {
      notify("推送失败：" + (e?.message || String(e)), "bad");
    } finally {
      setBusy("");
    }
  }

  async function copyWechatHtml() {
    if (!issue) return;
    const html = issue.wechat_html || "";
    const plain = issue.markdown_body || "";
    if (!html && !plain) {
      notify("当前速递没有可复制的内容", "warn");
      return;
    }
    try {
      if (navigator.clipboard?.write && typeof ClipboardItem !== "undefined") {
        const item = new ClipboardItem({
          "text/html": new Blob([html], { type: "text/html" }),
          "text/plain": new Blob([plain], { type: "text/plain" }),
        });
        await navigator.clipboard.write([item]);
        notify("已复制公众号精排版，去公众号编辑器 Ctrl+V 粘贴", "ok");
        return;
      }
      throw new Error("ClipboardItem 不可用");
    } catch {
      const ok = await copyRichHtml(html || plain);
      notify(
        ok ? "已复制公众号精排版（兼容模式），去公众号编辑器 Ctrl+V 粘贴" : "复制失败，请改用「下载 Markdown」",
        ok ? "ok" : "warn"
      );
    }
  }

  function downloadMarkdown() {
    if (!issue) return;
    const blob = new Blob([issue.markdown_body || ""], { type: "text/markdown;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `top-journal-digest-${issue.issue_date || new Date().toISOString().slice(0, 10)}.md`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    notify("已下载今日 Top 速递 Markdown", "ok");
  }

  function sendPaperToChat(p: DigestPaper) {
    onSendToChat(
      `请帮我精读这篇 Top 期刊文献，并给出可借鉴的方法要点与复现路径：\n\n` +
        `- 标题：${p.title}\n` +
        `- 期刊/年份：${p.journal || "—"} (${p.year || "—"})\n` +
        (p.authors ? `- 作者：${p.authors}\n` : "") +
        (p.doi ? `- DOI：${p.doi}\n` : "") +
        (p.pmid ? `- PMID：${p.pmid}\n` : "") +
        (p.url ? `- 链接：${p.url}\n` : "") +
        (p.summary ? `\n速递要点：${p.summary}\n` : "") +
        (p.abstract ? `\n摘要：${p.abstract.slice(0, 2500)}` : "")
    );
  }

  function groupLabel(id: string) {
    return catalog.find((g) => g.id === id)?.label || id;
  }

  const statusMeta = pushStatusMeta(issue?.push_status || "");

  return (
    <div className="digest-panel">
      <div className="two-col">
        <div className="card">
          <div className="section-heading">
            <h3>每日 Top 订阅与公众号联动</h3>
            <span className={"chip " + (draft.enabled ? "ok" : "")}>{draft.enabled ? "定时拉取已启用" : "定时拉取未启用"}</span>
          </div>

          <label className="check-label digest-toggle">
            <input
              type="checkbox"
              checked={draft.enabled}
              onChange={(e) => setDraft({ ...draft, enabled: e.target.checked })}
            />
            启用每日定时拉取
          </label>

          <div className="form-grid" style={{ gap: 8 }}>
            <label>
              推送时间
              <input
                type="time"
                value={draft.push_time}
                onChange={(e) => setDraft({ ...draft, push_time: e.target.value })}
              />
            </label>
            <label>
              篇数
              <input
                type="number"
                min={1}
                max={30}
                value={draft.max_items}
                onChange={(e) => setDraft({ ...draft, max_items: Number(e.target.value) })}
              />
            </label>
            <label>
              回溯天数
              <input
                type="number"
                min={1}
                max={60}
                value={draft.days_back}
                onChange={(e) => setDraft({ ...draft, days_back: Number(e.target.value) })}
              />
            </label>
          </div>

          <div style={{ marginTop: 10 }}>
            <div className="digest-groups">
              {catalog.map((g) => {
                const on = draft.journal_groups.includes(g.id);
                return (
                  <label key={g.id} className={"digest-group" + (on ? " on" : "")} title={(g.journals || []).join(" · ")}>
                    <input type="checkbox" checked={on} onChange={() => toggleGroup(g.id)} />
                    <span>
                      <b>{g.label}</b>
                      <small className="muted">
                        {(g.journals || []).slice(0, 4).join(" · ")}
                        {(g.journals || []).length > 4 ? " …" : ""}
                      </small>
                    </span>
                  </label>
                );
              })}
              {!catalog.length && <div className="muted small">期刊分组加载中…</div>}
            </div>
          </div>

          <label style={{ marginTop: 10 }}>
            研究主题关键词
            <input
              value={draft.keywords}
              onChange={(e) => setDraft({ ...draft, keywords: e.target.value })}
              placeholder="如：single-cell, spatial transcriptomics, machine learning"
            />
          </label>

          <details className="digest-wechat">
            <summary>公众号草稿箱 / 微信推送配置</summary>
            <div className="small muted" style={{ marginBottom: 6 }}>公众号草稿箱</div>
            <label>
              AppID
              <input
                className="mono"
                value={draft.wechat_mp_appid}
                onChange={(e) => setDraft({ ...draft, wechat_mp_appid: e.target.value })}
                placeholder="wx…"
              />
            </label>
            <label>
              AppSecret
              <input
                type="password"
                autoComplete="new-password"
                value={wechatSecret}
                onChange={(e) => setWechatSecret(e.target.value)}
                placeholder={config?.wechat_mp_secret_set ? "已配置，留空保持不变" : "公众号 AppSecret"}
              />
            </label>
            <label>
              封面图 thumb_media_id
              <input
                className="mono"
                value={draft.wechat_thumb_media_id}
                onChange={(e) => setDraft({ ...draft, wechat_thumb_media_id: e.target.value })}
                placeholder="永久素材 media_id（可选）"
              />
            </label>

            <div className="divider" style={{ margin: "10px 0" }} />
            <div className="small muted" style={{ marginBottom: 6 }}>个人微信 / 群推送</div>
            <label>
              推送通道
              <select
                value={draft.webhook_type}
                onChange={(e) => setDraft({ ...draft, webhook_type: e.target.value })}
              >
                {WEBHOOK_OPTIONS.map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.label}
                  </option>
                ))}
              </select>
            </label>
            {draft.webhook_type !== "none" && (
              <label>
                {webhookMeta.targetLabel}
                <input
                  className="mono"
                  type="password"
                  autoComplete="off"
                  value={webhookTarget}
                  onChange={(e) => setWebhookTarget(e.target.value)}
                  placeholder={config?.webhook_target_set ? "已配置，留空保持不变" : webhookMeta.placeholder}
                />
              </label>
            )}
            <label>
              自动推送渠道
              <select
                value={draft.auto_push_channel}
                onChange={(e) => setDraft({ ...draft, auto_push_channel: e.target.value })}
              >
                <option value="none">仅拉取，不自动推送</option>
                <option value="wechat_mp">推入公众号草稿箱</option>
                <option value="webhook">推送到微信 / 飞书 Webhook</option>
              </select>
            </label>
          </details>

          <div className="row wrap" style={{ marginTop: 12 }}>
            <button type="button" className="btn primary" disabled={busy === "config"} onClick={() => void saveConfig()}>
              {busy === "config" ? "保存中…" : "保存订阅配置"}
            </button>
            <button type="button" className="btn sm" disabled={busy === "config"} onClick={() => void loadConfig()}>
              重新读取
            </button>
          </div>
        </div>

        <div className="card">
          <div className="section-heading">
            <h3>今日 Top 文献速递</h3>
            {issue && statusMeta.label && <span className={"chip " + statusMeta.cls}>{statusMeta.label}</span>}
          </div>

          <div className="row wrap" style={{ marginBottom: 10 }}>
            <button type="button" className="btn primary" disabled={running} onClick={() => void runDigest()}>
              {running ? "拉取今日 Top 中…" : "立即拉取今日 Top"}
            </button>
            {issues.length > 0 && (
              <select
                aria-label="速递日期"
                value={issueId}
                onChange={(e) => setIssueId(e.target.value)}
                style={{ width: "auto" }}
              >
                {issues.map((i) => (
                  <option key={i.id} value={i.id}>
                    {i.issue_date}
                    {i.title ? " · " + i.title : ""}
                  </option>
                ))}
              </select>
            )}
            <button type="button" className="btn" disabled={!issue} onClick={() => void copyWechatHtml()}>
              📋 复制公众号精排版
            </button>
            <button
              type="button"
              className="btn"
              disabled={!issue || !!busy}
              onClick={() => void pushIssue("wechat_mp")}
            >
              {busy === "push:wechat_mp" ? "推入中…" : "推入公众号草稿箱"}
            </button>
            <button
              type="button"
              className="btn"
              disabled={!issue || !!busy}
              onClick={() => void pushIssue("webhook")}
            >
              {busy === "push:webhook" ? "推送中…" : "推送到微信/飞书"}
            </button>
            <button type="button" className="btn" disabled={!issue} onClick={downloadMarkdown}>
              下载 Markdown
            </button>
          </div>

          {!issue && (
            <div className="empty">暂无速递。</div>
          )}

          {issue && (
            <>
              <div className="digest-issue-head">
                <div>
                  <b>{issue.title || `${issue.issue_date} Top 速递`}</b>
                  <div className="muted small">
                    {issue.issue_date}
                    {issue.keywords ? ` · ${issue.keywords}` : ""} · {issue.items?.length || 0} 篇
                  </div>
                </div>
                <div className="row wrap">
                  {(issue.groups || []).map((g) => (
                    <span className="chip" key={g}>
                      {groupLabel(g)}
                    </span>
                  ))}
                </div>
              </div>

              <div className="digest-list">
                {(issue.items || []).map((p, idx) => {
                  const href = paperHref(p);
                  const tm = tierMeta(p.tier);
                  return (
                    <article className="digest-paper" key={`${p.pmid || p.doi || idx}-${idx}`}>
                      <div className="digest-paper-head">
                        <span className={"chip " + tm.cls}>{tm.label}</span>
                        {p.journal && <span className="digest-journal">{p.journal}</span>}
                        {p.year && <span className="muted small">{p.year}</span>}
                        {p.pmid && <span className="muted small mono">PMID {p.pmid}</span>}
                      </div>
                      <div className="digest-paper-title">
                        {href ? (
                          <a href={href} target="_blank" rel="noreferrer">
                            {p.title || "（无标题）"}
                          </a>
                        ) : (
                          p.title || "（无标题）"
                        )}
                      </div>
                      {p.authors && <div className="muted small">{p.authors}</div>}
                      {p.summary && <p className="digest-paper-summary">{p.summary}</p>}
                      <div className="row wrap" style={{ marginTop: 8 }}>
                        <button type="button" className="btn sm" onClick={() => sendPaperToChat(p)}>
                          💬 送入对话精读
                        </button>
                        {onScanPaper && (
                          <button type="button" className="btn sm" onClick={() => onScanPaper(p)}>
                            💣 扫雷核查
                          </button>
                        )}
                        {p.doi && (
                          <a className="btn sm" href={`https://doi.org/${p.doi}`} target="_blank" rel="noreferrer">
                            DOI ↗
                          </a>
                        )}
                        {href && (
                          <a className="btn sm" href={href} target="_blank" rel="noreferrer">
                            原文 ↗
                          </a>
                        )}
                      </div>
                    </article>
                  );
                })}
                {!(issue.items || []).length && <div className="empty">本期没有符合条件的 Top 文献。</div>}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
