"""Route-level checks using disposable accounts, workspaces and local services."""
import io
import os
import zipfile
from unittest.mock import patch

import httpx
from app import main, mcp_manager
from tests.enhancement_support import BackendCase


class ApiSmoke(BackendCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.enterContext(patch.dict(os.environ, {
            "YCFS_ENABLE_LOCAL_EXECUTION": "1",
            "YCFS_DATA_DIR": str(self.root),
            "YCFS_MCP_CONFIG": str(self.root / "servers.json"),
        }))

    async def call(self, method, path, **kwargs):
        r = await self.client.request(method, "/api/" + path, **kwargs)
        self.assertEqual(r.status_code, 200, f"{path}: {r.text[:200]}")
        body = r.json()
        self.assertTrue(body.get("ok", True), path)
        return body

    async def test_session_and_account(self):
        for path in ("agents", "bridge/links", "usage", "sessions/" + self.sid,
                     "literature/geng/status", "admin/prompts"):
            with self.subTest(path=path):
                await self.call("GET", path)
        await self.call("GET", "chat/messages", params={"session_id": self.sid})
        await self.call("POST", "auth/claim-local-admin")
        await self.call("PUT", "settings", json={"default_model": "dsh"})
        p = (await self.call("POST", "admin/prompts", json={"body": "a"}))["prompt"]
        updated = await self.call("PUT", f"admin/prompts/{p['id']}", json={"body": "b"})
        self.assertEqual(updated["prompt"]["body"], "b")
        await self.call("POST", "auth/logout")

    async def test_pet(self):
        await self.call("GET", "pet/status")
        if main._dsh_pet_webm_dir() is None:
            self.enterContext(patch.object(main, "_dsh_pet_webm_dir", return_value=self.root))
            (self.root / main._DSH_PET_WEBM_CLIPS["idle"]).write_bytes(b"test")
        r = await self.client.get("/api/pet/webm/idle")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content)
        self.assertIn("video/webm", r.headers["content-type"])

    async def test_orchestration(self):
        result = dict(agent="dsh", label="DSH", ok=True, output="OK", exit_code=0)
        with patch.object(main.agents, "run_agent", return_value=result) as run:
            for mode in ("parallel", "sequential"):
                r = await self.call("POST", "orchestrate", json={
                    "goal": "test", "agents": ["dsh"], "mode": mode})
                self.assertEqual(r["results"], [result])
            self.assertEqual(run.await_count, 2)
            bad = await self.client.post("/api/orchestrate", json={
                "goal": "test", "agents": ["dsh", "not-an-agent"]})
            self.assertEqual(bad.status_code, 400)
            self.assertEqual(run.await_count, 2)
            run.return_value = dict(result, ok=False, exit_code=1, output="")
            failed = await self.client.post("/api/orchestrate", json={"goal": "test", "agents": ["dsh"]})
            self.assertFalse(failed.json()["ok"])

    async def test_files_and_cells(self):
        params = {"session_id": self.sid}
        cells = [{"source": "1+1", "language": "python"}]
        await self.call("POST", "coder/notebook", json={**params, "cells": cells})
        r = await self.call("GET", "coder/notebook", params=params)
        self.assertEqual(r["cells"], cells)
        f = await self.call("POST", "files/upload", params=params, files={"file": ("a.txt", b"hello")})
        r = await self.client.get("/api/files/download", params={**params, "path": f["file"]["rel_path"]})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, b"hello")

    async def test_skills(self):
        bad = await self.client.post("/api/skills/upload", files={"file": ("bad.zip", b"bad")})
        self.assertEqual(bad.status_code, 400)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("sample/SKILL.md", "# Sample\nTest")
        for upload in (("SKILL.md", b"# Sample\nTest"), ("bundle.zip", buf.getvalue())):
            r = await self.call("POST", "skills/upload", files={"file": upload})
            path = "skills/" + r["created"][0]["id"]
            skill = (await self.call("GET", path))["skill"]
            self.assertEqual(skill["name"], "Sample")
            copy = (await self.call("POST", path + "/fork"))["skill"]
            self.assertNotEqual(copy["id"], skill["id"])
            await self.call("DELETE", path)

    async def test_envs(self):
        r = await self.call("POST", "envs", json={"name": "smoke"})
        await self.call("GET", "envs")
        await self.call("DELETE", "envs/" + r["env"]["id"])
        with patch.object(main.env_doctor, "run_install", return_value=dict(ok=True, command="test")):
            task = await self.call("POST", "envs/install", json={"item_id": "py_numpy"})
        await self.call("DELETE", "tasks/" + task["task_id"])

    async def test_literature(self):
        req = httpx.Request("GET", "https://example.invalid")
        xml = ("<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>1</PMID>"
               "<Article><ArticleTitle>Sample</ArticleTitle></Article>"
               "</MedlineCitation></PubmedArticle></PubmedArticleSet>")
        responses = [httpx.Response(200, request=req, json={"esearchresult": {"idlist": ["1"]}}),
                     httpx.Response(200, request=req, text=xml)]
        with patch.object(httpx.AsyncClient, "get", side_effect=responses):
            r = await self.call("POST", "literature/projects", json={"keywords": ["example"]})
        path = "literature/projects/" + r["project"]["id"]
        await self.call("GET", "literature/projects")
        await self.call("GET", path)
        report = await self.call("GET", "literature/reports/" + r["reports"][0]["id"])
        self.assertEqual(report["report"]["title"], "Sample")
        await self.call("DELETE", path)

    async def test_mcp(self):
        self.addAsyncCleanup(mcp_manager.shutdown)
        await self.call("GET", "mcp/client-configs")
        await self.call("GET", "mcp/bio-tools/config")
        await self.call("PUT", "mcp/bio-tools/config", json={"extra_bio_dirs": []})
        await self.call("POST", "mcp/servers", json={"id": "sample", "command": "unused"})
        await self.call("DELETE", "mcp/servers/sample")
        await self.call("POST", "mcp/refresh")
        servers = (await self.call("GET", "mcp/servers"))["servers"]
        self.assertTrue(servers)
        self.assertEqual([s["id"] for s in servers if s["status"] != "ready"], [])
        self.assertTrue((await self.call("GET", "mcp/tools"))["tools"])

    async def test_ssh(self):
        await self.call("GET", "ssh/env-presets")
        await self.call("GET", "ssh/hosts")
        await self.call("POST", "ssh/parse", json={"command": "ssh test@example.invalid"})
        r = await self.call("POST", "ssh/hosts", json={"host": "example.invalid", "work_dir": "~/tmp"})
        hid = r["host"]["id"]
        path = "ssh/hosts/" + hid
        payload = {"id": hid, "command": "pwd"}
        await self.call("POST", "ssh/provision-env", json={"id": hid, "dry_run": True, "work_dir": "~/tmp"})
        for op in ("test", "probe", "exec"):
            with patch.object(main.ssh_manager, op + "_host", return_value={"ok": True}) as run:
                await self.call("POST", "ssh/" + ("check" if op == "test" else op), json=payload)
                run.assert_awaited_once()
        with patch.object(main.ssh_manager, "list_remote_files", return_value={"ok": True, "files": []}):
            await self.call("GET", path + "/files")
        await self.call("DELETE", path)

    async def test_marketplace_sync(self):
        reply = httpx.Response(200, json={"items": [], "stargazers_count": 42},
                               request=httpx.Request("GET", "https://example.invalid"))
        with patch.object(main.bio_marketplace, "_github_headers", return_value={}), \
                patch.object(httpx.Client, "get", return_value=reply):
            await self.call("POST", "marketplace/discover-github", json={})
            r = await self.call("POST", "marketplace/sync-github-stars", json={})
            self.assertFalse(r["errors"])
