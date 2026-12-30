"""Authenticated audit and digest HTTP routes, registered by main."""
import asyncio
import json
import re
import uuid
from datetime import datetime
from pathlib import Path
import httpx

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from . import auth, config, db, daily_digest, geng_audit
from .pubmed import PubMedError

router = APIRouter(prefix='/api/literature')


def connection():
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()


@router.get('/geng/status')
def status(user=Depends(auth.current_user)):
    return geng_audit.geng_status()


@router.post('/geng/audit')
async def audit(request: Request, user=Depends(auth.current_user), conn=Depends(connection)):
    from .main import _require_local_execution, _workspace, _get_session
    _require_local_execution(request)
    multipart = request.headers.get('content-type', '').startswith('multipart/form-data')
    payload = await request.form() if multipart else await request.json()
    mode = payload.get('mode', 'full')
    if mode not in ('full', 'refs_only'):
        raise HTTPException(400, 'mode 必须为 full 或 refs_only')
    online = payload.get('online_refs', False) in (True, '1', 1)
    if multipart:
        upload = payload.get('file')
        if not upload or not hasattr(upload, 'read'):
            raise HTTPException(400, '请上传文件')
        name = upload.filename or ''
    else:
        sid = str(payload.get('session_id', ''))
        _get_session(conn, sid, user['id'])
        ws = _workspace(sid, conn=conn).resolve()
        source = (ws / str(payload.get('file_path', ''))).resolve()
        if not source.is_relative_to(ws) or not source.is_file():
            raise HTTPException(400, '文件必须位于当前会话工作区')
        name = source.name
    suffix = Path(name).suffix.lower()
    if suffix not in ('.pdf', '.docx', '.tex', '.doc', '.rtf'):
        raise HTTPException(400, '仅支持 PDF、Word、LaTeX、DOC、RTF 文件')
    limit = 30 * 1024 * 1024
    if multipart:
        content = await upload.read(limit + 1)
    else:
        with source.open('rb') as stream:
            content = stream.read(limit + 1)
    if len(content) > limit:
        raise HTTPException(413, '文件不能超过 30 MB')
    run_id = uuid.uuid4().hex
    root = config.DATA_DIR / 'geng-runs' / run_id
    root.mkdir(parents=True)
    input_file = root / ('input' + suffix)
    input_file.write_bytes(content)
    meta = {'run_id': run_id, 'user_id': user['id'], 'mode': mode, 'online_refs': online, 'created_at': db.now()}
    (root / 'meta.json').write_text(json.dumps(meta), encoding='utf-8')
    result = await asyncio.to_thread(geng_audit.run_geng_audit, input_file, root / 'out', mode, online)
    return {'ok': True, 'run_id': run_id, **result}


@router.get('/geng/runs/{run_id}/file')
def audit_file(run_id: str, name: str, user=Depends(auth.current_user)):
    if not re.fullmatch(r'[a-f0-9]{32}', run_id) or not name or name in ('.', '..') or any(c in name for c in '/\\:'):
        raise HTTPException(400, '文件名无效')
    root = config.DATA_DIR / 'geng-runs' / run_id
    try:
        meta = json.loads((root / 'meta.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        raise HTTPException(404, '检查记录不存在')
    if meta.get('user_id') != user['id']:
        raise HTTPException(404, '检查记录不存在')
    path = (root / 'out' / name).resolve()
    if not path.is_relative_to((root / 'out').resolve()) or not path.is_file():
        raise HTTPException(404, '文件不存在')
    return FileResponse(path, filename=name)


def get_config(conn, uid):
    conn.execute('INSERT OR IGNORE INTO daily_digest_configs(user_id,updated_at) VALUES(?,?)', (uid, db.now()))
    conn.commit()
    result = dict(conn.execute('SELECT * FROM daily_digest_configs WHERE user_id=?', (uid,)).fetchone())
    result['journal_groups'] = json.loads(result['journal_groups'])
    return result


def public_config(c):
    c = dict(c)
    for key in ('wechat_mp_secret', 'webhook_target'):
        value = c.pop(key, '')
        c[key + '_set'] = bool(value)
        c[key + '_masked'] = ('••••' + value[-4:] if len(value) > 8 else '••••') if value else ''
    return c


@router.get('/digest/config')
def read_config(user=Depends(auth.current_user), conn=Depends(connection)):
    return {'ok': True, 'config': public_config(get_config(conn, user['id'])),
            'journal_groups_catalog': [{'id': key, **value} for key, value in daily_digest.TOP_JOURNAL_GROUPS.items()]}


@router.put('/digest/config')
async def save_config(request: Request, user=Depends(auth.current_user), conn=Depends(connection)):
    payload = await request.json()
    c = get_config(conn, user['id'])
    for key in c:
        if key in ('user_id', 'updated_at'):
            continue
        if key in ('wechat_mp_secret', 'webhook_target'):
            if payload.get('clear_' + key):
                c[key] = ''
            elif payload.get(key):
                c[key] = str(payload[key])
        elif key in payload:
            c[key] = payload[key]
    try:
        if not re.fullmatch(r'([01]\d|2[0-3]):[0-5]\d', str(c['push_time'])):
            raise ValueError('推送时间必须为 HH:MM')
        daily_digest.build_top_pubmed_query(c['journal_groups'], c['keywords'])
        for key, low, high in [('max_items', 1, 30), ('days_back', 1, 365)]:
            c[key] = int(c[key])
            if not low <= c[key] <= high:
                raise ValueError(f'{key} 范围为 {low}–{high}')
        if c['webhook_type'] not in ('none', 'pushplus', 'serverchan', 'wecom', 'feishu', 'dingtalk') or c['auto_push_channel'] not in ('none', 'wechat_mp', 'webhook'):
            raise ValueError('不支持的推送渠道')
        c['enabled'] = int(bool(c['enabled']))
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(400, str(exc))
    c['journal_groups'] = json.dumps(c['journal_groups'])
    c['updated_at'] = db.now()
    keys = [k for k in c if k != 'user_id']
    conn.execute('UPDATE daily_digest_configs SET ' + ','.join(k + '=?' for k in keys) + ' WHERE user_id=?', [c[k] for k in keys] + [user['id']])
    conn.commit()
    return read_config(user, conn)


def issue_dict(row):
    issue = dict(row)
    issue['items'] = json.loads(issue.pop('items_json'))
    issue['groups'] = json.loads(issue.pop('groups_json'))
    return issue


@router.get('/digest/issues')
def issues(issue_id: str = '', user=Depends(auth.current_user), conn=Depends(connection)):
    rows = conn.execute('SELECT * FROM daily_digest_issues WHERE user_id=? ORDER BY created_at DESC LIMIT 30', (user['id'],)).fetchall()
    selected = conn.execute('SELECT * FROM daily_digest_issues WHERE id=? AND user_id=?', (issue_id, user['id'])).fetchone() if issue_id else (rows[0] if rows else None)
    if issue_id and selected is None:
        raise HTTPException(404, '日报不存在')
    return {'ok': True, 'issues': [issue_dict(r) for r in rows], 'issue': issue_dict(selected) if selected else None}


async def push_issue(conn, uid, issue_id, channel):
    row = conn.execute('SELECT * FROM daily_digest_issues WHERE id=? AND user_id=?', (issue_id, uid)).fetchone()
    if not row:
        raise HTTPException(404, '日报不存在')
    c = get_config(conn, uid)
    if channel == 'wechat_mp':
        result = await daily_digest.push_to_wechat_mp_draft(c['wechat_mp_appid'], c['wechat_mp_secret'], row['title'], row['wechat_html'], row['title'], c['wechat_thumb_media_id'])
    elif channel == 'webhook':
        result = await daily_digest.push_to_webhook(c['webhook_type'], c['webhook_target'], row['title'], row['markdown_body'], row['wechat_html'])
    else:
        raise HTTPException(400, '请选择 wechat_mp 或 webhook')
    conn.execute('UPDATE daily_digest_issues SET push_status=? WHERE id=? AND user_id=?', (json.dumps({'channel': channel, **result}, ensure_ascii=False), issue_id, uid))
    conn.commit()
    return result


async def generate_issue(conn, uid, push=False, channel=None):
    c = get_config(conn, uid)
    if push and (channel or c['auto_push_channel']) not in ('wechat_mp', 'webhook'):
        raise HTTPException(400, '请先选择推送渠道')
    papers = await daily_digest.fetch_top_papers(c['journal_groups'], c['keywords'], c['max_items'], c['days_back'])
    date = datetime.now().strftime('%Y-%m-%d')
    title = f'顶刊文献日报 · {date}'
    iid = uuid.uuid4().hex
    markdown = daily_digest.render_digest_markdown(date, papers, c['journal_groups'], c['keywords'])
    html = daily_digest.render_wechat_mp_html(date, papers, title)
    conn.execute('INSERT INTO daily_digest_issues(id,user_id,issue_date,title,groups_json,keywords,items_json,markdown_body,wechat_html,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
                 (iid, uid, date, title, json.dumps(c['journal_groups']), c['keywords'], json.dumps(papers, ensure_ascii=False), markdown, html, db.now()))
    conn.commit()
    if push:
        await push_issue(conn, uid, iid, channel or c['auto_push_channel'])
    return issue_dict(conn.execute('SELECT * FROM daily_digest_issues WHERE id=?', (iid,)).fetchone())


_generation_lock = asyncio.Lock()


@router.post('/digest/run')
async def run_digest(request: Request, user=Depends(auth.current_user), conn=Depends(connection)):
    payload = await request.json()
    async with _generation_lock:
        try:
            issue = await generate_issue(conn, user['id'], bool(payload.get('push')), payload.get('channel'))
        except (httpx.HTTPError, PubMedError) as exc:
            raise HTTPException(502, 'PubMed 检索失败，请稍后重试。') from exc
    return {'ok': True, 'issue': issue}


@router.post('/digest/issues/{issue_id}/push')
async def push_existing(issue_id: str, request: Request, user=Depends(auth.current_user), conn=Depends(connection)):
    payload = await request.json()
    return await push_issue(conn, user['id'], issue_id, payload.get('channel'))


async def scheduler_tick():
    async with _generation_lock:
        conn = db.connect()
        try:
            current = datetime.now()
            rows = conn.execute('SELECT user_id,auto_push_channel FROM daily_digest_configs WHERE enabled=1 AND push_time<=? AND NOT EXISTS (SELECT 1 FROM daily_digest_issues i WHERE i.user_id=daily_digest_configs.user_id AND i.issue_date=?)',
                                (current.strftime('%H:%M'), current.strftime('%Y-%m-%d'))).fetchall()
            for r in rows:
                try:
                    await generate_issue(conn, r['user_id'], r['auto_push_channel'] != 'none', r['auto_push_channel'])
                except asyncio.CancelledError:
                    raise
                except Exception:
                    import logging
                    logging.getLogger(__name__).warning('日报生成失败，稍后重试（user_id=%s）', r['user_id'])
        finally:
            conn.close()


async def digest_scheduler():
    while True:
        await asyncio.sleep(60)
        await scheduler_tick()
