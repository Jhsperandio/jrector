"""Fundo de cantos suaves para janelas flutuantes (o buscador do Finder).

O Tk não desenha com antialiasing e a cor transparente do Windows (-transparentcolor) é tudo ou nada: o canto
arredondado sai serrilhado. Aqui o painel é uma janela "em camadas" do Windows (UpdateLayeredWindow) com alfa por pixel:
retângulo arredondado desenhado no Pillow em 4x e reduzido (borda lisa), aro fino e sombra suave. A janela de verdade
(os widgets) fica por cima, retangular e da mesma cor, recuada o bastante para os cantos dela caírem dentro do arredondado.
Cliques passam direto por este fundo (WS_EX_TRANSPARENT), então ele nunca rouba o foco.
"""
import ctypes
import math
import tkinter as tk
from ctypes import wintypes

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

GWL_EXSTYLE = -20
WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x80000, 0x20, 0x80, 0x8000000
ULW_ALPHA, AC_SRC_ALPHA = 2, 1
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x1, 0x2, 0x10
SS = 4   # supersampling do desenho (bordas lisas)

user32.GetWindowLongW.restype = ctypes.c_long
user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                wintypes.UINT]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p),
                                   wintypes.HANDLE, wintypes.DWORD]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.argtypes = [wintypes.HDC]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte), ("SourceConstantAlpha", ctypes.c_ubyte),
                ("AlphaFormat", ctypes.c_ubyte)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


user32.UpdateLayeredWindow.argtypes = [wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT),
                                       ctypes.POINTER(wintypes.SIZE), wintypes.HDC, ctypes.POINTER(wintypes.POINT),
                                       wintypes.DWORD, ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD]


def inset_for(radius):
    """quanto a janela de cima precisa recuar para o canto dela ficar dentro do arredondado (mais 1 px do aro)"""
    return int(math.ceil(radius * (1 - 1 / math.sqrt(2)))) + 2


def _rgb(color):
    color = color.lstrip("#")
    return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))


class GlassBackdrop:
    """painel arredondado com borda lisa e sombra, atrás de uma Toplevel sem moldura (o `front`)"""

    def __init__(self, front, fill, rim, radius=18, shadow=18):
        self.front, self.fill, self.rim = front, fill, rim
        self.radius, self.shadow = radius, shadow
        self.inset = inset_for(radius)
        self.win = tk.Toplevel(front)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self._hwnd = None
        self._size = None
        self._img = None

    def _ready(self):
        if self._hwnd is None:
            self.win.deiconify()
            self.win.update_idletasks()
            self._hwnd = int(self.win.wm_frame(), 16)
            ex = user32.GetWindowLongW(self._hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(self._hwnd, GWL_EXSTYLE,
                                  ex | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
        return self._hwnd

    def _render(self, w, h):
        from PIL import Image, ImageDraw, ImageFilter
        s, r = self.shadow, self.radius
        W, H = w + 2 * s, h + 2 * s
        # sombra: o mesmo retângulo em preto, desfocado e um pouco para baixo
        shadow = Image.new("L", (W, H), 0)
        ImageDraw.Draw(shadow).rounded_rectangle((s, s + 4, s + w - 1, s + h + 3), r, fill=110)
        shadow = shadow.filter(ImageFilter.GaussianBlur(s / 2.2))
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        img.putalpha(shadow)
        # painel em 4x, reduzido: borda e aro lisos
        big = Image.new("RGBA", (w * SS, h * SS), (0, 0, 0, 0))
        d = ImageDraw.Draw(big)
        d.rounded_rectangle((0, 0, w * SS - 1, h * SS - 1), r * SS, fill=_rgb(self.rim) + (255,))
        d.rounded_rectangle((SS, SS, w * SS - 1 - SS, h * SS - 1 - SS), (r - 1) * SS, fill=_rgb(self.fill) + (255,))
        panel = big.resize((w, h), Image.LANCZOS)
        img.alpha_composite(panel, (s, s))
        return img

    def _push(self, img, x, y):
        hwnd = self._ready()
        W, H = img.size
        # BGRA pré-multiplicado, de baixo para cima não: altura negativa = de cima para baixo
        r, g, b, a = img.split()
        from PIL import Image, ImageChops
        r, g, b = (ImageChops.multiply(ch, a) for ch in (r, g, b))
        data = Image.merge("RGBA", (b, g, r, a)).tobytes()
        bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), W, -H, 1, 32, 0, 0, 0, 0, 0, 0)
        screen = user32.GetDC(None)
        mem = gdi32.CreateCompatibleDC(screen)
        bits = ctypes.c_void_p()
        bmp = gdi32.CreateDIBSection(mem, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        old = gdi32.SelectObject(mem, bmp)
        try:
            ctypes.memmove(bits, data, len(data))
            blend = BLENDFUNCTION(0, 0, 255, AC_SRC_ALPHA)
            user32.UpdateLayeredWindow(hwnd, screen, ctypes.byref(wintypes.POINT(x, y)),
                                       ctypes.byref(wintypes.SIZE(W, H)), mem, ctypes.byref(wintypes.POINT(0, 0)), 0,
                                       ctypes.byref(blend), ULW_ALPHA)
        finally:
            gdi32.SelectObject(mem, old)
            gdi32.DeleteObject(bmp)
            gdi32.DeleteDC(mem)
            user32.ReleaseDC(None, screen)

    def sync(self):
        """acompanha a posição e o tamanho do `front` (chamar depois de mover ou mudar a altura)"""
        f = self.front
        if not f.winfo_exists() or not f.winfo_ismapped():
            return
        f.update_idletasks()
        fx, fy, fw, fh = f.winfo_rootx(), f.winfo_rooty(), f.winfo_width(), f.winfo_height()
        if fw <= 1 or fh <= 1:
            return
        w, h = fw + 2 * self.inset, fh + 2 * self.inset
        if self._size != (w, h):
            self._img, self._size = self._render(w, h), (w, h)
        self._push(self._img, fx - self.inset - self.shadow, fy - self.inset - self.shadow)
        # logo abaixo do `front`
        user32.SetWindowPos(self._hwnd, int(f.wm_frame(), 16), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)

    def hide(self):
        if self._hwnd is not None:
            self._push(self._img or self._render(4, 4), -10000, -10000)
