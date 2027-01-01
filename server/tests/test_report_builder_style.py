"""Focused layout assertions for the exported HTML scientific report."""
import base64
import json
import re

from app.bio_report_builder import export_scientific_report


def write(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def workspace(root):
    path = root / "results/qc.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aN1sAAAAASUVORK5CYII="))
    write(root, "results/markers.tsv", "gene\tlog2FC\tpvalue\nTP53\t2.4\t0.001\nBRCA1\t-1.7\t0.02\n")
    write(root, "scripts/analyze.py", "import numpy as np\nimport scanpy\n")
    write(root, "results/sop_run_manifest.json", json.dumps({
        "pipeline_id": "singlecell_qc_sop",
        "run_slug": "sop_singlecell_qc_test",
        "status": "complete",
        "parameters": {"min_genes": 50, "max_mt_pct": 20.0, "n_hvg": 200},
        "package_versions": {"python": "3.13.1", "numpy": "2.5.5"},
        "input_files": {"matrix_path": {"path": "counts.tsv", "sha256": "a" * 64}},
        "qc_summary": {
            "n_cells_input": 253,
            "n_cells_passed": 253,
            "cluster_sizes": {"CD4 T": 35, "B": 28, "NK": 35},
            "cell_clusters": {f"cell{index}": "CD4 T" for index in range(60)},
            "pca_explained_variance_pct": [18.6, 14.7],
        },
    }))


def test_html_report_layout_is_publication_ready(tmp_path):
    workspace(tmp_path)
    result = export_scientific_report(tmp_path, "PBMC3k QC", [], report_slug="style", formats=["html"])
    html = (tmp_path / result["files"]["html"]).read_text(encoding="utf-8")

    assert "<header class='cover'>" in html
    assert "class='pill pill-" in html and "class='badge'" in html
    assert "Run · sop_singlecell_qc_test" in html
    assert "class='kpi-grid'" in html and "class='kpi-value'>253<" in html
    assert "class='sec-num'>01<" in html and "class='sec-num'>02<" in html
    assert "<details>" in html and "@media print" in html
    assert "default-src 'none'" in html
    assert "border-top:2px solid var(--navy)" in html
    assert "class='fig-frame'" in html and "<figcaption>" in html
    assert re.search(r"<img src='data:image/png;base64,", html)
    assert "<section id='qc'" in html and "Cluster sizes" in html and "35.7%" in html

    hero = html.split("<section id='summary'", 1)[1].split("</section>", 1)[0]
    assert "cell_clusters" not in hero

    methods = html.split("<section id='methods'", 1)[1].split("</section>", 1)[0]
    assert "<details>" in methods
    for paragraph in re.findall(r"<p(?:\s[^>]*)?>(.*?)</p>", methods, re.S):
        assert "cell_clusters" not in paragraph
    assert "cell_clusters" in methods

    appendix = html.split("<section id='repro'", 1)[1]
    assert "<details>" in appendix and "Run manifest" in appendix
    assert "Declared parameters" in appendix and "Recorded package versions" in appendix
    assert "a" * 64 in appendix


def test_html_report_keeps_escaping_and_csp(tmp_path):
    attack = "<script>alert(1)</script>"
    workspace(tmp_path)
    result = export_scientific_report(
        tmp_path, "Study " + attack, [{"role": "user", "content": attack}],
        tasks=[{"title": attack, "status": "completed"}], report_slug="xss", formats=["html"])
    html = (tmp_path / result["files"]["html"]).read_text(encoding="utf-8")
    assert attack not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "default-src 'none'" in html
