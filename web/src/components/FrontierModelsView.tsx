import { useMemo, useState } from "react";

type CategoryId = "all" | "genome" | "protein" | "singlecell" | "drug";

type FrontierModel = {
  id: string;
  name: string;
  org: string;
  year: string;
  venue: string;
  category: Exclude<CategoryId, "all">;
  arch: string;
  summary: string;
  useCase: string;
  hfUrl: string;
  hfLabel?: string;
  paperUrl?: string;
  extraUrl?: string;
  extraLabel?: string;
};

const CATEGORIES: { id: CategoryId; label: string }[] = [
  { id: "all", label: "全部" },
  { id: "genome", label: "生成式基因组" },
  { id: "protein", label: "蛋白结构与设计" },
  { id: "singlecell", label: "单细胞基础模型" },
  { id: "drug", label: "分子与对接生成" },
];

const MODELS: FrontierModel[] = [
  {
    id: "evo2",
    name: "Evo 2",
    org: "Arc Institute / Stanford",
    year: "2025",
    venue: "Preprint",
    category: "genome",
    arch: "StripedHyena 2 · 1M bp 上下文",
    summary: "单碱基分辨率生成式基因组基础模型，支持从头 DNA 生成与零样本变异打分。",
    useCase: "致病变异预测、启动子/CRISPR 元件与微生物基因簇设计",
    hfUrl: "https://huggingface.co/arcinstitute/evo2_7b",
    extraUrl: "https://github.com/ArcInstitute/evo2",
    extraLabel: "GitHub",
  },
  {
    id: "ntv2",
    name: "Nucleotide Transformer v2",
    org: "InstaDeep / NVIDIA",
    year: "2024",
    venue: "Nature Methods",
    category: "genome",
    arch: "多物种 DNA Encoder Transformer",
    summary: "覆盖人类与 850+ 物种的基因组预训练编码器，适合微调表观与调控任务。",
    useCase: "启动子/增强子、剪接位点与组蛋白修饰预测",
    hfUrl: "https://huggingface.co/InstaDeepAI/nucleotide-transformer-v2-500m-multi-species",
    paperUrl: "https://www.nature.com/articles/s41592-024-02523-z",
  },
  {
    id: "caduceus",
    name: "Caduceus",
    org: "Cornell / Princeton",
    year: "2024",
    venue: "ICML",
    category: "genome",
    arch: "双向 Mamba · 反向互补等变",
    summary: "专为双链 DNA 反向互补对称性设计的长序列状态空间模型（131kb）。",
    useCase: "长程非编码变异效应预测与调控语法建模",
    hfUrl: "https://huggingface.co/kuleshov-group/caduceus-ps_seqlen-131k_d_model-256_n_layer-16",
  },
  {
    id: "dnabert2",
    name: "DNABERT-2",
    org: "Northwestern Univ.",
    year: "2024",
    venue: "ICLR",
    category: "genome",
    arch: "Transformer + BPE + ALiBi",
    summary: "轻量级多物种基因组预训练模型，适合快速微调 DNA 序列分类基准。",
    useCase: "启动子、TF 结合位点与甲基化区域识别",
    hfUrl: "https://huggingface.co/zhihan1996/DNABERT-2-117M",
  },
  {
    id: "alphafold3",
    name: "AlphaFold 3",
    org: "Google DeepMind",
    year: "2024",
    venue: "Nature",
    category: "protein",
    arch: "Pairformer + 全原子扩散",
    summary: "统一预测蛋白质、DNA、RNA、小分子配体及修饰复合物的三维原子结构。",
    useCase: "蛋白-配体共折叠、抗体-抗原与核酸复合物建模",
    hfUrl: "https://huggingface.co/OpenFold",
    hfLabel: "HF · OpenFold",
    extraUrl: "https://alphafoldserver.com/",
    extraLabel: "在线预测",
    paperUrl: "https://www.nature.com/articles/s41586-024-07487-w",
  },
  {
    id: "boltz2",
    name: "Boltz-2",
    org: "MIT Jameel Clinic",
    year: "2025",
    venue: "MIT",
    category: "protein",
    arch: "全原子扩散 + 亲和力预测头",
    summary: "开源生物分子复合物折叠模型，同步输出三维结构与小分子结合亲和力。",
    useCase: "复合物结构预测、先导化合物初筛与突变体比较",
    hfUrl: "https://huggingface.co/boltz-community/boltz-2",
  },
  {
    id: "chai1",
    name: "Chai-1",
    org: "Chai Discovery",
    year: "2024",
    venue: "Open Weights",
    category: "protein",
    arch: "多模态 Transformer + 扩散",
    summary: "支持单序列（免 MSA）与多模态约束的开源蛋白/核酸/配体折叠模型。",
    useCase: "浅 MSA 抗体、设计蛋白与小分子结合口袋评估",
    hfUrl: "https://huggingface.co/chaidiscovery/chai-1",
  },
  {
    id: "esm3",
    name: "ESM3",
    org: "EvolutionaryScale",
    year: "2025",
    venue: "Science",
    category: "protein",
    arch: "序列/结构/功能多模态离散扩散",
    summary: "把蛋白序列、三维结构与功能注释统一到同一生成空间，支持条件可控设计。",
    useCase: "活性中心支架设计、功能蛋白从头生成与突变打分",
    hfUrl: "https://huggingface.co/EvolutionaryScale/esm3-sm-open-v1",
    paperUrl: "https://www.science.org/doi/10.1126/science.ads0018",
  },
  {
    id: "esm2",
    name: "ESM-2 / ESMFold",
    org: "Meta FAIR",
    year: "2023",
    venue: "Science",
    category: "protein",
    arch: "蛋白语言模型 + 单序列折叠",
    summary: "经典蛋白序列语言模型，直接从单条序列提取进化表征并快速预测结构。",
    useCase: "蛋白嵌入特征提取、变异效应评估与高通量单序列折叠",
    hfUrl: "https://huggingface.co/facebook/esm2_t33_650M_UR50D",
    extraUrl: "https://huggingface.co/facebook/esmfold_v1",
    extraLabel: "ESMFold",
  },
  {
    id: "rfdiffusion",
    name: "RFdiffusion",
    org: "UW Baker Lab",
    year: "2023",
    venue: "Nature",
    category: "protein",
    arch: "SE(3)-等变骨架扩散",
    summary: "从头生成蛋白质三维骨架的代表模型，常与 ProteinMPNN 组成经典设计管线。",
    useCase: "靶点结合蛋白（Binder）、酶活性基序支架与对称纳米笼设计",
    hfUrl: "https://huggingface.co/models?search=RFdiffusion",
    hfLabel: "HF 相关权重",
    paperUrl: "https://www.nature.com/articles/s41586-023-06415-8",
    extraUrl: "https://github.com/RosettaCommons/RFdiffusion",
    extraLabel: "GitHub",
  },
  {
    id: "proteinmpnn",
    name: "ProteinMPNN",
    org: "UW Baker Lab",
    year: "2022",
    venue: "Science",
    category: "protein",
    arch: "消息传递图神经网络（逆折叠）",
    summary: "给定蛋白三维骨架，快速设计高折叠率与高表达稳定性的氨基酸序列。",
    useCase: "骨架序列填装、热稳定性改造与固定活性位点重设计",
    hfUrl: "https://huggingface.co/spaces/simonduerr/ProteinMPNN",
    hfLabel: "HF 在线 Space",
    paperUrl: "https://www.science.org/doi/10.1126/science.add2187",
  },
  {
    id: "scgpt",
    name: "scGPT",
    org: "Univ. of Toronto",
    year: "2024",
    venue: "Nature Methods",
    category: "singlecell",
    arch: "单细胞生成式 Transformer",
    summary: "基于约 3,300 万单细胞预训练的基础模型，统一支持注释、整合与扰动预测。",
    useCase: "跨批次整合、细胞类型注释与基因敲除响应预测",
    hfUrl: "https://huggingface.co/tdc/scGPT",
    paperUrl: "https://www.nature.com/articles/s41592-024-02201-0",
  },
  {
    id: "geneformer",
    name: "Geneformer",
    org: "Broad / Theodoris Lab",
    year: "2023",
    venue: "Nature",
    category: "singlecell",
    arch: "基因表达排名编码 Transformer",
    summary: "通过单细胞内基因相对表达排序学习调控网络上下文，抗批次噪声能力强。",
    useCase: "疾病驱动因子筛选、虚拟基因敲除与药物重定位",
    hfUrl: "https://huggingface.co/ctheodoris/Geneformer",
    paperUrl: "https://www.nature.com/articles/s41586-023-06139-9",
  },
  {
    id: "scfoundation",
    name: "scFoundation",
    org: "BioMap / 清华团队",
    year: "2024",
    venue: "Nature Methods",
    category: "singlecell",
    arch: "xTrimoGene 非对称编码-解码",
    summary: "亿级参数单细胞大模型，覆盖 19,264 个基因并显式保留测序深度信息。",
    useCase: "表达插补增强、药物敏感性预测与稀有亚群表征",
    hfUrl: "https://huggingface.co/perturblab/scfoundation-cell",
    paperUrl: "https://www.nature.com/articles/s41592-024-02305-7",
  },
  {
    id: "diffdock",
    name: "DiffDock-L",
    org: "MIT CSAIL",
    year: "2024",
    venue: "ICLR",
    category: "drug",
    arch: "SE(3) 分子对接扩散模型",
    summary: "面向未知口袋的盲分子对接扩散模型，同步预测小分子结合构象与置信度。",
    useCase: "盲对接口袋发现、与传统对接互补复核与姿态初筛",
    hfUrl: "https://huggingface.co/spaces/reginabarzilaygroup/DiffDock-Web",
    hfLabel: "HF 在线 Space",
  },
];

export default function FrontierModelsView() {
  const [cat, setCat] = useState<CategoryId>("all");
  const [query, setQuery] = useState("");

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return MODELS.filter((m) => {
      if (cat !== "all" && m.category !== cat) return false;
      if (!q) return true;
      return (
        m.name.toLowerCase().includes(q) ||
        m.org.toLowerCase().includes(q) ||
        m.arch.toLowerCase().includes(q) ||
        m.summary.toLowerCase().includes(q) ||
        m.useCase.toLowerCase().includes(q)
      );
    });
  }, [cat, query]);

  return (
    <div className="page frontier-page">
      <div className="page-head">
        <div>
          <h2>前沿生命科学模型</h2>
          <p className="muted small">
            精选生成式基因组、蛋白结构与设计、单细胞基础模型及分子对接方向代表工作，直达 Hugging Face 模型页与原文。
          </p>
        </div>
        <span className="chip">{filtered.length} / {MODELS.length} 个模型</span>
      </div>

      <div className="card frontier-toolbar">
        <div className="row wrap" style={{ gap: 8, alignItems: "center", justifyContent: "space-between" }}>
          <div className="row wrap" style={{ gap: 6 }}>
            {CATEGORIES.map((c) => (
              <button
                key={c.id}
                type="button"
                className={"btn sm" + (cat === c.id ? " primary" : "")}
                onClick={() => setCat(c.id)}
              >
                {c.label}
              </button>
            ))}
          </div>
          <input
            aria-label="搜索前沿模型"
            placeholder="搜索 Evo 2 / ESM3 / Boltz / scGPT…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            style={{ minWidth: 256 }}
          />
        </div>
      </div>

      <div className="frontier-grid">
        {filtered.map((m) => (
          <article key={m.id} className="card frontier-card">
            <div className="frontier-card-head">
              <div>
                <h3>{m.name}</h3>
                <div className="muted small">
                  {m.org} · {m.venue} {m.year}
                </div>
              </div>
              <span className="chip">{CATEGORIES.find((c) => c.id === m.category)?.label}</span>
            </div>

            <p className="frontier-summary">{m.summary}</p>

            <div className="frontier-meta">
              <div><span className="muted">架构：</span>{m.arch}</div>
              <div><span className="muted">应用：</span>{m.useCase}</div>
            </div>

            <div className="row wrap frontier-links">
              <a
                className="btn sm primary"
                href={m.hfUrl}
                target="_blank"
                rel="noreferrer"
              >
                🤗 {m.hfLabel || "Hugging Face"} ↗
              </a>
              {m.extraUrl && (
                <a className="btn sm" href={m.extraUrl} target="_blank" rel="noreferrer">
                  {m.extraLabel || "主页"} ↗
                </a>
              )}
              {m.paperUrl && (
                <a className="btn sm" href={m.paperUrl} target="_blank" rel="noreferrer">
                  论文 ↗
                </a>
              )}
            </div>
          </article>
        ))}
      </div>

      {filtered.length === 0 && (
        <div className="card empty">未匹配到符合条件的前沿模型，试试清除搜索词或切换分类。</div>
      )}
    </div>
  );
}
