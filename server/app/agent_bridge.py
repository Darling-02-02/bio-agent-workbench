"""Loopback-only inbound and outbound agent interoperability."""
import asyncio
import json
import os
import re
import secrets
import shutil
import threading
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from . import agents, auth, config, db

_TOKEN_LOCK = threading.Lock()
TASKS = {}
TARGETS = [f'{host}:{agent}' for host in ('orca', 'local') for agent in ('codex', 'claude', 'dsh')]


def available_targets():
    return list(dict.fromkeys([*TARGETS, *("local:" + a["id"] for a in agents.detected_agents())]))


def token_file():
    return config.DATA_DIR / 'bridge-token.txt'


def get_bridge_token():
    with _TOKEN_LOCK:
        path = token_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open('x', encoding='utf-8') as f:
                os.chmod(path, 0o600)
                f.write(secrets.token_urlsafe(32))
        except FileExistsError:
            pass
        return path.read_text(encoding='utf-8').strip()


def rotate_bridge_token():
    with _TOKEN_LOCK:
        path = token_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name('bridge-token-' + secrets.token_hex(8) + '.tmp')
        try:
            with tmp.open('x', encoding='utf-8') as f:
                os.chmod(tmp, 0o600)
                token = secrets.token_urlsafe(32)
                f.write(token)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
        return token


def require_loopback(request):
    if not request.client or request.client.host not in {'127.0.0.1', '::1', 'localhost'}:
        raise HTTPException(403, 'Bridge requires a loopback client')
    # Reject browser cross-origin requests and DNS rebinding even with cookies.
    hosts = {'127.0.0.1', '::1', 'localhost'}
    origin = request.headers.get('origin')
    if request.url.hostname not in hosts or (origin and urlsplit(origin).hostname not in hosts):
        raise HTTPException(403, 'Bridge requires a loopback origin and host')


def has_bridge_token(request):
    supplied = request.headers.get('x-bridge-token', '')
    bearer = request.headers.get('authorization', '')
    candidates = [supplied]
    if bearer.lower().startswith('bearer '):
        candidates.append(bearer[7:].strip())
    return any(secrets.compare_digest(c.encode(), get_bridge_token().encode()) for c in candidates if c)


def verify_bridge_auth(request, conn):
    require_loopback(request)
    user = auth.user_from_token(conn, request.cookies.get(auth.COOKIE_NAME, ''))
    if user:
        return user
    if has_bridge_token(request):
        user = conn.execute("SELECT * FROM users ORDER BY is_admin DESC, id LIMIT 1").fetchone()
        if user:
            return user
    raise HTTPException(401, 'Invalid Bridge token or session')


def require_execution(request):
    require_loopback(request)
    if os.environ.get('YCFS_ENABLE_LOCAL_EXECUTION') != '1':
        raise HTTPException(403, 'Local execution is disabled')
    if not has_bridge_token(request):
        from .main import _require_local_execution
        _require_local_execution(request)


def base_url(request=None):
    if request:
        port = request.url.port or (443 if request.url.scheme == 'https' else 80)
        return f'http://127.0.0.1:{port}'
    return os.environ.get('BIO_BRIDGE_URL', 'http://127.0.0.1:' + os.environ.get('YCFS_PORT', '8000')).removesuffix('/api/bridge').rstrip('/')


def build_bridge_snippets(base_url, token):
    url = base_url.rstrip('/') + '/api/bridge'
    return {
        'curl': f'curl -H "X-Bridge-Token: {token}" {url}/sessions',
        'powershell': f"Invoke-RestMethod -Uri '{url}/sessions' -Headers @{{'X-Bridge-Token'='{token}'}}",
        'python': 'import requests\n' + f"r = requests.post({url + '/sessions'!r}, headers={{'X-Bridge-Token': {token!r}}}, json={{'title': 'External task', 'prompt': 'Describe this workspace', 'wait': True}})\nprint(r.json())",
        'mcp': json.dumps({'mcpServers': {'bio-tools': {'command': __import__('sys').executable, 'args': ['-m', 'app.bio_tools_mcp'], 'cwd': str(config.BASE_DIR), 'env': {'BIO_BRIDGE_URL': base_url, 'BIO_BRIDGE_TOKEN': token}}}}, indent=2),
    }


def new_link(conn, user_id, direction, peer_kind, **fields):
    ts = db.now()
    values = dict(id='bridge-' + secrets.token_urlsafe(12), user_id=user_id, direction=direction, peer_kind=peer_kind,
                  peer_ref='', session_id='', title='', status='ready', work_dir='', prompt_preview='', output_preview='', created_at=ts, updated_at=ts)
    values.update(fields)
    conn.execute(f"INSERT INTO bridge_links({','.join(values)}) VALUES({','.join('?' for _ in values)})", tuple(values.values()))
    conn.commit()
    return values


def update_link(link_id, **fields):
    conn = db.connect()
    try:
        fields['updated_at'] = db.now()
        conn.execute(f"UPDATE bridge_links SET {','.join(k+'=?' for k in fields)} WHERE id=?", (*fields.values(), link_id))
        conn.commit()
    finally:
        conn.close()


def orca_path():
    return os.environ.get('ORCA_CLI_COMMAND') or shutil.which('orca')


def parse_bridge_directives(text):
    out = []
    for match in re.finditer(r'\[\[BRIDGE_OUT:\s*', text or ''):
        try:
            value, end = json.JSONDecoder().raw_decode(text[match.end():])
            if text[match.end()+end:].lstrip().startswith(']]') and isinstance(value, dict):
                out.append(value)
        except ValueError:
            pass
    return out[:6]


async def spawn_external_session(user_id, target, task, title='', work_dir='', session_id='', callback_to_session=False, wait=False, mode='', bridge_url=None, trusted_bridge=False):
    from . import main
    if os.environ.get('YCFS_ENABLE_LOCAL_EXECUTION') != '1':
        raise HTTPException(403, 'Local execution is disabled')
    target = 'orca:codex' if target == 'orca' else target
    if target not in available_targets() or not isinstance(task, str) or not task.strip():
        raise HTTPException(400, 'A supported target and nonempty task are required')
    conn = db.connect()
    try:
        if session_id:
            main._get_session(conn, session_id, user_id)
        owner = conn.execute("SELECT is_admin FROM users WHERE id=?", (user_id,)).fetchone()
        can_delegate = trusted_bridge or bool(owner and owner["is_admin"])
        if target.startswith("orca:") and not can_delegate:
            raise HTTPException(403, "仅本机管理员可转交桥接凭据")
        managed = target not in TARGETS or not can_delegate
        directory = main._validate_custom_work_dir(work_dir) if work_dir else str(main._workspace(session_id, conn=conn) if session_id else config.WORKSPACES_DIR / ('external-' + secrets.token_hex(8)))
        link = new_link(conn, user_id, 'outbound', target, session_id=session_id, title=title or task[:60], work_dir=directory, prompt_preview=task[:1000], status='running')
        if target.startswith('local:') or mode == 'cli' or not orca_path():
            conn.execute('UPDATE bridge_links SET peer_ref=? WHERE id=?', ('managed:' + link['id'], link['id'])); conn.commit()
    finally:
        conn.close()
    url = (bridge_url or base_url()).rstrip('/')
    context = (f'\n\n[Workbench Callback Context]\nBridge URL: {url}/api/bridge\nparent_session_id: {session_id}\n'
               f'X-Bridge-Token is stored in {token_file()}; read it locally or use BIO_BRIDGE_TOKEN. BIO_BRIDGE_URL provides the base URL.\n'
               f'Report completion using POST {url}/api/bridge/links/{link["id"]}/callback with JSON {{"summary":"your summary","status":"done"}}. Never print the token.\n')
    prompt = task if managed else task + context
    env = {'BIO_BRIDGE_TOKEN': get_bridge_token(), 'BIO_BRIDGE_URL': url, 'BIO_BRIDGE_PARENT_SESSION_ID': session_id}

    async def run():
        output = ''; failed = False; exit_code = None
        try:
            cli = orca_path() if target.startswith('orca:') and mode != 'cli' else None
            if cli:
                proc = await asyncio.create_subprocess_exec(cli, 'agent', 'launch', '--agent', target.split(':')[1], '--worktree', 'current', '--prompt', prompt, '--json', cwd=directory, env={**os.environ, **env}, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
                try:
                    stdout, stderr = await asyncio.wait_for(proc.communicate(), 60)
                except (TimeoutError, asyncio.CancelledError):
                    proc.kill()
                    await proc.wait()
                    raise
                exit_code = proc.returncode
                if exit_code != 0:
                    raise RuntimeError(stderr.decode(errors='replace')[-1000:] or 'Orca launch failed')
                receipt = json.loads(stdout)
                result = receipt.get('result', receipt)
                launch = result.get('launch', result)
                handle = launch.get('outcome', {}).get('handle') or result.get('sessionId') or result.get('agentTerminalHandle') or ''
                update_link(link['id'], peer_ref=str(handle), output_preview='External session launched; awaiting callback', status='running')
                return
            async for event in agents.stream_agent(target.split(':')[1], prompt, Path(directory), extra_env={} if managed else env):
                if event['type'] == 'content':
                    output = (output + str(event['data']).replace(env['BIO_BRIDGE_TOKEN'], '[redacted]'))[-50000:]
                    update_link(link['id'], output_preview=output[-4000:])
                elif event['type'] == 'error':
                    failed = True
                    output += '\n' + str(event['data'])
                elif event['type'] == 'done':
                    exit_code = event['data'].get('exit_code')
            failed = failed or exit_code != 0
        except asyncio.CancelledError:
            failed = True
            output += '\nExternal task cancelled'
            raise
        except Exception as exc:
            failed = True
            output += '\n' + str(exc)
        finally:
            # Orca launches are asynchronous receipts, not completed agent tasks.
            if exit_code is None or not (target.startswith('orca:') and mode != 'cli' and orca_path() and not failed):
                summary = f'External agent {target}: {"failed" if failed else "done"} (exit_code={exit_code})\n{output[-4000:]}'
                summary = summary.replace(env['BIO_BRIDGE_TOKEN'], '[redacted]')
                update_link(link['id'], status='failed' if failed else 'done', output_preview=summary)
                if callback_to_session and session_id:
                    c = db.connect()
                    try:
                        c.execute('INSERT INTO messages(session_id,role,content,created_at) VALUES(?,?,?,?)', (session_id, 'assistant', summary, db.now()))
                        c.execute('UPDATE sessions SET updated_at=? WHERE id=? AND user_id=?', (db.now(), session_id, user_id))
                        c.commit()
                    finally:
                        c.close()
    Path(directory).mkdir(parents=True, exist_ok=True)
    job = asyncio.create_task(run())
    TASKS[link['id']] = job
    job.add_done_callback(lambda _: TASKS.pop(link['id'], None))
    if wait:
        try:
            await asyncio.wait_for(asyncio.shield(job), 300)
        except TimeoutError:
            pass
    c = db.connect()
    try:
        return dict(c.execute('SELECT * FROM bridge_links WHERE id=?', (link['id'],)).fetchone())
    finally:
        c.close()


def install_routes(app):
    from . import main
    router = APIRouter(prefix='/api/bridge')

    def actor(request: Request, conn=Depends(main.get_conn)):
        return verify_bridge_auth(request, conn)

    def artifacts(conn, sid):
        ws = main._workspace(sid, conn=conn)
        items = []
        for folder in ('results', 'scripts'):
            root = ws / folder
            if not root.is_dir() or root.is_symlink():
                continue
            for directory, dirs, files in os.walk(root, followlinks=False):
                dirs[:] = [d for d in dirs if not (Path(directory)/d).is_symlink()]
                if len(Path(directory).relative_to(root).parts) >= 4:
                    dirs[:] = []
                for name in files:
                    p = Path(directory)/name
                    if not p.is_symlink() and p.resolve().is_relative_to(ws.resolve()):
                        items.append({'path': p.relative_to(ws).as_posix(), 'size': p.stat().st_size})
                    if len(items) >= 200:
                        return items
        return items

    @router.get('/info')
    def info(request: Request, user=Depends(actor), conn=Depends(main.get_conn)):
        allowed = bool(user["is_admin"]) or has_bridge_token(request)
        url = base_url(request)
        token = get_bridge_token() if allowed else ""
        cli = orca_path()
        return dict(ok=True, base_url=url, token=token, token_file=str(token_file()) if allowed else "", local_exec_enabled=os.environ.get('YCFS_ENABLE_LOCAL_EXECUTION') == '1', orca_cli_available=bool(cli), orca_cli_path=cli or '', available_targets=[t for t in available_targets() if allowed or t.startswith("local:")], snippets=build_bridge_snippets(url, token) if allowed else {}, links_count=conn.execute('SELECT count(*) FROM bridge_links WHERE user_id=?', (user['id'],)).fetchone()[0])

    @router.post('/token/rotate')
    def rotate(request: Request, user=Depends(actor)):
        if not user["is_admin"] and not has_bridge_token(request):
            raise HTTPException(403, "仅本机管理员可轮换桥接凭据")
        return {'ok': True, 'token': rotate_bridge_token()}

    @router.get('/sessions')
    def sessions(user=Depends(actor), conn=Depends(main.get_conn)):
        rows = conn.execute('SELECT s.*, (SELECT count(*) FROM messages m WHERE m.session_id=s.id) message_count FROM sessions s WHERE user_id=? ORDER BY updated_at DESC', (user['id'],)).fetchall()
        return {'ok': True, 'sessions': [{**main._session_dict(r), 'message_count': r['message_count']} for r in rows]}

    @router.get('/sessions/{session_id}')
    def detail(session_id: str, user=Depends(actor), conn=Depends(main.get_conn)):
        row = main._get_session(conn, session_id, user['id'])
        return {'ok': True, 'session': main._session_dict(row), 'messages': [dict(r) for r in conn.execute('SELECT * FROM messages WHERE session_id=? ORDER BY id', (session_id,))], 'artifacts': artifacts(conn, session_id)}

    async def send(request, sid, payload, user, conn):
        require_execution(request)
        result = await main.chat_send({**payload, 'session_id': sid, 'message': payload.get('prompt', ''), 'agent_auto': payload.get('auto', False), 'allow_intro': False}, user, conn)
        conn.execute("UPDATE bridge_links SET status='running',updated_at=? WHERE session_id=? AND direction='inbound'", (db.now(), sid)); conn.commit()
        async def monitor():
            await main.RUN_TASKS[result['run_id']]
            c = db.connect()
            try:
                row = c.execute('SELECT content FROM messages WHERE id=?', (result['assistant_message_id'],)).fetchone()
                status = 'failed' if main.RUNS[result['run_id']].get('status') in ('error', 'stopped') else 'done'
                c.execute("UPDATE bridge_links SET status=?,output_preview=?,updated_at=? WHERE session_id=? AND direction='inbound'", (status, row['content'][-4000:] if row else '', db.now(), sid)); c.commit()
            finally:
                c.close()
        job = asyncio.create_task(monitor())
        TASKS[result['run_id']] = job
        job.add_done_callback(lambda _: TASKS.pop(result['run_id'], None))
        if payload.get('wait'):
            try:
                timeout = max(1, min(int(payload.get('timeout_s', 120)), 300))
            except (ValueError, TypeError):
                timeout = 120
            try:
                await asyncio.wait_for(asyncio.shield(job), timeout)
            except TimeoutError:
                result['timed_out'] = True
            row = conn.execute('SELECT content FROM messages WHERE id=?', (result['assistant_message_id'],)).fetchone()
            result.update(reply=row['content'] if row else '', artifacts=artifacts(conn, sid))
        return result

    @router.post('/sessions')
    async def create(request: Request, payload: dict = Body(default={}), user=Depends(actor), conn=Depends(main.get_conn)):
        if payload.get('prompt'):
            require_execution(request)
        work_dir = main._validate_custom_work_dir(str(payload.get('work_dir') or ''))
        result = main.create_session(payload, user, conn)
        sid = result['session']['id']
        conn.execute('UPDATE sessions SET work_dir=?,agent_auto=? WHERE id=?', (work_dir, bool(payload.get('auto')), sid)); conn.commit()
        link = new_link(conn, user['id'], 'inbound', str(payload.get('caller') or 'mcp-client'), peer_ref=str(payload.get('peer_ref') or ''), session_id=sid, title=result['session']['title'], work_dir=work_dir, prompt_preview=str(payload.get('prompt') or '')[:1000])
        result.update(link=link, run_id=None)
        if payload.get('prompt'):
            result.update(await send(request, sid, payload, user, conn))
        result['session'] = main._session_dict(main._get_session(conn, sid, user['id']))
        result['link'] = dict(conn.execute('SELECT * FROM bridge_links WHERE id=?', (link['id'],)).fetchone())
        return result

    @router.post('/sessions/{session_id}/message')
    async def message(session_id: str, request: Request, payload: dict = Body(...), user=Depends(actor), conn=Depends(main.get_conn)):
        return await send(request, session_id, payload, user, conn)

    @router.post('/outbound/spawn')
    async def spawn(request: Request, payload: dict = Body(...), user=Depends(actor), conn=Depends(main.get_conn)):
        require_execution(request)
        link = await spawn_external_session(user['id'], target=payload.get('target', ''), task=payload.get('task', ''), title=payload.get('title', ''), work_dir=payload.get('work_dir', ''), session_id=payload.get('session_id', ''), callback_to_session=bool(payload.get('callback_to_session')), wait=bool(payload.get('wait')), mode=payload.get('mode', ''), bridge_url=base_url(request), trusted_bridge=has_bridge_token(request))
        return {'ok': True, 'link': link}

    @router.post('/links/{link_id}/callback')
    def callback(link_id: str, request: Request, payload: dict = Body(...), user=Depends(actor), conn=Depends(main.get_conn)):
        require_execution(request)
        link = conn.execute("SELECT * FROM bridge_links WHERE id=? AND user_id=? AND direction='outbound'", (link_id, user['id'])).fetchone()
        if not link:
            raise HTTPException(404, 'Bridge link not found')
        status = payload.get('status', 'done')
        summary = payload.get('summary', '')
        if status not in ('done', 'failed') or not isinstance(summary, str) or not summary.strip():
            raise HTTPException(400, 'A summary and done/failed status are required')
        summary = summary[:50000].replace(get_bridge_token(), '[redacted]')
        conn.execute('UPDATE bridge_links SET status=?,output_preview=?,updated_at=? WHERE id=?', (status, summary[-4000:], db.now(), link_id))
        if link['session_id']:
            main._get_session(conn, link['session_id'], user['id'])
            conn.execute('INSERT INTO messages(session_id,role,content,created_at) VALUES(?,?,?,?)', (link['session_id'], 'assistant', f"External agent {link['peer_kind']}: {status}\n{summary}", db.now()))
            conn.execute('UPDATE sessions SET updated_at=? WHERE id=?', (db.now(), link['session_id']))
        conn.commit()
        return {'ok': True, 'link': dict(conn.execute('SELECT * FROM bridge_links WHERE id=?', (link_id,)).fetchone())}

    @router.get('/links')
    def links(user=Depends(actor), conn=Depends(main.get_conn)):
        return {'ok': True, 'links': [dict(r) for r in conn.execute('SELECT * FROM bridge_links WHERE user_id=? ORDER BY updated_at DESC LIMIT 50', (user['id'],))]}

    app.include_router(router)
