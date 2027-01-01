# Only for you Bio

> 引导式、纯本机、可复现的生物信息学 AI 工作台（Local-First Bioinformatics AI Workbench）

- **在线宣传页（GitHub Pages）**：<https://darling-02-02.github.io/bio-agent-workbench/>
- **GitHub 仓库**：<https://github.com/Darling-02-02/bio-agent-workbench>

---

## 核心特性

- **引导式对话 SOP**：上传数据路径、分析需求或参考图后，AI 会先确认数据位置、编程语言（Python / R）、统计阈值与输出格式，再执行可复现脚本，并在回复中提供简洁的 **论文 Methods 溯源卡**。
- **纯本机 Agent CLI 编排**：不内置第三方中转 API，直接调用本机已安装的 **DeepSeek Harness / Codex / Claude / Antigravity** 等 AI 引擎，研究数据不出本机。
- **28 套科研模板 + iTOL 进化树工作台**：覆盖差异表达、富集分析、单细胞、空间转录组、AlphaFold3、多组学桑基图、雷达图、环形进化树等，全部支持导出 **300 dpi PNG + 可编辑 SVG**。
- **标准 SOP 流水线**：内置 Bulk RNA-seq、通路富集 ORA、KM 生存分析、单细胞 QC 等标准化流程，参数透明、可追溯。
- **开源生信集市**：聚合优质开源生信项目与实时 GitHub Star，支持按登录用户独立收藏、分享与一键载入对话。
- **MCP 53 工具 & 参考文献速递**：内置生信数据库（含 Open Targets / ChEMBL / AlphaFold / ClinicalTrials）、TBtools / BioCLI 与 PyMOL 分子分析工具；支持 PubMed 检索与本地 RAG 知识库。
- **10 套透明动态科研桌宠（BioPet）**：基于 VP9-alpha 透明 `.webm` 动图，支持右键菜单换装、缩放、双链 DNA 旋转环与拖拽甩飞互动。
- **GitHub 快捷登录 & 多账号隔离**：支持 GitHub 一键登录与邮箱注册；每个账号拥有独立的会话、工作区与**可自由编辑的系统提示词**。

---

## 30 秒本地启动

### 后端 + 前端一体启动

```bash
git clone https://github.com/Darling-02-02/bio-agent-workbench.git
cd bio-agent-workbench/server
python -m pip install -r requirements.txt
# Windows PowerShell:
$env:YCFS_ENABLE_LOCAL_EXECUTION = "1"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

浏览器打开 `http://127.0.0.1:8000/`，点击 **`GitHub 快捷登录`**（或展开「其他登录方式」注册个人账号）即可开始使用。

### 前端开发构建（可选）

```bash
cd bio-agent-workbench/web
npm install
npm run typecheck
npm run build
```

---

## 目录结构

```text
bio-agent-workbench/
├── server/          # FastAPI 后端、SQLite（按账号隔离）、MCP 工具、SOP 流水线与 250 项测试
├── web/             # React + TypeScript + Vite 前端、28 套模板预览与 BioPet 透明动图
└── docs/            # GitHub Pages 静态宣传官网
```

---

## 环境变量说明（可选）

| 变量名 | 说明 |
| --- | --- |
| `YCFS_ENABLE_LOCAL_EXECUTION` | 设为 `1` 开启本机脚本执行与工作区工具；公开只读部署时设为 `0` |
| `PUBMED_API_KEY` | 可选，配置后提升 NCBI E-utilities 检索速率 |
| `GITHUB_CLIENT_ID` / `GITHUB_CLIENT_SECRET` | 可选，用于公网部署的 GitHub OAuth 登录 |

---

## 验证

```bash
cd server
python -m pytest tests -q   # 250 passed, 0 failed
```
