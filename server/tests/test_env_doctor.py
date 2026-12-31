import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import httpx

from app import config, db, env_doctor, main


class EnvDoctorTests(unittest.IsolatedAsyncioTestCase):
    def test_scan_local_env_reports_cn_mirrors_and_items(self):
        report = env_doctor.scan_local_env("tuna")
        self.assertTrue(report["ok"])
        self.assertEqual(report["mirror"]["id"], "tuna")
        self.assertIn("tsinghua", report["mirror"]["pypi"])
        self.assertGreaterEqual(len(report["mirrors"]), 4)
        self.assertGreaterEqual(report["summary"]["total"], 15)
        ids = {x["id"] for x in report["items"]}
        for required_id in ("python", "py_biopython", "py_pandas", "soft_tbtools", "openssh"):
            self.assertIn(required_id, ids)
        self.assertIn("bioconda:", report["condarc"])
        self.assertIn("tsinghua", report["condarc"])

    def test_resolve_install_command_uses_cn_mirror_and_blocks_unknown(self):
        cmd, label = env_doctor.resolve_install_command("py_biopython", "aliyun")
        self.assertIn("mirrors.aliyun.com", " ".join(cmd))
        self.assertIn("biopython", cmd)
        self.assertIn("阿里云", label)

        cmd_cfg, _ = env_doctor.resolve_install_command("configure_pip_mirror", "ustc")
        self.assertIn("pypi.mirrors.ustc.edu.cn", " ".join(cmd_cfg))

        with self.assertRaises(ValueError):
            env_doctor.resolve_install_command("rm -rf /", "tuna")

    async def test_install_endpoint_respects_execution_gate(self):
        scope = ExitStack()
        self.addCleanup(scope.close)
        root = Path(scope.enter_context(tempfile.TemporaryDirectory()))
        for key, path in {
            "DATA_DIR": root, "DB_PATH": root / "test.db",
            "WORKSPACES_DIR": root / "workspaces", "ENVS_DIR": root / "envs",
            "UPLOADS_DIR": root / "uploads",
        }.items():
            scope.enter_context(patch.object(config, key, path))
        scope.enter_context(patch.dict(os.environ, {"YCFS_ENABLE_LOCAL_EXECUTION": "0"}))
        db.init_db()
        transport = httpx.ASGITransport(app=main.app, client=("127.0.0.1", 9000))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as c:
            await c.post("/api/auth/register", json={"email":"isolated@example.test","name":"Isolated test user","password":"test-password-123"})
            scan = await c.get("/api/envs/scan", params={"mirror": "ustc"})
            self.assertEqual(scan.status_code, 200)
            self.assertEqual(scan.json()["mirror"]["id"], "ustc")
            blocked = await c.post("/api/envs/install", json={"item_id": "py_biopython", "mirror": "tuna"})
            self.assertEqual(blocked.status_code, 403)


if __name__ == "__main__":
    unittest.main()
