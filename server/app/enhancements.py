"""Workbench helpers; routes are registered by main before the static mount."""
import csv
import io
import json
import mimetypes
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlparse

from fastapi import Body, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

from . import auth, db, rag_store

TRUNCATION = '\n[...已按上下文预算截断]'
IMAGE_EXT = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg'}
TEXT_EXT = {'.md', '.txt', '.py', '.r', '.sh', '.bash', '.js', '.ts', '.tsx', '.json', '.yaml', '.yml', '.fa', '.fasta', '.fna', '.faa', '.fq', '.fastq', '.gff', '.gff3', '.gtf', '.bed', '.vcf', '.log', '.html', '.css', '.xml', '.csv', '.tsv', '.tab'}


def clipped(text, budget):
    return text if len(text) <= budget else text[:max(0, budget - len(TRUNCATION))] + TRUNCATION


def skill_prompt_parts(rows):
    parts = []
    remaining = 24000
    for row in rows:
        part = f"### 技能：{row['name']}\n" + clipped(row['body'], 6000)
        if len(part) > remaining:
            if remaining >= len(TRUNCATION):
                parts.append(clipped(part, remaining))
            break
        parts.append(part)
        remaining -= len(part) + 2
    return parts


def cli_chat_prompt(system, history):
    index = next((i for i in range(len(history) - 1, -1, -1) if history[i]['role'] == 'user'), None)
    latest = history[index]['content'] if index is not None else ''
    prior = history[:index] if index is not None else history
    # Keep the newest prior messages if the character budget is exhausted.
    context = '\n\n'.join(f"### {m['role']}\n{m['content']}" for m in prior[-10:])[-14000:]
    return system + '\n\n## 最近对话上下文\n' + context + '\n\n## 当前用户请求\n' + latest


PRESETS = [
    {'name': 'DeepSeek', 'base_url': 'https://api.deepseek.com/v1', 'model': 'deepseek-chat', 'models': ['deepseek-chat', 'deepseek-reasoner']},
    {'name': '硅基流动 SiliconFlow', 'base_url': 'https://api.siliconflow.cn/v1', 'model': 'deepseek-ai/DeepSeek-V3'},
    {'name': '智谱 GLM', 'base_url': 'https://open.bigmodel.cn/api/paas/v4', 'model': 'glm-4-plus'},
    {'name': 'OpenAI', 'base_url': 'https://api.openai.com/v1', 'model': 'gpt-4o-mini'},
    {'name': '本机 Ollama', 'base_url': 'http://127.0.0.1:11434/v1', 'model': 'qwen2.5:14b'},
]


def masked_provider(row):
    p = dict(row)
    key = p.pop('api_key')
    p['api_key_masked'] = ('sk-****' + key[-4:]) if len(key) > 4 else ('****' if key else '')
    p['has_key'] = bool(key)
    return p


SYNONYMS = [
    '差异表达 deseq2 edger deg differential volcano rna-seq rnaseq',
    '单细胞 scrna scanpy seurat single-cell cluster clustering 聚类',
    '富集 go kegg gsea enrichment clusterprofiler',
    '空间转录组 spatial visium', '蛋白 protein uniprot pdb alphafold structure',
    '变异 variant vcf gatk snp genome', '启动子 promoter motif cis tbtools',
    '热图 heatmap plot visualization', '宏基因组 metagenome microbiome 16s',
    '文献 pubmed literature paper citation',
]


def register(main):
    app, get_conn = main.app, main.get_conn

    def existing(conn, sid, uid, relative):
        path = main._workspace_file(conn, sid, uid, relative)
        if not path.is_file():
            raise HTTPException(404, '工作区文件不存在')
        return path

    main._existing_workspace_file = existing

    def attachments(conn, sid, uid, paths):
        parts = ['## 引用工作区文件']
        for relative in paths:
            path = existing(conn, sid, uid, relative)
            ext = path.suffix.lower()
            size = path.stat().st_size
            if ext in IMAGE_EXT:
                content = f'[图片文件，路径: {relative}]'
            elif ext == '.pdf':
                if size > 20 * 1024 * 1024:
                    content = '[PDF 大于 20 MB，未提取预览]'
                else:
                    try:
                        content = rag_store.extract_text(path.name, path.read_bytes())[:4000]
                    except ValueError as exc:
                        content = str(exc)
            elif ext in TEXT_EXT:
                with path.open(encoding='utf-8', errors='replace') as stream:
                    content = stream.read(4000)
            else:
                content = '[二进制文件]'
            parts.append(f'### {relative} ({size} bytes)\n{content}')
        return '\n\n'.join(parts)

    main._attachment_context = attachments

    @app.get('/api/files/raw')
    def raw(session_id: str, path: str, user=Depends(auth.current_user), conn=Depends(get_conn)):
        target = existing(conn, session_id, user['id'], path)
        return FileResponse(target, media_type=mimetypes.guess_type(target.name)[0] or 'application/octet-stream',
                            filename=target.name, content_disposition_type='inline',
                            headers={'Content-Security-Policy': 'sandbox'} if target.suffix.lower() == '.svg' else {})

    @app.get('/api/files/preview')
    def preview(session_id: str, path: str, user=Depends(auth.current_user), conn=Depends(get_conn)):
        target = existing(conn, session_id, user['id'], path)
        size = target.stat().st_size
        ext = target.suffix.lower()
        url = f'/api/files/raw?session_id={quote(session_id, safe="")}&path={quote(path, safe="")}'
        base = dict(ok=True, name=target.name, path=path, size=size)
        if ext in IMAGE_EXT:
            return base | dict(kind='image', mime=mimetypes.guess_type(target.name)[0], raw_url=url)
        if ext in {'.csv', '.tsv', '.tab'}:
            with target.open('rb') as stream:
                data = stream.read(512 * 1024)
            text = data.decode('utf-8-sig', errors='replace')
            try:
                delimiter = csv.Sniffer().sniff(text[:8192], delimiters=',\t').delimiter
            except csv.Error:
                delimiter = '\t' if ext != '.csv' else ','
            reader = csv.reader(io.StringIO(text), delimiter=delimiter)
            try:
                columns = next(reader, [])
                rows = []
                for row in reader:
                    rows.append(row)
                    if len(rows) > 100:
                        break
            except csv.Error as exc:
                raise HTTPException(400, '表格解析失败') from exc
            return base | dict(kind='table', delimiter=delimiter, columns=columns, rows=rows[:100], truncated=size > len(data) or len(rows) > 100)
        if ext == '.pdf':
            pages, content, truncated = None, '', False
            try:
                import fitz
                with fitz.open(target) as doc:
                    pages = len(doc)
                    for page in doc:
                        content += page.get_text()
                        if len(content) > 12000:
                            break
                truncated = len(content) > 12000
            except Exception:
                try:
                    from pypdf import PdfReader
                    doc = PdfReader(str(target))
                    pages = len(doc.pages)
                    for page in doc.pages:
                        content += page.extract_text() or ''
                        if len(content) > 12000:
                            break
                    truncated = len(content) > 12000
                except Exception:
                    content = '[PDF 预览不可用，请安装 PyMuPDF/pypdf 或下载查看]'
            return base | dict(kind='pdf', pages=pages, content=content[:12000], raw_url=url, truncated=truncated)
        if ext in TEXT_EXT:
            with target.open(encoding='utf-8', errors='replace') as stream:
                content = stream.read(40001)
            return base | dict(kind='text', language={'.py': 'python', '.r': 'r', '.sh': 'bash', '.md': 'markdown'}.get(ext, ext[1:]), content=content[:40000], truncated=len(content) > 40000)
        return base | dict(kind='binary', download_url=url)

    @app.post('/api/files/save-text')
    def save_text(request: Request, payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
        main._require_local_execution(request)
        target = main._workspace_file(conn, str(payload.get('session_id', '')), user['id'], str(payload.get('path', '')))
        content = payload.get('content', '')
        if not isinstance(content, str):
            raise HTTPException(400, 'content must be text')
        data = content.encode('utf-8')
        if len(data) > 5 * 1024 * 1024:
            raise HTTPException(413, '文本超过 5 MB')
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return dict(ok=True, path=payload['path'], size=len(data), abs_path=str(target))

    @app.get('/api/providers')
    def providers(user=Depends(auth.current_user), conn=Depends(get_conn)):
        return dict(ok=True, providers=[masked_provider(p) for p in conn.execute('SELECT * FROM api_providers WHERE user_id=? ORDER BY created_at', (user['id'],))], presets=PRESETS)

    @app.post('/api/providers')
    def provider_save(payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
        pid = str(payload.get('id') or 'provider-' + main.uuid.uuid4().hex)
        old = conn.execute('SELECT * FROM api_providers WHERE id=?', (pid,)).fetchone()
        if old and old['user_id'] != user['id']:
            raise HTTPException(404, 'Provider not found')
        values = dict(old) if old else dict(id=pid, user_id=user['id'], api_key='', enabled=1, created_at=db.now())
        for key in ('name', 'base_url', 'api_key', 'model', 'enabled'):
            if key in payload:
                values[key] = payload[key]
        for key in ('name', 'base_url', 'model'):
            if not isinstance(values.get(key), str) or not values[key].strip():
                raise HTTPException(400, key + ' is required')
            values[key] = values[key].strip()
        parsed = urlparse(values['base_url'])
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
            raise HTTPException(400, 'base_url must be an HTTP(S) URL without credentials')
        if not isinstance(values['api_key'], str):
            raise HTTPException(400, 'api_key must be text')
        values['enabled'] = int(bool(values['enabled']))
        conn.execute('INSERT INTO api_providers(id,user_id,name,base_url,api_key,model,enabled,created_at) VALUES(:id,:user_id,:name,:base_url,:api_key,:model,:enabled,:created_at) ON CONFLICT(id) DO UPDATE SET name=excluded.name,base_url=excluded.base_url,api_key=excluded.api_key,model=excluded.model,enabled=excluded.enabled', values)
        conn.commit()
        return dict(ok=True, provider=masked_provider(values))

    @app.delete('/api/providers/{provider_id}')
    def provider_delete(provider_id: str, user=Depends(auth.current_user), conn=Depends(get_conn)):
        cur = conn.execute('DELETE FROM api_providers WHERE id=? AND user_id=?', (provider_id, user['id']))
        conn.commit()
        if not cur.rowcount:
            raise HTTPException(404, 'Provider not found')
        return dict(ok=True)

    @app.get('/api/rag/docs')
    def docs(user=Depends(auth.current_user), conn=Depends(get_conn)):
        rows = [dict(r) for r in conn.execute('SELECT * FROM rag_docs WHERE user_id=? ORDER BY created_at DESC', (user['id'],))]
        return dict(ok=True, docs=rows, total_docs=len(rows), total_chunks=sum(r['chunk_count'] for r in rows))

    def ingest(conn, user, title, filename, data, source_type, source_ref=''):
        if len(data) > 20 * 1024 * 1024:
            raise HTTPException(413, '文档超过 20 MB')
        try:
            return rag_store.ingest_document(conn, user['id'], title, rag_store.extract_text(filename, data), source_type, source_ref)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post('/api/rag/upload')
    async def upload(file: UploadFile = File(...), title: str = Form(''), user=Depends(auth.current_user), conn=Depends(get_conn)):
        try:
            data = await file.read(20 * 1024 * 1024 + 1)
            return dict(ok=True, doc=ingest(conn, user, title or file.filename or '文档', file.filename or '', data, 'upload'))
        finally:
            await file.close()

    @app.post('/api/rag/import-workspace')
    def import_workspace(payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
        target = existing(conn, str(payload.get('session_id', '')), user['id'], str(payload.get('path', '')))
        with target.open('rb') as stream:
            data = stream.read(20 * 1024 * 1024 + 1)
        return dict(ok=True, doc=ingest(conn, user, target.name, target.name, data, 'workspace', f"{payload['session_id']}:{payload['path']}"))

    @app.post('/api/rag/import-pubmed')
    def import_pubmed(payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
        rid, pid = payload.get('report_id'), payload.get('project_id')
        if not rid and not pid:
            raise HTTPException(400, 'report_id or project_id is required')
        condition, value = ('r.id=?', rid) if rid else ('p.id=?', pid)
        if not rid and not conn.execute('SELECT id FROM literature_projects WHERE id=? AND user_id=?', (pid, user['id'])).fetchone():
            raise HTTPException(404, 'Project not found')
        rows = conn.execute('SELECT r.* FROM literature_reports r JOIN literature_projects p ON p.id=r.project_id WHERE p.user_id=? AND ' + condition, (user['id'], value)).fetchall()
        if rid and not rows:
            raise HTTPException(404, 'Report not found')
        result = []
        for row in rows:
            text = '\n\n'.join(str(row[k]) for k in ('title', 'authors', 'journal', 'year', 'abstract', 'summary', 'methods', 'findings', 'boundary'))
            result.append(rag_store.ingest_document(conn, user['id'], row['title'], text, 'pubmed', row['url'] or row['pmid'] or row['id']))
        return dict(ok=True, imported_count=len(result), docs=result)

    @app.delete('/api/rag/docs/{doc_id}')
    def delete_doc(doc_id: str, user=Depends(auth.current_user), conn=Depends(get_conn)):
        cur = conn.execute('DELETE FROM rag_docs WHERE id=? AND user_id=?', (doc_id, user['id']))
        conn.commit()
        if not cur.rowcount:
            raise HTTPException(404, 'Document not found')
        return dict(ok=True)

    @app.post('/api/rag/query')
    def rag_query(payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
        text = str(payload.get('query', '')).strip()
        try:
            k = max(1, min(50, int(payload.get('top_k', 5))))
        except (ValueError, TypeError):
            raise HTTPException(400, 'top_k must be an integer')
        return dict(ok=True, query=text, hits=rag_store.query(conn, user['id'], text, k))

    @app.post('/api/skills/recommend')
    def recommend(payload: dict = Body(...), user=Depends(auth.current_user), conn=Depends(get_conn)):
        query = str(payload.get('query', '')).lower().strip()
        terms = set(re.findall(r'[a-z0-9]+(?:[-_][a-z0-9]+)*|[\u3400-\u9fff]+', query))
        for group in SYNONYMS:
            words = group.split()
            if any((w in query if re.search('[\u3400-\u9fff]', w) else w in terms) for w in words):
                terms.update(words)
        try:
            limit = max(1, min(50, int(payload.get('limit', 8))))
        except (ValueError, TypeError):
            raise HTTPException(400, 'limit must be an integer')
        results = []
        for row in conn.execute('SELECT id,name,category,author,description,tags FROM skills'):
            score, matched = 0, set()
            for field, weight in (('name', 4), ('tags', 3), ('category', 2), ('description', 1.5)):
                text = row[field].lower()
                for term in terms:
                    if term and (term in text if re.search('[\u3400-\u9fff]', term) else re.search(r'(?<![a-z0-9])' + re.escape(term) + r'(?![a-z0-9])', text)):
                        score += weight
                        matched.add(term)
            if score:
                result = dict(row)
                try:
                    result['tags'] = json.loads(result['tags'])
                except ValueError:
                    pass
                results.append(result | dict(score=score, matched_terms=sorted(matched)))
        return dict(ok=True, skills=sorted(results, key=lambda s: (-s['score'], s['name']))[:limit])

    @app.post('/api/sessions/{session_id}/report')
    def report(session_id: str, payload: dict = Body(default={}), user=Depends(auth.current_user), conn=Depends(get_conn)):
        session = main._get_session(conn, session_id, user['id'])
        if payload.get('format', 'markdown') != 'markdown':
            raise HTTPException(400, 'Only markdown is supported')
        root = main._workspace(session_id, conn=conn)
        messages = conn.execute('SELECT * FROM messages WHERE session_id=? ORDER BY id', (session_id,)).fetchall()
        tasks = conn.execute('SELECT * FROM tasks WHERE session_id=? AND user_id=? ORDER BY started_at', (session_id, user['id'])).fetchall()
        ids = json.loads(session['selected_skills'] or '[]')
        skills = [r['name'] for r in conn.execute('SELECT id,name FROM skills') if r['id'] in ids]
        # Bounded traversal, never follow symlink directories or enumerate large datasets recursively.
        files = []
        import os
        for directory, dirs, names in os.walk(root, followlinks=False):
            depth = len(Path(directory).relative_to(root).parts)
            dirs[:] = sorted(d for d in dirs if not (Path(directory) / d).is_symlink())[:40] if depth < 2 else []
            for name in sorted(names):
                target = Path(directory) / name
                if target.is_symlink() or not target.resolve().is_relative_to(root.resolve()):
                    continue
                files.append(target)
                if len(files) >= 40:
                    break
            if len(files) >= 40:
                break
        title = str(payload.get('title') or session['title'] or '科学分析报告').replace('\n', ' ')
        parts = [f'# {title}', '## 1. 研究目标与分析配置',
                 f"- 会话：{session['title']}（{session_id}）\n- 模型：{session['model']}\n- 计算环境：{session['compute']}\n- 工作区：`{root}`\n- 挂载技能：{'、'.join(skills) or '无'}",
                 '## 2. 关键对话与分析结论']
        for i, message in enumerate(messages, 1):
            label = '用户目标' if message['role'] == 'user' else '助手结论 / 关键发现'
            content = message['content'].strip() or '（无文本内容）'
            parts.append(f"### {i}. {label}\n{content[:1600]}" + ('\n[对话内容节选]' if len(content) > 1600 else ''))
        parts.append('## 3. 代码与计算任务记录')
        parts.extend(f"- {t['name']} | 状态：{t['status']} | 耗时：{t['duration'] or '未记录'} | 环境：{t['env'] or '未记录'} | 开始：{t['started_at']}" for t in tasks)
        if not tasks:
            parts.append('暂无计算任务记录。')
        parts.append('## 4. 工作区产物清单')
        for target in files:
            kind = '图表' if target.suffix.lower() in IMAGE_EXT | {'.pdf'} else '表格' if target.suffix.lower() in {'.csv', '.tsv', '.tab'} else '脚本' if target.suffix.lower() in {'.py', '.r', '.sh', '.js'} else '文件'
            parts.append(f'- [{kind}] `{target.relative_to(root).as_posix()}`（{target.stat().st_size} bytes）')
        parts.extend(['## 5. 复现说明', f'1. 在工作区 `{root}` 中检查输入文件与脚本。\n2. 按任务记录确认软件环境、参数与执行顺序。\n3. 对照表格和图表核查结果；对话结论为会话记录节选，未经独立科学验证。\n\n生成时间：{db.now()}。产物最多列出 40 个文件，遍历深度不超过 2。'])
        markdown = '\n\n'.join(parts) + '\n'
        path = None
        if payload.get('save_to_workspace', True):
            path = 'reports/report-' + datetime.now().strftime('%Y%m%d-%H%M%S') + '.md'
            target = main._workspace_file(conn, session_id, user['id'], path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(markdown, encoding='utf-8')
        return dict(ok=True, title=title, path=path, markdown=markdown, message_count=len(messages), task_count=len(tasks), file_count=len(files))
