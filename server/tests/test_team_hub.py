import asyncio
import json
from unittest.mock import patch

import httpx

from app import db, main, team_hub
from enhancement_support import BackendCase


class TeamHubTests(BackendCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.addAsyncCleanup(self.cancel_runs)

    async def cancel_runs(self):
        tasks = list(team_hub.TEAM_TASKS.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def create(self, **extra):
        payload = {'title': 'Analysis', 'master': {'name': 'Master', 'agent_id': 'dsh'},
                   'workers': [{'name': 'Worker A', 'agent_id': 'dsh'}, {'name': 'Worker B', 'agent_id': 'dsh'}]}
        response = await self.client.post('/api/teams', json=payload | extra)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['team']

    async def detail(self, team):
        return (await self.client.get('/api/teams/' + team['id'])).json()['team']

    async def send_and_wait(self, team, **payload):
        response = await self.client.post(f"/api/teams/{team['id']}/send", json={'content': 'Analyze input'} | payload)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()['team']['running'])
        task = team_hub.TEAM_TASKS.get(team['id'])
        if task:
            await asyncio.wait_for(task, 3)
        return await self.detail(team)

    async def test_crud_and_master_switch(self):
        team = await self.create()
        self.assertEqual(len(team['agents']), 3)
        self.assertEqual(sum(n['role_type'] == 'master' for n in team['agents']), 1)
        listed = (await self.client.get('/api/teams')).json()['teams'][0]
        self.assertEqual((listed['master_name'], listed['worker_count'], listed['message_count']), ('Master', 2, 0))
        prefix = '/api/teams/' + team['id']
        master = next(n for n in team['agents'] if n['role_type'] == 'master')
        self.assertEqual((await self.client.delete(prefix + '/agents/' + master['id'])).status_code, 400)
        mounted = (await self.client.post(prefix + '/agents', json={'name': 'New'})).json()['agent']
        self.assertEqual((await self.client.delete(prefix + '/agents/' + mounted['id'])).status_code, 200)
        new_master = (await self.client.post(prefix + '/agents', json={'role_type': 'master', 'name': 'Leader'})).json()['agent']
        detail = await self.detail(team)
        self.assertEqual([n['id'] for n in detail['agents'] if n['role_type'] == 'master'], [new_master['id']])
        self.assertEqual((await self.client.delete(prefix + '/agents/' + master['id'])).status_code, 200)
        self.assertEqual((await self.client.delete(prefix)).status_code, 200)
        self.assertEqual((await self.client.get(prefix)).status_code, 404)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM team_agents').fetchone()[0], 0)

    async def test_shared_visibility_and_direct_manual_command(self):
        team = await self.create()
        prompts = []

        async def fake(agent, prompt, ws, timeout=300):
            prompts.append(prompt)
            return {'ok': True, 'output': ['Master response', 'A prior report', 'B response'][len(prompts) - 1]}

        with patch('app.agents.run_agent', side_effect=fake):
            await self.send_and_wait(team, content='Master original prompt')
            a = next(n for n in team['agents'] if n['name'] == 'Worker A')
            b = next(n for n in team['agents'] if n['name'] == 'Worker B')
            await self.send_and_wait(team, content='A command', target_node_id=a['id'])
            detail = await self.send_and_wait(team, content='B command', target_node_id=b['id'])
        self.assertIn('Master original prompt', prompts[2])
        self.assertIn('Master response', prompts[2])
        self.assertIn('A prior report', prompts[2])
        self.assertIn(team['work_dir'], prompts[2])
        self.assertEqual(detail['messages'][-2]['kind'], 'command')
        self.assertEqual(detail['messages'][-2]['to_node_id'], b['id'])
        self.assertEqual(detail['messages'][-1]['from_node_id'], b['id'])
        self.assertEqual(detail['messages'][-1]['kind'], 'report')

    async def test_parallel_fanout_and_automatic_synthesis(self):
        team = await self.create()
        started = set()
        both_started = asyncio.Event()
        master_calls = 0

        async def fake(agent, prompt, ws, timeout=300):
            nonlocal master_calls
            current = prompt.splitlines()[1]
            if 'Master' in current:
                master_calls += 1
                if master_calls == 1:
                    return {'ok': True, 'output': '\n'.join('[[DISPATCH:' + json.dumps({'to': name, 'task': 'Task for ' + name}) + ']]' for name in ['Worker A', 'Worker B'])}
                self.assertIn('Report A', prompt)
                self.assertIn('Report B', prompt)
                return {'ok': True, 'output': 'Synthesized conclusion'}
            name = 'A' if 'Worker A' in current else 'B'
            self.assertIn('Task for Worker A', prompt)
            self.assertIn('Task for Worker B', prompt)
            started.add(name)
            if len(started) == 2:
                both_started.set()
            await asyncio.wait_for(both_started.wait(), 1)
            return {'ok': True, 'output': 'Report ' + name}

        with patch('app.agents.run_agent', side_effect=fake):
            detail = await self.send_and_wait(team)
        self.assertEqual(detail['status'], 'done')
        self.assertFalse(detail['running'])
        self.assertEqual(master_calls, 2)
        self.assertEqual([m['kind'] for m in detail['messages']], ['user', 'reply', 'dispatch', 'dispatch', 'report', 'report', 'reply'])
        self.assertEqual(detail['messages'][-1]['content'], 'Synthesized conclusion')
        self.assertTrue(all(n['status'] == 'done' for n in detail['agents']))
        usage = self.conn.execute("SELECT detail FROM usage_log WHERE kind='team_run'").fetchone()
        self.assertEqual(json.loads(usage['detail'])['calls'], 4)

    async def test_ownership_isolation(self):
        team = await self.create()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://test') as other:
            response = await other.post('/api/auth/register', json={'email': 'other@example.com', 'name': 'Other', 'password': 'password123'})
            self.assertEqual(response.status_code, 200, response.text)
            prefix = '/api/teams/' + team['id']
            for method, path, payload in [('get', prefix, None), ('delete', prefix, None),
                                           ('post', prefix + '/send', {'content': 'steal'}),
                                           ('post', prefix + '/stop', {}),
                                           ('post', prefix + '/agents', {'name': 'intruder'}),
                                           ('delete', prefix + '/agents/' + team['agents'][0]['id'], None)]:
                response = await other.request(method, path, **({'json': payload} if payload is not None else {}))
                self.assertEqual(response.status_code, 404, response.text)
            self.assertEqual((await other.get('/api/teams')).json()['teams'], [])

    async def test_validation_and_dispatch_parser(self):
        for payload in [{'workers': [{}] * 7}, {'master': {'agent_id': 'invalid'}}, {'master': ['bad']}, {'workers': ['bad']}, {'work_dir': 123}]:
            response = await self.client.post('/api/teams', json=payload)
            self.assertEqual(response.status_code, 400, response.text)
        team = await self.create()
        nodes = team['agents']
        master = next(n for n in nodes if n['role_type'] == 'master')
        worker = next(n for n in nodes if n['role_type'] == 'worker')
        directives = '\n'.join('[[DISPATCH:' + json.dumps(data) + ']]' for data in [
            {'to': worker['id'], 'task': 'id match with ]] inside'}, {'to': worker['name'].lower(), 'task': 'name match'},
            {'to': 'dsh', 'task': 'ambiguous'}, {'to': master['id'], 'task': 'self'},
            {'to': 'missing', 'task': 'no'}, {'to': worker['id'], 'task': ''}])
        parsed = team_hub.parse_dispatches(directives + '[[DISPATCH:{broken}]]', nodes, master)
        self.assertEqual(len(parsed), 2)
        self.assertEqual(team_hub.parse_dispatches('[[DISPATCH:{"to":"dsh","task":"unique"}]]', [worker])[0]['node'], worker)
        for payload, status in [({'content': ''}, 400), ({'content': 'x', 'max_rounds': 'bad'}, 400),
                                ({'content': 'x', 'target_node_id': 'missing'}, 404)]:
            response = await self.client.post('/api/teams/' + team['id'] + '/send', json=payload)
            self.assertEqual(response.status_code, status)

    async def test_stop_conflict_and_delete_running(self):
        team = await self.create()
        entered, cancelled = asyncio.Event(), asyncio.Event()

        async def fake(*args, **kwargs):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        prefix = '/api/teams/' + team['id']
        with patch('app.agents.run_agent', side_effect=fake):
            await self.client.post(prefix + '/send', json={'content': 'wait'})
            task = team_hub.TEAM_TASKS[team['id']]
            await asyncio.wait_for(entered.wait(), 1)
            self.assertEqual((await self.client.post(prefix + '/send', json={'content': 'again'})).status_code, 409)
            self.assertEqual((await self.client.post(prefix + '/agents', json={})).status_code, 409)
            self.assertEqual((await self.client.post(prefix + '/stop')).status_code, 200)
            await task
            self.assertTrue(cancelled.is_set())
            self.assertEqual((await self.detail(team))['status'], 'idle')
            entered.clear()
            await self.client.post(prefix + '/send', json={'content': 'wait again'})
            task = team_hub.TEAM_TASKS[team['id']]
            await asyncio.wait_for(entered.wait(), 1)
            self.assertEqual((await self.client.delete(prefix)).status_code, 200)
            await task
        self.assertEqual(self.conn.execute('SELECT count(*) FROM team_messages').fetchone()[0], 0)

    async def test_failure_and_round_limit(self):
        team = await self.create()
        with patch('app.agents.run_agent', return_value={'ok': False, 'error': 'CLI unavailable'}):
            detail = await self.send_and_wait(team)
        self.assertEqual(detail['status'], 'error')
        self.assertIn('CLI unavailable', detail['messages'][-1]['content'])
        master_calls = 0

        async def fake(agent, prompt, ws, timeout=300):
            nonlocal master_calls
            if 'Master' in prompt.splitlines()[1]:
                master_calls += 1
                return {'ok': True, 'output': '[[DISPATCH:{"to":"Worker A","task":"bounded"}]]'}
            return {'ok': True, 'output': 'done'}

        with patch('app.agents.run_agent', side_effect=fake):
            detail = await self.send_and_wait(team, max_rounds=100)
        self.assertEqual(master_calls, 5)
        self.assertEqual(detail['status'], 'done')

    async def test_custom_api_disabled(self):
        response = await self.client.post('/api/teams', json={'master': {'agent_id': 'api:legacy'}})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['detail'], main.llm.LOCAL_AGENT_ONLY_MESSAGE)
        team = await self.create()
        self.conn.execute("UPDATE team_agents SET agent_id='api:legacy' WHERE team_id=?", (team['id'],))
        self.conn.commit()
        with patch('app.agents.run_agent') as local:
            response = await self.client.post(f"/api/teams/{team['id']}/send", json={'content': 'hello'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['detail'], main.llm.LOCAL_AGENT_ONLY_MESSAGE)
        local.assert_not_called()

    async def test_peer_delegation(self):
        team = await self.create()
        worker = next(n for n in team['agents'] if n['name'] == 'Worker A')
        calls = 0

        async def fake(agent, prompt, ws, timeout=300):
            nonlocal calls
            calls += 1
            if calls == 1:
                return {'ok': True, 'output': '[[DISPATCH:{"to":"Worker B","task":"peer task"}]]'}
            return {'ok': True, 'output': 'Peer report' if calls == 2 else 'Peer synthesis'}

        with patch('app.agents.run_agent', side_effect=fake):
            detail = await self.send_and_wait(team, target_node_id=worker['id'])
        self.assertEqual(calls, 3)
        self.assertEqual(detail['messages'][-1]['content'], 'Peer synthesis')

    async def test_capacity_default_agent_and_schema_idempotence(self):
        self.conn.executescript(db.SCHEMA)
        with patch('app.agents.agent_ids', return_value=[]):
            team = await self.create(master={}, workers=[{}] * 6)
        self.assertEqual(team['agents'][0]['agent_id'], 'dsh')
        prefix = '/api/teams/' + team['id']
        self.assertEqual((await self.client.post(prefix + '/agents', json={})).status_code, 400)
        replaced = await self.client.post(prefix + '/agents', json={'role_type': 'master', 'name': 'Replacement'})
        self.assertEqual(replaced.status_code, 200, replaced.text)
        detail = await self.detail(team)
        self.assertEqual(len(detail['agents']), 7)
        self.assertEqual(sum(n['role_type'] == 'master' for n in detail['agents']), 1)
