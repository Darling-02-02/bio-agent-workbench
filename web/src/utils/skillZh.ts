/**
 * 技能库中文说明生成器。
 *
 * 目标：技能库中约 2400+ 条技能大多只有英文名称/简介，这里为每条技能提供一句
 * 简洁、可立即理解的中文说明：
 *   1. 常见科研/生信/数据/工具类技能使用人工整理的精确中文说明；
 *   2. 本身已有中文简介的技能沿用其精简后的中文简介；
 *   3. 其余任意英文技能用确定性的关键词规则生成中文概述，永不返回空文本或纯英文。
 */

export type SkillZhInput = {
  name: string;
  description?: string | null;
  category?: string | null;
  tags?: string[] | null;
};

/** 常见技能的精确中文说明（键为归一化后的技能名）。 */
export const SKILL_ZH_CURATED: Record<string, string> = {
  scanpy: "基于 Scanpy 的单细胞 RNA-seq 分析：质控、标准化、降维聚类、差异表达与可视化。",
  "scanpy-scrna-seq": "基于 Scanpy 的单细胞 RNA-seq 全流程：质控、高变基因筛选、PCA/UMAP 降维、Leiden 聚类与细胞注释。",
  "scrna-orchestrator": "单细胞 RNA-seq 分析总控流程，串联质控、降维聚类、细胞注释与结果整理。",
  anndata: "AnnData 单细胞注释矩阵数据结构，用于读写 .h5ad/.zarr 并衔接 scverse 生态分析。",
  "anndata-data-structure": "单细胞注释矩阵（AnnData）的数据组织与读写：X、obs/var、layers、嵌入、邻接图及 .h5ad/.zarr I/O。",
  seurat: "基于 R 包 Seurat 的单细胞 RNA-seq 标准分析：质控、标准化、降维聚类、标记基因与细胞注释。",
  "single-cell-rna-seq-core-analysis-seurat": "基于 Seurat 的单细胞 RNA-seq 端到端分析，从原始数据到聚类、可视化与细胞类型注释。",
  "pydeseq2": "Python 版 DESeq2 差异表达分析，基于 bulk RNA-seq 计数矩阵鉴定差异基因并绘制火山图/MA 图。",
  deseq2: "基于 DESeq2 的 RNA-seq 差异表达分析：构建 DESeqDataSet、标准化、Wald 检验与结果提取。",
  "bio-de-deseq2-basics": "在 R/Bioconductor 中使用 DESeq2 完成 RNA-seq 计数数据差异表达分析的基础流程。",
  biopython: "Biopython 分子生物学工具集：序列操作、FASTA/GenBank/PDB 解析、Entrez 检索、BLAST 与进化分析。",
  "biopython-molecular-biology": "基于 Biopython 的分子生物学分析：序列操作、文件读写、NCBI 检索、BLAST、多序列比对与 Bio.PDB。",
  rdkit: "RDKit 化学信息学工具包：SMILES/SDF 解析、分子描述符、指纹、子结构检索、相似性与反应处理。",
  datamol: "基于 RDKit 的轻量化学信息学工具，简化分子读取、标准化、描述符计算与可视化。",
  alphafold: "AlphaFold 蛋白质结构预测与结果分析，获取高置信度结构模型与 pLDDT 等评估指标。",
  alphafold2: "使用 AlphaFold2 / ColabFold 预测单体与多聚体蛋白质三维结构。",
  "alphafold-database": "检索与下载 AlphaFold 蛋白质结构数据库中的预测结构及置信度信息。",
  "alphafold-database-fetch-and-analyze": "按 UniProt 编号获取 AlphaFold 预测结构，并分析 pLDDT 置信度与结构域边界。",
  pymol: "使用 PyMOL 对蛋白质和分子结构进行可视化、结构对齐、距离测量与高质量出图。",
  matplotlib: "Python 底层绘图库 Matplotlib，用于精细控制图表元素并导出出版级图片。",
  "matplotlib-scientific-plotting": "使用 Matplotlib 绘制出版级科研图表，支持多面板布局、字体嵌入与矢量导出。",
  ggplot2: "基于 R 语言 ggplot2 图形语法绘制出版级统计图表，支持分面、配色与矢量输出。",
  seaborn: "基于 Matplotlib 的 Python 统计绘图库，快速绘制分布图、相关性图与分组比较图。",
  "pathway-analysis": "通路分析：基于基因列表进行通路富集、功能注释与生物学意义解读。",
  "pathway-enrichment": "基因集通路富集分析（如 GO / KEGG / Reactome），输出显著通路及可视化结果。",
  "pathway-enrichment-visualization": "将通路富集结果可视化，绘制富集气泡图、条形图或通路网络图。",
  "bio-pathway-go-enrichment": "基因本体（GO）富集分析，覆盖生物学过程、分子功能与细胞组分三个维度。",
  pubmed: "检索 PubMed 生物医学文献数据库，支持关键词、布尔逻辑与文献信息获取。",
  "pubmed-search": "在 PubMed 中检索科研论文与最新研究，按主题、作者或年份查找文献。",
  "pubmed-database": "通过 PubMed REST API 与 E-utilities 批量检索文献、管理引用与导出结果。",
  zarr: "Zarr 分块多维数组存储，用于大规模科学数据的高效读写与云存储访问。",
  "zarr-python": "使用 Zarr-Python 存储和查询分块多维科学数组，支持编码器、分片与 NumPy/Dask/Xarray 集成。",
  xlsx: "电子表格（.xlsx/.xlsm/.csv/.tsv）读写、编辑、清洗与格式处理。",
  excel: "Excel 电子表格数据处理：读取、写入、公式与多工作表整理。",
  pdf: "PDF 文档处理：文本/表格提取、合并拆分、旋转、加密与生成。",
  uv: "检查并安装 uv Python 包管理器，确保其位于 PATH 中供其他技能调用。",
  "verification-before-completion": "完成前验证：在宣称任务完成或通过前运行校验命令并核对输出证据。",
  "autodock-vina-docking": "使用 AutoDock Vina 进行小分子-受体分子对接，评估结合构象与亲和力。",
  "smina-molecular-docking": "使用 Smina 进行分子对接与打分，支持虚拟筛选和结合模式分析。",
  diffdock: "基于扩散模型的分子对接方法 DiffDock，预测小分子配体在蛋白上的结合姿态。",
  "virtual-screening": "虚拟筛选流程：化合物库准备、分子对接、打分排序与候选命中化合物挑选。",
  fastqc: "FastQC 测序数据质量评估，检查碱基质量、GC 分布、接头污染与重复序列。",
  multiqc: "MultiQC 汇总多样本质控报告，生成统一的交互式质控汇总页面。",
  "bwa-mem2-dna-aligner": "使用 BWA-MEM2 将 DNA 测序 reads 比对到参考基因组，生成 SAM/BAM 文件。",
  samtools: "SAMtools 处理 SAM/BAM/CRAM 比对文件：排序、索引、统计、过滤与格式转换。",
  bcftools: "BCFtools 处理 VCF/BCF 变异文件：过滤、合并、注释与基因型统计。",
  "bcftools-variant-manipulation": "使用 BCFtools 对 VCF/BCF 变异文件进行筛选、合并、拆分与注释操作。",
  "gatk-variant-calling": "使用 GATK 最佳实践进行胚系/体细胞变异检测与过滤。",
  "blast-search": "使用 BLAST 进行核酸或蛋白序列相似性检索与同源序列比对。",
  "ncbi-blast-skill": "通过 NCBI BLAST 在线或本地检索序列同源性并整理比对结果。",
  "nextflow": "Nextflow 工作流引擎：编写、运行与管理可复现的生物信息学分析流程。",
  "nextflow-workflow-engine": "Nextflow 流程引擎的使用与开发，支持容器化、并行执行与可复现分析。",
  "snakemake-workflow-engine": "Snakemake 工作流引擎：用规则描述分析流程并实现并行调度与复现。",
  "docker-env-manager": "使用 Docker 管理可复现的分析环境与容器镜像。",
  "conda-env-manager": "使用 Conda 创建、管理与导出生物信息学软件环境。",
  "arxiv-search": "在 arXiv 检索学术预印本论文，获取标题、摘要与下载信息。",
  "arxiv-database": "检索与获取 arXiv 预印本论文元数据及全文信息。",
  "openalex-database": "通过 OpenAlex 开放学术数据库检索论文、引用关系、机构与资助信息。",
  "crossref-lookup": "通过 Crossref 查询论文 DOI、期刊元数据、作者与引用信息。",
  "citation-management": "文献引用管理：整理参考文献、格式化引文并导出 BibTeX/RIS。",
  "literature-review": "文献综述：检索、筛选、归类并综合已有研究，形成结构化综述。",
  "deep-research": "多智能体深度研究流程：拆解问题、检索文献、核验来源并生成研究报告。",
  "pyzotero": "使用 PyZotero 访问 Zotero 文献库，批量读取、整理与导出参考文献。",
  "uniprot-protein-database": "在 UniProt 中检索蛋白质序列、功能注释与结构交叉引用信息。",
  "zinc-database": "检索 ZINC 化合物数据库，获取可购买类药小分子结构与性质。",
  "hmdb-database": "检索人类代谢组数据库（HMDB）中的代谢物、浓度与疾病关联信息。",
  "cellxgene-census": "访问 CZ CELLxGENE Census 单细胞图谱数据，按细胞类型与组织查询表达矩阵。",
  "single-cell-rna-qc": "单细胞 RNA-seq 数据质量控制：过滤低质量细胞、空液滴与高线粒体比例细胞。",
  "celltypist-cell-annotation": "使用 CellTypist 对单细胞转录组数据进行自动细胞类型注释。",
  "harmony-batch-correction": "使用 Harmony 校正单细胞数据批次效应，保留生物学差异并整合多样本。",
  "scvi-tools-single-cell": "基于 scvi-tools 的单细胞概率建模，支持降维、批次整合与差异表达分析。",
  cellchat: "使用 CellChat 推断细胞间通讯网络、配体-受体互作与信号通路活性。",
  "cellchat-cell-communication": "基于 CellChat 进行细胞通讯分析，识别配体-受体互作与关键信号通路。",
  "mofaplus-multi-omics": "使用 MOFA+ 对多组学数据进行无监督因子分解与样本分组整合分析。",
  "pydicom-medical-imaging": "使用 pydicom 读取、修改与匿名化 DICOM 医学影像文件。",
  "nnunet-segmentation": "使用 nnU-Net 对医学影像进行自动分割，支持训练与推理流程。",
  pyopenms: "基于 PyOpenMS 的蛋白质组学质谱数据处理与特征提取。",
  matchms: "代谢组学质谱数据清洗、谱图比对与相似性打分。",
  markitdown: "将多种文档格式（PDF、Office、HTML 等）转换为 Markdown 文本以便分析。",
  pptx: "创建与编辑 PowerPoint（.pptx）演示文稿，支持版式、图表与批量生成。",
  "academic-slides": "生成学术报告幻灯片，将论文内容组织为结构化演示文稿。",
  "research-grants": "科研基金与项目申请书撰写，梳理研究目标、方法与预算。",
  "uspto-database": "检索美国专利商标局（USPTO）专利数据，查询专利文献与法律状态。",
  "patents-search": "专利检索：按关键词、申请人或分类号查找相关专利文献。",
  "peer-review": "同行评审流程与审稿意见撰写，评估稿件的创新性、严谨性与表达质量。",
  etetoolkit: "使用 ETE Toolkit 解析、操作与可视化系统发育树（Newick/Nexus）。",
  "scikit-bio": "Scikit-bio 生物信息学工具库：序列处理、比对、进化树与多样性分析。",
  gget: "使用 gget 快速查询公共生物数据库（基因、蛋白、结构、表达与文献）。",
  "clawhub-installer": "安装与管理技能/工具包，补齐运行所需依赖与配置。",
  "67-cpic": "CPIC 临床药物基因组学实施联盟指南：按基因型查询个体化用药与剂量建议。",
  "autonomous-oncology-agent": "自主肿瘤学研究助手，整合肿瘤基因组、临床与治疗证据支持精准肿瘤学分析。",
  "aav-vector-design-agent": "腺相关病毒（AAV）基因治疗载体设计：衣壳工程、启动子选择与组织嗜性优化。",
  "armored-cart-design-agent": "装甲型 CAR-T 细胞设计：通过细胞因子/趋化因子表达增强实体瘤疗效。",
};

/** 领域关键词 → 中文主题（按优先级排序，越具体越靠前）。 */
const TOPIC_RULES: Array<[RegExp, string]> = [
  [/\bscanpy\b|\bseurat\b|scrna|sc-rna|single[-_ ]?cell|单细胞/i, "单细胞转录组分析"],
  [/spatial[-_ ]?transcript|visium|xenium|空间转录组/i, "空间转录组分析"],
  [/microbiome|metagenom|amplicon|qiime|16s\b|宏基因组|微生物/i, "微生物组与宏基因组分析"],
  [/methylation|chip[-_ ]?seq|atac[-_ ]?seq|epigenom|表观遗传/i, "表观遗传与染色质分析"],
  [/proteom|mass[-_ ]?spec|pyopenms|蛋白质组/i, "蛋白质组学分析"],
  [/metabolom|metabolite|lipidom|代谢组/i, "代谢组学分析"],
  [/rna[-_ ]?seq|transcriptom|deseq|edger|转录组/i, "转录组与差异表达分析"],
  [/differential[-_ ]?(expression|abundance)|差异表达|差异丰度/i, "差异表达与差异丰度分析"],
  [/pathway|\benrichment\b|\bgsea\b|gene ontology|\bgo enrichment\b|reactome|kegg|富集|通路/i, "通路富集与功能注释"],
  [/gene[-_ ]?regulatory|\bgrn\b|regulon|scenic|调控网络/i, "基因调控网络分析"],
  [/crispr|perturb|基因编辑|碱基编辑/i, "CRISPR 筛选与基因编辑分析"],
  [/\bvariant[-_ ]?(calling|annotation|interpret|prioritiz|classif|effect|report)|genetic[-_ ]?variant|genomic[-_ ]?variant|rare[-_ ]?variant|somatic[-_ ]?variant|\bvcf\b|\bsnp\b|\bmutation\b|mutational|变异检测|变异注释/i, "基因组变异检测与注释"],
  [/genome[-_ ]?assembly|scaffold|组装/i, "基因组组装与评估"],
  [/genome[-_ ]?annotation|prokka|bakta|基因注释/i, "基因组注释"],
  [/alignment|aligner|\bbwa\b|minimap|samtools|\bbam\b|比对/i, "序列比对与 BAM 处理"],
  [/\bblast\b|sequence[-_ ]?similarity|序列相似性/i, "序列相似性与 BLAST 检索"],
  [/\bprimer|\bpcr\b|引物/i, "引物设计与 PCR 分析"],
  [/\bphylo|phylogen|newick|进化树|系统发育/i, "系统发育与进化树分析"],
  [/protein[-_ ]?structure|alphafold|\bpdb\b|结构预测|蛋白结构/i, "蛋白质结构预测与结构分析"],
  [/\bpymol\b|3dmol|molecular[-_ ]?visualization|分子可视化/i, "生物大分子三维可视化"],
  [/\bdock|virtual[-_ ]?screening|smina|vina|分子对接|虚拟筛选/i, "分子对接与虚拟筛选"],
  [/cheminform|\bsmiles\b|rdkit|molecule|molecular[-_ ]?descriptor|drug[-_ ]?discovery|化学信息|药物/i, "化学信息学与药物发现"],
  [/\bclinical\b|\bpatient\b|\btrial\b|\behr\b|\bicd\b|\bdiagnos|临床/i, "临床医学与真实世界数据分析"],
  [/survival|kaplan|\bcox\b|生存分析/i, "生存分析与预后建模"],
  [/biostatist|statistic|统计/i, "生物统计与数据分析"],
  [/machine[-_ ]?learning|deep[-_ ]?learning|\bml\b|neural|transformer|机器学习/i, "机器学习与预测建模"],
  [/imaging|\bmri\b|\bct\b|pathology|radiology|医学影像|病理/i, "医学影像与病理图像分析"],
  [/immun|cancer|tumor|tumour|oncology|肿瘤|免疫/i, "肿瘤与免疫信息学分析"],
  [/neoantigen|\btcr\b|\bbcr\b|\bhla\b|免疫信息/i, "免疫信息学与抗原预测"],
  [/clinical[-_ ]?trial|trial[-_ ]?design|临床试验/i, "临床试验设计与分析"],
  [/pubmed|literature|paper|arxiv|citation|zotero|文献/i, "学术文献检索与引用管理"],
  [/writing|manuscript|polish|abstract|论文写作|润色/i, "学术论文写作与润色"],
  [/code[-_ ]?review|pull[-_ ]?request|代码审查/i, "代码审查与协作"],
  [/peer[-_ ]?review|manuscript[-_ ]?review|审稿/i, "稿件评审与质量审查"],
  [/visualiz|plot|figure|chart|matplotlib|ggplot|seaborn|可视化|绘图|图表/i, "科研数据可视化与配图"],
  [/\breport\b|dashboard|报告/i, "分析报告与交互式展示生成"],
  [/\bslide|\bpptx\b|poster|presentation|幻灯片|海报/i, "学术演示与海报制作"],
  [/\bexcel\b|\bxlsx\b|\bcsv\b|spreadsheet|\btsv\b|表格/i, "电子表格与表格数据处理"],
  [/\bpdf\b|pymupdf|reportlab/i, "PDF 文档解析与生成"],
  [/\bzarr\b|parquet|data[-_ ]?format|hdf5|数据格式|数据存储/i, "科学数据格式与存储管理"],
  [/\bworkflow\b|\bpipeline\b|nextflow|snakemake|orchestrat|自动化|流程/i, "生信流程编排与自动化"],
  [/\bconda\b|\buv\b|\bdocker\b|environment|依赖|环境配置/i, "计算环境与依赖管理"],
  [/\bgit\b|github|version[-_ ]?control|版本控制/i, "代码版本控制与协作"],
  [/\bqc\b|quality[-_ ]?control|quality[-_ ]?check|multiqc|fastqc|质控/i, "质量控制与数据核查"],
  [/\bverification\b|\bvalidat|\btesting\b|\baudit\b|校验|验证|审计/i, "结果验证与质量审计"],
  [/\bdatabase\b|\bapi\b|fetch|retriev|数据库|数据获取/i, "生物医学数据库查询与数据获取"],
  [/transcription|translation|sequence|fasta|序列/i, "核酸与蛋白序列分析"],
  [/\bdrug\b|target|pharmac|tox|药理|靶点/i, "药物靶点与药理学分析"],
  [/genomic|genetic|\bgene\b|\bdna\b|染色体/i, "基因组与遗传学分析"],
  [/multi[-_ ]?omic|multiomic|多组学/i, "多组学整合分析"],
  [/network|\bgraph\b|interaction|互作/i, "生物网络与互作分析"],
  [/simulation|modeling|simulat|模拟|建模/i, "生物系统建模与模拟"],
  [/\bdesign\b|protocol|optimi|设计|优化/i, "实验方案设计与优化"],
  [/instrument|equipment|\blab\b|实验/i, "实验室设备与实验流程支持"],
  [/compliance|regulatory|safety|合规|安全/i, "合规审查与风险控制"],
  [/bioinformatic|生信|生物信息/i, "生物信息学数据分析"],
];

/** 动作关键词 → 中文动作短语（按优先级排序）。 */
const ACTION_RULES: Array<[RegExp, string]> = [
  [/\bpreprocess|\bnormaliz|\bqc\b|quality[-_ ]?(control|check)|质控|预处理/i, "质控与预处理"],
  [/\bclustering\b|\bcluster|\b聚类/i, "聚类分析"],
  [/\bannotation\b|\bclassif|\bannotat|注释|分类/i, "注释与分类"],
  [/\bintegration\b|batch[-_ ]?correction|\bharmony\b|整合|批次校正/i, "数据整合与批次校正"],
  [/\bdifferential\b|\bdeseq|差异/i, "差异分析"],
  [/\bdimensionality\b|\bpca\b|\bumap\b|\btsne\b|降维/i, "降维分析"],
  [/\btrajector|\bpseudotime\b|\blineage\b|轨迹/i, "轨迹与谱系推断"],
  [/cell[-_ ]?communication|\bcellchat\b|通讯/i, "细胞通讯分析"],
  [/\bsurvival\b|生存/i, "生存分析"],
  [/\bvisualiz|\bplot\b|\bplots\b|\bplotting\b|\bfigure\b|\brender|可视化|绘图|出图/i, "可视化绘图"],
  [/\balignment\b|\balign\b|\baligner\b|比对/i, "序列比对"],
  [/variant[-_ ]?calling|\bgatk\b|\bmutect\b|变异检测/i, "变异检测"],
  [/\benrichment\b|\bgsea\b|富集/i, "富集分析"],
  [/\bdocking\b|\bvirtual[-_ ]?screening\b|对接/i, "分子对接"],
  [/\bdeconvolution\b|去卷积/i, "细胞类型去卷积"],
  [/\bpredict|\bforecast|预测/i, "预测建模"],
  [/\bsimulat|\bdynamics?\b|模拟/i, "模拟分析"],
  [/\bsearch\b|\bretriev|\bfetch\b|\blookup\b|\bquery\b|\bqueries\b|检索|查询/i, "数据检索"],
  [/\bwriting\b|\bdraft\b|\bpolish|撰写|润色/i, "内容撰写与润色"],
  [/\breview\b|\baudit\b|\bvalidat|\bverif|审查|验证/i, "审查与验证"],
  [/\breport|\bsummar|报告|汇总/i, "报告生成"],
  [/\bworkflow\b|\bpipeline\b|\borchestrat|\bautomat|流程|自动化|编排/i, "流程编排与自动化"],
  [/\bconvert|\bformat\b|\bformats\b|\bparse\b|\bparsing\b|\bextract|\bread\b|\bwrite\b|\bio\b|格式|解析|转换/i, "格式解析与转换"],
  [/\binstall|\bsetup\b|\bconfigure|安装|配置/i, "安装与环境配置"],
  [/\btutorial\b|\bguide\b|\blearning\b|\bcourse\b|教程|指引/i, "教程与操作指引"],
  [/\bindex|\baggregat|\bmerge|\bconcatenat|合并|整理/i, "数据整理与合并"],
  [/\banalysis\b|\banalyze\b|分析/i, "数据分析"],
];

const CATEGORY_FALLBACK: Record<string, string> = {
  基因组与变异: "基因组与变异分析",
  实验流程与自动化: "实验流程与自动化",
  临床与医学: "临床医学与医学研究",
  通用科研工具: "通用科研任务",
  数据与数据库: "科研数据与数据库处理",
  表观遗传与多组学: "表观遗传与多组学分析",
  单细胞与空间: "单细胞与空间组学分析",
  药物发现与化学信息: "药物发现与化学信息分析",
  序列与进化: "序列与进化分析",
  可视化与报告: "科研可视化与报告生成",
  转录组与表达: "转录组与表达分析",
  蛋白质与结构: "蛋白质与结构分析",
  文献检索与学术写作: "文献检索与学术写作",
  统计与机器学习: "统计与机器学习",
  科研人物与思想: "科研人物与学术思想资料整理",
  微生物与宏基因组: "微生物与宏基因组分析",
  文件与数据: "文件与数据处理",
};

function normalizeKey(name: string): string {
  return (name || "")
    .trim()
    .toLowerCase()
    .replace(/[\s_]+/g, "-")
    .replace(/[^a-z0-9\u4e00-\u9fff-]+/g, "-")
    .replace(/-+/g, "-")
    .replace(/^-|-$/g, "");
}

function countChinese(text: string): number {
  let n = 0;
  for (const ch of text) {
    if (ch >= "\u4e00" && ch <= "\u9fff") n += 1;
  }
  return n;
}

function clipSentence(text: string, maxLen = 96): string {
  const clean = text
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/[#*`>_~]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  if (!clean) return "";
  if (clean.length <= maxLen) return clean;
  const slice = clean.slice(0, maxLen);
  const cut = Math.max(
    slice.lastIndexOf("。"),
    slice.lastIndexOf("；"),
    slice.lastIndexOf("！"),
    slice.lastIndexOf("？"),
    slice.lastIndexOf(";"),
  );
  if (cut >= 20) return slice.slice(0, cut + 1);
  return slice.replace(/[,，、\s]+$/, "") + "…";
}

function lookupCurated(name: string): string | undefined {
  const key = normalizeKey(name);
  if (!key) return undefined;
  const candidates = [key];
  if (key.startsWith("bio-")) candidates.push(key.slice(4));
  if (key.endsWith("-skill")) candidates.push(key.slice(0, -6));
  if (key.startsWith("tooluniverse-")) candidates.push(key.slice("tooluniverse-".length));
  for (const c of candidates) {
    const hit = SKILL_ZH_CURATED[c];
    if (hit) return hit;
  }
  return undefined;
}

function pickPhrases(rules: Array<[RegExp, string]>, text: string, max: number): string[] {
  const out: string[] = [];
  for (const [re, label] of rules) {
    if (out.length >= max) break;
    if (re.test(text) && !out.includes(label)) out.push(label);
  }
  return out;
}

function buildKeywordSummary(name: string, description: string, category: string, tags: string[]): string {
  const text = `${name} ${description} ${tags.join(" ")} ${category}`;
  const topics = pickPhrases(TOPIC_RULES, text, 2);
  const actions = pickPhrases(ACTION_RULES, text, 3)
    .filter((a) => !topics.some((t) => t.includes(a) || a.includes(t)))
    .slice(0, 2);

  if (topics.length && actions.length) {
    return `用于${topics.join("、")}中的${actions.join("、")}，辅助科研分析与流程自动化。`;
  }
  if (topics.length) {
    return `用于${topics.join("、")}相关的科研分析与自动化任务。`;
  }
  if (actions.length) {
    return `用于${actions.join("、")}相关的科研分析与自动化任务。`;
  }
  const cat = CATEGORY_FALLBACK[category] || (countChinese(category) >= 2 ? category : "通用科研");
  return `用于${cat}相关的科研分析与自动化任务。`;
}

/**
 * 为任意技能生成一句简洁中文说明（确定性、非空、必含中文）。
 */
export function getSkillZh(skill: SkillZhInput | string, description?: string | null, category?: string | null, tags?: string[] | null): string {
  const input: SkillZhInput =
    typeof skill === "string"
      ? { name: skill, description, category, tags }
      : skill;
  const name = (input.name || "").trim();
  const desc = (input.description || "").trim();
  const cat = (input.category || "").trim();
  const tagList = input.tags || [];

  const curated = lookupCurated(name);
  if (curated) return curated;

  // 已有较完整中文简介的技能：直接沿用精简后的中文说明，避免重复改写。
  if (countChinese(desc) >= 6) {
    const zh = clipSentence(desc);
    if (zh && countChinese(zh) >= 4) return zh;
  }

  return buildKeywordSummary(name, desc, cat, tagList);
}

/** 判断某条技能的中文说明来源，便于调试与后续扩展。 */
export function getSkillZhSource(skill: SkillZhInput): "curated" | "existing-zh" | "keyword" {
  if (lookupCurated(skill.name || "")) return "curated";
  const desc = skill.description || "";
  if (countChinese(desc) >= 6 && clipSentence(desc).length > 0) return "existing-zh";
  return "keyword";
}
