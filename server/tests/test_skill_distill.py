import json
from unittest.mock import patch

from tests.enhancement_support import BackendCase


class SkillDistillTests(BackendCase):
    async def test_create_edit_and_user_skills_sorted_first(self):
        # Create custom skill
        r = await self.client.post(
            "/api/skills",
            json={
                "name": "my-deg-sop",
                "category": "转录组与表达",
                "tags": "DESeq2, Volcano",
                "description": "我的差异表达 SOP",
                "body": "# My DEG SOP\n\n1. Run DESeq2\n2. Plot Volcano",
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        sid = r.json()["skill"]["id"]

        # Edit custom skill
        ur = await self.client.put(
            f"/api/skills/{sid}",
            json={"name": "my-deg-sop-v2", "tags": ["DESeq2", "Volcano", "KEGG"], "body": "# V2\nUpdated body"},
        )
        self.assertEqual(ur.status_code, 200, ur.text)
        self.assertEqual(ur.json()["skill"]["name"], "my-deg-sop-v2")
        self.assertIn("KEGG", ur.json()["skill"]["tags"])

        # User skill must appear first in list (builtin ASC)
        lr = await self.client.get("/api/skills")
        self.assertEqual(lr.status_code, 200)
        self.assertEqual(lr.json()["skills"][0]["id"], sid)

    async def test_fast_and_ai_distill_from_session(self):
        # Populate messages, notebook, task, and workspace files in current session
        self.conn.execute(
            "UPDATE sessions SET title=? WHERE id=?",
            ("Bulk RNA-seq 差异与火山图分析", self.sid),
        )
        self.conn.execute(
            "INSERT INTO messages(session_id, role, content, model, created_at) VALUES(?,?,?,?,?)",
            (self.sid, "user", "帮我用 DESeq2 和 Python 画一个差异表达火山图，阈值 |log2FC|>=1 且 padj<=0.05", "dsh", "2026-12-29T10:00:00Z"),
        )
        self.conn.execute(
            "INSERT INTO messages(session_id, role, content, model, created_at) VALUES(?,?,?,?,?)",
            (
                self.sid,
                "assistant",
                "步骤如下：\n1. 过滤低表达基因\n2. 计算 -log10(padj)\n```python\nimport pandas as pd\nimport matplotlib.pyplot as plt\nprint('volcano ready')\n```",
                "dsh",
                "2026-12-29T10:01:00Z",
            ),
        )
        self.conn.execute(
            "INSERT INTO tasks(id,user_id,session_id,name,status,kind,started_at,finished_at,duration,env,log) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            ("task-distill1", self.uid, self.sid, "运行 python 代码", "成功", "code", "2026-12-29T10:02:00Z", "2026-12-29T10:02:02Z", "1.5s", "local", "Saved results/volcano.png"),
        )
        self.conn.commit()
        self.file("uploads/deg_table.tsv", "gene\tlog2FC\tpadj\nTP53\t2.5\t1e-5\n")
        self.file("results/volcano.png", b"\x89PNG\r\n\x1a\n")
        self.file("notebook.json", json.dumps([{"type": "code", "language": "python", "source": "import numpy as np\nprint('nb cell ok')"}]))

        # 1. Fast deterministic distillation
        fr = await self.client.post(f"/api/sessions/{self.sid}/distill-skill", json={"mode": "fast"})
        self.assertEqual(fr.status_code, 200, fr.text)
        fd = fr.json()
        self.assertEqual(fd["used_mode"], "fast")
        self.assertEqual(fd["stats"]["messages"], 2)
        self.assertGreaterEqual(fd["stats"]["code_blocks"], 2)
        self.assertEqual(fd["draft"]["category"], "转录组与表达")
        self.assertIn("uploads/deg_table.tsv", fd["draft"]["body"])
        self.assertIn("volcano ready", fd["draft"]["body"])

        # 2. AI mode with mocked agent JSON response
        async def fake_stream(agent_id, prompt, cwd):
            yield {
                "type": "content",
                "data": json.dumps({
                    "name": "RNA-seq 火山图标准流程",
                    "category": "转录组与表达",
                    "tags": ["RNA-seq", "DESeq2", "Volcano"],
                    "description": "从差异表到出版级 300 dpi 火山图的标准流程",
                    "body": "# RNA-seq 火山图标准流程\n\n## 适用场景\nBulk RNA-seq 差异可视化。",
                }, ensure_ascii=False),
            }

        with patch("app.agents.stream_agent", side_effect=fake_stream):
            ar = await self.client.post(f"/api/sessions/{self.sid}/distill-skill", json={"mode": "ai"})
            self.assertEqual(ar.status_code, 200, ar.text)
            ad = ar.json()
            self.assertEqual(ad["used_mode"], "ai")
            self.assertEqual(ad["draft"]["name"], "RNA-seq 火山图标准流程")
