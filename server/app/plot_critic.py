"""Fast, offline publication-figure heuristics (not a semantic figure reviewer).

Public results contain JSON-safe values. Palette shares are percentages of retained
chromatic pixels; fewer than four colors are returned for genuinely sparse palettes.
Thresholds deliberately describe risks, rather than claiming to recognize plot meaning.
"""
from pathlib import Path

import numpy as np
from PIL import Image

__all__ = ["extract_reference_visual_spec", "audit_generated_figure"]


def _hex(rgb):
    return "#" + "".join(f"{int(c):02X}" for c in rgb)


def _rgb(value):
    return np.array([int(value[i:i + 2], 16) for i in (1, 3, 5)], dtype=np.float32)


def _luminance(rgb):
    return np.asarray(rgb, dtype=np.float32) @ np.array([.2126, .7152, .0722], dtype=np.float32)


def _mode(pixels):
    """Exact most frequent RGB, with numeric tie breaking for reproducibility."""
    p = np.asarray(pixels, dtype=np.uint32).reshape(-1, 3)
    packed = (p[:, 0] << 16) | (p[:, 1] << 8) | p[:, 2]
    values, counts = np.unique(packed, return_counts=True)
    value = int(values[np.argmax(counts)])
    return np.array([value >> 16, (value >> 8) & 255, value & 255], dtype=np.uint8)


def _background_mask(array, background):
    return np.max(np.abs(array.astype(np.int16) - background), axis=-1) <= 16


def _palette(array, bg_mask):
    a = array.astype(np.float32)
    spread = np.ptp(a, axis=2)
    saturation = spread / np.maximum(a.max(axis=2), 1)
    # Dark slate text (e.g. #1E293B) is slightly chromatic but is still ink.
    slate_ink = (spread < 40) & (_luminance(a) < 120)
    chromatic = (~bg_mask) & (spread >= 22) & (saturation >= .14) & (~slate_ink)
    pixels = array[chromatic]
    if not len(pixels):
        return [], [], chromatic
    q = pixels.astype(np.uint16) >> 3
    bins = (q[:, 0] << 10) | (q[:, 1] << 5) | q[:, 2]
    counts = np.bincount(bins, minlength=32768)
    order = np.argsort(-counts, kind="stable")
    colors = []
    # Limit candidates to suppress antialias speckles while retaining small series.
    for index in order[:96]:
        if counts[index] < max(2, len(pixels) * .001):
            break
        color = _mode(pixels[bins == index])
        if all(np.linalg.norm(color.astype(float) - c) >= 38 for c in colors):
            colors.append(color.astype(np.float32))
        if len(colors) == 8:
            break
    if not colors:
        return [], [], chromatic
    # Assign every chromatic pixel to its nearest retained exact representative.
    distances = np.stack([np.sum((pixels.astype(np.float32) - c) ** 2, axis=1)
                          for c in colors], axis=1)
    shares = np.bincount(distances.argmin(axis=1), minlength=len(colors)) / len(pixels) * 100
    ranking = np.argsort(-shares, kind="stable")
    hexes = [_hex(colors[i]) for i in ranking]
    entries = [{"hex": _hex(colors[i]), "pixel_share_pct": round(float(shares[i]), 3)}
               for i in ranking]
    return hexes, entries, chromatic


def _panel_count(background_mask, axis):
    """Count substantial pure-background gutters bounded by occupied regions."""
    h, w = background_mask.shape
    interior = background_mask[int(h * .15):max(int(h * .85), int(h * .15) + 1), :] if axis == 0 else background_mask[:, int(w * .15):max(int(w * .85), int(w * .15) + 1)]
    profile = interior.mean(axis=axis)
    n = len(profile)
    occupied = profile < .97
    valley = profile >= .995
    transitions = np.diff(np.r_[False, valley, False].astype(np.int8))
    starts, ends = np.where(transitions == 1)[0], np.where(transitions == -1)[0]
    gutters = 0
    for start, end in zip(starts, ends):
        center = (start + end) / 2
        if not (.15 * n <= center <= .85 * n and end - start >= max(2, n * .015)):
            continue
        if occupied[:start].sum() >= max(2, n * .08) and occupied[end:].sum() >= max(2, n * .08):
            gutters += 1
    return min(4, 1 + gutters)


def _analyze(path):
    with Image.open(path) as source:
        rgb = source.convert("RGB")
        width, height = rgb.size
        # Read actual 2px borders before thumbnailing so thin clipping survives.
        edges = [np.asarray(rgb.crop(box)) for box in
                 [(0, 0, width, min(2, height)), (0, max(0, height - 2), width, height),
                  (0, 0, min(2, width), height), (max(0, width - 2), 0, width, height)]]
        # Nearest sampling keeps original hex values instead of creating filter
        # colors around thin axes, text and categorical fills.
        rgb.thumbnail((600, 600), Image.Resampling.NEAREST)
        array = np.asarray(rgb)
    border = np.concatenate([e.reshape(-1, 3) for e in edges])
    background = _mode(border)
    luminance = float(_luminance(background))
    bg_type = "white" if luminance >= 242 else "dark" if luminance <= 35 else "tinted"
    mask = _background_mask(array, background)
    palette, shares, chromatic = _palette(array, mask)
    neutral_pixels = array[(~mask) & (~chromatic)]
    # Prefer foreground ink over the abundant pale antialiasing of panel edges.
    if len(neutral_pixels):
        foreground = neutral_pixels[_luminance(neutral_pixels) > 130] if bg_type == "dark" else neutral_pixels[_luminance(neutral_pixels) < 130]
        if len(foreground):
            neutral_pixels = foreground
    neutral = _hex(_mode(neutral_pixels)) if len(neutral_pixels) else None
    edge_fractions = [float((~_background_mask(e, background)).mean()) for e in edges]
    a = array.astype(np.float32)
    lum = _luminance(a)
    # Recognize a tinted axes face even when the outer canvas remains white.
    muted = (np.ptp(a, axis=2) < 22) & (lum >= 180) & (lum < 242)
    tinted_fraction = float(muted.mean())
    neutral_ink = (~mask) & (~chromatic) & (lum < 230)
    horizontal = neutral_ink.mean(axis=1)
    vertical = neutral_ink.mean(axis=0)
    heavy_grid = bool((horizontal > .45).sum() >= 5 or (vertical > .45).sum() >= 5)
    spec = {
        "width": width, "height": height, "aspect_ratio": round(width / height, 3),
        "figsize_inches": [7.0, round(7.0 * height / width, 6)], "dpi": 300,
        "background_hex": _hex(background), "background_type": bg_type,
        "palette_hex": palette, "palette_shares": shares, "neutral_ink_hex": neutral,
        "estimated_rows": _panel_count(mask, 1), "estimated_cols": _panel_count(mask, 0),
        "heavy_grid_detected": heavy_grid,
        "style": "tinted_or_heavy_grid" if bg_type == "tinted" or tinted_fraction > .2 or heavy_grid else "clean_dark" if bg_type == "dark" else "clean_white",
    }
    spec["visual_spec_prompt"] = (
        f"绘图硬约束：figsize={tuple(spec['figsize_inches'])} 英寸，dpi=300；"
        f"严格保持参考宽高比 {width}:{height}（{spec['aspect_ratio']}）；"
        f"数据颜色仅使用 {', '.join(palette) or '无彩色数据，保持单色'}；"
        f"背景 {spec['background_hex']}，文字/坐标轴 {neutral or '与背景清晰对比的中性色'}；"
        f"面板布局约 {spec['estimated_rows']}×{spec['estimated_cols']}，保持参考留白及轴线/网格风格"
        f"（{spec['style']}）。禁止默认 viridis/rainbow/jet；仅当参考本身使用时允许。"
        "禁止擅加副标题、页脚、水印或装饰，使用显式 hex 配色及紧凑但不裁切的排版。"
    )
    return spec, array, mask, edge_fractions, tinted_fraction


def extract_reference_visual_spec(image_path: str | Path) -> dict:
    """Extract a deterministic, approximate visual specification; invalid files raise."""
    return _analyze(image_path)[0]


_SIGNATURES = {
    "viridis": [(68, 1, 84), (33, 145, 140), (253, 231, 37)],
    "jet_rainbow": [(255, 0, 0), (0, 255, 255), (0, 0, 255)],
}


def _signatures(array, mask):
    pixels = array[~mask].astype(np.float32)
    if not len(pixels):
        return []
    minimum = max(3, int(array.shape[0] * array.shape[1] * .0002))
    return [name for name, targets in _SIGNATURES.items()
            if all(int((np.sum((pixels - target) ** 2, axis=1) <= 38 ** 2).sum()) >= minimum
                   for target in targets)]


def _layout_similarity(gen, ref):
    def ink(a):
        luminance = _luminance(a)
        return np.asarray(Image.fromarray((255 - luminance).clip(0, 255).astype(np.uint8))
                          .resize((64, 64), Image.Resampling.BOX), dtype=np.float32) / 255
    g, r = ink(gen), ink(ref)
    gg, rr = [a.reshape(4, 16, 4, 16).mean(axis=(1, 3)).ravel() for a in (g, r)]
    denom = float(np.linalg.norm(gg) * np.linalg.norm(rr))
    cosine = float(np.dot(gg, rr) / denom) if denom > 1e-9 else float(np.allclose(gg, rr))
    gc, rc = g.ravel() - g.mean(), r.ravel() - r.mean()
    denom = float(np.linalg.norm(gc) * np.linalg.norm(rc))
    correlation = (float(np.dot(gc, rc) / denom) + 1) / 2 if denom > 1e-9 else float(np.allclose(g, r))
    return round(float(np.clip(.65 * cosine + .35 * correlation, 0, 1) * 100), 2)


def audit_generated_figure(generated_path: str | Path, reference_path: str | Path | None = None) -> dict:
    """Quantitative QA with actionable Chinese revision instructions.

    Similarity uses aspect/palette/layout/cleanliness weights .20/.30/.30/.20.
    Without a reference the score measures cleanliness only. No OCR is performed.
    """
    spec, array, mask, edges, tinted = _analyze(generated_path)
    reference = _analyze(reference_path) if reference_path is not None else None
    ref_spec = reference[0] if reference else None
    issues, patches = [], []

    def issue(severity, code, message, patch):
        issues.append({"severity": severity, "code": code, "message": message})
        patches.append(patch)

    resolution_ok = spec["width"] >= 1000 and spec["height"] >= 600
    if not resolution_ok:
        issue("medium", "low_resolution", "输出分辨率不足 1000×600 像素。", "设置 savefig(dpi=300)，调整 figsize 使宽≥1000、高≥600 像素")
    allows_tint = ref_spec is not None and (ref_spec["background_type"] in ("tinted", "dark") or reference[4] > .2)
    background_ok = bool(allows_tint or (spec["background_type"] == "white" and tinted <= .2))
    if not background_ok:
        bg = ref_spec["background_hex"] if ref_spec else "#FFFFFF"
        issue("medium", "muddy_background", "背景为灰色/有色或暗色，偏离白底出版风格。", f"移除 seaborn 灰底样式，显式设置 figure/axes/savefig facecolor='{bg}'，简化网格")
    signatures = _signatures(array, mask)
    ref_signatures = _signatures(reference[1], reference[2]) if reference else []
    drift_signatures = [s for s in signatures if s not in ref_signatures]
    signature_issue = bool(drift_signatures)
    if signature_issue:
        colors = ', '.join(ref_spec["palette_hex"]) if ref_spec else "明确指定的出版配色"
        issue("high", "viridis_rainbow_drift", "检测到参考未使用的 viridis/rainbow/jet 默认色带。", f"移除默认 cmap='viridis'/'jet'/'rainbow'，显式使用 {colors}")
    clipping = any(edge > .01 for edge in edges)
    if clipping:
        issue("high", "edge_clipping", "超过 1% 的边缘被非背景墨迹触及，存在标签/标题裁切风险。", "增大边缘留白，使用 constrained_layout 或 subplots_adjust，并设置 savefig(bbox_inches='tight', pad_inches=0.12) 后检查裁切")
    whitespace = float(mask.mean())
    if whitespace < .25:
        issue("medium", "overcrowded", "背景留白不足 25%，图像可能过密。", "减少网格及装饰、缩小点/线宽并增加面板间留白，使背景留白≥25%")
    elif whitespace > .94:
        issue("high", "nearly_blank", "背景留白超过 94%，图像可能空白或绘制失败。", "检查输入数据及坐标范围，确认数据系列实际绘制，减少过大空白使留白≤94%")
    cleanliness = max(0, 100 - sum({"low": 5, "medium": 15, "high": 30}[i["severity"]] for i in issues))
    aspect_delta = palette_distance = layout = None
    if reference:
        gen_ar, ref_ar = spec["width"] / spec["height"], ref_spec["width"] / ref_spec["height"]
        aspect_delta = abs(gen_ar - ref_ar) / max(ref_ar, 1e-6)
        gp, rp = spec["palette_hex"], ref_spec["palette_hex"]
        if not rp:
            palette_distance = 0.0 if not gp else 100.0
        elif not gp:
            palette_distance = 100.0
        else:
            distances = [min(float(np.linalg.norm(_rgb(r) - _rgb(g))) for g in gp) for r in rp]
            palette_distance = float(np.mean(distances) / np.sqrt(3 * 255 ** 2) * 100)
        layout = _layout_similarity(array, reference[1])
        if aspect_delta > .15:
            issue("medium", "aspect_ratio_drift", "宽高比相对参考偏差超过 15%。", f"设置 figsize={tuple(ref_spec['figsize_inches'])}，恢复参考宽高比 {ref_spec['aspect_ratio']}")
        if palette_distance > 20:
            issue("high", "palette_drift", "数据配色相对参考发生明显漂移。", f"将所有系列 color/palette 显式改为参考 hex：{', '.join(rp) or '中性单色'}")
        if layout < 70 or (spec["estimated_rows"], spec["estimated_cols"]) != (ref_spec["estimated_rows"], ref_spec["estimated_cols"]):
            issue("medium", "layout_drift", "面板布局或墨迹空间分布偏离参考。", f"调整 subplots 为约 {ref_spec['estimated_rows']}×{ref_spec['estimated_cols']}，对齐面板位置、大小及留白")
        aspect_match = max(0, 100 * (1 - aspect_delta / .5))
        palette_match = max(0, 100 - palette_distance * 2.5)
        score = .2 * aspect_match + .3 * palette_match + .3 * layout + .2 * cleanliness
    else:
        score = float(cleanliness)
    critical = clipping or signature_issue or any(i["code"] == "nearly_blank" for i in issues)
    return {
        "width": spec["width"], "height": spec["height"], "resolution_ok": resolution_ok,
        "background_ok": background_ok, "background_hex": spec["background_hex"],
        "viridis_rainbow_detected": bool(signatures), "palette_signatures": signatures,
        "reference_palette_exception": bool(signatures) and not signature_issue,
        "edge_clipping_risk": clipping, "edge_ink_fractions": dict(zip(("top", "bottom", "left", "right"), edges)),
        "whitespace_ratio": round(whitespace, 4),
        "aspect_ratio_delta": round(aspect_delta, 6) if aspect_delta is not None else None,
        "palette_distance": round(palette_distance, 2) if palette_distance is not None else None,
        "layout_similarity": layout, "similarity_score": round(float(score), 2),
        "passed": bool(score >= 72 and not critical), "issues": issues,
        "revision_prompt": "请修改绘图代码并重新渲染：" + "；".join(patches) + "。" if patches else "检查通过；保持当前 figsize、显式 hex 配色与面板布局。",
    }
