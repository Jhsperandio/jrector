"""Abre o LUT de entrada > Procurar… do Lumetri no Premiere, como um clique do usuário (para o Color).

O script do Premiere não carrega um LUT no Lumetri e os painéis do Premiere não aparecem na acessibilidade do Windows,
então o Jrector lê a tela: traz o Premiere para a frente, acha "Entrada LUT" (Controles de efeitos ou painel Cor de
Lumetri) com o OCR do Windows, clica na lista ao lado, acha "Procurar…" no menu que abre e clica. A janela de arquivo
que abre o filedialog preenche. Precisa do Lumetri do clipe selecionado visível, com a Correção básica aberta.
"""
import ctypes
import ctypes.wintypes as w
import json
import os
import subprocess
import tempfile
import time

from PIL import Image, ImageGrab

u32 = ctypes.windll.user32
u32.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
u32.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
u32.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
u32.SetForegroundWindow.argtypes = [w.HWND]
u32.IsWindowVisible.argtypes = [w.HWND]
u32.GetDpiForWindow.argtypes = [w.HWND]
ENUM_PROC = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
POPUP = ("DroverLord - Window Class", "OS_PopupWindow")   # menus (listas) dos painéis do Premiere

LABELS = (("entrada", "lut"), ("input", "lut"))   # "Entrada LUT" / "LUT de entrada" / "Input LUT"
BROWSE = ("procur", "brows", "examin")   # só o começo: o OCR erra o fim ("ProcuraL", "Procurar.-")
SCALE = 3   # o texto dos painéis é pequeno: o OCR acerta mais com a imagem ampliada

# OCR do Windows (Windows.Media.Ocr) na imagem de $env:JRECTOR_OCR: devolve as linhas com as palavras e posições
OCR_PS = r"""
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
$as = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and
       $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$t) { $k = $as.MakeGenericMethod($t).Invoke($null, @($op)); $k.Wait(-1) | Out-Null; $k.Result }
$f = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($env:JRECTOR_OCR)) ([Windows.Storage.StorageFile])
$s = Await ($f.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$d = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($s)) ([Windows.Graphics.Imaging.BitmapDecoder])
$b = Await ($d.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$e = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
$r = Await ($e.RecognizeAsync($b)) ([Windows.Media.Ocr.OcrResult])
$lines = @(foreach ($l in $r.Lines) { ,@(foreach ($x in $l.Words) {
    $q = $x.BoundingRect; @{ t = $x.Text; x = $q.X; y = $q.Y; w = $q.Width; h = $q.Height } }) })
$s.Dispose()
[Console]::OutputEncoding = [Text.Encoding]::UTF8
ConvertTo-Json -InputObject $lines -Depth 4 -Compress
"""


def ocr(image):
    """linhas de [{"t", "x", "y", "w", "h"}] com o texto da imagem PIL (posições na própria imagem)"""
    fd, path = tempfile.mkstemp(suffix=".png", prefix="jrector_ocr_")
    os.close(fd)
    try:
        image.save(path)
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", OCR_PS],
                             capture_output=True, timeout=30, env=dict(os.environ, JRECTOR_OCR=path),
                             creationflags=subprocess.CREATE_NO_WINDOW)
        text = out.stdout.decode("utf-8", errors="replace").strip()
        lines = json.loads(text) if text else []
        return [[wd for wd in (ln if isinstance(ln, list) else [ln]) if wd] for ln in lines]
    finally:
        os.remove(path)


def _windows():
    found = {}

    def each(h, _):
        if u32.IsWindowVisible(h):
            c, t = ctypes.create_unicode_buffer(64), ctypes.create_unicode_buffer(256)
            u32.GetClassNameW(h, c, 64)
            u32.GetWindowTextW(h, t, 256)
            found[h] = (c.value, t.value)
        return True
    u32.EnumWindows(ENUM_PROC(each), 0)
    return found


def _rect(h):
    r = w.RECT()
    u32.GetWindowRect(h, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def _grab(box):
    im = ImageGrab.grab(box, all_screens=True)
    return im.resize((im.width * SCALE, im.height * SCALE), Image.LANCZOS)


def _click(x, y):
    u32.SetCursorPos(int(x), int(y))
    time.sleep(0.15)
    u32.mouse_event(2, 0, 0, 0, 0)   # botão esquerdo: desce
    u32.mouse_event(4, 0, 0, 0, 0)   # sobe


def _norm(text):
    return text.lower().replace("ç", "c").replace("ã", "a")


def _label(words):
    """a palavra "LUT" do nome "Entrada LUT" / "LUT de entrada" / "Input LUT" (a mais à direita do nome)"""
    for a, b in LABELS:
        for wd in words:
            if not _norm(wd["t"]).startswith(b):
                continue
            row = [x for x in words if abs(x["y"] - wd["y"]) < wd["h"] and abs(x["x"] - wd["x"]) < 12 * wd["h"]]
            names = [x for x in row if _norm(x["t"]).startswith((a, b))]
            if any(_norm(x["t"]).startswith(a) for x in names):
                return max(names, key=lambda x: x["x"])
    return None


def premiere_window():
    for h, (cls, title) in _windows().items():
        if title.startswith("Adobe Premiere"):
            return h
    return None


def open_lut_browse():
    """Clica em LUT de entrada > Procurar… no Premiere. Devolve "" se clicou ou o motivo de não conseguir."""
    u32.SetProcessDPIAware()
    pp = premiere_window()
    if not pp:
        return "Premiere não encontrado."
    u32.keybd_event(0x12, 0, 0, 0)   # Alt: o Windows só deixa trazer para a frente com uma tecla no meio
    u32.SetForegroundWindow(pp)
    u32.keybd_event(0x12, 0, 2, 0)
    time.sleep(0.8)
    left, top, right, bottom = _rect(pp)
    words = [wd for line in ocr(_grab((left, top, right, bottom))) for wd in line]
    label = _label(words)
    if not label:
        return "Não achei o LUT de entrada do Lumetri na tela."
    # a lista fica à direita do nome, na mesma altura: clica no texto dela ("Nenhum" ou o LUT atual); sem texto
    # lido, um pouco à direita do nome. O OCR às vezes junta nome e lista numa linha só: por isso a palavra, não a linha
    dpi = (u32.GetDpiForWindow(pp) or 96) / 96
    lx, ly = label["x"] + label["w"], label["y"] + label["h"] / 2
    right_of = [wd for wd in words if wd["x"] > lx and abs(wd["y"] + wd["h"] / 2 - ly) < label["h"]
                and wd["x"] - lx < 120 * dpi * SCALE]
    if right_of:
        near = min(right_of, key=lambda wd: wd["x"])
        target = (left + (near["x"] + near["w"] / 2) / SCALE, top + ly / SCALE)
    else:
        target = (left + lx / SCALE + 50 * dpi, top + ly / SCALE)
    popup = None
    for _ in range(2):   # o primeiro clique às vezes só ativa o painel
        before = set(_windows())
        _click(*target)
        for _ in range(15):
            time.sleep(0.1)
            popup = next((h for h, v in _windows().items() if v == POPUP and h not in before), None)
            if popup:
                break
        if popup:
            break
    if not popup:
        return "A lista do LUT de entrada não abriu."
    time.sleep(0.3)
    pl, pt, pr, pb = _rect(popup)
    for line in ocr(_grab((pl, pt, pr, pb))):
        for wd in line:
            if _norm(wd["t"]).startswith(BROWSE):
                _click(pl + (wd["x"] + wd["w"] / 2) / SCALE, pt + (wd["y"] + wd["h"] / 2) / SCALE)
                return ""
    u32.keybd_event(0x1B, 0, 0, 0)   # Esc: fecha a lista
    u32.keybd_event(0x1B, 0, 2, 0)
    return "Não achei o Procurar… na lista do LUT de entrada."
