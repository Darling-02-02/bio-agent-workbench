"""Offline, source-grounded scientific delivery reports.

Discovery is limited to three directory levels below the workspace, does not
follow links, and never executes scripts. Artifact presence is not execution
proof. Imports and manifest claims are therefore explicitly attributed.
"""
from __future__ import annotations

import ast
import base64
import csv
from datetime import datetime, timezone
import hashlib
import html
import json
import os
from pathlib import Path
import re
import struct
from urllib.parse import quote
import xml.etree.ElementTree as ET

__all__ = ["collect_session_evidence", "build_methods_draft", "export_scientific_report"]
_SKIP = {".git", "node_modules", "__pycache__", "venv", ".venv"}
_TEXT_LIMIT = 512 * 1024
_MANIFEST_LIMIT = 2 * 1024 * 1024
_IMAGE_LIMIT = 24 * 1024 * 1024


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _linked(path: Path):
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def _walk(root: Path, section: str):
    start = root / section
    if not start.is_dir() or _linked(start):
        return
    for directory, dirs, names in os.walk(start, followlinks=False):
        parent = Path(directory)
        depth = len(parent.relative_to(root).parts)
        dirs[:] = sorted(d for d in dirs if d not in _SKIP and depth < 3
                         and not _linked(parent / d))
        for name in sorted(names):
            path = parent / name
            if not path.is_symlink() and path.is_file():
                yield path


def _read(path: Path, limit: int):
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    return data[:limit].decode("utf-8-sig", errors="replace"), len(data) > limit


def _packages(code: str, suffix: str):
    found = set()
    if suffix == ".py":
        try:
            for node in ast.walk(ast.parse(code)):
                if isinstance(node, ast.Import):
                    found.update(alias.name.split(".")[0] for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                    found.add(node.module.split(".")[0])
        except SyntaxError:
            # A truncated or invalid script cannot reliably establish imports.
            pass
    elif suffix == ".r":
        # Tokenize strings and comments first so example text cannot create imports.
        tokens = [m.group() for m in re.finditer(
            r'''\#[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[A-Za-z][\w.]*|[^\s]''', code)
                  if not m.group().startswith("#")]
        for index in range(len(tokens) - 3):
            if tokens[index] in {"library", "require"} and tokens[index + 1] == "(" and tokens[index + 3] in {",", ")"}:
                package = tokens[index + 2].strip("\"'")
                if re.fullmatch(r"[A-Za-z][\w.]*", package):
                    found.add(package)
    return sorted(found, key=str.casefold)


def _figure(path: Path, root: Path):
    result = {"path": path.relative_to(root).as_posix(), "size_bytes": path.stat().st_size,
              "width": None, "height": None, "dpi": None, "quality_badge": "not audited"}
    try:
        if path.suffix.lower() != ".svg":
            try:
                from PIL import Image
                with Image.open(path) as image:
                    result.update(width=image.width, height=image.height)
                    if image.info.get("dpi"):
                        result["dpi"] = [round(float(x), 2) for x in image.info["dpi"]]
            except ImportError:
                if path.suffix.lower() == ".png":
                    with path.open("rb") as handle:
                        header = handle.read(24)
                    if header[:8] == b"\x89PNG\r\n\x1a\n":
                        result["width"], result["height"] = struct.unpack(">II", header[16:24])
        else:
            text, truncated = _read(path, _TEXT_LIMIT)
            if not truncated and "<!" not in text:
                svg = ET.fromstring(text)
                for dimension in ("width", "height"):
                    result[dimension] = svg.get(dimension)
                result["view_box"] = svg.get("viewBox")
        if path.suffix.lower() == ".png" and result["size_bytes"] <= _IMAGE_LIMIT:
            # The critic can decode a whole image; avoid enormous pixel allocations.
            if result["width"] and result["height"] and result["width"] * result["height"] <= 20_000_000:
                try:
                    from .plot_critic import audit_generated_figure
                    result["quality"] = audit_generated_figure(path)
                    result["quality_badge"] = "passed" if result["quality"].get("passed") else "review suggested"
                except Exception as exc:
                    result["quality_badge"] = "audit unavailable"
                    result["audit_error"] = type(exc).__name__
    except Exception as exc:
        result["metadata_error"] = type(exc).__name__
    return result


def _table(path: Path, root: Path):
    result = {"path": path.relative_to(root).as_posix(), "size_bytes": path.stat().st_size,
              "columns": [], "row_count": 0, "preview": [], "row_count_complete": True}
    try:
        with path.open(encoding="utf-8-sig", errors="replace", newline="") as handle:
            def lines():
                while True:
                    line = handle.readline(_TEXT_LIMIT + 1)
                    if len(line) > _TEXT_LIMIT:
                        raise ValueError("Table contains a physical line larger than the safety limit")
                    if not line:
                        break
                    yield line
            reader = csv.reader(lines(), delimiter="\t" if path.suffix.lower() == ".tsv" else ",")
            result["columns"] = next(reader, [])[:100]
            for row in reader:
                if not row:
                    continue
                result["row_count"] += 1
                if len(result["preview"]) < 5:
                    result["preview"].append([cell[:2000] for cell in row[:100]])
    except (OSError, ValueError, csv.Error) as exc:
        result.update(error=str(exc), row_count_complete=False)
    return result


def _fingerprints(value, location=""):
    """Retain exact declared SHA256 values, including nested/map manifest schemas."""
    found = []
    if isinstance(value, dict):
        label = str(value.get("path", value.get("file", value.get("name", location))))
        for key, item in value.items():
            child = f"{location}.{key}".strip(".")
            if isinstance(item, str) and re.fullmatch(r"[0-9a-fA-F]{64}", item) and (
                    "sha256" in child.lower().replace("_", "").replace("-", "")):
                found.append({"input": label if key.lower() in {"sha256", "sha_256"} else str(key),
                              "sha256": item, "field": child})
            else:
                found.extend(_fingerprints(item, child))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found.extend(_fingerprints(item, f"{location}[{index}]"))
    return found


def collect_session_evidence(work_dir: Path, session_title: str, messages: list[dict],
                             tasks: list[dict] | None = None) -> dict:
    """Collect bounded previews and exact manifest claims without modifying inputs."""
    root = Path(work_dir).resolve()
    evidence = {"title": str(session_title), "figures": [], "tables": [], "scripts": [],
                "manifests": [], "detected_packages": [], "objectives": [], "findings": [],
                "tasks": tasks or [], "warnings": []}
    def newest(paths):
        return sorted(paths, key=lambda p: (-p.stat().st_mtime_ns, p.as_posix()))
    results = list(_walk(root, "results"))
    images = newest([p for p in results if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".svg"}])
    raster_stems = {p.with_suffix("").as_posix().casefold() for p in images if p.suffix.lower() == ".png"}
    selected = [p for p in images if p.suffix.lower() != ".svg" or p.with_suffix("").as_posix().casefold() not in raster_stems][:16]
    svg_map = {p.with_suffix("").as_posix().casefold(): p for p in images if p.suffix.lower() == ".svg"}
    for path in selected:
        item = _figure(path, root)
        pair = svg_map.get(path.with_suffix("").as_posix().casefold())
        if pair and path.suffix.lower() == ".png":
            item["svg_path"] = pair.relative_to(root).as_posix()
        evidence["figures"].append(item)
    for path in newest([p for p in results if p.suffix.lower() in {".tsv", ".csv"}])[:12]:
        evidence["tables"].append(_table(path, root))
    for path in newest([p for p in results if p.name == "sop_run_manifest.json"]):
        try:
            text, truncated = _read(path, _MANIFEST_LIMIT)
            if truncated:
                raise ValueError("Manifest exceeds 2 MiB safety limit")
            raw = json.loads(text)
            if not isinstance(raw, dict):
                raise ValueError("Manifest must be an object")
            evidence["manifests"].append({
                "path": path.relative_to(root).as_posix(), "pipeline_id": raw.get("pipeline_id", raw.get("pipeline", raw.get("sop_id"))),
                "parameters": raw.get("parameters", raw.get("params", {})),
                "qc_summary": raw.get("qc_summary", raw.get("qc", {})),
                "input_sha256": _fingerprints(raw), "raw": raw})
        except (OSError, ValueError, RecursionError) as exc:
            evidence["warnings"].append(f"{path.relative_to(root).as_posix()}: {exc}")
    scripts = newest([p for p in _walk(root, "scripts") if p.suffix.lower() in {".py", ".r", ".sh", ".pml"}])[:12]
    for path in scripts:
        try:
            code, truncated = _read(path, _TEXT_LIMIT)
            evidence["scripts"].append({"path": path.relative_to(root).as_posix(), "code": code,
                                        "truncated": truncated, "packages": _packages(code, path.suffix.lower()),
                                        "sha256": hashlib.sha256(code.encode("utf-8")).hexdigest() if truncated else hashlib.sha256(path.read_bytes()).hexdigest(),
                                        "hash_scope": "preview" if truncated else "file"})
        except OSError as exc:
            evidence["warnings"].append(f"{path.name}: {exc}")
    evidence["detected_packages"] = sorted({p for script in evidence["scripts"] for p in script["packages"]}, key=str.casefold)
    for message in messages or []:
        content = message.get("content", "")
        if not isinstance(content, str):
            continue
        role = message.get("role")
        if role == "user":
            evidence["objectives"].append(content[:2000])
        elif role == "assistant" and re.search(r"\d", content):
            evidence["findings"].append(content[:3000])
    evidence["objectives"] = evidence["objectives"][-8:]
    evidence["findings"] = evidence["findings"][-12:]
    return evidence


def build_methods_draft(evidence: dict) -> dict:
    """Draft Methods exclusively from observed artifacts, without inferring tests."""
    manifests = evidence.get("manifests", [])
    scripts = evidence.get("scripts", [])
    packages = evidence.get("detected_packages", [])
    hashes = [h for m in manifests for h in m.get("input_sha256", [])]
    inputs = "; ".join(f"{h['input']} (SHA256 {h['sha256']})" for h in hashes)
    pipelines = "; ".join(str(m["pipeline_id"]) for m in manifests if m.get("pipeline_id") is not None)
    paths = ", ".join(s["path"] for s in scripts)
    en = ["This draft describes artifacts retained in the analysis workspace; script presence alone does not establish execution."]
    zh = ["本材料与方法草稿依据分析工作区留存的实际文件编写；脚本存在本身不能证明其已执行。"]
    en.append(f"Input fingerprints recorded in the SOP manifests were {inputs}." if inputs else "No input SHA256 fingerprints were recorded in the collected manifests; data identity requires author confirmation.")
    zh.append(f"SOP 运行清单记录的输入及指纹为：{inputs}。" if inputs else "所收集运行清单未记录输入 SHA256 指纹，数据来源与身份须由作者核实。")
    if pipelines:
        en.append(f"The SOP manifests recorded pipeline identifiers: {pipelines}.")
        zh.append(f"SOP 清单记录的流程标识为：{pipelines}。")
    for manifest in manifests:
        raw = manifest.get("raw", {})
        recorded_inputs = raw.get("inputs", raw.get("input_files", raw.get("input")))
        if recorded_inputs is not None:
            en.append(f"Input records in {manifest['path']} were {_json(recorded_inputs)}.")
            zh.append(f"清单 {manifest['path']} 中的输入记录为 {_json(recorded_inputs)}。")
        en.append(f"Manifest {manifest['path']} recorded parameters {_json(manifest['parameters'])} and QC summary {_json(manifest['qc_summary'])}.")
        zh.append(f"清单 {manifest['path']} 记录的参数为 {_json(manifest['parameters'])}，质量控制摘要为 {_json(manifest['qc_summary'])}。")
    en.append(f"Retained analysis scripts were {paths}." if paths else "No analysis scripts were found within the collection scope.")
    zh.append(f"留存的分析脚本为：{paths}。" if paths else "在收集范围内未发现分析脚本。")
    if packages:
        en.append(f"Static imports in these scripts identified the following Python/R modules or libraries: {', '.join(packages)}; versions and runtime use were not independently verified.")
        zh.append(f"上述脚本静态导入的 Python/R 模块或程序库为：{', '.join(packages)}；软件版本及运行时使用情况尚未独立核实。")
    else:
        en.append("No Python/R library imports were detected.")
        zh.append("未检测到 Python/R 程序库导入记录。")
    for figure in evidence.get("figures", []):
        dpi = figure.get("dpi")
        resolution = f"{dpi[0]:g} × {dpi[1]:g} dpi" if dpi else "DPI metadata unavailable"
        unit = "recorded SVG dimensions" if figure['path'].lower().endswith('.svg') else "pixels"
        en.append(f"Figure {figure['path']} was retained at {figure.get('width')} × {figure.get('height')} {unit} ({resolution})" + (f", with a matching vector SVG at {figure['svg_path']}." if figure.get("svg_path") else "."))
        zh.append(f"图件 {figure['path']} 的记录尺寸为 {figure.get('width')} × {figure.get('height')}（{resolution}）" + (f"，配套矢量 SVG 文件为 {figure['svg_path']}。" if figure.get("svg_path") else "。"))
    if not evidence.get("figures"):
        en.append("No figures were found within the collection scope.")
        zh.append("在收集范围内未发现图件。")
    en.append("Statistical tests, significance thresholds and software versions require verification against the original execution records before submission.")
    zh.append("投稿或提交学位论文前，须依据原始运行记录核实统计检验、显著性阈值及软件版本。")
    availability_en = (f"Data availability draft: input fingerprints retained in this workspace are {inputs or 'not recorded'}. "
                       "The authors must supply the data repository, accession/DOI and any access restrictions before submission. "
                       f"Code availability draft: retained scripts are {paths or 'not found in the collection scope'}. "
                       "Workspace paths are local records, not public deposits; a versioned repository URL/DOI and licence must be supplied by the authors.")
    availability_zh = (f"数据可用性草稿：工作区留存的输入数据指纹为 {inputs or '未记录'}。提交前须补充数据存储库、登录号或 DOI 及访问限制。"
                       f"代码可用性草稿：留存脚本为 {paths or '收集范围内未发现'}。本地路径不代表公开发布，须补充版本化代码仓库链接或 DOI 及许可证。")
    return {"methods_en": " ".join(en), "methods_zh": "".join(zh),
            "data_code_availability_en": availability_en, "data_code_availability_zh": availability_zh}


def _repro_rows(evidence):
    rows = []
    for manifest in evidence["manifests"]:
        rows.extend([[h["input"], h["sha256"], "Manifest declaration: " + manifest["path"]] for h in manifest["input_sha256"]])
    rows.extend([[s["path"], s["sha256"], "Script " + s["hash_scope"] + " SHA256"] for s in evidence["scripts"]])
    return rows


def _h(value):
    return html.escape(str(value), quote=True)


def _html_table(columns, rows):
    return "<div class='table-wrap'><table><thead><tr>" + "".join(f"<th>{_h(c)}</th>" for c in columns) + "</tr></thead><tbody>" + "".join("<tr>" + "".join(f"<td>{_h(c)}</td>" for c in row) + "</tr>" for row in rows) + "</tbody></table></div>"


def _md(value):
    return html.escape(str(value), quote=True).replace("\\", "\\\\").replace("|", "\\|").replace("[", "\\[").replace("]", "\\]").replace("*", "\\*").replace("`", "\\`").replace("\r", " ").replace("\n", "<br>")


def _md_table(columns, rows):
    return "\n".join(["| " + " | ".join(_md(c) for c in columns) + " |", "| " + " | ".join("---" for _ in columns) + " |"] + ["| " + " | ".join(_md(c) for c in row) + " |" for row in rows])


def _link(path):
    # All artifacts are rooted in results/ or scripts/; reports live in results/.
    return quote(os.path.relpath(path, "results").replace("\\", "/"), safe="/.")


def _image_data(path):
    if path.stat().st_size > _IMAGE_LIMIT:
        raise ValueError("Image exceeds 24 MiB embedding limit")
    data = path.read_bytes()
    suffix = path.suffix.lower()
    mime = "image/png" if suffix == ".png" else "image/jpeg"
    if suffix == ".svg":
        text = data.decode("utf-8-sig")
        if "<!" in text:
            raise ValueError("SVG declarations are not embedded")
        svg = ET.fromstring(text)
        allowed = {"svg", "g", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "text", "tspan", "defs", "clipPath", "use", "linearGradient", "radialGradient", "stop", "title", "desc"}
        for element in svg.iter():
            for child in list(element):
                if child.tag.split("}")[-1] not in allowed:
                    element.remove(child)
            for key, value in list(element.attrib.items()):
                name = key.split("}")[-1].lower()
                if name.startswith("on") or name == "style" or (name == "href" and not value.startswith("#")) or ("url(" in value.lower() and not re.fullmatch(r"url\(#[\w.-]+\)", value)):
                    del element.attrib[key]
        data, mime = ET.tostring(svg), "image/svg+xml"
    return f"data:{mime};base64," + base64.b64encode(data).decode("ascii")


def _render_html(e, methods, generated, author, root):
    body = [f"<header><p class='eyebrow'>SCIENTIFIC DELIVERY REPORT</p><h1>{_h(e['title'])}</h1><p>{_h(author)} · {_h(generated)}</p></header>",
            "<nav><a href='#summary'>Summary</a> · <a href='#methods'>Methods / 材料与方法</a> · <a href='#figures'>Figures</a> · <a href='#repro'>Reproducibility</a></nav>",
            "<section id='summary'><h2>Executive Summary</h2><p>Workspace evidence inventory; conversation findings below are attributed statements and have not been independently validated.</p>",
            f"<p>{len(e['figures'])} figures · {len(e['tables'])} tables · {len(e['scripts'])} scripts · {len(e['manifests'])} SOP manifests</p>"]
    for label, key in (("User objectives", "objectives"), ("Assistant quantitative findings (conversation)", "findings")):
        body.append(f"<h3>{label}</h3>" + ("".join(f"<p>{_h(x)}</p>" for x in e[key]) or "<p>None recorded.</p>"))
    if e["tasks"]:
        body.append("<h3>Session task records</h3><pre>" + _h(_json(e["tasks"])) + "</pre>")
    body.append("</section><section id='methods'><h2>Methods / 材料与方法</h2>")
    for key, title in (("methods_en", "Methods (English)"), ("methods_zh", "材料与方法（中文）"), ("data_code_availability_en", "Data and Code Availability"), ("data_code_availability_zh", "数据与代码可用性")):
        body.append(f"<h3>{title}</h3><p lang='{'zh' if key.endswith('zh') else 'en'}'>{_h(methods[key])}</p>")
    body.append("</section><section id='figures'><h2>Figures</h2>")
    if not e["figures"]:
        body.append("<p>No figures found.</p>")
    for index, figure in enumerate(e["figures"], 1):
        body.append("<figure>")
        try:
            body.append(f"<img src='{_image_data(root / figure['path'])}' alt='{_h(figure['path'])}'>")
        except Exception as exc:
            body.append(f"<p>Image preview unavailable: {_h(type(exc).__name__)}</p>")
        body.append(f"<figcaption>Figure {index}. {_h(figure['path'])} · {figure['size_bytes']} bytes · Quality heuristic: {_h(figure['quality_badge'])}</figcaption></figure>")
    body.append("</section><section><h2>Result Tables</h2>")
    if not e["tables"]:
        body.append("<p>No result tables found.</p>")
    for table in e["tables"]:
        body.append(f"<h3>{_h(table['path'])}</h3><p>{table['row_count']} rows{' (partial count)' if not table['row_count_complete'] else ''}; first five rows shown.</p>")
        body.append(_html_table(table["columns"], table["preview"]))
    body.append("</section><section id='repro'><h2>Reproducibility Appendix</h2><p>Input fingerprints are declarations copied from SOP manifests, not recomputed from source data.</p>")
    body.append(_html_table(["Artifact / input", "SHA256", "Provenance"], _repro_rows(e)))
    for manifest in e["manifests"]:
        body.append(f"<details><summary>{_h(manifest['path'])}</summary><pre>{_h(_json(manifest['raw']))}</pre></details>")
    body.append("<h3>Code appendix</h3>")
    if not e["scripts"]:
        body.append("<p>No analysis scripts found.</p>")
    for script in e["scripts"]:
        body.append(f"<details><summary>{_h(script['path'])}{' (truncated preview)' if script['truncated'] else ''}</summary><pre><code>{_h(script['code'])}</code></pre></details>")
    body.append("<p>Collection scope: maximum three directory levels; 16 figures, 12 tables and 12 scripts; generated drafts require author verification.</p>")
    body.extend(f"<p class='warning'>{_h(w)}</p>" for w in e["warnings"])
    body.append("</section>")
    css = """body{max-width:1000px;margin:3rem auto;padding:0 2rem;color:#18232c;background:#fff;font:17px/1.65 Georgia,'Times New Roman',serif}h1{font-size:2.5rem;line-height:1.15}h2{border-top:2px solid #18232c;padding-top:1rem;margin-top:2.5rem}h3,nav,.eyebrow,figcaption{font-family:Arial,sans-serif}.eyebrow{letter-spacing:.16em;font-size:.75rem;color:#536675}nav{padding:1rem 0;border-block:1px solid #aaa;font-size:.9rem}a{color:#155b80}p{white-space:pre-wrap;overflow-wrap:anywhere}figure{margin:2rem 0;break-inside:avoid}img{max-width:100%;height:auto}figcaption{font-size:.85rem;color:#465360}table{border-collapse:collapse;width:100%;font-size:.85rem;border-block:2px solid #263640}th{text-align:left;border-bottom:1px solid #263640}td,th{padding:.5rem;overflow-wrap:anywhere;vertical-align:top}tr:nth-child(even){background:#f5f7f8}.table-wrap{overflow-x:auto}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f5f7f8;padding:1rem;font-size:.8rem}summary{cursor:pointer;padding:.7rem;background:#eef2f5}.warning{color:#7c3900}@page{size:A4;margin:18mm}@media print{body{margin:0;padding:0;font-size:10pt;max-width:none}nav{display:none}section{break-before:page}#summary{break-before:auto}h2,h3{break-after:avoid}thead{display:table-header-group}tr{break-inside:avoid}details{display:block}details>pre{display:block}.table-wrap{overflow:visible}a{color:inherit;text-decoration:none}}"""
    return "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><meta http-equiv='Content-Security-Policy' content=\"default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'\"><title>" + _h(e["title"]) + "</title><style>" + css + "</style></head><body>" + "".join(body) + "</body></html>"


def _render_markdown(e, methods, generated, author):
    parts = [f"# {_md(e['title'])}", f"{_md(author)} · {generated}", "## Executive Summary",
             f"{len(e['figures'])} figures; {len(e['tables'])} tables; {len(e['scripts'])} scripts; {len(e['manifests'])} manifests.",
             "Conversation findings are attributed statements, not independently validated results."]
    for label, key in (("User objectives", "objectives"), ("Assistant quantitative findings", "findings")):
        parts += [f"### {label}"] + ([_md(x) for x in e[key]] or ["None recorded."])
    if e["tasks"]:
        parts += ["### Session task records", _md(_json(e["tasks"]))]
    for key, title in (("methods_en", "Methods (English)"), ("methods_zh", "材料与方法"), ("data_code_availability_en", "Data and Code Availability"), ("data_code_availability_zh", "数据与代码可用性")):
        parts += [f"## {title}", _md(methods[key])]
    parts.append("## Figures")
    if not e["figures"]:
        parts.append("No figures found.")
    for figure in e["figures"]:
        parts.append(f"![{_md(figure['path'])}]({_link(figure['path'])})")
        if figure.get("svg_path"):
            parts.append(f"[Vector SVG]({_link(figure['svg_path'])})")
    parts.append("## Result Tables")
    for table in e["tables"]:
        parts += [f"[{_md(table['path'])}]({_link(table['path'])}) — {table['row_count']} rows" + (" (partial count)" if not table["row_count_complete"] else ""), _md_table(table["columns"], table["preview"])]
    parts += ["## Reproducibility Appendix", "Input fingerprints are manifest declarations, not recomputed input hashes.", _md_table(["Artifact / input", "SHA256", "Provenance"], _repro_rows(e))]
    for manifest in e["manifests"]:
        parts += [f"### {_md(manifest['path'])}", _md(_json(manifest["raw"]))]
    parts.append("## Analysis scripts")
    parts.extend(f"[{_md(s['path'])}]({_link(s['path'])})" for s in e["scripts"])
    if not e["scripts"]:
        parts.append("No analysis scripts found.")
    parts += ["Collection scope: three directory levels; up to 16 figures, 12 tables and 12 scripts."]
    parts.extend(_md(w) for w in e["warnings"])
    return "\n\n".join(parts) + "\n"


def _export_docx(path, e, methods, generated, author, root):
    from docx import Document
    from docx.shared import Inches, Pt
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    # XML 1.0 rejects control characters that can occur in chat or TSV text.
    def clean(value):
        if isinstance(value, str):
            return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", "", value)
        if isinstance(value, dict):
            return {key: clean(item) for key, item in value.items()}
        if isinstance(value, list):
            return [clean(item) for item in value]
        return value
    e, methods, author = clean(e), clean(methods), clean(author)
    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = "Times New Roman", Pt(11)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")
    doc.add_heading(e["title"], 0)
    doc.add_paragraph(f"{author} · {generated}")
    doc.add_heading("Executive Summary", 1)
    doc.add_paragraph(f"{len(e['figures'])} figures, {len(e['tables'])} tables, {len(e['scripts'])} scripts and {len(e['manifests'])} SOP manifests. Conversation findings are unverified attributed statements.")
    for label, key in (("User objectives", "objectives"), ("Assistant quantitative findings", "findings")):
        doc.add_heading(label, 2)
        for text in e[key] or ["None recorded."]:
            doc.add_paragraph(text)
    for key, title in (("methods_en", "Methods (English)"), ("methods_zh", "材料与方法"), ("data_code_availability_en", "Data and Code Availability"), ("data_code_availability_zh", "数据与代码可用性")):
        doc.add_heading(title, 1)
        doc.add_paragraph(methods[key])
    doc.add_heading("Figures", 1)
    if not e["figures"]:
        doc.add_paragraph("No figures found.")
    for figure in e["figures"]:
        try:
            if (root / figure["path"]).stat().st_size > _IMAGE_LIMIT:
                raise ValueError("Image exceeds embedding limit")
            doc.add_picture(str(root / figure["path"]), width=Inches(6.0))
        except Exception:
            doc.add_paragraph("Image could not be embedded; see workspace artifact.")
        doc.add_paragraph(figure["path"], style="Caption")
    def table(columns, rows):
        if not columns:
            return
        item = doc.add_table(rows=1, cols=len(columns))
        item.style = "Normal Table"
        borders = OxmlElement("w:tblBorders")
        for edge in ("top", "bottom"):
            border = OxmlElement("w:" + edge)
            border.set(qn("w:val"), "single")
            border.set(qn("w:sz"), "8")
            borders.append(border)
        item._tbl.tblPr.append(borders)
        for cell, text in zip(item.rows[0].cells, columns):
            cell.text = str(text)
            for run in cell.paragraphs[0].runs:
                run.bold = True
            bottom = OxmlElement("w:tcBorders")
            border = OxmlElement("w:bottom")
            border.set(qn("w:val"), "single")
            bottom.append(border)
            cell._tc.get_or_add_tcPr().append(bottom)
        for row in rows:
            for cell, text in zip(item.add_row().cells, row):
                cell.text = str(text)
    doc.add_heading("Result Tables", 1)
    for result in e["tables"]:
        doc.add_heading(result["path"], 2)
        doc.add_paragraph(f"{result['row_count']} rows; first five rows shown." + (" Row count is partial." if not result["row_count_complete"] else ""))
        table(result["columns"], result["preview"])
    doc.add_heading("Reproducibility Appendix", 1)
    doc.add_paragraph("Input fingerprints are manifest declarations. Script fingerprints cover the file unless labelled preview.")
    table(["Artifact / input", "SHA256", "Provenance"], _repro_rows(e))
    for manifest in e["manifests"]:
        doc.add_heading(manifest["path"], 2)
        doc.add_paragraph(_json(manifest["raw"]))
    if not e["scripts"]:
        doc.add_paragraph("No analysis scripts found.")
    for script in e["scripts"]:
        doc.add_paragraph(script["path"])
    for warning in e["warnings"]:
        doc.add_paragraph(warning)
    doc.save(path)


def export_scientific_report(work_dir: Path, session_title: str, messages: list[dict],
                             tasks: list[dict] | None = None,
                             formats: list[str] | None = None, author_name: str = "",
                             report_slug: str = "") -> dict:
    """Export requested formats to results/; optional DOCX absence is non-fatal."""
    formats = ["html", "markdown", "docx"] if formats is None else list(dict.fromkeys(formats))
    unknown = set(formats) - {"html", "markdown", "docx"}
    if unknown:
        raise ValueError(f"Unsupported report formats: {sorted(unknown)}")
    root = Path(work_dir).resolve()
    output = root / "results"
    if _linked(output):
        raise ValueError("Report results directory must not be a link or junction")
    output.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^\w-]+", "-", report_slug or session_title, flags=re.UNICODE).strip("-_")[:80] or "session"
    evidence = collect_session_evidence(root, session_title, messages, tasks)
    methods = build_methods_draft(evidence)
    generated = datetime.now(timezone.utc).isoformat()
    markdown = _render_markdown(evidence, methods, generated, author_name)
    result = {"ok": True, "title": str(session_title), "generated_at": generated, "files": {},
              "summary": {**{key: len(evidence[key]) for key in ("figures", "tables", "scripts", "manifests")},
                          "detected_packages": evidence["detected_packages"]},
              "methods": {"en": methods["methods_en"], "zh": methods["methods_zh"],
                          "availability_en": methods["data_code_availability_en"], "availability_zh": methods["data_code_availability_zh"]},
              "markdown_preview": markdown[:8000], "warnings": evidence["warnings"]}
    for format_name in formats:
        extension = "md" if format_name == "markdown" else format_name
        path = output / f"bio_report_{slug}.{extension}"
        if path.is_symlink():
            raise ValueError("Report output must not be a symbolic link")
        if format_name == "docx":
            try:
                _export_docx(path, evidence, methods, generated, author_name, root)
            except ImportError:
                result["docx_skipped_reason"] = "python-docx is not installed; install python-docx to export editable Word drafts."
                continue
        else:
            content = _render_html(evidence, methods, generated, author_name, root) if format_name == "html" else markdown
            path.write_text(content, encoding="utf-8")
        result["files"][format_name] = path.relative_to(root).as_posix()
    return result
