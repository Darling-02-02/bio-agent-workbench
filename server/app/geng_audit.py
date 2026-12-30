"""Small, isolated adapter for the MIT geng-skills runtime."""
import importlib.util
import json
import os
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

from . import config

GENG_DIR = (config.BASE_DIR / 'app/data/geng-skills' if config.FROZEN else
            Path(__file__).resolve().parent / 'data/geng-skills')


def geng_status() -> dict:
    packages = {m: importlib.util.find_spec(m) is not None
                for m in ('pypdf', 'fitz', 'pdfplumber', 'docx', 'PIL', 'scipy')}
    return {'available': (GENG_DIR / 'scripts/geng_check.py').is_file(),
            'skill_available': (GENG_DIR / 'SKILL.md').is_file(), 'packages': packages,
            'deps': packages, 'missing_deps': [m for m, installed in packages.items() if not installed],
            'script_path': str(GENG_DIR / 'scripts/geng_check.py'),
            'pdf_install_hint': 'pip install -i https://pypi.tuna.tsinghua.edu.cn/simple PyMuPDF',
            'install_hint': 'pip install -i https://pypi.tuna.tsinghua.edu.cn/simple python-docx pdfplumber pypdf scipy pillow'}


def run_geng_audit(input_file: Path, output_dir: Path, mode='full', online_refs=False, timeout=180) -> dict:
    if mode not in ('full', 'refs_only'):
        raise ValueError('不支持的检查模式')
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    script = GENG_DIR / 'scripts/geng_check.py'
    env = {**os.environ, 'PYTHONIOENCODING': 'utf-8', 'PYTHONUTF8': '1', 'PYTHONDONTWRITEBYTECODE': '1'}
    started = time.monotonic()
    stdout, stderr, codes = [], [], []

    def execute(args):
        remaining = timeout - (time.monotonic() - started)
        if remaining <= 0:
            codes.append(-1)
            stderr.append('检查超时')
            return
        try:
            # Frozen executables are servers, not Python interpreters. Execute the
            # same vendored CLI through the explicit run_server dispatch instead.
            prefix = [sys.executable, '--geng-cli'] if config.FROZEN else [sys.executable, str(script)]
            proc = subprocess.run(prefix + args, cwd=output_dir, env=env,
                                  capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=remaining)
            codes.append(proc.returncode)
            stdout.append(proc.stdout)
            stderr.append(proc.stderr)
        except subprocess.TimeoutExpired:
            codes.append(-1)
            stderr.append('检查超时，请减少输入规模后重试。')
        except OSError:
            codes.append(-1)
            stderr.append('无法启动检查工具，请检查运行时和脚本是否完整。')

    findings = output_dir / 'findings.json'
    execute(['data', '--input', str(input_file.resolve()), '--out', str(findings)] +
            (['--verify-refs'] if online_refs else []))
    if mode == 'full':
        execute(['images', '--input', str(input_file.resolve()), '--out-dir', str(output_dir / 'extracted_images')])

    def read(path):
        try:
            return json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}

    data = read(findings)
    raw = data.get('findings', [])
    # Upstream has no refs-only flag: filter its reference categories before reporting.
    if mode == 'refs_only':
        raw = [f for f in raw if any(t in str(f.get('type', '')).lower() for t in ('ref', 'citat', 'doi', 'arxiv', 'retract'))]
        data['findings'] = raw
        data['severityCounts'] = dict(Counter(f.get('severity', 'info') for f in raw))
        findings.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    if findings.is_file():
        execute(['report', '--findings', str(findings), '--out', str(output_dir / 'report.html'), '--no-annotate'])
    signals = [{'severity': f.get('severity', 'info'),
                'category': f.get('category') or ('references' if any(t in f.get('type', '').lower() for t in ('ref', 'citat', 'doi')) else 'data'),
                'type': f.get('type', ''), 'location': f.get('location', ''),
                'explanation': f.get('explanation', f.get('detail', f.get('message', ''))),
                'stat': json.dumps(f.get('stat', f.get('stats', {})), ensure_ascii=False)} for f in raw]
    counts = Counter(s['severity'] for s in signals)
    manifest = read(output_dir / 'extracted_images/manifest.json')
    artifacts = [p.name for p in sorted(output_dir.iterdir())
                 if p.is_file() and (p.name in ('report.html', 'report.pdf', 'findings.json', 'findings.references.json')
                                     or p.name.endswith(('.geng-comments.pdf', '.geng-comments.docx')))]
    return {'summary': {'total': len(signals), **{s: counts[s] for s in ('high', 'medium', 'low')},
                        'categories': dict(Counter(s['category'] for s in signals))},
            'signals': signals[:150], 'references_summary': read(output_dir / 'findings.references.json') or data.get('references', {}),
            'images_summary': {'total': manifest.get('imageCount', 0),
                               'duplicates': len(manifest.get('exactDuplicateFiles', [])),
                               'near_duplicates': len(manifest.get('nearDuplicates', [])),
                               'ai_generator_marked': len(manifest.get('generatorMarkedImages', []))},
            'artifacts': artifacts,
            'agent_review_prompt': '请依据 geng-skills 指引逐条解释以下信号，回查原文、统计假设与图像上下文，区分误报和待补证据；脚本信号不是科研造假的最终判定。\n' + json.dumps(signals[:25], ensure_ascii=False)[:12000],
            'stdout_tail': '\n'.join(stdout)[-6000:], 'stderr_tail': '\n'.join(stderr)[-6000:],
            'exit_code': next((c for c in codes if c != 0), 0)}
