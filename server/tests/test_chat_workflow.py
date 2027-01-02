import asyncio
import json
import os
import sys
import unittest
from unittest.mock import patch

from app import agents, main, chat_workflow
from app.agent_events import EventDecoder
from enhancement_support import BackendCase


class EventTests(unittest.TestCase):
    def test_claude_retry_only_exposes_progress(self):
        decoder = EventDecoder('claude')
        event = {'type': 'system', 'subtype': 'api_retry', 'error': 'PRIVATE'}
        self.assertEqual(decoder.decode(json.dumps(event)),
                         [{'type': 'progress', 'data': 'Claude 正在重试请求。\n'}])

    def test_codex_reconnect_can_recover_but_failure_is_terminal(self):
        decoder = EventDecoder('codex')
        for attempt in range(1, 5):
            event = {'type': 'error', 'message': f'Reconnecting... {attempt}/5 PRIVATE'}
            retry = decoder.decode(json.dumps(event))
            self.assertEqual(retry[0]['type'], 'progress')
            self.assertNotIn('PRIVATE', str(retry))
        reply = {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'WB_OK'}}
        self.assertEqual(decoder.decode(json.dumps(reply)), [{'type': 'content', 'data': 'WB_OK'}])
        self.assertEqual(decoder.decode('{"type":"turn.completed"}'), [])
        for typ in ('turn.failed', 'error'):
            self.assertEqual(decoder.decode(json.dumps({'type': typ}))[0]['type'], 'error')

    def test_reasoning_and_tool_inputs_are_not_projected(self):
        d = EventDecoder('dsh')
        self.assertEqual(d.decode(json.dumps({'type': 'thinking', 'text': 'PRIVATE'})), [])
        self.assertEqual(d.decode(json.dumps({'type': 'text', 'text': '公开回复'}))[0]['data'], '公开回复')
        self.assertEqual(d.decode(json.dumps({'type': 'final', 'text': '公开回复'})), [])
        self.assertNotIn('SECRET', str(d.decode(json.dumps({'type': 'tool_call', 'input': 'SECRET'}))))

    def test_claude_partial_text_and_final_are_not_duplicated(self):
        d = EventDecoder('claude')
        self.assertEqual(d.decode(json.dumps({'type': 'stream_event', 'event': {'type': 'content_block_delta', 'delta': {'type': 'thinking_delta', 'thinking': 'PRIVATE'}}})), [])
        out = d.decode(json.dumps({'type': 'stream_event', 'event': {'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': '你好'}}}))
        self.assertEqual(out[0]['data'], '你好')
        self.assertEqual(d.decode(json.dumps({'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': '你好'}]}})), [])
        self.assertEqual(d.decode(json.dumps({'type': 'result', 'result': '你好'})), [])

    def test_codex_snapshot_deduplication_and_reasoning(self):
        d = EventDecoder('codex')
        def event(typ, text):
            return json.dumps({'type': typ, 'item': {'type': 'agent_message', 'id': 'a', 'text': text}})
        self.assertEqual(d.decode(event('item.updated', 'hello'))[0]['data'], 'hello')
        self.assertEqual(d.decode(event('item.completed', 'hello world'))[0]['data'], ' world')
        self.assertEqual(d.decode(json.dumps({'type': 'item.completed', 'item': {'type': 'reasoning', 'text': 'PRIVATE'}})), [])


class PipeTests(unittest.IsolatedAsyncioTestCase):
    async def test_text_reaches_consumer_before_newline_or_process_exit(self):
        import tempfile
        from pathlib import Path
        script = "import sys,time;sys.stdout.buffer.write(bytes([228]));sys.stdout.flush();time.sleep(.05);sys.stdout.buffer.write(bytes([189,160,229,165,189]));sys.stdout.flush();time.sleep(1)"
        with tempfile.TemporaryDirectory() as tmp, patch.object(agents, '_command', return_value=[sys.executable, '-u', '-c', script]), patch.object(agents, '_env_for', return_value=os.environ.copy()):
            stream = agents.stream_agent('aider', '', Path(tmp))
            first = await asyncio.wait_for(anext(stream), timeout=3)
            self.assertEqual(first, {'type': 'content', 'data': '你好'})
            await stream.aclose()


class WorkflowTests(BackendCase):
    async def test_greeting_is_brief_and_next_task_still_uses_sop(self):
        await self.client.patch('/api/sessions/'+self.sid, json={'sop_id':'singlecell_qc_sop'})
        async def stream(agent, prompt, ws):
            yield {'type':'content', 'data':'当前数据是什么格式？'}

        with patch.object(agents, 'stream_agent', side_effect=stream) as cli:
            for message in ('你好！', '嗨，你能做些什么？', '介绍一下你的功能', '我还没想好', 'Hello'):
                run = (await self.client.post('/api/chat', json={'session_id':self.sid, 'message':message})).json()
                await main.RUN_TASKS[run['run_id']]
                events = main.RUNS[run['run_id']]['events']
                reply = ''.join(e['data'] for e in events if e['type']=='content')
                self.assertIn('肥鱼科研助手', reply)
                self.assertNotRegex(reply, r'[？?]|请选择|[A-D]\. |下一步')
                self.assertLess(len(reply), 100)
                self.assertNotIn('progress', [e['type'] for e in events])
                self.assertEqual(events[-1]['data']['status'], 'done')
                row = self.conn.execute('SELECT content,thinking,model FROM messages WHERE id=?', (run['assistant_message_id'],)).fetchone()
                self.assertEqual((row['content'],row['thinking'],row['model']), (reply,'',None))
            cli.assert_not_called()
            self.file('counts.tsv', 'gene\tcell1\nA\t3')
            for message, files in [('你好，帮我分析单细胞数据', []), ('什么是质控？', []), ('继续', []), ('你好', ['counts.tsv'])]:
                run = (await self.client.post('/api/chat', json={'session_id':self.sid, 'message':message, 'attachments':files})).json()
                await main.RUN_TASKS[run['run_id']]
            self.assertEqual(cli.call_count, 4)
            self.assertIn('singlecell_qc_sop', cli.call_args.args[1])
            self.assertIn('肥鱼科研助手', cli.call_args.args[1])

    async def test_sop_is_validated_owned_persistent_and_injected_each_turn(self):
        sop_id = 'singlecell_qc_sop'
        self.assertEqual((await self.client.patch('/api/sessions/'+self.sid, json={'sop_id':'bad'})).status_code, 400)
        self.assertEqual((await self.client.patch('/api/sessions/'+self.sid, json={'sop_id':sop_id})).status_code, 200)
        captured = []
        async def stream(agent, prompt, ws):
            captured.append(prompt)
            yield {'type': 'thinking', 'data': 'PRIVATE_REASONING'}
            yield {'type': 'progress', 'data': '已检查输入。\n'}
            yield {'type': 'content', 'data': '下一步是否继续？'}
        with patch.object(agents, 'stream_agent', stream):
            for message in ('开始单细胞流程', '继续'):
                run = (await self.client.post('/api/chat', json={'session_id': self.sid, 'message': message})).json()
                await main.RUN_TASKS[run['run_id']]
                self.assertNotIn('PRIVATE_REASONING', str(main.RUNS[run['run_id']]['events']))
        for prompt in captured:
            self.assertIn('生信工作流外层契约', prompt)
            self.assertIn(sop_id, prompt)
            self.assertIn('确认只授权当前', prompt)
        state = (await self.client.get('/api/chat/state', params={'session_id':self.sid})).json()
        self.assertEqual(state['session']['sop_id'], sop_id)
        self.assertIn('已检查输入', state['messages'][-1]['thinking'])
        self.assertNotIn('PRIVATE_REASONING', str(state['messages']))
        import httpx
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://test') as other:
            await other.post('/api/auth/register', json={'email':'workflow-other@example.test','name':'Other','password':'password-123'})
            self.assertEqual((await other.patch('/api/sessions/'+self.sid, json={'sop_id':''})).status_code, 404)
            sid = (await other.post('/api/sessions', json={})).json()['session']['id']
            self.assertEqual((await other.get('/api/chat/state', params={'session_id':sid})).json()['session']['sop_id'], '')
        await self.client.patch('/api/sessions/'+self.sid, json={'sop_id':''})
        self.assertEqual(self.conn.execute('SELECT sop_id FROM sessions WHERE id=?',(self.sid,)).fetchone()[0], '')

    def test_skill_and_auto_contracts(self):
        text = chat_workflow.prompt(skills=['RNA QC'])
        self.assertIn('RNA QC', text)
        self.assertIn('每个步骤前', text)
        self.assertIn('用户已主动开启自动执行', chat_workflow.prompt(auto=True))
