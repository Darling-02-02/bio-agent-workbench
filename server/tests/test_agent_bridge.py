import os
from unittest.mock import patch, AsyncMock
import httpx
from app import agent_bridge as bridge, agents, bio_tools_mcp, db, main
from tests.enhancement_support import BackendCase


class BridgeTests(BackendCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.token = bridge.get_bridge_token()
        self.client.cookies.clear()
        self.client.headers['X-Bridge-Token'] = self.token
        gate = patch.dict(os.environ, {'YCFS_ENABLE_LOCAL_EXECUTION': '1'})
        gate.start(); self.addCleanup(gate.stop)

    async def test_token_rotation_and_info(self):
        self.assertEqual(len(self.token), 43)
        self.assertEqual(bridge.get_bridge_token(), self.token)
        result = (await self.client.post('/api/bridge/token/rotate')).json()
        self.assertNotEqual(result['token'], self.token)
        self.assertEqual((await self.client.get('/api/bridge/info')).status_code, 401)
        self.client.headers['X-Bridge-Token'] = result['token']
        info = (await self.client.get('/api/bridge/info')).json()
        self.assertEqual(info['token'], result['token'])
        self.assertIn('mcp', info['snippets'])

    async def test_auth_boundaries(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app,client=('192.0.2.5',1)),base_url='http://127.0.0.1',headers={'X-Bridge-Token':self.token}) as remote:
            self.assertEqual((await remote.get('/api/bridge/info')).status_code,403)
        self.client.headers['X-Bridge-Token'] = 'bad'
        self.assertEqual((await self.client.get('/api/bridge/info')).status_code,401)
        self.client.headers.pop('X-Bridge-Token')
        self.client.headers['Authorization'] = 'Bearer ' + self.token
        self.assertEqual((await self.client.get('/api/bridge/info')).status_code,200)
        self.assertEqual((await self.client.get('/api/bridge/info',headers={'Origin':'https://evil.example'})).status_code,403)
        self.client.headers.pop('Authorization')
        await self.client.post("/api/auth/login", json={"email":"isolated@example.test","password":"test-password-123"})
        self.assertEqual((await self.client.get('/api/bridge/info')).status_code,200)

    async def test_personal_session_cannot_read_or_rotate_host_token(self):
        self.client.headers.pop('X-Bridge-Token')
        await self.client.post('/api/auth/login', json={'email':'isolated@example.test','password':'test-password-123'})
        info = await self.client.get('/api/bridge/info')
        self.assertEqual(info.status_code, 200)
        self.assertNotIn(self.token, info.text)
        self.assertEqual(info.json()['snippets'], {})
        denied = await self.client.post('/api/bridge/outbound/spawn', json={'target':'orca:codex','task':'Review'})
        self.assertEqual(denied.status_code, 403)
        self.assertEqual((await self.client.get('/api/bridge/links')).json()['links'], [])
        seen = []
        async def stream(agent, prompt, cwd, extra_env=None):
            seen.append((prompt, extra_env))
            yield {'type':'done','data':{'exit_code':0}}
        with patch.object(agents,'stream_agent',side_effect=stream):
            result = await self.client.post('/api/bridge/outbound/spawn', json={'target':'local:dsh','task':'Review','wait':True})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(seen, [('Review', {})])
        self.assertEqual((await self.client.post('/api/bridge/token/rotate')).status_code, 403)
        self.assertEqual(bridge.get_bridge_token(), self.token)

    async def test_inbound_and_wait(self):
        async def stream(*args):
            yield {'type':'content','data':'Bridge reply'}
            yield {'type':'done','data':{'exit_code':0}}
        with patch.object(agents,'stream_agent',side_effect=stream):
            response = await self.client.post('/api/bridge/sessions',json={'title':'Inbound','caller':'antigravity','prompt':'Hello','wait':True})
            self.assertEqual(response.status_code,200,response.text)
            data = response.json(); sid = data['session']['id']
            self.assertEqual(data['reply'],'Bridge reply')
            self.assertEqual(data['link']['direction'],'inbound')
            self.assertEqual(data['link']['status'],'done')
            ws = main._workspace(sid,conn=self.conn)
            (ws/'results').mkdir(); (ws/'results'/'report.txt').write_text('result')
            detail = (await self.client.get('/api/bridge/sessions/'+sid)).json()
            self.assertEqual(len(detail['messages']),2)
            self.assertEqual(detail['artifacts'][0]['path'],'results/report.txt')
            response = await self.client.post('/api/bridge/sessions/'+sid+'/message',json={'prompt':'Again','wait':True})
            self.assertEqual(response.json()['reply'],'Bridge reply')
            sessions = (await self.client.get('/api/bridge/sessions')).json()['sessions']
            self.assertEqual(next(s for s in sessions if s['id']==sid)['message_count'],4)

    async def test_gate_and_paths(self):
        self.assertEqual((await self.client.post('/api/bridge/sessions',json={'work_dir':'relative'})).status_code,400)
        with patch.dict(os.environ,{'YCFS_ENABLE_LOCAL_EXECUTION':'0'}):
            self.assertEqual((await self.client.post('/api/bridge/sessions',json={'prompt':'execute'})).status_code,403)
            self.assertEqual((await self.client.post('/api/bridge/outbound/spawn',json={'target':'local:codex','task':'execute'})).status_code,403)
            self.assertEqual((await self.client.post('/api/bridge/sessions',json={})).status_code,200)

    async def test_local_spawn_callback(self):
        seen=[]
        async def stream(agent,prompt,cwd,extra_env=None):
            seen.append((prompt,extra_env))
            yield {'type':'content','data':'External complete'}
            yield {'type':'done','data':{'exit_code':0}}
        with patch.object(agents,'stream_agent',side_effect=stream):
            response=await self.client.post('/api/bridge/outbound/spawn',json={'target':'local:codex','task':'Review','session_id':self.sid,'callback_to_session':True,'wait':True})
        self.assertEqual(response.status_code,200,response.text)
        link=response.json()['link']
        self.assertEqual(link['direction'],'outbound'); self.assertEqual(link['status'],'done')
        self.assertIn('External complete',link['output_preview'])
        self.assertNotIn(self.token,link['prompt_preview']); self.assertNotIn(self.token,seen[0][0])
        self.assertEqual(seen[0][1]['BIO_BRIDGE_TOKEN'], self.token)
        detail=(await self.client.get('/api/bridge/sessions/'+self.sid)).json()
        self.assertIn('External complete',detail['messages'][-1]['content'])

    async def test_orca_receipt(self):
        proc=AsyncMock();proc.returncode=0
        proc.communicate.return_value=(b'{"result":{"launch":{"outcome":{"handle":"orca-session"}}}}',b'')
        with patch.object(bridge,'orca_path',return_value='orca'),patch.object(bridge.asyncio,'create_subprocess_exec',return_value=proc) as spawn:
            response=await self.client.post('/api/bridge/outbound/spawn',json={'target':'orca:codex','task':'Review','wait':True})
        link=response.json()['link']
        self.assertEqual(link['peer_ref'],'orca-session');self.assertEqual(link['status'],'running')
        self.assertEqual(spawn.call_args.args[:4],('orca','agent','launch','--agent'))

    async def test_fallback_and_failed_exit(self):
        async def stream(*args,**kwargs):
            yield {'type':'done','data':{'exit_code':2}}
        with patch.object(bridge,'orca_path',return_value=None),patch.object(agents,'stream_agent',side_effect=stream):
            result=await self.client.post('/api/bridge/outbound/spawn',json={'target':'orca:dsh','task':'Review','wait':True})
        self.assertEqual(result.json()['link']['status'],'failed')

    async def test_bridge_out_protocol(self):
        async def stream(*args):
            yield {'type':'content','data':'[[BRIDGE_OUT:{"target":"local:dsh","task":"Review"}]]'}
            yield {'type':'done','data':{'exit_code':0}}
        with patch.object(agents,'stream_agent',side_effect=stream),patch.object(bridge,'spawn_external_session',new=AsyncMock(return_value={'id':'bridge-test','peer_kind':'local:dsh','status':'running'})) as spawn:
            result=await self.client.post('/api/bridge/sessions/'+self.sid+'/message',json={'prompt':'Delegate','wait':True})
        self.assertEqual(result.status_code,200,result.text)
        self.assertIn('bridge-test',result.json()['reply']);spawn.assert_awaited_once()
        self.assertEqual(bridge.parse_bridge_directives('[[BRIDGE_OUT:bad]]'),[])

    async def test_mcp_tools(self):
        self.assertTrue({'workbench_list_sessions','workbench_create_session','workbench_send_message','external_agent_spawn'} <= {t['name'] for t in bio_tools_mcp.TOOLS})
        with patch.object(bio_tools_mcp,'_bridge_request',return_value={'ok':True}) as call:
            bio_tools_mcp.workbench_send_message({'session_id':self.sid,'prompt':'Hi'})
            self.assertTrue(call.call_args.args[1].endswith('/message'))

    async def test_orca_completion_callback(self):
        proc=AsyncMock(); proc.returncode=0
        proc.communicate.return_value=(b'{"result":{"launch":{"outcome":{"handle":"external-handle"}}}}',b'')
        with patch.object(bridge,'orca_path',return_value='orca'),patch.object(bridge.asyncio,'create_subprocess_exec',return_value=proc):
            result=await self.client.post('/api/bridge/outbound/spawn',json={'target':'orca:claude','task':'Review','session_id':self.sid,'wait':True})
        link=result.json()['link']
        response=await self.client.post('/api/bridge/links/'+link['id']+'/callback',json={'summary':'Finished review','status':'done'})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['link']['status'],'done')
        detail=(await self.client.get('/api/bridge/sessions/'+self.sid)).json()
        self.assertIn('Finished review',detail['messages'][-1]['content'])

    async def test_user_isolation_and_primary_admin(self):
        from app import auth
        user=db.create_user(self.conn,'bridge-admin@example.com','Admin','password',is_admin=True)
        response=await self.client.get('/api/bridge/sessions/'+self.sid)
        self.assertEqual(response.status_code,404)
        result=await self.client.post('/api/bridge/sessions',json={'title':'Admin bridge'})
        self.assertEqual(result.status_code,200,result.text)
        sid=result.json()['session']['id']
        self.assertEqual(self.conn.execute('SELECT user_id FROM sessions WHERE id=?',(sid,)).fetchone()['user_id'],user['id'])

    async def test_wait_timeout_does_not_cancel_chat(self):
        import asyncio
        async def stream(*args):
            await asyncio.sleep(1.2)
            yield {'type':'content','data':'Late reply'}
            yield {'type':'done','data':{'exit_code':0}}
        with patch.object(agents,'stream_agent',side_effect=stream):
            response=await self.client.post('/api/bridge/sessions',json={'prompt':'wait','wait':True,'timeout_s':1})
            self.assertTrue(response.json()['timed_out'])
            await main.RUN_TASKS[response.json()['run_id']]
            await asyncio.sleep(0)
            detail=(await self.client.get('/api/bridge/sessions/'+response.json()['session']['id'])).json()
            self.assertEqual(detail['messages'][-1]['content'],'Late reply')
