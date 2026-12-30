import asyncio
import json
import os
import unittest
from unittest.mock import patch

import httpx
from app import db, enhancements, llm, main, rag_store
from enhancement_support import BackendCase


class EnhancementsTests(BackendCase):
    async def test_preview_save_gate_and_traversal(self):
        for name, content, kind in [('plot.png', b'PNG', 'image'), ('plot.svg', '<svg/>', 'image'),
                                     ('counts.csv', 'gene,value\nTP53,2\n', 'table'), ('counts.tsv', 'gene\tvalue\nTP53\t3\n', 'table'),
                                     ('code.py', 'print(42)', 'text'), ('reads.fa', '>seq\nACGT', 'text'), ('data.bin', b'\x00', 'binary')]:
            self.file(name, content)
            response = await self.client.get('/api/files/preview', params={'session_id': self.sid, 'path': name})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['kind'], kind)
            if kind == 'table':
                self.assertEqual(response.json()['columns'], ['gene', 'value'])
                self.assertEqual(response.json()['rows'][0][0], 'TP53')
        raw = await self.client.get('/api/files/raw', params={'session_id': self.sid, 'path': 'plot.svg'})
        self.assertEqual(raw.headers['content-security-policy'], 'sandbox')
        for path in ('../private', 'a/../../private', str(self.root / 'private'), '..\\private'):
            for endpoint in ('raw', 'preview'):
                self.assertEqual((await self.client.get('/api/files/' + endpoint, params={'session_id': self.sid, 'path': path})).status_code, 400)
        payload = {'session_id': self.sid, 'path': 'scripts/plot.R', 'content': 'plot(1:10)'}
        with patch.dict(os.environ, {'YCFS_ENABLE_LOCAL_EXECUTION': '0'}):
            self.assertEqual((await self.client.post('/api/files/save-text', json=payload)).status_code, 403)
        with patch.dict(os.environ, {'YCFS_ENABLE_LOCAL_EXECUTION': '1'}):
            saved = await self.client.post('/api/files/save-text', json=payload)
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertEqual((self.ws / payload['path']).read_text(), payload['content'])
            self.assertEqual((await self.client.post('/api/files/save-text', json=payload | {'path': '../escape'})).status_code, 400)
        self.file('long.txt', 'x' * 41000)
        self.assertTrue((await self.client.get('/api/files/preview', params={'session_id': self.sid, 'path': 'long.txt'})).json()['truncated'])

    async def test_report_and_pdf_preview(self):
        self.file('results/counts.csv', 'gene,value\nTP53,2')
        ts = db.now()
        self.conn.execute('INSERT INTO messages(session_id,role,content,created_at) VALUES(?,?,?,?)', (self.sid, 'user', '分析差异表达', ts))
        self.conn.execute('INSERT INTO tasks(id,user_id,session_id,name,status,duration,env,started_at) VALUES(?,?,?,?,?,?,?,?)', ('task', self.uid, self.sid, 'DESeq2', 'done', '1s', 'r', ts))
        self.conn.commit()
        result = (await self.client.post(f'/api/sessions/{self.sid}/report', json={'title': '研究报告'})).json()
        self.assertEqual(result['message_count'], 1)
        self.assertEqual(result['task_count'], 1)
        self.assertTrue(result['path'].startswith('reports/report-'))
        self.assertEqual((self.ws / result['path']).read_text(encoding='utf-8'), result['markdown'])
        self.assertIn('DESeq2', result['markdown'])
        self.assertIn('分析差异表达', result['markdown'])
        self.assertIsNone((await self.client.post(f'/api/sessions/{self.sid}/report', json={'save_to_workspace': False})).json()['path'])
        import fitz
        with fitz.open() as pdf:
            pdf.new_page().insert_text((72, 72), 'TP53')
            self.file('paper.pdf', pdf.tobytes())
        preview = (await self.client.get('/api/files/preview', params={'session_id': self.sid, 'path': 'paper.pdf'})).json()
        self.assertEqual(preview['pages'], 1)
        self.assertIn('TP53', preview['content'])

    async def test_chat_history_skills_attachments_rag_and_cli(self):
        skills = [{'name': str(i), 'body': 'x' * 10000} for i in range(8)]
        parts = enhancements.skill_prompt_parts(skills)
        self.assertLessEqual(len('\n\n'.join(parts)), 24000)
        self.assertEqual(parts[0], enhancements.SKILL_SOP_HEADER)
        self.assertIn(enhancements.TRUNCATION, parts[1])
        self.assertLessEqual(len(parts[1].split('\n', 1)[1]), 6000)
        history = [{'role': 'user', 'content': 'first goal'}, {'role': 'assistant', 'content': 'first finding'}, {'role': 'user', 'content': 'continue'}]
        prompt = enhancements.cli_chat_prompt('system', history)
        self.assertIn('first goal', prompt)
        self.assertIn('first finding', prompt)
        self.assertIn('## 当前用户请求\ncontinue', prompt)
        self.file('notes.md', 'attachment marker TP53')
        rag_store.ingest_document(self.conn, self.uid, 'Paper', 'TP53 RAG marker', 'text')
        for message in history[:-1]:
            self.conn.execute('INSERT INTO messages(session_id,role,content,created_at) VALUES(?,?,?,?)', (self.sid, message['role'], message['content'], db.now()))
        self.conn.commit()
        received = []
        async def fake(agent, prompt, ws):
            received.append(prompt)
            yield {'type': 'thinking', 'data': 'provider reasoning'}
            yield {'type': 'content', 'data': 'TP53 conclusion'}
        with patch.object(main.agents, 'stream_agent', fake):
            result = await self.client.post('/api/chat', json={'session_id': self.sid, 'message': 'TP53 continue', 'model': 'dsh', 'attachments': ['notes.md'], 'use_rag': True})
            self.assertEqual(result.status_code, 200, result.text)
            run = result.json()['run_id']
            await main.RUN_TASKS[run]
        for text in ('first goal', 'first finding', 'TP53 continue', 'attachment marker', 'RAG marker'):
            self.assertIn(text, received[0])
        self.assertTrue({'thinking', 'content'}.issubset({e['type'] for e in main.RUNS[run]['events']}))
        row = self.conn.execute('SELECT * FROM messages WHERE id=?', (result.json()['assistant_message_id'],)).fetchone()
        self.assertEqual(row['content'], 'TP53 conclusion')
        self.assertEqual(row['thinking'], 'provider reasoning')
        self.assertEqual((await self.client.post('/api/chat', json={'session_id': self.sid, 'message': 'bad', 'attachments': ['../bad']})).status_code, 400)
        prompts = []
        async def cli(agent, prompt, ws):
            prompts.append(prompt)
            yield {'type': 'content', 'data': 'done'}
        with patch.object(main.agents, 'stream_agent', cli):
            result = (await self.client.post('/api/chat', json={'session_id': self.sid, 'message': 'next', 'model': 'dsh'})).json()
            await main.RUN_TASKS[result['run_id']]
        self.assertIn('first finding', prompts[0])

    async def test_local_agent_only_policy(self):
        previous_runs = set(main.RUN_TASKS)
        pid = 'legacy'
        self.conn.execute('INSERT INTO api_providers(id,user_id,name,base_url,api_key,model,created_at) VALUES(?,?,?,?,?,?,?)', (pid, self.uid, 'Legacy', 'http://localhost/v1', 'secret', 'qwen', db.now()))
        self.conn.commit()
        for method, url in [('get', '/api/providers'), ('post', '/api/providers'), ('delete', '/api/providers/legacy'), ('post', '/api/providers/legacy/test')]:
            response = await getattr(self.client, method)(url)
            self.assertEqual(response.status_code, 410)
            self.assertEqual(response.json()['detail'], llm.LOCAL_AGENT_ONLY_MESSAGE)
        models = (await self.client.get('/api/models')).json()
        self.assertTrue(all(m['id'] in main.agents.agent_ids() for m in models['models']))
        self.assertFalse(models['default'].startswith('api:'))
        for url, payload in [('/api/chat', {'session_id': self.sid, 'message': 'hello', 'model': 'api:legacy'}), ('/api/orchestrate', {'goal': 'hello', 'agents': ['dsh', 'api:legacy']}), ('/api/sessions', {'model': 'api:legacy'}), (f'/api/sessions/{self.sid}/distill-skill', {'mode': 'ai', 'model': 'api:legacy'})]:
            response = await self.client.post(url, json=payload)
            self.assertEqual(response.status_code, 400, response.text)
            self.assertEqual(response.json()['detail'], llm.LOCAL_AGENT_ONLY_MESSAGE)
        self.assertEqual(set(main.RUN_TASKS), previous_runs)
        for payload in ({'model': 'api:legacy'}, {'sub_agents': [{'name': 'API', 'agent_id': 'api:legacy'}]}):
            response = await self.client.patch(f'/api/sessions/{self.sid}', json=payload)
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json()['detail'], llm.LOCAL_AGENT_ONLY_MESSAGE)
        response = await self.client.post('/api/plot/auto-reproduce', json={'agent_id': 'api:legacy'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['detail'], llm.LOCAL_AGENT_ONLY_MESSAGE)
        self.assertEqual(main._parse_session_directives('[[SPAWN:{"agent":"api:legacy","task":"hello"}]]', set(main.agents.agent_ids())), [])
        self.conn.execute('UPDATE sessions SET model=? WHERE id=?', ('api:' + pid, self.sid))
        self.conn.commit()
        response = await self.client.post('/api/chat', json={'session_id': self.sid, 'message': 'legacy'})
        self.assertEqual(response.status_code, 400)
        await main._startup()
        self.assertEqual(self.conn.execute('SELECT model FROM sessions WHERE id=?', (self.sid,)).fetchone()[0], 'dsh')

    async def test_smart_recommendations(self):
        for query, expected in [('单细胞聚类', 'scanpy'), ('RNA-seq 差异表达', 'deseq2'), ('single-cell clustering', 'scanpy')]:
            result = await self.client.post('/api/skills/recommend', json={'query': query, 'limit': 8})
            self.assertEqual(result.status_code, 200)
            self.assertIn(expected, json.dumps(result.json()).lower())
            self.assertGreater(result.json()['skills'][0]['score'], 0)

    async def test_direct_provider_stream_disabled(self):
        with self.assertRaisesRegex(llm.LLMError, llm.LOCAL_AGENT_ONLY_MESSAGE):
            _ = [e async for e in llm.stream_chat_custom([], 'http://localhost/v1', '', 'qwen')]
        with self.assertRaisesRegex(llm.LLMError, llm.LOCAL_AGENT_ONLY_MESSAGE):
            _ = [e async for e in llm.stream_chat([], 'qwen')]
        self.assertEqual(await llm.list_models(), [])

    async def test_user_ownership_custom_workspace_and_context_limits(self):
        custom = self.root / 'custom'
        custom.mkdir()
        (custom / 'custom.txt').write_text('custom workspace data', encoding='utf-8')
        self.conn.execute('UPDATE sessions SET work_dir=? WHERE id=?', (str(custom), self.sid))
        other = self.conn.execute("INSERT INTO users(email,name,password_hash,salt,created_at) VALUES('private@local','other','','',?)", (db.now(),)).lastrowid
        self.conn.execute('INSERT INTO sessions(id,user_id,title,model,created_at,updated_at) VALUES(?,?,?,?,?,?)', ('private-session', other, 'private', 'dsh', db.now(), db.now()))
        self.conn.execute('INSERT INTO api_providers(id,user_id,name,base_url,api_key,model,created_at) VALUES(?,?,?,?,?,?,?)', ('private-provider', other, 'private', 'http://localhost/v1', 'private-key', 'qwen', db.now()))
        self.conn.commit()
        response = await self.client.get('/api/files/preview', params={'session_id': self.sid, 'path': 'custom.txt'})
        self.assertEqual(response.json()['content'], 'custom workspace data')
        for endpoint in ('/api/files/preview', '/api/files/raw'):
            self.assertEqual((await self.client.get(endpoint, params={'session_id': 'private-session', 'path': 'custom.txt'})).status_code, 404)
        self.assertEqual((await self.client.post('/api/sessions/private-session/report', json={})).status_code, 404)
        self.assertEqual((await self.client.post('/api/providers', json={'id': 'private-provider', 'name': 'overwrite'})).status_code, 410)
        self.assertEqual((await self.client.delete('/api/providers/private-provider')).status_code, 410)
        self.assertNotIn('private-key', (await self.client.get('/api/providers')).text)
        self.assertNotIn('private-provider', (await self.client.get('/api/models')).text)
        history = [{'role': 'user', 'content': f'old-{i}-' + 'x' * 4000} for i in range(15)] + [{'role': 'user', 'content': 'current'}]
        prompt = enhancements.cli_chat_prompt('', history)
        context = prompt.split('## 最近对话上下文\n')[1].split('\n\n## 当前用户请求')[0]
        self.assertLessEqual(len(context), 14000)
        self.assertNotIn('old-0-', context)
        self.assertIn('old-14-', context)


if __name__ == '__main__':
    unittest.main()
