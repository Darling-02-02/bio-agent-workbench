# Only for your Bio · 肥鱼科研工作台

[![Workbench CI](https://github.com/Darling-02-02/bio-agent-workbench/actions/workflows/verify.yml/badge.svg)](https://github.com/Darling-02-02/bio-agent-workbench/actions/workflows/verify.yml)

在本机管理科研工作区、对话、文献和分析交付物。选择已安装的 Agent CLI，可在同一工作区内开多条对话，也可让多个 Agent 分工完成任务。

[下载应用包](https://github.com/Darling-02-02/bio-agent-workbench/releases) · [部署说明](DEPLOY.md) · [对话与 SOP](CHAT_WORKFLOW.md) · [接口清单](server/API.md) · [项目主页](https://darling-02-02.github.io/bio-agent-workbench/)

## 本机启动

下载并解压发布页中的 `OnlyForYouBio.zip`，或克隆本仓库。两种方式都包含构建好的前端。需要 Python 3.11 或更高版本，持续集成使用 Python 3.13。

在项目根目录打开终端，按系统选择一组命令。

**Windows PowerShell**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r server/requirements.txt
.\.venv\Scripts\python.exe server/run_server.py
```

**Linux / macOS**

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r server/requirements.txt
.venv/bin/python server/run_server.py
```

打开 [工作台](http://127.0.0.1:8000/)，注册个人账号，创建工作区。可用 [健康检查](http://127.0.0.1:8000/api/health) 核对后端，在 [交互式 API 文档](http://127.0.0.1:8000/docs) 查看参数。

## 使用路径

1. 在服务所在电脑安装并登录所用的 Agent CLI。在「设置 → 本机 Agent」重新检测，本机管理员还可以保存自定义 CLI。识别到程序只代表找到了可执行文件。
2. 从「对话」选择工作区、Agent 和所需技能。标准流程可以从「生信工坊」挂到当前对话。未开启自动执行时，助手会逐步请求确认。
3. 在「前沿模型」快速浏览生成式基因组、蛋白设计与单细胞基础模型并直达 Hugging Face，在「技能」中按中文说明挂载生信技能。工具调用、模型额度和输出速度取决于所选 CLI 与服务。
4. 工作区文件可用于报告生成、参考图复现和文献整理。远程计算需要另外配置 SSH 主机，部分操作依赖 OpenSSH、R 或外部分析环境。

## 数据和权限

只在可信设备的回环地址运行。服务使用本机系统账号，工作台的多账号登录不提供操作系统级隔离。Agent CLI 可能使用云端模型并发送提示词、文件内容或工具结果。处理受限数据前请核对各服务的数据策略。

默认数据目录为 `server/data`，包含账号、项目和凭据。升级时先备份，切勿提交。可用 `YCFS_DATA_DIR` 指定独立目录。脚本执行和主机管理等受限操作需显式开启 `YCFS_ENABLE_LOCAL_EXECUTION=1`。关闭该开关仍能调用本机 Agent。只注册可信程序。

## 开发与验证

使用 Node.js 22，在仓库根目录的 Python 虚拟环境中运行以下命令。

```bash
python -m pip install -r server/requirements-dev.txt
python -m playwright install chromium
npm --prefix web ci
npm --prefix web run typecheck
npm --prefix web run build
python server/check_api.py
python server/build_release.py
python server/verify_release.py --browser
```

- `server/app` 提供 FastAPI、SQLite、Agent 适配、技能和工具。运行时不加载测试目录。
- `web/src` 和 `web/dist` 分别保存前端源码和预构建资源。修改界面后需一同更新。
- `server/check_api.py` 在临时目录运行回归并生成[接口报告](server/API_CHECK.md)。外部调用部分使用模拟响应，真实授权需要单独验证。
- `server/build_release.py` 生成应用 ZIP、SHA-256 校验文件和接口清单。`server/verify_release.py` 解压后启动独立服务，校验接口与静态资源。
- `desktop` 是单独构建的 Windows 桌面壳。`docs` 用于 GitHub Pages。应用 ZIP 通过 Python 启动。

第三方技能和资源保留各自的许可条件，详见[技能目录说明](server/app/data/README.md)。
