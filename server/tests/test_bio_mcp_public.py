import unittest
from unittest.mock import AsyncMock, patch

from app import bio_mcp


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FakeClient:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    async def post(self, url, json=None, **kwargs):
        self.calls.append((url, json))
        return FakeResponse(self.payload)


class OpenTargetsToolTests(unittest.IsolatedAsyncioTestCase):
    async def test_search_target_returns_structured_hits(self):
        client = FakeClient(
            {
                "data": {
                    "search": {
                        "total": 71,
                        "hits": [
                            {
                                "id": "ENSG00000141510",
                                "entity": "target",
                                "name": "TP53",
                                "description": "tumor protein p53",
                            }
                        ],
                    }
                }
            }
        )
        with patch.object(bio_mcp, "_http", new=AsyncMock(return_value=client)):
            result = await bio_mcp.tool_opentargets_search({"query": "TP53", "entity": "target", "size": 3})
        self.assertEqual(result["query"], "TP53")
        self.assertEqual(result["entity"], "target")
        self.assertEqual(result["total"], 71)
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["results"][0]["id"], "ENSG00000141510")
        self.assertEqual(result["results"][0]["name"], "TP53")
        self.assertEqual(result["results"][0]["entity"], "target")
        self.assertEqual(result["results"][0]["description"], "tumor protein p53")
        self.assertEqual(result["results"][0]["url"], "https://platform.opentargets.org/target/ENSG00000141510")
        url, body = client.calls[0]
        self.assertEqual(url, bio_mcp.OPEN_TARGETS_API)
        self.assertEqual(body["variables"]["entities"], ["target"])
        self.assertEqual(body["variables"]["page"], {"index": 0, "size": 3})

    async def test_ensembl_id_fetches_associated_diseases(self):
        client = FakeClient(
            {
                "data": {
                    "target": {
                        "id": "ENSG00000141510",
                        "approvedSymbol": "TP53",
                        "approvedName": "tumor protein p53",
                        "functionDescriptions": ["Transcription factor " + "x" * 700],
                        "associatedDiseases": {
                            "count": 42,
                            "rows": [
                                {"disease": {"id": "EFO_0000311", "name": "cancer"}, "score": 0.812345}
                            ],
                        },
                    }
                }
            }
        )
        with patch.object(bio_mcp, "_http", new=AsyncMock(return_value=client)), patch.object(
            bio_mcp, "_opentargets_url", wraps=bio_mcp._opentargets_url
        ):
            result = await bio_mcp.tool_opentargets_search({"query": "ENSG00000141510", "size": 100})
        self.assertTrue(result["found"])
        self.assertEqual(result["id"], "ENSG00000141510")
        self.assertEqual(result["name"], "TP53")
        self.assertEqual(result["total"], 42)
        self.assertLessEqual(len(result["description"]), 601)
        self.assertEqual(result["associated_diseases"][0]["id"], "EFO_0000311")
        self.assertEqual(result["associated_diseases"][0]["score"], 0.8123)
        self.assertEqual(client.calls[0][1]["variables"]["size"], 20)

    async def test_ensembl_id_not_found_and_graphql_errors(self):
        missing = FakeClient({"data": {"target": None}})
        with patch.object(bio_mcp, "_http", new=AsyncMock(return_value=missing)):
            result = await bio_mcp.tool_opentargets_search({"query": "ENSG00000000000"})
        self.assertFalse(result["found"])
        self.assertEqual(result["count"], 0)
        broken = FakeClient({"errors": [{"message": "bad field"}]})
        with patch.object(bio_mcp, "_http", new=AsyncMock(return_value=broken)):
            with self.assertRaisesRegex(RuntimeError, "bad field"):
                await bio_mcp.tool_opentargets_search({"query": "TP53"})

    async def test_validation(self):
        with self.assertRaises(ValueError):
            await bio_mcp.tool_opentargets_search({"query": "TP53", "entity": "gene"})
        with self.assertRaises(ValueError):
            await bio_mcp.tool_opentargets_search({"query": "  "})


class ChemblToolTests(unittest.IsolatedAsyncioTestCase):
    async def test_search_molecule_returns_clean_records(self):
        payload = {
            "page_meta": {"total_count": 188},
            "molecules": [
                {
                    "molecule_chembl_id": "CHEMBL941",
                    "pref_name": "IMATINIB",
                    "max_phase": "4.0",
                    "molecule_type": "Small molecule",
                    "molecule_properties": {"full_molformula": "C29H31N7O"},
                }
            ],
        }
        with patch.object(bio_mcp, "_get_json", new=AsyncMock(return_value=payload)) as get_json:
            result = await bio_mcp.tool_chembl_search({"query": "imatinib", "size": 2})
        self.assertEqual(result["entity"], "molecule")
        self.assertEqual(result["total"], 188)
        self.assertEqual(result["count"], 1)
        row = result["results"][0]
        self.assertEqual(row["chembl_id"], "CHEMBL941")
        self.assertEqual(row["pref_name"], "IMATINIB")
        self.assertEqual(row["max_phase"], "4.0")
        self.assertEqual(row["molecule_type"], "Small molecule")
        self.assertEqual(row["molecular_formula"], "C29H31N7O")
        self.assertEqual(row["url"], "https://www.ebi.ac.uk/chembl/compound_report_card/CHEMBL941/")
        args, kwargs = get_json.call_args
        self.assertEqual(args[0], "https://www.ebi.ac.uk/chembl/api/data/molecule/search.json")
        self.assertEqual(kwargs["params"]["q"], "imatinib")
        self.assertEqual(kwargs["params"]["limit"], 2)

    async def test_search_target_and_clipping(self):
        payload = {
            "page_meta": {"total_count": 26},
            "targets": [
                {
                    "target_chembl_id": "CHEMBL203",
                    "pref_name": "E" * 500,
                    "target_type": "SINGLE PROTEIN",
                    "organism": "Homo sapiens",
                }
            ],
        }
        with patch.object(bio_mcp, "_get_json", new=AsyncMock(return_value=payload)) as get_json:
            result = await bio_mcp.tool_chembl_search({"query": "EGFR", "entity": "target", "size": 1})
        self.assertEqual(result["entity"], "target")
        self.assertEqual(result["total"], 26)
        row = result["results"][0]
        self.assertEqual(row["chembl_id"], "CHEMBL203")
        self.assertEqual(len(row["pref_name"]), 201)
        self.assertEqual(row["target_type"], "SINGLE PROTEIN")
        self.assertEqual(row["organism"], "Homo sapiens")
        self.assertEqual(row["url"], "https://www.ebi.ac.uk/chembl/target_report_card/CHEMBL203/")
        self.assertEqual(
            get_json.call_args.args[0],
            "https://www.ebi.ac.uk/chembl/api/data/target/search.json",
        )

    async def test_validation(self):
        with self.assertRaises(ValueError):
            await bio_mcp.tool_chembl_search({"query": "imatinib", "entity": "assay"})
        with self.assertRaises(ValueError):
            await bio_mcp.tool_chembl_search({"query": ""})


class PublicToolRegistryTests(unittest.IsolatedAsyncioTestCase):
    def test_registry_contains_new_tools_without_duplicates(self):
        names = [t["name"] for t in bio_mcp.TOOLS]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(bio_mcp.TOOL_MAP["opentargets_search"]["handler"], bio_mcp.tool_opentargets_search)
        self.assertEqual(bio_mcp.TOOL_MAP["chembl_search"]["handler"], bio_mcp.tool_chembl_search)
        self.assertIn("alphafold_prediction", names)
        self.assertIn("clinicaltrials_search", names)
        self.assertIn("target", bio_mcp.TOOL_MAP["opentargets_search"]["inputSchema"]["properties"]["entity"]["enum"])

    async def test_initialize_lists_new_sources(self):
        response = await bio_mcp.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        instructions = response["result"]["instructions"]
        self.assertIn("Open Targets", instructions)
        self.assertIn("ChEMBL", instructions)


if __name__ == "__main__":
    unittest.main()
