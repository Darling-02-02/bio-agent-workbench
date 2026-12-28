import io
import unittest

from app import db, rag_store
from enhancement_support import BackendCase


class RagTests(BackendCase):
    async def test_bilingual_bm25_and_isolation(self):
        tokens = rag_store.tokenize('TP53 DESeq2 RNA-seq 单细胞聚类')
        for term in ('tp53', 'deseq2', 'rna-seq', '单', '细胞', '聚类'):
            self.assertIn(term, tokens)
        doc = rag_store.ingest_document(self.conn, self.uid, 'RNA analysis', 'RNA-seq DESeq2 差异表达 TP53\n单细胞聚类 scanpy', 'text')
        for query in ('差异表达', 'TP53 RNA-seq', '单细胞'):
            hits = rag_store.query(self.conn, self.uid, query)
            self.assertEqual(hits[0]['doc_id'], doc['id'])
            self.assertIn(hits[0]['snippet'], hits[0]['text'])
        self.assertEqual(rag_store.query(self.conn, self.uid + 999, 'TP53'), [])
        self.assertEqual(rag_store.query(self.conn, self.uid, 'unrelatedzz'), [])
        chunks = rag_store.chunk_text(('Paragraph sentence.\n' * 200))
        self.assertTrue(all(len(c) <= 650 for c in chunks))

    async def test_upload_pdf_txt_md_docx_and_delete(self):
        import fitz
        pdf = fitz.open()
        page = pdf.new_page()
        page.insert_text((72, 72), 'TP53 cancer RNA-seq')
        data = pdf.tobytes()
        pdf.close()
        from docx import Document
        docx = Document()
        docx.add_paragraph('TP53 protein')
        output = io.BytesIO()
        docx.save(output)
        for filename, content in [('paper.pdf', data), ('notes.txt', b'TP53 cancer'), ('notes.md', '# 单细胞 TP53'.encode()), ('paper.docx', output.getvalue())]:
            response = await self.client.post('/api/rag/upload', files={'file': (filename, content)}, data={'title': filename})
            self.assertEqual(response.status_code, 200, response.text)
            doc = response.json()['doc']
            self.assertGreater(doc['chunk_count'], 0)
            result = await self.client.post('/api/rag/query', json={'query': 'TP53'})
            self.assertTrue(result.json()['hits'])
            self.assertEqual((await self.client.delete('/api/rag/docs/' + doc['id'])).status_code, 200)
            self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM rag_chunks WHERE doc_id=?', (doc['id'],)).fetchone()[0], 0)
        self.assertEqual((await self.client.get('/api/rag/docs')).json()['total_docs'], 0)
        bad = await self.client.post('/api/rag/upload', files={'file': ('bad.pdf', b'invalid')})
        self.assertEqual(bad.status_code, 400)

    async def test_pubmed_workspace_import_and_ownership(self):
        ts = db.now()
        self.conn.execute('INSERT INTO literature_projects(id,user_id,name,created_at) VALUES(?,?,?,?)', ('proj', self.uid, '文献', ts))
        self.conn.execute('INSERT INTO literature_reports(id,project_id,title,abstract,created_at) VALUES(?,?,?,?,?)', ('rep', 'proj', 'TP53 study', 'RNA-seq 差异表达', ts))
        self.conn.commit()
        for payload in ({'report_id': 'rep'}, {'project_id': 'proj'}):
            result = await self.client.post('/api/rag/import-pubmed', json=payload)
            self.assertEqual(result.json()['imported_count'], 1)
        self.file('notes.md', 'TP53 single-cell 聚类')
        result = await self.client.post('/api/rag/import-workspace', json={'session_id': self.sid, 'path': 'notes.md'})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()['doc']['source_type'], 'workspace')
        self.assertEqual((await self.client.post('/api/rag/import-workspace', json={'session_id': self.sid, 'path': '../secret.md'})).status_code, 400)
        self.assertEqual((await self.client.post('/api/rag/import-pubmed', json={'report_id': 'missing'})).status_code, 404)
        other = self.conn.execute("INSERT INTO users(email,name,password_hash,salt,created_at) VALUES('other@local','other','','',?)", (ts,)).lastrowid
        private = rag_store.ingest_document(self.conn, other, 'private', 'secret TP53', 'text')
        self.assertEqual((await self.client.delete('/api/rag/docs/' + private['id'])).status_code, 404)
        self.assertNotIn(private['id'], [d['id'] for d in (await self.client.get('/api/rag/docs')).json()['docs']])


if __name__ == '__main__':
    unittest.main()
