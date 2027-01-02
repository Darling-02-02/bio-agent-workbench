"""Deterministic, local SOPs. Welch screening is not a negative-binomial RNA-seq model.

The built-in pathway sets are explicitly a compact canonical-symbol teaching library,
not MSigDB. ORA assumes the supplied universe size and does not infer gene identifiers.
"""
from __future__ import annotations

import csv
import hashlib
import importlib.metadata
import json
import platform
import re
import threading
import warnings
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import scipy
from scipy import stats
from scipy.cluster.hierarchy import leaves_list, linkage
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.colors import LinearSegmentedColormap, ListedColormap
import matplotlib

from .plot_critic import audit_generated_figure

PALETTE = ['#E64B35', '#4DBBD5', '#00A087', '#3C5488', '#F39B7F', '#64748B', '#CBD5E1']
_LOCK = threading.RLock()
_STYLE = {'figure.facecolor': '#FFFFFF', 'axes.facecolor': '#FFFFFF',
          'savefig.facecolor': '#FFFFFF', 'font.family': 'sans-serif', 'font.size': 10,
          'pdf.fonttype': 42, 'svg.fonttype': 'none', 'svg.hashsalt': 'bio-sop-v1',
          'axes.spines.top': False, 'axes.spines.right': False, 'axes.grid': False}

PIPELINE_CATALOG = [
    dict(id='bulk_rnaseq_deg', name='Bulk RNA-seq 标准化差异表达与质控 SOP', category='transcriptomics',
         description='CPM, Welch screening, BH FDR and SVD PCA; exploratory, not DESeq2/edgeR.',
         upstream_prerequisite='若输入为原始测序文件（FASTQ / .fq.gz），须先完成上游流程：fastp 质控去接头 → HISAT2/STAR 比对参考基因组 → samtools 排序建索引 → featureCounts/Salmon 定量生成基因计数矩阵，再进入本 SOP 下游分析。',
         scientific_notes='本内置 SOP 使用 log2(CPM+1) + Welch t 检验 + BH-FDR 做快速可复现探索性筛选；正式投稿/毕业论文交付建议在对话中衔接 PyDESeq2 / DESeq2 或 edgeR 负二项分布模型，并在存在批次效应时纳入协变量。',
         stages=[
             dict(step=1, title='输入数据与分组核对', purpose='确认计数矩阵与样本分组表一一对应，明确实验组 vs 对照组方向', qc_gate='每组 ≥ 2 个生物学重复、无负值/非有限值、无零文库样本'),
             dict(step=2, title='低表达基因过滤与文库质控', purpose='剔除总计数低于阈值或仅单样本偶发表达的噪声基因，记录文库大小与样本相关性', qc_gate='过滤后保留足够可检基因，检查样本间相关系数与异常离群样本'),
             dict(step=3, title='标准化与 PCA 降维质控', purpose='计算 log2(CPM+1) 并基于高变基因做 SVD PCA，核查组间分离与批次效应', qc_gate='确认同组重复聚集趋势及 PC1/PC2 方差解释率'),
             dict(step=4, title='差异表达检验与多重校正', purpose='执行组间差异检验并做 Benjamini-Hochberg FDR 校正，按 FC 与 padj 划分上/下调基因', qc_gate='同时核查 log2FC 方向（Case vs Control）与 BH 校正 padj 阈值'),
             dict(step=5, title='出版级图表与复现清单交付', purpose='生成 300 dpi PNG + 矢量 SVG 火山图与 PCA-热图，并写入 SHA-256 输入指纹清单', qc_gate='所有图表通过 plot_critic 视觉审计且附带完整 sop_run_manifest.json'),
         ],
         param_meta=dict(
             min_count=dict(label='最小总表达计数 (min_count)', hint='过滤掉所有样本总和低于该值的低表达噪声基因（默认 10）'),
             fc_cutoff=dict(label='差异倍数阈值 (|log2FC|)', hint='判定显著上/下调的最小 |log2FoldChange|（1 表示 2 倍变化）'),
             padj_cutoff=dict(label='校正显著性阈值 (BH padj)', hint='Benjamini-Hochberg 多重检验校正后的 FDR 阈值（常用 0.05）'),
             top_label_n=dict(label='火山图标注基因数 (每侧)', hint='火山图上调与下调两侧各标注的 Top 显著基因个数'),
         ),
         inputs=[
             dict(name='counts_path', label='表达矩阵文件 (TSV/CSV)', required=True, type='file'),
             dict(name='meta_path', label='样本分组表 (TSV/CSV)', required=True, type='file'),
             dict(name='case_group', label='实验组名（可选，留空自动识别）', required=False, type='string'),
             dict(name='control_group', label='对照组名（可选，留空自动识别）', required=False, type='string'),
         ],
         outputs=['deg_all.tsv', 'deg_sig.tsv', 'pca_scores.tsv', 'qc_summary.json', 'volcano_deg.png', 'volcano_deg.svg', 'pca_heatmap.png', 'pca_heatmap.svg', 'sop_run_manifest.json'],
         default_params=dict(min_count=10, fc_cutoff=1., padj_cutoff=.05, top_label_n=10)),
    dict(id='pathway_enrichment_sop', name='差异基因通路富集分析 (ORA) SOP', category='pathways',
         description='Hypergeometric ORA against GMT or compact canonical human-symbol sets.',
         upstream_prerequisite='需先完成上游差异表达分析（支持 DESeq2 / edgeR / limma / Seurat / Scanpy 导出的 DEG 表）或整理目标基因列表；跨物种或 Ensembl ID 需先转换为标准 Gene Symbol 或提供对应 GMT 文件。',
         scientific_notes='内置 30 条经典人类核心通路（canonical-core-v1）适合离线教学与快速定位；正式科研与论文分析请提供 MSigDB / GO / KEGG GMT 文件，或在对话中调用 clusterProfiler / gseapy 做 ORA + GSEA 联合验证。',
         stages=[
             dict(step=1, title='差异基因筛选与方向拆分', purpose='按 padj 阈值与上下调方向提取候选基因集（兼容 padj/FDR/adj.P.Val 与 log2FC/logFC）', qc_gate='确认筛选后基因数合理且 ID 类型与通路库一致'),
             dict(step=2, title='基因集与背景全集核对', purpose='加载用户自定义 GMT 或内置核心通路，确认背景基因数 ≥ 查询集与通路并集', qc_gate='无空通路、无重复通路名，背景全集满足超几何检验前提'),
             dict(step=3, title='超几何过表征检验与 BH 校正', purpose='逐条计算超几何富集 P 值、Fold Enrichment、Gene Ratio 及 BH-FDR 校正 padj', qc_gate='报告显著通路数与重叠核心基因清单，零重叠时提示 ID 匹配核查'),
             dict(step=4, title='富集气泡图与清单导出', purpose='输出富集结果表及 300 dpi PNG + SVG 气泡图，并记录参数与输入指纹', qc_gate='图注清晰、配色克制且通过 plot_critic 审计'),
         ],
         param_meta=dict(
             direction=dict(label='筛选方向 (direction)', hint='all 全部显著基因 / up 仅上调基因 / down 仅下调基因', options=['all', 'up', 'down']),
             padj_cutoff=dict(label='显著性阈值 (padj)', hint='筛选差异基因及统计显著通路的校正 P 值门槛（常用 0.05）'),
             top_n=dict(label='展示通路数 (top_n)', hint='富集气泡图最多展示的显著通路条数（默认 15）'),
             background_size=dict(label='背景基因总数', hint='超几何检验的背景基因组大小（人类蛋白编码基因常用 20000）'),
         ),
         inputs=[
             dict(name='deg_path', label='差异基因表文件 (TSV/CSV)', required=False, type='file'),
             dict(name='genes', label='或直接输入基因列表 (JSON 数组，可选)', required=False, type='array'),
             dict(name='gmt_path', label='自定义 GMT 文件（可选，留空用内置经典通路）', required=False, type='file'),
         ],
         outputs=['enrichment_results.tsv', 'qc_summary.json', 'enrichment_dotplot.png', 'enrichment_dotplot.svg', 'sop_run_manifest.json'],
         default_params=dict(direction='all', padj_cutoff=.05, top_n=15, background_size=20000)),
    dict(id='survival_clinical_sop', name='临床生存分析 (Kaplan-Meier + Log-Rank) SOP', category='clinical',
         description='Product-limit survival, Greenwood log-log intervals and multigroup Mantel-Cox test.',
         upstream_prerequisite='原始临床随访表需先清洗缺失值、统一时间单位（月/天）并将结局事件编码为 0（删失）/ 1（终点事件）；若按基因表达分组，需先完成样本 ID 对齐与表达量标准化。',
         scientific_notes='采用 Kaplan-Meier 乘积极限估计、95% Greenwood log-log 置信区间与多组 Mantel-Cox Log-Rank 检验（含并列死亡超几何方差）；如需校正年龄/分期等混杂因素，请在对话中进一步执行多因素 Cox 比例风险回归并检验 PH 假设。',
         stages=[
             dict(step=1, title='临床随访列与编码核对', purpose='自动识别时间列、事件列与分组/表达列，校验非负时间与 0/1 二值结局', qc_gate='无负生存时间、无非法事件编码、至少形成 2 个有效分组'),
             dict(step=2, title='连续变量切分（如适用）', purpose='若输入连续表达值，按中位数或上下四分位数切分 High/Low 组并记录切点', qc_gate='四分位切分记录排除中间样本数，避免切点重合'),
             dict(step=3, title='KM 生存曲线与 Log-Rank 检验', purpose='计算各组生存概率、95% Greenwood 区间、中位生存期、风险人数与 Mantel-Cox P 值', qc_gate='生存概率单调非递增、置信区间合法、展示风险人数表'),
             dict(step=4, title='出版级生存图与摘要交付', purpose='输出含风险表的 300 dpi PNG + SVG 生存图、KM 曲线数据表与 JSON 摘要', qc_gate='标注删失刻度与 Log-Rank P 值并通过 plot_critic 审计'),
         ],
         param_meta=dict(
             split_method=dict(label='连续表达分组方式', hint='median 按中位数分高低组；quartile 取上下 25% 对比', options=['median', 'quartile']),
         ),
         inputs=[
             dict(name='clinical_path', label='临床生存表 (TSV/CSV)', required=True, type='file'),
             dict(name='group_col', label='分组或表达列名', required=True, type='string'),
             dict(name='time_col', label='生存时间列（可选自动识别）', required=False, type='string'),
             dict(name='event_col', label='结局事件列（可选自动识别）', required=False, type='string'),
         ],
         outputs=['km_curves.tsv', 'km_summary.json', 'km_survival.png', 'km_survival.svg', 'sop_run_manifest.json'],
         default_params=dict(split_method='median')),
    dict(id='singlecell_qc_sop', name='单细胞转录组质控、高变基因与聚类 Marker SOP', category='singlecell',
         description='Mitochondrial QC, log CP10k, HVG, deterministic PCA/k-means and Welch markers.',
         upstream_prerequisite='若输入为 10x/BD 等原始测序 FASTQ 文件，须先完成上游比对定量（Cell Ranger / STARsolo / kb-python）生成基因×细胞计数矩阵，再进入本 SOP；大数据集（>5000 细胞）建议在对话中使用 Scanpy / Seurat + Harmony/scVI。',
         scientific_notes='本内置 SOP 提供确定性单细胞质控（线粒体比例 + 检出基因数）、log1p(CP10k) 归一化、高变基因、20-PC 聚类与簇间 Welch Marker 筛选；深度分析请在对话中衔接 Scanpy/Seurat 执行双细胞检测（Scrublet/DoubletFinder）、Leiden 聚类、UMAP 与 Marker 细胞类型注释。',
         stages=[
             dict(step=1, title='矩阵格式与线粒体基因识别', purpose='校验基因×细胞非负计数矩阵，识别 MT-/mt-/MT. 线粒体基因并统计每细胞 UMI 与基因数', qc_gate='核查线粒体基因检出数，若为 0 需确认基因命名规范'),
             dict(step=2, title='低质量细胞质控过滤', purpose='按最少检出基因数与最大线粒体占比过滤死细胞/空液滴，输出逐细胞 QC 表', qc_gate='通过质控细胞数充足，过滤比例异常（>50%）时回看阈值分布'),
             dict(step=3, title='文库归一化与高变基因筛选', purpose='执行 CP10k 归一化 + log1p 变换，按方差/均值离散度筛选 Top N 高变基因', qc_gate='输出高变基因列表及离散度散点图，确认无零表达异常'),
             dict(step=4, title='PCA 降维与确定性聚类', purpose='对高变基因矩阵做 SVD PCA，基于前 20 个主成分聚类或对齐用户提供的细胞注释表', qc_gate='记录 PC1/PC2 方差解释率与各群细胞数分布'),
             dict(step=5, title='簇间 Marker 筛选与三联图交付', purpose='对每群执行一对多差异检验 + BH-FDR 校正输出 Marker 表，生成 QC/HVG/PCA 三联图', qc_gate='输出 300 dpi PNG + SVG 及完整可复现 sop_run_manifest.json'),
         ],
         param_meta=dict(
             min_genes=dict(label='细胞最少检出基因数 (min_genes)', hint='过滤掉基因数过低的空液滴或碎片细胞（常见 50–500）'),
             max_mt_pct=dict(label='线粒体占比上限 (%)', hint='线粒体基因计数超过该百分比视为受损/凋亡细胞（常用 10–20%）'),
             n_hvg=dict(label='高变基因数 (n_hvg)', hint='用于 PCA 降维与聚类的 Top 高变基因数量（小矩阵 200，大矩阵 2000）'),
             n_clusters=dict(label='自动聚类簇数 (n_clusters)', hint='未提供细胞注释表时自动划分的细胞群数量'),
         ),
         inputs=[
             dict(name='matrix_path', label='基因×细胞矩阵 (TSV/CSV)', required=True, type='file'),
             dict(name='clusters_path', label='细胞聚类表（可选，留空自动聚类）', required=False, type='file'),
         ],
         outputs=['cell_qc.tsv', 'hvg_genes.tsv', 'cluster_markers.tsv', 'qc_summary.json', 'scrna_qc_pca.png', 'scrna_qc_pca.svg', 'sop_run_manifest.json'],
         default_params=dict(min_genes=50, max_mt_pct=20., n_hvg=200, n_clusters=4)),
]

# Canonical core genes only; versioned and embedded so no network or hidden database is used.
_SET_TEXT = {
 'Glucocorticoid response': 'NR3C1 FKBP5 TSC22D3 ZBTB16 PER1 SGK1 DUSP1 KLF9 DDIT4 NFKBIA ANXA1 GLUL CEBPD CRISPLD2',
 'p53 signaling': 'TP53 CDKN1A MDM2 BAX BBC3 GADD45A DDB2 RRM2B SESN1 PMAIP1 ZMAT3',
 'Interferon alpha response': 'ISG15 IFIT1 IFIT2 IFIT3 MX1 MX2 OAS1 OAS2 OAS3 STAT1 IRF7 IFI6 IFI44L',
 'Interferon gamma response': 'IFNG STAT1 IRF1 GBP1 GBP2 CXCL9 CXCL10 CXCL11 IDO1 TAP1 HLA-DRA CIITA',
 'TNF alpha NF-kB signaling': 'TNF NFKB1 RELA NFKBIA TNFAIP3 ICAM1 CXCL8 CCL2 IL6 BIRC3 TRAF1',
 'Epithelial mesenchymal transition': 'VIM CDH1 CDH2 SNAI1 SNAI2 TWIST1 ZEB1 ZEB2 FN1 COL1A1 COL3A1 MMP2',
 'Hypoxia': 'HIF1A VEGFA CA9 SLC2A1 LDHA PDK1 BNIP3 EGLN1 EGLN3 DDIT4 ADM NDRG1',
 'Glycolysis': 'HK1 HK2 GPI PFKP ALDOA TPI1 GAPDH PGK1 PGAM1 ENO1 PKM LDHA',
 'Oxidative phosphorylation': 'NDUFS1 NDUFS2 NDUFV1 SDHA SDHB UQCRC1 UQCRC2 COX4I1 COX5A ATP5F1A ATP5F1B',
 'Apoptosis': 'BAX BAK1 BCL2 BCL2L1 CASP3 CASP7 CASP8 CASP9 APAF1 FAS FASLG BID',
 'Cell cycle G2M': 'CDK1 CCNB1 CCNB2 CDC25C PLK1 AURKA AURKB BUB1 BUB1B TOP2A MKI67',
 'E2F targets': 'E2F1 E2F2 E2F3 RB1 MCM2 MCM3 MCM4 MCM5 MCM6 MCM7 PCNA CDC6 TK1',
 'PI3K AKT mTOR': 'PIK3CA PIK3CB PIK3R1 AKT1 AKT2 MTOR RPTOR RICTOR TSC1 TSC2 RHEB RPS6KB1 EIF4EBP1',
 'MAPK KRAS signaling': 'KRAS NRAS HRAS RAF1 BRAF MAP2K1 MAP2K2 MAPK1 MAPK3 DUSP1 DUSP6 FOS JUN',
 'JAK STAT signaling': 'JAK1 JAK2 JAK3 TYK2 STAT1 STAT2 STAT3 STAT5A STAT5B SOCS1 SOCS3 CISH',
 'Angiogenesis': 'VEGFA VEGFB KDR FLT1 ANGPT1 ANGPT2 TEK PECAM1 VWF CDH5 ENG DLL4',
 'DNA repair': 'BRCA1 BRCA2 RAD51 RAD50 ATM ATR CHEK1 CHEK2 PARP1 XRCC1 ERCC1 MSH2 MLH1',
 'Inflammatory response': 'IL1A IL1B IL6 TNF CXCL8 CCL2 CCL3 PTGS2 NFKB1 TLR2 TLR4 S100A8 S100A9',
 'TGF beta signaling': 'TGFB1 TGFB2 TGFBR1 TGFBR2 SMAD2 SMAD3 SMAD4 SMAD7 SERPINE1 CTGF',
 'Wnt beta catenin signaling': 'WNT3A WNT5A FZD1 FZD7 LRP5 LRP6 CTNNB1 APC AXIN1 AXIN2 LEF1 TCF7',
 'Notch signaling': 'NOTCH1 NOTCH2 NOTCH3 DLL1 DLL4 JAG1 JAG2 RBPJ HES1 HEY1 MAML1',
 'Hedgehog signaling': 'SHH IHH DHH PTCH1 PTCH2 SMO GLI1 GLI2 GLI3 SUFU HHIP',
 'Complement': 'C1QA C1QB C1QC C1R C1S C2 C3 C4A C4B C5 C6 C7 C8A C9',
 'IL6 STAT3 signaling': 'IL6 IL6R IL6ST JAK1 JAK2 STAT3 SOCS3 CEBPB BCL3 PIM1',
 'Unfolded protein response': 'HSPA5 XBP1 ERN1 EIF2AK3 ATF4 ATF6 DDIT3 HERPUD1 DNAJB9 EDEM1',
 'Reactive oxygen species response': 'NFE2L2 KEAP1 NQO1 HMOX1 GCLC GCLM SOD1 SOD2 CAT GPX1 TXN TXNRD1',
 'Fatty acid metabolism': 'ACACA FASN SCD CPT1A CPT2 ACADM ACADL ACOX1 FABP1 PPARA PPARG',
 'Estrogen response': 'ESR1 ESR2 PGR GREB1 TFF1 GATA3 XBP1 CCND1 BCL2',
 'Androgen response': 'AR KLK2 KLK3 TMPRSS2 FKBP5 NKX3-1 SLC45A3 NDRG1',
 'Autophagy': 'BECN1 ATG3 ATG5 ATG7 ATG12 ATG16L1 MAP1LC3B SQSTM1 ULK1 WIPI1',
}
BUILTIN_GENE_SETS = {k: frozenset(v.split()) for k, v in _SET_TEXT.items()}


def _path(root, value):
    p = (root / str(value)).resolve()
    if not p.is_relative_to(root):
        raise ValueError('Input/output path escapes work_dir')
    return p


def _table(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        text = f.read(4096)
        f.seek(0)
        rows = list(csv.reader(f, delimiter='\t' if '\t' in text.splitlines()[0] else ',')) if text.strip() else []
    if len(rows) < 2 or len(set(rows[0])) != len(rows[0]):
        raise ValueError('Table requires unique headers and at least one data row')
    if any(len(r) != len(rows[0]) for r in rows[1:]):
        raise ValueError('Ragged table')
    return rows[0], rows[1:]


def _matrix(path, expected_samples=None):
    header, rows = _table(path)
    if expected_samples:
        sample_idx = [i for i, col in enumerate(header) if col in expected_samples]
        if len(sample_idx) >= 2:
            lower = [c.lower() for c in header]
            sym_idx = next((i for i, c in enumerate(lower) if c in ('symbol', 'gene', 'gene_symbol', 'gene_name', 'hgnc_symbol') and i not in sample_idx), 0)
            agg = {}
            for r in rows:
                g = (r[sym_idx].strip() if sym_idx < len(r) else '') or r[0].strip()
                if not g:
                    continue
                vals = np.asarray([float(r[i]) for i in sample_idx], dtype=float)
                if not np.isfinite(vals).all() or (vals < 0).any():
                    raise ValueError('Counts must be finite and nonnegative')
                if g in agg:
                    agg[g] = agg[g] + vals
                else:
                    agg[g] = vals
            if not agg:
                raise ValueError('Matrix requires unique nonempty genes and at least two samples/cells')
            genes = list(agg.keys())
            return np.array(genes), [header[i] for i in sample_idx], np.vstack([agg[g] for g in genes])
    genes = [r[0].strip() for r in rows]
    if len(header) < 3 or any(not x for x in genes) or len(set(genes)) != len(genes):
        raise ValueError('Matrix requires unique nonempty genes and at least two samples/cells')
    x = np.asarray([r[1:] for r in rows], dtype=float)
    if not np.isfinite(x).all() or (x < 0).any():
        raise ValueError('Counts must be finite and nonnegative')
    return np.array(genes), header[1:], x


def _write(out, name, fields, rows):
    with (out / name).open('w', encoding='utf-8', newline='') as f:
        writer = csv.writer(f, delimiter='\t', lineterminator='\n')
        writer.writerow(fields)
        writer.writerows(rows)


def _json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False), encoding='utf-8')


def _bh(p):
    p = np.asarray(p, float)
    if not len(p):
        return p
    order = np.argsort(p, kind='stable')
    q = np.minimum.accumulate((p[order] * len(p) / np.arange(1, len(p)+1))[::-1])[::-1]
    result = np.empty_like(p)
    result[order] = np.clip(q, 0, 1)
    return result


def _welch(a, b):
    if min(a.shape[1], b.shape[1]) < 2:
        return np.ones(a.shape[0])
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', RuntimeWarning)
        p = stats.ttest_ind(a, b, axis=1, equal_var=False).pvalue
    # Equal constant groups have undefined t and no evidence of a difference.
    return np.nan_to_num(p, nan=1., posinf=1., neginf=1.)


def _pca(x):
    centered = x - x.mean(axis=0)
    u, s, vt = np.linalg.svd(centered, full_matrices=False)
    scores = np.zeros((len(x), 2))
    for j in range(min(2, len(s))):
        sign = 1 if vt[j, np.argmax(abs(vt[j]))] >= 0 else -1
        scores[:, j] = u[:, j] * s[j] * sign
    variance = np.zeros(2)
    variance[:min(2, len(s))] = (s[:2]**2 / max(float((s*s).sum()), 1e-30)) * 100
    return scores, variance


def _fig(*args, **kwargs):
    fig = Figure(*args, **kwargs, layout='constrained')
    FigureCanvasAgg(fig)
    return fig


def _save(fig, out, name, audits):
    for ext in ('png', 'svg'):
        fig.savefig(out / f'{name}.{ext}', dpi=300, facecolor='#FFFFFF', bbox_inches='tight', pad_inches=.15,
                    metadata={'Date': None} if ext == 'svg' else None)
    audits[f'{name}.png'] = audit_generated_figure(out / f'{name}.png')
    fig.clear()


_CONTROL_TOKENS = {
    'control', 'ctrl', 'ctl', 'wt', 'wildtype', 'wild_type', 'normal', 'healthy',
    'mock', 'vehicle', 'pbs', 'dmso', 'untreated', 'baseline', 'blank', 'nc', 'neg',
    '对照', '对照组', '正常', '正常组', '空白',
}


def _find_col(header, aliases):
    for a in aliases:
        if a in header:
            return a
    low_map = {c.strip().lower(): c for c in header}
    for a in aliases:
        hit = low_map.get(a.lower())
        if hit is not None:
            return hit
    return None


def _pick_control_group(groups):
    for g in groups:
        norm = g.strip().lower()
        if norm in _CONTROL_TOKENS or any(re.fullmatch(rf'{t}(?:[-_\s]?\d+)?', norm) for t in _CONTROL_TOKENS):
            return g
    return groups[0]


def _bulk(root, p, out, audits):
    h, rows = _table(_path(root, p['meta_path']))
    sc = _find_col(h, ('sample', 'sample_id', 'sampleid', 'sample_name', 'id'))
    gc = _find_col(h, ('group', 'condition', 'treatment', 'cohort', 'phenotype'))
    if not sc or not gc:
        raise ValueError('Metadata requires sample and group/condition')
    si, gi = h.index(sc), h.index(gc)
    meta = {r[si].strip(): r[gi].strip() for r in rows}
    if len(meta) != len(rows):
        raise ValueError('Metadata must uniquely label every count sample')
    genes, samples, counts = _matrix(_path(root, p['counts_path']), expected_samples=set(meta))
    if any(s not in meta for s in samples):
        raise ValueError('Metadata must uniquely label every count sample')
    groups = sorted(set(meta[s] for s in samples))
    req_case = str(p.get('case_group') or '').strip()
    req_ctrl = str(p.get('control_group') or '').strip()
    if req_ctrl:
        control = req_ctrl
    elif req_case:
        control = _pick_control_group([g for g in groups if g != req_case] or groups)
    else:
        control = _pick_control_group(groups)
    case = req_case or next((g for g in groups if g != control), None)
    if control == case or control not in groups or case not in groups:
        raise ValueError('Two distinct observed case/control groups required')
    p.update(case_group=case, control_group=control)
    labels = np.array([meta[s] for s in samples])
    ci, ti = labels == case, labels == control
    if min(ci.sum(), ti.sum()) < 2:
        raise ValueError('Welch differential expression requires >=2 replicates per group')
    lib = counts.sum(axis=0)
    if (lib <= 0).any():
        raise ValueError('Zero library size')
    keep = (counts.sum(axis=1) >= p['min_count']) & ((counts > 0).sum(axis=1) >= 2)
    if not keep.any():
        raise ValueError('No genes pass expression filtering')
    x = np.log2(counts[keep] / lib * 1e6 + 1)
    genes = genes[keep]
    fc = x[:, ci].mean(axis=1) - x[:, ti].mean(axis=1)
    pv = _welch(x[:, ci], x[:, ti]); q = _bh(pv)
    cls = np.where((q <= p['padj_cutoff']) & (fc >= p['fc_cutoff']), 'Up',
                   np.where((q <= p['padj_cutoff']) & (fc <= -p['fc_cutoff']), 'Down', 'NS'))
    order = np.argsort(q, kind='stable')
    fields = ['gene', 'log2FoldChange', 'pvalue', 'padj', 'classification']
    records = [(genes[i], fc[i], pv[i], q[i], cls[i]) for i in order]
    _write(out, 'deg_all.tsv', fields, records)
    _write(out, 'deg_sig.tsv', fields, [r for r in records if r[-1] != 'NS'])
    variable = np.argsort(-x.var(axis=1), kind='stable')[:1000]
    scores, var = _pca(x[variable].T)
    _write(out, 'pca_scores.tsv', ['sample', 'group', 'PC1', 'PC2'],
           [(s, meta[s], *scores[i]) for i, s in enumerate(samples)])
    with np.errstate(invalid='ignore', divide='ignore'):
        corr = np.nan_to_num(np.corrcoef(x.T), nan=0.)
    np.fill_diagonal(corr, 1)
    qc = dict(n_genes_input=len(counts), n_genes_tested=len(x), n_genes_filtered=int(len(counts) - len(x)),
              n_samples=len(samples), case_group=case, control_group=control, comparison=f'{case} vs {control}',
              library_sizes=dict(zip(samples, lib.tolist())), sample_correlation=corr.tolist(),
              sample_order=samples, pca_explained_variance_pct=var.tolist(),
              up=int((cls == 'Up').sum()), down=int((cls == 'Down').sum()),
              method='Welch t-test on log2(CPM+1); BH across all retained genes')
    fig = _fig(figsize=(7, 5)); ax = fig.subplots()
    y = -np.log10(np.maximum(q, 1e-300))
    for label, color in [('NS', PALETTE[6]), ('Down', PALETTE[3]), ('Up', PALETTE[0])]:
        sel = cls == label; ax.scatter(fc[sel], y[sel], s=16, c=color, label=label, alpha=.85)
    ax.axhline(-np.log10(p['padj_cutoff']), color=PALETTE[5], ls='--', lw=.7)
    for v in (-p['fc_cutoff'], p['fc_cutoff']): ax.axvline(v, color=PALETTE[5], ls='--', lw=.7)
    ax.set(xlabel=f'log2 fold change ({case} vs {control})', ylabel='−log10 adjusted P')
    ax.legend(frameon=False)
    # A compact composition strip summarizes the actual Up/Down/NS proportions.
    strip = ax.inset_axes([0, 1.04, 1, .11])
    left = 0
    for label, color in [('Down', PALETTE[3]), ('NS', PALETTE[6]), ('Up', PALETTE[0])]:
        fraction = float((cls == label).mean())
        strip.barh(0, fraction, left=left, height=1, color=color)
        left += fraction
    strip.set(xlim=(0, 1), ylim=(-.5, .5)); strip.set_axis_off()
    # Place labels in separate left/right lanes, with evenly separated y positions.
    for label, side in [('Down', -1), ('Up', 1)]:
        ids = [i for i in order if cls[i] == label][:p['top_label_n']]
        ids.sort(key=lambda i: y[i])
        for j, i in enumerate(ids):
            ax.annotate(genes[i], (fc[i], y[i]), xytext=(.02 if side < 0 else .98, .15 + .65*(j+.5)/max(len(ids), 1)),
                        textcoords='axes fraction', ha='left' if side < 0 else 'right', fontsize=7,
                        arrowprops=dict(arrowstyle='-', color=PALETTE[5], lw=.5))
    _save(fig, out, 'volcano_deg', audits)
    fig = _fig(figsize=(11, 5)); axes = fig.subplots(1, 2)
    for j, g in enumerate(groups):
        sel = labels == g; axes[0].scatter(*scores[sel].T, c=PALETTE[j % 7], s=48, label=g)
    axes[0].set(xlabel=f'PC1 ({var[0]:.1f}%)', ylabel=f'PC2 ({var[1]:.1f}%)', title='a')
    axes[0].legend(frameon=False)
    ids = np.array([i for i in order if cls[i] != 'NS'][:30] or order[:30].tolist())
    z = x[ids]; z = (z-z.mean(axis=1, keepdims=True))/np.maximum(z.std(axis=1, keepdims=True), 1e-12)
    ro = leaves_list(linkage(z, method='average')) if len(z) > 1 else [0]
    co = leaves_list(linkage(z.T, method='average')) if len(samples) > 1 else [0]
    cmap = LinearSegmentedColormap.from_list('npg_diverging', [PALETTE[3], '#FFFFFF', PALETTE[0]])
    im = axes[1].imshow(z[ro][:, co], cmap=cmap, vmin=-2.5, vmax=2.5, aspect='auto', interpolation='nearest')
    axes[1].set(yticks=np.arange(len(ids)), yticklabels=genes[ids][ro], xticks=np.arange(len(samples)),
                xticklabels=np.array(samples)[co], title='b')
    axes[1].tick_params(axis='both', labelsize=7); axes[1].tick_params(axis='x', rotation=90)
    bar = axes[1].inset_axes([0, 1.01, 1, .025])
    bar.imshow([[groups.index(labels[i]) for i in co]], aspect='auto', cmap=ListedColormap(PALETTE[:len(groups)]), vmin=0, vmax=max(1,len(groups)-1)); bar.set_axis_off()
    fig.colorbar(im, ax=axes[1], label='Gene z-score', shrink=.55)
    _save(fig, out, 'pca_heatmap', audits)
    return qc


def _enrichment(root, p, out, audits):
    direction = p['direction']
    if direction not in ('all', 'up', 'down'): raise ValueError('Invalid direction')
    detected_cols = {}
    if p.get('deg_path'):
        h, rows = _table(_path(root, p['deg_path']))
        gene_col = _find_col(h, ('gene', 'symbol', 'gene_symbol', 'gene_name', 'Gene', 'GeneSymbol', 'gene_id', 'names')) or h[0]
        padj_col = _find_col(h, ('padj', 'p_val_adj', 'pvals_adj', 'FDR', 'fdr', 'adj.P.Val', 'qvalue', 'q_value'))
        fc_col = _find_col(h, ('log2FoldChange', 'log2FC', 'logFC', 'avg_log2FC', 'logfoldchanges', 'lfc'))
        detected_cols = {'gene_col': gene_col, 'padj_col': padj_col, 'fc_col': fc_col}
        if direction != 'all' and not fc_col: raise ValueError('Direction requires log2FoldChange (or logFC / avg_log2FC)')
        selected = []
        for r in rows:
            if padj_col:
                try: q = float(r[h.index(padj_col)])
                except ValueError: continue
                if not np.isfinite(q) or not 0 <= q <= p['padj_cutoff']: continue
            if direction != 'all' and fc_col:
                try: fc = float(r[h.index(fc_col)])
                except ValueError: continue
                if not np.isfinite(fc) or (fc <= 0 if direction == 'up' else fc >= 0): continue
            selected.append(r[h.index(gene_col)])
    else:
        selected = p.get('genes', [])
        if not isinstance(selected, (list, tuple)): raise ValueError('genes must be a list')
        if direction != 'all': raise ValueError('Direction requires a DEG table')
    genes = {str(g).strip().upper() for g in selected if str(g).strip()}
    if not genes: raise ValueError('No selected genes')
    sets = dict(BUILTIN_GENE_SETS)
    source = 'canonical-core-v1 (compact curated library; not MSigDB)'
    if p.get('gmt_path'):
        sets = {}; source = 'user GMT'
        for line in _path(root, p['gmt_path']).read_text(encoding='utf-8-sig').splitlines():
            if not line.strip():
                continue
            r = line.split('\t')
            members = frozenset(g.strip().upper() for g in r[2:] if g.strip())
            if len(r) < 3 or not r[0] or r[0] in sets or not members: raise ValueError('Malformed/duplicate/empty GMT set')
            sets[r[0]] = members
        if not sets: raise ValueError('Empty GMT')
    n, universe = len(genes), p['background_size']
    if max([n] + [len(v) for v in sets.values()]) > universe: raise ValueError('background_size smaller than query or pathway')
    records = []
    for name, members in sets.items():
        overlap = sorted(genes & members); k, m = len(overlap), len(members)
        # Universe must accommodate the union, even for zero-overlap pathways.
        if n + m - k > universe: raise ValueError('background_size smaller than query/pathway union')
        pv = float(stats.hypergeom.sf(k-1, universe, m, n))
        records.append([name, m, k, k/n, (k/n)/(m/universe), pv, 1., ';'.join(overlap)])
    q = _bh([r[5] for r in records])
    for r, value in zip(records, q): r[6] = float(value)
    records.sort(key=lambda r: (r[6], r[5], r[0]))
    _write(out, 'enrichment_results.tsv', ['pathway', 'set_size', 'overlap_count', 'gene_ratio', 'fold_enrichment', 'pvalue', 'padj', 'overlap_genes'], records)
    shown = [r for r in records if r[2] > 0][:p['top_n']][::-1]
    fig = _fig(figsize=(7, max(3.8, len(shown)*.44+2))); ax = fig.subplots()
    if shown:
        cmap = LinearSegmentedColormap.from_list('npg_sequential', [PALETTE[4], PALETTE[0], PALETTE[3]])
        max_size = 700
        sizes = [max_size*r[2]/max(r[2] for r in shown) for r in shown]
        im = ax.scatter([r[4] for r in shown], np.arange(len(shown)), s=sizes,
                        c=[-np.log10(max(r[6], 1e-300)) for r in shown], cmap=cmap)
        ax.set(yticks=np.arange(len(shown)), yticklabels=[r[0] for r in shown])
        fig.colorbar(im, ax=ax, label='−log10 adjusted P', orientation='horizontal',
                     aspect=10, fraction=.25, pad=.15)
        for k in sorted(set([min(r[2] for r in shown), max(r[2] for r in shown)])):
            ax.scatter([], [], s=max_size*k/max(r[2] for r in shown), c=PALETTE[5], label=str(k))
        ax.legend(title='Gene count', frameon=False, loc='lower right', fontsize=8,
                  labelspacing=1.2, handleheight=2, borderpad=.8)
        ax.margins(x=.2, y=.35)
    else: ax.text(.5, .5, 'No pathway overlaps', transform=ax.transAxes, ha='center')
    ax.set_xlabel('Fold enrichment')
    _save(fig, out, 'enrichment_dotplot', audits)
    id_hint = None
    if not shown:
        if any(re.match(r'^ENS[A-Z]*G\d+', g) for g in genes):
            id_hint = '检测到输入基因为 Ensembl ID，内置通路使用人类 Gene Symbol，请先转换基因名或上传匹配的 GMT 文件。'
        elif all(g.isdigit() for g in list(genes)[:10]):
            id_hint = '检测到输入基因为数字 Entrez ID，内置通路使用人类 Gene Symbol，请先转换基因名或上传匹配的 GMT 文件。'
    summary = dict(selected_genes=n, tested_pathways=len(sets), significant_pathways=int((q <= p['padj_cutoff']).sum()),
                   background_size=universe, gene_set_source=source, identifier_policy='Uppercase symbols; no ID conversion',
                   background_assumption='Size-only universe: all query and pathway symbols assumed eligible')
    if detected_cols:
        summary['detected_columns'] = detected_cols
    if id_hint:
        summary['id_hint'] = id_hint
    return summary


def _km(time, event):
    rows = [(0., 1., 1., 1., len(time), 0, 0, 0.)]; survival = 1.; greenwood = 0.
    for t in np.unique(time):
        risk = int((time >= t).sum()); d = int(((time == t) & (event == 1)).sum()); c = int(((time == t) & (event == 0)).sum())
        if d:
            survival *= 1-d/risk
            if risk > d: greenwood += d/(risk*(risk-d))
        lo = hi = survival
        if 0 < survival < 1:
            se = np.sqrt(greenwood)/abs(np.log(survival)); z = np.log(-np.log(survival))
            lo, hi = np.exp(-np.exp(z+1.95996398454*se)), np.exp(-np.exp(z-1.95996398454*se))
        rows.append((float(t), float(survival), float(lo), float(hi), risk, d, c, float(survival**2*greenwood)))
    return rows


def _logrank(time, event, labels, groups):
    observed = np.zeros(len(groups)); expected = observed.copy(); covariance = np.zeros((len(groups), len(groups)))
    for t in np.unique(time[event == 1]):
        n = np.array([((time >= t) & (labels == g)).sum() for g in groups], float)
        d = np.array([((time == t) & (event == 1) & (labels == g)).sum() for g in groups], float)
        total, deaths = n.sum(), d.sum(); observed += d; expected += deaths*n/total
        if total > 1:
            prop = n/total
            covariance += deaths*(total-deaths)/(total-1)*(np.diag(prop)-np.outer(prop, prop))
    rank = int(np.linalg.matrix_rank(covariance))
    delta = observed-expected
    statistic = max(0., float(delta @ np.linalg.pinv(covariance) @ delta)) if rank else 0.
    return dict(statistic=statistic, df=rank, pvalue=float(stats.chi2.sf(statistic, rank)) if rank else 1.,
                method='Mantel-Cox; tied deaths use hypergeometric covariance; chi-square asymptotic P')


def _survival(root, p, out, audits):
    h, rows = _table(_path(root, p['clinical_path']))
    tc = str(p.get('time_col') or '').strip() or _find_col(h, ('time', 'os_time', 'os.time', 'survival_months', 'survival_time', 'pfs_time', 'pfs.time', 'days', 'months'))
    ec = str(p.get('event_col') or '').strip() or _find_col(h, ('event', 'status', 'os_status', 'os', 'vital_status', 'pfs_status', 'pfs'))
    gc = str(p.get('group_col') or '').strip()
    if any(c not in h for c in (tc, ec, gc)): raise ValueError('Missing clinical time/event/group column')
    p.update(time_col=tc, event_col=ec)
    time = np.array([r[h.index(tc)] for r in rows], float); event = np.array([r[h.index(ec)] for r in rows], float)
    labels = np.array([r[h.index(gc)].strip() for r in rows])
    if not np.isfinite(time).all() or (time < 0).any() or not np.isin(event, [0, 1]).all() or any(not x for x in labels):
        raise ValueError('Clinical times must be finite/nonnegative; events binary; groups nonempty')
    try: numeric = labels.astype(float)
    except ValueError: numeric = None
    excluded = 0
    group_type = p.get('group_type', 'auto')
    if group_type not in ('auto', 'categorical', 'continuous'): raise ValueError('Invalid group_type')
    if group_type == 'continuous' and numeric is None: raise ValueError('Continuous groups require numeric values')
    if numeric is not None and not np.isfinite(numeric).all(): raise ValueError('Nonfinite expression/group')
    if numeric is not None and (group_type == 'continuous' or (group_type == 'auto' and len(np.unique(numeric)) > 2)):
        method = p['split_method']
        if method == 'median':
            threshold = float(np.median(numeric)); labels = np.where(numeric > threshold, 'High', 'Low'); p['split_thresholds'] = [threshold]
        elif method == 'quartile':
            low, high = np.quantile(numeric, [.25, .75]); keep = (numeric <= low) | (numeric >= high)
            if low == high: raise ValueError('Quartiles coincide')
            excluded = int((~keep).sum()); labels = np.where(numeric[keep] >= high, 'High', 'Low'); time, event = time[keep], event[keep]
            p['split_thresholds'] = [float(low), float(high)]
        else: raise ValueError('Invalid split_method')
    groups = sorted(set(labels))
    if len(groups) < 2: raise ValueError('At least two observed groups required')
    test = _logrank(time, event, labels, groups)
    points = np.linspace(0, time.max(), 6); curves = []; summary = {}
    fig = _fig(figsize=(8, 6)); axes = fig.subplots(2, 1, gridspec_kw={'height_ratios': [4, 1.2]}, sharex=True)
    for j, g in enumerate(groups):
        sel = labels == g; t, e = time[sel], event[sel]; km = _km(t, e); a = np.array(km)
        curves.extend([(g, *r) for r in km]); color = PALETTE[j % 7]
        median = next((r[0] for r in km if r[1] <= .5), None)
        risk = [int((t >= v).sum()) for v in points]
        summary[g] = dict(n=int(sel.sum()), events=int(e.sum()), median_survival=median, number_at_risk=risk)
        axes[0].step(a[:, 0], a[:, 1], where='post', color=color, lw=1.8, label=g)
        axes[0].fill_between(a[:, 0], a[:, 2], a[:, 3], step='post', color=color, alpha=.15)
        censored = a[:, 6] > 0
        axes[0].plot(a[censored, 0], a[censored, 1], '|', color=color, ms=7)
        for x, n in zip(points, risk): axes[1].text(x, j, str(n), ha='center', va='center', color=color)
    axes[0].set(ylabel='Survival probability', ylim=(-.03, 1.03)); axes[0].legend(frameon=False)
    axes[0].text(.97, .95, f"Log-rank p = {test['pvalue']:.3g}", transform=axes[0].transAxes, ha='right', va='top')
    axes[1].set(yticks=range(len(groups)), yticklabels=groups, xticks=points, xlabel=tc, ylim=(len(groups)-.3, -.8), title='Number at risk')
    for spine in axes[1].spines.values(): spine.set_visible(False)
    axes[1].tick_params(axis='y', length=0); axes[0].set_xlim(-.03*max(time.max(), 1), max(time.max(), 1)*1.03)
    _save(fig, out, 'km_survival', audits)
    _write(out, 'km_curves.tsv', ['group', 'time', 'survival', 'ci_lower', 'ci_upper', 'n_at_risk', 'events', 'censored', 'greenwood_variance'], curves)
    qc = dict(n_total=int(len(time)), n_events=int((event == 1).sum()), n_censored=int((event == 0).sum()),
              groups=summary, log_rank=test, risk_timepoints=points.tolist(), n_excluded_middle_quartiles=excluded,
              confidence_interval='95% Greenwood log-log; boundary survival 0/1 uses degenerate interval')
    _json(out / 'km_summary.json', qc)
    return qc


def _kmeans(x, k):
    k = min(k, len(np.unique(x, axis=0)))
    centers = [x[0]]
    for _ in range(1, k):
        dist = np.min(((x[:, None]-np.array(centers))**2).sum(axis=2), axis=1)
        centers.append(x[np.argmax(dist)])
    centers = np.array(centers); old = None
    for _ in range(100):
        labels = ((x[:, None]-centers)**2).sum(axis=2).argmin(axis=1)
        if old is not None and np.array_equal(old, labels): break
        old = labels.copy()
        for j in range(k):
            if (labels == j).any(): centers[j] = x[labels == j].mean(axis=0)
    return labels.astype(str)


def _singlecell(root, p, out, audits):
    genes, cells, counts = _matrix(_path(root, p['matrix_path']))
    total = counts.sum(axis=0); detected = (counts > 0).sum(axis=0)
    # Match both standard MT- / mt- and R make.names() converted MT. / mt.
    mt = np.array([bool(re.match(r'^MT[-.]', g, flags=re.I)) for g in genes])
    pct = counts[mt].sum(axis=0)/np.maximum(total, 1)*100
    keep = (total > 0) & (detected >= p['min_genes']) & (pct <= p['max_mt_pct'])
    _write(out, 'cell_qc.tsv', ['cell', 'n_counts', 'n_genes', 'pct_mt', 'passed'], zip(cells, total, detected, pct, keep))
    if keep.sum() < 3: raise ValueError('At least three cells must pass QC')
    x = np.log1p(counts[:, keep]/total[keep]*1e4)
    means = x.mean(axis=1); dispersion = x.var(axis=1)/np.maximum(means, 1e-12)
    ids = np.array([i for i in np.argsort(-dispersion, kind='stable') if means[i] > 0][:p['n_hvg']])
    if not len(ids): raise ValueError('No expressed genes remain after QC')
    _write(out, 'hvg_genes.tsv', ['gene', 'mean', 'dispersion'], [(genes[i], means[i], dispersion[i]) for i in ids])
    scores, variance = _pca(x[ids].T)
    if p.get('clusters_path'):
        h, rows = _table(_path(root, p['clusters_path']))
        if len(h) < 2: raise ValueError('Cluster table requires cell and cluster columns')
        cc = _find_col(h, ('cell', 'sample', 'barcode', 'cell_id')) or h[0]
        lc = _find_col(h, ('cluster', 'group', 'cell_type', 'celltype', 'leiden', 'louvain', 'label')) or h[1]
        mapping = {r[h.index(cc)]: r[h.index(lc)] for r in rows}
        if len(mapping) != len(rows) or any(c not in mapping or not mapping[c] for c in np.array(cells)[keep]): raise ValueError('Missing/duplicate cell cluster labels')
        labels = np.array([mapping[c] for c in np.array(cells)[keep]])
    else:
        # Cluster on up to 20 components, rather than only the displayed two.
        centered = x[ids].T-x[ids].T.mean(axis=0)
        u, s, _ = np.linalg.svd(centered, full_matrices=False)
        labels = _kmeans(u[:, :20]*s[:20], min(p['n_clusters'], int(keep.sum())))
    groups = sorted(set(labels)); markers = []
    for g in groups:
        a, b = x[:, labels == g], x[:, labels != g]
        if not b.shape[1]: continue
        fc = (a.mean(axis=1)-b.mean(axis=1))/np.log(2); pv = _welch(a, b); q = _bh(pv)
        order = sorted(range(len(genes)), key=lambda i: (q[i], -fc[i], genes[i]))
        markers.extend([(g, genes[i], float(fc[i]), float(pv[i]), float(q[i])) for i in order if fc[i] > 0])
    _write(out, 'cluster_markers.tsv', ['cluster', 'gene', 'log2FoldChange', 'pvalue', 'padj'], markers)
    fig = _fig(figsize=(11, 4)); axes = fig.subplots(1, 3)
    # Comparable log-count axes for QC with a separate percent axis for MT.
    qcvalues = [np.log10(total+1), np.log10(detected+1), pct]
    twins = axes[0].twinx()
    for j, values in enumerate(qcvalues):
        ax = axes[0] if j < 2 else twins
        if np.ptp(values) > 0 and len(values) > 1:
            parts = ax.violinplot([values], positions=[j], widths=.6, showextrema=False)
            for body in parts['bodies']: body.set_facecolor(PALETTE[j]); body.set_alpha(.3)
        jitter = np.random.default_rng(0).uniform(-.12, .12, len(values))
        ax.scatter(j+jitter, values, s=26, c=PALETTE[j], alpha=.8)
    axes[0].set(xticks=[0, 1, 2], xticklabels=['Counts', 'Genes', 'MT'], ylabel='log10(count + 1)', title='a'); twins.set_ylabel('Mitochondrial (%)')
    axes[1].scatter(means, dispersion, c=PALETTE[6], s=48); axes[1].scatter(means[ids], dispersion[ids], c=PALETTE[0], s=90)
    axes[1].set(xlabel='Mean log expression', ylabel='Variance / mean', title='b')
    for j, g in enumerate(groups):
        sel = labels == g; axes[2].scatter(*scores[sel].T, c=PALETTE[j % 7], s=75, alpha=.85)
        center = scores[sel].mean(axis=0)
        axes[2].text(*center, str(g), ha='center', va='center', fontsize=10, bbox=dict(facecolor='white', edgecolor='none', alpha=.8, pad=1.5))
    axes[2].set(xlabel=f'PC1 ({variance[0]:.1f}%)', ylabel=f'PC2 ({variance[1]:.1f}%)', title='c')
    _save(fig, out, 'scrna_qc_pca', audits)
    qc_warnings = []
    if int(mt.sum()) == 0:
        qc_warnings.append('未检测到 MT-/mt-/MT. 线粒体基因，请确认基因名是否为 Gene Symbol 或已提前剔除线粒体基因。')
    if int((~keep).sum()) > len(cells) * 0.5:
        qc_warnings.append(f'过滤掉超过一半细胞（{int((~keep).sum())}/{len(cells)}），建议检查 min_genes 与 max_mt_pct 阈值是否过严。')
    summary = dict(n_cells_input=len(cells), n_cells_passed=int(keep.sum()), n_cells_filtered=int((~keep).sum()),
                   n_mitochondrial_genes=int(mt.sum()), n_hvg=len(ids), cluster_sizes={g: int((labels == g).sum()) for g in groups},
                   cell_clusters=dict(zip(np.array(cells)[keep].tolist(), labels.tolist())),
                   pca_explained_variance_pct=variance.tolist(), marker_method='Welch on log1p CP10k; BH per cluster; unreplicated groups get P=1',
                   random_seed=0)
    if qc_warnings:
        summary['qc_warnings'] = qc_warnings
    return summary


def _validate(p):
    for key in ('min_count', 'fc_cutoff', 'max_mt_pct'):
        if key in p and (not np.isfinite(float(p[key])) or float(p[key]) < 0): raise ValueError(f'Invalid {key}')
    if 'max_mt_pct' in p and float(p['max_mt_pct']) > 100: raise ValueError('Invalid max_mt_pct')
    if 'padj_cutoff' in p and not 0 < float(p['padj_cutoff']) <= 1: raise ValueError('Invalid padj_cutoff')
    for key in ('top_label_n', 'top_n', 'n_hvg', 'n_clusters', 'min_genes', 'background_size'):
        if key in p:
            value = p[key]
            if isinstance(value, bool) or int(value) != float(value) or int(value) < (0 if key in ('top_label_n', 'min_genes') else 1): raise ValueError(f'Invalid {key}')
            p[key] = int(value)
    for key in ('min_count', 'fc_cutoff', 'max_mt_pct', 'padj_cutoff'):
        if key in p: p[key] = float(p[key])


def run_pipeline(pipeline_id: str, work_dir: Path, params: dict) -> dict:
    """Run a local SOP into a fresh results directory; return artifact paths and QC.

    ``run_slug`` optionally names a new immediate child of results (never reused).
    Input hashes are verified after computation to catch concurrent input changes.
    """
    entry = next((e for e in PIPELINE_CATALOG if e['id'] == pipeline_id), None)
    if entry is None: raise ValueError(f'Unknown pipeline: {pipeline_id}')
    root = Path(work_dir).resolve()
    if not root.is_dir(): raise ValueError('work_dir must exist')
    p = {**entry['default_params'], **params}
    p = {k: str(v) if isinstance(v, Path) else v for k, v in p.items()}
    _validate(p)
    required = {'bulk_rnaseq_deg': ['counts_path', 'meta_path'],
                'survival_clinical_sop': ['clinical_path', 'group_col'],
                'singlecell_qc_sop': ['matrix_path']}.get(pipeline_id, [])
    inputs = {}
    for key, value in p.items():
        if key.endswith('_path') and value:
            path = _path(root, value)
            if not path.is_file(): raise ValueError(f'Missing input: {key}')
            inputs[key] = path
    if any(not p.get(k) for k in required): raise ValueError('Missing required pipeline input')
    def digest(path):
        h = hashlib.sha256()
        with path.open('rb') as f:
            for chunk in iter(lambda: f.read(1024*1024), b''): h.update(chunk)
        return h.hexdigest()
    hashes = {k: {'path': str(v.relative_to(root)), 'sha256': digest(v)} for k, v in inputs.items()}
    started = datetime.now(timezone.utc)
    prefix = 'bulk_rnaseq' if pipeline_id == 'bulk_rnaseq_deg' else pipeline_id.removesuffix('_sop')
    slug = str(p.get('run_slug') or f'sop_{prefix}_{started:%Y%m%dT%H%M%S%fZ}')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,119}', slug): raise ValueError('Invalid run_slug')
    results = _path(root, 'results'); results.mkdir(exist_ok=True)
    out = _path(root, results / slug)
    if out.parent != results: raise ValueError('Invalid output directory')
    out.mkdir(exist_ok=False)
    audits = {}
    handlers = dict(bulk_rnaseq_deg=_bulk, pathway_enrichment_sop=_enrichment, survival_clinical_sop=_survival, singlecell_qc_sop=_singlecell)
    with _LOCK, matplotlib.rc_context(_STYLE):
        qc = handlers[pipeline_id](root, p, out, audits)
    if any(digest(path) != hashes[k]['sha256'] for k, path in inputs.items()): raise ValueError('Input changed during execution')
    if pipeline_id != 'survival_clinical_sop': _json(out / 'qc_summary.json', qc)
    versions = {'python': platform.python_version(), 'numpy': np.__version__, 'scipy': scipy.__version__, 'matplotlib': matplotlib.__version__}
    try: versions['pandas'] = importlib.metadata.version('pandas')
    except importlib.metadata.PackageNotFoundError: versions['pandas'] = None
    outputs = sorted([f.name for f in out.iterdir()] + ['sop_run_manifest.json'])
    manifest = dict(schema_version=1, pipeline_id=pipeline_id, run_slug=slug,
                    started_at=started.isoformat(), completed_at=datetime.now(timezone.utc).isoformat(),
                    input_files=hashes, parameters=p, package_versions=versions, qc_summary=qc,
                    output_files=outputs, figure_audits=audits,
                    all_figure_audits_passed=all(a['passed'] for a in audits.values()))
    _json(out / 'sop_run_manifest.json', manifest)
    return dict(pipeline_id=pipeline_id, run_slug=slug, output_dir=str(out),
                manifest_path=str(out / 'sop_run_manifest.json'), outputs=[str(out / f) for f in outputs],
                qc_summary=qc, figure_audits=audits, manifest=manifest)
