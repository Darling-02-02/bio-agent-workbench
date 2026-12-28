"""Local, user-scoped document extraction and bilingual BM25 retrieval."""
import json
import math
import re
import uuid
from collections import Counter
from io import BytesIO
from pathlib import Path

from . import db

MAX_TEXT = 2 * 1024 * 1024
TEXT_EXTENSIONS = {'.md', '.txt', '.tsv', '.csv', '.json', '.fa', '.fasta', '.gff', '.gff3', '.py', '.r', '.log'}


def extract_text(filename: str, data: bytes) -> str:
    ext = Path(filename).suffix.lower()
    if ext == '.pdf':
        errors = []
        try:
            import fitz
            parts = []
            length = 0
            with fitz.open(stream=data, filetype='pdf') as doc:
                for page in doc:
                    part = page.get_text()[:MAX_TEXT - length]
                    parts.append(part)
                    length += len(part)
                    if length >= MAX_TEXT:
                        break
            return '\n'.join(parts)[:MAX_TEXT]
        except Exception as exc:
            errors.append(type(exc).__name__)
        try:
            from pypdf import PdfReader
            parts = []
            length = 0
            for page in PdfReader(BytesIO(data)).pages:
                part = (page.extract_text() or '')[:MAX_TEXT - length]
                parts.append(part)
                length += len(part)
                if length >= MAX_TEXT:
                    break
            return '\n'.join(parts)[:MAX_TEXT]
        except Exception as exc:
            raise ValueError('PDF 提取失败，请安装 PyMuPDF 或 pypdf，或检查 PDF 是否有效：' + ', '.join(errors + [type(exc).__name__])) from exc
    if ext == '.docx':
        try:
            from docx import Document
            doc = Document(BytesIO(data))
            return '\n'.join([p.text for p in doc.paragraphs] + ['\t'.join(c.text for c in row.cells) for table in doc.tables for row in table.rows])[:MAX_TEXT]
        except Exception as exc:
            raise ValueError('DOCX 提取失败，请检查文件或安装 python-docx') from exc
    if ext not in TEXT_EXTENSIONS:
        raise ValueError('不支持的文档格式：' + ext)
    return data.decode('utf-8-sig', errors='replace')[:MAX_TEXT]


def chunk_text(text: str, size: int = 650, overlap: int = 120) -> list[str]:
    if size <= 0 or overlap < 0 or overlap >= size:
        raise ValueError('Require 0 <= overlap < size')
    chunks = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            boundaries = list(re.finditer(r'\n|[。！？.!?]\s*', text[start + size // 2:end]))
            if boundaries:
                end = start + size // 2 + boundaries[-1].end()
        part = text[start:end].strip()
        if part:
            chunks.append(part)
        if end >= len(text):
            break
        start = max(start + 1, end - overlap)
    return chunks


def tokenize(text: str) -> list[str]:
    tokens = re.findall(r'[a-z0-9]+(?:[-_][a-z0-9]+)*', text.lower())
    for run in re.findall(r'[\u3400-\u9fff]+', text):
        tokens.extend(run)
        tokens.extend(run[i:i + 2] for i in range(len(run) - 1))
    return tokens


def ingest_document(conn, user_id, title, text, source_type, source_ref='') -> dict:
    text = text[:MAX_TEXT]
    chunks = chunk_text(text)
    if not chunks:
        raise ValueError('文档没有可索引的文本（扫描 PDF 需要先 OCR）')
    doc = dict(id='rag-' + uuid.uuid4().hex, user_id=user_id, title=title, source_type=source_type,
               source_ref=source_ref, char_count=len(text), chunk_count=len(chunks), created_at=db.now())
    with conn:
        conn.execute('INSERT INTO rag_docs(id,user_id,title,source_type,source_ref,char_count,chunk_count,created_at) VALUES(:id,:user_id,:title,:source_type,:source_ref,:char_count,:chunk_count,:created_at)', doc)
        conn.executemany('INSERT INTO rag_chunks(doc_id,chunk_index,text,tokens,created_at) VALUES(?,?,?,?,?)',
                         [(doc['id'], i, chunk, json.dumps(Counter(tokenize(chunk)), ensure_ascii=False), doc['created_at']) for i, chunk in enumerate(chunks)])
    return doc


def query(conn, user_id, query_text, top_k=5) -> list[dict]:
    terms = set(tokenize(query_text))
    if not terms:
        return []
    rows = conn.execute('SELECT c.*,d.title,d.source_type,d.source_ref FROM rag_chunks c JOIN rag_docs d ON d.id=c.doc_id WHERE d.user_id=?', (user_id,)).fetchall()
    if not rows:
        return []
    counts = [json.loads(r['tokens']) for r in rows]
    lengths = [sum(c.values()) for c in counts]
    avg = sum(lengths) / len(rows) or 1
    df = {t: sum(t in c for c in counts) for t in terms}
    hits = []
    for row, freq, length in zip(rows, counts, lengths):
        score = sum(math.log(1 + (len(rows) - df[t] + .5) / (df[t] + .5)) * freq.get(t, 0) * 2.5 /
                    (freq.get(t, 0) + 1.5 * (.25 + .75 * length / avg)) for t in terms)
        if score > 0:
            content = row['text']
            positions = [content.lower().find(t) for t in terms if t in content.lower()]
            offset = max(0, min(positions, default=0) - 80)
            hits.append({k: row[k] for k in ('doc_id', 'title', 'source_type', 'source_ref', 'chunk_index')} |
                        {'score': round(score, 6), 'snippet': content[offset:offset + 450], 'text': content})
    return sorted(hits, key=lambda h: (-h['score'], h['doc_id'], h['chunk_index']))[:max(1, min(int(top_k), 50))]
