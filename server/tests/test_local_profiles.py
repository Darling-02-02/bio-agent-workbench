import os
from pathlib import Path
import sys
from unittest.mock import patch

import httpx
from app import agents, main, agent_registry
from tests.enhancement_support import BackendCase


class LocalProfiles(BackendCase):
    endpoint = "/api/agents/lab-agent"

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.profile = dict(label="Lab", command=sys.executable,
                            args=["-I", "-c", "import sys; print(sys.stdin.buffer.read().decode('utf8'))"], mode="pipe")

    def admin(self):
        self.conn.execute("UPDATE users SET is_admin=1 WHERE id=?", (self.uid,))
        self.conn.commit()

    async def test_isolation(self):
        self.assertEqual((await self.client.put(self.endpoint, json=self.profile)).status_code, 403)
        self.admin()
        for peer, origin in [("192.0.2.5", "http://127.0.0.1"), ("127.0.0.1", "http://localhost:9000")]:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app, client=(peer, 90)),
                                         base_url="http://127.0.0.1", cookies=self.client.cookies,
                                         headers={"Origin": origin}) as c:
                self.assertEqual((await c.put(self.endpoint, json=self.profile)).status_code, 403)
                self.assertEqual((await c.delete(self.endpoint)).status_code, 403)
        self.assertEqual((await self.client.put("/api/agents/dsh", json=self.profile)).status_code, 400)
        for invalid in [dict(mode="shell"), dict(command="no-such-executable-local"),
                        dict(args="--evil"), dict(command="relative/tool")]:
            r = await self.client.put(self.endpoint, json={**self.profile, **invalid})
            self.assertEqual(r.status_code, 400)
        self.assertNotIn("lab-agent", agents.agent_ids())

    async def test_persist_discover_run_and_remove(self):
        self.admin()
        r = await self.client.put(self.endpoint, json=self.profile)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue((self.root / "local-agents.json").is_file())
        info = (await self.client.get("/api/agents?refresh=true&manage=true")).json()
        self.assertTrue(info["can_manage"])
        self.assertIn("lab-agent", info["profiles"])
        models = (await self.client.get("/api/models")).json()["models"]
        self.assertTrue(any(m["id"] == "lab-agent" and m["available"] for m in models))
        self.assertNotIn("profiles", (await self.client.get("/api/agents")).json())
        team = await self.client.post("/api/teams", json={"master": {"name": "lead", "agent_id": "lab-agent"}})
        self.assertEqual(team.status_code, 200, team.text)
        text = 'alpha & "beta"\nsecond line'
        r = await self.client.post("/api/orchestrate", json={"goal": text, "agents": ["lab-agent"]})
        self.assertTrue(r.json()["ok"], r.text)
        self.assertEqual(r.json()["results"][0]["output"].replace("\r\n", "\n").strip(), text)
        for mode in ("dash", "argument"):
            profile = dict(self.profile, mode=mode, args=["-I", "-c", "import sys; print(sys.argv[-1])"])
            self.assertEqual((await self.client.put(self.endpoint, json=profile)).status_code, 200)
            result = await agents.run_agent("lab-agent", text, self.ws, timeout=10)
            self.assertTrue(result["ok"])
            self.assertEqual(result["output"].replace("\r\n", "\n").strip(), "-" if mode == "dash" else text)
        self.assertEqual((await self.client.delete(self.endpoint)).status_code, 200)
        self.assertNotIn("lab-agent", agents.agent_ids())
        r = await self.client.post("/api/chat", json={"session_id": self.sid, "model": "lab-agent", "message": "hello"})
        self.assertEqual(r.status_code, 400)

    async def test_unknown_program_is_only_suggested(self):
        name = "lab-agent.exe" if os.name == "nt" else "lab-agent"
        marker = self.root / name
        marker.write_bytes(b"not a program")
        marker.chmod(0o755)
        with patch.dict(os.environ, {"YCFS_AGENT_SEARCH_DIRS": str(self.root)}):
            self.addCleanup(agents.refresh_discovery)
            agents.refresh_discovery()
            self.assertIn("lab-agent", agent_registry.candidates(agents._search_path(), set()))
            self.assertNotIn("lab-agent", agents.agent_ids())
