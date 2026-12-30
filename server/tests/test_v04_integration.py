"""v0.4 contracts through authenticated ASGI and MCP, using only local fixtures."""
import csv
import importlib.util
import json
import os
from pathlib import Path
from unittest.mock import AsyncMock, patch

import numpy as np

from app import bio_pipelines, bio_struct_mcp as bio, config, db, main
from enhancement_support import BackendCase


class V04IntegrationTests(BackendCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.execution = patch.dict(os.environ, {'YCFS_ENABLE_LOCAL_EXECUTION': '1'})
        self.execution.start()
        self.addCleanup(self.execution.stop)

    def bulk_inputs(self):
        rng = np.random.default_rng(12)
        counts = rng.poisson(100, (120, 8))
        counts[:15, 4:] = rng.poisson(1500, (15, 4))
        counts[15:30, :4] = rng.poisson(1500, (15, 4))
        with (self.ws/'counts.tsv').open('w', newline='', encoding='utf-8') as handle:
            w = csv.writer(handle, delimiter='\t')
            w.writerow(['gene', *[f'S{i}' for i in range(8)]])
            w.writerows([(f'G{i}', *row) for i, row in enumerate(counts)])
        self.file('meta.tsv', 'sample\tgroup\n'+'\n'.join(f'S{i}\t'+('case' if i >= 4 else 'control') for i in range(8)))
        return {'counts_path': 'counts.tsv', 'meta_path': 'meta.tsv', 'case_group': 'case', 'control_group': 'control'}

    def relative(self, value):
        self.assertIsInstance(value, str)
        self.assertNotIn('\\', value)
        self.assertFalse(Path(value).is_absolute())
        self.assertNotIn('..', value.split('/'))
        self.assertTrue((self.ws/value).resolve().is_relative_to(self.ws.resolve()))

    async def test_catalog_and_real_pipeline_raw_artifacts_and_task_history(self):
        catalog = await self.client.get('/api/pipelines/catalog')
        self.assertEqual(catalog.status_code, 200)
        self.assertEqual(catalog.json()['pipelines'], bio_pipelines.PIPELINE_CATALOG)
        for pipeline in catalog.json()['pipelines']:
            self.assertTrue({'id', 'name', 'category', 'description', 'inputs', 'outputs', 'default_params'} <= pipeline.keys())
            self.assertIsInstance(pipeline['inputs'], list)
            self.assertIsInstance(pipeline['default_params'], dict)
        response = await self.client.post('/api/pipelines/run', json={
            'session_id': self.sid, 'pipeline_id': 'bulk_rnaseq_deg', 'params': self.bulk_inputs()})
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertTrue(result['ok'])
        self.relative(result['run_dir'])
        self.relative(result['manifest_path'])
        self.assertEqual(result['qc_summary']['n_samples'], 8)
        self.assertEqual(len(result['figures']), 2)
        self.assertTrue(any(p.endswith('/deg_sig.tsv') for p in result['tables']))
        for path in result['tables']:
            self.relative(path)
        for figure in result['figures']:
            self.relative(figure['path']); self.relative(figure['svg_path'])
            self.assertTrue(figure['audit']['background_ok'])
            self.assertFalse(figure['audit']['viridis_rainbow_detected'])
            raw = await self.client.get('/api/files/raw', params={'session_id': self.sid, 'path': figure['path']})
            self.assertEqual(raw.status_code, 200)
            self.assertTrue(raw.content.startswith(b'\x89PNG\r\n\x1a\n'))
        manifest = json.loads((self.ws/result['manifest_path']).read_text(encoding='utf-8'))
        self.assertEqual(manifest['pipeline_id'], 'bulk_rnaseq_deg')
        task = self.conn.execute('SELECT * FROM tasks WHERE id=?', (result['task_id'],)).fetchone()
        self.assertEqual((task['user_id'], task['session_id'], task['kind'], task['status']), (self.uid, self.sid, 'pipeline', '成功'))
        history = (await self.client.get('/api/tasks')).json()
        self.assertIn(result['task_id'], str(history))

    async def test_auto_reproduce_normalizes_paths_and_preserves_round_errors(self):
        ref = self.file('reference.png', b'reference fixture; generator is mocked')
        data = self.file('data.tsv', 'x\ty\n1\t2\n')
        mock = AsyncMock(return_value={
            'ok': True, 'passed': True, 'final_png': str(self.ws/'results'/'plot.png'),
            'final_svg': 'results\\plot.svg', 'final_script': str(self.ws/'scripts'/'plot.py'),
            'data_schema': {'path': str(data)}, 'rounds': [{
                'round': 1, 'png_path': str(self.ws/'results'/'plot_r1.png'),
                'svg_path': 'results\\plot_r1.svg', 'script_path': 'scripts\\plot_r1.py',
                'audit': {'passed': True}}]})
        with patch.object(main.auto_plot_loop, 'run_auto_plot_loop', mock):
            response = await self.client.post('/api/plot/auto-reproduce', json={
                'session_id': self.sid, 'reference_path': 'reference.png', 'data_path': 'data.tsv',
                'user_prompt': 'Plot x against y', 'output_stem': 'plot', 'agent_id': 'codex', 'max_rounds': 2, 'pass_score': 80})
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        for key in ('final_png', 'final_svg', 'final_script'):
            self.relative(result[key])
        for key in ('png_path', 'svg_path', 'script_path'):
            self.relative(result['rounds'][0][key])
        self.assertEqual(mock.await_args.kwargs['work_dir'], self.ws)
        self.assertEqual(mock.await_args.kwargs['reference_path'], ref.resolve())
        self.assertEqual(mock.await_args.kwargs['data_path'], data.resolve())
        self.assertEqual(result['data_schema']['path'], 'data.tsv')
        mock.return_value = {'ok': False, 'passed': False, 'final_png': None, 'final_svg': None,
                             'final_script': None, 'rounds': [{'round': 1, 'error': 'SyntaxError: invalid syntax',
                             'png_path': 'results/p_r1.png', 'svg_path': 'results/p_r1.svg', 'script_path': 'scripts/p_r1.py'}]}
        with patch.object(main.auto_plot_loop, 'run_auto_plot_loop', mock):
            response = await self.client.post('/api/plot/auto-reproduce', json={'session_id': self.sid, 'reference_path': 'reference.png'})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()['ok'])
        self.assertIn('SyntaxError', response.json()['rounds'][0]['error'])

    async def test_auto_reproduce_rejects_missing_and_escaping_paths(self):
        self.file('reference.png', b'placeholder')
        with patch.object(main.auto_plot_loop, 'run_auto_plot_loop', AsyncMock()) as run:
            for bad in ('../secret.png', '..\\secret.png', str(self.root/'secret.png'), 'missing.png', ''):
                response = await self.client.post('/api/plot/auto-reproduce', json={'session_id': self.sid, 'reference_path': bad})
                self.assertEqual(response.status_code, 400, response.text)
            response = await self.client.post('/api/plot/auto-reproduce', json={'session_id': self.sid, 'reference_path': 'reference.png', 'data_path': '../secret.tsv'})
            self.assertEqual(response.status_code, 400)
            run.assert_not_awaited()

    async def test_export_report_real_files_and_default_author(self):
        self.file('results/summary.tsv', 'gene\tpadj\nFKBP5\t0.001\n')
        self.conn.execute('INSERT INTO messages(session_id,role,content,created_at) VALUES(?,?,?,?)',
                          (self.sid, 'user', 'Analyze glucocorticoid response', db.now()))
        self.conn.commit()
        with patch.dict(os.environ, {'YCFS_ENABLE_LOCAL_EXECUTION': '0'}):
            response = await self.client.post(f'/api/sessions/{self.sid}/export-report', json={'formats': ['html', 'markdown', 'docx'], 'report_slug': 'integration'})
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertTrue(result['ok'])
        self.assertIn('html', result['files']); self.assertIn('markdown', result['files'])
        if importlib.util.find_spec('docx'):
            self.assertIn('docx', result['files'])
        for kind, path in result['files'].items():
            self.relative(path)
            raw = await self.client.get('/api/files/raw', params={'session_id': self.sid, 'path': path})
            self.assertEqual(raw.status_code, 200)
            self.assertGreater(len(raw.content), 100)
            if kind == 'docx': self.assertTrue(raw.content.startswith(b'PK'))
            else: self.assertIn('glucocorticoid', raw.text)
        invalid = await self.client.post(f'/api/sessions/{self.sid}/export-report', json={'formats': ['pdf']})
        self.assertEqual(invalid.status_code, 400)

    async def test_execution_gate_ownership_auth_and_bad_parameters(self):
        calls = [('/api/pipelines/run', {'session_id': self.sid, 'pipeline_id': 'bulk_rnaseq_deg'}),
                 ('/api/plot/auto-reproduce', {'session_id': self.sid, 'reference_path': 'r.png'})]
        with patch.dict(os.environ, {'YCFS_ENABLE_LOCAL_EXECUTION': '0'}):
            for route, payload in calls:
                self.assertEqual((await self.client.post(route, json=payload)).status_code, 403)
        other = db.create_user(self.conn, 'foreign-v04@example.com', 'Foreign', 'password123')
        self.conn.execute('UPDATE sessions SET user_id=? WHERE id=?', (other['id'], self.sid)); self.conn.commit()
        for route, payload in calls:
            self.assertEqual((await self.client.post(route, json=payload)).status_code, 404)
        self.assertEqual((await self.client.post(f'/api/sessions/{self.sid}/export-report', json={})).status_code, 404)
        self.client.cookies.clear()
        self.assertEqual((await self.client.get('/api/pipelines/catalog')).status_code, 401)
        for route, payload in calls:
            self.assertEqual((await self.client.post(route, json=payload)).status_code, 401)
        self.assertEqual((await self.client.post(f'/api/sessions/{self.sid}/export-report', json={})).status_code, 401)

    async def test_mcp_catalog_run_and_workspace_rejection(self):
        listed = await bio.handle_request({'id': 1, 'method': 'tools/call', 'params': {'name': 'list_bio_pipelines'}})
        self.assertFalse(listed['result']['isError'])
        self.assertEqual(json.loads(listed['result']['content'][0]['text'])['pipelines'], bio_pipelines.PIPELINE_CATALOG)
        ran = await bio.handle_request({'id': 2, 'method': 'tools/call', 'params': {'name': 'run_bio_pipeline', 'arguments': {
            'work_dir': str(self.ws), 'pipeline_id': 'pathway_enrichment_sop',
            'params': {'genes': ['FKBP5', 'TSC22D3', 'ZBTB16', 'PER1', 'SGK1', 'DUSP1']}}}})
        self.assertFalse(ran['result']['isError'], ran)
        result = json.loads(ran['result']['content'][0]['text'])
        self.assertTrue(result['ok']); self.assertTrue(Path(result['manifest_path']).is_file())
        for path in (str(self.root), str(self.ws/'..'/'..'/'escape')):
            with self.assertRaisesRegex(ValueError, 'allowed workspaces'):
                bio.run_bio_pipeline({'work_dir': path, 'pipeline_id': 'pathway_enrichment_sop', 'params': {'genes': ['FKBP5']}})
        with self.assertRaisesRegex(ValueError, 'params'):
            bio.run_bio_pipeline({'work_dir': str(self.ws), 'pipeline_id': 'pathway_enrichment_sop', 'params': []})
