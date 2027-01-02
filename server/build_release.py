"""Build the local application archive from an explicit list of runtime files."""
import hashlib
from pathlib import Path
import re
from zipfile import ZIP_DEFLATED, ZipFile

from app.main import app

ROOT = Path(__file__).resolve().parent.parent
GROUPS = {
    "admin": "管理", "agents": "本机智能体", "app": "版本", "auth": "账号与授权",
    "bridge": "智能体桥接", "chat": "对话", "coder": "代码与笔记本", "envs": "运行环境",
    "files": "文件", "fs": "本机目录", "health": "服务状态", "literature": "文献",
    "marketplace": "资源市场", "mcp": "工具服务", "models": "模型与算力",
    "orchestrate": "任务编排", "pet": "桌宠", "pipelines": "分析流程", "plot": "绘图",
    "prompts": "提示词", "rag": "知识库", "sessions": "工作区与会话",
    "settings": "设置", "skills": "技能", "sop": "标准流程", "ssh": "远程主机",
    "stream": "实时输出", "tasks": "任务", "teams": "协同组", "usage": "使用记录",
}


def catalog():
    operations = sorted((path, method.upper()) for path, entry in app.openapi()["paths"].items()
                        for method in entry if method in {"get", "post", "put", "patch", "delete", "head", "options"})
    lines = ["# 肥鱼科研工作台接口", "", f"共 {len(operations)} 个接口。运行服务后可通过 [/docs](http://127.0.0.1:8000/docs) 查看请求参数。",
             "", "| 模块 | 方法 | 路径 |", "| --- | --- | --- |"]
    for path, method in operations:
        key = path.split("/")[2]
        lines.append(f"| {GROUPS.get(key, key)} | {method} | `{path}` |")
    return "\n".join(lines) + "\n"


def build():
    web = ROOT / "web/dist"
    html = (web / "index.html").read_text("utf-8")
    assets = re.findall(r'(?:src|href)="/assets/([^"]+)"', html)
    if not assets or not all((web / "assets" / name).is_file() for name in assets):
        raise RuntimeError("前端构建不完整")
    api = ROOT / "server/API.md"
    api.write_text(catalog(), encoding="utf-8", newline="\n")
    files = [api, ROOT / "start.ps1", ROOT / "start.sh", ROOT / "server/run_server.py",
             ROOT / "server/requirements.txt", ROOT / "DEPLOY.md"]
    files.extend(p for p in (ROOT / "server/app").glob("*.py") if not p.name.startswith("test_"))
    for folder in (ROOT / "server/app/data", web):
        for p in folder.rglob("*"):
            if not p.is_file() or "__pycache__" in p.parts or p.suffix in (".pyc", ".map"):
                continue
            if folder == web and p.suffix == ".md":
                continue
            if folder == web and p.parent == web / "assets" and p.name not in assets:
                if p.name.startswith("index-") and p.suffix in (".js", ".css"):
                    continue
            if any(part.lower() in ("test", "tests", ".git", "node_modules") or
                   part.startswith((".env", "test_", ".pytest")) for part in p.relative_to(folder).parts):
                continue
            if p.is_symlink() or not p.resolve().is_relative_to(folder.resolve()) or p.suffix in (".db", ".pem", ".key"):
                raise RuntimeError(f"拒绝打包 {p.name}")
            files.append(p)
    out = ROOT / "release/OnlyForYouBio.zip"
    out.parent.mkdir(exist_ok=True)
    with ZipFile(out.with_suffix(".tmp"), "w", compression=ZIP_DEFLATED, compresslevel=5) as archive:
        for p in sorted(files):
            archive.write(p, p.relative_to(ROOT).as_posix())
    out.with_suffix(".tmp").replace(out)
    with out.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    out.with_suffix(".zip.sha256").write_text(f"{digest}  {out.name}\n", encoding="ascii", newline="\n")
    print(f"{out.name}   {len(files)} files   {out.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    build()
