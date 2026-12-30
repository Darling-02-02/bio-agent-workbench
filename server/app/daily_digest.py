"""Top-journal PubMed digest and explicitly configured delivery channels."""
import html
import httpx
from . import pubmed, config

TOP_JOURNAL_GROUPS = {
    'cns': {'label': 'CNS 主刊', 'journals': ['Nature', 'Science', 'Cell']},
    'nature_bio': {'label': 'Nature 生命/方法顶子刊', 'journals': ['Nature Biotechnology', 'Nature Methods', 'Nature Genetics', 'Nature Medicine', 'Nature Structural & Molecular Biology', 'Nature Machine Intelligence', 'Nature Communications']},
    'bioinfo_top': {'label': '生信与基因组顶刊', 'journals': ['Genome Biology', 'Genome Research', 'Nucleic Acids Research', 'Bioinformatics', 'Briefings in Bioinformatics', 'Cell Genomics', 'Cell Systems']},
    'clinical_top': {'label': '四大医学顶刊', 'journals': ['Lancet', 'N Engl J Med', 'JAMA', 'BMJ']},
}


def build_top_pubmed_query(journal_groups: list[str], keywords: str) -> str:
    if not journal_groups or any(g not in TOP_JOURNAL_GROUPS for g in journal_groups):
        raise ValueError('请选择有效的期刊组')
    journals = dict.fromkeys(j for g in journal_groups for j in TOP_JOURNAL_GROUPS[g]['journals'])
    term = '(' + ' OR '.join(f'"{j}"[Journal]' for j in journals) + ')'
    return term + (f' AND ({keywords.strip()})' if keywords.strip() else '')


async def fetch_top_papers(journal_groups, keywords, max_items=8, days_back=14) -> list[dict]:
    term = build_top_pubmed_query(journal_groups, keywords)
    common = {'db': 'pubmed', 'tool': config.PUBMED_TOOL, 'email': config.PUBMED_EMAIL}
    async with httpx.AsyncClient(timeout=45) as client:
        for window in dict.fromkeys([days_back, 90]):
            r = await client.get(pubmed.ESEARCH, params={**common, 'term': term, 'retmode': 'json',
                'reldate': window, 'datetype': 'pdat', 'sort': 'pub+date', 'retmax': max(1, min(int(max_items), 30))})
            r.raise_for_status()
            ids = r.json().get('esearchresult', {}).get('idlist', [])
            if ids:
                break
        if not ids:
            return []
        r = await client.get(pubmed.EFETCH, params={**common, 'id': ','.join(ids), 'retmode': 'xml'})
        r.raise_for_status()
        papers = pubmed.parse_pubmed_xml(r.text)
    tiers = dict(zip(TOP_JOURNAL_GROUPS, ['CNS', 'Nature子刊', '生信顶刊', '医学顶刊']))
    aliases = {'the lancet': 'Lancet', 'the new england journal of medicine': 'N Engl J Med',
               'lancet (london, england)': 'Lancet', 'bioinformatics (oxford, england)': 'Bioinformatics',
               'jama': 'JAMA', 'bmj (clinical research ed.)': 'BMJ'}
    for p in papers:
        p['summary'], p['methods'], p['findings'], p['boundary'] = pubmed.summarize_abstract(p.get('abstract', ''))
        journal = aliases.get(p['journal'].lower(), p['journal']).casefold()
        p['tier'] = next((tiers[g] for g, v in TOP_JOURNAL_GROUPS.items()
                          if journal in [j.casefold() for j in v['journals']]), '')
        p['window_days'] = window
    by_id = {p['pmid']: p for p in papers}
    return [by_id[i] for i in ids if i in by_id]


def render_digest_markdown(issue_date, papers, groups, keywords) -> str:
    lines = [f'# 顶刊文献日报 · {issue_date}',
             '期刊：' + '、'.join(TOP_JOURNAL_GROUPS[g]['label'] for g in groups),
             f'关键词：{keywords or "不限关键词"}', '摘要级证据，请回原文核对。']
    for i, p in enumerate(papers, 1):
        lines += [f'\n## {i}. {p["title"]}', f'{p.get("journal", "")} · {p.get("authors", "")} · {p.get("year", "")}',
                  p.get('summary', ''), '方法：' + p.get('methods', ''),
                  '要点：' + '；'.join(p.get('findings', [])),
                  f'DOI: {p.get("doi", "")} | PubMed: {p.get("url", "")}']
    if not papers:
        lines.append('本次检索未发现符合条件的文献。')
    return '\n\n'.join(lines)


def render_wechat_mp_html(issue_date, papers, title) -> str:
    e = lambda v: html.escape(str(v or ''), quote=True)
    cards = []
    for p in papers:
        doi = e(p.get('doi', ''))
        pmid = e(p.get('pmid', ''))
        cards.append(f'''<section style="padding:18px;margin:16px 0;border:1px solid #dce5eb;border-radius:12px;background:#ffffff;">
<span style="background:#e8f4f1;color:#146b59;padding:4px 9px;border-radius:8px;font-size:12px;">{e(p.get('tier'))} · {e(p.get('journal'))}</span>
<p style="font-size:18px;font-weight:bold;color:#172e42;line-height:1.6;">{e(p.get('title'))}</p>
<p style="color:#687986;font-size:12px;">{e(p.get('authors'))} · {e(p.get('year'))}</p>
<p style="line-height:1.8;"><strong>摘要</strong><br/>{e(p.get('summary'))}</p>
<p style="line-height:1.8;"><strong>方法</strong><br/>{e(p.get('methods'))}</p>
<p style="line-height:1.8;"><strong>要点</strong><br/>{'<br/>'.join(e(x) for x in p.get('findings', []))}</p>
<p style="font-size:11px;color:#687986;word-break:break-all;">DOI: {doi}<br/>https://doi.org/{doi}<br/>PubMed: https://pubmed.ncbi.nlm.nih.gov/{pmid}/</p></section>''')
    return f'<section style="font-family:sans-serif;color:#243746;padding:12px;background:#f5f8fa;"><h2 style="font-size:22px;">{e(title)}</h2><p style="color:#687986;">{e(issue_date)} · 摘要级证据，请回原文核对</p>{"".join(cards) or "<p>本次检索暂无文献。</p>"}</section>'


def _status(data, success='推送成功'):
    code = data.get('errcode', data.get('code', data.get('StatusCode', 0)))
    if code in (0, 200, '0', '200', None):
        return {'ok': True, 'message': success}
    message = '请将服务器出口 IP 加入公众号后台的 IP 白名单。' if str(code) == '40164' else f'推送平台返回错误 {code}，请检查凭据和平台配置。'
    return {'ok': False, 'message': message, 'errcode': code}


async def push_to_wechat_mp_draft(appid, secret, title, wechat_html, digest_summary, thumb_media_id='') -> dict:
    if not thumb_media_id:
        return {'ok': False, 'message': '请先在公众号上传永久封面素材并设置 thumb_media_id，或使用「一键复制公众号排版」。'}
    if not appid or not secret:
        return {'ok': False, 'message': '请先配置公众号 AppID 与 AppSecret。'}
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.get('https://api.weixin.qq.com/cgi-bin/token', params={'grant_type': 'client_credential', 'appid': appid, 'secret': secret})
            r.raise_for_status()
            token = r.json()
            if not token.get('access_token'):
                return _status(token, '获取令牌成功') if token.get('errcode') else {'ok': False, 'message': '公众号未返回访问令牌。'}
            r = await client.post('https://api.weixin.qq.com/cgi-bin/draft/add', params={'access_token': token['access_token']},
                json={'articles': [{'title': title[:64], 'author': '科研文献日报', 'digest': digest_summary[:120], 'content': wechat_html, 'thumb_media_id': thumb_media_id}]})
            r.raise_for_status()
            result = _status(r.json(), '已保存到公众号草稿箱，请在公众号后台预览后发布。')
            if r.json().get('media_id'):
                result['media_id'] = r.json()['media_id']
            return result
    except (httpx.HTTPError, ValueError):
        return {'ok': False, 'message': '公众号请求失败，请检查网络和配置。'}


async def push_to_webhook(webhook_type, target, title, markdown_body, wechat_html) -> dict:
    if not target:
        return {'ok': False, 'message': '请先填写推送目标。'}
    if webhook_type == 'pushplus':
        url, payload = 'https://www.pushplus.plus/send', {'token': target, 'title': title, 'content': wechat_html, 'template': 'html'}
    elif webhook_type == 'serverchan':
        if not target.isalnum():
            return {'ok': False, 'message': 'Server酱 SendKey 格式无效。'}
        url, payload = f'https://sctapi.ftqq.com/{target}.send', {'title': title, 'desp': markdown_body}
    elif webhook_type in ('wecom', 'feishu', 'dingtalk'):
        from urllib.parse import urlparse
        hosts = {'wecom': 'qyapi.weixin.qq.com', 'feishu': 'open.feishu.cn', 'dingtalk': 'oapi.dingtalk.com'}
        parsed = urlparse(target)
        if parsed.scheme != 'https' or parsed.hostname != hosts[webhook_type] or parsed.username or parsed.port not in (None, 443):
            return {'ok': False, 'message': '请使用对应平台的官方 HTTPS 机器人 Webhook 地址。'}
        url = target
        payload = ({'msgtype': 'markdown', 'markdown': {'content': markdown_body}} if webhook_type == 'wecom' else
                   {'msg_type': 'text', 'content': {'text': title + '\n' + markdown_body}} if webhook_type == 'feishu' else
                   {'msgtype': 'markdown', 'markdown': {'title': title, 'text': markdown_body}})
    else:
        return {'ok': False, 'message': '不支持的推送渠道。'}
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(url, json=payload)
            r.raise_for_status()
            return _status(r.json())
    except (httpx.HTTPError, ValueError):
        return {'ok': False, 'message': '推送请求失败，请检查网络和配置。'}
