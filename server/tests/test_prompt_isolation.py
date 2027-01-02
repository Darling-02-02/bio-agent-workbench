import httpx
from unittest.mock import patch
from app import db, main, seed
from enhancement_support import BackendCase


class PromptIsolationTests(BackendCase):
    async def test_non_admin_crud_and_chat_resolve_only_own_prompts(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://test') as other:
            response = await other.post('/api/auth/register', json={'email':'second@example.test','name':'Second','password':'test-password-123'})
            self.assertEqual(response.status_code, 200)
            self.assertFalse(response.json()['user']['is_admin'])
            mine = (await self.client.get('/api/prompts')).json()['prompts']
            theirs = (await other.get('/api/settings')).json()['prompts']
            self.assertTrue(set(p['id'] for p in mine).isdisjoint(p['id'] for p in theirs))
            prompt = next(p for p in mine if p['scene']=='chat')
            url = '/api/prompts/' + str(prompt['id'])
            self.assertEqual((await self.client.put(url,json={'body':'OWNER_PRIVATE_MARKER'})).status_code,200)
            for prefix in ('/api/prompts/', '/api/admin/prompts/'):
                self.assertEqual((await other.put(prefix+str(prompt['id']),json={'body':'intrusion'})).status_code,404)
            self.assertNotIn('OWNER_PRIVATE_MARKER', str((await other.get('/api/prompts')).json()))
            for client in (self.client, other):
                result=await client.post('/api/prompts',json={'scene':'chat','key':'same-key','body':'custom','label':'Custom'})
                self.assertEqual(result.status_code,200)
            captured=[]
            async def stream(agent,prompt,ws):
                captured.append(prompt)
                yield {'type':'content','data':'verified'}
            with patch.object(main.agents,'stream_agent',stream):
                result=(await self.client.post('/api/chat',json={'session_id':self.sid,'message':'Explain RNA QC','model':'dsh'})).json()
                await main.RUN_TASKS[result['run_id']]
                sid=(await other.post('/api/sessions',json={})).json()['session']['id']
                result=(await other.post('/api/chat',json={'session_id':sid,'message':'Explain RNA QC','model':'dsh'})).json()
                await main.RUN_TASKS[result['run_id']]
            self.assertIn('OWNER_PRIVATE_MARKER',captured[0])
            self.assertNotIn('OWNER_PRIVATE_MARKER',captured[1])

    async def test_legacy_migration_preserves_rows_and_is_idempotent(self):
        self.conn.execute('DROP TABLE prompts')
        self.conn.execute('CREATE TABLE prompts(id INTEGER PRIMARY KEY AUTOINCREMENT,scene TEXT NOT NULL,key TEXT NOT NULL,label TEXT NOT NULL,body TEXT NOT NULL,updated_at TEXT NOT NULL,UNIQUE(scene,key))')
        self.conn.execute("INSERT INTO prompts VALUES(77,'chat','base','Legacy','LEGACY_PRIVATE_BODY',?)",(db.now(),))
        self.conn.commit()
        db.init_db()
        row=self.conn.execute('SELECT * FROM prompts WHERE id=77').fetchone()
        self.assertIsNone(row['user_id'])
        self.assertEqual(row['body'],'LEGACY_PRIVATE_BODY')
        rows=(await self.client.get('/api/prompts')).json()['prompts']
        self.assertEqual(len(rows),len(seed.SEED_PROMPTS))
        self.assertNotIn('LEGACY_PRIVATE_BODY',str(rows))
        db.init_db()
        self.assertEqual(rows,(await self.client.get('/api/prompts')).json()['prompts'])

    async def test_removed_routes_and_no_seeded_activity(self):
        self.assertIn((await self.client.post('/api/auth/demo')).status_code,(404,405))
        self.assertIsNone(self.conn.execute("SELECT id FROM users WHERE email='demo@local'").fetchone())
        for table in ('tasks','bit_ledger'):
            self.assertEqual(self.conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0],0)
