# 肥鱼科研工作台 · 本机部署

需要 Python 3.11 或更新版本。解压到独立目录，在目录中执行以下命令。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r server/requirements.txt
.\.venv\Scripts\python.exe server/run_server.py --host 127.0.0.1 --port 8000
```

Linux 或 macOS 可在同一目录运行以下命令。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r server/requirements.txt
.venv/bin/python server/run_server.py
```

解压前可在 Windows 用 `Get-FileHash .\OnlyForYouBio.zip -Algorithm SHA256` 与发布页的校验文件比对。Linux 可运行 `sha256sum -c OnlyForYouBio.zip.sha256`。

打开 [工作台](http://127.0.0.1:8000/) 或 [接口文档](http://127.0.0.1:8000/docs)。已有 Python 环境时也可运行 `start.ps1` 或 `bash start.sh`。

## 数据与权限

账号、会话和本机设置保存在 `server/data`，可用 `YCFS_DATA_DIR` 指定其他持久化目录。升级前备份数据目录。不要用空目录覆盖旧数据。
首次部署时，先在受信任的本机注册并确认自己的账号，再将 `YCFS_ADMIN_EMAIL` 设为该账号邮箱，重启服务即可授予管理权限。授权后移除此环境变量。
请只在可信本机运行。智能体使用服务进程的系统权限和本机账号。公开部署前需隔离各用户的执行环境、工作区与凭据，限制注册和管理入口，并配置 HTTPS。不要把本机服务直接映射到公网。

本机执行开关 `YCFS_ENABLE_LOCAL_EXECUTION` 默认为关闭。只有在个人可信环境确需执行脚本、访问 SSH 或使用桥接派发时才设为 `1`。该开关不限制 Agent 自身的工具权限，CLI 可能将对话内容发送给外部模型服务。不要将密钥放入提示词、脚本参数或交付包。

## 本机 Agent

在服务所在电脑安装 CLI 并完成授权。工作台自动查找 PATH 和常见安装目录。可在启动前通过 `YCFS_AGENT_SEARCH_DIRS` 追加目录，Windows 用分号分隔，Linux 用冒号。
在「设置 → 本机 Agent」重新检测。自定义入口仅对本机管理员开放，配置对工作台用户共享。填写可执行文件路径或命令名，每行一个参数。按 CLI 要求选择标准输入、标准输入附加短横线或末尾参数。仅注册可信的非交互程序，使用纯文本标准输出，参数中不要填写凭据。Windows 支持原生 EXE 和可解析的 npm 启动器。
探测成功表示找到了可执行程序。模型授权、配额及连通性取决于各 CLI。配置保存在 `server/data/local-agents.json` 或指定的数据目录下。

[接口清单](server/API.md)
