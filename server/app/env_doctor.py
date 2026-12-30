"""Local workstation environment scanner & China-mirror one-click installer.

Inspects the user's computer for bioinformatics runtimes, core Python packages,
and common bio-CLI software, then provides allowlisted one-click installation
backed by configurable China mirrors (TUNA / Aliyun / USTC / BFSU).
"""

from __future__ import annotations

import asyncio
import importlib.metadata
import importlib.util
import os
import platform
import shutil
import signal
import subprocess
import sys
import time
from typing import Any
from urllib.parse import urlparse

from . import agents, bio_tools_mcp

CN_MIRRORS: dict[str, dict[str, str]] = {
    "tuna": {
        "id": "tuna",
        "name": "清华大学 TUNA（推荐）",
        "pypi": "https://pypi.tuna.tsinghua.edu.cn/simple",
        "conda_base": "https://mirrors.tuna.tsinghua.edu.cn/anaconda",
        "cran": "https://mirrors.tuna.tsinghua.edu.cn/CRAN/",
        "bioc": "https://mirrors.tuna.tsinghua.edu.cn/bioconductor",
        "npm": "https://registry.npmmirror.com",
        "miniconda_url": "https://mirrors.tuna.tsinghua.edu.cn/anaconda/miniconda/",
        "java_url": "https://mirrors.tuna.tsinghua.edu.cn/Adoptium/",
        "node_url": "https://npmmirror.com/mirrors/node/",
        "git_url": "https://registry.npmmirror.com/binary.html?path=git-for-windows/",
    },
    "aliyun": {
        "id": "aliyun",
        "name": "阿里云镜像",
        "pypi": "https://mirrors.aliyun.com/pypi/simple/",
        "conda_base": "https://mirrors.aliyun.com/anaconda",
        "cran": "https://mirrors.aliyun.com/CRAN/",
        "bioc": "https://mirrors.tuna.tsinghua.edu.cn/bioconductor",
        "npm": "https://registry.npmmirror.com",
        "miniconda_url": "https://mirrors.tuna.tsinghua.edu.cn/anaconda/miniconda/",
        "java_url": "https://mirrors.tuna.tsinghua.edu.cn/Adoptium/",
        "node_url": "https://npmmirror.com/mirrors/node/",
        "git_url": "https://registry.npmmirror.com/binary.html?path=git-for-windows/",
    },
    "ustc": {
        "id": "ustc",
        "name": "中科大 USTC",
        "pypi": "https://pypi.mirrors.ustc.edu.cn/simple/",
        "conda_base": "https://mirrors.ustc.edu.cn/anaconda",
        "cran": "https://mirrors.ustc.edu.cn/CRAN/",
        "bioc": "https://mirrors.ustc.edu.cn/bioconductor",
        "npm": "https://registry.npmmirror.com",
        "miniconda_url": "https://mirrors.ustc.edu.cn/anaconda/miniconda/",
        "java_url": "https://mirrors.tuna.tsinghua.edu.cn/Adoptium/",
        "node_url": "https://npmmirror.com/mirrors/node/",
        "git_url": "https://registry.npmmirror.com/binary.html?path=git-for-windows/",
    },
    "bfsu": {
        "id": "bfsu",
        "name": "北外 BFSU",
        "pypi": "https://mirrors.bfsu.edu.cn/pypi/web/simple",
        "conda_base": "https://mirrors.bfsu.edu.cn/anaconda",
        "cran": "https://mirrors.bfsu.edu.cn/CRAN/",
        "bioc": "https://mirrors.bfsu.edu.cn/bioconductor",
        "npm": "https://registry.npmmirror.com",
        "miniconda_url": "https://mirrors.bfsu.edu.cn/anaconda/miniconda/",
        "java_url": "https://mirrors.bfsu.edu.cn/Adoptium/",
        "node_url": "https://npmmirror.com/mirrors/node/",
        "git_url": "https://registry.npmmirror.com/binary.html?path=git-for-windows/",
    },
}

BIO_PY_PACKAGES: list[dict[str, Any]] = [
    {'id': 'py_rdkit', 'pip': 'rdkit', 'module': 'rdkit', 'name': 'rdkit', 'desc': '结构生物学与分子分析', 'required': False},
    {'id': 'py_biotite', 'pip': 'biotite', 'module': 'biotite', 'name': 'biotite', 'desc': '结构生物学与分子分析', 'required': False},
    {'id': 'py_py3Dmol', 'pip': 'py3Dmol', 'module': 'py3Dmol', 'name': 'py3Dmol', 'desc': '结构生物学与分子分析', 'required': False},

    {"id": "py_biopython", "pip": "biopython", "module": "Bio", "name": "Biopython", "desc": "FASTA / GenBank / 序列与进化分析", "required": True},
    {"id": "py_pandas", "pip": "pandas", "module": "pandas", "name": "pandas", "desc": "表达矩阵与生信表格处理", "required": True},
    {"id": "py_numpy", "pip": "numpy", "module": "numpy", "name": "NumPy", "desc": "数值矩阵计算基础库", "required": True},
    {"id": "py_scipy", "pip": "scipy", "module": "scipy", "name": "SciPy", "desc": "统计检验与科学计算", "required": True},
    {"id": "py_matplotlib", "pip": "matplotlib", "module": "matplotlib", "name": "Matplotlib", "desc": "科研图表绘制基础", "required": True},
    {"id": "py_seaborn", "pip": "seaborn", "module": "seaborn", "name": "Seaborn", "desc": "热图 / 火山图 / 统计可视化", "required": True},
    {"id": "py_statsmodels", "pip": "statsmodels", "module": "statsmodels", "name": "statsmodels", "desc": "FDR 多重检验校正与统计模型", "required": False},
    {"id": "py_scanpy", "pip": "scanpy", "module": "scanpy", "name": "Scanpy", "desc": "单细胞转录组（scRNA-seq）分析", "required": False},
    {"id": "py_anndata", "pip": "anndata", "module": "anndata", "name": "AnnData", "desc": "单细胞 AnnData 矩阵格式", "required": False},
]

BIO_CONDA_TOOLS: list[dict[str, Any]] = [
    {'id': 'cli_pymol', 'bin': 'pymol', 'pkg': 'pymol-open-source', 'name': 'pymol', 'desc': '结构与生信分析', 'channel': 'conda-forge', 'windows': True},
    {'id': 'cli_vina', 'bin': 'vina', 'pkg': 'vina', 'name': 'vina', 'desc': '结构与生信分析', 'channel': 'conda-forge', 'windows': True},
    {'id': 'cli_mafft', 'bin': 'mafft', 'pkg': 'mafft', 'name': 'mafft', 'desc': '结构与生信分析', 'channel': 'bioconda', 'windows': False},
    {'id': 'cli_iqtree2', 'bin': 'iqtree2', 'pkg': 'iqtree', 'name': 'iqtree2', 'desc': '结构与生信分析', 'channel': 'bioconda', 'windows': False},
    {'id': 'cli_bcftools', 'bin': 'bcftools', 'pkg': 'bcftools', 'name': 'bcftools', 'desc': '结构与生信分析', 'channel': 'bioconda', 'windows': False},
    {'id': 'cli_bedtools', 'bin': 'bedtools', 'pkg': 'bedtools', 'name': 'bedtools', 'desc': '结构与生信分析', 'channel': 'bioconda', 'windows': False},

    {"id": "cli_samtools", "bin": "samtools", "pkg": "samtools", "name": "samtools", "desc": "SAM/BAM/CRAM 比对文件处理"},
    {"id": "cli_seqkit", "bin": "seqkit", "pkg": "seqkit", "name": "SeqKit", "desc": "高速 FASTA/FASTQ 序列统计与转换"},
    {"id": "cli_blast", "bin": "blastn", "pkg": "blast", "name": "NCBI BLAST+", "desc": "本地核酸/蛋白序列比对"},
    {"id": "cli_fastp", "bin": "fastp", "pkg": "fastp", "name": "fastp", "desc": "高通量测序 Reads 质控与过滤"},
]

WINGET_IDS: dict[str, dict[str, str]] = {
    "conda": {"winget_id": "Anaconda.Miniconda3", "name": "Miniconda3"},
    "r": {"winget_id": "RProject.R", "name": "R (Rscript)"},
    "node": {"winget_id": "OpenJS.NodeJS.LTS", "name": "Node.js LTS"},
    "java": {"winget_id": "EclipseAdoptium.Temurin.17.JRE", "name": "Java 17 JRE (Temurin)"},
    "git": {"winget_id": "Git.Git", "name": "Git"},
}


def get_mirror(mirror_id: str | None = None) -> dict[str, str]:
    key = (mirror_id or "tuna").strip().lower()
    return CN_MIRRORS.get(key, CN_MIRRORS["tuna"])


def _quick_version(cmd: list[str], timeout: float = 3.0) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, errors="replace")
        text = (out.stdout or out.stderr or "").strip()
        first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
        return first[:120]
    except Exception:
        return ""


def _py_pkg_status(module_name: str, dist_name: str) -> tuple[bool, str]:
    spec = importlib.util.find_spec(module_name)
    if spec is None:
        return False, ""
    try:
        ver = importlib.metadata.version(dist_name)
    except Exception:
        ver = "installed"
    return True, ver


def _pip_cmd(packages: list[str], mirror: dict[str, str]) -> list[str]:
    host = urlparse(mirror["pypi"]).hostname or ""
    cmd = [sys.executable, "-m", "pip", "install", "-i", mirror["pypi"]]
    if host:
        cmd += ["--trusted-host", host]
    cmd += packages
    return cmd


def _conda_install_cmd(conda_exe: str, pkg: str, mirror: dict[str, str], channel: str = "bioconda") -> list[str]:
    base = mirror["conda_base"].rstrip("/")
    return [
        conda_exe, "install", "-y",
        "--override-channels",
        "-c", f"{base}/cloud/{channel}",
        "-c", f"{base}/cloud/conda-forge",
        "-c", f"{base}/pkgs/main",
        pkg,
    ]


def condarc_snippet(mirror_id: str | None = None) -> str:
    m = get_mirror(mirror_id)
    base = m["conda_base"].rstrip("/")
    return (
        "channels:\n"
        "  - defaults\n"
        "show_channel_urls: true\n"
        "default_channels:\n"
        f"  - {base}/pkgs/main\n"
        f"  - {base}/pkgs/r\n"
        f"  - {base}/pkgs/msys2\n"
        "custom_channels:\n"
        f"  conda-forge: {base}/cloud\n"
        f"  bioconda: {base}/cloud\n"
    )


def scan_local_env(mirror_id: str | None = None) -> dict[str, Any]:
    mirror = get_mirror(mirror_id)
    is_win = os.name == "nt"
    winget = shutil.which("winget") if is_win else None
    conda_exe = shutil.which("conda") or shutil.which("mamba")
    r_exe = shutil.which("Rscript") or shutil.which("rscript")
    node_exe = shutil.which("node")
    java_exe = shutil.which("java")
    git_exe = shutil.which("git")
    ssh_exe = shutil.which("ssh")
    pip_ok = importlib.util.find_spec("pip") is not None

    items: list[dict[str, Any]] = []

    def _add_runtime(
        item_id: str,
        name: str,
        desc: str,
        exe: str | None,
        ver_cmd: list[str] | None,
        mirror_url: str,
        required: bool = True,
        version_override: str = "",
    ) -> None:
        installed = bool(exe)
        version = version_override or (_quick_version(ver_cmd) if (installed and ver_cmd) else "")
        can_auto = False
        install_method = "manual_mirror"
        preview = ""
        if not installed and item_id in WINGET_IDS and winget:
            can_auto = True
            install_method = "winget"
            wid = WINGET_IDS[item_id]["winget_id"]
            preview = f"winget install --id {wid} --accept-package-agreements --accept-source-agreements"
        items.append({
            "id": item_id,
            "category": "runtime",
            "category_label": "基础运行时",
            "name": name,
            "desc": desc,
            "required": required,
            "installed": installed,
            "version": version,
            "path": exe or "",
            "can_auto_install": can_auto,
            "install_method": install_method,
            "install_cmd_preview": preview,
            "mirror_download_url": mirror_url,
        })

    _add_runtime(
        "python",
        "Python",
        "工作台后端与生信分析主环境（需 3.10+）",
        sys.executable,
        None,
        mirror["pypi"],
        required=True,
        version_override=f"{platform.python_version()}{' · pip 可用' if pip_ok else ' · 缺少 pip'}",
    )
    _add_runtime(
        "conda",
        "Conda / Mamba",
        "隔离生信环境与 Bioconda 软件管理",
        conda_exe,
        [conda_exe, "--version"] if conda_exe else None,
        mirror["miniconda_url"],
        required=True,
    )
    _add_runtime(
        "r",
        "R (Rscript)",
        "差异表达（DESeq2 / edgeR）与统计绘图",
        r_exe,
        [r_exe, "--version"] if r_exe else None,
        mirror["cran"],
        required=False,
    )
    _add_runtime(
        "node",
        "Node.js",
        "前端构建与部分 Agent CLI / MCP 运行时",
        node_exe,
        [node_exe, "--version"] if node_exe else None,
        mirror["node_url"],
        required=False,
    )
    _add_runtime(
        "java",
        "Java (JDK / JRE)",
        "TBtools-II 与部分 Java 生信工具依赖",
        java_exe,
        [java_exe, "-version"] if java_exe else None,
        mirror["java_url"],
        required=False,
    )
    _add_runtime(
        "git",
        "Git",
        "代码版本管理与技能仓库拉取",
        git_exe,
        [git_exe, "--version"] if git_exe else None,
        mirror["git_url"],
        required=True,
    )
    _add_runtime(
        "openssh",
        "OpenSSH (ssh)",
        "直连个人 Linux/GPU 生信服务器",
        ssh_exe,
        [ssh_exe, "-V"] if ssh_exe else None,
        "https://learn.microsoft.com/zh-cn/windows-server/administration/openssh/openssh_install_firstuse",
        required=True,
    )

    missing_core_py: list[str] = []
    missing_scrna_py: list[str] = []
    for pkg in BIO_PY_PACKAGES:
        ok, ver = _py_pkg_status(pkg["module"], pkg["pip"])
        if not ok:
            if pkg["pip"] in ("scanpy", "anndata"):
                missing_scrna_py.append(pkg["pip"])
            else:
                missing_core_py.append(pkg["pip"])
        preview = " ".join(_pip_cmd([pkg["pip"]], mirror)) if not ok else ""
        items.append({
            "id": pkg["id"],
            "category": "bio_python",
            "category_label": "生信 Python 核心库",
            "name": pkg["name"],
            "desc": pkg["desc"],
            "required": pkg["required"],
            "installed": ok,
            "version": ver,
            "path": sys.executable if ok else "",
            "can_auto_install": (not ok) and pip_ok,
            "install_method": "pip",
            "install_cmd_preview": preview,
            "mirror_download_url": mirror["pypi"],
        })

    # TBtools + Bioconda CLI tools
    tb = bio_tools_mcp.tbtools_status()
    items.append({
        "id": "soft_tbtools",
        "category": "bio_software",
        "category_label": "生信专业软件",
        "name": "TBtools-II (JAR)",
        "desc": "经典图形化/命令行生信综合工具（已内置 6 个零依赖 Python 替代工具）",
        "required": False,
        "installed": bool(tb.get("tbtools_found")),
        "version": "已检测到 JAR" if tb.get("tbtools_found") else "未配置（可用内置 Python 替代）",
        "path": str(tb.get("tbtools_jar") or ""),
        "can_auto_install": False,
        "install_method": "manual_mirror",
        "install_cmd_preview": "",
        "mirror_download_url": "https://github.com/CJ-Chen/TBtools-II/releases",
    })

    for tool in BIO_CONDA_TOOLS:
        exe = shutil.which(tool["bin"])
        can_auto = (not exe) and bool(conda_exe) and (not is_win or tool.get("windows", False))
        # Note: bioconda native binaries are mainly Linux/macOS; on Windows show conda mirror guidance cleanly.
        preview = " ".join(_conda_install_cmd(conda_exe or "conda", tool["pkg"], mirror, tool.get("channel", "bioconda"))) if (not exe and conda_exe) else ""
        items.append({
            "id": tool["id"],
            "category": "bio_software",
            "category_label": "生信专业软件",
            "name": tool["name"],
            "desc": tool["desc"] + ("（Windows 推荐接入个人 Linux SSH 主机或 WSL 运行）" if (is_win and not exe and not tool.get("windows", False)) else ""),
            "required": False,
            "installed": bool(exe),
            "version": "已安装" if exe else "",
            "path": exe or "",
            "can_auto_install": can_auto,
            "install_method": "conda" if can_auto else "manual_mirror",
            "install_cmd_preview": preview,
            "mirror_download_url": f"{mirror['conda_base'].rstrip('/')}/cloud/{tool.get('channel', 'bioconda')}/",
        })

    detected_agents = agents.detected_agents()
    total = len(items)
    ready = sum(1 for x in items if x["installed"])
    required_items = [x for x in items if x["required"]]
    required_ready = sum(1 for x in required_items if x["installed"])

    bundles = [
        {
            "id": "bundle_bio_core",
            "name": "一键补齐生信 Python 基础包",
            "desc": "通过中国镜像安装缺失的 Biopython / pandas / NumPy / SciPy / Matplotlib / Seaborn / statsmodels",
            "missing": missing_core_py,
            "can_run": bool(missing_core_py) and pip_ok,
            "cmd_preview": " ".join(_pip_cmd(missing_core_py, mirror)) if missing_core_py else "全部基础包已就绪",
        },
        {
            "id": "bundle_scrna",
            "name": "一键安装单细胞套件（Scanpy + AnnData）",
            "desc": "通过中国镜像安装单细胞转录组分析核心库",
            "missing": missing_scrna_py,
            "can_run": bool(missing_scrna_py) and pip_ok,
            "cmd_preview": " ".join(_pip_cmd(missing_scrna_py, mirror)) if missing_scrna_py else "单细胞套件已就绪",
        },
        {
            "id": "configure_pip_mirror",
            "name": f"将本机 pip 设为 {mirror['name']}",
            "desc": f"写入 pip 全局 index-url = {mirror['pypi']}，后续所有 pip 安装自动走国内镜像",
            "missing": [],
            "can_run": pip_ok,
            "cmd_preview": f"{sys.executable} -m pip config set global.index-url {mirror['pypi']}",
        },
    ]

    return {
        "ok": True,
        "os": platform.system(),
        "platform": platform.platform(),
        "python_executable": sys.executable,
        "winget_available": bool(winget),
        "conda_available": bool(conda_exe),
        "agents_detected": len(detected_agents),
        "mirror": mirror,
        "mirrors": list(CN_MIRRORS.values()),
        "summary": {
            "total": total,
            "ready": ready,
            "missing": total - ready,
            "required_total": len(required_items),
            "required_ready": required_ready,
            "required_missing": len(required_items) - required_ready,
        },
        "items": items,
        "bundles": bundles,
        "condarc": condarc_snippet(mirror["id"]),
    }


def resolve_install_command(item_id: str, mirror_id: str | None = None) -> tuple[list[str], str]:
    """Resolve an allowlisted item_id into an exact executable command + human label."""
    mirror = get_mirror(mirror_id)
    item_id = (item_id or "").strip()

    # Single Python package
    for pkg in BIO_PY_PACKAGES:
        if pkg["id"] == item_id:
            return _pip_cmd([pkg["pip"]], mirror), f"安装 {pkg['name']}（{mirror['name']}）"

    # Bundles
    if item_id == "bundle_bio_core":
        missing = [p["pip"] for p in BIO_PY_PACKAGES if p["pip"] not in ("scanpy", "anndata") and not _py_pkg_status(p["module"], p["pip"])[0]]
        if not missing:
            raise ValueError("所有生信 Python 基础包已安装，无需重复安装")
        return _pip_cmd(missing, mirror), f"一键补齐生信基础包（{len(missing)} 个 · {mirror['name']}）"

    if item_id == "bundle_scrna":
        missing = [p["pip"] for p in BIO_PY_PACKAGES if p["pip"] in ("scanpy", "anndata") and not _py_pkg_status(p["module"], p["pip"])[0]]
        if not missing:
            raise ValueError("Scanpy / AnnData 已安装，无需重复安装")
        return _pip_cmd(missing, mirror), f"安装单细胞套件（{mirror['name']}）"

    if item_id == "configure_pip_mirror":
        return [sys.executable, "-m", "pip", "config", "set", "global.index-url", mirror["pypi"]], f"配置 pip 镜像（{mirror['name']}）"

    # Windows winget runtimes
    if item_id in WINGET_IDS:
        if os.name != "nt":
            raise ValueError("当前系统非 Windows，请使用系统包管理器或镜像页安装")
        winget = shutil.which("winget")
        if not winget:
            raise ValueError("未检测到 winget，请点击中国镜像链接手动下载安装")
        spec = WINGET_IDS[item_id]
        return [
            winget, "install", "--id", spec["winget_id"],
            "--accept-package-agreements", "--accept-source-agreements",
        ], f"通过 winget 安装 {spec['name']}"

    # Conda bio CLI tools (non-Windows)
    for tool in BIO_CONDA_TOOLS:
        if tool["id"] == item_id:
            if os.name == "nt" and not tool.get("windows", False):
                raise ValueError(f"{tool['name']} 在 Windows 上不提供原生 Bioconda 包，请接入个人 Linux SSH 主机或 WSL 安装")
            conda_exe = shutil.which("conda") or shutil.which("mamba")
            if not conda_exe:
                raise ValueError("未检测到 conda / mamba，请先安装 Miniconda")
            return _conda_install_cmd(conda_exe, tool["pkg"], mirror, tool.get("channel", "bioconda")), f"通过 Bioconda 中国镜像安装 {tool['name']}"

    raise ValueError(f"不支持自动安装的项：{item_id}")


def _kill_tree(proc) -> None:
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=5)
        except Exception:
            pass
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except Exception:
            pass
    try:
        proc.kill()
    except ProcessLookupError:
        pass


async def run_install(item_id: str, mirror_id: str | None = None, timeout: int = 300) -> dict[str, Any]:
    mirror = get_mirror(mirror_id)
    cmd, label = resolve_install_command(item_id, mirror["id"])
    timeout = max(30, min(int(timeout or 300), 600))
    started = time.perf_counter()
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=(os.name != "nt"),
    )
    out_task = asyncio.create_task(proc.stdout.read())
    err_task = asyncio.create_task(proc.stderr.read())
    timed_out = False
    try:
        async with asyncio.timeout(timeout):
            code = await proc.wait()
    except TimeoutError:
        timed_out = True
        _kill_tree(proc)
        try:
            code = await asyncio.wait_for(proc.wait(), timeout=5)
        except TimeoutError:
            code = None
    out_b = b""
    err_b = b""
    for task, kind in ((out_task, "out"), (err_task, "err")):
        try:
            data = await asyncio.wait_for(task, timeout=2)
        except (TimeoutError, asyncio.CancelledError):
            task.cancel()
            data = b""
        if kind == "out":
            out_b = data
        else:
            err_b = data
    duration_ms = int((time.perf_counter() - started) * 1000)
    return {
        "ok": (not timed_out) and code == 0,
        "item_id": item_id,
        "label": label,
        "mirror": mirror["id"],
        "mirror_name": mirror["name"],
        "command": " ".join(cmd),
        "exit_code": code,
        "stdout": out_b.decode("utf-8", errors="replace")[-25000:],
        "stderr": err_b.decode("utf-8", errors="replace")[-10000:],
        "timed_out": timed_out,
        "duration_ms": duration_ms,
    }
