# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_submodules
from PyInstaller.utils.hooks import collect_all
from importlib.util import find_spec

datas = [('../web/dist', 'web/dist'), ('app/data', 'app/data')]
binaries = []
hiddenimports = []
# Optional RAG dependencies: include only when installed so the bundled exe
# can extract PDF/DOCX uploads without breaking builds on minimal environments.
# PyMuPDF (fitz) is intentionally left to the pure-Python pypdf fallback: its
# PyInstaller hooks pull in torch/torchvision/onnxruntime and bloat the bundle.
for _mod in ('multipart', 'pypdf', 'docx'):
    if find_spec(_mod) is not None:
        hiddenimports.append(_mod)
hiddenimports += collect_submodules('app')
tmp_ret = collect_all('uvicorn')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('fastapi')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('starlette')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    ['run_server.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # Optional PDF parser left to pypdf; its hooks drag in torch/onnxruntime.
        'fitz', 'torch', 'torchvision', 'torchaudio', 'onnxruntime',
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='ycfs-backend',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
