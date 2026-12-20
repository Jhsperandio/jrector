# -*- mode: python ; coding: utf-8 -*-
# Jrector.exe (pasta com _internal). Rode pelo build.ps1.
import os

from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
ASSETS = os.path.join(ROOT, "autocut", "assets")

datas = [(ASSETS, "autocut/assets")]
binaries = collect_dynamic_libs("av")
hiddenimports = []
for package in ("tkinterdnd2", "faster_whisper", "ctranslate2", "yt_dlp", "yt_dlp_ejs"):
    d, b, h = collect_all(package)
    datas += d
    binaries += b
    hiddenimports += h

# Só o que o Jrector usa (menos espaço no disco e no instalador):
# - tkinterdnd2 traz a biblioteca de arrastar-e-soltar de Linux, macOS e Windows ARM/x86: só o Windows x64 serve;
# - hf_xet é um acelerador opcional de download do huggingface_hub (sem ele o modelo baixa pelo caminho normal).
_DND_OUT = ("linux-", "osx-", "win-arm64", "win-x86")


def _wanted(entry):
    name = entry[0].replace("\\", "/").lower()
    if "tkdnd/" in name and any(p in name for p in _DND_OUT):
        return False
    return not name.startswith("hf_xet")


datas = [d for d in datas if _wanted(d)]
binaries = [b for b in binaries if _wanted(b)]

a = Analysis(
    [os.path.join(ROOT, "Jrector.pyw")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["hf_xet", "matplotlib", "pandas", "scipy", "IPython", "pytest", "lib2to3", "pydoc_data",
              "tkinter.test", "test"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Jrector",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[os.path.join(ASSETS, "icon.ico")],
)
# o Analysis também acha as pastas das plataformas que não servem: tira do pacote final
a.binaries = [b for b in a.binaries if _wanted(b)]
a.datas = [d for d in a.datas if _wanted(d)]
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=True, upx_exclude=[], name="Jrector")
