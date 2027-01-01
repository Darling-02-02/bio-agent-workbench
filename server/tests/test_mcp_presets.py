import os
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import auth, config, mcp_manager, main


class PresetOfflineTests(unittest.TestCase):
    def setUp(self):
        self.scope = ExitStack()
        self.addCleanup(self.scope.close)
        self.tmp = Path(self.scope.enter_context(tempfile.TemporaryDirectory()))
        self.scope.enter_context(patch.object(config, "DATA_DIR", self.tmp))
        self.scope.enter_context(patch.object(config, "WORKSPACES_DIR", self.tmp / "workspaces"))
        self.scope.enter_context(
            patch.dict(
                os.environ,
                {
                    "YCFS_MCP_CONFIG": str(self.tmp / "mcp-servers.json"),
                    "YCFS_ENABLE_LOCAL_EXECUTION": "0",
                },
            )
        )

    def fake_which(self, available):
        def _which(name):
            return f"/fake/{name}" if name in available else None

        return _which

    def test_scan_reports_runtimes_and_preset_statuses(self):
        mcp_manager.add_external_server(
            {"id": "github", "command": "npx", "args": ["-y", "@modelcontextprotocol/server-github"]}
        )
        with patch.object(mcp_manager.shutil, "which", side_effect=self.fake_which({"npx", "node"})):
            result = mcp_manager.scan_mcp_environment()

        self.assertEqual({p["id"] for p in result["presets"]}, {p["id"] for p in mcp_manager.MCP_PRESETS})
        for key in ("npx", "node", "uvx", "uv", "python"):
            self.assertIn(key, result["runtimes"])
        self.assertTrue(result["runtimes"]["npx"]["available"])
        self.assertTrue(result["runtimes"]["python"]["available"])
        self.assertFalse(result["runtimes"]["uvx"]["available"])

        by_id = {p["id"]: p for p in result["presets"]}
        self.assertEqual(by_id["github"]["status"], "configured")
        self.assertEqual(by_id["filesystem"]["status"], "ready")
        self.assertEqual(by_id["fetch"]["status"], "missing_runtime")
        self.assertIn("docs.astral.sh/uv", by_id["fetch"]["install_url"])
        self.assertIn("nodejs.org", by_id["filesystem"]["install_url"])
        for builtin in ("bio", "bio-tools", "bio-struct"):
            self.assertIn(builtin, result["configured_ids"])
        self.assertIn("github", result["configured_ids"])
        self.assertEqual(result["external_servers"], ["github"])

    def test_install_missing_runtime_is_structured_error(self):
        with patch.object(mcp_manager.shutil, "which", side_effect=self.fake_which(set())):
            result = mcp_manager.install_and_configure_preset("fetch")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "missing_runtime")
        self.assertEqual(result["missing_runtime"], "uvx")
        self.assertIn("docs.astral.sh/uv", result["install_url"])
        self.assertFalse((self.tmp / "mcp-servers.json").exists())

    def test_install_rejects_unknown_preset(self):
        for bad in ("unknown", "../../etc", "filesystem; rm -rf /", ""):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    mcp_manager.install_and_configure_preset(bad)

    def test_install_rejects_bad_overrides(self):
        with patch.object(mcp_manager.shutil, "which", side_effect=self.fake_which({"npx"})):
            with self.assertRaises(ValueError):
                mcp_manager.install_and_configure_preset("filesystem", args_override="@evil")
            with self.assertRaises(ValueError):
                mcp_manager.install_and_configure_preset("filesystem", env_override={"BAD-NAME": "x"})

    def test_install_requires_local_execution(self):
        with patch.object(mcp_manager.shutil, "which", side_effect=self.fake_which({"npx"})):
            result = mcp_manager.install_and_configure_preset("filesystem")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "local_execution_disabled")
        self.assertFalse((self.tmp / "mcp-servers.json").exists())

    def test_install_registers_preset_and_preserves_existing_servers(self):
        mcp_manager.add_external_server({"id": "keep-me", "command": "python", "args": ["-m", "demo"]})
        with patch.object(mcp_manager.shutil, "which", side_effect=self.fake_which({"npx"})), patch.dict(
            os.environ, {"YCFS_ENABLE_LOCAL_EXECUTION": "1"}
        ):
            result = mcp_manager.install_and_configure_preset("filesystem")

        self.assertTrue(result["ok"])
        server = result["server"]
        self.assertEqual(server["id"], "filesystem")
        self.assertEqual(server["command"], "npx")
        self.assertIn("@modelcontextprotocol/server-filesystem", server["args"])
        self.assertIn(str(self.tmp / "workspaces"), server["args"])
        ids = [s["id"] for s in mcp_manager._external_servers()]
        self.assertIn("keep-me", ids)
        self.assertIn("filesystem", ids)

        with patch.object(mcp_manager.shutil, "which", side_effect=self.fake_which({"npx"})):
            scan = mcp_manager.scan_mcp_environment()
        status = next(p["status"] for p in scan["presets"] if p["id"] == "filesystem")
        self.assertEqual(status, "configured")

    def test_install_with_env_override(self):
        with patch.object(mcp_manager.shutil, "which", side_effect=self.fake_which({"npx"})), patch.dict(
            os.environ, {"YCFS_ENABLE_LOCAL_EXECUTION": "1"}
        ):
            result = mcp_manager.install_and_configure_preset(
                "github", env_override={"GITHUB_PERSONAL_ACCESS_TOKEN": "demo-value-123"}
            )
        self.assertTrue(result["ok"])
        self.assertEqual(result["server"]["env"]["GITHUB_PERSONAL_ACCESS_TOKEN"], "demo-value-123")


class PresetApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.scope = ExitStack()
        self.addCleanup(self.scope.close)
        self.tmp = Path(self.scope.enter_context(tempfile.TemporaryDirectory()))
        self.scope.enter_context(patch.object(config, "DATA_DIR", self.tmp))
        self.scope.enter_context(patch.object(config, "WORKSPACES_DIR", self.tmp / "workspaces"))
        self.scope.enter_context(
            patch.dict(
                os.environ,
                {
                    "YCFS_MCP_CONFIG": str(self.tmp / "mcp-servers.json"),
                    "YCFS_ENABLE_LOCAL_EXECUTION": "0",
                },
            )
        )
        main.app.dependency_overrides[auth.current_user] = lambda: {
            "id": 1,
            "email": "preset@example.test",
            "name": "Preset Test",
        }
        self.addCleanup(lambda: main.app.dependency_overrides.pop(auth.current_user, None))
        transport = httpx.ASGITransport(app=main.app, client=("127.0.0.1", 9000))
        self.client = httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1")
        self.addAsyncCleanup(self.client.aclose)

    async def test_presets_and_scan_endpoints(self):
        with patch.object(mcp_manager.shutil, "which", side_effect=lambda name: f"/fake/{name}" if name in {"npx"} else None):
            response = await self.client.get("/api/mcp/presets")
            self.assertEqual(response.status_code, 200)
            data = response.json()
            self.assertTrue(data["ok"])
            self.assertEqual(len(data["presets"]), len(mcp_manager.MCP_PRESETS))
            self.assertIn("npx", data["runtimes"])
            self.assertIn("configured_ids", data)

            scanned = await self.client.post("/api/mcp/scan", json={})
            self.assertEqual(scanned.status_code, 200)
            self.assertTrue(scanned.json()["ok"])
            self.assertEqual(len(scanned.json()["presets"]), len(mcp_manager.MCP_PRESETS))

    async def test_install_endpoint_requires_local_execution(self):
        with patch.object(mcp_manager.shutil, "which", side_effect=lambda name: f"/fake/{name}" if name in {"npx"} else None):
            response = await self.client.post("/api/mcp/presets/filesystem/install", json={})
        self.assertEqual(response.status_code, 403)

    async def test_install_endpoint_registers_and_refreshes(self):
        async with self._client_local_exec():
            with patch.object(
                mcp_manager.shutil, "which", side_effect=lambda name: f"/fake/{name}" if name in {"npx"} else None
            ), patch.object(mcp_manager, "refresh", new=AsyncMock()) as refresh, patch.object(
                mcp_manager, "list_tools", new=AsyncMock(return_value=[])
            ) as list_tools:
                response = await self.client.post("/api/mcp/presets/filesystem/install", json={})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["server"]["id"], "filesystem")
        refresh.assert_awaited_once_with("filesystem")
        list_tools.assert_awaited_once_with("filesystem")
        status = next(p["status"] for p in data["scan"]["presets"] if p["id"] == "filesystem")
        self.assertEqual(status, "configured")

    async def test_install_endpoint_rejects_unknown_preset(self):
        async with self._client_local_exec():
            response = await self.client.post("/api/mcp/presets/not-a-preset/install", json={})
        self.assertEqual(response.status_code, 400)

    def _client_local_exec(self):
        return _LocalEnv()


class _LocalEnv:
    async def __aenter__(self):
        self._patch = patch.dict(os.environ, {"YCFS_ENABLE_LOCAL_EXECUTION": "1"})
        self._patch.start()

    async def __aexit__(self, *exc):
        self._patch.stop()


if __name__ == "__main__":
    unittest.main()
