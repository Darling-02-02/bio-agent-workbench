import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from app import daily_digest as digest, geng_audit, config, db
from app.literature_tools import scheduler_tick
from tests.enhancement_support import BackendCase

PAPER = {'pmid': '123', 'title': 'A <new> method', 'journal': 'Nature', 'authors': 'A & B',
         'year': '2026', 'doi': '10.1/test', 'summary': 'Summary', 'methods': 'Methods',
         'findings': ['Finding'], 'tier': 'CNS', 'url': 'https://pubmed.ncbi.nlm.nih.gov/123/'}


class DigestUnits(unittest.IsolatedAsyncioTestCase):
    def test_vendor_status(self):
        self.assertTrue(geng_audit.geng_status()['available'])
        self.assertTrue(geng_audit.geng_status()['skill_available'])

    def test_query(self):
        self.assertEqual(digest.build_top_pubmed_query(['cns'], ''), '("Nature"[Journal] OR "Science"[Journal] OR "Cell"[Journal])')
        self.assertTrue(digest.build_top_pubmed_query(['cns', 'bioinfo_top'], 'RNA').endswith(' AND (RNA)'))
        with self.assertRaises(ValueError):
            digest.build_top_pubmed_query(['invalid'], '')

    def test_html(self):
        html = digest.render_wechat_mp_html('2026-12-29', [PAPER], 'Daily')
        self.assertNotIn('<style', html)
        self.assertIn('style=', html)
        self.assertIn('A &lt;new&gt; method', html)
        self.assertIn('10.1/test', html)

    async def test_fetch_fallback(self):
        calls = []
        def handler(request):
            calls.append(request)
            if 'esearch' in request.url.path:
                ids = [] if request.url.params['reldate'] == '14' else ['123']
                return httpx.Response(200, json={'esearchresult': {'idlist': ids}})
            return httpx.Response(200, text='<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>123</PMID><Article><ArticleTitle>Title</ArticleTitle><Journal><Title>Nature</Title></Journal></Article></MedlineCitation></PubmedArticle></PubmedArticleSet>')
        original = httpx.AsyncClient
        with patch.object(digest.httpx, 'AsyncClient', side_effect=lambda **kw: original(transport=httpx.MockTransport(handler), **kw)):
            papers = await digest.fetch_top_papers(['cns'], '', 8, 14)
        self.assertEqual(papers[0]['window_days'], 90)
        self.assertEqual(papers[0]['tier'], 'CNS')
        self.assertEqual(len(calls), 3)

    async def test_push_channels(self):
        calls = []
        def handler(request):
            calls.append(request)
            if request.method == 'GET':
                return httpx.Response(200, json={'access_token': 'token'})
            return httpx.Response(200, json={'errcode': 0, 'code': 200, 'media_id': 'draft-id'})
        original = httpx.AsyncClient
        with patch.object(digest.httpx, 'AsyncClient', side_effect=lambda **kw: original(transport=httpx.MockTransport(handler), **kw)):
            self.assertTrue((await digest.push_to_wechat_mp_draft('app', 'secret', 'title', '<p>html</p>', 'digest', 'thumb'))['ok'])
            self.assertTrue((await digest.push_to_webhook('pushplus', 'private-token', 'title', 'md', '<p>html</p>'))['ok'])
            self.assertTrue((await digest.push_to_webhook('feishu', 'https://open.feishu.cn/open-apis/bot/v2/hook/id', 'title', 'md', 'html'))['ok'])
        self.assertEqual(json.loads(calls[1].content)['articles'][0]['thumb_media_id'], 'thumb')
        self.assertEqual(json.loads(calls[2].content)['template'], 'html')
        self.assertEqual(json.loads(calls[3].content)['msg_type'], 'text')
        self.assertFalse((await digest.push_to_wechat_mp_draft('a', 'b', 't', 'h', 'd'))['ok'])

    async def test_ip_whitelist(self):
        original = httpx.AsyncClient
        with patch.object(digest.httpx, 'AsyncClient', side_effect=lambda **kw: original(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={'errcode': 40164})), **kw)):
            result = await digest.push_to_wechat_mp_draft('a', 'b', 't', 'h', 'd', 'thumb')
        self.assertIn('白名单', result['message'])


class GengDigestEndpoints(BackendCase):
    async def test_registered(self):
        row = self.conn.execute("SELECT * FROM skills WHERE name='geng-skills'").fetchone()
        self.assertEqual(row['author'], 'HoneyMeta (MIT)')
        self.assertIn('参考文献', row['description'])

    async def test_real_tex_audit_and_download_guards(self):
        with patch.dict(os.environ, {'YCFS_ENABLE_LOCAL_EXECUTION': '1'}):
            response = await self.client.post('/api/literature/geng/audit', files={'file': ('tiny.tex', b'\\documentclass{article}\n\\begin{document}Hello.\\end{document}')})
            self.assertEqual(response.status_code, 200, response.text)
            data = response.json()
            self.assertEqual(data['exit_code'], 0, data['stderr_tail'])
            self.assertIn('categories', data['summary'])
            run = data['run_id']
            good = await self.client.get(f'/api/literature/geng/runs/{run}/file', params={'name': 'findings.json'})
            self.assertEqual(good.status_code, 200)
            for name in ('../meta.json', '..\\meta.json', 'C:secret'):
                r = await self.client.get(f'/api/literature/geng/runs/{run}/file', params={'name': name})
                self.assertEqual(r.status_code, 400)
            bad = await self.client.post('/api/literature/geng/audit', files={'file': ('bad.exe', b'bad')})
            self.assertEqual(bad.status_code, 400)
            meta_path = config.DATA_DIR / 'geng-runs' / run / 'meta.json'
            meta_path.write_text(json.dumps({'user_id': self.uid + 1}))
            self.assertEqual((await self.client.get(f'/api/literature/geng/runs/{run}/file', params={'name': 'findings.json'})).status_code, 404)

    async def test_json_audit_paths_and_gate(self):
        self.file('tiny.tex', '\\documentclass{article}\nHello')
        with patch.dict(os.environ, {'YCFS_ENABLE_LOCAL_EXECUTION': '1'}):
            r = await self.client.post('/api/literature/geng/audit', json={'session_id': self.sid, 'file_path': '../outside.tex'})
            self.assertEqual(r.status_code, 400)
            r = await self.client.post('/api/literature/geng/audit', json={'session_id': 'missing', 'file_path': 'tiny.tex'})
            self.assertEqual(r.status_code, 404)
        with patch.dict(os.environ, {'YCFS_ENABLE_LOCAL_EXECUTION': '0'}):
            r = await self.client.post('/api/literature/geng/audit', json={})
            self.assertEqual(r.status_code, 403)

    async def test_config_mask_and_preserve(self):
        payload = {'wechat_mp_secret': 'private-secret', 'webhook_target': 'private-target', 'keywords': ''}
        r = await self.client.put('/api/literature/digest/config', json=payload)
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('private-secret', r.text)
        self.assertNotIn('private-target', r.text)
        c = (await self.client.get('/api/literature/digest/config')).json()['config']
        self.assertNotIn('wechat_mp_secret', c)
        self.assertNotIn('webhook_target', c)
        self.assertTrue(c['wechat_mp_secret_set'])
        await self.client.put('/api/literature/digest/config', json={'wechat_mp_secret': '', 'max_items': 3})
        self.assertEqual(self.conn.execute('SELECT wechat_mp_secret FROM daily_digest_configs WHERE user_id=?', (self.uid,)).fetchone()[0], 'private-secret')
        await self.client.put('/api/literature/digest/config', json={'clear_wechat_mp_secret': True})
        self.assertFalse((await self.client.get('/api/literature/digest/config')).json()['config']['wechat_mp_secret_set'])

    async def test_digest_run_push_and_schedule_once(self):
        await self.client.put('/api/literature/digest/config', json={'enabled': True, 'push_time': '00:00', 'auto_push_channel': 'webhook', 'webhook_type': 'pushplus', 'webhook_target': 'token'})
        with patch.object(digest, 'fetch_top_papers', new=AsyncMock(return_value=[PAPER])) as fetch, patch.object(digest, 'push_to_webhook', new=AsyncMock(return_value={'ok': True, 'message': 'sent'})) as push:
            r = await self.client.post('/api/literature/digest/run', json={'push': True})
            self.assertEqual(r.status_code, 200, r.text)
            issue = r.json()['issue']
            self.assertEqual(issue['items'][0]['pmid'], '123')
            self.assertTrue(push.called)
            await scheduler_tick()
            self.assertEqual(fetch.await_count, 1)
            r = await self.client.post(f'/api/literature/digest/issues/{issue["id"]}/push', json={'channel': 'webhook'})
            self.assertTrue(r.json()['ok'])
        r = await self.client.get('/api/literature/digest/issues', params={'issue_id': issue['id']})
        self.assertEqual(r.json()['issue']['id'], issue['id'])
        self.assertEqual((await self.client.get('/api/literature/digest/issues?issue_id=unknown')).status_code, 404)
