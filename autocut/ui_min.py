"""Componentes do visual do Jrector no estilo Apple (macOS, modo escuro).

Regras (as mesmas em todas as telas):
  - título grande da tela em cima; as opções em blocos agrupados (#2c2c2e, cantos de 12 px) com linhas finas entre
    elas e o nome da seção em cinza, em caixa alta, acima de cada bloco (Group);
  - nome à esquerda, valor à direita em cinza; interruptores verdes; sliders finos com bolinha branca grande;
    escolhas exclusivas num controle de segmentos (Segmented);
  - um só botão principal por tela, azul preenchido, embaixo (PillButton primary); os secundários são cinza com
    texto azul;
  - ícones da fonte de ícones do Windows (Segoe Fluent Icons; Segoe MDL2 Assets no Windows 10), em quadradinhos
    coloridos ao lado das opções (SettingIcon), como nos Ajustes da Apple.
Tamanhos em px "de 100%": multiplique por unit (unit(root)) ao desenhar em Canvas.
"""
import tkinter as tk
from tkinter import font as tkfont

from . import settings
from .app import (ACCENT, ACCENT_HOVER, BG, BORDER, CARD, FONT, MONO, MUTED, PANEL, TAB_ON, TEXT, G,
                  Slider, Tooltip, _mix, aa_circle, round_rect, tr)

# cores do sistema (Apple, modo escuro)
SURFACE = BG             # fundo da janela
BLOCK = CARD             # blocos agrupados (onda, seções, linhas de lista)
SEP = BORDER             # linha fina entre as opções de um bloco
FILL3 = G("#48484a")     # trilho do slider, interruptor desligado
FILL4 = G("#3a3a3c")     # botões redondos, teclas
GREEN, RED, ORANGE, YELLOW = "#30d158", "#ff453a", "#ff9f0a", "#ffd60a"
PURPLE, INDIGO, TEAL, PINK = "#bf5af2", "#5e5ce6", "#64d2ff", "#ff375f"
OK, BAD = GREEN, RED
OK_BG, BAD_BG = _mix(PANEL, OK, 0.18), _mix(PANEL, BAD, 0.18)
CUT = RED                # trecho que sai
LINE = SEP               # (nome antigo)
LINE_HOVER = G("#5a5a5a")
SECONDARY = "#aeaeb2"    # ícone de segmento não escolhido

ICON_FONTS = ("Segoe Fluent Icons", "Segoe MDL2 Assets")
GLYPH = {
    "cut": "", "color": "", "ramp": "", "download": "", "settings": "",
    "play": "", "pause": "", "repeat": "", "speech": "", "info": "", "person": "",
    "movie": "", "export": "", "paste": "", "music": "", "gauge": "",
    "keyboard": "", "plus": "", "close": "", "search": "", "light": "",
    "strong": "", "folder": "", "refresh": "", "gallery": "", "flag": "",
    "timer": "", "list": "", "check": "", "tune": "", "open": "",
    "language": "", "swap": "", "wand": "", "sparkle": "", "minus": "",
    "fullscreen": "", "save": "",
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
    """rótulo pequeno e discreto (cinza)"""
    return tk.Label(parent, text=tr(text), bg=bg, fg=MUTED, font=(FONT, 9), anchor="w")


def large_title(parent, text, bg=BG, sub=""):
    """Título grande da tela (como os apps da Apple) e, embaixo, uma linha cinza opcional. Devolve (título, sub)."""
    t = tk.Label(parent, text=tr(text), bg=bg, fg=TEXT, font=(FONT, 17, "bold"), anchor="w")
    t.pack(fill="x")
    s = tk.Label(parent, text=sub, bg=bg, fg=MUTED, font=(FONT, 9), anchor="w")
    s.pack(fill="x", pady=(0, px(parent, 10)))
    return t, s


def pill(c, x0, y0, x1, y1, fill):
    """pílula exata (dois círculos e um retângulo): o polígono suavizado deixa as pontas meio quadradas"""
    round_rect(c, x0, y0, x1, y1, (y1 - y0) / 2, fill=fill)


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


# ---------- janela ----------
class TrafficLights(_Canvas):
    """Os três botões da janela do Mac: fechar (vermelho), minimizar (amarelo), maximizar (verde). Passando o mouse
    sobre eles, aparecem os símbolos (×, −, +)."""
    COLORS = (("#ff5f57", "#4d0000", "×"), ("#febc2e", "#5c3a00", "−"), ("#28c840", "#0a4d00", "+"))

    def __init__(self, parent, on_close, on_min, on_zoom):
        super().__init__(parent, 56, 14, cursor="arrow")
        self.actions = (on_close, on_min, on_zoom)
        self.bind("<ButtonRelease-1>", self._click)
        self.draw()

    def _hit(self, x):
        i = int(x / (20 * self.u))
        return i if 0 <= i < 3 else None

    def _click(self, e):
        i = self._hit(e.x)
        if i is not None:
            self.actions[i]()

    def draw(self):
        self.delete("all")
        w, h = self.size()
        r = 6 * self.u
        for i, (fill, mark, sym) in enumerate(self.COLORS):
            cx, cy = r + 1 + i * 20 * self.u, h / 2
            aa_circle(self, cx, cy, r, fill, _mix(fill, "#000000", 0.18))
            if self.hover:
                self.create_text(cx, cy - 0.5 * self.u, text=sym, fill=mark, font=(FONT, 8, "bold"))


class NavSegments(_Canvas):
    """Barra de navegação como o controle de segmentos da Apple: um trilho escuro, um ícone por tela e o
    escolhido num segmento mais claro."""

    def __init__(self, parent, items, command, seg=(30, 24)):
        self.items, self.command, self.seg = items, command, seg   # items: [(key, glyph, tip)]
        super().__init__(parent, len(items) * (seg[0] + 2) + 2, seg[1] + 4)
        self.on, self.hot = None, None
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", lambda e: self._set_hot(None), add="+")
        self.bind("<ButtonRelease-1>", self._click)
        self.draw()

    def _index(self, x):
        i = int((x - 2 * self.u) / ((self.seg[0] + 2) * self.u))
        return i if 0 <= i < len(self.items) else None

    def _set_hot(self, i):
        if i != self.hot:
            self.hot = i   # só o destaque: sem o nome da tela em balão
            self.draw()

    def _motion(self, e):
        self._set_hot(self._index(e.x))

    def _click(self, e):
        i = self._index(e.x)
        if i is not None:
            self.command(self.items[i][0])

    def set_on(self, key):
        if key != self.on:
            self.on = key
            self.draw()

    def set_items(self, items):
        """troca os ícones da barra (as abas escolhidas nos Ajustes); a largura acompanha"""
        self.items, self.hot = list(items), None
        self.config(width=int((len(self.items) * (self.seg[0] + 2) + 2) * self.u))
        self.draw()

    def draw(self):
        self.delete("all")
        w, h = self.size()
        w = min(w, int((len(self.items) * (self.seg[0] + 2) + 2) * self.u))   # logo depois de set_items
        u = self.u
        round_rect(self, 0, 0, w, h, 8 * u, fill=BG, outline=BG)
        sw, sh = self.seg[0] * u, self.seg[1] * u
        for i, (key, glyph, _) in enumerate(self.items):
            x0 = 2 * u + i * (sw + 2 * u)
            on = key == self.on
            if on or i == self.hot:
                fill = TAB_ON if on else FILL4
                round_rect(self, x0, 2 * u, x0 + sw, 2 * u + sh, 6 * u, fill=fill, outline=fill)
            self.create_text(x0 + sw / 2, h / 2, text=GLYPH.get(glyph, glyph), fill="#ffffff" if on else SECONDARY,
                             font=(icon_font(self), 11))


class StatusPill(_Canvas):
    """Cápsula "● Pr": verde com o editor conectado, vermelha sem."""

    def __init__(self, parent, text="Pr", ok=False):
        super().__init__(parent, 46, 20, cursor="arrow")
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
        pill(self, 0, 0, w - 1, h - 1, bg)
        self.create_text(w / 2, h / 2, text="● " + self.text, fill=color, font=(FONT, 8, "bold"))


# ---------- blocos agrupados ----------
class Group(tk.Frame):
    """Seção agrupada dos Ajustes da Apple: o nome da seção em cinza, caixa alta, e um bloco arredondado com as
    linhas separadas por um fio fino. row() devolve o frame de uma linha nova (fundo do bloco)."""

    def __init__(self, parent, title="", bg=BG, pady=(0, 16)):
        super().__init__(parent, bg=bg)
        self.u = unit(parent)
        if title:
            tk.Label(self, text=tr(title).upper(), bg=bg, fg=MUTED, font=(FONT, 8),
                     anchor="w").pack(fill="x", padx=int(12 * self.u), pady=(0, int(5 * self.u)))
        self.card = Card(self, BLOCK, radius=12, padx=2, pady=7)   # 2 px dos lados: o fundo das linhas não invade a curva dos cantos
        self.card.pack(fill="x")
        self.body = self.card.inner
        self._rows = 0
        self._pady = pady

    def place(self, **kw):   # (pack com o espaço padrão entre seções)
        self.pack(fill="x", pady=self._pady, **kw)
        return self

    def row(self, pady=8, sep=True):
        if self._rows and sep:
            tk.Frame(self.body, bg=SEP, height=1).pack(fill="x", padx=(int(12 * self.u), 0))
        self._rows += 1
        r = tk.Frame(self.body, bg=BLOCK)
        r.pack(fill="x", padx=int(12 * self.u), pady=int(pady * self.u))
        return r

    def value_row(self, text, value="", color=MUTED, icon=None, icon_bg=INDIGO):
        """linha "Nome ........ valor"; devolve o Label do valor"""
        r = self.row()
        if icon:
            SettingIcon(r, icon, icon_bg).pack(side="left", padx=(0, int(10 * self.u)))
        tk.Label(r, text=tr(text), bg=BLOCK, fg=TEXT, font=(FONT, 10), anchor="w").pack(side="left")
        v = tk.Label(r, text=value, bg=BLOCK, fg=color, font=(FONT, 10))
        v.pack(side="right")
        return v

    def switch_row(self, text, variable, command=None, icon=None, icon_bg=INDIGO):
        r = self.row(pady=6)
        if icon:
            SettingIcon(r, icon, icon_bg).pack(side="left", padx=(0, int(10 * self.u)))
        tk.Label(r, text=tr(text), bg=BLOCK, fg=TEXT, font=(FONT, 10), anchor="w").pack(side="left")
        sw = Switch(r, variable, command=command)
        sw.pack(side="right")
        return r

    def slider_row(self, variable, lo, hi, step):
        r = self.row(pady=0, sep=False)   # na mesma célula da linha de cima (nome e valor)
        r.pack_configure(pady=(0, int(6 * self.u)))
        s = MinSlider(r, variable, lo, hi, step, BLOCK)
        s.pack(fill="x")
        return s


class SettingIcon(_Canvas):
    """Ícone branco num quadradinho colorido de cantos arredondados (como nos Ajustes da Apple)."""

    def __init__(self, parent, glyph, color=INDIGO, size=24):
        super().__init__(parent, size, size, cursor="arrow")
        self.glyph, self.color = GLYPH.get(glyph, glyph), color
        self.draw()

    def draw(self):
        self.delete("all")
        w, h = self.size()
        round_rect(self, 0.5, 0.5, w - 0.5, h - 0.5, 6 * self.u, fill=self.color, outline=self.color)
        self.create_text(w / 2, h / 2, text=self.glyph, fill="#ffffff", font=(icon_font(self), 10))


class Segmented(_Canvas):
    """Controle de segmentos: opções exclusivas num trilho escuro, a escolhida num segmento cinza-claro.
    options: [(key, texto)]; command(key)."""

    def __init__(self, parent, options, command, value=None, height=26, min_seg=0):
        self.options, self.command, self.value = [(k, tr(t)) for k, t in options], command, value
        f = tkfont.Font(root=parent, font=(FONT, 9, "bold"))
        u = unit(parent)
        self.seg_w = max([f.measure(t) for _, t in self.options] + [0]) / u + 22
        self.seg_w = max(self.seg_w, min_seg)
        super().__init__(parent, len(self.options) * self.seg_w + 4, height)
        self.bind("<ButtonRelease-1>", self._click)
        self.draw()

    def _click(self, e):
        i = int((e.x - 2 * self.u) / (self.seg_w * self.u))
        if 0 <= i < len(self.options):
            self.set(self.options[i][0])
            if self.command:
                self.command(self.options[i][0])

    def set(self, value):
        if value != self.value:
            self.value = value
            self.draw()

    def draw(self):
        self.delete("all")
        w, h = self.size()
        u = self.u
        round_rect(self, 0, 0, w, h, 8 * u, fill=BG, outline=BG)
        sw = (w - 4 * u) / max(1, len(self.options))
        for i, (key, text) in enumerate(self.options):
            x0 = 2 * u + i * sw
            on = key == self.value
            if on:
                round_rect(self, x0, 2 * u, x0 + sw, h - 2 * u, 6 * u, fill=TAB_ON, outline=TAB_ON)
            self.create_text(x0 + sw / 2, h / 2, text=text, fill="#ffffff" if on else SECONDARY,
                             font=(FONT, 9, "bold" if on else "normal"))


# ---------- botões ----------
class IconTile(_Canvas):
    """Quadrado arredondado com um ícone (usado nas fileiras de ferramentas)."""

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
        fill = TAB_ON if self.on else (FILL3 if self.hover else FILL4)
        round_rect(self, 1, 1, w - 1, h - 1, 8 * self.u, fill=fill, outline=fill)
        self.create_text(w / 2, h / 2, text=self.glyph, fill="#ffffff", font=(icon_font(self), self.glyph_size))


class RoundIcon(_Canvas):
    """Botão redondo cinza só com ícone (ouvir, colar, exportar o LUT…)."""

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
        fill = FILL3 if self.hover and self.enabled else FILL4
        aa_circle(self, w / 2, h / 2, w / 2 - 1, fill)
        self.create_text(w / 2, h / 2, text=self.glyph, fill=ACCENT if self.enabled else G("#5e5e5e"),
                         font=(icon_font(self), self.glyph_size))


class PillButton(_Canvas):
    """Botão da Apple: primary=True é o botão principal (azul preenchido, texto branco em negrito, um só por tela);
    os outros são cinza com texto azul. Cantos de 10 px."""

    def __init__(self, parent, text, command, glyph=None, primary=False, height=40, size=11, min_width=0):
        self.text, self.glyph, self.primary, self.command, self.fsize = tr(text), GLYPH.get(glyph, glyph), primary, \
            command, size
        f = tkfont.Font(root=parent, font=(FONT, size, "bold"))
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
            fill = ACCENT_HOVER if self.hover and self.enabled else ACCENT
            fg = "#ffffff"
            if not self.enabled:
                fill, fg = _mix(ACCENT, BG, 0.55), _mix("#ffffff", BG, 0.4)
        else:
            fill = FILL4 if self.hover and self.enabled else BLOCK
            fg = ACCENT if self.enabled else G("#5e5e5e")
        if self.pressed:
            fill = _mix(fill, "#000000", 0.2)
        round_rect(self, 0.5, 0.5, w - 0.5, h - 0.5, 10 * self.u, fill=fill, outline=fill)
        font = (FONT, self.fsize, "bold" if self.primary else "normal")
        if self.glyph:
            tw = tkfont.Font(root=self, font=font).measure(self.text)
            gap = 22 * self.u
            x0 = (w - tw - gap) / 2
            self.create_text(x0 + 7 * self.u, h / 2, text=self.glyph, fill=fg, font=(icon_font(self), self.fsize - 2))
            self.create_text(x0 + gap, h / 2, text=self.text, fill=fg, font=font, anchor="w")
        else:
            self.create_text(w / 2, h / 2, text=self.text, fill=fg, font=font)


class PillTag(_Canvas):
    """Opção com ícone (Vídeo / Só áudio / Trecho): segmento cinza-claro quando escolhida."""

    def __init__(self, parent, text, glyph, command, on=False, height=28):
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
            fill, fg = TAB_ON, "#ffffff"
        else:
            fill, fg = (FILL3 if self.hover else FILL4), SECONDARY
        round_rect(self, 0.5, 0.5, w - 0.5, h - 0.5, 8 * self.u, fill=fill, outline=fill)
        self.create_text(16 * self.u, h / 2, text=self.glyph, fill=fg, font=(icon_font(self), 9))
        self.create_text(28 * self.u, h / 2, text=self.text, fill=fg, font=(FONT, 9), anchor="w")


class Chip(_Canvas):
    """Quadradinho escolhível. draw_icon(canvas, x0, y0, x1, y1, color) desenha o conteúdo; sem ele, usa o glyph."""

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
            fill, fg = TAB_ON, "#ffffff"
        else:
            fill, fg = (FILL3 if self.hover else FILL4), SECONDARY
        round_rect(self, 0.5, 0.5, w - 0.5, h - 0.5, 10 * self.u, fill=fill, outline=fill)
        if self.draw_icon:
            m = 11 * self.u
            self.draw_icon(self, m, m, w - m, h - m, fg)
        elif self.glyph:
            self.create_text(w / 2, h / 2, text=self.glyph, fill=fg, font=(icon_font(self), 13))


class Card(tk.Canvas):
    """Bloco arredondado de fundo próprio; os filhos vão em .inner."""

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
        round_rect(self, 0.5, 0.5, w - 0.5, h - 0.5, self.radius, fill=self.fill, outline=self.outline or self.fill,
                   tags="bg")
        self.tag_lower("bg")
        self.itemconfigure(self._win, width=max(1, w - 2 * self.padx))


class Metric(tk.Frame):
    """Número de resumo à Apple: rótulo cinza pequeno e o número grande, centralizados, sem caixa."""

    def __init__(self, parent, title, value="—"):
        super().__init__(parent, bg=parent.cget("bg"))
        tk.Label(self, text=tr(title), bg=self.cget("bg"), fg=MUTED, font=(FONT, 9)).pack()
        self.value = tk.Label(self, text=value, bg=self.cget("bg"), fg=TEXT, font=(FONT, 15, "bold"))
        self.value.pack()

    def set(self, value, color=TEXT):
        self.value.config(text=value, fg=color)


class KeyCap(_Canvas):
    """Tecla (Ctrl + Espaço) num quadradinho cinza; clicável para gravar outra."""

    def __init__(self, parent, text, command=None, height=24):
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
        fill = FILL3 if self.hover and self.command else FILL4
        round_rect(self, 0.5, 0.5, w - 0.5, h - 0.5, 6 * self.u, fill=fill,
                   outline=ACCENT if self.recording else fill)
        self.create_text(w / 2, h / 2, text=self.text, fill=ACCENT if self.recording else TEXT, font=(MONO, 9))


class Progress(tk.Canvas):
    """Barra fina."""

    def __init__(self, parent, height=4):
        super().__init__(parent, height=int(height * unit(parent)), bg=parent.cget("bg"), highlightthickness=0)
        self.value = 0.0
        self.bind("<Configure>", lambda e: self.draw())

    def set(self, v):
        self.value = max(0.0, min(1.0, v))
        self.draw()

    def draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        round_rect(self, 0, 0, w, h, h / 2, fill=FILL3, outline=FILL3)
        if self.value > 0:
            x = max(h, w * self.value)
            round_rect(self, 0, 0, x, h, h / 2, fill=ACCENT, outline=ACCENT)


class Switch(_Canvas):
    """Interruptor da Apple (42 × 26): verde ligado, cinza desligado, bolinha branca."""

    def __init__(self, parent, variable, command=None):
        super().__init__(parent, 42, 26)
        self.var, self.command = variable, command
        self.pos = 1.0 if variable.get() else 0.0
        self.bind("<ButtonRelease-1>", self._click)
        variable.trace_add("write", lambda *_: self._animate())
        self.draw()

    def _click(self, _):
        self.var.set(not self.var.get())
        if self.command:
            self.command()

    def _animate(self, i=1):
        end = 1.0 if self.var.get() else 0.0
        self.pos += (end - self.pos) * min(1.0, i / 4)
        self.draw()
        if abs(self.pos - end) > 0.01 and i < 8:
            self.after(15, lambda: self._animate(i + 1))
        else:
            self.pos = end
            self.draw()

    def draw(self):
        self.delete("all")
        w, h = self.size()
        fill = _mix(FILL3, GREEN, self.pos)
        pill(self, 0, 0, w, h, fill)
        r = h / 2 - 2 * self.u
        x = h / 2 + self.pos * (w - h)
        shade = _mix(fill, "#000000", 0.25)
        aa_circle(self, x, h / 2 + self.u, r, shade)
        aa_circle(self, x, h / 2, r, "#ffffff")


class MinSlider(Slider):
    """Slider da Apple: trilho fino, parte azul e bolinha branca grande (20 px)."""

    def __init__(self, parent, variable, lo, hi, step, bg):
        super().__init__(parent, variable, lo, hi, step, bg, height=14)
        self.u = unit(parent)
        self.config(height=int(24 * self.u))
        self.knob = 10.0

    def _grow(self, size):
        self.knob = {3.5: 10.0, 4.5: 10.5, 5.5: 11.0}.get(size, size)
        self.draw()

    def draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        cy, u = h / 2, self.u
        frac = (min(self.hi, max(self.lo, self._value())) - self.lo) / (self.hi - self.lo)
        x = 11 + frac * (w - 22)
        pill(self, 11 - 2 * u, cy - 2 * u, w - 11 + 2 * u, cy + 2 * u, FILL3)
        if x > 11:
            pill(self, 11 - 2 * u, cy - 2 * u, x, cy + 2 * u, ACCENT)
        k = self.knob * u
        aa_circle(self, x, cy, k, "#ffffff", "#c7c7cc")


def icon_slider(parent, variable, lo, hi, step, left, right, bg, left_tip="", right_tip=""):
    """Slider com um ícone de cada lado. Devolve a linha."""
    row = tk.Frame(parent, bg=bg)
    glyph_label(row, left, bg, tip=left_tip).pack(side="left")
    s = MinSlider(row, variable, lo, hi, step, bg)
    s.pack(side="left", fill="x", expand=True, padx=8)
    glyph_label(row, right, bg, tip=right_tip).pack(side="left")
    row.slider = s
    return row


def switch_row(parent, variable, glyph, text, bg, command=None):
    """Nome à esquerda e o interruptor à direita (como nos Ajustes)."""
    row = tk.Frame(parent, bg=bg)
    if glyph:
        glyph_label(row, glyph, bg, fg=TEXT, size=11).pack(side="left", padx=(0, 8))
    tk.Label(row, text=tr(text), bg=bg, fg=TEXT, font=(FONT, 10)).pack(side="left")
    Switch(row, variable, command=command).pack(side="right")
    return row


# ---------- rolagem ----------
class ScrollArea(tk.Frame):
    """Área que rola com a roda do mouse quando o conteúdo não cabe (os blocos da tela vão em .inner). A roda vale
    em qualquer ponto da área, menos sobre widgets que usam a roda para outra coisa (marque-os com
    widget.own_wheel = True; ex.: a onda do Autocut, que dá zoom)."""

    def __init__(self, parent, bg=BG):
        super().__init__(parent, bg=bg)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self._win = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda e: self.canvas.config(scrollregion=(0, 0, e.width, e.height)))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._win, width=e.width))
        self.bind_all("<MouseWheel>", self._wheel, add="+")

    def _wheel(self, e):
        w = self.winfo_containing(e.x_root, e.y_root)
        if w is None or not self.winfo_ismapped():
            return
        node = w
        while node is not None:
            if getattr(node, "own_wheel", False):
                return
            if node is self:
                break
            node = getattr(node, "master", None)
        if node is not self:
            return
        if self.inner.winfo_height() > self.canvas.winfo_height():
            self.canvas.yview_scroll(int(-e.delta / 120) * 3, "units")


def screen(parent):
    """Área da tela com a margem padrão; devolve o frame onde a tela se monta."""
    outer = tk.Frame(parent, bg=BG)
    outer.pack(fill="both", expand=True, padx=px(parent, 16), pady=(px(parent, 4), px(parent, 12)))
    return outer


class PickPopup:
    """Pop-up de cantos arredondados (como o balão do status) para escolher uma opção: linhas com o nome, uma bolinha
    verde nas opções "ligadas" e um ✓ na escolhida. Fecha ao clicar fora, com Esc ou ao escolher.

    items: [(chave, texto, ligada)]; on_pick(chave). Abre embaixo de `anchor`, alinhado à direita dele."""
    KEY = "#010203"   # cor "transparente" da janela: deixa os cantos arredondados de verdade
    current = None

    def __init__(self, anchor, items, selected, on_pick):
        if PickPopup.current is not None:   # clicar de novo na cápsula fecha o que está aberto
            PickPopup.current.close()
            return
        PickPopup.current = self
        self.items, self.selected, self.on_pick = items, selected, on_pick
        self.hot = None
        u = self.u = unit(anchor)
        self.row_h, self.pad, self.w = int(30 * u), int(6 * u), int(176 * u)
        self.h = self.row_h * len(items) + 2 * self.pad
        tw = self.tw = tk.Toplevel(anchor)
        tw.overrideredirect(True)
        tw.attributes("-topmost", True)
        tw.configure(bg=self.KEY)
        tw.attributes("-transparentcolor", self.KEY)
        self.c = tk.Canvas(tw, width=self.w, height=self.h, bg=self.KEY, highlightthickness=0, cursor="hand2")
        self.c.pack()
        x = anchor.winfo_rootx() + anchor.winfo_width() - self.w
        y = anchor.winfo_rooty() + anchor.winfo_height() + int(4 * u)
        tw.geometry(f"+{max(0, x)}+{y}")
        self.c.bind("<Motion>", lambda e: self._hot(self._row(e.y)))
        self.c.bind("<Leave>", lambda e: self._hot(None))
        self.c.bind("<ButtonRelease-1>", self._click)
        tw.bind("<Escape>", lambda e: self.close())
        tw.bind("<FocusOut>", lambda e: tw.after(80, self._lost_focus))
        self.draw()
        tw.update_idletasks()
        tw.focus_force()

    def _lost_focus(self):
        if self.tw.winfo_exists() and self.tw.focus_displayof() is None:
            self.close()

    def _row(self, y):
        i = int((y - self.pad) // self.row_h)
        return i if 0 <= i < len(self.items) else None

    def _hot(self, i):
        if i != self.hot:
            self.hot = i
            self.draw()

    def _click(self, e):
        i = self._row(e.y)
        if i is not None:
            key = self.items[i][0]
            self.close()
            self.on_pick(key)

    def close(self):
        PickPopup.current = None
        try:
            self.tw.destroy()
        except tk.TclError:
            pass

    def draw(self):
        c, u = self.c, self.u
        c.delete("all")
        round_rect(c, 1, 1, self.w - 1, self.h - 1, 14 * u, fill=PANEL, outline=BORDER, width=1)
        for i, (key, text, on) in enumerate(self.items):
            y0 = self.pad + i * self.row_h
            if i == self.hot:
                round_rect(c, self.pad, y0, self.w - self.pad, y0 + self.row_h, 9 * u, fill=FILL4, outline=FILL4)
            cy = y0 + self.row_h / 2
            if on:
                aa_circle(c, 18 * u, cy, 3.5 * u, GREEN)
            chosen = key == self.selected
            c.create_text(30 * u, cy, text=tr(text), anchor="w", fill=ACCENT if chosen else TEXT,
                          font=(FONT, 10, "bold" if chosen else "normal"))
            if chosen:
                c.create_text(self.w - 16 * u, cy, text=GLYPH["check"], fill=ACCENT,
                              font=(icon_font(c), 10))
