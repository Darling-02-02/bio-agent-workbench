export type BioPlotTemplate = {
  id: string;
  title: string;
  category: string;
  language: "python" | "r";
  summary: string;
  tutorial: string[];
  code: string;
  previewImage: string;
};

export function buildTemplateGuidedPrompt(tpl: BioPlotTemplate): string {
  return [
    `我要使用生信出图模板：**${tpl.title}**（类别：${tpl.category} · 默认语言：${tpl.language === "r" ? "R" : "Python"}）。`,
    "",
    "### 标准交互 SOP（禁止黑盒直接出图）",
    "在运行代码前，请**先简洁列出以下 3 个确认项让我选择**（不要一次性输出大段废话）：",
    "1. **数据在哪里**：请提示我将数据表上传到当前工作区 `uploads/` 目录（或填写工作区相对路径），还是先用模板自带的演示数据跑通流程？",
    `2. **编程语言与生信包**：保持默认 **${tpl.language === "r" ? "R" : "Python"}**，还是切换为另一种语言？将使用哪些核心生信包/绘图库？`,
    "3. **关键阈值与输出格式**：请列出本图涉及的核心阈值/参数（例如差异阈值 `|log2FC|`、`padj`、相关性方法、配色方案），确认是否同时导出 **300 dpi PNG + 可编辑 SVG**？",
    "",
    "### 确认并执行后，请在回复中附简洁的「论文 Methods 溯源卡」",
    "- 编程语言与版本",
    "- 调用的生信包/库及版本",
    "- 实际使用的阈值与统计参数（可直接写进论文/毕设）",
    "- 执行的代码文件路径与输出图表路径（PNG + SVG），并用 `![效果图](results/...)` 在对话中直出",
  ].join("\n");
}

export function buildRefPlotCodePrompt(opts: {
  relPath: string;
  rawUrl?: string;
  language?: "python" | "r";
  dataFile?: string;
  note?: string;
}): string {
  const languageHint = opts.language ? `当前语言意向：${opts.language === "r" ? "R" : "Python"}，仍需确认。` : "尚未选择语言，请让我选择 Python 或 R。";
  const imgLine = opts.rawUrl ? `\n\n![用户参考图](${opts.rawUrl})` : "";
  const dataLine = opts.dataFile?.trim()
    ? `- 实际数据文件：\`${opts.dataFile.trim()}\`（先确认路径与列映射，再读取绘图）`
    : "- 实际数据文件：暂未指定，请先询问数据路径或上传文件；只有我明确同意后才使用标记清楚的模拟数据。";
  const extraLine = opts.note?.trim() ? `\n- 额外复现要求：${opts.note.trim()}` : "";
  return [
    `请参考我上传的生信图表（工作区相对路径：\`${opts.relPath}\`），在确认以下选项后编写可复现的生信绘图代码，1:1 复现其图表类型、版面布局、坐标轴刻度、统计检验标注、配色方案与图例样式。${imgLine}`,
    "",
    "### 第一步：先交互确认（收到我的回答前不要写代码或执行）",
    `- **语言与包**：${languageHint} 简洁说明 Python / R 对应的核心包，让我选择。`,
    "- **数据与阈值**：确认数据路径、列映射、统计检验、显著性阈值及多重校正方法；无法从图中确定的参数请询问，不要猜测。",
    "- **配色与输出**：确认沿用参考图配色或自定义颜色，以及 300 dpi PNG + 可编辑 SVG。",
    "",
    "### 第二步：确认后锁定参考图的精确视觉规格",
    "- 逐项写出：画布长宽比与留白、子图网格与对齐方式、每个元素的十六进制配色、坐标轴范围/刻度/方向、边框与脊线（上/右脊线是否去除）、字体族与字号层级、标题/轴标签/图例/注释的精确措辞与位置、点/线/柱的粗细与透明度。",
    "- 严格忠实于参考图：不添加参考图中不存在的装饰、图标、渐变或额外说明文字；参考图没有标题、副标题或页脚时，复现结果也必须没有。",
    "",
    "### 硬性要求（必须严格遵守）",
    "1. **必须纯代码实现，严禁 AI 生图**：严禁调用任何文生图/图生图模型、画图工具或直接复制原参考图；必须通过可重复执行的真实代码渲染出图。",
    dataLine + extraLine,
    "2. **图内零冗余文字（Anti-AI 风格）**：画布内不放 Source 页脚、不放冗长多行副标题、不放方框解释性标注、不在每个柱/点上重复标注数值；不使用默认 matplotlib viridis / rainbow / jet 色板；纯白背景，去除上/右脊线，留白充足，文字与图例不得重叠，保持高数据墨水比。",
    "3. **高分辨率与矢量双导出**：将生成的图表保存到当前工作区 `results/reproduced_plot.png`（300 dpi）和 `results/reproduced_plot.svg`（可编辑矢量图）。",
    "4. **先读图拆解再给完整代码**：先简要拆解参考图的视觉元素与数据映射关系，在用户确认后输出完整可运行脚本并执行生成图片，并用 `![代码复现效果图](results/reproduced_plot.png)` 在对话中直出结果图。",
    "5. **Methods 溯源卡**：执行后简洁列出语言与包版本、实际阈值和统计方法、脚本与 PNG/SVG 输出路径。",
  ].join("\n");
}

const RAW_BIO_PLOT_TEMPLATES: Omit<BioPlotTemplate, "previewImage">[] = [
  {
    id: "volcano",
    title: "火山图（Volcano Plot · 差异表达 DEG）",
    category: "差异表达",
    language: "python",
    summary: "展示 log2FC 与 -log10(padj)，自动标注 Top 显著上下调基因，同时导出 300 dpi PNG、SVG 矢量图及筛选基因表。",
    tutorial: [
      "适用场景：Bulk RNA-seq / 蛋白组 / 代谢组差异分析结果可视化（DESeq2 / edgeR / limma）。",
      "替换自己的数据：把工作区中的差异表（需含 gene、log2FoldChange、padj 三列）路径填到 DATA_FILE 变量即可；不填则自动生成演示数据直接出图。",
      "规范提示：阈值常用 |log2FC| >= 1 且 padj <= 0.05（BH-FDR 校正），padj=0 时自动截断防 log10 溢出。",
    ],
    code: `import os
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

os.makedirs("results", exist_ok=True)
plt.rcParams["font.sans-serif"] = ["SimHei", "Microsoft YaHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

# === 1. 读取数据（改为你工作区里的 CSV/TSV，如 "uploads/deseq2_res.tsv"）===
DATA_FILE = ""  # 留空自动生成演示数据
FC_CUTOFF, PADJ_CUTOFF = 1.0, 0.05

if DATA_FILE and os.path.exists(DATA_FILE):
    sep = "\\t" if DATA_FILE.endswith((".tsv", ".txt")) else ","
    df = pd.read_csv(DATA_FILE, sep=sep)
else:
    rng = np.random.default_rng(42)
    n = 2500
    lfc = rng.normal(0, 1.35, n)
    p = 10 ** (-np.abs(lfc) * rng.uniform(0.6, 2.2, n) - rng.uniform(0, 1.2, n))
    df = pd.DataFrame({
        "gene": [f"GENE{i}" for i in range(n)],
        "log2FoldChange": lfc,
        "padj": np.clip(p, 1e-30, 1.0),
    })
    for idx, g in enumerate(["TP53", "MYC", "EGFR", "CDK1", "CCNB1", "BRCA1", "CDKN1A", "BAX"]):
        df.loc[idx, "gene"] = g
        df.loc[idx, "log2FoldChange"] = (3.6 - idx * 0.25) if idx < 4 else (-3.4 + (idx - 4) * 0.25)
        df.loc[idx, "padj"] = 10 ** (-12 + idx * 0.7)

df = df.dropna(subset=["log2FoldChange", "padj"]).copy()
df["neg_log10_padj"] = -np.log10(np.clip(df["padj"].astype(float), 1e-300, 1.0))
df["group"] = "NS"
df.loc[(df["log2FoldChange"] >= FC_CUTOFF) & (df["padj"] <= PADJ_CUTOFF), "group"] = "Up"
df.loc[(df["log2FoldChange"] <= -FC_CUTOFF) & (df["padj"] <= PADJ_CUTOFF), "group"] = "Down"

counts = df["group"].value_counts().to_dict()
print(f"Total={len(df)} | Up={counts.get('Up',0)} | Down={counts.get('Down',0)} | NS={counts.get('NS',0)}")

# === 2. 出版级火山图绘制 ===
fig, ax = plt.subplots(figsize=(7.2, 5.6), dpi=300)
palette = {"Down": "#2563eb", "NS": "#cbd5e1", "Up": "#e11d48"}
for grp, alpha, size in [("NS", 0.5, 10), ("Down", 0.85, 18), ("Up", 0.85, 18)]:
    sub = df[df["group"] == grp]
    ax.scatter(sub["log2FoldChange"], sub["neg_log10_padj"], c=palette[grp], s=size, alpha=alpha, edgecolors="none",
               label=f"{grp} (n={len(sub)})")

ax.axvline(FC_CUTOFF, color="#64748b", ls="--", lw=1)
ax.axvline(-FC_CUTOFF, color="#64748b", ls="--", lw=1)
ax.axhline(-np.log10(PADJ_CUTOFF), color="#64748b", ls="--", lw=1)

top_up = df[df["group"] == "Up"].nlargest(5, "neg_log10_padj")
top_dn = df[df["group"] == "Down"].nlargest(5, "neg_log10_padj")
for _, r in pd.concat([top_up, top_dn]).iterrows():
    ax.annotate(str(r["gene"]), (r["log2FoldChange"], r["neg_log10_padj"]),
                xytext=(4, 4), textcoords="offset points", fontsize=8, fontweight="bold")

ax.set_xlabel("log2(Fold Change)", fontsize=11)
ax.set_ylabel("-log10(adjusted p-value)", fontsize=11)
ax.set_title("Differential Expression Volcano Plot", fontsize=13, fontweight="bold")
ax.spines[["top", "right"]].set_visible(False)
ax.legend(frameon=False, loc="upper right")
plt.tight_layout()
fig.savefig("results/volcano_plot.png", dpi=300)
fig.savefig("results/volcano_plot.svg")
df[df["group"] != "NS"].sort_values("padj").to_csv("results/deg_significant.tsv", sep="\\t", index=False)
print("Saved: results/volcano_plot.png, results/volcano_plot.svg, results/deg_significant.tsv")
`,
  },
  {
    id: "heatmap",
    title: "聚类热图（Clustered Heatmap · Z-score）",
    category: "差异表达",
    language: "python",
    summary: "对基因表达矩阵做行 Z-score 标准化与层次聚类，并叠加样本分组色条，输出出版级热图。",
    tutorial: [
      "适用场景：展示 Top 差异基因或通路基因集在不同样本组间的表达模式。",
      "替换自己的数据：准备行=基因、列=样本的表达矩阵（TPM/FPKM/VST），将 MATRIX_FILE 指向该文件。",
      "规范提示：跨基因比较务必按行做 Z-score（均值 0、方差 1），并用 clip(-2.5, 2.5) 防止极端离群值压扁颜色梯度。",
    ],
    code: `import os
import numpy as np
import pandas as pd
from scipy.cluster.hierarchy import linkage, leaves_list
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

os.makedirs("results", exist_ok=True)
rng = np.random.default_rng(7)
genes = [f"Gene_{i:02d}" for i in range(1, 31)]
samples = [f"Ctrl_{i}" for i in range(1, 7)] + [f"Treat_{i}" for i in range(1, 7)]
mat = rng.normal(6.0, 0.8, size=(len(genes), len(samples)))
mat[:15, 6:] += rng.uniform(1.8, 3.0, size=(15, 6))
mat[15:, 6:] -= rng.uniform(1.5, 2.6, size=(15, 6))
df = pd.DataFrame(mat, index=genes, columns=samples)

# 行 Z-score 标准化 + 层次聚类排序
z = df.sub(df.mean(axis=1), axis=0).div(df.std(axis=1).replace(0, 1), axis=0).clip(-2.5, 2.5)
row_ord = leaves_list(linkage(z.values, method="ward"))
col_ord = leaves_list(linkage(z.values.T, method="ward"))
z = z.iloc[row_ord, col_ord]

fig = plt.figure(figsize=(8.0, 7.2), dpi=300)
gs = fig.add_gridspec(2, 2, height_ratios=[0.5, 10], width_ratios=[18, 0.8], hspace=0.04, wspace=0.06)
ax_bar = fig.add_subplot(gs[0, 0])
ax_hm = fig.add_subplot(gs[1, 0])
ax_cb = fig.add_subplot(gs[1, 1])

grp_colors = np.array([[0.15, 0.45, 0.85] if c.startswith("Ctrl") else [0.88, 0.20, 0.35] for c in z.columns])[None, :, :]
ax_bar.imshow(grp_colors, aspect="auto")
ax_bar.set_xticks([]); ax_bar.set_yticks([])
ax_bar.set_title("Expression Clustered Heatmap (Row Z-score: Blue=Ctrl, Red=Treat)", fontsize=11, fontweight="bold")

im = ax_hm.imshow(z.values, aspect="auto", cmap="RdBu_r", vmin=-2.5, vmax=2.5)
ax_hm.set_xticks(range(len(z.columns))); ax_hm.set_xticklabels(z.columns, rotation=45, ha="right", fontsize=8)
ax_hm.set_yticks(range(len(z.index))); ax_hm.set_yticklabels(z.index, fontsize=7.5)
fig.colorbar(im, cax=ax_cb, label="Row Z-score")
fig.savefig("results/clustered_heatmap.png", dpi=300, bbox_inches="tight")
fig.savefig("results/clustered_heatmap.svg", bbox_inches="tight")
z.to_csv("results/heatmap_zscore.tsv", sep="\\t")
print("Saved: results/clustered_heatmap.png, results/clustered_heatmap.svg")
`,
  },
  {
    id: "enrichment_bubble",
    title: "GO / KEGG 富集分析气泡图（Enrichment DotPlot）",
    category: "富集与降维",
    language: "python",
    summary: "展示 GeneRatio、富集基因数 Count（气泡大小）与校正 p 值 padj（颜色映射），直接适配 clusterProfiler / g:Profiler 结果。",
    tutorial: [
      "适用场景：GO（BP/CC/MF）、KEGG、Reactome 通路富集结果汇报。",
      "替换自己的数据：准备含 Term、GeneRatio、Count、padj 四列的表格（可从内置 MCP 的 gprofiler_enrichment 结果直接转成表格）。",
      "规范提示：按 GeneRatio 或 -log10(padj) 排序，展示 Top 10–15 条最显著通路避免文字重叠。",
    ],
    code: `import os
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

os.makedirs("results", exist_ok=True)
df = pd.DataFrame([
    ("Cell cycle checkpoint (GO:0000075)", 0.145, 28, 1.2e-11),
    ("DNA replication (hsa03030)", 0.132, 24, 4.5e-10),
    ("p53 signaling pathway (hsa04115)", 0.118, 21, 1.8e-09),
    ("Mitotic nuclear division (GO:0140014)", 0.109, 25, 7.2e-09),
    ("Homologous recombination (hsa03440)", 0.095, 16, 3.1e-07),
    ("Cellular senescence (hsa04218)", 0.088, 19, 1.5e-06),
    ("Apoptosis regulation (GO:0042981)", 0.081, 17, 6.4e-06),
    ("PI3K-Akt signaling (hsa04151)", 0.074, 22, 2.3e-05),
    ("DNA repair (GO:0006281)", 0.068, 15, 8.9e-05),
    ("FoxO signaling pathway (hsa04068)", 0.059, 12, 3.2e-04),
], columns=["Term", "GeneRatio", "Count", "padj"])
df["neg_log10_padj"] = -np.log10(df["padj"])
df = df.sort_values("GeneRatio", ascending=True)

fig, ax = plt.subplots(figsize=(8.2, 5.4), dpi=300)
sc = ax.scatter(df["GeneRatio"], range(len(df)), s=df["Count"] * 12, c=df["neg_log10_padj"],
                cmap="viridis_r", edgecolors="#1e293b", linewidths=0.6, alpha=0.92)
ax.set_yticks(range(len(df)))
ax.set_yticklabels(df["Term"], fontsize=9)
ax.set_xlabel("GeneRatio", fontsize=11)
ax.set_title("GO / KEGG Functional Enrichment Bubble Plot", fontsize=12.5, fontweight="bold")
ax.grid(axis="x", ls=":", alpha=0.5)
ax.spines[["top", "right"]].set_visible(False)
cb = fig.colorbar(sc, ax=ax, pad=0.02, shrink=0.75)
cb.set_label("-log10(padj)")
for cnt in [12, 20, 28]:
    ax.scatter([], [], s=cnt * 12, c="#64748b", alpha=0.6, label=f"Count={cnt}")
ax.legend(frameon=False, title="Gene Count", loc="lower right")
plt.tight_layout()
fig.savefig("results/enrichment_bubble.png", dpi=300)
fig.savefig("results/enrichment_bubble.svg")
df.to_csv("results/enrichment_table.tsv", sep="\\t", index=False)
print("Saved: results/enrichment_bubble.png, results/enrichment_bubble.svg")
`,
  },
  {
    id: "pca_ellipse",
    title: "PCA 主成分分析图（含 95% 置信椭圆）",
    category: "富集与降维",
    language: "python",
    summary: "样本间全局转录组/代谢组相似度质控，自动计算 PC1/PC2 方差解释率并绘制各分组 95% 置信椭圆。",
    tutorial: [
      "适用场景：RNA-seq / 蛋白组 / 代谢组样本离群检查、批次效应评估与分组可分性展示。",
      "规范提示：先对表达矩阵做 log2(TPM+1) 或 VST 变换，再按特征标准化后做 SVD/PCA。",
    ],
    code: `import os
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Ellipse

os.makedirs("results", exist_ok=True)
rng = np.random.default_rng(12)
groups = ["Control"] * 8 + ["Drug_Low"] * 8 + ["Drug_High"] * 8
X = np.vstack([
    rng.normal([0, 0, 0, 0, 0], 1.1, size=(8, 5)),
    rng.normal([2.6, 1.5, -1.0, 0.5, 0.2], 1.0, size=(8, 5)),
    rng.normal([5.2, -1.2, 2.0, -0.8, 0.4], 1.1, size=(8, 5)),
])
Xc = X - X.mean(axis=0)
U, S, Vt = np.linalg.svd(Xc, full_matrices=False)
var_ratio = (S ** 2) / np.sum(S ** 2) * 100
scores = U[:, :2] * S[:2]
df = pd.DataFrame({"Sample": [f"S{i+1}" for i in range(len(groups))], "Group": groups, "PC1": scores[:, 0], "PC2": scores[:, 1]})

fig, ax = plt.subplots(figsize=(6.8, 5.4), dpi=300)
colors = {"Control": "#2563eb", "Drug_Low": "#f59e0b", "Drug_High": "#e11d48"}
for g, sub in df.groupby("Group"):
    ax.scatter(sub["PC1"], sub["PC2"], c=colors[g], s=55, alpha=0.9, edgecolors="white", lw=0.7, label=f"{g} (n={len(sub)})")
    cov = np.cov(sub["PC1"], sub["PC2"])
    vals, vecs = np.linalg.eigh(cov)
    angle = np.degrees(np.arctan2(*vecs[:, 1][::-1]))
    w, h = 2 * np.sqrt(5.991 * vals)
    ell = Ellipse((sub["PC1"].mean(), sub["PC2"].mean()), w, h, angle=angle, facecolor=colors[g], alpha=0.14, edgecolor=colors[g], lw=1.4)
    ax.add_patch(ell)

ax.axhline(0, color="#cbd5e1", ls=":", lw=1); ax.axvline(0, color="#cbd5e1", ls=":", lw=1)
ax.set_xlabel(f"PC1 ({var_ratio[0]:.1f}% variance)", fontsize=11)
ax.set_ylabel(f"PC2 ({var_ratio[1]:.1f}% variance)", fontsize=11)
ax.set_title("PCA Sample Clustering (95% Confidence Ellipses)", fontsize=12.5, fontweight="bold")
ax.spines[["top", "right"]].set_visible(False)
ax.legend(frameon=False)
plt.tight_layout()
fig.savefig("results/pca_plot.png", dpi=300)
fig.savefig("results/pca_plot.svg")
print(f"PC1={var_ratio[0]:.1f}%, PC2={var_ratio[1]:.1f}% | Saved results/pca_plot.png")
`,
  },
  {
    id: "scrna_umap_dotplot",
    title: "单细胞 UMAP 聚类 + Marker 表达点图（scRNA-seq）",
    category: "单细胞与临床",
    language: "python",
    summary: "左图展示单细胞 UMAP 细胞亚群注释，右图展示经典 Marker 基因的表达比例与平均表达量（零重依赖可直接出图）。",
    tutorial: [
      "适用场景：单细胞 RNA-seq 细胞类型鉴定与经典 Marker 验证（Seurat / Scanpy 标准双联图）。",
      "替换自己的数据：若已安装 scanpy/anndata，可直接读取 .h5ad 中的 adata.obsm['X_umap'] 与 adata.obs['cell_type'] 替换演示数组。",
    ],
    code: `import os
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

os.makedirs("results", exist_ok=True)
rng = np.random.default_rng(2026)
cell_types = ["T cell", "B cell", "Macrophage", "NK cell", "Epithelial"]
centers = [(-4, 2), (3.5, 3.2), (2.8, -3.0), (-3.8, -2.5), (0.2, 0.3)]
palette = ["#2563eb", "#10b981", "#f59e0b", "#8b5cf6", "#e11d48"]
pts, labels = [], []
for ct, (cx, cy) in zip(cell_types, centers):
    n = 180
    pts.append(np.column_stack([rng.normal(cx, 0.9, n), rng.normal(cy, 0.85, n)]))
    labels.extend([ct] * n)
umap = np.vstack(pts)
markers = ["CD3D", "CD79A", "CD68", "NKG7", "EPCAM"]

# 模拟 Marker 表达比例与均值矩阵
pct_mat = np.full((len(cell_types), len(markers)), 0.08) + rng.uniform(0, 0.08, (5, 5))
expr_mat = np.full((len(cell_types), len(markers)), 0.3) + rng.uniform(0, 0.3, (5, 5))
for i in range(5):
    pct_mat[i, i] = rng.uniform(0.76, 0.95)
    expr_mat[i, i] = rng.uniform(2.2, 3.0)

fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.5, 4.8), dpi=300, gridspec_kw={"width_ratios": [1.15, 1]})
for ct, col in zip(cell_types, palette):
    mask = np.array(labels) == ct
    ax1.scatter(umap[mask, 0], umap[mask, 1], s=10, c=col, alpha=0.8, label=f"{ct} ({mask.sum()})")
    ax1.text(umap[mask, 0].mean(), umap[mask, 1].mean(), ct, fontsize=8.5, fontweight="bold",
             ha="center", va="center", bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="none", alpha=0.75))
ax1.set_xlabel("UMAP_1"); ax1.set_ylabel("UMAP_2")
ax1.set_title("scRNA-seq Cell Type UMAP", fontweight="bold")
ax1.spines[["top", "right"]].set_visible(False)

xs, ys, ss, cs = [], [], [], []
for r in range(len(cell_types)):
    for c in range(len(markers)):
        xs.append(c); ys.append(r); ss.append(pct_mat[r, c] * 320); cs.append(expr_mat[r, c])
sc = ax2.scatter(xs, ys, s=ss, c=cs, cmap="Reds", edgecolors="#334155", lw=0.6)
ax2.set_xticks(range(len(markers))); ax2.set_xticklabels(markers, fontsize=9, fontweight="bold")
ax2.set_yticks(range(len(cell_types))); ax2.set_yticklabels(cell_types, fontsize=9)
ax2.set_title("Canonical Marker DotPlot", fontweight="bold")
ax2.spines[["top", "right"]].set_visible(False)
fig.colorbar(sc, ax=ax2, shrink=0.75, label="Mean Expr")
plt.tight_layout()
fig.savefig("results/scrna_umap_dotplot.png", dpi=300)
fig.savefig("results/scrna_umap_dotplot.svg")
print("Saved: results/scrna_umap_dotplot.png, results/scrna_umap_dotplot.svg")
`,
  },
  {
    id: "km_survival",
    title: "生存分析 Kaplan-Meier 曲线 + Log-rank 检验",
    category: "单细胞与临床",
    language: "python",
    summary: "纯 NumPy/SciPy 实现高/低表达组 Kaplan-Meier 阶梯生存曲线、删失标记、中位生存期与 Log-rank 检验 p 值。",
    tutorial: [
      "适用场景：TCGA / 临床队列中评估候选生物标志物高低表达对总生存期（OS）的预后价值。",
      "替换自己的数据：准备 time（生存月数）、event（1=结局事件，0=删失）、group（High/Low）三列即可。",
      "规范提示：需汇报各组样本量 n、Log-rank p 值，并区分总生存期（OS）与无进展生存期（PFS）。",
    ],
    code: `import os
import numpy as np
import pandas as pd
from scipy.stats import chi2
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

os.makedirs("results", exist_ok=True)
rng = np.random.default_rng(99)
t_low = rng.exponential(42, 75).clip(1, 72)
e_low = (rng.random(75) < 0.65).astype(int)
t_high = rng.exponential(20, 75).clip(1, 72)
e_high = (rng.random(75) < 0.80).astype(int)
df = pd.DataFrame({
    "time": np.concatenate([t_low, t_high]),
    "event": np.concatenate([e_low, e_high]),
    "group": ["Low_Expr"] * 75 + ["High_Expr"] * 75,
})

def km_curve(times, events):
    order = np.argsort(times)
    t, e = times[order], events[order]
    uniq = np.unique(t)
    surv, cur, xs, ys = [], 1.0, [0.0], [1.0]
    for u in uniq:
        at_risk = np.sum(t >= u)
        d = np.sum((t == u) & (e == 1))
        if d > 0 and at_risk > 0:
            cur *= (1.0 - d / at_risk)
            xs.extend([u, u]); ys.extend([ys[-1], cur])
    return np.array(xs), np.array(ys)

# Log-rank 检验
times_all = np.unique(df.loc[df["event"] == 1, "time"])
O1 = E1 = V1 = 0.0
g1 = df["group"] == "High_Expr"
for u in times_all:
    n1 = np.sum(g1 & (df["time"] >= u))
    n2 = np.sum((~g1) & (df["time"] >= u))
    d1 = np.sum(g1 & (df["time"] == u) & (df["event"] == 1))
    d2 = np.sum((~g1) & (df["time"] == u) & (df["event"] == 1))
    n, d = n1 + n2, d1 + d2
    if n > 1 and d > 0:
        O1 += d1; E1 += n1 * d / n
        V1 += (n1 * n2 * d * (n - d)) / (n * n * (n - 1))
p_val = float(chi2.sf(((O1 - E1) ** 2) / V1, 1)) if V1 > 0 else 1.0

fig, ax = plt.subplots(figsize=(6.8, 5.2), dpi=300)
for grp, col in [("Low_Expr", "#0284c7"), ("High_Expr", "#e11d48")]:
    sub = df[df["group"] == grp]
    xs, ys = km_curve(sub["time"].values, sub["event"].values)
    ax.step(xs, ys, where="post", lw=2.2, color=col, label=f"{grp} (n={len(sub)})")
ax.text(0.05, 0.12, f"Log-rank p = {p_val:.3e}", transform=ax.transAxes, fontsize=10.5, fontweight="bold",
        bbox=dict(boxstyle="round,pad=0.3", fc="#f8fafc", ec="#cbd5e1"))
ax.set_ylim(0, 1.04); ax.set_xlabel("Time (Months)", fontsize=11); ax.set_ylabel("Survival Probability", fontsize=11)
ax.set_title("Kaplan-Meier Overall Survival Analysis", fontsize=12.5, fontweight="bold")
ax.spines[["top", "right"]].set_visible(False); ax.legend(frameon=False)
plt.tight_layout()
fig.savefig("results/km_survival.png", dpi=300)
fig.savefig("results/km_survival.svg")
print(f"Log-rank p = {p_val:.4e} | Saved results/km_survival.png")
`,
  },
  {
    id: "violin_stats",
    title: "箱线 / 小提琴图 + 组间显著性检验（Wilcoxon）",
    category: "差异表达",
    language: "python",
    summary: "展示目标基因在多组间的表达分布（小提琴 + 箱线 + 散点），自动运行 Mann-Whitney U 检验并标注显著性星号。",
    tutorial: [
      "适用场景：验证关键候选基因在 Normal / Tumor / Treated 等分组间的表达差异。",
      "规范提示：小样本或非正态表达数据推荐非参数 Wilcoxon / Mann-Whitney U 检验，并在图上直接标出样本量 n 与精确 p 值。",
    ],
    code: `import os
import numpy as np
import pandas as pd
from scipy.stats import mannwhitneyu
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

os.makedirs("results", exist_ok=True)
rng = np.random.default_rng(10)
data = {
    "Normal": rng.normal(4.8, 0.7, 24),
    "Early_Tumor": rng.normal(6.3, 0.85, 28),
    "Late_Tumor": rng.normal(7.9, 0.9, 26),
}
groups = list(data.keys())
vals = [data[g] for g in groups]
colors = ["#0ea5e9", "#f59e0b", "#e11d48"]

fig, ax = plt.subplots(figsize=(6.8, 5.2), dpi=300)
vp = ax.violinplot(vals, showmeans=False, showextrema=False, widths=0.65)
for body, col in zip(vp["bodies"], colors):
    body.set_facecolor(col); body.set_alpha(0.28); body.set_edgecolor(col)
ax.boxplot(vals, widths=0.22, patch_artist=True, boxprops=dict(facecolor="white", lw=1.2), medianprops=dict(color="#0f172a", lw=1.8))
for idx, (v, col) in enumerate(zip(vals, colors), 1):
    jitter = rng.normal(0, 0.06, len(v))
    ax.scatter(np.full(len(v), idx) + jitter, v, s=16, color=col, alpha=0.8, edgecolors="white", lw=0.4)

def star(p):
    return "***" if p < 1e-3 else "**" if p < 1e-2 else "*" if p < 0.05 else "ns"

y_max = max(v.max() for v in vals)
for step, (i, j) in enumerate([(0, 1), (1, 2), (0, 2)]):
    _, p = mannwhitneyu(vals[i], vals[j])
    y = y_max + 0.5 + step * 0.75
    ax.plot([i + 1, i + 1, j + 1, j + 1], [y - 0.15, y, y, y - 0.15], color="#334155", lw=1.1)
    ax.text((i + j + 2) / 2, y + 0.08, f"{star(p)} (p={p:.2e})", ha="center", fontsize=8.5, fontweight="bold")

ax.set_xticks(range(1, len(groups) + 1))
ax.set_xticklabels([f"{g}\\n(n={len(data[g])})" for g in groups], fontsize=9.5)
ax.set_ylabel("log2(TPM + 1)", fontsize=11)
ax.set_title("TP53 Expression Across Clinical Stages", fontsize=12.5, fontweight="bold")
ax.spines[["top", "right"]].set_visible(False)
plt.tight_layout()
fig.savefig("results/violin_expression.png", dpi=300)
fig.savefig("results/violin_expression.svg")
print("Saved: results/violin_expression.png, results/violin_expression.svg")
`,
  },
  {
    id: "correlation_coexpr",
    title: "基因相关性矩阵 & 双基因共表达回归图",
    category: "富集与降维",
    language: "python",
    summary: "左图展示多基因 Pearson 相关系数热图，右图展示目标基因对的线性回归拟合、置信带与 r/p 统计值。",
    tutorial: [
      "适用场景：WGCNA 模块 Hub 基因共表达验证、转录因子与靶基因相关性分析。",
      "规范提示：存在离群样本或单调非线性关系时，可把 pearsonr 换成 spearmanr。",
    ],
    code: `import os
import numpy as np
import pandas as pd
from scipy.stats import pearsonr
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

os.makedirs("results", exist_ok=True)
rng = np.random.default_rng(5)
n = 60
base = rng.normal(6, 1.2, n)
df = pd.DataFrame({
    "CDK1": base + rng.normal(0, 0.4, n),
    "CCNB1": base * 0.95 + rng.normal(0.5, 0.45, n),
    "MKI67": base * 0.85 + rng.normal(1.0, 0.6, n),
    "TOP2A": base * 0.90 + rng.normal(0.2, 0.5, n),
    "CDKN1A": -base * 0.75 + rng.normal(11.0, 0.7, n),
    "TP53": -base * 0.55 + rng.normal(9.5, 0.9, n),
})
corr = df.corr()
r_val, p_val = pearsonr(df["CDK1"], df["CCNB1"])

fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.8, 4.7), dpi=300)
im = ax1.imshow(corr.values, cmap="coolwarm", vmin=-1, vmax=1)
ax1.set_xticks(range(len(corr))); ax1.set_xticklabels(corr.columns, rotation=45, ha="right", fontsize=9)
ax1.set_yticks(range(len(corr))); ax1.set_yticklabels(corr.columns, fontsize=9)
for i in range(len(corr)):
    for j in range(len(corr)):
        ax1.text(j, i, f"{corr.values[i,j]:.2f}", ha="center", va="center", fontsize=8, color="#0f172a")
ax1.set_title("Gene-Gene Pearson Correlation Matrix", fontweight="bold")
fig.colorbar(im, ax=ax1, shrink=0.78)

ax2.scatter(df["CDK1"], df["CCNB1"], s=36, c="#0284c7", alpha=0.82, edgecolors="white", lw=0.5)
slope, intercept = np.polyfit(df["CDK1"], df["CCNB1"], 1)
xs = np.linspace(df["CDK1"].min(), df["CDK1"].max(), 100)
ax2.plot(xs, slope * xs + intercept, color="#e11d48", lw=2)
ax2.text(0.05, 0.88, f"Pearson r = {r_val:.3f}\\np = {p_val:.2e} (n={n})", transform=ax2.transAxes,
         fontsize=9.5, fontweight="bold", bbox=dict(boxstyle="round,pad=0.3", fc="#f8fafc", ec="#cbd5e1"))
ax2.set_xlabel("CDK1 log2(TPM+1)"); ax2.set_ylabel("CCNB1 log2(TPM+1)")
ax2.set_title("Co-expression Scatter Plot", fontweight="bold")
ax2.spines[["top", "right"]].set_visible(False)
plt.tight_layout()
fig.savefig("results/correlation_coexpr.png", dpi=300)
fig.savefig("results/correlation_coexpr.svg")
print(f"CDK1 vs CCNB1: r={r_val:.3f}, p={p_val:.2e} | Saved results/correlation_coexpr.png")
`,
  },
  {
    id: "upset_venn",
    title: "多组基因交集图（UpSet / 韦恩集合统计）",
    category: "基因组与序列",
    language: "python",
    summary: "支持 3–5 组基因集交集（比传统韦恩图更清晰），自动统计各交集大小并导出核心共同基因表。",
    tutorial: [
      "适用场景：比较 DESeq2 / edgeR / limma 三种方法或 4 个处理组的共同差异基因（无需装额外 venn 包）。",
      "提示：也可以直接配合内置 MCP 的 gene_set_venn 工具使用。",
    ],
    code: `import os
import itertools
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

os.makedirs("results", exist_ok=True)
sets = {
    "DESeq2": {f"G{i}" for i in range(1, 240)},
    "edgeR": {f"G{i}" for i in range(40, 290)},
    "limma": {f"G{i}" for i in range(60, 260)},
    "Proteomics": {f"G{i}" for i in range(80, 180)} | {f"P{i}" for i in range(1, 45)},
}
names = list(sets.keys())
all_items = set.union(*sets.values())
combos = {}
for item in all_items:
    mask = tuple(item in sets[n] for n in names)
    combos.setdefault(mask, []).append(item)
ranked = sorted(combos.items(), key=lambda kv: -len(kv[1]))[:10]

fig, (ax_top, ax_mat) = plt.subplots(2, 1, figsize=(8.2, 5.4), dpi=300, sharex=True, gridspec_kw={"height_ratios": [2.2, 1], "hspace": 0.08})
xs = np.arange(len(ranked))
heights = [len(v) for _, v in ranked]
bars = ax_top.bar(xs, heights, color="#0284c7", width=0.6)
for b, h in zip(bars, heights):
    ax_top.text(b.get_x() + b.get_width() / 2, h + 3, str(h), ha="center", fontsize=8.5, fontweight="bold")
ax_top.set_ylabel("Intersection Size"); ax_top.set_title("Multi-Set Gene Intersection (UpSet Plot)", fontweight="bold")
ax_top.spines[["top", "right"]].set_visible(False)

for idx, (mask, _) in enumerate(ranked):
    active = [r for r, on in enumerate(mask) if on]
    for r in range(len(names)):
        ax_mat.scatter(idx, r, s=80, color="#0f172a" if mask[r] else "#e2e8f0", zorder=3)
    if len(active) > 1:
        ax_mat.plot([idx, idx], [min(active), max(active)], color="#0f172a", lw=2, zorder=2)
ax_mat.set_yticks(range(len(names))); ax_mat.set_yticklabels([f"{n} ({len(sets[n])})" for n in names], fontsize=9)
ax_mat.set_xticks([]); ax_mat.spines[["top", "right", "bottom"]].set_visible(False)
plt.tight_layout()
fig.savefig("results/upset_intersection.png", dpi=300)
fig.savefig("results/upset_intersection.svg")

core = sorted(set.intersection(*sets.values()))
pd.DataFrame({"core_shared_gene": core}).to_csv("results/core_shared_genes.tsv", sep="\\t", index=False)
print(f"All-4 shared genes: {len(core)} | Saved results/upset_intersection.png, results/core_shared_genes.tsv")
`,
  },
  {
    id: "gwas_manhattan",
    title: "GWAS 曼哈顿图（Manhattan Plot）",
    category: "基因组与序列",
    language: "python",
    summary: "全基因组关联分析位点显著性分布图，染色体交替着色、全基因组显著线（5e-8）与 Top SNP 自动标注。",
    tutorial: [
      "适用场景：GWAS / eQTL / 全基因组扫描（PLINK / GEMMA / GCTA 输出结果）。",
      "替换自己的数据：准备 CHR、BP、P、SNP 四列即可直接绘图。",
    ],
    code: `import os
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

os.makedirs("results", exist_ok=True)
rng = np.random.default_rng(21)
rows = []
offset = 0
ticks, labels = [], []
for ch in range(1, 13):
    n_snp = 280
    bp = np.sort(rng.integers(1, 20_000_000, n_snp))
    p = rng.uniform(1e-4, 1.0, n_snp)
    if ch in (3, 7, 11):
        peak = n_snp // 2
        p[peak - 3 : peak + 4] = [1e-6, 2e-8, 3e-11, 8e-13, 4e-10, 5e-8, 1e-6]
    pos = bp + offset
    ticks.append((pos[0] + pos[-1]) / 2); labels.append(f"Chr{ch}")
    for b, pv, ps in zip(bp, p, pos):
        rows.append((ch, b, pv, ps, f"rs{ch}{b%100000}"))
    offset = int(pos[-1]) + 2_000_000

df = pd.DataFrame(rows, columns=["CHR", "BP", "P", "POS", "SNP"])
df["LOGP"] = -np.log10(df["P"])

fig, ax = plt.subplots(figsize=(10.2, 4.4), dpi=300)
cols = ["#0284c7", "#64748b"]
for ch, sub in df.groupby("CHR"):
    ax.scatter(sub["POS"], sub["LOGP"], s=10, c=cols[ch % 2], alpha=0.85, edgecolors="none")
ax.axhline(-np.log10(5e-8), color="#e11d48", ls="--", lw=1.1, label="Genome-wide (5e-8)")
ax.axhline(-np.log10(1e-5), color="#f59e0b", ls=":", lw=1.0, label="Suggestive (1e-5)")
for _, r in df.nlargest(3, "LOGP").iterrows():
    ax.annotate(r["SNP"], (r["POS"], r["LOGP"]), xytext=(4, 3), textcoords="offset points", fontsize=8, fontweight="bold", color="#be123c")
ax.set_xticks(ticks); ax.set_xticklabels(labels, fontsize=8.5)
ax.set_ylabel("-log10(p-value)"); ax.set_title("GWAS Manhattan Plot", fontweight="bold")
ax.spines[["top", "right"]].set_visible(False); ax.legend(frameon=False, loc="upper right")
plt.tight_layout()
fig.savefig("results/manhattan_plot.png", dpi=300)
fig.savefig("results/manhattan_plot.svg")
print("Saved: results/manhattan_plot.png, results/manhattan_plot.svg")
`,
  },
  {
    id: "gene_structure_motif",
    title: "基因结构 & 启动子顺式元件图（TBtools 风格 Track）",
    category: "基因组与序列",
    language: "python",
    summary: "复现 TBtools 经典的基因外显子/内含子/UTR 结构图与启动子区 Motif 顺式元件定位图。",
    tutorial: [
      "适用场景：基因家族分析论文（Gene Structure + Promoter Cis-Element / MEME Motif 展示）。",
      "提示：可先用内置 MCP 的 gff3_summary 和 motif_scan 解析你的 GFF3 和启动子 FASTA，再把坐标填入这里出高清矢量图。",
    ],
    code: `import os
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as patches

os.makedirs("results", exist_ok=True)
genes = [
    ("WRKY1", 4200, [(100, 350, "UTR"), (350, 950, "CDS"), (1400, 2250, "CDS"), (2800, 3700, "CDS"), (3700, 4050, "UTR")],
     [(200, "ABRE"), (680, "MYB"), (1150, "W-box"), (1650, "MeJA")]),
    ("WRKY2", 3800, [(120, 320, "UTR"), (320, 1100, "CDS"), (1700, 2600, "CDS"), (2600, 3300, "CDS"), (3300, 3600, "UTR")],
     [(150, "W-box"), (540, "ABRE"), (920, "LTR"), (1480, "MYB")]),
    ("WRKY3", 4500, [(80, 280, "UTR"), (280, 820, "CDS"), (1300, 1950, "CDS"), (2400, 3200, "CDS"), (3600, 4200, "CDS"), (4200, 4420, "UTR")],
     [(300, "MeJA"), (780, "W-box"), (1300, "ABRE"), (1820, "LTR")]),
    ("WRKY4", 3400, [(100, 300, "UTR"), (300, 1250, "CDS"), (1900, 2950, "CDS"), (2950, 3250, "UTR")],
     [(240, "MYB"), (860, "W-box"), (1520, "ABRE")]),
]
motif_col = {"ABRE": "#e11d48", "MYB": "#0284c7", "W-box": "#10b981", "MeJA": "#f59e0b", "LTR": "#8b5cf6"}

fig, (ax_p, ax_g) = plt.subplots(1, 2, figsize=(11.2, 4.4), dpi=300, sharey=True, gridspec_kw={"width_ratios": [1, 1.35]})
for y, (name, length, feats, motifs) in enumerate(genes):
    ax_p.plot([-2000, 0], [y, y], color="#94a3b8", lw=1.6, zorder=1)
    for pos, mname in motifs:
        ax_p.add_patch(patches.Rectangle((-2000 + pos, y - 0.18), 90, 0.36, fc=motif_col[mname], ec="none", zorder=2))
    ax_g.plot([0, length], [y, y], color="#64748b", lw=1.5, zorder=1)
    for s, e, kind in feats:
        h, col = (0.34, "#f59e0b") if kind == "CDS" else (0.20, "#0ea5e9")
        ax_g.add_patch(patches.Rectangle((s, y - h / 2), e - s, h, fc=col, ec="#1e293b", lw=0.5, zorder=2))

ax_p.set_yticks(range(len(genes))); ax_p.set_yticklabels([g[0] for g in genes], fontsize=10, fontweight="bold")
ax_p.set_xlim(-2050, 50); ax_p.set_xlabel("Promoter Region (bp upstream of TSS)")
ax_p.set_title("Promoter Cis-Elements (2 kb)", fontweight="bold")
for m, c in motif_col.items():
    ax_p.add_patch(patches.Rectangle((0, 0), 0, 0, fc=c, label=m))
ax_p.legend(frameon=False, ncol=3, loc="upper left", fontsize=8)

ax_g.set_xlim(-100, 4700); ax_g.set_xlabel("Gene Length (bp)")
ax_g.set_title("Exon-Intron Gene Structure (Yellow=CDS, Blue=UTR)", fontweight="bold")
for ax in (ax_p, ax_g):
    ax.set_ylim(-0.7, len(genes) - 0.1); ax.spines[["top", "right"]].set_visible(False)
plt.tight_layout()
fig.savefig("results/gene_structure_motif.png", dpi=300)
fig.savefig("results/gene_structure_motif.svg")
print("Saved: results/gene_structure_motif.png, results/gene_structure_motif.svg")
`,
  },
  {
    id: "r_volcano_ggplot",
    title: "R 语言火山图模板（ggplot2 / Base R 自适应）",
    category: "R 语言生信",
    language: "r",
    summary: "专为 Rscript 环境（本机或 SSH 远端如 fafu）准备的火山图脚本，自动检测 ggplot2，未安装时自动回落 Base R 照样出图。",
    tutorial: [
      "适用场景：习惯 R 语言科研绘图，或在装有 R + Bioconductor 的 SSH 服务器上直接出图。",
      "提示：顶部「算力」可切换到 SSH 主机执行；图片落盘在当前工作目录 results/r_volcano.png。",
    ],
    code: `dir.create("results", showWarnings = FALSE)
set.seed(42)
n <- 1200
df <- data.frame(
  gene = paste0("Gene", seq_len(n)),
  log2FC = rnorm(n, 0, 1.4),
  padj = 10^(-runif(n, 0.1, 6))
)
df$group <- ifelse(df$padj < 0.05 & df$log2FC >= 1, "Up",
            ifelse(df$padj < 0.05 & df$log2FC <= -1, "Down", "NS"))
cat("DEG summary:\\n")
print(table(df$group))

if (requireNamespace("ggplot2", quietly = TRUE)) {
  library(ggplot2)
  p <- ggplot(df, aes(log2FC, -log10(padj), color = group)) +
    geom_point(alpha = 0.75, size = 1.6) +
    scale_color_manual(values = c(Down = "#2563eb", NS = "#cbd5e1", Up = "#e11d48")) +
    geom_vline(xintercept = c(-1, 1), linetype = "dashed", color = "#64748b") +
    geom_hline(yintercept = -log10(0.05), linetype = "dashed", color = "#64748b") +
    theme_classic(base_size = 12) +
    labs(title = "R ggplot2 Volcano Plot", x = "log2(Fold Change)", y = "-log10(padj)")
  ggsave("results/r_volcano.png", p, width = 7, height = 5.4, dpi = 300)
} else {
  png("results/r_volcano.png", width = 2100, height = 1600, res = 300)
  cols <- c(Down = "#2563eb", NS = "#cbd5e1", Up = "#e11d48")[df$group]
  plot(df$log2FC, -log10(df$padj), col = cols, pch = 16, cex = 0.6,
       xlab = "log2(Fold Change)", ylab = "-log10(padj)", main = "R Volcano Plot")
  abline(v = c(-1, 1), h = -log10(0.05), lty = 2, col = "gray40")
  dev.off()
}
cat("Saved: results/r_volcano.png\\n")
`,
  },
  {
    id: "spatial_transcriptomics",
    title: "空间转录组组织切片空间域 + Marker 表达（Visium / Stereo-seq）",
    category: "空间与前沿 AI",
    language: "python",
    summary: "复现 10x Visium / Stereo-seq 顶刊双联图：左图展示组织切片空间功能域聚类，右图展示目标 Marker 基因的空间表达梯度并附 500 μm 比例尺。",
    tutorial: [
      "适用场景：10x Visium、Stereo-seq、Slide-seq、MERFISH 等空间转录组空间域划分与空间高变基因展示。",
      "替换自己的数据：从 Scanpy / Squidpy 导出包含 x、y、domain、expr 四列的 spot 表（CSV/TSV），填入 DATA_FILE 即可直接替换演示组织切片。",
      "规范提示：务必保持坐标轴等比例（ax.set_aspect('equal')）并标注物理比例尺，避免组织形态被拉伸变形。",
    ],
    code: `import os
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

os.makedirs("results", exist_ok=True)
DATA_FILE = ""  # 留空自动生成 Visium 六边形组织切片演示数据（需含 x, y, domain, expr 列）

if DATA_FILE and os.path.exists(DATA_FILE):
    sep = "\\t" if DATA_FILE.endswith((".tsv", ".txt")) else ","
    df = pd.read_csv(DATA_FILE, sep=sep)
else:
    rng = np.random.default_rng(2026)
    xs, ys = [], []
    for row in range(36):
        for col in range(38):
            x = col + (0.5 if row % 2 else 0.0)
            y = row * np.sqrt(3) / 2
            # Organic tissue outline (lobed ellipse)
            dx, dy = (x - 19) / 16.5, (y - 15.5) / 13.5
            ang = np.arctan2(dy, dx)
            rad = np.hypot(dx, dy)
            if rad <= 0.94 + 0.10 * np.sin(3 * ang) + 0.06 * np.cos(2 * ang):
                xs.append(x); ys.append(y)
    xs, ys = np.array(xs), np.array(ys)
    d_tumor = np.hypot((xs - 13.5) / 7.5, (ys - 16.5) / 6.5)
    d_imm = np.hypot((xs - 24.5) / 6.2, (ys - 18.0) / 5.5)
    domain = np.full(len(xs), "Normal Epithelium", dtype=object)
    domain[ys < 11.5 + 1.4 * np.sin(xs / 4.5)] = "Stroma"
    domain[d_imm < 1.05] = "Immune Niche"
    domain[d_tumor < 1.28] = "Invasive Margin"
    domain[d_tumor < 0.82] = "Tumor Core"
    expr = np.clip(
        3.8 * np.exp(-0.9 * d_tumor ** 2) + 0.9 * (domain == "Invasive Margin") + rng.normal(0.35, 0.32, len(xs)),
        0, 5.2
    )
    df = pd.DataFrame({"x": xs, "y": ys, "domain": domain, "expr": expr})

palette = {
    "Tumor Core": "#e11d48",
    "Invasive Margin": "#f59e0b",
    "Immune Niche": "#2563eb",
    "Stroma": "#10b981",
    "Normal Epithelium": "#94a3b8",
}

fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.8, 5.0), dpi=300)
for dom, col in palette.items():
    sub = df[df["domain"] == dom]
    if len(sub):
        ax1.scatter(sub["x"], sub["y"], c=col, s=26, edgecolors="none", label=f"{dom} ({len(sub)})")
ax1.set_aspect("equal"); ax1.invert_yaxis(); ax1.axis("off")
ax1.set_title("Spatial Domains (Visium Tissue Section)", fontsize=12, fontweight="bold")
ax1.legend(frameon=False, fontsize=8.5, loc="lower left", markerscale=1.4)

sc = ax2.scatter(df["x"], df["y"], c=df["expr"], cmap="magma", s=26, edgecolors="none", vmin=0, vmax=df["expr"].quantile(0.99))
ax2.set_aspect("equal"); ax2.invert_yaxis(); ax2.axis("off")
ax2.set_title("Spatial Expression: EPCAM (log1p norm)", fontsize=12, fontweight="bold")
cbar = plt.colorbar(sc, ax=ax2, fraction=0.04, pad=0.02)
cbar.set_label("Normalized Expr", fontsize=9)
# 500 um scale bar
x0, y0 = df["x"].max() - 7.5, df["y"].max() - 1.2
ax2.plot([x0, x0 + 5.0], [y0, y0], color="#0f172a", lw=3)
ax2.text(x0 + 2.5, y0 - 0.8, "500 μm", ha="center", va="bottom", fontsize=8.5, fontweight="bold")

plt.tight_layout()
fig.savefig("results/spatial_transcriptomics.png", dpi=300)
fig.savefig("results/spatial_transcriptomics.svg")
print(f"Saved spatial plot ({len(df)} spots): results/spatial_transcriptomics.png")
`,
  },
  {
    id: "ai_virtual_cell",
    title: "AI 虚拟细胞 & 基因扰动响应预测图（scGPT / GEARS / State 风格）",
    category: "空间与前沿 AI",
    language: "python",
    summary: "展示 AI 虚拟细胞模型在基因敲除/药物扰动下的细胞状态迁移向量场（Vector Field），以及预测 vs 实测 Δ-Expression 相关性评估。",
    tutorial: [
      "适用场景：AI Virtual Cell（scGPT、Geneformer、GEARS、CPA、State 等）单细胞扰动预测、虚拟筛选与模型基准评测。",
      "替换自己的数据：将模型输出的预测/实测扰动基因表达变化表（含 gene、obs_delta、pred_delta）替换右图数据，左图可填入真实 UMAP 扰动前后坐标。",
      "规范提示：评测虚拟细胞模型时建议同时报告 Pearson r（全部基因 & Top DE 基因）和方向一致性，避免只看均值指标虚高。",
    ],
    code: `import os
import numpy as np
import pandas as pd
from scipy.stats import pearsonr
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

os.makedirs("results", exist_ok=True)
rng = np.random.default_rng(7)

# === Left: Virtual Cell Perturbation Shift on Latent Manifold ===
n = 320
wt_x = rng.normal(-2.2, 0.85, n)
wt_y = rng.normal(-0.8, 0.90, n)
ko_x = rng.normal(2.3, 0.95, n)
ko_y = rng.normal(1.2, 0.85, n)

gx, gy = np.meshgrid(np.linspace(-3.6, 3.6, 11), np.linspace(-2.5, 2.8, 9))
u = 1.15 - 0.14 * gx + 0.18 * np.cos(gy)
v = 0.52 - 0.10 * gy + 0.15 * np.sin(gx)
speed = np.hypot(u, v)

# === Right: Predicted vs Observed Delta Expression ===
n_genes = 220
obs = rng.normal(0, 0.85, n_genes)
pred = 0.86 * obs + rng.normal(0, 0.34, n_genes)
genes = [f"G{i}" for i in range(n_genes)]
key_genes = [("CDKN1A", 2.45, 2.28), ("MDM2", 2.15, 1.95), ("BAX", 1.85, 1.72),
             ("MYC", -2.30, -2.05), ("CDK1", -1.95, -1.80), ("CCNB1", -1.75, -1.52)]
for i, (g, o, p) in enumerate(key_genes):
    genes[i], obs[i], pred[i] = g, o, p
r_val, _ = pearsonr(obs, pred)
r2_val = r_val ** 2

fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.8, 5.0), dpi=300)
ax1.scatter(wt_x, wt_y, s=16, alpha=0.55, color="#3b82f6", edgecolors="none", label="Unperturbed (WT)")
ax1.scatter(ko_x, ko_y, s=16, alpha=0.55, color="#e11d48", edgecolors="none", label="Virtual TP53-KO")
ax1.quiver(gx, gy, u, v, speed, cmap="viridis", alpha=0.85, scale=22, width=0.0045)
ax1.annotate("", xy=(2.1, 1.1), xytext=(-2.0, -0.7),
             arrowprops=dict(arrowstyle="->,head_width=0.45,head_length=0.55", color="#0f172a", lw=2.2))
ax1.text(0.0, 0.65, "Predicted Perturbation\\nTrajectory", ha="center", fontsize=8.5, fontweight="bold",
         bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="#cbd5e1", alpha=0.9))
ax1.set_xlabel("Virtual Cell Latent 1"); ax1.set_ylabel("Virtual Cell Latent 2")
ax1.set_title("AI Virtual Cell Perturbation Vector Field", fontsize=11.5, fontweight="bold")
ax1.legend(frameon=False, loc="lower right", fontsize=9)
ax1.spines[["top", "right"]].set_visible(False)

hi = np.abs(obs) > 1.35
ax2.scatter(obs[~hi], pred[~hi], s=18, alpha=0.55, color="#94a3b8", edgecolors="none", label="Background genes")
ax2.scatter(obs[hi], pred[hi], s=32, alpha=0.9, color="#7c3aed", edgecolors="white", lw=0.4, label="Top responder DEGs")
lim = max(np.max(np.abs(obs)), np.max(np.abs(pred))) + 0.4
ax2.plot([-lim, lim], [-lim, lim], ls="--", color="#475569", lw=1.1)
ax2.axhline(0, color="#cbd5e1", lw=0.8); ax2.axvline(0, color="#cbd5e1", lw=0.8)
for g, o, p in key_genes:
    ax2.annotate(g, (o, p), xytext=(5, 3), textcoords="offset points", fontsize=8.5, fontweight="bold", color="#1e1b4b")
ax2.text(0.05, 0.92, f"Pearson r = {r_val:.3f}\\nR² = {r2_val:.3f}", transform=ax2.transAxes, fontsize=9.5, fontweight="bold",
         bbox=dict(boxstyle="round,pad=0.3", fc="#f8fafc", ec="#cbd5e1"))
ax2.set_xlim(-lim, lim); ax2.set_ylim(-lim, lim)
ax2.set_xlabel("Observed Δ Expression (log2FC)"); ax2.set_ylabel("Virtual Cell Predicted Δ Expression")
ax2.set_title("In Silico Perturbation Accuracy (TP53-KO)", fontsize=11.5, fontweight="bold")
ax2.legend(frameon=False, loc="lower right", fontsize=8.5)
ax2.spines[["top", "right"]].set_visible(False)

plt.tight_layout()
fig.savefig("results/ai_virtual_cell.png", dpi=300)
fig.savefig("results/ai_virtual_cell.svg")
print(f"Saved virtual cell plot (r={r_val:.3f}): results/ai_virtual_cell.png")
`,
  },
  {
    id: "alphafold_pae_plddt",
    title: "AI 蛋白结构评估：pLDDT 置信度 + PAE 矩阵（AlphaFold3 / ESMFold）",
    category: "空间与前沿 AI",
    language: "python",
    summary: "AlphaFold3 / ColabFold / ESMFold 结构预测标配质控图：左图残基级 pLDDT 置信度曲线与置信区间带，右图 2D PAE 预测对齐误差热图。",
    tutorial: [
      "适用场景：AI 蛋白结构预测、蛋白-蛋白/蛋白-配体复合物结构可靠性展示（Nature / Science 结构生物学附图标配）。",
      "替换自己的数据：直接读取 AlphaFold / ColabFold 输出的 JSON 文件中的 plddt 数组与 pae 二维矩阵即可原样出图。",
      "规范提示：pLDDT > 90 为极高置信、70–90 为可靠主链、< 50 常对应无序环区（IDR）；PAE 低值绿色方块代表结构域间相对位置高度可信。",
    ],
    code: `import os
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

os.makedirs("results", exist_ok=True)
rng = np.random.default_rng(11)
L = 240
res = np.arange(1, L + 1)

# Simulate 2 well-folded domains (10-105, 130-230) + flexible N/C/linker
plddt = np.full(L, 42.0)
plddt[9:105] = 91.0 - 4.0 * np.sin(np.linspace(0, 3 * np.pi, 96)) ** 2
plddt[105:129] = 46.0 + 6.0 * np.cos(np.linspace(0, np.pi, 24))
plddt[129:228] = 88.5 - 5.5 * np.sin(np.linspace(0, 4 * np.pi, 99)) ** 2
plddt = np.clip(plddt + rng.normal(0, 2.2, L), 20, 98.5)

pae = np.full((L, L), 24.5)
for s, e in [(9, 105), (129, 228)]:
    idx = np.arange(s, e)
    dist = np.abs(idx[:, None] - idx[None, :])
    pae[s:e, s:e] = np.clip(1.6 + 0.045 * dist + rng.normal(0, 0.45, dist.shape), 0.5, 9.0)
pae = np.clip(pae + rng.normal(0, 0.9, (L, L)), 0.4, 30.0)
np.fill_diagonal(pae, 0.2)

fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.8, 4.8), dpi=300, gridspec_kw={"width_ratios": [1.15, 1]})
ax1.axhspan(90, 100, color="#1d4ed8", alpha=0.10, label="Very high (>90)")
ax1.axhspan(70, 90, color="#06b6d4", alpha=0.10, label="Confident (70-90)")
ax1.axhspan(50, 70, color="#facc15", alpha=0.12, label="Low (50-70)")
ax1.axhspan(0, 50, color="#f97316", alpha=0.10, label="Very low (<50)")
ax1.plot(res, plddt, color="#0f172a", lw=1.8)
ax1.axhline(70, color="#0284c7", ls="--", lw=0.9)
ax1.annotate("Domain 1 (SH3)", xy=(55, 93), ha="center", fontsize=8.5, fontweight="bold", color="#1e3a8a")
ax1.annotate("Disordered Linker", xy=(117, 56), ha="center", fontsize=8, color="#b45309")
ax1.annotate("Domain 2 (Kinase)", xy=(178, 92), ha="center", fontsize=8.5, fontweight="bold", color="#1e3a8a")
ax1.set_xlim(1, L); ax1.set_ylim(0, 102)
ax1.set_xlabel("Residue Index"); ax1.set_ylabel("pLDDT Confidence Score")
ax1.set_title(f"Per-Residue pLDDT (Mean = {plddt.mean():.1f})", fontsize=11.5, fontweight="bold")
ax1.legend(frameon=False, loc="lower left", ncol=2, fontsize=8)
ax1.spines[["top", "right"]].set_visible(False)

im = ax2.imshow(pae, cmap="Greens_r", vmin=0, vmax=30, origin="upper")
ax2.set_xlabel("Scored Residue"); ax2.set_ylabel("Aligned Residue")
ax2.set_title("Predicted Aligned Error (PAE, Å)", fontsize=11.5, fontweight="bold")
cbar = plt.colorbar(im, ax=ax2, fraction=0.046, pad=0.04)
cbar.set_label("Expected Position Error (Å)", fontsize=9)

plt.tight_layout()
fig.savefig("results/alphafold_pae_plddt.png", dpi=300)
fig.savefig("results/alphafold_pae_plddt.svg")
print(f"Saved AlphaFold QC plot (mean pLDDT={plddt.mean():.1f}): results/alphafold_pae_plddt.png")
`,
  },
  {
    id: "cell_communication",
    title: "细胞通讯互作网络 & 配受体气泡图（CellChat / CellPhoneDB 风格）",
    category: "单细胞与微环境",
    language: "python",
    summary: "单细胞肿瘤微环境高频顶刊双联图：左图展示细胞类型间有向通讯强度环状网络，右图展示核心配体-受体（L-R）对通讯概率与显著性气泡图。",
    tutorial: [
      "适用场景：CellChat、CellPhoneDB、NicheNet、LIANA 细胞间信号通路分析展示。",
      "替换自己的数据：将 CellChat 导出的交互权重矩阵和 L-R pair 表格（source_target、pair、prob、pval）替换脚本中的数据表即可。",
      "规范提示：配受体对按通路功能分组排序，同时用点色表示通讯概率、点大小表示显著性（-log10 p），信息密度最高。",
    ],
    code: `import os
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch

os.makedirs("results", exist_ok=True)
cells = ["Tumor", "Macrophage", "CD8+ T", "Treg", "CAF", "Endothelial"]
colors = ["#e11d48", "#f59e0b", "#2563eb", "#8b5cf6", "#10b981", "#06b6d4"]
edges = [
    (0, 1, 0.92), (0, 2, 0.78), (0, 4, 0.85), (1, 2, 0.88),
    (1, 3, 0.65), (4, 0, 0.95), (4, 5, 0.72), (3, 2, 0.70), (5, 0, 0.52),
]

pairs = ["SPP1 - CD44", "CD274(PD-L1) - PDCD1", "CXCL12 - CXCR4", "VEGFA - KDR",
         "TGFB1 - TGFBR1", "MIF - CD74+CXCR4", "CCL2 - CCR2"]
routes = ["Tumor→Mac", "Tumor→CD8T", "CAF→Tumor", "Mac→CD8T", "CAF→Endo"]
rng = np.random.default_rng(19)
prob = np.array([
    [0.88, 0.22, 0.64, 0.79, 0.18],
    [0.15, 0.91, 0.12, 0.84, 0.08],
    [0.30, 0.42, 0.94, 0.35, 0.68],
    [0.24, 0.09, 0.31, 0.18, 0.92],
    [0.62, 0.55, 0.86, 0.71, 0.45],
    [0.74, 0.68, 0.40, 0.82, 0.25],
    [0.81, 0.19, 0.58, 0.32, 0.20],
])
neg_logp = np.clip(prob * 4.5 + rng.uniform(0.3, 1.2, prob.shape), 0.5, 5.5)

fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.2, 5.2), dpi=300, gridspec_kw={"width_ratios": [1, 1.25]})
angles = np.linspace(0, 2 * np.pi, len(cells), endpoint=False) + np.pi / 6
pos = np.column_stack([np.cos(angles), np.sin(angles)])
for s, t, w in edges:
    arr = FancyArrowPatch(pos[s] * 0.88, pos[t] * 0.88, connectionstyle="arc3,rad=0.22",
                          arrowstyle="-|>,head_length=6,head_width=3.5",
                          lw=0.8 + 3.2 * w, color=colors[s], alpha=0.68)
    ax1.add_patch(arr)
for i, (name, col) in enumerate(zip(cells, colors)):
    ax1.scatter(pos[i, 0], pos[i, 1], s=420, color=col, edgecolors="white", lw=2, zorder=4)
    ax1.text(pos[i, 0] * 1.24, pos[i, 1] * 1.20, name, ha="center", va="center", fontsize=9.5, fontweight="bold")
ax1.set_xlim(-1.48, 1.48); ax1.set_ylim(-1.42, 1.42); ax1.set_aspect("equal"); ax1.axis("off")
ax1.set_title("Cell-Cell Interaction Network", fontsize=11.5, fontweight="bold")

yy, xx = np.mgrid[0:len(pairs), 0:len(routes)]
sc = ax2.scatter(xx.ravel(), yy.ravel(), s=30 + neg_logp.ravel() * 48, c=prob.ravel(),
                 cmap="YlOrRd", edgecolors="#1e293b", lw=0.6, vmin=0, vmax=1.0)
ax2.set_xticks(range(len(routes))); ax2.set_xticklabels(routes, rotation=24, ha="right", fontsize=9)
ax2.set_yticks(range(len(pairs))); ax2.set_yticklabels(pairs, fontsize=9, fontweight="bold")
ax2.grid(ls=":", color="#cbd5e1", alpha=0.65)
ax2.set_title("Significant Ligand-Receptor Pairs", fontsize=11.5, fontweight="bold")
ax2.spines[["top", "right"]].set_visible(False)
cbar = plt.colorbar(sc, ax=ax2, fraction=0.045, pad=0.03)
cbar.set_label("Comm. Probability", fontsize=9)

plt.tight_layout()
fig.savefig("results/cell_communication.png", dpi=300)
fig.savefig("results/cell_communication.svg")
print("Saved cell communication plot: results/cell_communication.png")
`,
  },
  {
    id: "pseudotime_velocity",
    title: "单细胞拟时序分化轨迹 & 动态基因趋势（Monocle3 / scVelo 风格）",
    category: "单细胞与微环境",
    language: "python",
    summary: "展示细胞从干细胞向双谱系分支分化的拟时序轨迹（Pseudotime），并同步绘制核心驱动基因沿拟时序的平滑动力学曲线与 95% 置信区间带。",
    tutorial: [
      "适用场景：发育生物学、细胞命运决定、肿瘤演进（Monocle3、Slingshot、Palantir、scVelo）。",
      "替换自己的数据：导出单细胞嵌入坐标 + pseudotime + 若干关键转录因子表达值即可直接替换。",
      "规范提示：轨迹图配感知均匀色阶（plasma/viridis），基因趋势图建议叠加置信区间阴影带以体现单细胞异质性。",
    ],
    code: `import os
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

os.makedirs("results", exist_ok=True)
rng = np.random.default_rng(33)

# Simulate branching developmental trajectory (Stem -> Branch A & Branch B)
t_stem = rng.uniform(0.0, 0.45, 260)
x_stem = t_stem * 5.0 + rng.normal(0, 0.22, len(t_stem))
y_stem = 0.2 * np.sin(t_stem * 6) + rng.normal(0, 0.22, len(t_stem))

t_a = rng.uniform(0.45, 1.0, 240)
x_a = 2.25 + (t_a - 0.45) * 4.8 + rng.normal(0, 0.24, len(t_a))
y_a = (t_a - 0.45) * 3.4 + rng.normal(0, 0.24, len(t_a))

t_b = rng.uniform(0.45, 1.0, 240)
x_b = 2.25 + (t_b - 0.45) * 4.5 + rng.normal(0, 0.24, len(t_b))
y_b = -(t_b - 0.45) * 3.1 + rng.normal(0, 0.24, len(t_b))

xs = np.concatenate([x_stem, x_a, x_b])
ys = np.concatenate([y_stem, y_a, y_b])
pt = np.concatenate([t_stem, t_a, t_b])

fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.8, 4.9), dpi=300)
sc = ax1.scatter(xs, ys, c=pt, cmap="plasma", s=16, alpha=0.82, edgecolors="none")
# Principal curves
ts1 = np.linspace(0, 0.45, 40)
ts2 = np.linspace(0.45, 1.0, 40)
ax1.plot(ts1 * 5.0, 0.2 * np.sin(ts1 * 6), color="#0f172a", lw=2.6)
ax1.plot(2.25 + (ts2 - 0.45) * 4.8, (ts2 - 0.45) * 3.4, color="#0f172a", lw=2.6)
ax1.plot(2.25 + (ts2 - 0.45) * 4.5, -(ts2 - 0.45) * 3.1, color="#0f172a", lw=2.6)
ax1.scatter([0.05, 2.25], [0.0, 0.0], s=95, c=["#22c55e", "#facc15"], edgecolors="#0f172a", lw=1.4, zorder=5)
ax1.text(0.1, -0.55, "Root (Stem)", fontsize=8.5, fontweight="bold")
ax1.text(4.8, 2.05, "Lineage A", fontsize=9, fontweight="bold", color="#7e22ce")
ax1.text(4.7, -1.95, "Lineage B", fontsize=9, fontweight="bold", color="#be123c")
ax1.set_xlabel("Trajectory Dim 1"); ax1.set_ylabel("Trajectory Dim 2")
ax1.set_title("Branching Pseudotime Trajectory", fontsize=11.5, fontweight="bold")
ax1.spines[["top", "right"]].set_visible(False)
cbar = plt.colorbar(sc, ax=ax1, fraction=0.045, pad=0.02)
cbar.set_label("Pseudotime", fontsize=9)

grid = np.linspace(0, 1, 100)
curves = [
    ("SOX2 (Stem)", 3.2 * np.exp(-4.2 * grid) + 0.2, "#2563eb"),
    ("MKI67 (Prolif.)", 2.6 * np.exp(-((grid - 0.42) / 0.18) ** 2) + 0.25, "#f59e0b"),
    ("GATA3 (Lineage A)", 2.9 / (1 + np.exp(-10 * (grid - 0.58))) + 0.15, "#e11d48"),
    ("KRT19 (Lineage B)", 2.4 / (1 + np.exp(-9 * (grid - 0.68))) + 0.1, "#10b981"),
]
for label, y, col in curves:
    ci = 0.18 + 0.08 * np.sin(grid * np.pi)
    ax2.plot(grid, y, color=col, lw=2.3, label=label)
    ax2.fill_between(grid, np.maximum(0, y - ci), y + ci, color=col, alpha=0.14)
ax2.axvline(0.45, color="#64748b", ls="--", lw=1.0)
ax2.text(0.46, 3.35, "Branch Point", fontsize=8.5, color="#475569")
ax2.set_xlabel("Pseudotime (0 → 1)"); ax2.set_ylabel("Smoothed Expression (log1p)")
ax2.set_title("Dynamic Driver Gene Trends (±95% CI)", fontsize=11.5, fontweight="bold")
ax2.legend(frameon=False, fontsize=8.5, loc="upper right")
ax2.spines[["top", "right"]].set_visible(False)

plt.tight_layout()
fig.savefig("results/pseudotime_velocity.png", dpi=300)
fig.savefig("results/pseudotime_velocity.svg")
print("Saved pseudotime plot: results/pseudotime_velocity.png")
`,
  },
  {
    id: "tme_infiltration",
    title: "肿瘤免疫微环境组分堆叠 + 差异浸润棒棒糖图（TME / CIBERSORT）",
    category: "单细胞与微环境",
    language: "python",
    summary: "展示免疫治疗响应 vs 耐药队列（或肿瘤 vs 正常）的细胞组分堆叠柱状图，以及组间显著差异浸润细胞的发散棒棒糖图（Wilcoxon 检验）。",
    tutorial: [
      "适用场景：CIBERSORTx、xCell、EPIC、MCP-counter 反卷积分析或单细胞样本级细胞比例对比。",
      "替换自己的数据：将样本 × 细胞类型比例矩阵（每行和为 1）及分组标签填入即可直接绘制并自动做 Mann-Whitney U 检验。",
      "规范提示：样本多时按核心细胞比例或组别排序展示，右侧棒棒糖图直观凸显上调/下调最显著的免疫细胞。",
    ],
    code: `import os
import numpy as np
import pandas as pd
from scipy.stats import mannwhitneyu
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

os.makedirs("results", exist_ok=True)
rng = np.random.default_rng(55)
cell_types = ["CD8+ T", "CD4+ T", "M1 Macrophage", "M2 Macrophage", "Treg", "NK Cell", "B Cell", "CAF"]
palette = ["#2563eb", "#60a5fa", "#10b981", "#f97316", "#a855f7", "#06b6d4", "#eab308", "#94a3b8"]

n_r, n_nr = 10, 10
r_mat = rng.dirichlet([4.2, 2.5, 2.8, 1.1, 0.9, 2.0, 1.8, 1.2], n_r)
nr_mat = rng.dirichlet([1.3, 1.8, 1.0, 4.0, 2.8, 1.0, 1.2, 3.6], n_nr)
mat = np.vstack([r_mat, nr_mat])
samples = [f"R{i+1}" for i in range(n_r)] + [f"NR{i+1}" for i in range(n_nr)]

diffs, pvals = [], []
for j in range(len(cell_types)):
    diffs.append((r_mat[:, j].mean() - nr_mat[:, j].mean()) * 100)
    _, p = mannwhitneyu(r_mat[:, j], nr_mat[:, j])
    pvals.append(p)
order = np.argsort(diffs)

fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.2, 5.0), dpi=300, gridspec_kw={"width_ratios": [1.35, 1]})
bottom = np.zeros(len(samples))
x = np.arange(len(samples))
for j, (ct, col) in enumerate(zip(cell_types, palette)):
    ax1.bar(x, mat[:, j] * 100, bottom=bottom, color=col, width=0.82, label=ct, edgecolor="white", lw=0.4)
    bottom += mat[:, j] * 100
ax1.axvline(n_r - 0.5, color="#0f172a", ls="--", lw=1.4)
ax1.text(n_r / 2 - 0.5, 103, "Responder (n=10)", ha="center", fontsize=9, fontweight="bold", color="#1d4ed8")
ax1.text(n_r + n_nr / 2 - 0.5, 103, "Non-Responder (n=10)", ha="center", fontsize=9, fontweight="bold", color="#be123c")
ax1.set_xticks(x); ax1.set_xticklabels(samples, rotation=45, ha="right", fontsize=8)
ax1.set_ylim(0, 112); ax1.set_ylabel("Cell Fraction (%)")
ax1.set_title("TME Immune Composition per Sample", fontsize=11.5, fontweight="bold")
ax1.legend(frameon=False, ncol=4, loc="lower center", bbox_to_anchor=(0.5, -0.24), fontsize=8)
ax1.spines[["top", "right"]].set_visible(False)

y = np.arange(len(cell_types))
s_diffs = [diffs[i] for i in order]
s_names = [cell_types[i] for i in order]
s_pvals = [pvals[i] for i in order]
lcols = ["#2563eb" if d >= 0 else "#e11d48" for d in s_diffs]
ax2.axvline(0, color="#64748b", lw=1.0)
ax2.hlines(y, 0, s_diffs, color=lcols, lw=2.4, alpha=0.85)
ax2.scatter(s_diffs, y, color=lcols, s=75, zorder=3, edgecolors="white", lw=0.8)
for yi, d, p in zip(y, s_diffs, s_pvals):
    star = "***" if p < 0.001 else "**" if p < 0.01 else "*" if p < 0.05 else "ns"
    off = 0.8 if d >= 0 else -0.8
    ax2.text(d + off, yi, star, va="center", ha="left" if d >= 0 else "right", fontsize=8.5, fontweight="bold")
ax2.set_yticks(y); ax2.set_yticklabels(s_names, fontsize=9)
ax2.set_xlabel("Δ Mean Fraction (%): Responder − Non-Responder")
ax2.set_title("Differential Infiltration (Mann-Whitney)", fontsize=11.5, fontweight="bold")
ax2.set_xlim(min(s_diffs) - 4.5, max(s_diffs) + 4.5)
ax2.spines[["top", "right"]].set_visible(False)

plt.tight_layout()
fig.savefig("results/tme_infiltration.png", dpi=300, bbox_inches="tight")
fig.savefig("results/tme_infiltration.svg", bbox_inches="tight")
print("Saved TME infiltration plot: results/tme_infiltration.png")
`,
  },
  {
    id: "multiomics_integration",
    title: "多组学整合联合热图（RNA + ATAC 表观 + 代谢通路一致性）",
    category: "多组学与表观",
    language: "python",
    summary: "Nature/Cell 多组学分子分型经典复合热图：共享样本分型色带，纵向对齐展示转录组、表观 ATAC-seq 与代谢组特征模块的协同变化。",
    tutorial: [
      "适用场景：多组学分型（MOFA2、SNF、iCluster、Seurat WNN）、转录组 + 蛋白组/代谢组/表观组联合展示。",
      "替换自己的数据：将三层组学按统一样本列顺序做行 Z-score 标准化后分别替换 rna、atac、metab 矩阵即可。",
      "规范提示：不同组学层使用区分度清晰且色盲友好的独立色阶，顶部共享分子分型色带，一眼呈现跨层耦合规律。",
    ],
    code: `import os
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.gridspec import GridSpec

os.makedirs("results", exist_ok=True)
rng = np.random.default_rng(77)
n_samp = 30  # 10 per subtype: C1, C2, C3
subtypes = np.array([0] * 10 + [1] * 10 + [2] * 10)

def make_block(n_feat, shift_scale=1.6):
    m = rng.normal(0, 0.55, (n_feat, n_samp))
    per = n_feat // 3
    for k in range(3):
        m[k * per:(k + 1) * per, k * 10:(k + 1) * 10] += shift_scale
    return np.clip((m - m.mean(axis=1, keepdims=True)) / (m.std(axis=1, keepdims=True) + 1e-6), -2.5, 2.5)

rna = make_block(12, 1.8)
atac = make_block(9, 1.5)
metab = make_block(9, 1.4)

fig = plt.figure(figsize=(10.6, 7.6), dpi=300)
gs = GridSpec(4, 2, height_ratios=[0.18, 1.2, 0.9, 0.9], width_ratios=[1, 0.04], hspace=0.22, wspace=0.05)

ax_top = fig.add_subplot(gs[0, 0])
st_colors = np.array([[0.88, 0.11, 0.28], [0.15, 0.39, 0.92], [0.06, 0.72, 0.51]])[subtypes][None, :, :]
ax_top.imshow(st_colors, aspect="auto")
ax_top.set_xticks([4.5, 14.5, 24.5]); ax_top.set_xticklabels(["Subtype C1 (n=10)", "Subtype C2 (n=10)", "Subtype C3 (n=10)"], fontsize=9.5, fontweight="bold")
ax_top.xaxis.tick_top(); ax_top.set_yticks([])
ax_top.set_title("Multi-Omics Molecular Subtyping (Aligned Samples)", fontsize=12, fontweight="bold", pad=22)

layers = [
    (1, rna, "RdBu_r", "Transcriptome\\n(RNA Z-score)", [f"RNA_{i+1}" for i in range(rna.shape[0])]),
    (2, atac, "PuOr_r", "Epigenome\\n(ATAC Peak)", [f"Peak_{i+1}" for i in range(atac.shape[0])]),
    (3, metab, "BrBG", "Metabolome\\n(LC-MS)", [f"Metab_{i+1}" for i in range(metab.shape[0])]),
]
for row_i, mat, cmap, title, ylabs in layers:
    ax = fig.add_subplot(gs[row_i, 0])
    cax = fig.add_subplot(gs[row_i, 1])
    im = ax.imshow(mat, cmap=cmap, vmin=-2.2, vmax=2.2, aspect="auto")
    for b in (9.5, 19.5):
        ax.axvline(b, color="white", lw=1.8)
    ax.set_yticks(range(len(ylabs))); ax.set_yticklabels(ylabs, fontsize=7.5)
    ax.set_ylabel(title, fontsize=9, fontweight="bold")
    if row_i == 3:
        ax.set_xlabel("Patient Cohort (Aligned Across 3 Omics Layers)", fontsize=9.5)
        ax.set_xticks(range(0, n_samp, 5)); ax.set_xticklabels([f"P{i+1}" for i in range(0, n_samp, 5)], fontsize=8)
    else:
        ax.set_xticks([])
    plt.colorbar(im, cax=cax)

fig.savefig("results/multiomics_integration.png", dpi=300, bbox_inches="tight")
fig.savefig("results/multiomics_integration.svg", bbox_inches="tight")
print("Saved multi-omics heatmap: results/multiomics_integration.png")
`,
  },
  {
    id: "epigenomics_track",
    title: "表观组染色质信号轨 + TSS ± 3kb 富集曲线（ATAC-seq / ChIP-seq）",
    category: "多组学与表观",
    language: "python",
    summary: "复现 IGV + deepTools 经典双联图：左图展示基因位点多轨染色质开放/组蛋白修饰峰（Treatment vs Control）及外显子模型，右图展示全基因组 TSS ± 3 kb 信号聚合曲线。",
    tutorial: [
      "适用场景：ATAC-seq、ChIP-seq（H3K27ac / H3K4me3）、CUT&Tag、CUT&RUN 表观调控研究。",
      "替换自己的数据：用 pyBigWig / deepTools computeMatrix 导出区间覆盖数组及 TSS 矩阵即可直接替换绘制出版级矢量图。",
      "规范提示：同一修饰的 Treatment 与 Control 轨道务必锁定相同 Y 轴上限（如 0–40 RPKM），保证视觉可比性。",
    ],
    code: `import os
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as patches
from matplotlib.gridspec import GridSpec

os.makedirs("results", exist_ok=True)
rng = np.random.default_rng(88)
x = np.linspace(127.730, 127.746, 500)  # chr8 MYC locus (Mb)

def peaks(x, centers, heights, widths):
    y = rng.uniform(0.5, 1.8, len(x))
    for c, h, w in zip(centers, heights, widths):
        y += h * np.exp(-0.5 * ((x - c) / w) ** 2)
    return y

atac_trt = peaks(x, [127.7345, 127.7362, 127.7418], [34, 24, 19], [0.00045, 0.00038, 0.00050])
atac_ctl = peaks(x, [127.7345, 127.7362, 127.7418], [13, 11, 14], [0.00045, 0.00038, 0.00050])
h3k_trt = peaks(x, [127.7348, 127.7366, 127.7415], [29, 31, 15], [0.00075, 0.00070, 0.00080])
h3k_ctl = peaks(x, [127.7348, 127.7366, 127.7415], [11, 12, 12], [0.00075, 0.00070, 0.00080])

fig = plt.figure(figsize=(12.2, 5.4), dpi=300)
gs = GridSpec(5, 2, height_ratios=[1, 1, 1, 1, 0.45], width_ratios=[1.45, 1], hspace=0.18, wspace=0.26)

tracks = [
    (0, atac_trt, "#e11d48", "ATAC Treat"),
    (1, atac_ctl, "#64748b", "ATAC Ctrl"),
    (2, h3k_trt, "#0284c7", "H3K27ac Treat"),
    (3, h3k_ctl, "#94a3b8", "H3K27ac Ctrl"),
]
for idx, sig, col, lab in tracks:
    ax = fig.add_subplot(gs[idx, 0])
    ax.axvspan(127.7336, 127.7374, color="#fef08a", alpha=0.35)
    ax.fill_between(x, 0, sig, color=col, alpha=0.82)
    ax.set_ylim(0, 40); ax.set_xlim(x[0], x[-1])
    ax.set_yticks([0, 40]); ax.set_ylabel(lab, fontsize=8, fontweight="bold", rotation=0, ha="right", va="center", labelpad=8)
    ax.set_xticks([]); ax.spines[["top", "right"]].set_visible(False)
    if idx == 0:
        ax.set_title("Chromatin Signal Tracks (chr8: MYC Enhancer / Promoter)", fontsize=11, fontweight="bold")

ax_g = fig.add_subplot(gs[4, 0])
ax_g.plot([127.7355, 127.7428], [0.5, 0.5], color="#0f172a", lw=1.6)
for s, e in [(127.7355, 127.7362), (127.7382, 127.7393), (127.7412, 127.7428)]:
    ax_g.add_patch(patches.Rectangle((s, 0.25), e - s, 0.5, fc="#1d4ed8", ec="#0f172a", lw=0.6))
ax_g.text(127.739, -0.05, "MYC →", ha="center", va="top", fontsize=8.5, fontweight="bold", style="italic")
ax_g.set_xlim(x[0], x[-1]); ax_g.set_ylim(-0.3, 1.0); ax_g.set_yticks([])
ax_g.set_xlabel("Genomic Coordinate chr8 (Mb)", fontsize=9)
ax_g.spines[["top", "right", "left"]].set_visible(False)

# Right: TSS ± 3 kb metagene profile
ax_r = fig.add_subplot(gs[:, 1])
dist = np.linspace(-3.0, 3.0, 200)
p_trt = 3.2 + 24.5 * np.exp(-0.5 * (dist / 0.42) ** 2) + 4.2 * np.exp(-0.5 * ((dist - 0.65) / 0.55) ** 2)
p_ctl = 2.8 + 13.5 * np.exp(-0.5 * (dist / 0.45) ** 2) + 2.1 * np.exp(-0.5 * ((dist - 0.65) / 0.55) ** 2)
ax_r.plot(dist, p_trt, color="#e11d48", lw=2.4, label="Treatment ATAC-seq")
ax_r.fill_between(dist, p_trt - 1.6, p_trt + 1.6, color="#e11d48", alpha=0.16)
ax_r.plot(dist, p_ctl, color="#475569", lw=2.2, label="Control ATAC-seq")
ax_r.fill_between(dist, p_ctl - 1.1, p_ctl + 1.1, color="#475569", alpha=0.15)
ax_r.axvline(0, color="#94a3b8", ls="--", lw=1.0)
ax_r.set_xticks([-3, -1.5, 0, 1.5, 3]); ax_r.set_xticklabels(["-3 kb", "-1.5", "TSS", "+1.5", "+3 kb"])
ax_r.set_ylabel("Mean Normalized Signal (RPKM)")
ax_r.set_title("TSS ± 3 kb Accessibility Profile", fontsize=11, fontweight="bold")
ax_r.legend(frameon=False, loc="upper right", fontsize=9)
ax_r.spines[["top", "right"]].set_visible(False)

fig.savefig("results/epigenomics_track.png", dpi=300, bbox_inches="tight")
fig.savefig("results/epigenomics_track.svg", bbox_inches="tight")
print("Saved epigenomics track plot: results/epigenomics_track.png")
`,
  },
  {
    id: "pymol-ligand-pocket",
    title: "PyMOL 蛋白-配体结合口袋与氢键渲染",
    category: "结构生物与对接",
    language: "python",
    summary: "生成可执行的 PyMOL 渲染脚本（卡通结构 + 结合口袋棒状 + 氢键虚线），并输出蛋白-配体接触距离热图与最近接触点图；本机无 PyMOL 时自动降级为 2D 接触图。",
    tutorial: [
      "适用场景：蛋白-配体结合模式、氢键网络与结合口袋残基展示（1STP 链霉亲和素-生物素示例）。",
      "替换自己的结构：修改脚本顶部 PDB_ID 与 LIGAND_RESN；本机装有 PyMOL 时会自动渲染并保存 300 dpi 图像与会话文件。",
      "无 PyMOL 也能用：matplotlib 接触图不依赖任何结构软件即可离线出图，白色圆点标出 3.2 Å 以内氢键。",
    ],
    code: `import os
import shutil
import subprocess
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.gridspec import GridSpec
from matplotlib.lines import Line2D

os.makedirs("results", exist_ok=True)
plt.rcParams.update({
    "font.family": "sans-serif",
    "font.sans-serif": ["Arial", "Helvetica", "DejaVu Sans"],
    "axes.unicode_minus": False,
    "figure.facecolor": "white",
    "axes.facecolor": "white",
    "savefig.facecolor": "white",
    "axes.edgecolor": "#334155",
    "axes.linewidth": 0.8,
    "xtick.color": "#334155",
    "ytick.color": "#334155",
    "text.color": "#0F172A",
})

NPG_RED, NPG_CYAN, NPG_TEAL, NPG_NAVY, NPG_SALMON = "#E64B35", "#4DBBD5", "#00A087", "#3C5488", "#F39B7F"
SLATE, NEUTRAL = "#334155", "#CBD5E1"

# === 1. 生成 PyMOL 渲染脚本（本机有 PyMOL 时自动执行，无则用下方 2D 接触图兜底）===
PDB_ID = "1STP"          # 示例：链霉亲和素-生物素复合物；可换成你的 PDB 文件
LIGAND_RESN = "BTN"
PML = f"""reinitialize
fetch {PDB_ID}, async=0
remove solvent
remove hydrogens
hide everything
show cartoon, polymer
color marine, polymer
show sticks, resn {LIGAND_RESN}
color yellow, resn {LIGAND_RESN}
select pocket, byres (polymer within 4.0 of resn {LIGAND_RESN})
show sticks, pocket
color cyan, pocket
distance hbonds, resn {LIGAND_RESN}, pocket, 3.5
hide labels, hbonds
set dash_color, red
set dash_gap, 0.25
set ray_opaque_background, 1
bg_color white
orient resn {LIGAND_RESN}
ray 1600, 1200
png results/1stp_pocket.png, dpi=300
save results/1stp_pocket.pse
"""
with open("results/1stp_pocket.pml", "w", encoding="utf-8") as fh:
    fh.write(PML)

pymol_exe = shutil.which("pymol") or shutil.which("pymol.exe")
if pymol_exe:
    try:
        subprocess.run([pymol_exe, "-cq", "results/1stp_pocket.pml"], check=True, timeout=180)
        print("PyMOL 渲染完成：results/1stp_pocket.png")
    except Exception as exc:
        print(f"PyMOL 执行失败（{exc}），改用 2D 接触图兜底")
else:
    print("未检测到 PyMOL 可执行文件，使用 2D 接触图兜底（已生成 results/1stp_pocket.pml）")

# === 2. 蛋白-配体接触距离矩阵（2D fallback，基于 1STP 结合口袋典型接触）===
residues = ["Asn23", "Ser27", "Tyr43", "Ser45", "Asn49", "Ser88", "Thr90", "Trp120", "Asp128"]
ligand_atoms = ["BTN-N1", "BTN-C2", "BTN-S1", "BTN-C4", "BTN-N2", "BTN-O2"]
dist = np.array([
    [2.8, 3.6, 4.1, 4.4, 5.2, 5.4],
    [3.1, 3.4, 3.9, 4.2, 4.9, 5.1],
    [3.0, 3.5, 3.8, 4.0, 4.6, 4.8],
    [2.9, 3.2, 3.7, 4.3, 4.8, 5.0],
    [2.7, 3.3, 4.0, 4.5, 4.7, 5.3],
    [3.2, 3.1, 3.6, 4.1, 4.5, 4.9],
    [2.8, 3.4, 4.2, 4.6, 5.0, 5.5],
    [3.5, 3.7, 4.0, 4.3, 4.4, 4.7],
    [2.9, 3.6, 4.3, 4.8, 5.1, 5.2],
])

fig = plt.figure(figsize=(11.6, 4.7), dpi=300)
gs = GridSpec(1, 2, width_ratios=[1.2, 1.0], wspace=0.36)

ax1 = fig.add_subplot(gs[0, 0])
cmap = LinearSegmentedColormap.from_list("npg_contact", ["#7F2A1D", NPG_RED, NPG_SALMON, "#F8FAFC"])
im = ax1.imshow(dist, cmap=cmap, vmin=2.4, vmax=5.6, aspect="auto")
hb = np.argwhere(dist < 3.2)
ax1.scatter(hb[:, 1], hb[:, 0], s=24, facecolors="none", edgecolors="white", linewidths=1.0)
ax1.set_xticks(range(len(ligand_atoms)))
ax1.set_xticklabels(ligand_atoms, rotation=35, ha="right", fontsize=8.5)
ax1.set_yticks(range(len(residues)))
ax1.set_yticklabels(residues, fontsize=9)
ax1.set_xlabel("Biotin (BTN) atoms", fontsize=9.5)
ax1.set_ylabel("Streptavidin pocket residues", fontsize=9.5)
for side in ax1.spines.values():
    side.set_visible(False)
ax1.tick_params(length=0, pad=4)
ax1.set_title("Protein–ligand contact map", loc="left", fontsize=10.5, fontweight="bold", pad=14)
ax1.text(-0.16, 1.085, "a", transform=ax1.transAxes, fontsize=12, fontweight="bold", va="bottom", ha="left")
cbar = fig.colorbar(im, ax=ax1, fraction=0.045, pad=0.03, shrink=0.82)
cbar.set_label("Distance (Å)", fontsize=9)
cbar.outline.set_visible(False)
cbar.ax.tick_params(length=0, labelsize=8, colors=SLATE)

ax2 = fig.add_subplot(gs[0, 1])
min_dist = dist.min(axis=1)
order = np.argsort(min_dist)
vals = min_dist[order]
names = [residues[i] for i in order]
y = np.arange(len(vals))
dot_cols = [NPG_RED if v < 3.2 else NPG_CYAN if v < 3.6 else NEUTRAL for v in vals]
ax2.hlines(y, 2.4, vals, color=NEUTRAL, lw=1.4, zorder=1)
ax2.scatter(vals, y, s=46, c=dot_cols, zorder=3, edgecolors="white", linewidths=0.6)
ax2.axvline(3.5, color="#94A3B8", ls="--", lw=1.0, zorder=0)
ax2.text(3.55, -0.78, "3.5 Å", fontsize=8, color=SLATE, va="center")
ax2.set_yticks(y)
ax2.set_yticklabels(names, fontsize=9)
ax2.set_ylim(len(vals) - 0.4, -1.0)
ax2.set_xlim(2.4, 4.0)
ax2.set_xlabel("Closest contact distance (Å)", fontsize=9.5)
ax2.set_title("Closest contact per residue", loc="left", fontsize=10.5, fontweight="bold", pad=14)
ax2.text(-0.10, 1.085, "b", transform=ax2.transAxes, fontsize=12, fontweight="bold", va="bottom", ha="left")
ax2.spines[["top", "right"]].set_visible(False)
ax2.tick_params(length=2.5, pad=3)
ax2.legend(
    handles=[
        Line2D([], [], marker="o", ls="", color=NPG_RED, markersize=6.5, label="H-bond"),
        Line2D([], [], marker="o", ls="", color=NPG_CYAN, markersize=6.5, label="van der Waals"),
        Line2D([], [], marker="o", ls="", color=NEUTRAL, markersize=6.5, label="Weak"),
    ],
    frameon=False, fontsize=8, loc="lower right", handletextpad=0.4, borderaxespad=0.2,
)

plt.subplots_adjust(left=0.10, right=0.985, top=0.90, bottom=0.21)
fig.savefig("results/pymol_ligand_pocket.png", dpi=300, bbox_inches="tight", facecolor="white")
fig.savefig("results/pymol_ligand_pocket.svg", bbox_inches="tight", facecolor="white")
print("Saved: results/pymol_ligand_pocket.png / .svg and results/1stp_pocket.pml")
`,
  },
  {
    id: "vina-docking-affinity",
    title: "分子对接结合能与残基互作图（AutoDock Vina）",
    category: "结构生物与对接",
    language: "python",
    summary: "展示 Vina 9 个对接构象的结合能排序与活性阈值，并按 vdW / 静电 / 氢键拆分关键口袋残基的互作贡献，脚本同时输出预测 Ki 与 CSV。",
    tutorial: [
      "适用场景：AutoDock Vina 对接结果筛选、最佳构象选择与结合模式机理解释。",
      "替换自己的数据：将 Vina 输出整理为含 mode、affinity 两列的 CSV 填入 DATA_FILE；残基能量分解数组按你的体系替换。",
      "规范提示：结合能越负越稳定，常用 −7.0 kcal/mol 作为活性筛选线；Ki 由 ΔG 换算，仅作参考。",
    ],
    code: `import os
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.gridspec import GridSpec

os.makedirs("results", exist_ok=True)
plt.rcParams.update({
    "font.family": "sans-serif",
    "font.sans-serif": ["Arial", "Helvetica", "DejaVu Sans"],
    "axes.unicode_minus": False,
    "figure.facecolor": "white",
    "axes.facecolor": "white",
    "savefig.facecolor": "white",
    "axes.edgecolor": "#334155",
    "axes.linewidth": 0.8,
    "xtick.color": "#334155",
    "ytick.color": "#334155",
    "text.color": "#0F172A",
})

NPG_RED, NPG_CYAN, NPG_TEAL, NPG_NAVY, NPG_SALMON = "#E64B35", "#4DBBD5", "#00A087", "#3C5488", "#F39B7F"
SLATE, NEUTRAL = "#334155", "#CBD5E1"

# === 1. 读取 AutoDock Vina 对接结果（留空则用演示数据）===
DATA_FILE = ""  # 可填 results/docking_results.csv（需含 mode, affinity 两列）

if DATA_FILE and os.path.exists(DATA_FILE):
    poses = pd.read_csv(DATA_FILE)
else:
    poses = pd.DataFrame({
        "mode": np.arange(1, 10),
        "affinity": np.array([-8.9, -8.5, -8.2, -7.8, -7.5, -7.2, -6.9, -6.6, -6.3]),
        "rmsd_lb": np.array([0.0, 0.42, 0.71, 1.08, 1.35, 1.62, 2.04, 2.51, 3.18]),
        "rmsd_ub": np.array([0.0, 1.36, 1.92, 2.45, 2.88, 3.24, 3.71, 4.12, 4.86]),
    })
    poses.to_csv("results/docking_results.csv", index=False)

best = poses.loc[poses["affinity"].idxmin()]
kc = 0.001987 * 298.15  # kcal/mol
ki_um = np.exp(best["affinity"] / kc) * 1e6

# === 2. 关键口袋残基的结合能分解（vdW / 静电 / 氢键，单位 kcal/mol）===
residues = ["Ile10", "Leu22", "Ala31", "Val45", "Phe58", "Met72", "Leu86", "Tyr95", "Asp112", "Arg118"]
vdw = np.array([-2.4, -1.8, -1.2, -2.1, -1.5, -1.0, -1.7, -0.9, -0.8, -1.1])
elec = np.array([-0.2, 0.0, 0.0, -0.1, -0.3, 0.0, -0.1, -0.1, -1.6, -0.9])
hbond = np.array([0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, -0.6, -0.9, -0.7])
total = vdw + elec + hbond
order = np.argsort(total)

fig = plt.figure(figsize=(11.4, 4.6), dpi=300)
gs = GridSpec(1, 2, width_ratios=[1.0, 1.32], wspace=0.34)

# Panel a: 对接构象结合能排序
ax1 = fig.add_subplot(gs[0, 0])
cols = [NPG_RED if i == 0 else NPG_NAVY if v <= -7.0 else NEUTRAL for i, v in enumerate(poses["affinity"])]
ax1.bar(poses["mode"], poses["affinity"], color=cols, width=0.66)
ax1.axhline(-7.0, color="#94A3B8", ls="--", lw=1.0)
ax1.text(0.55, -6.86, "−7.0", fontsize=8, color=SLATE, va="bottom")
ax1.text(best["mode"], best["affinity"] - 0.28, f"{best['affinity']:.1f}", ha="center", va="top",
         fontsize=8.5, fontweight="bold", color=NPG_RED)
ax1.set_ylim(min(poses["affinity"]) - 1.2, 0.35)
ax1.set_xticks(poses["mode"])
ax1.set_xlabel("Docking pose", fontsize=9.5)
ax1.set_ylabel("Binding affinity (kcal/mol)", fontsize=9.5)
ax1.set_title("Pose ranking", loc="left", fontsize=10.5, fontweight="bold", pad=14)
ax1.text(-0.13, 1.085, "a", transform=ax1.transAxes, fontsize=12, fontweight="bold", va="bottom", ha="left")
ax1.spines[["top", "right"]].set_visible(False)
ax1.tick_params(length=2.5, pad=3)

# Panel b: 残基互作能量分解
ax2 = fig.add_subplot(gs[0, 1])
y = np.arange(len(residues))
ax2.barh(y, vdw[order], color=NPG_NAVY, height=0.62, label="van der Waals")
ax2.barh(y, elec[order], left=vdw[order], color=NPG_SALMON, height=0.62, label="Electrostatic")
ax2.barh(y, hbond[order], left=vdw[order] + elec[order], color=NPG_RED, height=0.62, label="H-bond")
ax2.axvline(0, color="#94A3B8", lw=0.8)
ax2.set_yticks(y)
ax2.set_yticklabels([residues[i] for i in order], fontsize=9)
ax2.set_xlim(min(total) - 0.35, 0.25)
ax2.set_xlabel("Interaction energy (kcal/mol)", fontsize=9.5)
ax2.set_title("Per-residue energy decomposition", loc="left", fontsize=10.5, fontweight="bold", pad=14)
ax2.text(-0.10, 1.085, "b", transform=ax2.transAxes, fontsize=12, fontweight="bold", va="bottom", ha="left")
ax2.legend(frameon=False, fontsize=8, loc="upper left", handlelength=1.1, borderaxespad=0.2)
ax2.spines[["top", "right"]].set_visible(False)
ax2.tick_params(length=2.5, pad=3)

plt.subplots_adjust(left=0.085, right=0.985, top=0.90, bottom=0.16)
fig.savefig("results/vina_docking_affinity.png", dpi=300, bbox_inches="tight", facecolor="white")
fig.savefig("results/vina_docking_affinity.svg", bbox_inches="tight", facecolor="white")
pd.DataFrame({"residue": residues, "vdw": vdw, "electrostatic": elec, "hbond": hbond, "total": total}) \\
    .sort_values("total").to_csv("results/residue_energy.csv", index=False)
print(f"Saved: results/vina_docking_affinity.png / .svg | best={best['affinity']:.1f} kcal/mol | predicted Ki={ki_um:.2f} uM")
`,
  },
  {
    id: "protein-hydropathy-domain",
    title: "蛋白理化性质、亲疏水曲线（Kyte-Doolittle）与结构域图",
    category: "蛋白理化与进化",
    language: "python",
    summary: "对全长蛋白序列计算 Kyte-Doolittle 滑动窗口亲疏水曲线、结构域架构、氨基酸组成与 MW / pI / GRAVY / 脂肪族指数等理化参数，一图输出四联面板。",
    tutorial: [
      "适用场景：蛋白序列基本性质评估、疏水簇与结构域定位、论文主图或补充材料。",
      "替换自己的数据：把 SEQ 换成你的蛋白序列（单字母氨基酸），并按 UniProt / InterPro 注释修改 DOMAINS 起止位点。",
      "规范提示：亲疏水窗口常用 7–11，pI 采用侧链 pKa 迭代求解；序列仅含标准 20 种氨基酸。",
    ],
    code: `import os
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.gridspec import GridSpec
from matplotlib.patches import FancyBboxPatch, Patch

os.makedirs("results", exist_ok=True)
plt.rcParams.update({
    "font.family": "sans-serif",
    "font.sans-serif": ["Arial", "Helvetica", "DejaVu Sans"],
    "axes.unicode_minus": False,
    "figure.facecolor": "white",
    "axes.facecolor": "white",
    "savefig.facecolor": "white",
    "axes.edgecolor": "#334155",
    "axes.linewidth": 0.8,
    "xtick.color": "#334155",
    "ytick.color": "#334155",
    "text.color": "#0F172A",
})

NPG_RED, NPG_CYAN, NPG_TEAL, NPG_NAVY, NPG_SALMON = "#E64B35", "#4DBBD5", "#00A087", "#3C5488", "#F39B7F"
SLATE, NEUTRAL = "#334155", "#CBD5E1"

# === 1. 输入序列（默认 TP53 / UniProt P04637 全长 393 aa，可替换为你的序列）===
SEQ = (
    "MEEPQSDPSVEPPLSQETFSDLWKLLPENNVLSPLPSQAMDDLMLSPDDIEQWFTEDPGPDEAPRMPEAAPPVAPAPAAPTPAAPAPAPSWPLSSSVPSQKTYQGSYGFRLGFLHSGTAKSVTCTYSPALNKMFCQLAKTCPVQLWVDSTPPPGTRVRAMAIYKQSQHMTEVVRRCPHHERCSDSDGLAPPQHLIRVEGNLRVEYLDDRNTFRHSVVVPYEPPEVGSDCTTIHYNYMCNSSCMGGMNRRPILTIITLEDSSGNLLGRNSFEVRVCACPGRDRRTEEENLRKKGEPHHELPPGSTKRALPNNTSSSPQPKKKPLDGEYFTLQIRGRERFEMFRELNEALELKDAQAGKEPGGSRAHSSHLKSKKGQSTSRHKKLMFKTEGPDSD"
)
SEQ = SEQ.strip().upper()
N = len(SEQ)

# 结构域注释（1-based，闭区间）：TAD / DBD / OD / CTD
DOMAINS = [
    ("TAD", 1, 61, NPG_SALMON),
    ("DBD", 94, 292, NPG_NAVY),
    ("OD", 323, 356, NPG_TEAL),
    ("CTD", 363, 393, NPG_CYAN),
]

# === 2. Kyte-Doolittle 亲疏水指数与滑动窗口平滑 ===
KD = {
    "A": 1.8, "R": -4.5, "N": -3.5, "D": -3.5, "C": 2.5, "Q": -3.5, "E": -3.5, "G": -0.4,
    "H": -3.2, "I": 4.5, "L": 3.8, "K": -3.9, "M": 1.9, "F": 2.8, "P": -1.6, "S": -0.8,
    "T": -0.7, "W": -0.9, "Y": -1.3, "V": 4.2,
}
WINDOW = 9
raw = np.array([KD.get(aa, 0.0) for aa in SEQ])
kernel = np.ones(WINDOW) / WINDOW
padded = np.pad(raw, (WINDOW // 2, WINDOW // 2), mode="edge")
smooth = np.convolve(padded, kernel, mode="valid")
pos = np.arange(1, N + 1)

# === 3. 理化性质计算（MW / pI / GRAVY / 脂肪族指数 / 芳香性）===
AA_MASS = {
    "A": 89.09, "R": 174.20, "N": 132.12, "D": 133.10, "C": 121.16, "Q": 146.15, "E": 147.13,
    "G": 75.07, "H": 155.16, "I": 131.17, "L": 131.17, "K": 146.19, "M": 149.21, "F": 165.19,
    "P": 115.13, "S": 105.09, "T": 119.12, "W": 204.23, "Y": 181.19, "V": 117.15,
}
mw_kda = (sum(AA_MASS[aa] for aa in SEQ) - (N - 1) * 18.015) / 1000.0
gravy = float(raw.mean())
aliphatic = 100.0 * (SEQ.count("A") / N + 2.9 * SEQ.count("V") / N + 3.9 * (SEQ.count("I") + SEQ.count("L")) / N)
aromaticity = (SEQ.count("F") + SEQ.count("W") + SEQ.count("Y")) / N

PKA_SIDE = {"D": 3.9, "E": 4.1, "C": 8.5, "Y": 10.1, "H": 6.5, "K": 10.8, "R": 12.5}

def net_charge(ph):
    q = 1.0 / (1.0 + 10 ** (ph - 8.6))          # N-terminus
    q -= 1.0 / (1.0 + 10 ** (3.6 - ph))         # C-terminus
    for aa, pka in PKA_SIDE.items():
        n = SEQ.count(aa)
        if aa in "KRH":
            q += n / (1.0 + 10 ** (ph - pka))
        else:
            q -= n / (1.0 + 10 ** (pka - ph))
    return q

lo, hi = 0.0, 14.0
for _ in range(80):
    mid = (lo + hi) / 2
    if net_charge(mid) > 0:
        lo = mid
    else:
        hi = mid
pi_value = (lo + hi) / 2

# === 4. 联合图：亲疏水曲线 + 结构域架构 + 氨基酸组成 + 性质汇总 ===
fig = plt.figure(figsize=(12.4, 7.0), dpi=300)
gs = GridSpec(3, 2, height_ratios=[1.45, 0.36, 1.0], width_ratios=[1.18, 1.0], hspace=0.62, wspace=0.24)

ax_h = fig.add_subplot(gs[0, :])
for name, s, e, col in DOMAINS:
    ax_h.axvspan(s, e, color=col, alpha=0.07, lw=0)
    ax_h.text((s + e) / 2, 4.55, name, ha="center", va="top", fontsize=8.5, color=col, fontweight="bold")
ax_h.fill_between(pos, 0, smooth, where=smooth >= 0, color=NPG_SALMON, alpha=0.50, interpolate=True, lw=0)
ax_h.fill_between(pos, 0, smooth, where=smooth < 0, color=NPG_CYAN, alpha=0.35, interpolate=True, lw=0)
ax_h.plot(pos, smooth, color=SLATE, lw=1.3)
ax_h.axhline(0, color=NEUTRAL, lw=0.8)
ax_h.set_xlim(1, N)
ax_h.set_ylim(-4.8, 4.8)
ax_h.set_xlabel("Residue position", fontsize=9.5)
ax_h.set_ylabel("Hydropathy index", fontsize=9.5)
ax_h.set_title("Hydropathy profile (Kyte–Doolittle, window 9)", loc="left", fontsize=10.5, fontweight="bold", pad=14)
ax_h.text(-0.045, 1.10, "a", transform=ax_h.transAxes, fontsize=12, fontweight="bold", va="bottom", ha="left")
ax_h.spines[["top", "right"]].set_visible(False)
ax_h.tick_params(length=2.5, pad=3)

ax_d = fig.add_subplot(gs[1, :])
ax_d.set_xlim(1, N)
ax_d.set_ylim(0, 1)
for name, s, e, col in DOMAINS:
    ax_d.add_patch(FancyBboxPatch((s, 0.28), e - s, 0.44, boxstyle="round,pad=0.0,rounding_size=4.0",
                                  mutation_aspect=0.053, fc=col, ec="none", alpha=0.92))
    ax_d.text((s + e) / 2, 0.50, name, ha="center", va="center", fontsize=8.2, color="white", fontweight="bold")
ax_d.set_yticks([])
ax_d.set_xlabel("Residue position", fontsize=9.5)
ax_d.set_title("Domain architecture", loc="left", fontsize=10.5, fontweight="bold", pad=10)
ax_d.text(-0.045, 1.08, "b", transform=ax_d.transAxes, fontsize=12, fontweight="bold", va="bottom", ha="left")
ax_d.spines[["top", "right", "left"]].set_visible(False)
ax_d.tick_params(length=2.5, pad=3)

ax_c = fig.add_subplot(gs[2, 0])
aas = list("ACDEFGHIKLMNPQRSTVWY")
freq = np.array([SEQ.count(aa) / N * 100 for aa in aas])
order = np.argsort(freq)[::-1]
aas_sorted = [aas[i] for i in order]
freq_sorted = freq[order]
bar_cols = [NPG_SALMON if KD[a] > 0 else NPG_CYAN for a in aas_sorted]
ax_c.bar(range(len(aas_sorted)), freq_sorted, color=bar_cols, width=0.72)
ax_c.set_xticks(range(len(aas_sorted)))
ax_c.set_xticklabels(aas_sorted, fontsize=8.5)
ax_c.set_ylabel("Frequency (%)", fontsize=9.5)
ax_c.set_xlabel("Amino acid", fontsize=9.5)
ax_c.set_title("Amino acid composition", loc="left", fontsize=10.5, fontweight="bold", pad=12)
ax_c.text(-0.085, 1.09, "c", transform=ax_c.transAxes, fontsize=12, fontweight="bold", va="bottom", ha="left")
ax_c.legend(handles=[Patch(fc=NPG_SALMON, label="Hydrophobic"), Patch(fc=NPG_CYAN, label="Hydrophilic")],
            frameon=False, fontsize=8, loc="upper right", handlelength=1.0, borderaxespad=0.2)
ax_c.spines[["top", "right"]].set_visible(False)
ax_c.tick_params(length=2.5, pad=3)

ax_p = fig.add_subplot(gs[2, 1])
ax_p.axis("off")
props = [
    ("Length", f"{N} aa"),
    ("Molecular weight", f"{mw_kda:.1f} kDa"),
    ("Theoretical pI", f"{pi_value:.2f}"),
    ("GRAVY", f"{gravy:.3f}"),
    ("Aliphatic index", f"{aliphatic:.1f}"),
    ("Aromaticity", f"{aromaticity:.3f}"),
]
ax_p.set_title("Physicochemical properties", loc="left", fontsize=10.5, fontweight="bold", pad=12)
ax_p.text(-0.10, 1.09, "d", transform=ax_p.transAxes, fontsize=12, fontweight="bold", va="bottom", ha="left")
for i, (k, v) in enumerate(props):
    yy = 0.88 - i * 0.155
    ax_p.text(0.02, yy, k, fontsize=9.4, color=SLATE, va="center", transform=ax_p.transAxes)
    ax_p.text(0.98, yy, v, fontsize=9.6, fontweight="bold", color="#0F172A", ha="right", va="center",
              family="monospace", transform=ax_p.transAxes)
    if i < len(props) - 1:
        ax_p.plot([0.02, 0.98], [yy - 0.068, yy - 0.068], color="#E2E8F0", lw=0.7, transform=ax_p.transAxes)

fig.subplots_adjust(left=0.065, right=0.985, top=0.92, bottom=0.08)
fig.savefig("results/protein_hydropathy_domain.png", dpi=300, bbox_inches="tight", facecolor="white")
fig.savefig("results/protein_hydropathy_domain.svg", bbox_inches="tight", facecolor="white")
print(f"Saved: results/protein_hydropathy_domain.png / .svg | MW={mw_kda:.1f} kDa pI={pi_value:.2f} GRAVY={gravy:.3f}")
`,
  },
  {
    id: "phylo-msa-motif",
    title: "进化树 + 序列保守性 / Motif 结构联合图",
    category: "蛋白理化与进化",
    language: "python",
    summary: "基于多序列比对计算一致性距离，并按 MEGA 中的 UPGMA 法构建进化树（也可在 MEGA 中改用 NJ / ML / MP 法建树），联动展示逐位点保守性曲线、Motif 区段与按氨基酸性质着色的比对矩阵。",
    tutorial: [
      "适用场景：直系同源基因/蛋白进化关系、保守基序与功能位点展示（TP53 DNA 结合域示例）。",
      "替换自己的数据：将 MSA 列表替换为你的 aligned FASTA（所有序列必须等长），Motif 与保守位点会自动识别。",
      "建树提示：示例用一致性距离 + UPGMA；正式分析可在 MEGA 中按邻接法（NJ）、最大似然法（ML）、最大简约法（MP）或 UPGMA 建树并导出 Newick 后替换示例树。",
      "规范提示：一致性距离 = 1 − 相同位点比例；Motif 以 0.95 保守性阈值合并短 gap 后取最长区段。",
    ],
    code: `import os
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.gridspec import GridSpec
from matplotlib.patches import Rectangle
from scipy.spatial.distance import squareform
from scipy.cluster.hierarchy import linkage, dendrogram

os.makedirs("results", exist_ok=True)
plt.rcParams.update({
    "font.family": "sans-serif",
    "font.sans-serif": ["Arial", "Helvetica", "DejaVu Sans"],
    "axes.unicode_minus": False,
    "figure.facecolor": "white",
    "axes.facecolor": "white",
    "savefig.facecolor": "white",
    "axes.edgecolor": "#334155",
    "axes.linewidth": 0.8,
    "xtick.color": "#334155",
    "ytick.color": "#334155",
    "text.color": "#0F172A",
})

NPG_RED, NPG_CYAN, NPG_TEAL, NPG_NAVY, NPG_SALMON = "#E64B35", "#4DBBD5", "#00A087", "#3C5488", "#F39B7F"
SLATE, NEUTRAL = "#334155", "#CBD5E1"

# === 1. 多序列比对（TP53 DNA 结合域保守片段；可替换为你的 aligned FASTA）===
HUMAN = "FRHSVVVPYEPPEVGSDCTTIHYNYMCNSSCMGGMNRRPILTIITLEDSSGNLLGRNSFQ"
MSA = [
    ("Homo_sapiens", HUMAN),
    ("Pan_troglodytes", HUMAN[:-1] + "L"),
    ("Mus_musculus", HUMAN.replace("YEPPEVGSD", "YEPPEAGSD")),
    ("Rattus_norvegicus", HUMAN.replace("YEPPEVGSD", "YEPPEAGSD").replace("NRRPILTI", "NRRPVLTI")),
    ("Gallus_gallus", HUMAN.replace("YEPPEVGSD", "YEPPEDGSD")),
    ("Xenopus_tropicalis", HUMAN.replace("YEPPEVGSD", "YEPPEDGSD").replace("FRHSVV", "FRHSVI")),
    ("Danio_rerio", HUMAN.replace("YEPPEVGSD", "YEPPEDGSD").replace("PILTIIT", "PILTIVT")),
    ("Drosophila_melanogaster", "YRHSVVLNYN" "TKDKGSDCTT" "VHYKYMCTSC" "MGGMNRRPML" "TIVLEDSSGN" "VLGRNSFQAA"),
]
names = [n for n, _ in MSA]
seqs = [s for _, s in MSA]
n_seq, L = len(seqs), len(seqs[0])
assert all(len(s) == L for s in seqs), "所有序列必须等长（已比对）"

# === 2. 保守性评分（Shannon 熵归一化，1 = 完全保守）===
arr = np.array([list(s) for s in seqs])
conserv = np.zeros(L)
for j in range(L):
    _, counts = np.unique(arr[:, j], return_counts=True)
    p = counts / n_seq
    entropy = -np.sum(p * np.log2(p))
    conserv[j] = 1.0 - entropy / np.log2(20)

# 保守区段（连续高保守列）自动识别为 Motif
motifs, start = [], None
for j, c in enumerate(conserv):
    if c >= 0.95 and start is None:
        start = j
    if c < 0.95 and start is not None:
        motifs.append((start, j))
        start = None
if start is not None:
    motifs.append((start, L))
merged = []
for s, e in motifs:
    if merged and s - merged[-1][1] <= 1:
        merged[-1] = (merged[-1][0], e)
    else:
        merged.append((s, e))
motifs = [m for m in merged if m[1] - m[0] >= 4]
motifs = sorted(motifs, key=lambda m: m[1] - m[0], reverse=True)[:3]
motifs = sorted(motifs, key=lambda m: m[0])

# === 3. 进化树（基于比对的一致性距离 + UPGMA，相当于 MEGA 的 UPGMA 法）===
ident = np.zeros((n_seq, n_seq))
for i in range(n_seq):
    for j in range(n_seq):
        ident[i, j] = np.mean([a == b for a, b in zip(seqs[i], seqs[j])])
dist = np.clip(1.0 - ident, 0.0, None)
np.fill_diagonal(dist, 0.0)
link = linkage(squareform(dist, checks=False), method="average")
dend = dendrogram(link, labels=names, no_plot=True)
leaf_order = dend["leaves"]

# === 4. 联合图：左系统发育树 + 右上保守性曲线 + 右下 MSA / Motif ===
fig = plt.figure(figsize=(13.0, 6.6), dpi=300)
gs = GridSpec(2, 2, width_ratios=[0.92, 2.75], height_ratios=[0.72, 1.5], wspace=0.05, hspace=0.52)
ax_tree = fig.add_subplot(gs[:, 0])
ax_cons = fig.add_subplot(gs[0, 1])
ax_msa = fig.add_subplot(gs[1, 1], sharex=ax_cons)

for icoord, dcoord in zip(dend["icoord"], dend["dcoord"]):
    ax_tree.plot(dcoord, [v / 10.0 for v in icoord], color=SLATE, lw=1.3, solid_capstyle="round")
ax_tree.set_ylim(n_seq, 0)
ax_tree.set_xlim(0, dist.max() * 1.05)
ax_tree.set_yticks([])
ax_tree.set_xlabel("Identity distance (1 − identity)", fontsize=9)
ax_tree.set_title("Phylogenetic tree", loc="left", fontsize=10.5, fontweight="bold", pad=12)
ax_tree.text(-0.08, 1.04, "a", transform=ax_tree.transAxes, fontsize=12, fontweight="bold", va="bottom", ha="left")
ax_tree.spines[["top", "right", "left"]].set_visible(False)
ax_tree.tick_params(axis="x", labelsize=8, length=2.5, pad=3)

x = np.arange(L) + 0.5
for s, e in motifs:
    ax_cons.axvspan(s, e, color="#F1F5F9", lw=0, zorder=0)
ax_cons.fill_between(x, 0, conserv, color=NPG_CYAN, alpha=0.22, lw=0, zorder=1)
ax_cons.plot(x, conserv, color=NPG_NAVY, lw=1.6, zorder=3)
ax_cons.axhline(0.95, color=NEUTRAL, ls="--", lw=0.9, zorder=2)
for k, (s, e) in enumerate(motifs, 1):
    ax_cons.text((s + e) / 2, 1.04, f"Motif {k}", ha="center", va="bottom", fontsize=8.2, color=SLATE)
ax_cons.set_ylim(0, 1.17)
ax_cons.set_ylabel("Conservation", fontsize=9.2, labelpad=8)
ax_cons.set_title("Sequence conservation", loc="left", fontsize=10.5, fontweight="bold", pad=12)
ax_cons.text(-0.045, 1.04, "b", transform=ax_cons.transAxes, fontsize=12, fontweight="bold", va="bottom", ha="left")
ax_cons.tick_params(axis="x", labelbottom=False)
ax_cons.spines[["top", "right"]].set_visible(False)
ax_cons.tick_params(length=2.5, pad=3)

def aa_color(aa):
    if aa in "AVILMFWC":
        return NPG_NAVY
    if aa in "STNQY":
        return NPG_CYAN
    if aa in "KRH":
        return NPG_RED
    if aa in "DE":
        return NPG_TEAL
    if aa in "GP":
        return NPG_SALMON
    return SLATE

for i, idx in enumerate(leaf_order):
    for j, aa in enumerate(seqs[idx]):
        ax_msa.text(j + 0.5, i + 0.5, aa, ha="center", va="center", fontsize=7.8,
                    fontfamily="DejaVu Sans Mono", fontweight="bold" if conserv[j] >= 0.95 else "normal",
                    color=aa_color(aa))
for s, e in motifs:
    ax_msa.add_patch(Rectangle((s, -0.15), e - s, n_seq + 0.3, fill=False, ec=NEUTRAL, lw=1.0, zorder=5))
ax_msa.set_xlim(0, L)
ax_msa.set_ylim(n_seq, 0)
ax_msa.set_yticks([i + 0.5 for i in range(n_seq)])
ax_msa.set_yticklabels([names[i].replace("_", " ") for i in leaf_order], fontsize=8.4, style="italic")
ax_msa.yaxis.tick_right()
ax_msa.tick_params(axis="y", length=0, pad=3)
ax_msa.set_xlabel("Alignment position", fontsize=9.2)
ax_msa.set_title("Aligned sequences and motifs", loc="left", fontsize=10.5, fontweight="bold", pad=10)
ax_msa.text(-0.045, 1.03, "c", transform=ax_msa.transAxes, fontsize=12, fontweight="bold", va="bottom", ha="left")
ax_msa.spines[:].set_visible(False)
ax_msa.tick_params(axis="x", labelsize=8, length=0)
ax_msa.set_xticks(np.arange(0, L + 1, 10))

fig.subplots_adjust(left=0.045, right=0.89, top=0.91, bottom=0.09)
fig.savefig("results/phylo_msa_motif.png", dpi=300, bbox_inches="tight", facecolor="white")
fig.savefig("results/phylo_msa_motif.svg", bbox_inches="tight", facecolor="white")
print(f"Saved: results/phylo_msa_motif.png / .svg | motifs={[(s + 1, e) for s, e in motifs]} | columns={L}")
`,
  },
  {
    id: "stacked_bar_taxa",
    title: "物种组成堆叠柱状图（Stacked Bar · 门/属相对丰度）",
    category: "多组学与表观",
    language: "python",
    summary: "扩增子（16S/ITS）/ 宏基因组标配群落组成堆叠图，直观对比分组间 Top 物种占比，双导出可编辑 SVG + 300 dpi PNG。",
    tutorial: [
      "适用场景：16S/18S/ITS 扩增子、宏基因组、免疫细胞比例、单细胞亚群占比对比。",
      "替换数据：将 samples 与丰度字典改为你的门/属相对丰度表（每列归一化到 100%）。",
      "输出格式：results/stacked_bar_taxa.svg（可编辑矢量）+ results/stacked_bar_taxa.png（300 dpi）。",
    ],
    code: `import os, numpy as np, matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

os.makedirs("results", exist_ok=True)
plt.rcParams["svg.fonttype"] = "none"
samples = ["CK1", "CK2", "CK3", "T1", "T2", "T3"]
phyla = {
    "Bacteroidota": ([38, 36, 40, 22, 24, 21], "#0ea5e9"),
    "Firmicutes": ([34, 37, 33, 46, 44, 48], "#10b981"),
    "Proteobacteria": ([12, 11, 13, 19, 18, 17], "#f59e0b"),
    "Actinobacteriota": ([9, 8, 8, 7, 8, 8], "#8b5cf6"),
    "Others": ([7, 8, 6, 6, 6, 6], "#94a3b8"),
}
fig, ax = plt.subplots(figsize=(7.2, 4.6), dpi=300)
bottom = np.zeros(len(samples))
for name, (vals, col) in phyla.items():
    v = np.array(vals)
    ax.bar(samples, v, bottom=bottom, width=0.62, color=col, edgecolor="white", linewidth=0.8, label=name)
    bottom += v
ax.set_ylim(0, 100); ax.set_ylabel("Relative Abundance (%)")
ax.set_title("Microbial Community Composition (Phylum)", fontweight="bold")
ax.spines[["top", "right"]].set_visible(False)
ax.legend(frameon=False, bbox_to_anchor=(1.02, 1), loc="upper left", fontsize=8.5)
plt.tight_layout()
fig.savefig("results/stacked_bar_taxa.png", dpi=300, facecolor="white")
fig.savefig("results/stacked_bar_taxa.svg", facecolor="white")
print("Saved: results/stacked_bar_taxa.png / .svg")
`,
  },
  {
    id: "sankey_taxa_flow",
    title: "物种—代谢通路桑基图（Sankey Flow · 多组学追踪）",
    category: "多组学与表观",
    language: "python",
    summary: "展示物种分类层级（Phylum→Genus）到下游代谢通路的流向与权重比例，纯 matplotlib 贝塞尔丝带绘制，导出可编辑 SVG。",
    tutorial: [
      "适用场景：扩增子/宏基因组分类追踪、转录组-代谢组多组学关联流向、基因-GO/KEGG 通路映射。",
      "输出格式：results/sankey_taxa_flow.svg（可编辑矢量）+ results/sankey_taxa_flow.png（300 dpi）。",
    ],
    code: `import os, matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import PathPatch, FancyBboxPatch
from matplotlib.path import Path as MplPath

os.makedirs("results", exist_ok=True)
plt.rcParams["svg.fonttype"] = "none"
fig, ax = plt.subplots(figsize=(7.6, 4.8), dpi=300)
left_nodes = [("Firmicutes", 0.05, 0.34, "#10b981"), ("Bacteroidota", 0.43, 0.28, "#0ea5e9"), ("Proteobacteria", 0.75, 0.18, "#f59e0b")]
mid_nodes = [("Lactobacillus", 0.05, 0.20, "#34d399"), ("Clostridium", 0.29, 0.16, "#059669"), ("Bacteroides", 0.49, 0.24, "#38bdf8"), ("Escherichia", 0.77, 0.16, "#fbbf24")]
right_nodes = [("SCFA Metabolism", 0.08, 0.30, "#6366f1"), ("Bile Acid", 0.43, 0.24, "#ec4899"), ("LPS Pathway", 0.72, 0.19, "#ef4444")]

def draw_ribbon(x0, y0, h0, x1, y1, h1, col, alpha=0.36):
    cx = (x0 + x1) / 2
    verts = [(x0, y0), (cx, y0), (cx, y1), (x1, y1), (x1, y1 + h1), (cx, y1 + h1), (cx, y0 + h0), (x0, y0 + h0), (x0, y0)]
    codes = [MplPath.MOVETO, MplPath.CURVE4, MplPath.CURVE4, MplPath.CURVE4, MplPath.LINETO, MplPath.CURVE4, MplPath.CURVE4, MplPath.CURVE4, MplPath.CLOSEPOLY]
    ax.add_patch(PathPatch(MplPath(verts, codes), facecolor=col, edgecolor="none", alpha=alpha))

for args in [
    (0.10, 0.05, 0.19, 0.47, 0.05, 0.19, "#10b981"),
    (0.10, 0.24, 0.15, 0.47, 0.29, 0.15, "#059669"),
    (0.47, 0.05, 0.20, 0.85, 0.08, 0.20, "#34d399"),
    (0.47, 0.29, 0.10, 0.85, 0.28, 0.10, "#059669"),
    (0.10, 0.43, 0.24, 0.47, 0.49, 0.24, "#0ea5e9"),
    (0.47, 0.49, 0.24, 0.85, 0.43, 0.24, "#38bdf8"),
    (0.10, 0.75, 0.16, 0.47, 0.77, 0.16, "#f59e0b"),
    (0.47, 0.77, 0.16, 0.85, 0.72, 0.16, "#ef4444"),
]:
    draw_ribbon(*args)

for x, nodes, ha, dx in [(0.06, left_nodes, "left", 0.0), (0.47, mid_nodes, "center", 0.02), (0.85, right_nodes, "right", 0.04)]:
    for lbl, y, h, col in nodes:
        ax.add_patch(FancyBboxPatch((x, y), 0.04, h, boxstyle="round,pad=0.004", fc=col, ec="white", lw=0.8))
        ax.text(x + dx, y + h / 2, lbl, va="center", ha=ha, fontsize=8.5, fontweight="bold",
                bbox=dict(boxstyle="round,pad=0.14", fc="white", ec="none", alpha=0.85))
ax.set_xlim(0, 1); ax.set_ylim(0, 1); ax.axis("off")
ax.set_title("Taxonomy-to-Pathway Sankey Flow", fontweight="bold")
plt.tight_layout()
fig.savefig("results/sankey_taxa_flow.png", dpi=300, facecolor="white")
fig.savefig("results/sankey_taxa_flow.svg", facecolor="white")
print("Saved: results/sankey_taxa_flow.png / .svg")
`,
  },
  {
    id: "radar_multiomics",
    title: "多维指标雷达图（Radar Chart · 分组特征评估）",
    category: "富集与降维",
    language: "python",
    summary: "直观比较实验组与对照组在多样性、代谢、免疫、凋亡等多维通路评分上的差异轮廓，导出可编辑 SVG + 300 dpi PNG。",
    tutorial: [
      "适用场景：多通路 ssGSEA/GSVA 活性比较、微生物多样性与功能综合评分、模型多指标基准对比。",
      "输出格式：results/radar_multiomics.svg（可编辑矢量）+ results/radar_multiomics.png（300 dpi）。",
    ],
    code: `import os, numpy as np, matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

os.makedirs("results", exist_ok=True)
plt.rcParams["svg.fonttype"] = "none"
labels = ["Alpha Div", "Glycolysis", "Immunity", "Apoptosis", "Angiogenesis", "OxPhos"]
angles = np.linspace(0, 2 * np.pi, len(labels), endpoint=False).tolist() + [0]
g1 = [0.85, 0.92, 0.62, 0.45, 0.78, 0.50] + [0.85]
g2 = [0.58, 0.48, 0.84, 0.80, 0.42, 0.86] + [0.58]

fig, ax = plt.subplots(figsize=(6.4, 4.8), dpi=300, subplot_kw=dict(polar=True))
ax.plot(angles, g1, color="#e11d48", lw=2.2, label="Treatment")
ax.fill(angles, g1, color="#e11d48", alpha=0.18)
ax.plot(angles, g2, color="#0ea5e9", lw=2.2, label="Control")
ax.fill(angles, g2, color="#0ea5e9", alpha=0.18)
ax.set_xticks(angles[:-1]); ax.set_xticklabels(labels, fontsize=9.5, fontweight="bold")
ax.set_ylim(0, 1.05); ax.set_yticks([0.25, 0.5, 0.75, 1.0])
ax.set_title("Multi-Dimensional Signature Radar", fontweight="bold", pad=16)
ax.legend(frameon=False, loc="upper right", bbox_to_anchor=(1.22, 1.1))
plt.tight_layout()
fig.savefig("results/radar_multiomics.png", dpi=300, facecolor="white")
fig.savefig("results/radar_multiomics.svg", facecolor="white")
print("Saved: results/radar_multiomics.png / .svg")
`,
  },
  {
    id: "itol_circular_tree",
    title: "环形系统发育树 + 外圈色带与丰度柱（Circular Tree）",
    category: "蛋白理化与进化",
    language: "python",
    summary: "结合进化地位、分组色带与外圈相对丰度柱状图的顶刊环形树示例；正式分析可在 MEGA 中用 NJ / ML / MP / UPGMA 建树后按其拓扑替换示例数据，并导出可编辑 SVG。",
    tutorial: [
      "适用场景：16S/宏基因组 OTU 代表序列系统发育树、基因家族进化树 + 表达量/丰度外圈注释。",
      "建树建议：正式分析先在 MEGA 中选择邻接法（NJ）、最大似然法（ML）、最大简约法（MP）或 UPGMA 构建进化树并导出 Newick，再把拓扑与分组配色映射到本图。",
      "输出格式：results/itol_circular_tree.svg（可编辑矢量）+ results/itol_circular_tree.png（300 dpi）。",
    ],
    code: `import os, numpy as np, matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

os.makedirs("results", exist_ok=True)
plt.rcParams["svg.fonttype"] = "none"
leaves = [f"Species_{c}" for c in "ABCDEFGHIJKL"]
cols = ["#0ea5e9"]*4 + ["#10b981"]*4 + ["#f59e0b"]*4
abund = [0.8, 0.55, 0.92, 0.45, 0.75, 0.62, 0.88, 0.4, 0.7, 0.5, 0.95, 0.65]
angs = np.linspace(0, 2 * np.pi, len(leaves), endpoint=False)

fig, ax = plt.subplots(figsize=(6.8, 5.4), dpi=300)
for g_start in [0, 4, 8]:
    a_mid = (angs[g_start] + angs[g_start + 3]) / 2
    ax.plot([0, 0.42 * np.cos(a_mid)], [0, 0.42 * np.sin(a_mid)], color="#334155", lw=1.8)
    aa = np.linspace(angs[g_start], angs[g_start + 3], 40)
    ax.plot(0.42 * np.cos(aa), 0.42 * np.sin(aa), color=cols[g_start], lw=2.0)
for ang, col, ab, lbl in zip(angs, cols, abund, leaves):
    ax.plot([0.42 * np.cos(ang), 0.78 * np.cos(ang)], [0.42 * np.sin(ang), 0.78 * np.sin(ang)], color=col, lw=1.6)
    ax.plot([0.82 * np.cos(ang), 0.90 * np.cos(ang)], [0.82 * np.sin(ang), 0.90 * np.sin(ang)], color=col, lw=6.5)
    ax.plot([0.96 * np.cos(ang), (0.96 + 0.34 * ab) * np.cos(ang)], [0.96 * np.sin(ang), (0.96 + 0.34 * ab) * np.sin(ang)], color=col, lw=4.0, alpha=0.82)
    rot = np.degrees(ang)
    ha = "left" if np.cos(ang) >= 0 else "right"
    if ha == "right": rot += 180
    ax.text(1.38 * np.cos(ang), 1.38 * np.sin(ang), lbl, rotation=rot, rotation_mode="anchor", ha=ha, va="center", fontsize=8, fontweight="bold", color="#0f172a")
ax.set_aspect("equal"); ax.set_xlim(-1.9, 1.9); ax.set_ylim(-1.7, 1.7); ax.axis("off")
ax.set_title("Circular Phylogenetic Tree + Annotation Rings", fontweight="bold", pad=8)
plt.tight_layout()
fig.savefig("results/itol_circular_tree.png", dpi=300, facecolor="white")
fig.savefig("results/itol_circular_tree.svg", facecolor="white")
print("Saved: results/itol_circular_tree.png / .svg")
`,
  },
];

export const BIO_PLOT_TEMPLATES: BioPlotTemplate[] = RAW_BIO_PLOT_TEMPLATES.map((t) => ({
  ...t,
  previewImage: `/bio-templates/${t.id}.png`,
}));
