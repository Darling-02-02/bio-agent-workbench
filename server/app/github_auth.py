"""GitHub sign-in. Access tokens are used transiently, never stored or returned."""
import asyncio
import json
import os
import re
import secrets
import shutil
import subprocess
import time
from urllib.parse import urlsplit

import httpx
from . import config, db

DEFAULT_REDIRECT='http://127.0.0.1:8000/api/auth/github/callback'
_states={}
_gh_cache=(0,False,'')


def get_oauth_config():
    try: data=json.loads((config.DATA_DIR/'github-oauth.json').read_text(encoding='utf-8'))
    except (OSError, ValueError): data={}
    if not isinstance(data,dict):data={}
    return {k:str(data.get(k) or os.environ.get('GITHUB_'+k.upper(), '') or (DEFAULT_REDIRECT if k=='redirect_uri' else '')) for k in ('client_id','client_secret','redirect_uri')}


def save_config(payload):
    data=get_oauth_config()
    for key in data:
        if key in payload and payload[key]:
            if not isinstance(payload[key],str): raise ValueError('Invalid '+key)
            data[key]=payload[key].strip()
    uri=urlsplit(data['redirect_uri'])
    if uri.scheme not in ('http','https') or not uri.hostname or uri.username or uri.fragment: raise ValueError('Invalid redirect_uri')
    config.DATA_DIR.mkdir(parents=True,exist_ok=True)
    path=config.DATA_DIR/'github-oauth.json'; temp=path.with_suffix('.tmp')
    temp.write_text(json.dumps(data),encoding='utf-8');temp.chmod(0o600);temp.replace(path)


def local_gh_user():
    exe=shutil.which('gh')
    if not exe: raise ValueError('未检测到 gh，请先安装 GitHub CLI 并运行 gh auth login')
    try:
        result=subprocess.run([exe,'api','--hostname','github.com','user'],capture_output=True,text=True,timeout=8)
        if result.returncode: raise ValueError('GitHub CLI 尚未登录，请运行 gh auth login')
        user=json.loads(result.stdout)
        if not user.get('login'): raise ValueError('Invalid GitHub identity')
        return user
    except (subprocess.TimeoutExpired,OSError,json.JSONDecodeError): raise ValueError('GitHub CLI 登录检测失败或超时')


def public_status():
    global _gh_cache
    stamp,available,login=_gh_cache
    if time.monotonic()-stamp>30:
        exe=shutil.which('gh'); available=bool(exe);login=''
        if exe:
            try:
                result=subprocess.run([exe,'api','--hostname','github.com','user','--jq','.login'],capture_output=True,text=True,timeout=2)
                if result.returncode==0 and re.fullmatch(r'[A-Za-z0-9-]+',result.stdout.strip()):login=result.stdout.strip()
            except (OSError,subprocess.TimeoutExpired):pass
        _gh_cache=(time.monotonic(),available,login)
    cfg=get_oauth_config()
    return {'oauth_configured':bool(cfg['client_id'] and cfg['client_secret']),'client_id':cfg['client_id'],'redirect_uri':cfg['redirect_uri'],'client_secret_set':bool(cfg['client_secret']),'local_gh_available':available,'local_gh_login':login}


def new_state():
    stamp=time.monotonic()
    for key,value in list(_states.items()):
        if stamp-value>600: _states.pop(key,None)
    while len(_states)>=200: _states.pop(next(iter(_states)))
    state=secrets.token_urlsafe(32);_states[state]=stamp
    return state


def consume_state(state,cookie):
    if not state or not cookie or not secrets.compare_digest(state,cookie): return False
    stamp=_states.pop(state,None)
    return stamp is not None and time.monotonic()-stamp<=600


async def token_user(token):
    if not isinstance(token,str) or not token or len(token)>4096 or any(c.isspace() for c in token): raise ValueError('无效 GitHub token')
    async with httpx.AsyncClient(timeout=8) as client:
        headers={'Authorization':'Bearer '+token,'Accept':'application/vnd.github+json'}
        response=await client.get('https://api.github.com/user',headers=headers);response.raise_for_status();user=response.json()
        # Use only verified email to link an existing local account.
        emails=await client.get('https://api.github.com/user/emails',headers=headers)
        verified=emails.json() if emails.status_code==200 else []
        if not isinstance(verified,list):verified=[]
        verified=[e for e in verified if e.get('verified')]
        verified.sort(key=lambda e:not e.get('primary'))
        user['email']=verified[0]['email'] if verified else None
        if not user.get('login'): raise ValueError('GitHub 未返回有效身份')
        return user


async def exchange_code(code):
    cfg=get_oauth_config()
    async with httpx.AsyncClient(timeout=8) as client:
        response=await client.post('https://github.com/login/oauth/access_token',data={**cfg,'code':code},headers={'Accept':'application/json'})
        response.raise_for_status();token=response.json().get('access_token')
    if not token: raise ValueError('GitHub 授权码无效或已过期')
    return await token_user(token)


def upsert_github_user(conn,login,name,email,avatar_url,allow_bootstrap_admin=False):
    if not re.fullmatch(r'[A-Za-z0-9-]{1,39}',str(login)):raise ValueError('Invalid GitHub login')
    email=(email or f'{login.lower()}@users.noreply.github.com').strip().lower()
    if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email):
        raise ValueError('GitHub email is invalid')
    # Serialize bootstrap promotion and account linking across simultaneous logins.
    conn.execute('BEGIN IMMEDIATE')
    try:
        user=conn.execute('SELECT * FROM users WHERE lower(github_login)=lower(?)',(login,)).fetchone()
        if not user:user=conn.execute('SELECT * FROM users WHERE lower(email)=?',(email,)).fetchone()
        if user and user['github_login'] and user['github_login'].lower()!=login.lower():raise ValueError('此邮箱已关联其他 GitHub 账号')
        if not user:
            salt=secrets.token_hex(16)
            cur=conn.execute('INSERT INTO users(email,name,password_hash,salt,balance,is_admin,created_at,github_login,avatar_url,auth_provider) VALUES(?,?,?,?,?,0,?,?,?,?)',(email,name or login,db.hash_password(secrets.token_urlsafe(48),salt),salt,0.,db.now(),login,avatar_url or '','github'))
            uid=cur.lastrowid
        else:uid=user['id']
        conn.execute("UPDATE users SET github_login=?,avatar_url=?,name=CASE WHEN ?<>'' THEN ? ELSE name END WHERE id=?",(login,avatar_url or '',name or '',name or '',uid))
        if allow_bootstrap_admin and not conn.execute("SELECT 1 FROM users WHERE is_admin=1").fetchone():
            conn.execute("UPDATE users SET is_admin=1 WHERE id=?",(uid,))
        conn.commit()
        return conn.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone()
    except Exception:conn.rollback();raise
