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
import threading
import time

from PIL import Image, ImageGrab

u32 = ctypes.windll.user32
k32 = ctypes.windll.kernel32
u32.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
u32.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
u32.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
u32.SetForegroundWindow.argtypes = [w.HWND]
u32.IsWindowVisible.argtypes = [w.HWND]
u32.GetDpiForWindow.argtypes = [w.HWND]
u32.GetForegroundWindow.restype = w.HWND
u32.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.c_void_p]
u32.AttachThreadInput.argtypes = [w.DWORD, w.DWORD, w.BOOL]
u32.BringWindowToTop.argtypes = [w.HWND]
u32.WindowFromPoint.argtypes = [w.POINT]
u32.WindowFromPoint.restype = w.HWND
u32.GetAncestor.argtypes = [w.HWND, w.UINT]
u32.GetAncestor.restype = w.HWND
ENUM_PROC = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
LOG_DIR = os.path.join(tempfile.gettempdir(), "jrector_color_ui")   # o último Copiar cor: passos e imagens lidas
POPUP = ("DroverLord - Window Class", "OS_PopupWindow")   # menus (listas) dos painéis do Premiere

LABELS = (("entrada", "lut"), ("input", "lut"))   # "Entrada LUT" / "LUT de entrada" / "Input LUT"
SECTION = ("correc", "basic")   # "Correção básica" / "Basic Correction" (o OCR às vezes perde o "básica")
TWIRL = 31   # a setinha que abre/fecha a seção fica ~31 px à esquerda do nome
BROWSE = ("procur", "brows", "examin")   # só o começo: o OCR erra o fim ("ProcuraL", "Procurar.-")
SCALE = 2   # o texto dos painéis é pequeno: o OCR acerta mais com a imagem ampliada (a janela toda: 2x)
MENU_SCALE = 3   # a lista é pequena e o "Procurar…" precisa de mais (com 2x saía "ProcuraL")

# OCR do Windows (Windows.Media.Ocr) num PowerShell que fica aberto: lê o caminho de uma imagem por linha e responde
# uma linha de JSON com as linhas do texto (palavras e posições). Aberto uma vez, cada leitura leva menos de 1 s
OCR_PS = r"""
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
$as = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and
       $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$t) { $k = $as.MakeGenericMethod($t).Invoke($null, @($op)); $k.Wait(-1) | Out-Null; $k.Result }
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$e = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
while ($null -ne ($p = [Console]::In.ReadLine())) {
  try {
    $f = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($p)) ([Windows.Storage.StorageFile])
    $s = Await ($f.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    $d = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($s)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $b = Await ($d.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $r = Await ($e.RecognizeAsync($b)) ([Windows.Media.Ocr.OcrResult])
    $lines = @(foreach ($l in $r.Lines) { ,@(foreach ($x in $l.Words) {
        $q = $x.BoundingRect; @{ t = $x.Text; x = $q.X; y = $q.Y; w = $q.Width; h = $q.Height } }) })
    $s.Dispose()
    [Console]::Out.WriteLine((ConvertTo-Json -InputObject $lines -Depth 4 -Compress))
  } catch { [Console]::Out.WriteLine("[]") }
  [Console]::Out.Flush()
}
"""


_worker = None
_worker_lock = threading.Lock()
_last = None   # onde o "LUT de entrada" estava da última vez: ((largura, altura) da janela, x, y em relação a ela)


def _start():
    global _worker
    if _worker is None or _worker.poll() is not None:
        _worker = subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", OCR_PS],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
    return _worker


def warm():
    """abre o PowerShell do OCR antes de precisar (o Copiar cor chama no clique, enquanto o DaVinci exporta)"""
    with _worker_lock:
        _start()


def ocr(image):
    """linhas de [{"t", "x", "y", "w", "h"}] com o texto da imagem PIL (posições na própria imagem)"""
    fd, path = tempfile.mkstemp(suffix=".bmp", prefix="jrector_ocr_")   # BMP: salvar é quase instantâneo
    os.close(fd)
    try:
        image.convert("RGB").save(path)
        with _worker_lock:
            proc = _start()
            proc.stdin.write((path + "\n").encode("utf-8"))
            proc.stdin.flush()
            text = proc.stdout.readline().decode("utf-8", errors="replace").strip()
        lines = json.loads(text) if text else []
        if isinstance(lines, dict):
            lines = [lines]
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


def _grab(box, scale=SCALE):
    im = ImageGrab.grab(box, all_screens=True)
    return im.resize((im.width * scale, im.height * scale), Image.LANCZOS)


def _click(x, y):
    u32.SetCursorPos(int(x), int(y))
    time.sleep(0.05)
    u32.mouse_event(2, 0, 0, 0, 0)   # botão esquerdo: desce
    u32.mouse_event(4, 0, 0, 0, 0)   # sobe


def _log(text, image=None, name=""):
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        with open(os.path.join(LOG_DIR, "log.txt"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%H:%M:%S ") + text + "\n")
        if image is not None:
            image.save(os.path.join(LOG_DIR, name))
    except OSError:
        pass


def _front(h):
    """traz h para a frente; o Windows só deixa com o programa da frente "junto" (AttachThreadInput) ou uma tecla"""
    fg = u32.GetForegroundWindow()
    me = k32.GetCurrentThreadId()
    other = u32.GetWindowThreadProcessId(fg, None) if fg else 0
    if other and other != me:
        u32.AttachThreadInput(me, other, True)
    u32.keybd_event(0x12, 0, 0, 0)   # Alt
    u32.ShowWindow(h, 9 if u32.IsIconic(h) else 5)   # SW_RESTORE se minimizado, senão SW_SHOW
    u32.BringWindowToTop(h)
    u32.SetForegroundWindow(h)
    u32.keybd_event(0x12, 0, 2, 0)
    if other and other != me:
        u32.AttachThreadInput(me, other, False)
    return u32.GetForegroundWindow() == h


def _at(x, y):
    """a janela de primeiro nível que está no ponto (x, y) da tela"""
    hw = u32.WindowFromPoint(w.POINT(int(x), int(y)))
    return u32.GetAncestor(hw, 2) if hw else None   # GA_ROOT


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


def _section(words):
    """a palavra "Correção" da seção Correção básica do Lumetri"""
    return next((wd for wd in words if _norm(wd["t"]).startswith(SECTION)), None)


def _effect(words):
    """o nome "Cor de Lumetri" nos Controles de efeitos: a linha com "Lumetri" que começa com o ícone "fx" """
    for wd in words:
        if "lumetri" not in _norm(wd["t"]):
            continue
        row = [x for x in words if abs(x["y"] - wd["y"]) < wd["h"] and 0 < wd["x"] - x["x"] < 10 * wd["h"]]
        fx = [x for x in row if _norm(x["t"]) == "fx"]
        if fx:
            return min((x for x in row if x["x"] > fx[0]["x"]), key=lambda x: x["x"], default=wd)
    return None


def _panel(words):
    """(x, y) de um ponto dentro da lista dos Controles de efeitos, abaixo da aba (para rolar com a roda do mouse)"""
    for wd in words:
        if _norm(wd["t"]).startswith(("controle", "effect")):
            if any(_norm(x["t"]).startswith(("efeito", "control")) and abs(x["y"] - wd["y"]) < wd["h"]
                   and 0 < x["x"] - wd["x"] < 8 * wd["h"] for x in words):
                return wd["x"] + 4 * wd["h"], wd["y"] + 10 * wd["h"]
    return None


def _wheel(x, y, notches):
    u32.SetCursorPos(int(x), int(y))
    time.sleep(0.1)
    u32.mouse_event(0x0800, 0, 0, -120 * notches, 0)   # MOUSEEVENTF_WHEEL: negativo desce


def premiere_window():
    for h, (cls, title) in _windows().items():
        if title.startswith("Adobe Premiere"):
            return h
    return None


def open_lut_browse():
    """Clica em LUT de entrada > Procurar… no Premiere. Devolve "" se clicou ou o motivo de não conseguir."""
    pp = premiere_window()
    if not pp:
        return "Premiere não encontrado."
    try:
        os.remove(os.path.join(LOG_DIR, "log.txt"))
    except OSError:
        pass
    for _ in range(3):
        if _front(pp):
            break
        time.sleep(0.2)
    time.sleep(0.3)
    _log(f"premiere {pp:#x} na frente: {u32.GetForegroundWindow() == pp}, janela {_rect(pp)}")
    global _last
    left, top, right, bottom = _rect(pp)
    dpi = (u32.GetDpiForWindow(pp) or 96) / 96
    opened, label, words, ox, oy = set(), None, [], left, top
    if _last and _last[0] == (right - left, bottom - top):
        # atalho: lê só a faixa onde ele estava da última vez (bem mais rápido que a janela toda)
        cx, cy = left + _last[1], top + _last[2]
        box = (max(left, int(cx - 420 * dpi)), max(top, int(cy - 90 * dpi)), min(right, int(cx + 260 * dpi)),
               min(bottom, int(cy + 90 * dpi)))
        words = [wd for line in ocr(_grab(box)) for wd in line]
        label = _label(words)
        if label:
            ox, oy = box[0], box[1]
        _log(f"atalho na última posição {box}: rótulo {label}")
    for step in range(0 if label else 8):
        shot = _grab((left, top, right, bottom))
        words = [wd for line in ocr(shot) for wd in line]
        label = _label(words)
        _log(f"{len(words)} palavras; rótulo: {label}")
        if label:
            break
        # Lumetri novo vem com as seções fechadas: abre a Correção básica pela setinha; sem ela à vista, rola os
        # Controles de efeitos até aparecer (e, com o Cor de Lumetri à vista mas fechado, abre ele)
        section, effect = _section(words), _effect(words)
        name = section if section and "section" not in opened else None
        if not name and not section and effect and "effect" not in opened and "scrolled" in opened:
            name = effect
        if name:
            opened.add("section" if name is section else "effect")
            x, y = left + name["x"] / SCALE - TWIRL * dpi, top + (name["y"] + name["h"] / 2) / SCALE
            _log(f"abrindo {name['t']!r} em {(int(x), int(y))}")
            _click(x, y)
            time.sleep(0.3)
            continue
        panel = _panel(words)
        if not panel:
            _log("sem os Controles de efeitos na tela", shot.resize((shot.width // SCALE, shot.height // SCALE)),
                 "premiere.png")
            break
        opened.add("scrolled")
        _log("rolando os Controles de efeitos")
        _wheel(left + panel[0] / SCALE, top + panel[1] / SCALE, 3)
        time.sleep(0.25)
    if not label:
        return "Não achei o LUT de entrada do Lumetri na tela."
    # a lista fica à direita do nome, na mesma altura: clica no texto dela ("Nenhum" ou o LUT atual); sem texto
    # lido, um pouco à direita do nome. O OCR às vezes junta nome e lista numa linha só: por isso a palavra, não a linha
    lx, ly = label["x"] + label["w"], label["y"] + label["h"] / 2
    _last = ((right - left, bottom - top), ox + lx / SCALE - left, oy + ly / SCALE - top)
    right_of = [wd for wd in words if wd["x"] > lx and abs(wd["y"] + wd["h"] / 2 - ly) < label["h"]
                and wd["x"] - lx < 120 * dpi * SCALE]
    if right_of:
        near = min(right_of, key=lambda wd: wd["x"])
        target = (ox + (near["x"] + near["w"] / 2) / SCALE, oy + ly / SCALE)
    else:
        target = (ox + lx / SCALE + 50 * dpi, oy + ly / SCALE)
    popup = None
    for _ in range(2):   # o primeiro clique às vezes só ativa o painel
        before = set(_windows())
        under = _at(*target)
        _log(f"clique em {tuple(int(v) for v in target)}; janela ali: {under:#x} "
             f"({_windows().get(under, ('?', '?'))}), premiere: {under == pp}" if under else f"clique em {target}")
        _click(*target)
        for _ in range(15):
            time.sleep(0.1)
            popup = next((h for h, v in _windows().items() if v == POPUP and h not in before), None)
            if popup:
                break
        if popup:
            break
    _log(f"lista: {popup and hex(popup)}; janelas novas: "
         f"{[v for h, v in _windows().items() if h not in before]}")
    if not popup:
        return "A lista do LUT de entrada não abriu."
    time.sleep(0.15)
    pl, pt, pr, pb = _rect(popup)
    for line in ocr(_grab((pl, pt, pr, pb), MENU_SCALE)):
        for wd in line:
            if _norm(wd["t"]).startswith(BROWSE):
                _click(pl + (wd["x"] + wd["w"] / 2) / MENU_SCALE, pt + (wd["y"] + wd["h"] / 2) / MENU_SCALE)
                return ""
    u32.keybd_event(0x1B, 0, 0, 0)   # Esc: fecha a lista
    u32.keybd_event(0x1B, 0, 2, 0)
    return "Não achei o Procurar… na lista do LUT de entrada."
