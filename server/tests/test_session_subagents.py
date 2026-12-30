import asyncio
from unittest.mock import patch

from tests.enhancement_support import BackendCase


class PeerSessionSpawnTests(BackendCase):
    async def _wait_chat_done(self, sid: str):
        for _ in range(80):
            st = (await self.client.get(f"/api/chat/state?session_id={sid}")).json()
            if not st["running"]:
                return st
            await asyncio.sleep(0.05)
        self.fail("Chat run did not finish in time")

    async def test_live_spawn_child_session_and_bidirectional_connectivity(self):
        stream_calls = []
        peer_calls = []

        async def fake_stream(agent_id, prompt, cwd):
            stream_calls.append((agent_id, prompt))
            if len(stream_calls) == 1:
                # Current session spawns a real child session on dsh in real time
                yield {
                    "type": "content",
                    "data": '我让 dsh 新开一个连通对话去处理：\n[[SPAWN:{"agent":"dsh","title":"跑火山图脚本","task":"生成火山图脚本并验证输出"}]]',
                }
            elif len(stream_calls) == 2:
                # Parent receives child report and knows child session_id
                self.assertIn("CHILD_DSH_FINISHED", prompt)
                self.assertIn("已派生的子智能体对话", prompt)
                yield {"type": "content", "data": "已收到子对话汇报，任务全部完成。"}
            else:
                # User chats directly inside the child session: child MUST see parent session's history!
                self.assertEqual(agent_id, "dsh")
                self.assertIn("父对话：", prompt)
                self.assertIn("已收到子对话汇报", prompt)
                yield {"type": "content", "data": "子对话已读到父对话上下文，继续导出 SVG。"}

        async def fake_run(agent_id, prompt, cwd, timeout=300):
            peer_calls.append((agent_id, prompt))
            self.assertEqual(agent_id, "dsh")
            self.assertIn("父对话共享上下文", prompt)
            return {"ok": True, "output": "CHILD_DSH_FINISHED: 已生成 results/volcano.png"}

        with patch("app.agents.stream_agent", side_effect=fake_stream), patch("app.agents.run_agent", side_effect=fake_run):
            sr = await self.client.post("/api/chat", json={"session_id": self.sid, "message": "叫 dsh 新开一个对话去跑火山图"})
            self.assertEqual(sr.status_code, 200, sr.text)
            st = await self._wait_chat_done(self.sid)
            self.assertIn("已新建子对话 · 跑火山图脚本（dsh）", st["messages"][-1]["content"])
            self.assertIn("CHILD_DSH_FINISHED", st["messages"][-1]["content"])
            self.assertIn("已收到子对话汇报", st["messages"][-1]["content"])

            # Verify child session appears in /api/sessions with parent_session_id linked!
            slist = (await self.client.get("/api/sessions")).json()["sessions"]
            children = [s for s in slist if s.get("parent_session_id") == self.sid]
            self.assertEqual(len(children), 1)
            child = children[0]
            self.assertEqual(child["title"], "跑火山图脚本")
            self.assertEqual(child["model"], "dsh")

            # Verify child session persisted its own full independent conversation
            cst = (await self.client.get(f"/api/chat/state?session_id={child['id']}")).json()
            self.assertEqual(len(cst["messages"]), 2)
            self.assertIn("CHILD_DSH_FINISHED", cst["messages"][1]["content"])

            # Now chat directly inside the child session -> must read parent session context!
            cr = await self.client.post("/api/chat", json={"session_id": child["id"], "message": "顺便导出 SVG"})
            self.assertEqual(cr.status_code, 200, cr.text)
            cst2 = await self._wait_chat_done(child["id"])
            self.assertIn("子对话已读到父对话上下文", cst2["messages"][-1]["content"])
