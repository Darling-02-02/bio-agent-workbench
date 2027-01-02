import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import httpx

from app import config, db, main


class CustomWorkspaceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        scope = ExitStack()
        self.addCleanup(scope.close)
        root = Path(scope.enter_context(tempfile.TemporaryDirectory()))
        for key, path in {
            "DATA_DIR": root, "DB_PATH": root / "test.db",
            "WORKSPACES_DIR": root / "workspaces", "ENVS_DIR": root / "envs",
            "UPLOADS_DIR": root / "uploads",
        }.items():
            scope.enter_context(patch.object(config, key, path))
        self.custom_dir = root / "my_bio_project"
        self.custom_dir.mkdir()
        (self.custom_dir / "counts.tsv").write_text("gene\tlog2FC\nTP53\t2.5\n", encoding="utf-8")
        db.init_db()
        transport = httpx.ASGITransport(app=main.app, client=("127.0.0.1", 9000))
        self.client = httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1")
        self.addAsyncCleanup(self.client.aclose)
        await self.client.post("/api/auth/register", json={"email":"isolated@example.test","name":"Isolated test user","password":"test-password-123"})
        self.sid = (await self.client.post("/api/sessions", json={})).json()["session"]["id"]

    async def test_workspace_requires_gate_and_switches_files_and_coder(self):
        with patch.dict(os.environ, {"YCFS_ENABLE_LOCAL_EXECUTION": "0"}):
            blocked = await self.client.post(f"/api/sessions/{self.sid}/workspace", json={"work_dir": str(self.custom_dir)})
            self.assertEqual(blocked.status_code, 403)
            browse_blocked = await self.client.get("/api/fs/browse", params={"path": str(self.custom_dir)})
            self.assertEqual(browse_blocked.status_code, 403)

        with patch.dict(os.environ, {"YCFS_ENABLE_LOCAL_EXECUTION": "1"}):
            browsed = await self.client.get("/api/fs/browse", params={"path": str(self.custom_dir.parent)})
            self.assertEqual(browsed.status_code, 200)
            self.assertTrue(any(d["name"] == "my_bio_project" for d in browsed.json()["dirs"]))

            mk = await self.client.post("/api/fs/mkdir", json={"parent": str(self.custom_dir), "name": "results"})
            self.assertEqual(mk.status_code, 200)
            self.assertTrue((self.custom_dir / "results").is_dir())

            set_res = await self.client.post(
                f"/api/sessions/{self.sid}/workspace",
                json={"work_dir": str(self.custom_dir), "set_default": True},
            )
            self.assertEqual(set_res.status_code, 200)
            sess = set_res.json()["session"]
            self.assertEqual(Path(sess["work_dir"]).resolve(), self.custom_dir.resolve())
            self.assertEqual(Path(sess["effective_work_dir"]).resolve(), self.custom_dir.resolve())

            files = (await self.client.get("/api/files", params={"session_id": self.sid})).json()
            self.assertTrue(files["is_custom"])
            self.assertTrue(any(f["name"] == "counts.tsv" for f in files["files"]))

            run = (await self.client.post(
                "/api/coder/run",
                json={"session_id": self.sid, "language": "python", "code": "import os; print(os.getcwd())"},
            )).json()
            self.assertTrue(run["ok"])
            self.assertEqual(Path(run["stdout"].strip()).resolve(), self.custom_dir.resolve())

            # New session inherits default workspace
            s2 = (await self.client.post("/api/sessions", json={})).json()["session"]
            self.assertEqual(Path(s2["work_dir"]).resolve(), self.custom_dir.resolve())

            # Reset back to default session workspace
            reset = (await self.client.post(f"/api/sessions/{self.sid}/workspace", json={"work_dir": ""})).json()["session"]
            self.assertEqual(reset["work_dir"], "")

    async def test_workspace_first_creation_and_reuse(self):
        async def create(**payload):
            r = await self.client.post("/api/sessions", json=payload)
            self.assertEqual(r.status_code, 200, r.text)
            return r.json()["session"]

        with patch.dict(os.environ, {"YCFS_ENABLE_LOCAL_EXECUTION": "0"}):
            first = await create(workspace_name="实验一")
            self.assertEqual(Path(first["work_dir"]).name, "实验一")
            (Path(first["work_dir"]) / "shared.txt").write_text("shared")
            other = await create(workspace_session_id=first["id"])
            self.assertNotEqual(first["id"], other["id"])
            self.assertEqual(other["effective_work_dir"], first["work_dir"])
            await self.client.delete("/api/sessions/" + first["id"])
            files = (await self.client.get("/api/files", params={"session_id": other["id"]})).json()["files"]
            self.assertIn("shared.txt", [f["name"] for f in files])
            count = len((await self.client.get("/api/sessions")).json()["sessions"])
            for payload, status in [({"work_dir": str(self.custom_dir)}, 403), ({"workspace_name": "../bad"}, 400),
                                    ({"workspace_name": " "}, 400), ({"workspace_session_id": "missing"}, 404)]:
                self.assertEqual((await self.client.post("/api/sessions", json=payload)).status_code, status)
            self.assertEqual(len((await self.client.get("/api/sessions")).json()["sessions"]), count)
            await self.client.post("/api/auth/register", json={"email":"other@example.test","name":"Other","password":"test-password-123"})
            forbidden = await self.client.post("/api/sessions", json={"workspace_session_id": other["id"]})
            self.assertEqual(forbidden.status_code, 404)
            self.assertNotEqual((await create(workspace_name="实验一"))["work_dir"], other["work_dir"])

        with patch.dict(os.environ, {"YCFS_ENABLE_LOCAL_EXECUTION": "1"}):
            local = await create(work_dir=str(self.custom_dir))
            self.assertEqual(Path(local["work_dir"]), self.custom_dir.resolve())
            self.assertEqual((await create(workspace_session_id=local["id"]))["work_dir"], local["work_dir"])

    async def test_open_explorer_gated_and_safe(self):
        with patch.dict(os.environ, {"YCFS_ENABLE_LOCAL_EXECUTION": "0"}):
            blocked = await self.client.post("/api/fs/open-explorer", json={"session_id": self.sid})
            self.assertEqual(blocked.status_code, 403)

        with patch.dict(os.environ, {"YCFS_ENABLE_LOCAL_EXECUTION": "1"}):
            await self.client.post(f"/api/sessions/{self.sid}/workspace", json={"work_dir": str(self.custom_dir)})
            bad = await self.client.post("/api/fs/open-explorer", json={"session_id": self.sid, "path": "../outside.txt"})
            self.assertEqual(bad.status_code, 400)

            with patch("app.main.subprocess.Popen") as popen:
                ok_dir = await self.client.post("/api/fs/open-explorer", json={"session_id": self.sid})
                self.assertEqual(ok_dir.status_code, 200, ok_dir.text)
                self.assertFalse(ok_dir.json()["is_file"])
                self.assertTrue(popen.called)

                ok_file = await self.client.post(
                    "/api/fs/open-explorer",
                    json={"session_id": self.sid, "path": "counts.tsv", "select": True},
                )
                self.assertEqual(ok_file.status_code, 200, ok_file.text)
                self.assertTrue(ok_file.json()["is_file"])


if __name__ == "__main__":
    unittest.main()
