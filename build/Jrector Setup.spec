# -*- mode: python ; coding: utf-8 -*-
# Jrector Setup.exe: o instalador num arquivo só, com o payload.zip dentro. Rode pelo build.ps1.
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
ASSETS = os.path.join(ROOT, "autocut", "assets")
OUT = os.path.join(SPECPATH, "out")   # payload.zip e splash.png (make_payload.py)

a = Analysis(
    [os.path.join(ROOT, "Setup.pyw")],
    pathex=[ROOT],
    binaries=[],
    datas=[(ASSETS, "autocut/assets"), (os.path.join(OUT, "payload.zip"), ".")],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["faster_whisper", "ctranslate2", "av", "onnxruntime", "yt_dlp"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)
splash = Splash(
    os.path.join(OUT, "splash.png"),
    binaries=a.binaries,
    datas=a.datas,
    text_pos=None,
    text_size=12,
    minify_script=True,
    always_on_top=True,
)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    splash,
    splash.binaries,
    [],
    name="Jrector Setup",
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
    icon=[os.path.join(ASSETS, "icon.ico")],
)
