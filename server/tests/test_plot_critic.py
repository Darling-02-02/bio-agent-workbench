import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw

from app.plot_critic import audit_generated_figure, extract_reference_visual_spec
from app import bio_struct_mcp as bio, config, main
from enhancement_support import BackendCase


class PlotCriticTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def figure(self, name="reference.png", size=(1600, 800), colors=("#E64B35", "#3C5488"), rows=1):
        image = Image.new("RGB", size, "white")
        draw = ImageDraw.Draw(image)
        w, h = size
        for row in range(rows):
            top, bottom = int((row + .15) * h / rows), int((row + .85) * h / rows)
            for col, color in enumerate(colors):
                left, right = int((col + .15) * w / len(colors)), int((col + .85) * w / len(colors))
                draw.rectangle((left, top, right, bottom), fill=color)
                draw.line((left, top, left, bottom, right, bottom), fill="#1E293B", width=5)
        path = self.root / name
        image.save(path)
        return path

    def viridis(self, name="viridis.png", background="#EAEAF2", clipping=True, colors=None):
        image = Image.new("RGB", (1200, 700), background)
        draw = ImageDraw.Draw(image)
        for i, color in enumerate(colors or ["#440154", "#21918C", "#FDE725"]):
            draw.rectangle((100 + i * 310, 130, 330 + i * 310, 570), fill=color)
        if clipping:
            draw.rectangle((1195, 200, 1199, 350), fill="black")
        path = self.root / name
        image.save(path)
        return path

    def test_extract_reference_visual_spec_palette_and_grid(self):
        result = extract_reference_visual_spec(self.figure())
        self.assertEqual((result["width"], result["height"]), (1600, 800))
        self.assertEqual(result["aspect_ratio"], 2.0)
        self.assertEqual(result["background_type"], "white")
        self.assertEqual(result["background_hex"], "#FFFFFF")
        self.assertGreaterEqual(result["estimated_cols"], 2)
        self.assertEqual(result["estimated_rows"], 1)
        for expected in [(230, 75, 53), (60, 84, 136)]:
            recovered = [tuple(int(c[i:i + 2], 16) for i in (1, 3, 5)) for c in result["palette_hex"]]
            self.assertLess(min(np.linalg.norm(np.array(c) - expected) for c in recovered), 5)
        self.assertEqual(set(result["palette_hex"][:2]), {"#E64B35", "#3C5488"})
        self.assertAlmostEqual(sum(c["pixel_share_pct"] for c in result["palette_shares"]), 100, places=2)
        self.assertEqual(result["neutral_ink_hex"], "#1E293B")
        self.assertEqual(result["figsize_inches"], [7.0, 3.5])
        self.assertEqual(result["dpi"], 300)
        for token in ["#E64B35", "#3C5488", "#FFFFFF", "viridis", "副标题", "页脚", "1×2"]:
            self.assertIn(token, result["visual_spec_prompt"])

    def test_audit_detects_viridis_and_gray_bg_and_clipping(self):
        result = audit_generated_figure(self.viridis())
        self.assertTrue(result["viridis_rainbow_detected"])
        self.assertFalse(result["background_ok"])
        self.assertTrue(result["edge_clipping_risk"])
        self.assertFalse(result["passed"])
        codes = {i["code"] for i in result["issues"]}
        self.assertTrue({"viridis_rainbow_drift", "muddy_background", "edge_clipping"} <= codes)
        for token in ["viridis", "facecolor", "裁切"]:
            self.assertIn(token, result["revision_prompt"])

    def test_audit_against_reference_high_vs_low_similarity(self):
        reference = self.figure()
        good = audit_generated_figure(self.figure("matching.png"), reference)
        bad = audit_generated_figure(self.figure("drift.png", size=(1000, 1300), colors=("#00FF00", "#FF00FF"), rows=2), reference)
        self.assertTrue(good["passed"], good)
        self.assertGreaterEqual(good["similarity_score"], 80)
        self.assertEqual(good["palette_distance"], 0)
        self.assertEqual(good["layout_similarity"], 100)
        self.assertEqual(good["aspect_ratio_delta"], 0)
        self.assertFalse(bad["passed"], bad)
        self.assertLess(bad["similarity_score"], 72)
        self.assertGreater(bad["palette_distance"], 20)
        self.assertGreater(bad["aspect_ratio_delta"], .15)
        self.assertIn("figsize", bad["revision_prompt"])
        self.assertIn("#E64B35", bad["revision_prompt"])
        self.assertIn("subplots", bad["revision_prompt"])

    def test_reference_allows_its_own_viridis_and_tinted_background(self):
        reference = self.viridis("ref.png", clipping=False)
        result = audit_generated_figure(reference, reference)
        self.assertTrue(result["viridis_rainbow_detected"])
        self.assertTrue(result["reference_palette_exception"])
        self.assertTrue(result["background_ok"])
        self.assertTrue(result["passed"], result)
        self.assertEqual(result["issues"], [])

    def test_jet_requires_all_signature_colors_and_reference_family_matches(self):
        jet = self.viridis("jet.png", "white", False, ["#FF0000", "#00FFFF", "#0000FF"])
        partial = self.viridis("partial.png", "white", False, ["#440154", "#21918C", "#E64B35"])
        ref = self.viridis("ref.png", "white", False)
        self.assertTrue(audit_generated_figure(jet)["viridis_rainbow_detected"])
        self.assertFalse(audit_generated_figure(partial)["viridis_rainbow_detected"])
        result = audit_generated_figure(jet, ref)
        self.assertFalse(result["reference_palette_exception"])
        self.assertIn("viridis_rainbow_drift", {i["code"] for i in result["issues"]})

    def test_blank_and_monochrome_images_are_json_safe(self):
        path = self.root / "blank.png"
        Image.new("RGB", (1100, 650), "white").save(path)
        spec = extract_reference_visual_spec(path)
        self.assertEqual(spec["palette_hex"], [])
        self.assertIsNone(spec["neutral_ink_hex"])
        self.assertEqual((spec["estimated_rows"], spec["estimated_cols"]), (1, 1))
        audit = audit_generated_figure(path, path)
        self.assertFalse(audit["passed"])
        self.assertEqual(audit["whitespace_ratio"], 1)
        self.assertIn("nearly_blank", {i["code"] for i in audit["issues"]})
        json.dumps({"spec": spec, "audit": audit}, allow_nan=False)
        mono = self.figure("mono.png", colors=("#222222", "#555555"))
        self.assertEqual(extract_reference_visual_spec(mono)["palette_hex"], [])
        self.assertTrue(audit_generated_figure(mono, mono)["passed"])

    def test_two_by_two_grid_and_heavy_grid_detection(self):
        spec = extract_reference_visual_spec(self.figure(rows=2))
        self.assertGreaterEqual(spec["estimated_rows"], 2)
        self.assertGreaterEqual(spec["estimated_cols"], 2)
        image = Image.new("RGB", (1200, 700), "white")
        draw = ImageDraw.Draw(image)
        for y in range(100, 600, 50):
            draw.line((100, y, 1100, y), fill="#999999", width=5)
        path = self.root / "grid.png"
        image.save(path)
        self.assertTrue(extract_reference_visual_spec(path)["heavy_grid_detected"])

    def test_white_canvas_tinted_axes_and_dark_reference(self):
        image = Image.new("RGB", (1200, 700), "white")
        ImageDraw.Draw(image).rectangle((100, 100, 1100, 600), fill="#EAEAF2")
        path = self.root / "axes.png"
        image.save(path)
        self.assertFalse(audit_generated_figure(path)["background_ok"])
        dark = self.root / "dark.png"
        image = Image.new("RGB", (1200, 700), "#101010")
        ImageDraw.Draw(image).rectangle((150, 100, 1000, 580), fill="#E64B35")
        image.save(dark)
        self.assertEqual(extract_reference_visual_spec(dark)["background_type"], "dark")
        self.assertTrue(audit_generated_figure(dark, dark)["background_ok"])

    def test_thin_original_border_clipping_and_small_resolution(self):
        path = self.figure()
        with Image.open(path) as source:
            image = source.copy()
        ImageDraw.Draw(image).line((1599, 100, 1599, 500), fill="black", width=1)
        image.save(path)
        self.assertTrue(audit_generated_figure(path)["edge_clipping_risk"])
        small = self.figure("small.png", (400, 200))
        result = audit_generated_figure(small)
        self.assertFalse(result["resolution_ok"])
        self.assertIn("dpi=300", result["revision_prompt"])

    def test_lossy_and_grayscale_inputs_and_determinism(self):
        for extension in ("jpg", "webp"):
            path = self.figure("reference." + extension)
            first = extract_reference_visual_spec(str(path))
            self.assertEqual(first, extract_reference_visual_spec(path))
            self.assertEqual(first["background_type"], "white")
            self.assertGreaterEqual(len(first["palette_hex"]), 2)
        path = self.root / "gray.png"
        Image.new("L", (20, 10), 255).save(path)
        self.assertEqual(extract_reference_visual_spec(path)["aspect_ratio"], 2)
        Image.new("RGB", (1, 1), "white").save(path)
        self.assertEqual(extract_reference_visual_spec(path)["palette_hex"], [])

    def test_layout_score_reacts_to_geometry_at_fixed_aspect(self):
        reference = self.figure()
        different = self.figure("different.png", rows=2)
        result = audit_generated_figure(different, reference)
        self.assertLess(result["layout_similarity"], 99)
        self.assertIn("layout_drift", {i["code"] for i in result["issues"]})

    def test_invalid_files_raise_useful_standard_errors(self):
        with self.assertRaises(FileNotFoundError):
            extract_reference_visual_spec(self.root / "missing.png")
        path = self.root / "invalid.png"
        path.write_text("not an image", encoding="utf-8")
        with self.assertRaises(OSError):
            audit_generated_figure(path)


class PlotCriticIntegrationTests(BackendCase):
    def workspace_figure(self, name='reference.png', root=None):
        path = (root or self.ws) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        image = Image.new('RGB', (1600, 800), 'white')
        draw = ImageDraw.Draw(image)
        draw.rectangle((120, 120, 650, 650), fill='#E64B35')
        draw.rectangle((950, 120, 1480, 650), fill='#3C5488')
        image.save(path)
        return path

    async def test_mcp_lists_and_executes_both_workspace_image_tools(self):
        reference = self.workspace_figure()
        generated = self.workspace_figure('generated.png')
        listed = await bio.handle_request({'id': 1, 'method': 'tools/list'})
        tools = {t['name']: t for t in listed['result']['tools']}
        self.assertIn('extract_reference_visual_spec', tools)
        self.assertIn('audit_generated_figure', tools)
        self.assertEqual(tools['extract_reference_visual_spec']['inputSchema']['required'], ['file_path'])
        for name, arguments in [
            ('extract_reference_visual_spec', {'file_path': str(reference)}),
            ('audit_generated_figure', {'generated_path': str(generated), 'reference_path': str(reference)}),
            ('audit_generated_figure', {'generated_path': str(generated.relative_to(config.WORKSPACES_DIR))}),
        ]:
            result = await bio.handle_request({'id': 2, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}})
            self.assertFalse(result['result']['isError'], result)
            content = json.loads(result['result']['content'][0]['text'])
            if name == 'extract_reference_visual_spec':
                self.assertIn('#E64B35', content['palette_hex'])
                self.assertEqual(content['aspect_ratio'], 2)
            else:
                self.assertTrue(content['passed'], content)

    async def test_mcp_checks_every_path_against_allowed_roots(self):
        generated = self.workspace_figure()
        outside = self.workspace_figure('outside.png', root=self.root)
        for name, arguments in [
            ('extract_reference_visual_spec', {'file_path': str(outside)}),
            ('audit_generated_figure', {'generated_path': str(outside)}),
            ('audit_generated_figure', {'generated_path': str(generated), 'reference_path': str(outside)}),
        ]:
            result = await bio.handle_request({'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}})
            self.assertTrue(result['result']['isError'])
            self.assertIn('allowed workspaces', result['result']['content'][0]['text'])

    async def test_audit_api_returns_valid_json_with_and_without_reference(self):
        self.workspace_figure()
        self.workspace_figure('results/generated.png')
        payload = {'session_id': self.sid, 'generated_path': 'results/generated.png'}
        for reference in (None, 'reference.png'):
            if reference:
                payload['reference_path'] = reference
            response = await self.client.post('/api/plot/audit', json=payload)
            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertTrue(result['ok'])
            self.assertTrue(result['audit']['passed'])
            self.assertEqual(result['audit']['similarity_score'], 100)
            json.dumps(result, allow_nan=False)

    async def test_audit_api_blocks_traversal_and_handles_missing_invalid_files(self):
        path = self.workspace_figure()
        payload = {'session_id': self.sid, 'generated_path': 'reference.png'}
        for unsafe in ('../outside.png', '..\\outside.png', str(path), 'nested/../../escape.png'):
            for key in ('generated_path', 'reference_path'):
                response = await self.client.post('/api/plot/audit', json={**payload, key: unsafe})
                self.assertEqual(response.status_code, 400, response.text)
        for value in (None, '', 10, ['reference.png']):
            response = await self.client.post('/api/plot/audit', json={**payload, 'generated_path': value})
            self.assertEqual(response.status_code, 400)
        self.assertEqual((await self.client.post('/api/plot/audit', json={**payload, 'reference_path': 'missing.png'})).status_code, 404)
        self.file('invalid.png', 'invalid image bytes')
        self.assertEqual((await self.client.post('/api/plot/audit', json={**payload, 'generated_path': 'invalid.png'})).status_code, 400)

    async def test_audit_api_requires_auth_and_session_ownership(self):
        self.workspace_figure()
        payload = {'session_id': self.sid, 'generated_path': 'reference.png'}
        self.client.cookies.clear()
        self.assertEqual((await self.client.post('/api/plot/audit', json=payload)).status_code, 401)
        response = await self.client.post('/api/auth/register', json={'email': 'critic@example.com', 'name': 'Critic', 'password': 'password123'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((await self.client.post('/api/plot/audit', json=payload)).status_code, 404)

    async def test_audit_api_uses_session_custom_workspace(self):
        custom = self.root / 'custom'
        self.workspace_figure(root=custom)
        self.conn.execute('UPDATE sessions SET work_dir=? WHERE id=?', (str(custom), self.sid))
        self.conn.commit()
        response = await self.client.post('/api/plot/audit', json={'session_id': self.sid, 'generated_path': 'reference.png'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()['audit']['passed'])

    async def test_chat_injects_exact_visual_spec_and_tolerates_corrupt_reference(self):
        self.workspace_figure('references/figure.PNG')
        self.file('invalid.png', 'not an image')
        self.file('notes.txt', 'notes')
        prompts = []

        async def stream(agent_id, prompt, cwd):
            prompts.append(prompt)
            yield {'type': 'content', 'data': 'Figure spec received.'}

        with patch('app.agents.stream_agent', side_effect=stream):
            response = await self.client.post('/api/chat', json={
                'session_id': self.sid, 'model': 'dsh', 'message': 'Use the reference.',
                'attachments': ['references/figure.PNG', 'invalid.png', 'notes.txt'],
            })
            self.assertEqual(response.status_code, 200, response.text)
            for _ in range(100):
                state = (await self.client.get('/api/chat/state', params={'session_id': self.sid})).json()
                if not state['running']:
                    break
                await asyncio.sleep(.02)
            else:
                self.fail('Chat did not finish')
        self.assertEqual(len(prompts), 1)
        for token in ('参考附件视觉规格 "references/figure.PNG"', '#E64B35', '#3C5488', 'figsize=(7.0, 3.5)', '1×2'):
            self.assertIn(token, prompts[0])
        self.assertNotIn('参考附件视觉规格 "invalid.png"', prompts[0])
        self.assertIn('Figure spec received.', state['messages'][-1]['content'])


if __name__ == "__main__":
    unittest.main()
