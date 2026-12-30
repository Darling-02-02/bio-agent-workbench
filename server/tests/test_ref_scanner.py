import unittest
from unittest.mock import AsyncMock, patch

from app import ref_scanner
from tests.enhancement_support import BackendCase


class RefScannerUnitTests(unittest.TestCase):
    def test_parse_mixed_dois_pmids_and_bibtex(self):
        raw = "\n".join([
            "[1] Wakefield et al. 1998 doi:10.1016/S0140-6736(97)11096-0.",
            "PMID: 25516281",
            "34265844",
            "https://doi.org/10.1186/s13059-014-0550-8",
            "10.1186/s13059-014-0550-8",  # duplicate should be deduped
        ])
        items = ref_scanner.parse_references(raw)
        self.assertEqual(len(items), 4)
        self.assertEqual(items[0]["doi"], "10.1016/S0140-6736(97)11096-0")
        self.assertEqual(items[1]["pmid"], "25516281")
        self.assertEqual(items[2]["pmid"], "34265844")
        self.assertEqual(items[3]["doi"], "10.1186/s13059-014-0550-8")

        bib = """
@article{love2014deseq2,
  title={Moderated estimation of fold change and dispersion for RNA-seq data with DESeq2},
  author={Love, Michael I and Huber, Wolfgang and Anders, Simon},
  journal={Genome Biology},
  year={2014},
  doi={10.1186/s13059-014-0550-8}
}
"""
        bib_items = ref_scanner.parse_references(bib)
        self.assertEqual(len(bib_items), 1)
        self.assertEqual(bib_items[0]["doi"], "10.1186/s13059-014-0550-8")
        self.assertIn("DESeq2", bib_items[0]["title_hint"])

    def test_evaluate_retracted_and_mismatch_and_tortured_and_blacklist(self):
        # 1. Retracted across OpenAlex + Crossref + PubMed
        res = ref_scanner.evaluate_reference(
            {"raw": "10.1016/S0140-6736(97)11096-0", "doi": "10.1016/S0140-6736(97)11096-0"},
            openalex={"is_retracted": True, "title": "RETRACTED: Ileal-lymphoid-nodular hyperplasia", "publication_year": 1998, "cited_by_count": 2000},
            crossref={"DOI": "10.1016/S0140-6736(97)11096-0", "title": ["RETRACTED: Ileal-lymphoid-nodular hyperplasia"], "updated-by": [{"type": "retraction", "label": "Retraction"}]},
            pubmed_summary={"pubtype": ["Journal Article", "Retracted Publication"]},
        )
        self.assertEqual(res["level"], "red")
        codes = {f["code"] for f in res["flags"]}
        self.assertIn("retracted_openalex", codes)
        self.assertIn("retracted_crossref", codes)
        self.assertIn("retracted_pubmed", codes)

        # 2. AI hallucinated title attached to unrelated real DOI
        mismatch = ref_scanner.evaluate_reference(
            {
                "raw": "Quantum Teleportation of Single Cells in Mars Soil doi:10.1186/s13059-014-0550-8",
                "doi": "10.1186/s13059-014-0550-8",
                "title_hint": "Quantum Teleportation of Single Cells in Mars Soil",
            },
            crossref={"DOI": "10.1186/s13059-014-0550-8", "title": ["Moderated estimation of fold change and dispersion for RNA-seq data with DESeq2"]},
        )
        self.assertEqual(mismatch["level"], "red")
        self.assertIn("title_mismatch", {f["code"] for f in mismatch["flags"]})

        # 3. Tortured phrase + custom journal blacklist + PubPeer comments -> orange
        risky = ref_scanner.evaluate_reference(
            {"raw": "10.1234/fake", "doi": "10.1234/fake"},
            openalex={
                "is_retracted": False,
                "title": "Bosom peril classification using irregular woodland and counterfeit consciousness",
                "publication_year": 2023,
                "primary_location": {"source": {"display_name": "Bioengineered", "issn": ["2165-5979"]}},
            },
            pubpeer_comments=4,
            blacklist=["Bioengineered"],
        )
        self.assertEqual(risky["level"], "orange")
        rcodes = {f["code"] for f in risky["flags"]}
        self.assertIn("tortured_phrase", rcodes)
        self.assertIn("journal_blacklist", rcodes)
        self.assertIn("pubpeer_comments", rcodes)

        # 4. Healthy landmark paper -> green
        ok = ref_scanner.evaluate_reference(
            {"raw": "10.1186/s13059-014-0550-8", "doi": "10.1186/s13059-014-0550-8"},
            openalex={
                "is_retracted": False,
                "title": "Moderated estimation of fold change and dispersion for RNA-seq data with DESeq2",
                "publication_year": 2014,
                "cited_by_count": 60000,
                "primary_location": {"source": {"display_name": "Genome Biology", "issn": ["1474-760X"]}},
            },
            crossref={"DOI": "10.1186/s13059-014-0550-8", "title": ["Moderated estimation of fold change and dispersion for RNA-seq data with DESeq2"]},
            pubpeer_comments=0,
            blacklist=["Bioengineered"],
        )
        self.assertEqual(ok["level"], "green")
        self.assertEqual(ok["flags"], [])


class RefScannerApiTests(BackendCase):
    async def test_blacklist_and_scan_endpoints(self):
        client = self.client
        put_r = await client.put("/api/literature/blacklist", json={"text": "Bioengineered\n2165-5979"})
        self.assertEqual(put_r.status_code, 200)
        self.assertEqual(put_r.json()["count"], 2)

        get_r = await client.get("/api/literature/blacklist")
        self.assertEqual(get_r.status_code, 200)
        self.assertEqual(get_r.json()["entries"], ["Bioengineered", "2165-5979"])

        fake_result = {
            "ok": True,
            "summary": {"total": 1, "red": 1, "orange": 0, "yellow": 0, "green": 0},
            "results": [{"level": "red", "title": "Retracted Demo"}],
            "report_markdown": "# Report",
        }
        with patch("app.ref_scanner.scan_references", new=AsyncMock(return_value=fake_result)) as mock_scan:
            scan_r = await client.post("/api/literature/scan", json={"text": "10.1016/S0140-6736(97)11096-0"})
            self.assertEqual(scan_r.status_code, 200)
            self.assertEqual(scan_r.json()["summary"]["red"], 1)
            self.assertEqual(mock_scan.await_args.kwargs["blacklist"], ["Bioengineered", "2165-5979"])
