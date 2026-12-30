"""Offline loop integration tests: real subprocesses and real visual audits."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

from app import auto_plot_loop as loop


def plot_code(root, stem, idx, bad=False):
    return f'''import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
fig, ax = plt.subplots(figsize={(3, 5) if bad else (6, 3)!r}, facecolor={'#EAEAF2' if bad else 'white'!r})
ax.set_facecolor({'#EAEAF2' if bad else 'white'!r})
ax.bar([0, 1], [3, 5], color={['#440154', '#FDE725'] if bad else ['#E64B35', '#3C5488']!r}, width=0.6)
ax.set_xticks([0, 1], ['Control', 'Treatment'])
ax.set_ylabel('Expression')
ax.spines[['top', 'right']].set_visible(False)
fig.subplots_adjust(left=0.13, bottom=0.18, right=0.96, top=0.94)
plt.rcParams['svg.fonttype'] = 'none'
fig.savefig({str(root / 'results' / f'{stem}_r{idx}.png')!r}, dpi=300, facecolor=fig.get_facecolor())
fig.savefig({str(root / 'results' / f'{stem}_r{idx}.svg')!r}, facecolor=fig.get_facecolor())
plt.close(fig)
'''


class AutoPlotLoopTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'results').mkdir()
        # Generate the reference independently, using identical chart geometry.
        fig, ax = plt.subplots(figsize=(6, 3), facecolor='white')
        ax.bar([0, 1], [3, 5], color=['#E64B35', '#3C5488'], width=0.6)
        ax.set_xticks([0, 1], ['Control', 'Treatment'])
        ax.set_ylabel('Expression')
        ax.spines[['top', 'right']].set_visible(False)
        fig.subplots_adjust(left=.13, bottom=.18, right=.96, top=.94)
        self.reference = self.root / 'reference.png'
        fig.savefig(self.reference, dpi=300, facecolor='white')
        plt.close(fig)

    async def test_self_correcting_loop_improves_from_bad_to_good(self):
        prompts = []

        async def generate(prompt, idx):
            prompts.append(prompt)
            return '```python\n' + plot_code(self.root, 'nature', idx, bad=idx == 1) + '```'

        progress = []
        result = await loop.run_auto_plot_loop(self.root, self.reference, 'nature',
                                               code_generator=generate, on_progress=progress.append)
        self.assertTrue(result['ok'])
        self.assertTrue(result['passed'], result['rounds'])
        self.assertEqual(result['best_round'], 2)
        self.assertEqual(len(prompts), 2)
        self.assertFalse(result['rounds'][0]['passed'])
        self.assertLess(result['rounds'][0]['similarity_score'], result['best_score'])
        self.assertIn('revision_prompt', prompts[1])
        self.assertIn('PREVIOUS SCRIPT', prompts[1])
        self.assertIn('#E64B35', prompts[0])
        for key in ('final_png', 'final_svg', 'final_script'):
            self.assertTrue((self.root / result[key]).is_file())
        self.assertEqual((self.root / result['final_png']).read_bytes(),
                         (self.root / 'results/nature_r2.png').read_bytes())
        self.assertEqual(len(progress), 4)
        json.dumps(result, allow_nan=False)

    async def test_recovers_from_syntax_or_runtime_error(self):
        for broken, expected in [("import sys\nraise KeyError('bad_col')", "KeyError: 'bad_col'"),
                                 ('import sys\nif :', 'SyntaxError')]:
            with self.subTest(expected=expected):
                prompts = []

                async def generate(prompt, idx):
                    prompts.append(prompt)
                    return broken if idx == 1 else plot_code(self.root, 'recovery', idx)

                result = await loop.run_auto_plot_loop(self.root, self.reference, 'recovery', code_generator=generate)
                self.assertTrue(result['passed'], result['rounds'])
                self.assertIn(expected, prompts[1])
                self.assertIn('Traceback', prompts[1]) if 'KeyError' in expected else None
                self.assertFalse(result['rounds'][0]['exec_ok'])
                self.assertEqual(result['best_round'], 2)

    def test_blocks_ai_image_generation_and_reference_copy(self):
        forbidden = ["import shutil\nshutil.copy('reference.png', 'out.png')",
                     "from shutil import copyfile as c\nc('a', 'b')",
                     "import shutil as s\ns.copy2('a', 'b')",
                     "generate_image('chart')", "client.images.generations.create()",
                     "openai.Image.create()", "from openai import OpenAI\nc=OpenAI()\nc.images.generate()",
                     "# use dall-e"]
        for code in forbidden:
            with self.subTest(code=code), self.assertRaises(ValueError):
                loop.check_plot_script_safety(code)
        loop.check_plot_script_safety('import matplotlib.pyplot as plt\nplt.plot([1,2])')

    async def test_data_schema_inspection_and_path_traversal(self):
        for name, content, delimiter in [('data.tsv', 'gene\tlog fold change\tgroup\nA\t1.5\tcase\nB\t2\tcontrol\n', '\t'),
                                          ('data.csv', 'gene,"log fold change",group\nA,1.5,case\nB,2,control\n', ',')]:
            path = self.root / name
            path.write_text(content, encoding='utf-8')
            schema = loop.inspect_data_schema(path)
            self.assertEqual(schema['delimiter'], delimiter)
            self.assertEqual(schema['columns'], ['gene', 'log fold change', 'group'])
            self.assertEqual(schema['column_types']['log fold change'], 'numeric')
            self.assertEqual(schema['column_types']['gene'], 'categorical')
            self.assertEqual(schema['row_count_estimate'], 2)
            self.assertIn('log fold change', schema['schema_prompt'])
        large = self.root / 'many.csv'
        large.write_text('name,value\n' + 'sample,1\n' * 200, encoding='utf-8')
        schema = loop.inspect_data_schema(large)
        self.assertEqual(schema['sampled_lines'], 50)
        self.assertEqual(len(schema['preview_rows']), 5)
        self.assertFalse(schema['row_count_exact'])
        self.assertAlmostEqual(schema['row_count_estimate'], 200, delta=1)
        with self.assertRaises(ValueError):
            await loop.run_auto_plot_loop(self.root, '../outside.png', 'x')
        with self.assertRaises(ValueError):
            await loop.run_auto_plot_loop(self.root, self.reference, 'x', data_path=Path('../outside.csv'))

    def test_extract_code_and_prompt(self):
        text = 'Here:\n```python\nimport a\n```\n```python\nimport matplotlib\nimport sys\n```\n'
        self.assertEqual(loop.extract_python_code(text), 'import matplotlib\nimport sys\n')
        self.assertEqual(loop.extract_python_code('```\nimport sys\n```'), 'import sys\n')
        with self.assertRaises(ValueError):
            loop.extract_python_code('No code available')
        prompt = loop.build_round_prompt({'visual_spec_prompt': 'HEX'}, None, Path('a.png'), Path('a.svg'))
        for token in ('HEX', 'DATA_PATH', '300 dpi', 'Source:', 'white background'):
            self.assertIn(token, prompt)

    async def test_failed_rounds_missing_artifacts_and_stale_outputs(self):
        (self.root / 'results/fail_r1.png').write_bytes(self.reference.read_bytes())

        async def generate(prompt, idx):
            return 'import sys\nprint("no image")'

        result = await loop.run_auto_plot_loop(self.root, self.reference, 'fail', max_rounds=0, code_generator=generate)
        self.assertFalse(result['ok'])
        self.assertEqual(len(result['rounds']), 1)
        self.assertIn('no required PNG', result['rounds'][0]['error'])
        self.assertIsNone(result['final_png'])

    async def test_agent_stream_adapter_and_slug(self):
        async def stream(agent_id, prompt, cwd):
            self.assertEqual(agent_id, 'codex')
            yield {'type': 'content', 'data': '```python\n'}
            yield {'type': 'content', 'data': plot_code(self.root, 'escaped-stem', 1)}
            yield {'type': 'content', 'data': '```'}
            yield {'type': 'done', 'data': {'exit_code': 0}}

        with patch.object(loop.agents, 'stream_agent', stream):
            result = await loop.run_auto_plot_loop(self.root, self.reference, '../escaped/stem')
        self.assertTrue(result['passed'])
        self.assertEqual(result['final_png'], 'results/escaped-stem.png')

    async def test_best_round_retained_after_later_failure(self):
        async def generate(prompt, idx):
            return plot_code(self.root, 'best', idx) if idx == 1 else 'import sys\nraise RuntimeError("later failure")'

        result = await loop.run_auto_plot_loop(self.root, self.reference, 'best', max_rounds=2,
                                               pass_score=101, code_generator=generate)
        self.assertTrue(result['ok'])
        self.assertFalse(result['passed'])
        self.assertEqual(result['best_round'], 1)
        self.assertEqual(len(result['rounds']), 2)
        self.assertEqual((self.root / 'scripts/best.py').read_text(encoding='utf-8'),
                         plot_code(self.root, 'best', 1))

    async def test_timeout_and_generation_failure_can_be_revised(self):
        prompts = []

        async def generate(prompt, idx):
            prompts.append(prompt)
            return plot_code(self.root, 'timeout', idx)

        execute = subprocess.run
        calls = []

        def run(*args, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                raise subprocess.TimeoutExpired(args[0], 60)
            return execute(*args, **kwargs)

        with patch.object(loop.subprocess, 'run', run):
            result = await loop.run_auto_plot_loop(self.root, self.reference, 'timeout', code_generator=generate)
        self.assertTrue(result['passed'])
        self.assertIn('TimeoutExpired', prompts[1])
        self.assertEqual(calls[0]['timeout'], 60)
        self.assertEqual(calls[0]['env']['MPLBACKEND'], 'Agg')
        self.assertEqual(calls[0]['env']['PYTHONUTF8'], '1')

    async def test_symlink_output_escape_is_rejected(self):
        with tempfile.TemporaryDirectory() as outside:
            try:
                (self.root / 'scripts').symlink_to(outside, target_is_directory=True)
            except OSError:
                self.skipTest('Symlink creation unavailable on this Windows installation')
            with self.assertRaises(ValueError):
                await loop.run_auto_plot_loop(self.root, self.reference, 'escape')


if __name__ == '__main__':
    unittest.main()
