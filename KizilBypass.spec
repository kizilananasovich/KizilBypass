# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec: KizilBypass.exe (onefile, GUI, assets bundled)

from PyInstaller.utils.hooks import collect_all

# cryptography (X25519 for WARP) may need explicit collection
_datas = [("assets", "assets")]
_binaries = []
_hidden = [
    "cryptography.hazmat.primitives.asymmetric.x25519",
    "cryptography.hazmat.primitives.serialization",
    "cryptography.hazmat.backends",
    "PySide6.QtWidgets",
    "PySide6.QtGui",
    "PySide6.QtCore",
]
try:
    _d, _b, _h = collect_all("cryptography")
    _datas += _d
    _binaries += _b
    _hidden += _h
except Exception:
    pass
# NOTE: do NOT collect_all("PySide6") — it drags in QtWebEngine/Qt3D/every module
# (280 MB exe) and breaks plugin layout. PyInstaller's PySide6 hooks collect
# QtCore/QtGui/QtWidgets binaries+plugins from the hidden imports above.

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=_binaries,
    datas=_datas,
    hiddenimports=_hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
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
    name="KizilBypass",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="pineapple.ico",
)
