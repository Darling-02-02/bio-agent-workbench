import type { ToastItem } from "../types";

export default function MoreView({ notify }: { notify: (text: string, type?: ToastItem["type"]) => void }) {
  const items = [
    { icon: "◍", title: "论坛", desc: "社区发帖与讨论（规划中）" },
    { icon: "☎", title: "语音通话", desc: "语音交互与通话（规划中）" },
    { icon: "▣", title: "内容市场", desc: "技能与教案分享（规划中）" },
    { icon: "⚙", title: "定时与自动流程", desc: "定时任务与报告生成（规划中）" },
  ];
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h2>更多模块</h2>
        </div>
      </div>
      <div className="card-grid">
        {items.map((x) => (
          <div key={x.title} className="card more-card">
            <div className="more-ico">{x.icon}</div>
            <h3>{x.title}</h3>
            <p className="muted">{x.desc}</p>
            <button className="btn sm" onClick={() => notify(x.title + "：规划中，暂未开放")}>查看状态</button>
          </div>
        ))}
      </div>
    </div>
  );
}
