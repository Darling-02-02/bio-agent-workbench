import base64
import builtins
import hashlib
import json
import zipfile

import pytest

from app.bio_report_builder import (
    build_methods_draft, collect_session_evidence, export_scientific_report,
)


def write(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def png(root, name="results/volcano.png"):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        from PIL import Image
        Image.new("RGB", (900, 600), "white").save(path, dpi=(300, 300))
    except ImportError:
        path.write_bytes(base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aN1sAAAAASUVORK5CYII="))
    return path


def workspace(root):
    png(root)
    write(root, "results/volcano.svg", '<svg xmlns="http://www.w3.org/2000/svg" width="900" height="600"><rect width="900" height="600" fill="white"/></svg>')
    write(root, "results/differential.tsv", "gene\tlog2FC\tannotation\nTP53\t2.4\t<script>alert(1)</script>\nBRCA1\t-1.7\tDNA repair\n")
    code = "import numpy as np\nfrom scipy import stats\nimport matplotlib.pyplot as plt\n# import invented_package\nexample = 'import fake_package'\n"
    write(root, "scripts/analyze.py", code)
    fingerprint = "a" * 64
    write(root, "results/rnaseq/sop_run_manifest.json", json.dumps({
        "pipeline_id": "rna_count_qc_v2", "parameters": {"minimum_counts": 10},
        "inputs": [{"path": "data/counts.tsv", "sha256": fingerprint}],
        "qc_summary": {"samples_passed": 6, "status": "complete"},
    }))
    return fingerprint


def test_export_report_end_to_end_with_figures_tables_scripts_and_manifest(tmp_path):
    fingerprint = workspace(tmp_path)
    attack = "<script>alert(1)</script>"
    result = export_scientific_report(
        tmp_path, "RNA-seq " + attack,
        [{"role": "user", "content": "Compare groups " + attack},
         {"role": "assistant", "content": "Retained 6 samples " + attack}],
        tasks=[{"title": attack, "status": "completed"}], author_name="Researcher <A>",
        report_slug="rnaseq",
    )
    assert result["ok"] is True
    assert result["summary"] == {"figures": 1, "tables": 1, "scripts": 1, "manifests": 1,
                                 "detected_packages": ["matplotlib", "numpy", "scipy"]}
    json.dumps(result)
    html = (tmp_path / result["files"]["html"]).read_text(encoding="utf-8")
    assert "data:image/png;base64," in html
    assert attack not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "@media print" in html and "<details>" in html
    assert "default-src 'none'" in html
    assert fingerprint in html and "rna_count_qc_v2" in html
    assert "minimum_counts" in html and "samples_passed" in html
    for language in ("en", "zh"):
        assert "scipy" in result["methods"][language]
        assert "matplotlib" in result["methods"][language]
        assert "invented_package" not in result["methods"][language]
        assert "fake_package" not in result["methods"][language]
        assert "DESeq2" not in result["methods"][language]
        assert "scripts/analyze.py" in result["methods"][language]
        assert "300" in result["methods"][language]
        assert "SVG" in result["methods"][language]
    assert fingerprint in result["methods"]["availability_en"]
    assert "scripts/analyze.py" in result["methods"]["availability_zh"]
    md = (tmp_path / result["files"]["markdown"]).read_text(encoding="utf-8")
    assert "](volcano.png)" in md and "](differential.tsv)" in md
    assert "](../scripts/analyze.py)" in md and "](volcano.svg)" in md
    assert fingerprint in md and attack not in md
    if "docx" in result["files"]:
        path = tmp_path / result["files"]["docx"]
        assert zipfile.is_zipfile(path)
        with zipfile.ZipFile(path) as archive:
            assert "word/document.xml" in archive.namelist()
            assert "[Content_Types].xml" in archive.namelist()
            assert any(name.startswith("word/media/") for name in archive.namelist())
            xml = archive.read("word/document.xml").decode("utf-8")
            assert "scipy" in xml and fingerprint in xml
    else:
        assert "python-docx" in result["docx_skipped_reason"]


def test_empty_workspace_graceful(tmp_path):
    result = export_scientific_report(tmp_path, "Empty study", [], report_slug="empty")
    assert result["ok"]
    assert result["summary"] == {"figures": 0, "tables": 0, "scripts": 0, "manifests": 0, "detected_packages": []}
    assert "No analysis scripts" in result["methods"]["en"]
    assert "No figures" in result["methods"]["en"]
    assert "未发现分析脚本" in result["methods"]["zh"]
    for name in ("numpy", "scipy", "DESeq2", "300 dpi", "p-value"):
        assert name not in result["methods"]["en"]
    assert (tmp_path / result["files"]["html"]).is_file()


def test_docx_dependency_absence_is_nonfatal(tmp_path, monkeypatch):
    original = builtins.__import__
    def without_docx(name, *args, **kwargs):
        if name == "docx" or name.startswith("docx."):
            raise ModuleNotFoundError("No module named docx")
        return original(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", without_docx)
    result = export_scientific_report(tmp_path, "Optional Word", [])
    assert result["ok"] and "docx" not in result["files"]
    assert "python-docx is not installed" in result["docx_skipped_reason"]
    assert set(result["files"]) == {"html", "markdown"}


def test_evidence_depth_limits_previews_imports_and_exact_hashes(tmp_path):
    code = "import numpy, scipy.stats\nfrom matplotlib import pyplot\n# import fake\n"
    script = write(tmp_path, "scripts/nested/run.py", code)
    write(tmp_path, "scripts/nested/run.R", '# library(fake)\nexample <- "library(fake2)"\nlibrary(DESeq2)\nrequire("ggplot2")\n')
    write(tmp_path, "scripts/node_modules/bad.py", "import skipped")
    write(tmp_path, "scripts/a/b/c/deep.py", "import too_deep")
    write(tmp_path, "results/rows.csv", 'gene,value\n"multi\nline",2\n' + "x,3\n" * 10000)
    write(tmp_path, "results/a/b/allowed.tsv", "a\tb\n1\t2\n")
    write(tmp_path, "results/a/b/c/ignored.tsv", "a\nb\n")
    write(tmp_path, "results/a/sop_run_manifest.json", json.dumps({"pipeline": "exact-v1", "params": {"seed": 7}, "input_sha256": {"data/input.csv": "B" * 64}}))
    evidence = collect_session_evidence(tmp_path, "Scope", [])
    assert evidence["detected_packages"] == ["DESeq2", "ggplot2", "matplotlib", "numpy", "scipy"]
    assert len(evidence["tables"]) == 2
    csv_table = next(t for t in evidence["tables"] if t["path"].endswith("rows.csv"))
    assert csv_table["row_count"] == 10001 and len(csv_table["preview"]) == 5
    assert csv_table["preview"][0][0].replace("\r\n", "\n") == "multi\nline"
    py = next(s for s in evidence["scripts"] if s["path"].endswith(".py"))
    assert py["sha256"] == hashlib.sha256(script.read_bytes()).hexdigest()
    assert evidence["manifests"][0]["input_sha256"][0]["sha256"] == "B" * 64
    assert "exact-v1" in build_methods_draft(evidence)["methods_en"]


def test_corrupt_artifacts_and_audit_failures_do_not_break_html(tmp_path, monkeypatch):
    write(tmp_path, "results/bad.png", "not an image")
    write(tmp_path, "results/sop_run_manifest.json", "{bad")
    write(tmp_path, "results/huge.tsv", "a\n" + "x" * (600 * 1024))
    result = export_scientific_report(tmp_path, "Damaged", [], formats=["html"])
    assert result["ok"] and result["warnings"]
    evidence = collect_session_evidence(tmp_path, "Damaged", [])
    assert evidence["tables"][0]["row_count_complete"] is False
    assert "metadata_error" in evidence["figures"][0]
    figure = png(tmp_path, "results/good.png")
    try:
        from app import plot_critic
    except ImportError:
        return
    def fail(*args, **kwargs):
        raise RuntimeError("critic offline")
    monkeypatch.setattr(plot_critic, "audit_generated_figure", fail)
    evidence = collect_session_evidence(tmp_path, "Damaged", [])
    good = next(f for f in evidence["figures"] if f["path"].endswith(figure.name))
    assert good["quality_badge"] == "audit unavailable"


def test_caps_newest_files_and_safe_slug(tmp_path):
    for index in range(20):
        write(tmp_path, f"results/plot_{index:02}.svg", '<svg xmlns="http://www.w3.org/2000/svg"/>')
        write(tmp_path, f"results/table_{index:02}.tsv", "a\nb\n")
        write(tmp_path, f"scripts/script_{index:02}.sh", "echo okay")
    evidence = collect_session_evidence(tmp_path, "Caps", [])
    assert len(evidence["figures"]) == 16
    assert len(evidence["tables"]) == len(evidence["scripts"]) == 12
    result = export_scientific_report(tmp_path, "Caps", [], report_slug="../../<script>/escape", formats=["markdown"])
    path = tmp_path / result["files"]["markdown"]
    assert path.parent == tmp_path / "results"
    assert set(result["files"]) == {"markdown"}
    with pytest.raises(ValueError, match="Unsupported"):
        export_scientific_report(tmp_path, "Caps", [], formats=["pdf"])


def test_svg_active_content_is_removed_before_embedding(tmp_path):
    write(tmp_path, "results/vector.svg", '<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><script>alert(1)</script><image href="https://example.org/pixel"/><rect width="4" height="4" style="fill:url(https://example.org/pixel)"/></svg>')
    result = export_scientific_report(tmp_path, "SVG", [], formats=["html"])
    html = (tmp_path / result["files"]["html"]).read_text(encoding="utf-8")
    payload = html.split("data:image/svg+xml;base64,", 1)[1].split("'", 1)[0]
    svg = base64.b64decode(payload).decode("utf-8")
    assert "alert" not in svg and "https:" not in svg and "onload" not in svg


def test_no_claim_of_300_dpi_without_metadata(tmp_path):
    write(tmp_path, "results/vector.svg", '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="50"/>')
    result = export_scientific_report(tmp_path, "Resolution", [], formats=[])
    assert "300" not in result["methods"]["en"]
    assert "DPI metadata unavailable" in result["methods"]["en"]
    assert result["files"] == {}


def test_docx_handles_control_characters_in_conversation(tmp_path):
    pytest.importorskip("docx")
    result = export_scientific_report(tmp_path, "Study\x00title", [
        {"role": "user", "content": "Goal\x01description"},
        {"role": "assistant", "content": "6 samples\x0bpassed"},
    ], formats=["docx"])
    assert zipfile.is_zipfile(tmp_path / result["files"]["docx"])


def test_linked_artifact_directories_are_excluded(tmp_path):
    real = tmp_path / "outside"
    write(real, "secret.py", "import secret_package")
    try:
        (tmp_path / "scripts").symlink_to(real, target_is_directory=True)
    except OSError:
        pytest.skip("Creating symbolic links requires privileges on this host")
    evidence = collect_session_evidence(tmp_path, "Linked", [])
    assert not evidence["scripts"]
    (tmp_path / "results").symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError, match="link or junction"):
        export_scientific_report(tmp_path, "Linked", [])
