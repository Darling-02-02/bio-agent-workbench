"""Multi-format publication figure exporter (PNG / SVG / PDF / TIFF / EPS / JPG / WebP)."""
from __future__ import annotations

import base64
import io
import re
from pathlib import Path
from PIL import Image

SUPPORTED_FORMATS: dict[str, tuple[str, str]] = {
    "png": ("image/png", ".png"),
    "svg": ("image/svg+xml; charset=utf-8", ".svg"),
    "pdf": ("application/pdf", ".pdf"),
    "tiff": ("image/tiff", ".tiff"),
    "tif": ("image/tiff", ".tiff"),
    "eps": ("application/postscript", ".eps"),
    "jpg": ("image/jpeg", ".jpg"),
    "jpeg": ("image/jpeg", ".jpg"),
    "webp": ("image/webp", ".webp"),
}


def _safe_stem(path: Path) -> str:
    stem = re.sub(r"[^A-Za-z0-9._\-\u4e00-\u9fff]+", "_", path.stem).strip("._")
    return stem or "figure"


def _flatten_rgb(img: Image.Image) -> Image.Image:
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[3])
        return bg
    if img.mode != "RGB":
        return img.convert("RGB")
    return img


def _find_raster_source(src: Path) -> Path:
    if src.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"):
        return src
    for ext in (".png", ".tiff", ".tif", ".jpg", ".jpeg", ".webp"):
        cand = src.with_suffix(ext)
        if cand.is_file():
            return cand
    raise ValueError(f"无法将矢量文件 {src.name} 转为位图格式：未找到同名 PNG 源文件")


def export_figure(src: Path, fmt: str = "png", dpi: int = 300) -> tuple[str, str, bytes]:
    """Convert/export a workspace figure into PNG/SVG/PDF/TIFF/EPS/JPG/WebP.

    Returns (download_filename, media_type, content_bytes).
    """
    fmt_key = (fmt or "png").strip().lower().lstrip(".")
    if fmt_key not in SUPPORTED_FORMATS:
        raise ValueError(f"不支持的导出格式：{fmt}（支持 PNG/SVG/PDF/TIFF/EPS/JPG/WebP）")
    if not src.is_file():
        raise FileNotFoundError(f"图片文件不存在：{src.name}")

    dpi = max(72, min(int(dpi or 300), 600))
    media_type, ext = SUPPORTED_FORMATS[fmt_key]
    out_name = f"{_safe_stem(src)}{ext}"

    # 1. Native vector SVG passthrough when source or sibling .svg exists
    if fmt_key == "svg":
        if src.suffix.lower() == ".svg":
            return out_name, media_type, src.read_bytes()
        sibling_svg = src.with_suffix(".svg")
        if sibling_svg.is_file():
            return out_name, media_type, sibling_svg.read_bytes()
        raster = _find_raster_source(src)
        with Image.open(raster) as img:
            w, h = img.size
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        svg = (
            f'<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">\n'
            f'  <image width="{w}" height="{h}" href="data:image/png;base64,{b64}"/>\n'
            f'</svg>\n'
        )
        return out_name, media_type, svg.encode("utf-8")

    # 2. Native PDF passthrough if sibling .pdf exists
    if fmt_key == "pdf":
        if src.suffix.lower() == ".pdf":
            return out_name, media_type, src.read_bytes()
        sibling_pdf = src.with_suffix(".pdf")
        if sibling_pdf.is_file():
            return out_name, media_type, sibling_pdf.read_bytes()

    raster = _find_raster_source(src)

    # 3. Direct PNG passthrough if already PNG and standard 300 dpi requested
    if fmt_key == "png" and raster.suffix.lower() == ".png" and dpi == 300:
        return out_name, media_type, raster.read_bytes()

    with Image.open(raster) as img:
        buf = io.BytesIO()
        if fmt_key == "png":
            img.save(buf, format="PNG", dpi=(dpi, dpi))
        elif fmt_key in ("jpg", "jpeg"):
            _flatten_rgb(img).save(buf, format="JPEG", quality=95, subsampling=0, dpi=(dpi, dpi))
        elif fmt_key == "webp":
            img.save(buf, format="WEBP", quality=95)
        elif fmt_key in ("tiff", "tif"):
            _flatten_rgb(img).save(buf, format="TIFF", compression="tiff_lzw", dpi=(dpi, dpi))
        elif fmt_key == "pdf":
            _flatten_rgb(img).save(buf, format="PDF", resolution=float(dpi))
        elif fmt_key == "eps":
            _flatten_rgb(img).save(buf, format="EPS")
        else:
            raise ValueError(f"Unsupported format: {fmt_key}")
        return out_name, media_type, buf.getvalue()
