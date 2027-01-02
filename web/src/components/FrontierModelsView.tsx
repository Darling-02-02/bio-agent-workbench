import { useMemo, useState } from "react";
import type { Session, ToastItem } from "../types";

type CategoryId = "all" | "genome" | "protein" | "singlecell" | "drug";
type VramTier = "all" | "local24" | "cluster";

type FrontierModel = {
  id: string;
  name: string;
  org: string;
  year: string;
  venue: string;
  category: Exclude<CategoryId, "all">;
  architecture: string;
  vram: string;
  vramTier: Exclude<VramTier, "all">;
  tagline: string;
  principles: string;
  io: string;
  useCases: string;
  license: string;
  repoUrl: string;
  paperUrl?: string;
  installSteps: string[];
  verifyCmd: string;
  estSize: string;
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
    venue: "Arc / Preprint",
    category: "genome",
    architecture: "StripedHyena 2（长上下文混合卷积/注意力，7B / 40B）",
    vram: "7B 约 16–24GB（FP8/BF16）；40B 需多卡 H100/A100",
    vramTier: "cluster",
    tagline: "百万碱基级生成式基因组基础模型，支持从头 DNA 序列生成与变异效应打分。",
    principles: "在跨生命域海量基因组序列上做单碱基自回归预训练，上下文窗口达 1M bp，可捕捉远端调控语法、密码子偏好与基因岛结构。",
    io: "输入：DNA 序列或变异位点 → 输出：序列似然得分、致病性/适应性变化与生成序列",
    useCases: "零样本致病变异预测、启动子/CRISPR 元件设计、噬菌体或微生物基因簇生成。",
    license: "Apache-2.0（代码与权重）",
    repoUrl: "https://github.com/ArcInstitute/evo2",
    estSize: "7B 权重约 14GB；40B 约 80GB+",
    installSteps: [
      "conda create -n evo2 python=3.11 -y && conda activate evo2",
      "pip install evo2",
    ],
    verifyCmd: "python -c \"from evo2 import Evo2; print('evo2 import ok')\"",
  },
  {
    id: "ntv2",
    name: "Nucleotide Transformer v2",
    org: "InstaDeep / NVIDIA",
    year: "2024",
    venue: "Nature Methods",
    category: "genome",
    architecture: "Encoder Transformer（50M / 100M / 250M / 500M / 2.5B）",
    vram: "50M–500M 单卡 8–24GB 可跑（3090 友好）",
    vramTier: "local24",
    tagline: "多物种 DNA 编码器基础模型，适合微调做调控元件与表观特征预测。",
    principles: "使用 6-mer 分词在人类千人基因组与 850+ 物种基因组上做掩码语言建模（MLM），提供高质量核酸语义向量。",
    io: "输入：DNA 片段 → 输出：token/序列嵌入向量或下游微调分类/回归结果",
    useCases: "启动子/增强子识别、剪接位点预测、组蛋白修饰预测与 ChIP/ATAC 任务迁移。",
    license: "CC-BY-NC-SA-4.0 / 开源代码",
    repoUrl: "https://github.com/instadeepai/nucleotide-transformer",
    paperUrl: "https://www.nature.com/articles/s41592-024-02523-z",
    estSize: "500M 权重约 2GB",
    installSteps: [
      "uv venv .venv-nt && source .venv-nt/bin/activate",
      "uv pip install torch transformers accelerate",
    ],
    verifyCmd: "python -c \"import transformers; print(transformers.__version__)\"",
  },
  {
    id: "caduceus",
    name: "Caduceus",
    org: "Cornell / Princeton",
    year: "2024",
    venue: "ICML",
    category: "genome",
    architecture: "双向 Mamba（BiMamba，状态空间模型 + 反向互补等变）",
    vram: "单卡 12–24GB 可跑",
    vramTier: "local24",
    tagline: "专为双链 DNA 反向互补对称性设计的长序列基因组状态空间模型。",
    principles: "在线性复杂度 Mamba 主干中引入双链反向互补（RC）等变约束，避免重复学正负链，显著提升长程变异预测效率。",
    io: "输入：单碱基 DNA 序列（最高 131kb）→ 输出：等变表征与变异效应得分",
    useCases: "长程非编码变异打分、基因调控建模与低显存长序列微调。",
    license: "Apache-2.0",
    repoUrl: "https://github.com/kuleshov-group/caduceus",
    estSize: "权重约 0.5–1GB",
    installSteps: [
      "conda create -n caduceus python=3.10 -y && conda activate caduceus",
      "pip install torch transformers mamba-ssm",
    ],
    verifyCmd: "python -c \"import transformers, torch; print(torch.cuda.is_available())\"",
  },
  {
    id: "dnabert2",
    name: "DNABERT-2",
    org: "Northwestern Univ.",
    year: "2024",
    venue: "ICLR",
    category: "genome",
    architecture: "Transformer + BPE 分词 + ALiBi 位置编码（117M）",
    vram: "单卡 6–12GB / CPU 也能小样本体验",
    vramTier: "local24",
    tagline: "轻量级多物种基因组预训练模型，入门微调 DNA 分类任务的首选。",
    principles: "用 Byte-Pair Encoding（BPE）替代固定 k-mer 消除信息泄漏并压缩序列长度，ALiBi 支持推理阶段外推更长序列。",
    io: "输入：DNA 序列 → 输出：序列嵌入向量 / 分类预测",
    useCases: "启动子、TF 结合位点、甲基化区域识别与多物种迁移基准评测。",
    license: "Apache-2.0",
    repoUrl: "https://github.com/MAGICS-LAB/DNABERT_2",
    estSize: "权重约 0.5GB",
    installSteps: [
      "uv venv .venv-dnabert2 && source .venv-dnabert2/bin/activate",
      "uv pip install torch transformers einops",
    ],
    verifyCmd: "python -c \"import transformers; print('dnabert2 env ready')\"",
  },
  {
    id: "alphafold3",
    name: "AlphaFold 3",
    org: "Google DeepMind",
    year: "2024",
    venue: "Nature",
    category: "protein",
    architecture: "Pairformer + 全原子扩散模块（Diffusion）",
    vram: "建议单卡 ≥ 40GB–80GB（A100/H100；小体系可尝试 24GB）",
    vramTier: "cluster",
    tagline: "统一预测蛋白质、DNA、RNA、小分子配体与修饰复合物的三维原子结构。",
    principles: "以 Pairformer 替代 Evoformer 并用全原子扩散模型直接生成三维坐标，输出 pLDDT、PAE 与 ipTM 等置信度指标。",
    io: "输入：JSON（蛋白/核酸/配体序列与 SMILES）→ 输出：mmCIF 三维结构 + 置信度 JSON",
    useCases: "蛋白-配体共折叠、抗体-抗原界面建模、核酸结合蛋白复合物预测。",
    license: "代码开源；权重需学术申请（非商用）",
    repoUrl: "https://github.com/google-deepmind/alphafold3",
    paperUrl: "https://www.nature.com/articles/s41586-024-07487-w",
    estSize: "MSA 数据库 > 600GB（共享盘慎拉，需审批）",
    installSteps: [
      "git clone https://github.com/google-deepmind/alphafold3.git",
      "# 需先在官方申请模型权重，并确认 MSA 数据库共享路径",
    ],
    verifyCmd: "python -c \"print('请先确认 AF3 权重与数据库路径')\"",
  },
  {
    id: "boltz2",
    name: "Boltz-2",
    org: "MIT Jameel Clinic",
    year: "2025",
    venue: "MIT / Preprint",
    category: "protein",
    architecture: "开源全原子扩散结构与结合亲和力联合预测模型",
    vram: "单卡 24GB（RTX 3090）可跑中小体系",
    vramTier: "local24",
    tagline: "完全开源的生物分子复合物预测模型，同时输出结构与小分子结合亲和力。",
    principles: "对标 AlphaFold 3 的开源架构，并新增亲和力预测头（Affinity Head），用于虚拟筛选优先级排序。",
    io: "输入：YAML（蛋白/RNA/DNA/SMILES）→ 输出：结构 CIF/PDB + pLDDT/ipTM + 亲和力估值",
    useCases: "开源无申请门槛的复合物结构预测、苗头化合物初筛与突变对比。",
    license: "MIT（代码与权重全开源）",
    repoUrl: "https://github.com/jwohlwend/boltz",
    estSize: "权重约 4–6GB",
    installSteps: [
      "conda create -n boltz python=3.11 -y && conda activate boltz",
      "pip install boltz",
    ],
    verifyCmd: "boltz --help",
  },
  {
    id: "chai1",
    name: "Chai-1",
    org: "Chai Discovery",
    year: "2024",
    venue: "Preprint / Open Weights",
    category: "protein",
    architecture: "多模态 Transformer + 扩散模块（可选免 MSA 模式）",
    vram: "单卡 24GB（RTX 3090）可跑常规复合物",
    vramTier: "local24",
    tagline: "支持单序列（免 MSA）与多模态约束的开源复合物折叠模型。",
    principles: "结合蛋白语言模型特征与全原子扩散，在缺少深层 MSA 时仍能保持较好的结构与配体对接表现。",
    io: "输入：FASTA（蛋白/核酸/配体）→ 输出：复合物 CIF 结构 + 置信度指标",
    useCases: "抗体/设计蛋白等浅 MSA 序列预测、小分子口袋评估。",
    license: "Apache-2.0",
    repoUrl: "https://github.com/chaidiscovery/chai-lab",
    estSize: "权重约 3–5GB",
    installSteps: [
      "conda create -n chai python=3.10 -y && conda activate chai",
      "pip install chai_lab",
    ],
    verifyCmd: "python -c \"import chai_lab; print('chai_lab ok')\"",
  },
  {
    id: "esm3",
    name: "ESM3",
    org: "EvolutionaryScale",
    year: "2025",
    venue: "Science",
    category: "protein",
    architecture: "多模态生成式离散扩散语言模型（序列/结构/功能）",
    vram: "开源版 1.4B 单卡 16–24GB（3090 可跑）",
    vramTier: "local24",
    tagline: "把蛋白序列、三维结构与功能注释统一到同一离散词表进行可控生成。",
    principles: "将结构 tokenized 为离散码本，支持在任意模态（如指定活性位点几何）做条件提示并生成全新蛋白序列。",
    io: "输入：部分序列/结构/功能提示 → 输出：补全或从头设计的蛋白序列与结构",
    useCases: "活性中心支架设计、荧光/酶功能迁移、零样本突变打分与嵌入提取。",
    license: "开源版代码与权重可用（Cambrian Open License）",
    repoUrl: "https://github.com/evolutionaryscale/esm",
    paperUrl: "https://www.science.org/doi/10.1126/science.ads0018",
    estSize: "esm3-sm-open 约 3GB",
    installSteps: [
      "conda create -n esm3 python=3.11 -y && conda activate esm3",
      "pip install esm",
    ],
    verifyCmd: "python -c \"import esm; print('esm ok')\"",
  },
  {
    id: "rfdiffusion",
    name: "RFdiffusion",
    org: "UW Baker Lab",
    year: "2023",
    venue: "Nature",
    category: "protein",
    architecture: "SE(3)-等变扩散模型（基于 RoseTTAFold 微调）",
    vram: "单卡 16–24GB（RTX 3090 可跑）",
    vramTier: "local24",
    tagline: "从头生成蛋白质三维骨架的经典扩散模型，常与 ProteinMPNN 联用。",
    principles: "在 SE(3) 刚体变换空间上对氨基酸骨架坐标逐步去噪，可按热点残基或对称性约束设计结合蛋白（Binder）。",
    io: "输入：靶标 PDB + 热点残基/长度范围 → 输出：全新骨架 PDB 集合",
    useCases: "靶点结合蛋白（Binder）设计、酶活性基序支架化、纳米笼/对称复合物设计。",
    license: "BSD-3-Clause",
    repoUrl: "https://github.com/RosettaCommons/RFdiffusion",
    paperUrl: "https://www.nature.com/articles/s41586-023-06415-8",
    estSize: "权重约 2–4GB",
    installSteps: [
      "git clone https://github.com/RosettaCommons/RFdiffusion.git",
      "conda env create -f RFdiffusion/env/SE3nv.yml",
    ],
    verifyCmd: "python -c \"import torch; print('cuda:', torch.cuda.is_available())\"",
  },
  {
    id: "proteinmpnn",
    name: "ProteinMPNN",
    org: "UW Baker Lab",
    year: "2022",
    venue: "Science",
    category: "protein",
    architecture: "消息传递图神经网络（Message Passing GNN）",
    vram: "极轻量：CPU 或任意 4GB+ GPU 秒出结果",
    vramTier: "local24",
    tagline: "经典逆折叠序列设计模型：给定蛋白三维骨架，快速设计高折叠率氨基酸序列。",
    principles: "基于残基间几何距离构建 k-NN 蛋白图，自回归预测每个位点的氨基酸概率分布，显著提升表达与稳定性。",
    io: "输入：骨架 PDB（如 RFdiffusion 产物）→ 输出：多条候选 FASTA 序列 + 得分",
    useCases: "RFdiffusion 下游序列填装、蛋白热稳定性改造、固定活性位点重设计。",
    license: "MIT",
    repoUrl: "https://github.com/dauparas/ProteinMPNN",
    paperUrl: "https://www.science.org/doi/10.1126/science.add2187",
    estSize: "仓库含权重仅 ~50MB",
    installSteps: [
      "git clone https://github.com/dauparas/ProteinMPNN.git",
      "uv venv .venv-mpnn && source .venv-mpnn/bin/activate && uv pip install torch numpy",
    ],
    verifyCmd: "python ProteinMPNN/protein_mpnn_run.py --help",
  },
  {
    id: "scgpt",
    name: "scGPT",
    org: "Univ. of Toronto (Bo Wang Lab)",
    year: "2024",
    venue: "Nature Methods",
    category: "singlecell",
    architecture: "生成式预训练 Transformer（约 3,300 万细胞语料）",
    vram: "单卡 16–24GB（RTX 3090 友好）",
    vramTier: "local24",
    tagline: "面向单细胞多组学的生成式基础模型，支持细胞注释、批次整合与扰动预测。",
    principles: "将基因表达量分箱编码为连续/离散 token，通过基因-表达联合自注意力学习细胞状态与基因共调控网络。",
    io: "输入：AnnData (`.h5ad`) 表达矩阵 → 输出：细胞嵌入、类型注释、整合矩阵或扰动表达预测",
    useCases: "跨数据集批次校正、零样本/微调细胞类型注释、基因敲除响应模拟。",
    license: "MIT",
    repoUrl: "https://github.com/bowang-lab/scGPT",
    paperUrl: "https://www.nature.com/articles/s41592-024-02201-0",
    estSize: "预训练权重约 200MB–1GB",
    installSteps: [
      "conda create -n scgpt python=3.10 -y && conda activate scgpt",
      "pip install scgpt scanpy anndata",
    ],
    verifyCmd: "python -c \"import scgpt; print('scgpt ok')\"",
  },
  {
    id: "geneformer",
    name: "Geneformer",
    org: "Broad / Theodoris Lab",
    year: "2023",
    venue: "Nature",
    category: "singlecell",
    architecture: "基于排序编码的 Transformer（~3,000 万单细胞）",
    vram: "单卡 12–24GB（RTX 3090 友好）",
    vramTier: "local24",
    tagline: "通过基因表达排名编码学习调控网络上下文，擅长网络关键驱动因子预测。",
    principles: "将每个细胞的转录组按相对表达高低排成基因序列做掩码预测，抗技术噪声与批次效应能力强。",
    io: "输入：排序后的基因 token（`.h5ad`/`.loom`）→ 输出：细胞/基因嵌入与虚拟扰动位移",
    useCases: "疾病驱动基因筛选、计算机虚拟敲除（in silico perturbation）、药物重定位候选评估。",
    license: "Apache-2.0",
    repoUrl: "https://huggingface.co/ctheodoris/Geneformer",
    paperUrl: "https://www.nature.com/articles/s41586-023-06139-9",
    estSize: "权重约 400MB–1.2GB",
    installSteps: [
      "conda create -n geneformer python=3.10 -y && conda activate geneformer",
      "pip install transformers datasets anndata scanpy",
    ],
    verifyCmd: "python -c \"import transformers, anndata; print('geneformer env ok')\"",
  },
  {
    id: "scfoundation",
    name: "scFoundation",
    org: "BioMap / 清华团队",
    year: "2024",
    venue: "Nature Methods",
    category: "singlecell",
    architecture: "xTrimoGene 非对称编码器-解码器（1 亿参数）",
    vram: "推理单卡 24GB 可跑；全参微调需 ≥ 40GB",
    vramTier: "cluster",
    tagline: "亿级参数单细胞大模型，覆盖 19,264 个基因且保留测序深度信息。",
    principles: "使用 Read-depth-aware 预训练策略处理低深度稀疏表达矩阵，提升基因级与细胞级表征泛化能力。",
    io: "输入：基因表达矩阵（19,264 基因对齐）→ 输出：高分辨细胞嵌入与表达补全矩阵",
    useCases: "单细胞表达增强/插补、药物敏感性预测、稀有细胞亚群表征与扰动建模。",
    license: "开源代码（权重见官方许可）",
    repoUrl: "https://github.com/biomap-research/scFoundation",
    paperUrl: "https://www.nature.com/articles/s41592-024-02305-7",
    estSize: "权重约 1–2GB",
    installSteps: [
      "git clone https://github.com/biomap-research/scFoundation.git",
      "conda create -n scfoundation python=3.10 -y && conda activate scfoundation && pip install torch scanpy anndata",
    ],
    verifyCmd: "python -c \"import torch, scanpy; print('scfoundation env ok')\"",
  },
  {
    id: "diffdock",
    name: "DiffDock-L",
    org: "MIT CSAIL",
    year: "2024",
    venue: "ICLR",
    category: "drug",
    architecture: "SE(3) 分子对接扩散模型（平移/旋转/扭转角）",
    vram: "单卡 12–24GB（RTX 3090 友好）",
    vramTier: "local24",
    tagline: "基于扩散生成的盲分子对接模型，同时输出配体姿态与置信度打分。",
    principles: "在配体的刚体平移、旋转与可旋转键扭转空间上执行扩散采样，并配套独立置信度模型排序。",
    io: "输入：蛋白 PDB/序列 + 配体 SMILES/SDF → 输出：Top-N 结合构象 SDF + 置信度分数",
    useCases: "未知口袋盲对接、与 AutoDock Vina 互补复核、结合姿态批量初筛。",
    license: "MIT",
    repoUrl: "https://github.com/gcorso/DiffDock",
    estSize: "权重约 1–2GB",
    installSteps: [
      "git clone https://github.com/gcorso/DiffDock.git",
      "conda env create -f DiffDock/environment.yml",
    ],
    verifyCmd: "python -c \"import torch; print('diffdock env check:', torch.cuda.is_available())\"",
  },
];

export default function FrontierModelsView({
  session,
  onSendToChat,
  notify,
}: {
  session: Session | null;
  onSendToChat: (prompt: string) => void;
  notify: (text: string, type?: ToastItem["type"]) => void;
}) {
  const [cat, setCat] = useState<CategoryId>("all");
  const [tier, setTier] = useState<VramTier>("all");
  const [query, setQuery] = useState("");

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return MODELS.filter((m) => {
      if (cat !== "all" && m.category !== cat) return false;
      if (tier !== "all" && m.vramTier !== tier) return false;
      if (!q) return true;
      return (
        m.name.toLowerCase().includes(q) ||
        m.org.toLowerCase().includes(q) ||
        m.tagline.toLowerCase().includes(q) ||
        m.architecture.toLowerCase().includes(q) ||
        m.useCases.toLowerCase().includes(q)
      );
    });
  }, [cat, tier, query]);

  const localCount = MODELS.filter((m) => m.vramTier === "local24").length;

  function sendInstallToChat(m: FrontierModel) {
    const cmds = [...m.installSteps, m.verifyCmd].join("\n");
    const msg =
      `我想在独立环境中安装并配置前沿生命科学模型 **${m.name}**（${m.org}，${m.architecture}）。\n` +
      `- 显存与算力需求：${m.vram}\n` +
      `- 预计权重/环境体积：${m.estSize}\n` +
      `- 官方仓库：${m.repoUrl}\n\n` +
      `请严格按安全红线与逐题确认流程带我操作，先不要直接下载或刷盘：\n` +
      `1) 先问我安装在哪个位置（本机 / 已配置 SSH 主机）以及允许写入的目标目录；\n` +
      `2) 确认只在新建的独立 conda/uv 环境中安装，并包裹 \`hdd_run\` 单任务串行执行；\n` +
      `3) 先核对磁盘与显存余量，获我同意后再运行安装与最小冒烟验证。\n\n` +
      `参考安装命令（执行前请按我的目标路径调整）：\n\`\`\`bash\n${cmds}\n\`\`\``;
    onSendToChat(msg);
    notify(`已将「${m.name}」安装配置任务同步到对话`, "ok");
  }

  async function copyCommands(m: FrontierModel) {
    const text = [...m.installSteps, m.verifyCmd].join("\n");
    try {
      await navigator.clipboard.writeText(text);
      notify(`已复制「${m.name}」安装命令`, "ok");
    } catch {
      notify("复制失败，请展开命令手动复制", "warn");
    }
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h2>前沿大模型与深度学习</h2>
          <p className="muted small">
            覆盖生成式基因组、蛋白结构与设计、单细胞基础模型与分子生成；支持一键同步到对话，在独立 conda/uv 环境中安全配置。
          </p>
        </div>
        <div className="row wrap">
          <span className="chip">{MODELS.length} 个前沿模型</span>
          <span className="chip ok">{localCount} 个单卡 24GB 友好</span>
          {!session && <span className="chip">先选会话可直接同步安装</span>}
        </div>
      </div>

      <div className="card" style={{ marginBottom: 14 }}>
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
          <div className="row wrap" style={{ gap: 8, alignItems: "center" }}>
            <select
              aria-label="算力门槛筛选"
              value={tier}
              onChange={(e) => setTier(e.target.value as VramTier)}
            >
              <option value="all">全部显存层级</option>
              <option value="local24">单卡 ≤24GB（如 RTX 3090）</option>
              <option value="cluster">大显存 / 多卡集群（A100/H100）</option>
            </select>
            <input
              aria-label="搜索前沿模型"
              placeholder="搜索 Evo 2 / AlphaFold / scGPT / 扩散…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              style={{ minWidth: 230 }}
            />
          </div>
        </div>
      </div>

      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fill, minmax(400px, 1fr))",
          gap: 14,
        }}
      >
        {filtered.map((m) => (
          <article key={m.id} className="card" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div className="row wrap" style={{ justifyContent: "space-between", alignItems: "flex-start", gap: 8 }}>
              <div>
                <h3 style={{ margin: 0 }}>{m.name}</h3>
                <div className="muted small">
                  {m.org} · {m.venue} {m.year}
                </div>
              </div>
              <div className="row wrap" style={{ gap: 6 }}>
                <span className={"chip " + (m.vramTier === "local24" ? "ok" : "")}>
                  {m.vramTier === "local24" ? "单卡 24GB 友好" : "建议多卡/大显存"}
                </span>
                <span className="chip">{CATEGORIES.find((c) => c.id === m.category)?.label}</span>
              </div>
            </div>

            <p style={{ margin: 0, fontWeight: 500 }}>{m.tagline}</p>

            <div className="task-kv-grid">
              <div className="task-kv">
                <span className="k">架构 / 原理</span>
                <span className="v">{m.architecture}</span>
              </div>
              <div className="task-kv">
                <span className="k">显存门槛</span>
                <span className="v">{m.vram}</span>
              </div>
              <div className="task-kv">
                <span className="k">输入 → 输出</span>
                <span className="v">{m.io}</span>
              </div>
              <div className="task-kv">
                <span className="k">典型课题</span>
                <span className="v">{m.useCases}</span>
              </div>
              <div className="task-kv">
                <span className="k">体积与许可</span>
                <span className="v">
                  {m.estSize} · {m.license}
                </span>
              </div>
            </div>

            <details className="task-log-details">
              <summary>模型原理与安装命令预览</summary>
              <p className="muted small" style={{ margin: "8px 0 6px" }}>{m.principles}</p>
              <pre className="log-box" style={{ margin: 0 }}>
                {[...m.installSteps, m.verifyCmd].join("\n")}
              </pre>
            </details>

            <div className="row wrap" style={{ gap: 8, marginTop: "auto", paddingTop: 4 }}>
              <button
                type="button"
                className="btn sm primary"
                onClick={() => sendInstallToChat(m)}
              >
                ⚙ 一键安装配置（同步对话）
              </button>
              <button
                type="button"
                className="btn sm"
                onClick={() => void copyCommands(m)}
              >
                复制命令
              </button>
              <a
                className="btn sm"
                href={m.repoUrl}
                target="_blank"
                rel="noreferrer"
                style={{ textDecoration: "none" }}
              >
                仓库 ↗
              </a>
              {m.paperUrl && (
                <a
                  className="btn sm"
                  href={m.paperUrl}
                  target="_blank"
                  rel="noreferrer"
                  style={{ textDecoration: "none" }}
                >
                  论文 ↗
                </a>
              )}
            </div>
          </article>
        ))}
      </div>

      {filtered.length === 0 && (
        <div className="card empty">未匹配到符合条件的前沿模型，试试清除筛选条件。</div>
      )}
    </div>
  );
}
