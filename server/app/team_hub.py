"""Persistent, shared-transcript collaboration with bounded parallel delegation."""
import asyncio
import json
import re
import secrets
from pathlib import Path

from . import agents, config, db, llm

TEAM_TASKS: dict[str, asyncio.Task] = {}


def _owned(conn, team_id, user_id):
    row = conn.execute('SELECT * FROM agent_teams WHERE id=? AND user_id=?', (team_id, user_id)).fetchone()
    if row is None:
        raise KeyError('Team not found')
    return dict(row)


def _running(team_id):
    task = TEAM_TASKS.get(team_id)
    return task is not None and not task.done()


def list_teams(conn, user_id):
    result = []
    for row in conn.execute('SELECT * FROM agent_teams WHERE user_id=? ORDER BY updated_at DESC', (user_id,)):
        item = dict(row)
        item.pop('user_id')
        nodes = conn.execute('SELECT * FROM team_agents WHERE team_id=?', (row['id'],)).fetchall()
        item.update(master_name=next((n['name'] for n in nodes if n['role_type'] == 'master'), ''),
                    worker_count=sum(n['role_type'] == 'worker' for n in nodes),
                    message_count=conn.execute('SELECT count(*) FROM team_messages WHERE team_id=?', (row['id'],)).fetchone()[0],
                    running=_running(row['id']))
        result.append(item)
    return result


def get_team_detail(conn, team_id, user_id):
    item = _owned(conn, team_id, user_id)
    item.pop('user_id')
    item.update(running=_running(team_id),
                agents=[dict(r) for r in conn.execute('SELECT * FROM team_agents WHERE team_id=? ORDER BY created_at,id', (team_id,))],
                messages=[dict(r) for r in conn.execute('SELECT * FROM team_messages WHERE team_id=? ORDER BY id', (team_id,))])
    return item


def _node_payload(payload, role='worker'):
    if not isinstance(payload, dict):
        raise ValueError('Agent must be an object')
    ids = list(agents.agent_ids()) or ['dsh']
    agent_id = payload.get('agent_id') or (ids[0] if ids else 'dsh')
    if str(agent_id).strip().startswith('api:'):
        raise ValueError(llm.LOCAL_AGENT_ONLY_MESSAGE)
    if not isinstance(agent_id, str) or agent_id not in ids:
        raise ValueError('Unknown agent_id')
    role = payload.get('role_type', role)
    if role not in ('master', 'worker'):
        raise ValueError('role_type must be master or worker')
    return dict(id='node-' + secrets.token_hex(8), name=str(payload.get('name') or ('Master' if role == 'master' else 'Worker')),
                role_type=role, agent_id=agent_id, persona=str(payload.get('persona') or ''),
                status='idle', last_summary='', created_at=db.now())


def _insert_node(conn, team_id, node):
    node = dict(node, team_id=team_id)
    conn.execute('INSERT INTO team_agents(' + ','.join(node) + ') VALUES(' + ','.join('?' for _ in node) + ')', tuple(node.values()))
    return node


def create_team(conn, user_id, payload):
    workers = payload.get('workers', payload.get('agents', []))
    if not isinstance(workers, list) or len(workers) > 6:
        raise ValueError('Use at most 6 workers')
    master_payload = payload.get('master') or {}
    if not isinstance(master_payload, dict):
        raise ValueError('master must be an object')
    master = _node_payload(dict(master_payload, role_type='master'))
    nodes = [_node_payload(dict(w, role_type='worker')) if isinstance(w, dict) else _node_payload(w) for w in workers]
    team_id, ts = 'team-' + secrets.token_hex(8), db.now()
    work_dir = payload.get('work_dir') or str(config.WORKSPACES_DIR / team_id)
    if not isinstance(work_dir, str):
        raise ValueError('work_dir must be a string')
    with conn:
        conn.execute('INSERT INTO agent_teams(id,user_id,title,work_dir,created_at,updated_at) VALUES(?,?,?,?,?,?)',
                     (team_id, user_id, str(payload.get('title') or 'New team'), work_dir, ts, ts))
        for node in [master, *nodes]:
            _insert_node(conn, team_id, node)
    return get_team_detail(conn, team_id, user_id)


def _editable(conn, team_id, user_id):
    _owned(conn, team_id, user_id)
    if _running(team_id):
        raise RuntimeError('Team is running')


def add_agent_node(conn, team_id, user_id, payload):
    _editable(conn, team_id, user_id)
    node = _node_payload(payload)
    count = conn.execute('SELECT count(*) FROM team_agents WHERE team_id=?', (team_id,)).fetchone()[0]
    if count >= 7 and node['role_type'] != 'master':
        raise ValueError('Team supports one master and at most 6 workers')
    with conn:
        if node['role_type'] == 'master':
            if count >= 7:
                conn.execute("DELETE FROM team_agents WHERE team_id=? AND role_type='master'", (team_id,))
            else:
                conn.execute("UPDATE team_agents SET role_type='worker' WHERE team_id=? AND role_type='master'", (team_id,))
        result = _insert_node(conn, team_id, node)
        conn.execute('UPDATE agent_teams SET updated_at=? WHERE id=?', (db.now(), team_id))
    return result


def remove_agent_node(conn, team_id, user_id, node_id):
    _editable(conn, team_id, user_id)
    node = conn.execute('SELECT * FROM team_agents WHERE id=? AND team_id=?', (node_id, team_id)).fetchone()
    if node is None:
        raise KeyError('Agent not found')
    if node['role_type'] == 'master':
        raise ValueError('Cannot remove the master')
    with conn:
        conn.execute('DELETE FROM team_agents WHERE id=?', (node_id,))
        conn.execute('UPDATE agent_teams SET updated_at=? WHERE id=?', (db.now(), team_id))


def stop_team_run(team_id, user_id):
    # Ownership must be checked even when there is no active task.
    conn = db.connect()
    try:
        _owned(conn, team_id, user_id)
    finally:
        conn.close()
    task = TEAM_TASKS.get(team_id)
    if task and not task.done():
        task.cancel()
        conn = db.connect()
        try:
            with conn:
                conn.execute("UPDATE agent_teams SET status='idle',updated_at=? WHERE id=?", (db.now(), team_id))
                conn.execute("UPDATE team_agents SET status='idle' WHERE team_id=? AND status='running'", (team_id,))
        finally:
            conn.close()


def delete_team(conn, team_id, user_id):
    _owned(conn, team_id, user_id)
    stop_team_run(team_id, user_id)
    with conn:
        conn.execute('DELETE FROM agent_teams WHERE id=?', (team_id,))


def build_shared_prompt(team_detail, current_node, direct_instruction):
    roster = [{k: n[k] for k in ('id', 'name', 'role_type', 'agent_id', 'persona')} for n in team_detail['agents']]
    transcript = '\n'.join(f"[{m['kind']}] {m['from_name']} ({m['from_node_id']}) -> {m['to_name']} ({m['to_node_id']}): {m['content']}" for m in team_detail['messages'][-200:])
    return (f"Workspace: {team_detail['work_dir']}\nCurrent node: {current_node['name']} ({current_node['id']})\n"
            f"Persona: {current_node['persona']}\nMaster and Sub-Agent roster:\n{json.dumps(roster, ensure_ascii=False)}\n"
            'All agents share all conversations and reports. Delegate executable tasks with the exact syntax:\n'
            '[[DISPATCH:{"to":"<目标智能体名称或node_id>","task":"明确、可执行的子任务命令与交付要求"}]]\n'
            'Multiple DISPATCH lines run targets in parallel. Never dispatch to yourself. When delegation is complete, '
            'omit DISPATCH directives and output the final synthesized conclusion.\n'
            f'Shared cross-agent conversation transcript:\n{transcript}\nDirect instruction:\n{direct_instruction}')


def parse_dispatches(text, agents_list, current_node=None):
    result = []
    decoder = json.JSONDecoder()
    for match in re.finditer(r'\[\[DISPATCH:\s*', text):
        tail = text[match.end():]
        try:
            data, end = decoder.raw_decode(tail)
        except (ValueError, TypeError):
            continue
        if not tail[end:].lstrip().startswith(']]') or not isinstance(data, dict):
            continue
        target, task = data.get('to'), data.get('task')
        if not isinstance(target, str) or not isinstance(task, str) or not task.strip():
            continue
        matches = [n for n in agents_list if n['id'] == target]
        if not matches:
            matches = [n for n in agents_list if n['name'].casefold() == target.casefold()]
        if not matches:
            matches = [n for n in agents_list if n['agent_id'] == target]
        if len(matches) == 1 and (current_node is None or matches[0]['id'] != current_node['id']):
            result.append({'node': matches[0], 'task': task.strip()})
    return result


async def _invoke_node(conn, user_id, node, prompt, ws):
    if node['agent_id'].startswith('api:'):
        raise ValueError(llm.LOCAL_AGENT_ONLY_MESSAGE)
    result = await agents.run_agent(node['agent_id'], prompt, ws, timeout=300)
    if not result.get('ok', False):
        raise RuntimeError(result.get('error') or result.get('output') or 'Agent failed')
    return result.get('output', '')


def _message(conn, team_id, sender, recipient, kind, content):
    with conn:
        conn.execute('INSERT INTO team_messages(team_id,from_node_id,from_name,to_node_id,to_name,kind,content,created_at) VALUES(?,?,?,?,?,?,?,?)',
                     (team_id, sender['id'], sender['name'], recipient['id'], recipient['name'], kind, content, db.now()))
        conn.execute('UPDATE agent_teams SET updated_at=? WHERE id=?', (db.now(), team_id))


async def _run(team_id, user_id, target, content, max_rounds):
    conn = db.connect()
    failed = False
    calls = 0
    user = {'id': 'user', 'name': 'User'}
    status = 'done'
    try:
        detail = get_team_detail(conn, team_id, user_id)
        ws = Path(detail['work_dir'])
        ws.mkdir(parents=True, exist_ok=True)

        async def invoke(node, instruction, recipient, kind):
            nonlocal failed, calls
            calls += 1
            with conn:
                conn.execute("UPDATE team_agents SET status='running' WHERE id=?", (node['id'],))
            try:
                prompt = build_shared_prompt(get_team_detail(conn, team_id, user_id), node, instruction)
                output = await _invoke_node(conn, user_id, node, prompt, ws)
                node_status = 'done'
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                failed, node_status, output = True, 'error', f'Error: {exc}'
            with conn:
                conn.execute('UPDATE team_agents SET status=?,last_summary=? WHERE id=?', (node_status, output[-4000:], node['id']))
            _message(conn, team_id, node, recipient, kind, output)
            return output if node_status == 'done' else ''

        async def delegate(dispatcher, output, remaining):
            if remaining <= 0:
                return
            roster = get_team_detail(conn, team_id, user_id)['agents']
            directives = parse_dispatches(output, roster, dispatcher)
            if not directives:
                return
            for directive in directives:
                _message(conn, team_id, dispatcher, directive['node'], 'dispatch', directive['task'])

            async def worker(directive):
                node = directive['node']
                report = await invoke(node, directive['task'], dispatcher, 'report')
                await delegate(node, report, remaining - 1)

            # All commands are committed before any worker builds its shared prompt.
            await asyncio.gather(*(worker(d) for d in directives))
            summary = await invoke(dispatcher, 'Read all worker reports in the shared transcript. Synthesize the result or dispatch the next tasks.', user, 'reply' if dispatcher['role_type'] == 'master' else 'report')
            await delegate(dispatcher, summary, remaining - 1)

        output = await invoke(target, content, user, 'reply' if target['role_type'] == 'master' else 'report')
        await delegate(target, output, max_rounds)
        if failed:
            status = 'error'
    except asyncio.CancelledError:
        status = 'idle'
    except Exception:
        status = 'error'
    finally:
        try:
            with conn:
                conn.execute('UPDATE agent_teams SET status=?,updated_at=? WHERE id=?', (status, db.now(), team_id))
                conn.execute("UPDATE team_agents SET status='idle' WHERE team_id=? AND status='running'", (team_id,))
            db.add_usage(conn, user_id, 'team_run', json.dumps({'team_id': team_id, 'calls': calls, 'status': status}))
        finally:
            conn.close()


def start_team_run(conn, team_id, user_id, payload):
    detail = get_team_detail(conn, team_id, user_id)
    if any(n['agent_id'].strip().startswith('api:') for n in detail['agents']):
        raise ValueError(llm.LOCAL_AGENT_ONLY_MESSAGE)
    if _running(team_id):
        raise RuntimeError('Team is already running')
    content = payload.get('content')
    if not isinstance(content, str) or not content.strip():
        raise ValueError('content must be nonempty')
    try:
        rounds = max(1, min(4, int(payload.get('max_rounds', 2))))
    except (ValueError, TypeError, OverflowError):
        raise ValueError('max_rounds must be an integer')
    target_id = payload.get('target_node_id')
    target = next((n for n in detail['agents'] if (n['id'] == target_id if target_id else n['role_type'] == 'master')), None)
    if target is None:
        raise KeyError('Target agent not found')
    _message(conn, team_id, {'id': 'user', 'name': 'User'}, target, 'command' if target_id else 'user', content)
    with conn:
        conn.execute("UPDATE agent_teams SET status='running' WHERE id=?", (team_id,))
    task = asyncio.create_task(_run(team_id, user_id, target, content, rounds))
    TEAM_TASKS[team_id] = task

    def finished(done):
        if TEAM_TASKS.get(team_id) is done:
            TEAM_TASKS.pop(team_id, None)
    task.add_done_callback(finished)
    return get_team_detail(conn, team_id, user_id)
