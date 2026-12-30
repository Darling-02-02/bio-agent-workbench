import { useMemo, useState } from "react";

type TreeNode = {
  name: string;
  length: number;
  children: TreeNode[];
  x?: number;
  y?: number;
  angle?: number;
  depth?: number;
};

const DEFAULT_NEWICK =
  "(((Human:0.12,Chimp:0.11):0.18,Mouse:0.35):0.25,((Zebrafish:0.42,Salmon:0.38):0.22,(Arabidopsis:0.65,Rice:0.58):0.30):0.18);";

const DEFAULT_GROUPS = `Human,Mammal,#0ea5e9
Chimp,Mammal,#0ea5e9
Mouse,Mammal,#38bdf8
Zebrafish,Fish,#10b981
Salmon,Fish,#34d399
Arabidopsis,Plant,#f59e0b
Rice,Plant,#fbbf24`;

function parseNewick(input: string): TreeNode {
  const s = input.trim().replace(/;+$/, "");
  let i = 0;

  function readToken(): string {
    const start = i;
    while (i < s.length && ![",", "(", ")", ":"].includes(s[i])) i++;
    return s.slice(start, i).trim();
  }

  function parseSubtree(): TreeNode {
    const node: TreeNode = { name: "", length: 0.1, children: [] };
    if (s[i] === "(") {
      i++; // (
      while (i < s.length) {
        node.children.push(parseSubtree());
        if (s[i] === ",") {
          i++;
          continue;
        }
        if (s[i] === ")") {
          i++;
          break;
        }
      }
    }
    node.name = readToken();
    if (s[i] === ":") {
      i++;
      const num = parseFloat(readToken());
      if (Number.isFinite(num) && num >= 0) node.length = Math.max(0.01, num);
    }
    return node;
  }

  return parseSubtree();
}

function getLeaves(root: TreeNode): TreeNode[] {
  if (!root.children.length) return [root];
  return root.children.flatMap(getLeaves);
}

function computeLayout(root: TreeNode, layout: "rect" | "circle", useLengths: boolean) {
  const leaves = getLeaves(root);
  const leafIndex = new Map<TreeNode, number>();
  leaves.forEach((lf, idx) => leafIndex.set(lf, idx));

  let maxDepth = 0;
  function setDepth(n: TreeNode, d: number) {
    const step = useLengths ? n.length : 1;
    n.depth = d === 0 && n.children.length ? 0 : d + step;
    if (n.depth > maxDepth) maxDepth = n.depth;
    n.children.forEach((c) => setDepth(c, n.depth || 0));
  }
  setDepth(root, 0);
  if (maxDepth <= 0) maxDepth = 1;

  function assignY(n: TreeNode): number {
    if (!n.children.length) {
      const idx = leafIndex.get(n) || 0;
      n.y = idx;
      return idx;
    }
    const ys = n.children.map(assignY);
    n.y = ys.reduce((a, b) => a + b, 0) / ys.length;
    return n.y;
  }
  assignY(root);

  const count = Math.max(1, leaves.length);
  const nodes: TreeNode[] = [];
  const edges: { from: TreeNode; to: TreeNode }[] = [];

  function walk(n: TreeNode) {
    nodes.push(n);
    n.x = (n.depth || 0) / maxDepth;
    if (layout === "circle") {
      n.angle = ((n.y || 0) / count) * Math.PI * 2 - Math.PI / 2;
    }
    n.children.forEach((c) => {
      edges.push({ from: n, to: c });
      walk(c);
    });
  }
  walk(root);
  return { leaves, nodes, edges, count };
}

function downloadText(filename: string, content: string, mime = "text/plain;charset=utf-8") {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export default function ItolTreePanel({
  onSendToChat,
  notify,
}: {
  onSendToChat: (prompt: string) => void;
  notify: (msg: string, type?: "info" | "ok" | "warn" | "bad") => void;
}) {
  const [newick, setNewick] = useState(DEFAULT_NEWICK);
  const [groupsText, setGroupsText] = useState(DEFAULT_GROUPS);
  const [layout, setLayout] = useState<"rect" | "circle">("rect");
  const [useLengths, setUseLengths] = useState(true);
  const [showLengths, setShowLengths] = useState(false);
  const [branchColor, setBranchColor] = useState("#334155");
  const [strokeWidth, setStrokeWidth] = useState(2.2);
  const [fontSize, setFontSize] = useState(13);
  const [bgDark, setBgDark] = useState(false);

  const groupMap = useMemo(() => {
    const map = new Map<string, { group: string; color: string }>();
    groupsText.split(/\r?\n/).forEach((line) => {
      const parts = line.split(",").map((s) => s.trim());
      if (parts.length >= 3 && parts[0]) {
        map.set(parts[0], { group: parts[1], color: parts[2] });
      }
    });
    return map;
  }, [groupsText]);

  const parsed = useMemo(() => {
    try {
      const root = parseNewick(newick);
      const leaves = getLeaves(root);
      if (!leaves.length) return { error: "未识别到叶节点", layout: null };
      return { error: "", layout: computeLayout(root, layout, useLengths) };
    } catch {
      return { error: "Newick 格式有误，请检查括号与分号", layout: null };
    }
  }, [newick, layout, useLengths]);

  function buildItolDataset(): string {
    const legendGroups = Array.from(new Set(Array.from(groupMap.values()).map((v) => v.group)));
    const legendColors = legendGroups.map((g) => Array.from(groupMap.values()).find((v) => v.group === g)?.color || "#0ea5e9");
    const lines = [
      "DATASET_COLORSTRIP",
      "SEPARATOR COMMA",
      "DATASET_LABEL,Group",
      "COLOR,#0ea5e9",
      `LEGEND_TITLE,Clade Groups`,
      `LEGEND_SHAPES,${legendGroups.map(() => "1").join(",")}`,
      `LEGEND_COLORS,${legendColors.join(",")}`,
      `LEGEND_LABELS,${legendGroups.join(",")}`,
      "DATA",
    ];
    groupMap.forEach((val, leaf) => {
      lines.push(`${leaf},${val.color},${val.group}`);
    });
    return lines.join("\n") + "\n";
  }

  function exportSvg() {
    const el = document.getElementById("itol-preview-svg");
    if (!el) return;
    downloadText("phylogenetic_tree_editable.svg", el.outerHTML, "image/svg+xml;charset=utf-8");
    notify("已导出可编辑矢量 SVG", "ok");
  }

  const fgText = bgDark ? "#e2e8f0" : "#0f172a";
  const fgBranch = bgDark && branchColor === "#334155" ? "#94a3b8" : branchColor;
  const W = 680;
  const H = 390;

  return (
    <div className="card">
      <div className="row wrap" style={{ justifyContent: "space-between", marginBottom: 10 }}>
        <div className="row wrap">
          <b>🌳 iTOL 进化树工作台</b>
          <span className="chip">标准 Newick / iTOL 注释联动</span>
        </div>
        <div className="row wrap">
          <a className="btn sm" href="https://itol.embl.de/" target="_blank" rel="noreferrer">
            打开 iTOL 官网 ↗
          </a>
          <button
            type="button"
            className="btn sm"
            onClick={() => {
              downloadText("tree.nwk", newick.trim().endsWith(";") ? newick.trim() : `${newick.trim()};`);
              downloadText("itol_colorstrip.txt", buildItolDataset());
              notify("已下载 tree.nwk 与 itol_colorstrip.txt，直接拖进 iTOL 即可", "ok");
            }}
          >
            导出 iTOL 标准包
          </button>
          <button type="button" className="btn sm primary" onClick={exportSvg}>
            导出可编辑 SVG
          </button>
        </div>
      </div>

      <div className="two-col" style={{ gap: 14 }}>
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          <label className="small">
            Newick 进化树数据（支持粘贴 / 实时修改）
            <textarea
              rows={4}
              value={newick}
              onChange={(e) => setNewick(e.target.value)}
              style={{ fontFamily: "var(--mono)", fontSize: 12 }}
            />
          </label>
          <label className="small">
            分组与配色表（每行：叶节点,分组名,颜色）
            <textarea
              rows={6}
              value={groupsText}
              onChange={(e) => setGroupsText(e.target.value)}
              style={{ fontFamily: "var(--mono)", fontSize: 12 }}
            />
          </label>
          <div className="row wrap" style={{ gap: 10 }}>
            <label className="small" style={{ marginBottom: 0 }}>
              布局
              <select value={layout} onChange={(e) => setLayout(e.target.value as "rect" | "circle")}>
                <option value="rect">矩形进化树 (Rectangular)</option>
                <option value="circle">环形进化树 (Circular)</option>
              </select>
            </label>
            <label className="small" style={{ marginBottom: 0 }}>
              枝色
              <input type="color" value={branchColor} onChange={(e) => setBranchColor(e.target.value)} />
            </label>
            <label className="small" style={{ marginBottom: 0 }}>
              线宽 {strokeWidth.toFixed(1)}
              <input type="range" min={1} max={5} step={0.2} value={strokeWidth} onChange={(e) => setStrokeWidth(Number(e.target.value))} />
            </label>
            <label className="small" style={{ marginBottom: 0 }}>
              字号 {fontSize}px
              <input type="range" min={9} max={20} step={1} value={fontSize} onChange={(e) => setFontSize(Number(e.target.value))} />
            </label>
          </div>
          <div className="row wrap" style={{ gap: 12 }}>
            <label className="check-label small">
              <input type="checkbox" checked={useLengths} onChange={(e) => setUseLengths(e.target.checked)} />
              按真实枝长绘制
            </label>
            <label className="check-label small">
              <input type="checkbox" checked={showLengths} onChange={(e) => setShowLengths(e.target.checked)} />
              显示枝长数值
            </label>
            <label className="check-label small">
              <input type="checkbox" checked={bgDark} onChange={(e) => setBgDark(e.target.checked)} />
              暗色背景预览
            </label>
          </div>
          <button
            type="button"
            className="btn sm"
            onClick={() =>
              onSendToChat(
                `请用 R (ggtree / ape) 或 Python (Bio.Phylo / matplotlib) 基于以下 Newick 进化树和分组配色生成 300 dpi PNG + 可编辑 SVG 顶刊进化树（布局：${layout === "circle" ? "环形 Circular" : "矩形 Rectangular"}，线宽 ${strokeWidth}，字号 ${fontSize}），同时在工作区保存 tree.nwk 与可拖入 https://itol.embl.de/ 的 DATASET_COLORSTRIP.txt：\n\nNewick:\n${newick}\n\n分组配色:\n${groupsText}`
              )
            }
          >
            🚀 发给 Agent 生成 300 dpi 顶刊进化树
          </button>
        </div>

        <div
          style={{
            border: "1px solid var(--line2)",
            borderRadius: 10,
            background: bgDark ? "#081221" : "#ffffff",
            padding: 8,
            minHeight: 390,
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
          }}
        >
          {parsed.error || !parsed.layout ? (
            <span className="muted">{parsed.error || "暂无进化树数据"}</span>
          ) : (
            <svg
              id="itol-preview-svg"
              xmlns="http://www.w3.org/2000/svg"
              viewBox={`0 0 ${W} ${H}`}
              width="100%"
              height="390"
              style={{ background: bgDark ? "#081221" : "#ffffff" }}
            >
              {layout === "rect"
                ? (() => {
                    const padL = 36;
                    const padR = 175;
                    const padY = 38;
                    const plotW = W - padL - padR;
                    const plotH = H - padY * 2;
                    const sx = (x = 0) => padL + x * plotW;
                    const sy = (y = 0) => padY + (parsed.layout!.count <= 1 ? plotH / 2 : (y / (parsed.layout!.count - 1)) * plotH);
                    return (
                      <g>
                        {parsed.layout!.edges.map((e, idx) => {
                          const x1 = sx(e.from.x);
                          const y1 = sy(e.from.y);
                          const x2 = sx(e.to.x);
                          const y2 = sy(e.to.y);
                          const col = groupMap.get(e.to.name)?.color || fgBranch;
                          return (
                            <g key={idx}>
                              <path
                                d={`M ${x1} ${y1} L ${x1} ${y2} L ${x2} ${y2}`}
                                fill="none"
                                stroke={col}
                                strokeWidth={strokeWidth}
                                strokeLinecap="round"
                                strokeLinejoin="round"
                              />
                              {showLengths && (
                                <text x={(x1 + x2) / 2} y={y2 - 5} fontSize={Math.max(9, fontSize - 3)} fill={fgText} opacity={0.7} textAnchor="middle">
                                  {e.to.length.toFixed(2)}
                                </text>
                              )}
                            </g>
                          );
                        })}
                        {parsed.layout!.leaves.map((lf, idx) => {
                          const lx = sx(lf.x);
                          const ly = sy(lf.y);
                          const info = groupMap.get(lf.name);
                          return (
                            <g key={idx}>
                              {info && <rect x={lx + 10} y={ly - 7} width={14} height={14} rx={3} fill={info.color} />}
                              <text x={lx + (info ? 30 : 12)} y={ly + fontSize * 0.35} fontSize={fontSize} fontWeight={600} fill={fgText}>
                                {lf.name}
                                {info ? ` (${info.group})` : ""}
                              </text>
                            </g>
                          );
                        })}
                      </g>
                    );
                  })()
                : (() => {
                    const cx = W / 2;
                    const cy = H / 2;
                    const R = 115;
                    const pt = (r: number, ang: number) => ({
                      x: cx + r * Math.cos(ang),
                      y: cy + r * Math.sin(ang),
                    });
                    return (
                      <g>
                        {parsed.layout!.edges.map((e, idx) => {
                          const r1 = (e.from.x || 0) * R;
                          const r2 = (e.to.x || 0) * R;
                          const a1 = e.from.angle || 0;
                          const a2 = e.to.angle || 0;
                          const p1 = pt(r1, a1);
                          const pMid = pt(r1, a2);
                          const p2 = pt(r2, a2);
                          const col = groupMap.get(e.to.name)?.color || fgBranch;
                          const sweep = a2 > a1 ? 1 : 0;
                          const d = `M ${p1.x} ${p1.y} A ${r1} ${r1} 0 0 ${sweep} ${pMid.x} ${pMid.y} L ${p2.x} ${p2.y}`;
                          return <path key={idx} d={d} fill="none" stroke={col} strokeWidth={strokeWidth} strokeLinecap="round" />;
                        })}
                        {parsed.layout!.leaves.map((lf, idx) => {
                          const ang = lf.angle || 0;
                          const pDot = pt(R + 10, ang);
                          const pTxt = pt(R + 24, ang);
                          const deg = (ang * 180) / Math.PI;
                          const flip = Math.cos(ang) < 0;
                          const info = groupMap.get(lf.name);
                          return (
                            <g key={idx}>
                              {info && <circle cx={pDot.x} cy={pDot.y} r={5} fill={info.color} />}
                              <text
                                x={pTxt.x}
                                y={pTxt.y}
                                fontSize={fontSize}
                                fontWeight={600}
                                fill={fgText}
                                textAnchor={flip ? "end" : "start"}
                                dominantBaseline="middle"
                                transform={`rotate(${flip ? deg + 180 : deg} ${pTxt.x} ${pTxt.y})`}
                              >
                                {lf.name}
                              </text>
                            </g>
                          );
                        })}
                      </g>
                    );
                  })()}
            </svg>
          )}
        </div>
      </div>
    </div>
  );
}
