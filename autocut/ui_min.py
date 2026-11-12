"""Componentes do visual minimalista do Jrector: uma coluna estreita, cantos arredondados, ícones no lugar de nomes.

Regras (as mesmas em todas as telas):
  - um só botão azul por tela, em pílula, embaixo, dizendo o que faz (PillButton primary);
  - cartão 16 px de raio, blocos internos 12 px, botões e chips em pílula;
  - ícones da fonte de ícones do Windows (Segoe Fluent Icons; Segoe MDL2 Assets no Windows 10);
  - azul só no que está escolhido e no botão principal; verde/vermelho só na conexão.
Tamanhos em px "de 100%": multiplique por unit (unit(root)) ao desenhar em Canvas.
"""
import tkinter as tk
from tkinter import font as tkfont

from . import settings
from .app import (ACCENT, ACCENT_HOVER, BG, BORDER, CARD, FIELD, FONT, MONO, MUTED, ON_FG, PANEL, TAB_ON, TEXT, G,
                  Slider, Toggle, Tooltip, _mix, round_rect, tr)

# cores do visual (derivadas do tema escolhido)
SURFACE = BG             # fundo da tela: a própria janela é o cartão (nenhuma tela ganha outro por cima)
BLOCK = CARD             # blocos internos (onda, números, linhas de lista)
OK, BAD = "#3fae6f", "#e5483f"
OK_BG, BAD_BG = _mix(PANEL, OK, 0.18), _mix(PANEL, BAD, 0.18)
CUT = "#e24b4a"          # trecho que sai

ICON_FONTS = ("Segoe Fluent Icons", "Segoe MDL2 Assets")
GLYPH = {
    "cut": "", "color": "", "ramp": "", "download": "", "settings": "",
    "play": "", "pause": "", "repeat": "", "speech": "", "info": "",
    "movie": "", "export": "", "paste": "", "music": "", "gauge": "",
    "keyboard": "", "plus": "", "close": "", "search": "", "light": "",
    "strong": "", "folder": "", "refresh": "", "gallery": "", "flag": "",
    "timer": "", "list": "", "check": "", "tune": "", "open": "",
    "language": "",
}
_family = None


def icon_font(root):
    global _family
    if _family is None:
        families = set(tkfont.families(root))
        _family = next((f for f in ICON_FONTS if f in families), FONT)
    return _family


def unit(root):
    """px de 100% -> px da tela (DPI do Windows x tamanho da interface)."""
    return max(1.0, root.winfo_fpixels("1i") / 96) * settings.scale_factor()


def px(widget, v):
    return int(round(v * unit(widget)))


def glyph_label(parent, name, bg, fg=MUTED, size=12, tip=None):
    lbl = tk.Label(parent, text=GLYPH.get(name, name), bg=bg, fg=fg, font=(icon_font(parent), size))
    if tip:
        Tooltip(lbl, tr(tip))
    return lbl


def label(parent, text, bg, fg=TEXT, size=10, bold=False, **kw):
    return tk.Label(parent, text=tr(text), bg=bg, fg=fg, font=(FONT, size, "bold" if bold else "normal"), **kw)


def caption(parent, text, bg):
    """rótulo pequeno e discreto acima de um grupo (sentence case, sem caixa alta)"""
    return tk.Label(parent, text=tr(text), bg=bg, fg=MUTED, font=(FONT, 9), anchor="w")


class _Canvas(tk.Canvas):
    def __init__(self, parent, w, h, cursor="hand2"):
        self.u = unit(parent)
        super().__init__(parent, width=int(w * self.u), height=int(h * self.u), bg=parent.cget("bg"),
                         highlightthickness=0, cursor=cursor)
        self.hover = False
        self.bind("<Enter>", lambda e: self._hov(True), add="+")
        self.bind("<Leave>", lambda e: self._hov(False), add="+")
        self.bind("<Configure>", lambda e: self.draw(), add="+")

    def _hov(self, v):
        self.hover = v
        self.draw()

    def size(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4:
            w, h = int(self.cget("width")), int(self.cget("height"))
        return w, h

    def draw(self):
        pass


class IconTile(_Canvas):
    """Quadrado arredondado com um ícone e fundo escuro próprio; azul quando é a tela aberta."""

    def __init__(self, parent, glyph, tip, command, size=(38, 34), glyph_size=13):
        super().__init__(parent, *size)
        self.glyph, self.glyph_size, self.command, self.on = GLYPH.get(glyph, glyph), glyph_size, command, False
        self.bind("<ButtonRelease-1>", lambda e: self.command())
        Tooltip(self, tr(tip))
        self.draw()

    def set_on(self, value):
        if value != self.on:
            self.on = value
            self.draw()

    def draw(self):
        self.delete("all")
        w, h = self.size()
        if self.on:
            fill, outline, fg = ACCENT, ACCENT, ON_FG
        else:
            fill, outline, fg = (TAB_ON if self.hover else BLOCK), BORDER, (TEXT if self.hover else MUTED)
        round_rect(self, 1, 1, w - 1, h - 1, 10 * self.u, fill=fill, outline=outline)
        self.create_text(w / 2, h / 2, text=self.glyph, fill=fg, font=(icon_font(self), self.glyph_size))


class RoundIcon(_Canvas):
    """Botão redondo só com ícone (ouvir, colar, exportar o LUT…)."""

    def __init__(self, parent, glyph, tip, command, size=32, glyph_size=11):
        super().__init__(parent, size, size)
        self.glyph, self.glyph_size, self.command, self.enabled = GLYPH.get(glyph, glyph), glyph_size, command, True
        self.bind("<ButtonRelease-1>", lambda e: self.enabled and self.command and self.command())
        self.tip = Tooltip(self, tr(tip))
        self.draw()

    def set_glyph(self, glyph, tip=None):
        self.glyph = GLYPH.get(glyph, glyph)
        if tip:
            self.tip.text = tr(tip)
        self.draw()

    def set_enabled(self, on):
        self.enabled = on
        self.config(cursor="hand2" if on else "arrow")
        self.draw()

    def draw(self):
        self.delete("all")
        w, h = self.size()
        fill = TAB_ON if self.hover and self.enabled else BLOCK
        self.create_oval(1, 1, w - 1, h - 1, fill=fill, outline=BORDER)
        self.create_text(w / 2, h / 2, text=self.glyph, fill=TEXT if self.enabled else G("#5e5e5e"),
                         font=(icon_font(self), self.glyph_size))


class PillButton(_Canvas):
    """Botão em pílula. primary=True é o botão azul da tela (um só por tela); expand=True ocupa a largura."""

    def __init__(self, parent, text, command, glyph=None, primary=False, height=42, size=11, min_width=0):
        self.text, self.glyph, self.primary, self.command, self.fsize = tr(text), GLYPH.get(glyph, glyph), primary, \
            command, size
        f = tkfont.Font(root=parent, font=(FONT, size, "bold" if primary else "normal"))
        u = unit(parent)
        w = max(min_width * u, f.measure(self.text) + (28 if glyph else 0) * u + 36 * u) / u
        super().__init__(parent, w, height)
        self.enabled, self.pressed = True, False
        self.bind("<ButtonPress-1>", lambda e: self._press(True))
        self.bind("<ButtonRelease-1>", self._release)
        self.draw()

    def _press(self, v):
        self.pressed = v and self.enabled
        self.draw()

    def _release(self, e):
        w, h = self.size()
        inside = 0 <= e.x <= w and 0 <= e.y <= h
        self._press(False)
        if inside and self.enabled and self.command:
            self.command()

    def set_text(self, text, glyph=None):
        self.text = tr(text)
        if glyph:
            self.glyph = GLYPH.get(glyph, glyph)
        self.draw()

    def set_enabled(self, on):
        self.enabled = on
        self.config(cursor="hand2" if on else "arrow")
        self.draw()

    def draw(self):
        self.delete("all")
        w, h = self.size()
        if self.primary:
            fill = ACCENT_HOVER if self.hover else ACCENT
            fg, outline = "white", fill
            if not self.enabled:
                fill = outline = _mix(ACCENT, BG, 0.55)
                fg = _mix("#ffffff", BG, 0.35)
        else:
            fill = TAB_ON if self.hover and self.enabled else BLOCK
            outline, fg = BORDER, TEXT if self.enabled else G("#5e5e5e")
        if self.pressed:
            fill = _mix(fill, "#000000", 0.2)
        round_rect(self, 1, 1, w - 1, h - 1, (h - 2) / 2, fill=fill, outline=outline)
        font = (FONT, self.fsize, "bold" if self.primary else "normal")
        if self.glyph:
            tw = tkfont.Font(root=self, font=font).measure(self.text)
            gap = 22 * self.u
            x0 = (w - tw - gap) / 2
            self.create_text(x0 + 7 * self.u, h / 2, text=self.glyph, fill=fg, font=(icon_font(self), self.fsize - 1))
            self.create_text(x0 + gap, h / 2, text=self.text, fill=fg, font=font, anchor="w")
        else:
            self.create_text(w / 2, h / 2, text=self.text, fill=fg, font=font)


class PillTag(_Canvas):
    """Opção em pílula com ícone (Vídeo / Só áudio / Trecho): azul-claro quando escolhida."""

    def __init__(self, parent, text, glyph, command, on=False, height=30):
        self.text, self.glyph, self.command, self.on = tr(text), GLYPH.get(glyph, glyph), command, on
        f = tkfont.Font(root=parent, font=(FONT, 9))
        u = unit(parent)
        super().__init__(parent, (f.measure(self.text) + 46 * u) / u, height)
        self.bind("<ButtonRelease-1>", lambda e: self.command and self.command())
        self.draw()

    def set_on(self, v):
        self.on = v
        self.draw()

    def draw(self):
        self.delete("all")
        w, h = self.size()
        if self.on:
            fill, outline, fg = _mix(SURFACE, ACCENT, 0.22), _mix(SURFACE, ACCENT, 0.5), _mix(ACCENT, "#ffffff", 0.35)
        else:
            fill, outline, fg = (TAB_ON if self.hover else SURFACE), BORDER, MUTED if not self.hover else TEXT
        round_rect(self, 1, 1, w - 1, h - 1, (h - 2) / 2, fill=fill, outline=outline)
        self.create_text(16 * self.u, h / 2, text=self.glyph, fill=fg, font=(icon_font(self), 9))
        self.create_text(28 * self.u, h / 2, text=self.text, fill=fg, font=(FONT, 9), anchor="w")


class Chip(_Canvas):
    """Quadradinho escolhível (12 px de raio). draw_icon(canvas, x0, y0, x1, y1, color) desenha o conteúdo;
    sem ele, usa o glyph."""

    def __init__(self, parent, tip, command, glyph=None, draw_icon=None, size=(46, 40), on=False):
        super().__init__(parent, *size)
        self.glyph, self.draw_icon, self.command, self.on = GLYPH.get(glyph, glyph), draw_icon, command, on
        self.bind("<ButtonRelease-1>", lambda e: self.command and self.command())
        Tooltip(self, tr(tip))
        self.draw()

    def set_on(self, v):
        self.on = v
        self.draw()

    def draw(self):
        self.delete("all")
        w, h = self.size()
        if self.on:
            fill, outline, fg, width = _mix(SURFACE, ACCENT, 0.16), ACCENT, _mix(ACCENT, "#ffffff", 0.3), 2
        else:
            fill, outline, fg, width = (TAB_ON if self.hover else SURFACE), BORDER, TEXT if self.hover else MUTED, 1
        round_rect(self, 1.5, 1.5, w - 1.5, h - 1.5, 12 * self.u, fill=fill, outline=outline, width=width)
        if self.draw_icon:
            m = 11 * self.u
            self.draw_icon(self, m, m, w - m, h - m, fg)
        elif self.glyph:
            self.create_text(w / 2, h / 2, text=self.glyph, fill=fg, font=(icon_font(self), 13))


class Card(tk.Canvas):
    """Bloco arredondado de fundo próprio; os filhos vão em .inner. radius 16 = cartão, 12 = bloco interno."""

    def __init__(self, parent, fill=BLOCK, radius=12, padx=12, pady=10, outline=None):
        super().__init__(parent, bg=parent.cget("bg"), highlightthickness=0, width=1, height=1)
        self.u = unit(parent)
        self.fill, self.radius, self.padx, self.pady, self.outline = fill, radius * self.u, int(padx * self.u), \
            int(pady * self.u), outline
        self.inner = tk.Frame(self, bg=fill)
        self._win = self.create_window(self.padx, self.pady, window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", self._fit)
        self.after_idle(self._fit)
        self.bind("<Configure>", self._redraw)

    def _fit(self, _=None):
        self.config(height=self.inner.winfo_reqheight() + 2 * self.pady)

    def _redraw(self, _=None):
        w, h = self.winfo_width(), self.winfo_height()
        self.delete("bg")
        round_rect(self, 1, 1, w - 1, h - 1, self.radius, fill=self.fill, outline=self.outline or self.fill,
                   tags="bg")
        self.tag_lower("bg")
        self.itemconfigure(self._win, width=max(1, w - 2 * self.padx))


class Metric(Card):
    """Número de resumo: rótulo pequeno em cima, valor grande embaixo."""

    def __init__(self, parent, title, value="—"):
        super().__init__(parent, BLOCK, radius=12, padx=12, pady=9)
        tk.Label(self.inner, text=tr(title), bg=BLOCK, fg=MUTED, font=(FONT, 9), anchor="w").pack(fill="x")
        self.value = tk.Label(self.inner, text=value, bg=BLOCK, fg=TEXT, font=(FONT, 15, "bold"), anchor="w")
        self.value.pack(fill="x")

    def set(self, value):
        self.value.config(text=value)


class StatusPill(_Canvas):
    """"Pr" verde quando o editor está conectado, vermelho quando não."""

    def __init__(self, parent, text="Pr", ok=False):
        super().__init__(parent, 44, 24, cursor="arrow")
        self.text, self.ok = text, ok
        self.tip = Tooltip(self, "")
        self.draw()

    def set(self, text, ok, tip=""):
        if (text, ok) != (self.text, self.ok):
            self.text, self.ok = text, ok
            self.draw()
        self.tip.text = tip

    def draw(self):
        self.delete("all")
        w, h = self.size()
        color, bg = (OK, OK_BG) if self.ok else (BAD, BAD_BG)
        round_rect(self, 1, 1, w - 1, h - 1, (h - 2) / 2, fill=bg, outline=bg)
        self.create_oval(10 * self.u, h / 2 - 3 * self.u, 16 * self.u, h / 2 + 3 * self.u, fill=color, outline=color)
        self.create_text(29 * self.u, h / 2, text=self.text, fill=color, font=(FONT, 9, "bold"))


class KeyCap(_Canvas):
    """Tecla (Ctrl + Espaço) num quadradinho de fonte mono; clicável para gravar outra."""

    def __init__(self, parent, text, command=None, height=26):
        self.text, self.command, self.recording = text, command, False
        super().__init__(parent, self._width_for(parent, text), height, cursor="hand2" if command else "arrow")
        self.bind("<ButtonRelease-1>", lambda e: self.command and self.command())
        self.draw()

    @staticmethod
    def _width_for(parent, text):
        return (tkfont.Font(root=parent, font=(MONO, 9)).measure(text) + 20 * unit(parent)) / unit(parent)

    def set(self, text, recording=False):
        self.text, self.recording = text, recording
        self.config(width=int(self._width_for(self, text) * self.u))
        self.draw()

    def draw(self):
        self.delete("all")
        w, h = self.size()
        outline = ACCENT if self.recording else (MUTED if self.hover and self.command else G("#3a3a3a"))
        round_rect(self, 1, 1, w - 1, h - 1, 8 * self.u, fill=FIELD, outline=outline)
        self.create_text(w / 2, h / 2, text=self.text, fill=ACCENT if self.recording else TEXT, font=(MONO, 9))


class Progress(tk.Canvas):
    """Barra fina em pílula."""

    def __init__(self, parent, height=6):
        super().__init__(parent, height=int(height * unit(parent)), bg=parent.cget("bg"), highlightthickness=0)
        self.value = 0.0
        self.bind("<Configure>", lambda e: self.draw())

    def set(self, v):
        self.value = max(0.0, min(1.0, v))
        self.draw()

    def draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        round_rect(self, 0, 0, w, h, h / 2, fill=BLOCK, outline=BLOCK)
        if self.value > 0:
            x = max(h, w * self.value)
            round_rect(self, 0, 0, x, h, h / 2, fill=ACCENT, outline=ACCENT)


def icon_slider(parent, variable, lo, hi, step, left, right, bg, left_tip="", right_tip=""):
    """Slider com um ícone de cada lado (Leve … Forte). Devolve a linha."""
    row = tk.Frame(parent, bg=bg)
    glyph_label(row, left, bg, tip=left_tip).pack(side="left")
    s = Slider(row, variable, lo, hi, step, bg, height=14)
    s.pack(side="left", fill="x", expand=True, padx=8)
    glyph_label(row, right, bg, tip=right_tip).pack(side="left")
    row.slider = s
    return row


def switch_row(parent, variable, glyph, text, bg, command=None):
    """Interruptor + ícone + nome (o nome fica: um interruptor sem nome não diz o que faz)."""
    row = tk.Frame(parent, bg=bg)
    Toggle(row, variable, bg, command=command).pack(side="left")
    glyph_label(row, glyph, bg, fg=TEXT, size=11).pack(side="left", padx=(2, 6))
    tk.Label(row, text=tr(text), bg=bg, fg=TEXT, font=(FONT, 10)).pack(side="left")
    return row


def screen(parent):
    """Cartão da tela (16 px de raio) preenchendo a página; devolve o frame onde a tela se monta."""
    outer = tk.Frame(parent, bg=BG)
    outer.pack(fill="both", expand=True, padx=px(parent, 12), pady=(px(parent, 4), px(parent, 12)))
    return outer
