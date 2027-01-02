import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from PIL import Image

from app import config, db, image_export, main, seed


class TestImageExportAndPrompts(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.patches = [
            patch.object(config, "DATA_DIR", root),
            patch.object(config, "DB_PATH", root / "test.db"),
            patch.object(config, "WORKSPACES_DIR", root / "workspaces"),
            patch.object(config, "ENVS_DIR", root / "envs"),
            patch.object(config, "UPLOADS_DIR", root / "uploads"),
        ]
        for p in self.patches:
            p.start()
        db.init_db()
        transport = httpx.ASGITransport(app=main.app, client=("127.0.0.1", 9001))
        self.client = httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1")
        self.addAsyncCleanup(self.client.aclose)
        self.addCleanup(self.tmp.cleanup)
        for p in reversed(self.patches):
            self.addCleanup(p.stop)
        await self.client.post("/api/auth/register", json={"email":"isolated@example.test","name":"Isolated test user","password":"test-password-123"})
        self.sid = (await self.client.post("/api/sessions", json={})).json()["session"]["id"]

    def test_all_seven_export_formats(self):
        ws = main._workspace(self.sid)
        res = ws / "results"
        res.mkdir(parents=True, exist_ok=True)
        png = res / "demo_fig.png"
        Image.new("RGBA", (320, 200), (230, 75, 53, 255)).save(png, format="PNG")
        (res / "demo_fig.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"></svg>', encoding="utf-8")

        for fmt, magic in [
            ("png", b"\x89PNG"),
            ("svg", b"<svg"),
            ("pdf", b"%PDF"),
            ("tiff", b"II*\x00"),
            ("eps", b"%!PS-Adobe"),
            ("jpg", b"\xff\xd8\xff"),
            ("webp", b"RIFF"),
        ]:
            name, mime, data = image_export.export_figure(png, fmt=fmt, dpi=300)
            self.assertTrue(name.endswith(f".{fmt}"))
            self.assertTrue(data.startswith(magic) or magic in data[:32], f"{fmt} magic mismatch")
            self.assertTrue(len(data) > 20)

    async def test_export_image_endpoint_and_traversal_block(self):
        ws = main._workspace(self.sid)
        res = ws / "results"
        res.mkdir(parents=True, exist_ok=True)
        png = res / "volcano.png"
        Image.new("RGB", (240, 160), (60, 84, 136)).save(png, format="PNG")

        for fmt in ("png", "svg", "pdf", "tiff", "eps", "jpg", "webp"):
            r = await self.client.get(
                "/api/files/export-image",
                params={"session_id": self.sid, "path": "results/volcano.png", "fmt": fmt},
            )
            self.assertEqual(r.status_code, 200, fmt)
            self.assertIn("attachment;", r.headers.get("content-disposition", ""))
            self.assertGreater(len(r.content), 20)

        bad = await self.client.get(
            "/api/files/export-image",
            params={"session_id": self.sid, "path": "../../test.db", "fmt": "png"},
        )
        self.assertEqual(bad.status_code, 400)

    def test_thesis_concise_and_ref_prompts(self):
        bodies = "\n".join(p["body"] for p in seed.SEED_PROMPTS)
        self.assertIn("毕业论文", bodies)
        self.assertIn("Visual Spec Lock", bodies)
        self.assertIn("与 REF 基本要求一模一样", bodies)
        self.assertIn("300 dpi PNG + 矢量 SVG", bodies)

    def test_skill_first_sop_enforcement(self):
        bodies = "\n".join(p["body"] for p in seed.SEED_PROMPTS)
        self.assertIn("标准 SOP", bodies)
        self.assertIn("不得擅自跳步", bodies)
        for scene, key in (("chat", "base"), ("chat", "evidence"), ("auto", "base")):
            body = next(p["body"] for p in seed.SEED_PROMPTS if p["scene"] == scene and p["key"] == key)
            self.assertIn("Skill 标准化 SOP 强制遵循", body)
            self.assertIn("不得擅自跳步", body)
        parts = main._skill_prompt_parts([{"name": "demo", "body": "step"}])
        joined = "\n".join(parts)
        self.assertIn("## 已挂载 Skill 标准 SOP（方法与质控约束）", joined)
        self.assertIn("每一步开始前必须询问并等待用户确认", joined)
        self.assertIn("严禁擅自跳步", joined)
        self.assertEqual(main._skill_prompt_parts([]), [])
