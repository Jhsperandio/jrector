"""Jrector · Autocut: analisa o áudio, mostra a prévia dos cortes e exporta para Premiere/DaVinci."""
import bisect
import json
import math
import os
import queue
import shutil
import subprocess
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, messagebox, ttk

from . import engine, export, failures, link, paths, player, repeats, settings
from .i18n import TStringVar, tr

ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
CONFIG_DIR = paths.DATA_DIR
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")
try:  # arrastar e soltar arquivos (opcional: sem a biblioteca o app funciona só com os botões)
    from tkinterdnd2 import DND_FILES, TkinterDnD
except ImportError:
    DND_FILES = TkinterDnD = None

MEDIA_EXTS = {".mp4", ".mov", ".mkv", ".mxf", ".avi", ".m4v", ".wav", ".mp3", ".m4a", ".aac", ".flac"}
MEDIA_TYPES = [("Mídia", "*.mp4 *.mov *.mkv *.mxf *.avi *.m4v *.wav *.mp3 *.m4a *.aac *.flac"), ("Todos", "*.*")]

# ---------- tema ----------
# O tema escolhido nas configurações transforma os cinzas do tema Black (G) e troca a cor de destaque.
#   black:   cinzas neutros e escuros, como os painéis do Premiere
#   davinci: cinza médio do DaVinci Resolve, com o laranja dele
#   glass:   Liquid Glass (estilo Apple): painéis brancos sobre um fundo quase branco, cantos bem redondos e
#            borda de vidro (aro cinza-claro com um brilho branco por dentro); as prévias de vídeo continuam escuras
THEME_SPEC = {
    "black": {"lift": 0, "gain": 1.0, "tint": None, "accent": ("#1473e6", "#2680eb"), "alpha": 1.0},
    "davinci": {"lift": 18, "gain": 0.93, "tint": None, "accent": ("#e8772e", "#f08a45"), "alpha": 1.0},
    "glass": {"light": True, "tint": ("#eef1f6", 0.15), "accent": ("#0a84ff", "#3d9bff"), "alpha": 1.0,
              "pill": True, "rim": "#e2e4e9", "rim_inner": "#ffffff", "knob_rim": "#b4bac3",
              # papéis dos cinzas do Black no claro: fundo, painel, trilho dos seletores (afundado), campo, borda,
              # aba selecionada (branca, saltada), trilho e botão dos sliders, vídeo
              "map": {"#0e0e0e": "#f1f2f5", "#151515": "#fcfcfd", "#1c1c1c": "#eceef2", "#111111": "#ffffff",
                      "#2a2a2a": "#e2e4e9", "#2e2e2e": "#ffffff", "#363636": "#f7f8fa", "#3a3a3a": "#d3d7dd",
                      "#d9d9d9": "#ffffff", "#e6e6e6": "#ffffff", "#ffffff": "#ffffff", "#0b0b0b": "#1f2228",
                      "#000000": "#1f2228"},
              "colors": {"cut_bg": "#f7dcda", "margin_bg": "#d9f1e2", "repeat_bg": "#e8e1fb", "fail_bg": "#fadfeb"}},
}
THEME = THEME_SPEC[settings.CURRENT["theme"]]


def _light_gray(v):
    """cinza do Black (escuro) para o claro: fundos viram quase branco, linhas cinza-claro, textos escuros"""
    if v <= 40:
        return min(255, round(240 + (v - 14) * 0.6))
    if v < 100:
        return round(222 - (v - 40) * 0.8)
    return max(0, round(250 - v * 1.05))


def G(color, spec=None):
    """Cinza do tema Black (#rrggbb com r = g = b) convertido para o tema atual (ou spec); outras cores passam direto."""
    spec = spec or THEME
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    if not r == g == b:
        return color
    if color.lower() in spec.get("map", {}):
        return spec["map"][color.lower()]
    v = _light_gray(r) if spec.get("light") else min(255, round(spec["lift"] + r * spec["gain"]))
    out = f"#{v:02x}{v:02x}{v:02x}"
    if spec["tint"] and (not spec.get("light") or v > 150):   # no claro, só os fundos ganham o tom frio
        tint, amount = spec["tint"]
        out = "#" + "".join(f"{round(int(out[i:i + 2], 16) * (1 - amount) + int(tint[i:i + 2], 16) * amount):02x}"
                            for i in (1, 3, 5))
    return out


BG = G("#0e0e0e")
PANEL = G("#151515")
CARD = G("#1c1c1c")
FIELD = G("#111111")
BORDER = G("#2a2a2a")
TEXT = G("#d4d4d4")
MUTED = G("#7c7c7c")
ACCENT, ACCENT_HOVER = THEME["accent"]
TAB_ON, TAB_ON_HOVER = G("#2e2e2e"), G("#363636")   # aba / opção selecionada
ON_FG = TEXT if THEME.get("light") else "white"     # texto da aba selecionada
WAVE = G("#cfcfcf")
_C = THEME.get("colors", {})
CUT_BG, CUT_FG = _C.get("cut_bg", "#2e1515"), "#c8463f"
MARGIN_BG, MARGIN_FG = _C.get("margin_bg", "#112619"), "#3fae6f"
MIN_LINE, MAX_LINE = "#e5483f", "#e0a03a"
OVERVIEW_BG, OVERVIEW_WAVE = G("#181818"), G("#8f8f8f")
VIEWPORT = "#5a9cf0"
VIDEO_CLIP, AUDIO_CLIP = "#3f6f9f", "#3e8a5c"
REPEAT_BG, REPEAT_FG = _C.get("repeat_bg", "#2a1d4a"), "#9b7bff"
FAIL_BG, FAIL_FG = _C.get("fail_bg", "#3a1630"), "#ff5ca8"
FONT = "Segoe UI"
MONO = "Consolas"

# Estilo Apple (macOS, modo escuro) no tema padrão: fundo #1c1c1e, blocos agrupados #2c2c2e, linhas #3a3a3c, texto
# #f2f2f7 / cinza #8e8e93, azul do sistema #0a84ff, verde/vermelho/laranja do sistema. A fonte é a Segoe UI Variable
# (a mais parecida com a SF Pro da Apple) quando o Windows tem.
APPLE = settings.CURRENT["theme"] == "black"
if APPLE:
    BG, PANEL, CARD, FIELD, BORDER = "#1c1c1e", "#2c2c2e", "#2c2c2e", "#1c1c1e", "#3a3a3c"
    TEXT, MUTED = "#f2f2f7", "#8e8e93"
    ACCENT, ACCENT_HOVER = "#0a84ff", "#409cff"
    TAB_ON, TAB_ON_HOVER = "#636366", "#48484a"
    ON_FG = "#ffffff"
    MIN_LINE, MAX_LINE = "#ff453a", "#ff9f0a"
    CUT_FG, MARGIN_FG = "#ff453a", "#30d158"
    if os.path.exists(os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "SegUIVar.ttf")):
        FONT = "Segoe UI Variable Text"

DB_TOP, DB_BOTTOM = 0.0, -80.0
GUTTER = 46          # espaço da escala de dB à esquerda da forma de onda
RULER = 22           # altura da régua de tempo

# Presets de ritmo: (remover silêncios maiores que, intervalo mínimo entre cortes, margem antes, margem depois) em ms
PRESETS = {
    "Calmo": (800, 300, 250, 300),
    "Medido": (500, 250, 200, 200),
    "Ritmado": (350, 200, 120, 150),
    "Enérgico": (250, 150, 80, 100),
    "Agitado": (150, 100, 40, 60),
}
TIME_FIELDS = ("min_silence", "min_gap", "pad_before", "pad_after")

XFADES = [
    ("none", "Sem transição (corte seco)"),
    ("audio", "Crossfade só no áudio"),
    ("both", "Crossfade no áudio e no vídeo"),
]

TABS = [("cuts", "Cortes"), ("repeats", "Repetições"), ("failures", "Falhas"), ("format", "Formato")]

MODES = [
    ("remove", "Remover silêncios"),
    ("disable", "Manter silêncios (desativados, para revisar)"),
    ("mute", "Silenciar o áudio dos silêncios"),
    ("gap", "Remover silêncios mas manter os espaços"),
]


EDITOR_NAMES = {"premiere": "Premiere", "resolve": "DaVinci"}


def _shifted(ranges, done, fps):
    """Trechos (segundos da sequência original) depois que a timeline já perdeu `done`: cada um anda para trás o
    tanto que foi tirado antes dele. Arredonda nos frames como a extensão do Premiere faz."""
    def snap(t):
        return round(t * fps) / fps
    out = []
    for s, e in ranges:
        gone = sum(snap(b) - snap(a) for a, b in done if b <= s + 1e-6)
        out.append([snap(s) - gone, snap(e) - gone])
    return out


def load_config():
    try:
        with open(CONFIG_FILE, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def save_config(data):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(CONFIG_FILE, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
    except OSError:
        pass


def fmt_time(sec, decimals=True):
    sec = max(0, sec)
    h, m, s = int(sec // 3600), int(sec // 60 % 60), sec % 60
    core = f"{m:02d}:{s:05.2f}" if decimals else f"{m:02d}:{int(s):02d}"
    return f"{h}:{core}" if h else core


# ---------- widgets ----------
class Tooltip:
    def __init__(self, widget, text):
        self.widget, self.text, self.tip = widget, text, None
        widget.bind("<Enter>", self.show)
        widget.bind("<Leave>", self.hide)

    def show(self, _):
        x = self.widget.winfo_rootx() + 16
        y = self.widget.winfo_rooty() + 20
        self.tip = tk.Toplevel(self.widget)
        self.tip.wm_overrideredirect(True)
        self.tip.wm_geometry(f"+{x}+{y}")
        tk.Label(self.tip, text=self.text, bg=G("#000000"), fg="white" if THEME.get("light") else TEXT, font=(FONT, 9), justify="left",
                 wraplength=260, padx=8, pady=6).pack()

    def hide(self, _):
        if self.tip:
            self.tip.destroy()
            self.tip = None


def info_icon(parent, text, bg):
    lbl = tk.Label(parent, text="ⓘ", bg=bg, fg=MUTED, font=(FONT, 10), cursor="question_arrow")
    Tooltip(lbl, text)
    return lbl


def _mix(c1, c2, t):
    """Interpola duas cores #rrggbb (t de 0 a 1)."""
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, b))


_AA = {}


def _aa_image(c, w, h, ox, oy, bw, bh, r, color, crop=None, hole=0.0):
    """Forma arredondada suavizada (antialiasing) como imagem com transparência: desenhada 4x maior e reduzida.
    O Canvas do Tk não suaviza bordas, e os cantos e círculos ficavam serrilhados. hole: vazada por dentro (um
    contorno de `hole` px), para os contornos sem preenchimento."""
    key = (w, h, round(ox * 4), round(oy * 4), round(bw * 4), round(bh * 4), round(r * 4), color, crop,
           round(hole * 4))
    img = _AA.get(key)
    if img is None:
        from PIL import Image, ImageDraw, ImageTk
        k = 4
        m = Image.new("L", (w * k, h * k), 0)
        d = ImageDraw.Draw(m)
        d.rounded_rectangle((ox * k, oy * k, (ox + bw) * k - 1, (oy + bh) * k - 1), radius=r * k, fill=255)
        if hole > 0 and bw > 2 * hole and bh > 2 * hole:
            d.rounded_rectangle(((ox + hole) * k, (oy + hole) * k, (ox + bw - hole) * k - 1, (oy + bh - hole) * k - 1),
                                radius=max(0.0, r - hole) * k, fill=0)
        im = Image.new("RGBA", (w, h), tuple(v // 257 for v in c.winfo_rgb(color)) + (255,))
        im.putalpha(m.resize((w, h), Image.LANCZOS))
        if crop:
            im = im.crop(crop)
        if len(_AA) > 600:   # quem está na tela segura a própria referência (abaixo): limpar o cache é seguro
            _AA.clear()
        img = _AA[key] = ImageTk.PhotoImage(im, master=c)
    return img


def _aa_put(c, x, y, img, tags):
    iid = c.create_image(x, y, image=img, anchor="nw", tags=tags)
    refs = c.__dict__.setdefault("_aa_refs", {})
    if len(refs) > 48:
        alive = set(c.find_all())
        for dead in [i for i in refs if i not in alive]:
            del refs[dead]
    refs[iid] = img   # o Tk apaga a imagem se o Python soltar a referência
    return iid


def _aa_round_rect(c, x1, y1, x2, y2, r, fill, tags, hole=0.0):
    X1, Y1, X2, Y2 = math.floor(x1), math.floor(y1), math.ceil(x2), math.ceil(y2)
    w, h = X2 - X1, Y2 - Y1
    if w * h <= 40000 or (hole and w * h <= 400000):
        return _aa_put(c, X1, Y1, _aa_image(c, w, h, x1 - X1, y1 - Y1, x2 - x1, y2 - y1, r, fill, hole=hole), tags)
    if hole:
        raise ValueError("contorno grande demais")
    # blocos grandes: só os quatro cantos viram imagem, o resto são retângulos comuns (rápido de redesenhar)
    ri = math.ceil(r)
    first = c.create_rectangle(X1 + ri, Y1, X2 - ri, Y2, fill=fill, outline="", width=0, tags=tags)
    c.create_rectangle(X1, Y1 + ri, X2, Y2 - ri, fill=fill, outline="", width=0, tags=tags)
    for x, y, box in ((X1, Y1, (0, 0, ri, ri)), (X2 - ri, Y1, (ri, 0, 2 * ri, ri)),
                      (X1, Y2 - ri, (0, ri, ri, 2 * ri)), (X2 - ri, Y2 - ri, (ri, ri, 2 * ri, 2 * ri))):
        _aa_put(c, x, y, _aa_image(c, 2 * ri, 2 * ri, 0, 0, 2 * ri, 2 * ri, r, fill, box), tags)
    return first


def aa_circle(c, cx, cy, r, fill, outline=None, width=1, tags=None):
    """Círculo suavizado; com outline, um anel de `width` px em volta."""
    if outline and outline != fill:
        R = r + width / 2
        round_rect(c, cx - R, cy - R, cx + R, cy + R, R, fill=outline, tags=tags)
        r -= width / 2
    return round_rect(c, cx - r, cy - r, cx + r, cy + r, r, fill=fill, tags=tags)


def aa_line(c, pts, color, width=2, tags=None):
    """Linha (ou curva, pela lista de pontos) suavizada: desenhada 4x maior com o Pillow, por cima do que já está no
    Canvas (fundo transparente). Devolve None se não deu (o chamador desenha a linha comum)."""
    try:
        from PIL import Image, ImageDraw, ImageTk
        xs, ys = pts[0::2], pts[1::2]
        pad = width + 2
        X0, Y0 = math.floor(min(xs) - pad), math.floor(min(ys) - pad)
        W, H = math.ceil(max(xs) + pad) - X0, math.ceil(max(ys) + pad) - Y0
        k = 4
        rgb = tuple(v // 257 for v in c.winfo_rgb(color))
        im = Image.new("RGBA", (W * k, H * k), rgb + (0,))
        xy = [((x - X0) * k, (y - Y0) * k) for x, y in zip(xs, ys)]
        d = ImageDraw.Draw(im)
        d.line(xy, fill=rgb + (255,), width=max(1, int(round(width * k))), joint="curve")
        rr = width * k / 2   # pontas redondas
        for x, y in (xy[0], xy[-1]):
            d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=rgb + (255,))
        return _aa_put(c, X0, Y0, ImageTk.PhotoImage(im.resize((W, H), Image.LANCZOS), master=c), tags)
    except Exception:  # noqa: BLE001
        return None


def round_rect(c, x1, y1, x2, y2, r, **kw):
    """Retângulo de cantos arredondados num Canvas, suavizado (com ou sem contorno); com tracejado, polígono comum."""
    fill, outline = kw.get("fill"), kw.get("outline", kw.get("fill"))
    width = float(kw.get("width", 1) or 1)
    tags = kw.get("tags")
    r0 = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    if set(kw) <= {"fill", "outline", "tags", "width"} and r0 >= 1 and x2 - x1 >= 2 and y2 - y1 >= 2             and (fill or outline):
        try:
            if not outline or outline == fill:
                return _aa_round_rect(c, x1, y1, x2, y2, r0, fill, tags)
            # contorno de outra cor: o contorno (vazado) por cima do preenchimento, os dois suavizados
            first = _aa_round_rect(c, x1, y1, x2, y2, r0, fill, tags) if fill else None
            ring = _aa_round_rect(c, x1, y1, x2, y2, r0, outline, tags, hole=width)
            return first or ring
        except Exception:  # noqa: BLE001
            pass
    # arcos de círculo de verdade: o polígono suavizado do Tk (smooth=True) quase não arredondava (raio de ~1 px)
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    n = max(3, int(r))
    pts = []
    for cx, cy, start in ((x2 - r, y1 + r, -90), (x2 - r, y2 - r, 0), (x1 + r, y2 - r, 90), (x1 + r, y1 + r, 180)):
        for i in range(n + 1):
            ang = math.radians(start + 90 * i / n)
            pts += [cx + r * math.cos(ang), cy + r * math.sin(ang)]
    return c.create_polygon(pts, **kw)


def mask_corners(c, w, h, r, color):
    """Pinta os cantos de fora com a cor do fundo, deixando o conteúdo do Canvas arredondado."""
    corners = ((0, 0, r, r, 90), (w, 0, w - r, r, 0), (w, h, w - r, h - r, 270), (0, h, r, h - r, 180))
    for cx, cy, ox, oy, start in corners:
        pts = [cx, cy]
        for i in range(9):
            ang = math.radians(start + i * 90 / 8)
            pts += [ox + r * math.cos(ang), oy - r * math.sin(ang)]
        c.create_polygon(pts, fill=color, outline=color)


class Animator:
    """Executa uma transição suave (ease-out) chamando step(t) com t de 0 a 1."""

    def __init__(self, widget):
        self.widget, self.job = widget, None

    def run(self, step, duration=120):
        if self.job:
            self.widget.after_cancel(self.job)
        frames = max(1, duration // 15)

        def tick(i=1):
            t = i / frames
            step(1 - (1 - t) ** 3)
            self.job = self.widget.after(15, tick, i + 1) if i < frames else None
        tick()


class RoundButton(tk.Canvas):
    def __init__(self, parent, text, command, primary=False, small=False):
        text = tr(text)   # mede o texto já no idioma escolhido
        self.font = (FONT, 9 if small else (11 if primary else 10), "bold" if primary else "normal")
        f = tkfont.Font(root=parent, font=self.font)
        padx, pady = (10, 4) if small else ((18, 11) if primary else (14, 6))
        w, h = f.measure(text) + 2 * padx, f.metrics("linespace") + 2 * pady
        super().__init__(parent, width=w, height=h, bg=parent.cget("bg"), highlightthickness=0, cursor="hand2")
        self.text, self.command = text, command
        self.radius = h / 2 if THEME.get("pill") else (8 if small else (10 if primary else 9))
        self.base, self.hover_color = (ACCENT, ACCENT_HOVER) if primary else (CARD, BORDER)
        self.fg = "white" if primary else TEXT
        self.enabled, self.hovering = True, False
        self.color = self.base
        self.anim = Animator(self)
        self.bind("<Configure>", lambda e: self.draw())
        self.bind("<Enter>", lambda e: self._hover(True))
        self.bind("<Leave>", lambda e: self._hover(False))
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)

    def _fade(self, target, duration=140):
        start = self.color

        def step(t):
            self.color = _mix(start, target, t)
            self.draw()
        self.anim.run(step, duration)

    def _hover(self, on):
        self.hovering = on
        if self.enabled:
            self._fade(self.hover_color if on else self.base)

    def _press(self, _):
        if self.enabled:
            self._fade(_mix(self.base, G("#000000"), 0.25), 60)

    def _release(self, e):
        if not self.enabled:
            return
        inside = 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height()
        self._fade(self.hover_color if inside else self.base)
        if inside and self.command:
            self.command()

    def set_colors(self, base, fg, hover=None):
        self.base, self.fg = base, fg
        self.hover_color = hover or (ACCENT_HOVER if base == ACCENT else BORDER)
        self._fade(self.hover_color if self.hovering else base)

    def set_text(self, text):
        self.text = tr(text)
        f = tkfont.Font(root=self, font=self.font)
        self.config(width=max(int(self.cget("width")), f.measure(self.text) + 24))
        self.draw()

    def set_enabled(self, on):
        self.enabled = on
        self.config(cursor="hand2" if on else "arrow")
        self.color = (self.hover_color if self.hovering else self.base) if on else self.base
        self.draw()

    def draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4:
            w, h = int(self.cget("width")), int(self.cget("height"))
        fill = self.color if self.enabled else _mix(self.base, BG, 0.55)
        fg = self.fg if self.enabled else G("#5e5e5e")
        round_rect(self, 1, 1, w - 1, h - 1, self.radius, fill=fill, outline=fill)
        self.create_text(w / 2, h / 2, text=self.text, fill=fg, font=self.font)


def make_button(parent, text, command, primary=False, small=False):
    return RoundButton(parent, text, command, primary=primary, small=small)


class RoundFrame(tk.Canvas):
    """Painel de cantos arredondados. Os widgets filhos vão em .inner."""

    def __init__(self, parent, fill, radius=14, padx=12, pady=10, outline=None, fill_x=True, stretch=False):
        super().__init__(parent, bg=parent.cget("bg"), highlightthickness=0, width=1, height=1)
        self.fill, self.radius, self.padx, self.pady = fill, (max(radius, 16) if radius >= 10 else radius) if THEME.get("pill") else min(radius, 12), padx, pady
        self.outline, self.fill_x, self.stretch = outline, fill_x, stretch
        self.inner = tk.Frame(self, bg=fill)
        self._win = self.create_window(padx, pady, window=self.inner, anchor="nw")
        if not stretch:
            # Canvas fora da área visível não recebe <Configure>: mede também quando a interface fica ociosa.
            self.inner.bind("<Configure>", self._fit)
            self.after_idle(self._fit)
        self.bind("<Configure>", self._redraw)

    def _fit(self, _=None):
        kw = {"height": self.inner.winfo_reqheight() + 2 * self.pady}
        if not self.fill_x:
            kw["width"] = self.inner.winfo_reqwidth() + 2 * self.padx
        self.config(**kw)

    def set_outline(self, color):
        self.outline = color
        self._redraw()

    def _redraw(self, _=None):
        w, h = self.winfo_width(), self.winfo_height()
        self.delete("bg")
        round_rect(self, 1, 1, w - 1, h - 1, self.radius, fill=self.fill,
                   outline=self.outline or THEME.get("rim") or self.fill, width=1, tags="bg")
        if THEME.get("rim_inner") and not self.outline and w > 8 and h > 8:   # brilho de vidro por dentro do aro
            round_rect(self, 2.5, 2.5, w - 2.5, h - 2.5, max(0, self.radius - 1.5), fill="",
                       outline=THEME["rim_inner"], width=1, tags="bg")
        self.tag_lower("bg")
        if self.fill_x:
            self.itemconfigure(self._win, width=max(1, w - 2 * self.padx))
        if self.stretch:
            self.itemconfigure(self._win, height=max(1, h - 2 * self.pady))


class Toggle(tk.Canvas):
    def __init__(self, parent, variable, bg, command=None):
        super().__init__(parent, width=42, height=24, bg=bg, highlightthickness=0, cursor="hand2")
        self.var, self.command = variable, command
        self.pos = 1.0 if variable.get() else 0.0
        self.anim = Animator(self)
        self.bind("<Button-1>", self._click)
        variable.trace_add("write", lambda *_: self._animate())
        self.draw()

    def _click(self, _):
        self.var.set(not self.var.get())
        if self.command:
            self.command()

    def _animate(self):
        start, end = self.pos, 1.0 if self.var.get() else 0.0

        def step(t):
            self.pos = start + (end - start) * t
            self.draw()
        self.anim.run(step, 160)

    def draw(self):
        self.delete("all")
        fill = _mix(G("#3a3a3a"), ACCENT, self.pos)
        round_rect(self, 5, 5, 37, 19, 7, fill=fill, outline=fill)   # pílula fina, como a do Lumetri
        x = 12 + self.pos * 18
        self.create_oval(x - 5, 7, x + 5, 17, fill=G("#e6e6e6"), outline=G("#e6e6e6"))


class Slider(tk.Canvas):
    """Slider compacto (estilo Lumetri): trilho fino, parte preenchida e botão pequeno que cresce ao arrastar."""

    def __init__(self, parent, variable, lo, hi, step, bg, color=ACCENT, height=14):
        super().__init__(parent, width=80, height=min(height, 14), bg=bg, highlightthickness=0, cursor="hand2")
        self.var, self.lo, self.hi, self.step, self.color = variable, lo, hi, step, color
        self.knob = 3.5
        self.anim = Animator(self)
        self.bind("<Configure>", lambda e: self.draw())
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._set)
        self.bind("<ButtonRelease-1>", lambda e: self._grow(3.5))
        self.bind("<Enter>", lambda e: self._grow(4.5))
        self.bind("<Leave>", lambda e: self._grow(3.5))
        variable.trace_add("write", lambda *_: self.draw())

    def _grow(self, size):
        start = self.knob

        def step(t):
            self.knob = start + (size - start) * t
            self.draw()
        self.anim.run(step, 100)

    def _press(self, event):
        self._grow(5.5)
        self._set(event)

    def _value(self):
        try:
            return float(self.var.get())
        except (tk.TclError, ValueError):
            return self.lo

    def _set(self, event):
        w = self.winfo_width()
        frac = min(1.0, max(0.0, (event.x - 11) / max(1, w - 22)))
        v = self.lo + frac * (self.hi - self.lo)
        v = round(round(v / self.step) * self.step, 4)
        if isinstance(self.var, tk.StringVar):
            text = str(int(v)) if self.step >= 1 else str(v)
            if self.var.get() != text:
                self.var.set(text)
        elif abs(self._value() - v) > 1e-9:
            self.var.set(v)

    def draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        cy = h / 2
        frac = (min(self.hi, max(self.lo, self._value())) - self.lo) / (self.hi - self.lo)
        x = 11 + frac * (w - 22)
        self.create_line(11, cy, w - 11, cy, fill=G("#3a3a3a"), width=2, capstyle="round")
        self.create_line(11, cy, x, cy, fill=self.color, width=2, capstyle="round")
        k = self.knob
        self.create_oval(x - k, cy - k, x + k, cy + k, fill=G("#d9d9d9"), outline=THEME.get("knob_rim") or G("#d9d9d9"))


def draw_crossfade(c, x1, x2, y1, y2, color, label=None):
    """Bloco de transição no estilo do DaVinci: fade-out do clipe A cruzando com o fade-in do B."""
    edge = _mix(color, G("#ffffff"), 0.45)
    round_rect(c, x1, y1, x2, y2, 4, fill=G("#141414"), outline=edge)
    top, bot = y1 + 3, y2 - 3
    out_pts, in_pts = [], []
    for i in range(13):
        t = i / 12
        x = x1 + 2 + (x2 - x1 - 4) * t
        out_pts += [x, bot - (bot - top) * math.cos(t * math.pi / 2)]   # ganho de A: 1 → 0
        in_pts += [x, bot - (bot - top) * math.sin(t * math.pi / 2)]    # ganho de B: 0 → 1
    for pts, col in ((out_pts, _mix(color, G("#ffffff"), 0.25)), (in_pts, G("#ffffff"))):
        if aa_line(c, pts, col, 2) is None:
            c.create_line(pts, fill=col, width=2, smooth=True)
    if label and x2 - x1 > 46:
        c.create_text((x1 + x2) / 2, y1 - 1, text=label, anchor="s", fill=TEXT, font=(FONT, 8, "bold"))


class ThinScrollbar(tk.Canvas):
    """Barra de rolagem fina com polegar arredondado (substitui a barra padrão)."""

    def __init__(self, parent, command, bg):
        super().__init__(parent, width=10, bg=bg, highlightthickness=0)
        self.command, self.first, self.last, self._grab = command, 0.0, 1.0, None
        self.color = BORDER
        self.bind("<Configure>", lambda e: self.draw())
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<Enter>", lambda e: self._paint(MUTED))
        self.bind("<Leave>", lambda e: self._paint(BORDER))

    def _paint(self, color):
        self.color = color
        self.draw()

    def set(self, first, last):
        self.first, self.last = float(first), float(last)
        self.draw()

    def _press(self, e):
        h = max(1, self.winfo_height())
        pos = e.y / h
        if not self.first <= pos <= self.last:
            self.command("moveto", pos - (self.last - self.first) / 2)
        self._grab = (e.y, self.first)

    def _drag(self, e):
        if self._grab:
            h = max(1, self.winfo_height())
            self.command("moveto", self._grab[1] + (e.y - self._grab[0]) / h)

    def draw(self):
        self.delete("all")
        if self.last - self.first >= 0.999:
            return
        h = self.winfo_height()
        y1, y2 = self.first * h, max(self.first * h + 24, self.last * h)
        round_rect(self, 2, y1 + 2, 8, y2 - 2, 3, fill=self.color, outline=self.color)


SIZES_FILE = os.path.join(CONFIG_DIR, "sizes.json")


def _load_sizes():
    try:
        with open(SIZES_FILE, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


UI_SIZES = _load_sizes()   # altura de cada painel que o usuário ajustou arrastando a alça embaixo dele


class ResizeGrip(tk.Canvas):
    """Alça fina embaixo de um painel: arrastar muda a altura dele; duplo clique volta ao tamanho padrão.

    A altura (em pixels, entre lo e hi) fica em sizes.json com o nome key e já é aplicada ao criar a alça.
    on_resize(h), se houver, é chamado ao soltar, para o painel refazer o que depende da altura.
    """

    def __init__(self, parent, target, key, default, lo, hi, bg, on_resize=None):
        super().__init__(parent, height=10, bg=bg, highlightthickness=0, cursor="sb_v_double_arrow")
        self.target, self.key, self.default, self.lo, self.hi = target, key, default, lo, hi
        self.on_resize, self.color, self._grab = on_resize, BORDER, None
        self.h = self._clamp(UI_SIZES.get(key, default))
        target.configure(height=self.h)
        Tooltip(self, "Arraste para mudar a altura (duplo clique volta ao tamanho padrão)")
        self.bind("<Configure>", lambda e: self.draw())
        self.bind("<Enter>", lambda e: self._paint(MUTED))
        self.bind("<Leave>", lambda e: self._paint(BORDER))
        self.bind("<ButtonPress-1>", lambda e: setattr(self, "_grab", (e.y_root, self.h)))
        self.bind("<B1-Motion>", self._drag)
        self.bind("<ButtonRelease-1>", lambda e: self._done())
        self.bind("<Double-Button-1>", lambda e: self._set(self.default))

    def _clamp(self, h):
        try:
            return int(max(self.lo, min(self.hi, float(h))))
        except (TypeError, ValueError):
            return self.default

    def _paint(self, color):
        self.color = color
        self.draw()

    def draw(self):
        self.delete("all")
        w = self.winfo_width()
        self.create_line(w / 2 - 20, 5, w / 2 + 20, 5, fill=self.color, width=3, capstyle="round")

    def _set(self, h):
        self.h = self._clamp(h)
        self.target.configure(height=self.h)

    def _drag(self, e):
        if self._grab:
            self._set(self._grab[1] + e.y_root - self._grab[0])

    def _done(self):
        self._grab = None
        UI_SIZES[self.key] = self.h
        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            with open(SIZES_FILE, "w", encoding="utf-8") as fh:
                json.dump(UI_SIZES, fh, indent=2)
        except OSError:
            pass
        if self.on_resize:
            self.on_resize(self.h)


def ms_field(parent, var, bg, unit="ms"):
    box = RoundFrame(parent, FIELD, radius=9, padx=8, pady=3, outline=BORDER, fill_x=False)
    entry = tk.Entry(box.inner, textvariable=var, width=6, bg=FIELD, fg=TEXT, insertbackground=TEXT,
                     relief="flat", font=(MONO, 11), highlightthickness=0)
    entry.pack(side="left", pady=3)
    tk.Label(box.inner, text=unit, bg=FIELD, fg=MUTED, font=(MONO, 10)).pack(side="left", padx=(2, 0))
    entry.bind("<FocusIn>", lambda e: box.set_outline(ACCENT))
    entry.bind("<FocusOut>", lambda e: box.set_outline(BORDER))
    return box


def section_title(parent, text, bg):
    return tk.Label(parent, text=text, bg=bg, fg=TEXT, font=(FONT, 11, "bold"))


# ---------- app ----------
class App:
    def __init__(self, root, parent=None, host=None):
        self.root = root
        self.parent = parent or root   # dentro do Jrector a interface vai numa aba, não na janela inteira
        self.host = host
        self.cfg = load_config()
        self.info = None
        self.levels = None
        self.path = None
        self.files = []        # [{path, info, levels, min_db, max_db, error}]
        self.current = -1
        self._worker = False
        self.silences, self.margins = [], []
        self.cancel = False
        self._redraw_job = None
        self.view_start = 0.0
        self._drag = None
        self._detect_key = None
        self._overview_cache = None
        self.view_anim = Animator(root)
        self.player = player.Player()
        self.play_mode = tk.StringVar(value="xfade")
        self._play = None          # (mapa de tempo, duração) da prévia tocando
        self._playhead = None      # posição atual (tempo do arquivo original)
        self._play_job = None

        if host is None:
            root.title("Jrector · Autocut")
            try:
                root.iconbitmap(default=os.path.join(ASSETS, "icon.ico"))
            except tk.TclError:
                pass
            root.configure(bg=BG)
            root.geometry("620x960+40+10")
            root.minsize(540, 720)
        self._styles()

        defaults = engine.Params()
        saved = self.cfg.get("params", {})

        def initial(key):
            return saved.get(key, getattr(defaults, key))

        self.min_db = tk.DoubleVar(value=initial("min_db"))
        self.max_db = tk.DoubleVar(value=initial("max_db"))
        self.ms = {k: tk.StringVar(value=str(int(round(initial(k) * 1000)))) for k in TIME_FIELDS}
        self.auto_threshold = tk.BooleanVar(value=self.cfg.get("auto_threshold", True))
        self.mode = tk.StringVar(value=self.cfg.get("mode", "remove"))
        self.fmt = tk.StringVar(value=self.cfg.get("format", "xml"))
        self.fps_audio = tk.StringVar(value=self.cfg.get("fps_audio", "30"))
        self.xfade = tk.StringVar(value=self.cfg.get("xfade", "none"))
        self.xfade_ms = tk.StringVar(value=self.cfg.get("xfade_ms", "100"))
        self.export_scope = tk.StringVar(value="current")
        self.rep_on = tk.BooleanVar(value=self.cfg.get("rep_on", True))
        self.rep_quality = tk.StringVar(value=self.cfg.get("rep_quality", "accurate"))
        self.rep_sim = tk.StringVar(value=str(self.cfg.get("rep_sim", 70)))
        self.rep_stutter = tk.BooleanVar(value=self.cfg.get("rep_stutter", False))
        self.cuts = []                 # silêncios + repetições + falhas ativas
        self.fail_on = tk.BooleanVar(value=self.cfg.get("fail_on", True))
        self.fail_hes = tk.BooleanVar(value=self.cfg.get("fail_hes", True))
        self.fail_lowconf = tk.BooleanVar(value=self.cfg.get("fail_lowconf", True))
        self.fail_nospeech = tk.BooleanVar(value=self.cfg.get("fail_nospeech", True))
        self.script_text, self.script_name = "", ""
        self._transcribing = False
        self.ffmpeg_dir = tk.StringVar(value=self.cfg.get("ffmpeg_dir", ""))
        self.link_backup = tk.BooleanVar(value=self.cfg.get("link_backup", True))
        self.zoom = tk.DoubleVar(value=1.0)
        self.status = TStringVar(value="Abra um vídeo ou áudio para começar.")

        self._build()
        self._dropping = False
        self._drop_job = None
        self._setup_drop()
        self._start_link()
        self.xfade_ms.trace_add("write", lambda *_: self._xfade_duration_changed())
        self.xfade.trace_add("write", lambda *_: self.schedule_update())
        for v in (self.min_db, self.max_db, self.mode, *self.ms.values()):
            v.trace_add("write", lambda *_: self.schedule_update())
        self.zoom.trace_add("write", lambda *_: self.schedule_update())
        if host is None:
            root.protocol("WM_DELETE_WINDOW", self.on_close)

    def _styles(self):
        s = ttk.Style(self.root)
        s.theme_use("clam")
        s.configure("Dark.TRadiobutton", background=PANEL, foreground=TEXT, font=(FONT, 10),
                    indicatorbackground=FIELD, indicatorforeground=ACCENT, upperbordercolor=BORDER,
                    lowerbordercolor=BORDER, focuscolor=PANEL, padding=(0, 3))
        s.configure("Footer.TRadiobutton", background=BG, foreground=TEXT, font=(FONT, 9),
                    indicatorbackground=FIELD, indicatorforeground=ACCENT, upperbordercolor=MUTED,
                    lowerbordercolor=MUTED, focuscolor=BG, padding=(0, 1))
        for name, bg in (("Dark.TRadiobutton", PANEL), ("Footer.TRadiobutton", BG)):
            s.map(name, background=[("active", bg)],
                  indicatorbackground=[("selected", "white"), ("active", CARD)],
                  foreground=[("disabled", G("#5a5a5a"))])
        s.configure("Dark.TRadiobutton", upperbordercolor=MUTED, lowerbordercolor=MUTED)
        s.configure("Accent.Horizontal.TProgressbar", background=ACCENT, troughcolor=BG,
                    bordercolor=BG, lightcolor=ACCENT, darkcolor=ACCENT, thickness=3)
        s.configure("Dark.TCombobox", fieldbackground=FIELD, background=CARD, foreground=TEXT,
                    arrowcolor=TEXT, bordercolor=BORDER, lightcolor=FIELD, darkcolor=FIELD)
        s.map("Dark.TCombobox", fieldbackground=[("readonly", FIELD)], foreground=[("readonly", TEXT)])
        s.configure("Dark.Vertical.TScrollbar", background=CARD, troughcolor=PANEL, bordercolor=PANEL,
                    arrowcolor=MUTED, lightcolor=CARD, darkcolor=CARD)
        s.map("Dark.Vertical.TScrollbar", background=[("active", BORDER)])
        self.root.option_add("*TCombobox*Listbox.background", FIELD)
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)

    # ---------- montagem da interface (layout vertical) ----------
    def _build(self):
        root = self.parent

        header = tk.Frame(root, bg=BG)
        header.pack(fill="x", padx=16, pady=(12, 0))
        if self.host is None:
            try:
                self.logo = tk.PhotoImage(file=os.path.join(ASSETS, "logo_40.png"))
                tk.Label(header, image=self.logo, bg=BG).pack(side="left", padx=(0, 8))
            except tk.TclError:
                pass
            tk.Label(header, text="Jrector", bg=BG, fg=TEXT, font=(FONT, 16, "bold")).pack(side="left")
            tk.Label(header, text=" Autocut", bg=BG, fg=ACCENT, font=(FONT, 16, "bold")).pack(side="left")
        else:
            tk.Label(header, text="Corte automático", bg=BG, fg=TEXT, font=(FONT, 13, "bold")).pack(side="left")
        self.btn_open = make_button(header, "Abrir arquivos…", self.open_file)
        self.btn_open.pack(side="right")
        self.btn_add = make_button(header, "+ Adicionar", self.add_files)
        self.btn_add.pack(side="right", padx=6)
        sub = tk.Frame(root, bg=BG)
        sub.pack(fill="x", padx=16, pady=(6, 6))
        self.btn_prev = make_button(sub, "◀", lambda: self.select_file(self.current - 1), small=True)
        self.btn_prev.pack(side="left")
        self.file_label = tk.Label(sub, text="Nenhum arquivo", bg=BG, fg=MUTED, font=(FONT, 10), anchor="w")
        self.file_label.pack(side="left", fill="x", expand=True, padx=6)
        self.btn_analyze = make_button(sub, "Analisar de novo", self.analyze, small=True)
        self.btn_analyze.set_enabled(False)
        self.btn_analyze.pack(side="right")
        self.btn_remove = make_button(sub, "✕", self.remove_file, small=True)
        self.btn_remove.pack(side="right", padx=6)
        Tooltip(self.btn_remove, "Tirar este arquivo da lista")
        self.btn_next = make_button(sub, "▶", lambda: self.select_file(self.current + 1), small=True)
        self.btn_next.pack(side="right")
        for b in (self.btn_prev, self.btn_next, self.btn_remove):
            b.set_enabled(False)
        self._build_link_bar(root)

        self.progress = ttk.Progressbar(root, style="Accent.Horizontal.TProgressbar", maximum=1.0)
        self.progress.pack(fill="x", padx=16)

        # Status e rodapé são empacotados antes do resto: nunca somem quando a janela é baixa.
        status = tk.Frame(root, bg=BG)
        status.pack(side="bottom", fill="x", padx=16, pady=(0, 8))
        tk.Label(status, textvariable=self.status, bg=BG, fg=MUTED, font=(FONT, 9)).pack(side="left")
        link = tk.Label(status, text="pasta do ffmpeg…", bg=BG, fg=ACCENT, font=(FONT, 9, "underline"), cursor="hand2")
        link.pack(side="right")
        link.bind("<Button-1>", lambda e: self.pick_ffmpeg())
        Tooltip(link, "Só é necessário se o ffmpeg não for encontrado automaticamente.")
        footer = tk.Frame(root, bg=BG)
        footer.pack(side="bottom", fill="x", padx=16, pady=(8, 8))
        self._build_footer(footer)

        # forma de onda principal
        self.canvas = tk.Canvas(root, height=140, bg=PANEL, highlightthickness=0, cursor="sb_h_double_arrow")
        self.canvas.pack(fill="x", padx=16, pady=(10, 0))
        ResizeGrip(root, self.canvas, "autocut_wave", 140, 60, 420, BG).pack(fill="x", padx=16)
        self.canvas.bind("<Configure>", lambda e: self.schedule_update())
        self.canvas.bind("<Button-1>", self.on_drag_start)
        self.canvas.bind("<B1-Motion>", self.on_drag)
        self.canvas.bind("<Double-Button-1>", self.on_wave_double)

        legend = tk.Frame(root, bg=BG)
        legend.pack(fill="x", padx=16, pady=(0, 6))
        for color, label in ((MARGIN_FG, "Margens"), (CUT_FG, "Silêncios"), (MIN_LINE, "Vol. mín."),
                             (MAX_LINE, "Vol. máx."), (REPEAT_FG, "Repetidas"), (FAIL_FG, "Falhas")):
            sw = tk.Canvas(legend, width=14, height=14, bg=BG, highlightthickness=0)
            if label.startswith("Vol"):
                sw.create_line(0, 7, 14, 7, fill=color, width=2)
            else:
                sw.create_rectangle(1, 1, 13, 13, fill=color, outline=color)
            sw.pack(side="left", padx=(10, 4))
            tk.Label(legend, text=label, bg=BG, fg=TEXT, font=(FONT, 9)).pack(side="left")

        self.overview = tk.Canvas(root, height=44, bg=OVERVIEW_BG, highlightthickness=0, cursor="hand2")
        self.overview.pack(fill="x", padx=16)
        ResizeGrip(root, self.overview, "autocut_overview", 44, 24, 160, BG).pack(fill="x", padx=16)
        self.overview.bind("<Button-1>", lambda e: self.on_overview(e, animate=True))
        self.overview.bind("<B1-Motion>", self.on_overview)
        self.overview.bind("<Configure>", lambda e: self.schedule_update())
        times = tk.Frame(root, bg=BG)
        times.pack(fill="x", padx=16)
        tk.Label(times, text="00:00", bg=BG, fg=MUTED, font=(FONT, 9)).pack(side="left")
        self.total_label = tk.Label(times, text="", bg=BG, fg=MUTED, font=(FONT, 9))
        self.total_label.pack(side="right")
        self.result = tk.Canvas(root, height=70, bg=PANEL, highlightthickness=0)
        self._demo_until = 0.0
        self._demo_job = None
        self.result.pack(fill="x", padx=16, pady=(6, 0))
        ResizeGrip(root, self.result, "autocut_result", 70, 40, 240, BG).pack(fill="x", padx=16)
        self.result.bind("<Configure>", lambda e: self.schedule_update())
        self._build_player(root)
        zoom = tk.Frame(times, bg=BG)
        zoom.pack(side="left", fill="x", expand=True, padx=24)
        tk.Label(zoom, text="🔍−", bg=BG, fg=MUTED, font=(FONT, 9)).pack(side="left")
        Slider(zoom, self.zoom, 1, 200, 1, BG, color=MUTED, height=18).pack(side="left", fill="x", expand=True)
        tk.Label(zoom, text="+", bg=BG, fg=MUTED, font=(FONT, 11)).pack(side="left")

        # ajustes em uma área com rolagem
        box = RoundFrame(root, PANEL, radius=16, padx=6, pady=10, stretch=True)
        box.pack(fill="both", expand=True, padx=16, pady=(10, 0))
        outer = box.inner
        self.settings = tk.Canvas(outer, bg=PANEL, highlightthickness=0)
        bar = ThinScrollbar(outer, self.settings.yview, PANEL)
        self.settings.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.settings.pack(side="left", fill="both", expand=True)
        inner = tk.Frame(self.settings, bg=PANEL)
        win = self.settings.create_window(0, 0, window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: self.settings.configure(scrollregion=self.settings.bbox("all")))
        self.settings.bind("<Configure>", lambda e: self.settings.itemconfigure(win, width=e.width))
        root.bind_all("<MouseWheel>", self.on_wheel_any, add="+")

        # abas: cada grupo de ajustes num painel próprio
        tabbar = tk.Frame(outer, bg=PANEL)
        tabbar.pack(side="top", fill="x", padx=10, pady=(0, 4), before=bar)
        seg = RoundFrame(tabbar, CARD, radius=14, padx=3, pady=3)
        seg.pack(fill="x")
        self.tabs, self.tab_buttons = {}, {}
        for col, (key, label) in enumerate(TABS):
            seg.inner.columnconfigure(col, weight=1, uniform="tab")
            b = make_button(seg.inner, label, lambda k=key: self.show_tab(k), small=True)
            b.grid(row=0, column=col, sticky="ew", padx=1)
            self.tab_buttons[key] = b
            self.tabs[key] = tk.Frame(inner, bg=PANEL)
        cuts, reps, fmt = self.tabs["cuts"], self.tabs["repeats"], self.tabs["format"]
        self._build_levels(cuts)
        self._divider(cuts)
        self._build_output(cuts, fmt)
        self._build_repeats(reps)
        self._build_failures(self.tabs["failures"])
        self._format_changed()
        self.show_tab(self.cfg.get("tab", "cuts") if self.cfg.get("tab") in self.tabs else "cuts")

    def show_tab(self, key):
        self.current_tab = key
        for k, frame in self.tabs.items():
            frame.pack_forget()
            active = k == key
            self.tab_buttons[k].set_colors(TAB_ON if active else CARD, ON_FG if active else MUTED,
                                           hover=TAB_ON_HOVER if active else BORDER)
        self.tabs[key].pack(fill="both", expand=True, padx=16, pady=12)
        self.settings.yview_moveto(0)

    @staticmethod
    def _divider(parent):
        tk.Frame(parent, bg=BORDER, height=1).pack(fill="x", pady=12)

    @staticmethod
    def _columns(parent, pady=(2, 0)):
        """Duas colunas iguais lado a lado (os controles ficam mais curtos e a aba, mais baixa)."""
        grid = tk.Frame(parent, bg=PANEL)
        grid.pack(fill="x", pady=pady)
        cols = []
        for c in range(2):
            grid.columnconfigure(c, weight=1, uniform="col")
            col = tk.Frame(grid, bg=PANEL)
            col.grid(row=0, column=c, sticky="new", padx=(0, 10) if c == 0 else (10, 0))
            cols.append(col)
        return cols

    def _threshold_row(self, parent, label, var, color, tip):
        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x", pady=(2, 0))
        tk.Label(row, text=label, bg=PANEL, fg=TEXT, font=(FONT, 10)).pack(side="left")
        info_icon(row, tip, PANEL).pack(side="left", padx=4)
        value = tk.Label(row, bg=PANEL, fg=color, font=(FONT, 10, "bold"), width=7, anchor="e")
        value.pack(side="right")

        def show(*_):
            try:
                value.config(text=f"{float(var.get()):.0f} dB")
            except (tk.TclError, ValueError):
                pass

        var.trace_add("write", show)
        show()
        Slider(parent, var, -80, 0, 1, PANEL, color=color).pack(fill="x")

    @staticmethod
    def _ms_slider_row(parent, var, hi):
        """Slider para ajuste rápido + campo numérico ao lado para precisão."""
        row = tk.Frame(parent, bg=PANEL)
        Slider(row, var, 0, hi, 10, PANEL).pack(side="left", fill="x", expand=True)
        ms_field(row, var, PANEL).pack(side="left", padx=(6, 0))
        return row

    def _build_levels(self, f):
        section_title(f, "Limiar de volume", PANEL).pack(anchor="w")
        left, right = self._columns(f)
        self._threshold_row(left, "Volume mínimo", self.min_db, MIN_LINE,
                            "Quando o volume fica abaixo deste valor, começa um silêncio.")
        self._threshold_row(right, "Volume máximo", self.max_db, MAX_LINE,
                            "O silêncio só termina quando o volume passa deste valor. "
                            "A faixa entre os dois evita cortes picotados quando o volume oscila.")
        auto = tk.Frame(f, bg=PANEL)
        auto.pack(fill="x", pady=(6, 0))
        Toggle(auto, self.auto_threshold, PANEL, command=self._auto_changed).pack(side="left")
        tk.Label(auto, text="Calcular automaticamente", bg=PANEL, fg=TEXT, font=(FONT, 10)).pack(side="left", padx=8)
        link = tk.Label(auto, text="Calcular agora", bg=PANEL, fg=TEXT, font=(FONT, 10, "underline"), cursor="hand2")
        link.pack(side="right")
        link.bind("<Button-1>", lambda e: self.suggest())

        section_title(f, "Presets", PANEL).pack(anchor="w", pady=(14, 4))
        presets = tk.Frame(f, bg=PANEL)
        presets.pack(fill="x")
        self.preset_buttons = {}
        for name in PRESETS:
            b = make_button(presets, name, lambda n=name: self.apply_preset(n), small=True)
            b.pack(side="left", padx=(0, 6))
            self.preset_buttons[name] = b

        fields = [
            # campo, rótulo, máximo do slider (ms), dica
            ("min_silence", "Remover silêncios maiores que", 3000, "Pausas mais curtas que isso são mantidas."),
            ("min_gap", "Intervalo mínimo entre cortes", 2000,
             "Sons mais curtos que isso entre dois silêncios (estalos, respiração) são cortados junto."),
            ("pad_before", "Margem antes da fala", 1000, "Quanto do silêncio é mantido logo antes da fala recomeçar."),
            ("pad_after", "Margem depois da fala", 1000, "Quanto do silêncio é mantido logo após a fala terminar."),
        ]
        for i, (key, label, hi, tip) in enumerate(fields):
            if i % 2 == 0:
                cols = self._columns(f, pady=(10, 0))
            col = cols[i % 2]
            top = tk.Frame(col, bg=PANEL)
            top.pack(anchor="w")
            tk.Label(top, text=label, bg=PANEL, fg=MUTED, font=(FONT, 9, "bold")).pack(side="left")
            info_icon(top, tip, PANEL).pack(side="left", padx=4)
            self._ms_slider_row(col, self.ms[key], hi).pack(fill="x", pady=(2, 0))
        for v in self.ms.values():
            v.trace_add("write", lambda *_: self._highlight_preset())
        self._highlight_preset()

    def _build_repeats(self, f):
        title = tk.Frame(f, bg=PANEL)
        title.pack(anchor="w")
        section_title(title, "Falas repetidas", PANEL).pack(side="left")
        info_icon(title, "Transcreve o áudio no seu computador (Whisper) e corta as tomadas refeitas: "
                         "quando uma frase é repetida ou começada e refeita, fica só a última versão.",
                  PANEL).pack(side="left", padx=4)
        row = tk.Frame(f, bg=PANEL)
        row.pack(fill="x", pady=(6, 0))
        Toggle(row, self.rep_on, PANEL, command=self.schedule_update).pack(side="left")
        tk.Label(row, text="Remover falas repetidas", bg=PANEL, fg=TEXT, font=(FONT, 10)).pack(side="left", padx=8)
        seg = RoundFrame(row, CARD, radius=12, padx=3, pady=3, fill_x=False)
        seg.pack(side="right")
        self.quality_buttons = {}
        for value, label, tip in (("fast", "Rápido", "Modelo menor (~140 MB): mais rápido, erra mais."),
                                  ("accurate", "Preciso", "Modelo maior (~460 MB): mais lento, entende melhor.")):
            b = make_button(seg.inner, label, lambda v=value: self._set_quality(v), small=True)
            b.pack(side="left", padx=1)
            Tooltip(b, tip)
            self.quality_buttons[value] = b
        self._set_quality(self.rep_quality.get())

        sim = tk.Frame(f, bg=PANEL)   # rótulo, slider e campo na mesma linha
        sim.pack(fill="x", pady=(10, 0))
        tk.Label(sim, text="Semelhança mínima", bg=PANEL, fg=MUTED, font=(FONT, 9, "bold")).pack(side="left")
        info_icon(sim, "Quanto duas frases precisam se parecer para contar como repetição. "
                       "Mais alto = só repetições quase idênticas.", PANEL).pack(side="left", padx=4)
        ms_field(sim, self.rep_sim, PANEL, unit="%").pack(side="right", padx=(6, 0))
        Slider(sim, self.rep_sim, 50, 100, 1, PANEL, color=REPEAT_FG).pack(side="right", fill="x", expand=True,
                                                                             padx=(12, 0))
        self.rep_sim.trace_add("write", lambda *_: self._redetect_repeats())

        st = tk.Frame(f, bg=PANEL)
        st.pack(fill="x", pady=(8, 0))
        Toggle(st, self.rep_stutter, PANEL, command=self._redetect_repeats).pack(side="left")
        tk.Label(st, text="Também palavras repetidas em sequência (“eu eu”)", bg=PANEL, fg=TEXT,
                 font=(FONT, 10)).pack(side="left", padx=8)

        act = tk.Frame(f, bg=PANEL)
        act.pack(fill="x", pady=(10, 0))
        self.btn_transcribe = make_button(act, "Transcrever e procurar", self.transcribe_all)
        self.btn_transcribe.pack(side="left")
        self.rep_status = tk.Label(act, text="", bg=PANEL, fg=MUTED, font=(FONT, 9), anchor="w", justify="left",
                                   wraplength=300)
        self.rep_status.pack(side="left", padx=10, fill="x", expand=True)
        self.rep_list = tk.Frame(f, bg=PANEL)
        self.rep_list.pack(fill="x", pady=(8, 0))
        if not repeats.available():
            self.btn_transcribe.set_enabled(False)
            self.rep_status.config(text="Transcrição indisponível nesta versão.")

    def _build_failures(self, f):
        title = tk.Frame(f, bg=PANEL)
        title.pack(anchor="w")
        section_title(title, "Removedor de falhas", PANEL).pack(side="left")
        info_icon(title, "Compara o que foi falado com o roteiro (a copy): corta o que está fora do roteiro e as "
                         "tomadas incompletas ou erradas, deixando a mais fiel ao texto. Sem roteiro, marca "
                         "hesitações e palavras mal entendidas.", PANEL).pack(side="left", padx=4)
        row = tk.Frame(f, bg=PANEL)
        row.pack(fill="x", pady=(6, 0))
        Toggle(row, self.fail_on, PANEL, command=self.schedule_update).pack(side="left")
        tk.Label(row, text="Remover falhas", bg=PANEL, fg=TEXT, font=(FONT, 10)).pack(side="left", padx=8)

        # roteiro
        tk.Label(f, text="Roteiro (copy)", bg=PANEL, fg=MUTED, font=(FONT, 10, "bold")).pack(anchor="w", pady=(12, 2))
        box = RoundFrame(f, FIELD, radius=12, padx=10, pady=8, outline=BORDER)
        box.pack(fill="x")
        self.script_box = box
        self.script_label = tk.Label(box.inner, text="", bg=FIELD, fg=MUTED, font=(FONT, 9), anchor="w",
                                     justify="left", wraplength=420)
        self.script_label.pack(fill="x")
        btns = tk.Frame(box.inner, bg=FIELD)
        btns.pack(anchor="w", pady=(6, 0))
        make_button(btns, "Carregar arquivo…", self.load_script_file, small=True).pack(side="left")
        make_button(btns, "Colar texto", self.paste_script, small=True).pack(side="left", padx=6)
        self.btn_clear_script = make_button(btns, "Tirar roteiro", self.clear_script, small=True)
        self.btn_clear_script.pack(side="left")
        self._update_script_label()

        for var, label in ((self.fail_nospeech, "Trechos sem fala (barulhos, ruídos, mexer no equipamento)"),
                           (self.fail_hes, "Hesitações (“hã”, “ahn”, “hum”…)"),
                           (self.fail_lowconf, "Marcar palavras com pouca confiança para revisar")):
            r = tk.Frame(f, bg=PANEL)
            r.pack(fill="x", pady=(8, 0))
            Toggle(r, var, PANEL, command=self._redetect_failures).pack(side="left")
            tk.Label(r, text=label, bg=PANEL, fg=TEXT, font=(FONT, 10)).pack(side="left", padx=8)

        act = tk.Frame(f, bg=PANEL)
        act.pack(fill="x", pady=(10, 0))
        self.btn_fail_run = make_button(act, "Transcrever e analisar", self.transcribe_all)
        self.btn_fail_run.pack(side="left")
        self.fail_status = tk.Label(act, text="", bg=PANEL, fg=MUTED, font=(FONT, 9), anchor="w", justify="left",
                                    wraplength=300)
        self.fail_status.pack(side="left", padx=10, fill="x", expand=True)
        self.fail_list = tk.Frame(f, bg=PANEL)
        self.fail_list.pack(fill="x", pady=(8, 0))
        if not repeats.available():
            self.btn_fail_run.set_enabled(False)

    # ---------- roteiro ----------
    def _update_script_label(self):
        if self.script_text:
            n = len(failures.split_sentences(self.script_text))
            preview = " ".join(self.script_text.split())[:140]
            self.script_label.config(text=f"{self.script_name} · {n} frases\n“{preview}…”", fg=TEXT)
            self.btn_clear_script.set_enabled(True)
        else:
            self.script_label.config(text="Arraste o arquivo da copy (.txt, .docx, .md, .srt) para a janela, "
                                          "carregue ou cole o texto.", fg=MUTED)
            self.btn_clear_script.set_enabled(False)

    def set_script(self, text, name):
        self.script_text, self.script_name = text.strip(), name
        self._update_script_label()
        self._redetect_failures()
        if self.files and any(e.get("words") is None for e in self.files if e["info"]):
            self.fail_status.config(text="Roteiro carregado. Clique em “Transcrever e analisar”.")

    def load_script_file(self, path=None):
        path = path or filedialog.askopenfilename(
            title="Escolha o roteiro (copy)", initialdir=self.cfg.get("last_dir") or None,
            filetypes=[("Roteiro", "*.txt *.docx *.md *.srt *.rtf"), ("Todos", "*.*")])
        if not path:
            return
        try:
            text = failures.read_script(path)
        except (OSError, ValueError, KeyError) as e:
            messagebox.showerror("Jrector", f"Não foi possível ler o roteiro: {e}")
            return
        if not text.strip():
            messagebox.showinfo("Jrector", "O arquivo do roteiro está vazio.")
            return
        self.set_script(text, os.path.basename(path))
        self.show_tab("failures")

    def paste_script(self):
        win = tk.Toplevel(self.root)
        win.title("Colar roteiro")
        win.configure(bg=BG)
        win.geometry("520x420")
        win.transient(self.root)
        tk.Label(win, text="Cole aqui o texto da copy:", bg=BG, fg=TEXT, font=(FONT, 10, "bold")).pack(
            anchor="w", padx=12, pady=(12, 4))
        text = tk.Text(win, bg=FIELD, fg=TEXT, insertbackground=TEXT, relief="flat", font=(FONT, 10), wrap="word",
                       padx=8, pady=8)
        text.pack(fill="both", expand=True, padx=12)
        if self.script_text:
            text.insert("1.0", self.script_text)
        bar = tk.Frame(win, bg=BG)
        bar.pack(fill="x", padx=12, pady=10)

        def use():
            content = text.get("1.0", "end").strip()
            win.destroy()
            if content:
                self.set_script(content, "texto colado")

        make_button(bar, "Usar este texto", use, primary=True, small=True).pack(side="right")
        make_button(bar, "Cancelar", win.destroy, small=True).pack(side="right", padx=6)
        text.focus_set()

    def clear_script(self):
        self.set_script("", "")

    # ---------- falhas ----------
    def _redetect_failures(self):
        for entry in self.files:
            if entry.get("words"):
                entry["failures"], entry["missing"] = failures.analyze(
                    entry["words"], self.script_text, hesitations=self.fail_hes.get(),
                    low_confidence=self.fail_lowconf.get(), no_speech=self.fail_nospeech.get(),
                    duration=entry["info"].duration if entry["info"] else None)
        self._refresh_failure_list()
        self.schedule_update()

    def _active_failures(self, entry=None):
        if entry is None:
            entry = self.files[self.current] if 0 <= self.current < len(self.files) else None
        if not entry or not self.fail_on.get():
            return []
        return entry.get("failures") or []

    def _failure_badge(self, n):
        self.tab_buttons["failures"].set_text(f"Falhas ({n})" if n else "Falhas")

    def _refresh_failure_list(self):
        for child in self.fail_list.winfo_children():
            child.destroy()
        entry = self.files[self.current] if 0 <= self.current < len(self.files) else None
        if not entry or entry.get("words") is None:
            self._failure_badge(0)
            if not self._transcribing and repeats.available():
                self.fail_status.config(text="Ainda não transcrito." if entry else "")
            return
        found, missing = entry["failures"], entry["missing"]
        self._failure_badge(sum(1 for x in found if x.active))
        if not found and not missing:
            extra = "" if self.script_text else " Carregue o roteiro para comparar com a copy."
            self.fail_status.config(text="Nenhuma falha encontrada." + extra)
            return
        self.fail_status.config(text=f"{len(found)} falha(s). Desmarque o que quiser manter; "
                                     "clique no texto para ver na forma de onda.")
        for item in found[:80]:
            card = RoundFrame(self.fail_list, CARD, radius=10, padx=8, pady=6)
            card.pack(fill="x", pady=2)
            var = tk.BooleanVar(value=item.active)

            def toggled(item=item, var=var):
                item.active = var.get()
                self._failure_badge(sum(1 for x in found if x.active))
                self.schedule_update()

            Toggle(card.inner, var, CARD, command=toggled).pack(side="left", anchor="n")
            txt = tk.Frame(card.inner, bg=CARD)
            txt.pack(side="left", fill="x", expand=True, padx=8)
            head = tk.Frame(txt, bg=CARD)
            head.pack(fill="x")
            tk.Label(head, text=fmt_time(item.start, decimals=False), bg=CARD, fg=MUTED,
                     font=(FONT, 9, "bold")).pack(side="left")
            badge = RoundFrame(head, _mix(FAIL_FG, CARD, 0.75), radius=8, padx=6, pady=0, fill_x=False)
            badge.pack(side="left", padx=6)
            tk.Label(badge.inner, text=failures.REASONS[item.reason], bg=_mix(FAIL_FG, CARD, 0.75), fg="white",
                     font=(FONT, 8, "bold")).pack()
            line = tk.Label(txt, text=f"“{item.text}”", bg=CARD, fg=TEXT, font=(FONT, 9, "bold"), anchor="w",
                            justify="left", wraplength=380, cursor="hand2")
            line.pack(fill="x")
            line.bind("<Button-1>", lambda e, item=item: self._focus_range(item.start, item.end))
            if item.ref:
                tk.Label(txt, text=f"fica: “{item.ref}”", bg=CARD, fg=MUTED, font=(FONT, 9), anchor="w",
                         justify="left", wraplength=380).pack(fill="x")
        if missing:
            tk.Label(self.fail_list, text="Frases da copy que não aparecem no vídeo:", bg=PANEL, fg=MAX_LINE,
                     font=(FONT, 9, "bold"), anchor="w").pack(fill="x", pady=(10, 2))
            for text in missing[:40]:
                tk.Label(self.fail_list, text=f"•  {text}", bg=PANEL, fg=MUTED, font=(FONT, 9), anchor="w",
                         justify="left", wraplength=440).pack(fill="x")
        self._setup_drop()

    def _set_quality(self, value):
        self.rep_quality.set(value)
        for v, b in self.quality_buttons.items():
            active = v == value
            b.set_colors(REPEAT_FG if active else CARD, "white" if active else MUTED,
                         hover=_mix(REPEAT_FG, G("#ffffff"), 0.15) if active else BORDER)

    def _rep_similarity(self):
        try:
            return min(1.0, max(0.5, float(self.rep_sim.get().replace(",", ".")) / 100))
        except ValueError:
            return 0.7

    def _redetect_repeats(self):
        for entry in self.files:
            if entry.get("words"):
                entry["repeats"] = repeats.detect(entry["words"], self._rep_similarity(),
                                                  stutter=self.rep_stutter.get())
        self._refresh_repeat_list()
        self.schedule_update()

    def _active_repeats(self, entry=None):
        if entry is None:
            entry = self.files[self.current] if 0 <= self.current < len(self.files) else None
        if not entry or not self.rep_on.get():
            return []
        return entry.get("repeats") or []

    def transcribe_all(self):
        """Transcreve os arquivos da lista que ainda não têm transcrição (o atual primeiro)."""
        if self._transcribing or not self.files:
            return
        try:
            ffmpeg, _ = self.tools()
        except RuntimeError as e:
            messagebox.showerror("Jrector", str(e))
            return
        order = [self.files[self.current]] + [e for i, e in enumerate(self.files) if i != self.current]
        todo = [e for e in order if e["info"] and e.get("words") is None]
        if not todo:
            self._redetect_repeats()
            self._redetect_failures()
            return
        quality = self.rep_quality.get()
        first_time = not repeats.model_ready(quality)
        self._transcribing = True
        self.btn_transcribe.set_enabled(False)
        self.btn_fail_run.set_enabled(False)

        def status(text):
            self.root.after(0, lambda: (self.rep_status.config(text=text), self.fail_status.config(text=text)))

        def work():
            try:
                for n, entry in enumerate(todo, start=1):
                    name = os.path.basename(entry["path"])
                    prefix = f"{n}/{len(todo)} · " if len(todo) > 1 else ""
                    if first_time and n == 1:
                        status("Baixando o modelo de voz (só na primeira vez)…")
                    else:
                        status(f"{prefix}Transcrevendo {name}…")

                    def prog(f, prefix=prefix, name=name):
                        status(f"{prefix}Transcrevendo {name}… {f * 100:.0f}%")
                        self.root.after(0, lambda: self.progress.configure(value=f))

                    entry["words"] = repeats.transcribe(entry["info"], ffmpeg, quality, progress=prog,
                                                        cancelled=lambda: self.cancel)
                self.root.after(0, self._transcribed)
            except Exception as e:  # noqa: BLE001 - erro mostrado ao usuário
                msg = str(e)
                self.root.after(0, lambda: self._transcribe_failed(msg))

        threading.Thread(target=work, daemon=True).start()

    def _transcribed(self):
        self._transcribing = False
        self.btn_transcribe.set_enabled(True)
        self.btn_fail_run.set_enabled(True)
        self.progress["value"] = 0
        self._redetect_repeats()
        self._redetect_failures()

    def _transcribe_failed(self, msg):
        self._transcribing = False
        self.btn_transcribe.set_enabled(True)
        self.btn_fail_run.set_enabled(True)
        self.fail_status.config(text="Falha na transcrição.")
        self.progress["value"] = 0
        self.rep_status.config(text="Falha na transcrição.")
        messagebox.showerror("Jrector", f"Não foi possível transcrever: {msg}")

    def _refresh_repeat_list(self):
        for child in self.rep_list.winfo_children():
            child.destroy()
        entry = self.files[self.current] if 0 <= self.current < len(self.files) else None
        if not entry or entry.get("words") is None:
            self._repeat_badge(0)
            if not self._transcribing and repeats.available():
                self.rep_status.config(text="Ainda não transcrito." if entry else "")
            return
        found = entry["repeats"]
        n_words = len(entry["words"])
        self._repeat_badge(sum(1 for r in found if r.active))
        if not found:
            self.rep_status.config(text=f"{n_words} palavras transcritas · nenhuma repetição encontrada.")
            return
        self.rep_status.config(text=f"{n_words} palavras · {len(found)} repetição(ões). "
                                    "Desmarque o que quiser manter; clique no texto para ver na forma de onda.")
        for r in found[:60]:
            card = RoundFrame(self.rep_list, CARD, radius=10, padx=8, pady=6)
            card.pack(fill="x", pady=2)
            var = tk.BooleanVar(value=r.active)

            def toggled(r=r, var=var):
                r.active = var.get()
                self._repeat_badge(sum(1 for x in found if x.active))
                self.schedule_update()

            Toggle(card.inner, var, CARD, command=toggled).pack(side="left", anchor="n")
            txt = tk.Frame(card.inner, bg=CARD)
            txt.pack(side="left", fill="x", expand=True, padx=8)
            head = tk.Label(txt, text=f"{fmt_time(r.start, decimals=False)}  ·  corta “{r.text}”", bg=CARD,
                            fg=TEXT, font=(FONT, 9, "bold"), anchor="w", justify="left", wraplength=380,
                            cursor="hand2")
            head.pack(fill="x")
            tk.Label(txt, text=f"fica: “{r.kept}”", bg=CARD, fg=MUTED, font=(FONT, 9), anchor="w",
                     justify="left", wraplength=380).pack(fill="x")
            head.bind("<Button-1>", lambda e, r=r: self._focus_range(r.start, r.end))
        self._setup_drop()

    def _repeat_badge(self, n):
        self.tab_buttons["repeats"].set_text(f"Repetições ({n})" if n else "Repetições")

    def _focus_range(self, s, e):
        if not self.info:
            return
        total = self.info.duration
        span = min(total, max(6.0, (e - s) * 3))
        self.zoom.set(max(1.0, total / span))
        self.view_start = max(0.0, s - span * 0.25)
        self.schedule_update()

    def _build_output(self, f, ftab):
        section_title(f, "Gerenciar silêncios", PANEL).pack(anchor="w")
        self.mode_buttons = {}
        for value, label in MODES:
            rb = ttk.Radiobutton(f, text=label, value=value, variable=self.mode, style="Dark.TRadiobutton",
                                 command=self._format_changed)
            rb.pack(anchor="w")
            self.mode_buttons[value] = rb
        row = tk.Frame(f, bg=PANEL)
        row.pack(anchor="w", pady=(8, 0))
        Toggle(row, self.link_backup, PANEL).pack(side="left")
        tk.Label(row, text="Backup ao aplicar no editor", bg=PANEL, fg=TEXT, font=(FONT, 10)).pack(side="left", padx=8)
        info_icon(row, "“Aplicar cortes” corta direto na sequência aberta. Com isto ligado, antes de cortar ele "
                       "guarda uma cópia dela chamada “Autocut backup - nome da sequência” numa pasta Jrector (Premiere e DaVinci).", PANEL).pack(side="left")

        title = tk.Frame(f, bg=PANEL)
        title.pack(anchor="w", pady=(14, 0))
        section_title(title, "Transição entre cortes", PANEL).pack(side="left")
        info_icon(title, "Crossfade centrado em cada corte, usando um pedaço do silêncio removido. "
                         "Disponível no modo “Remover silêncios” com XML.", PANEL).pack(side="left", padx=4)
        self.xfade_buttons = []
        for value, label in XFADES:
            rb = ttk.Radiobutton(f, text=label, value=value, variable=self.xfade, style="Dark.TRadiobutton")
            rb.pack(anchor="w")
            self.xfade_buttons.append(rb)
        tk.Label(f, text="Duração do crossfade", bg=PANEL, fg=MUTED, font=(FONT, 10, "bold")).pack(anchor="w", pady=(8, 0))
        self._ms_slider_row(f, self.xfade_ms, 1000).pack(fill="x", pady=(2, 0))
        for v in (self.xfade, self.xfade_ms):
            v.trace_add("write", lambda *_: self.show_xfade_demo())
        self.xfade_note = tk.Label(f, text="", bg=PANEL, fg=MUTED, font=(FONT, 9))
        self.xfade_note.pack(anchor="w")

        f = ftab
        section_title(f, "Formato", PANEL).pack(anchor="w")
        for value, label in (("xml", "XML — Premiere e DaVinci (recomendado)"), ("edl", "EDL CMX3600")):
            ttk.Radiobutton(f, text=label, value=value, variable=self.fmt, style="Dark.TRadiobutton",
                            command=self._format_changed).pack(anchor="w")
        section_title(f, "Exportar", PANEL).pack(anchor="w", pady=(14, 0))
        self.scope_buttons = []
        for value, label in (("current", "Só o arquivo atual"), ("each", "Um XML para cada arquivo"),
                             ("all", "Todos os arquivos numa timeline só")):
            rb = ttk.Radiobutton(f, text=label, value=value, variable=self.export_scope, style="Dark.TRadiobutton")
            rb.pack(anchor="w")
            self.scope_buttons.append(rb)
        fps = tk.Frame(f, bg=PANEL)
        fps.pack(anchor="w", pady=(6, 0))
        tk.Label(fps, text="FPS para arquivos só de áudio", bg=PANEL, fg=MUTED, font=(FONT, 10)).pack(side="left")
        ttk.Combobox(fps, textvariable=self.fps_audio, width=7, style="Dark.TCombobox",
                     values=["23.976", "24", "25", "29.97", "30", "50", "59.94", "60"]).pack(side="left", padx=8)

    def _build_footer(self, f):
        """Rodapé fixo: resumo dos cortes e o botão de exportar."""
        box = RoundFrame(f, CARD, radius=14, padx=8, pady=4)
        box.pack(fill="x")
        card = box.inner
        self.stat_labels = {}
        for i, key in enumerate(("Cortes", "Original", "Final", "Removido")):
            card.columnconfigure(i, weight=1)
            tk.Label(card, text=key, bg=CARD, fg=MUTED, font=(FONT, 9)).grid(row=0, column=i, pady=(8, 0))
            lbl = tk.Label(card, text="—", bg=CARD, fg=TEXT, font=(FONT, 13, "bold"))
            lbl.grid(row=1, column=i, pady=(0, 8))
            self.stat_labels[key] = lbl
        self.btn_export = make_button(f, "✂  Cortar e exportar timeline", self.export, primary=True)
        self.btn_export.set_enabled(False)
        self.btn_export.pack(fill="x", pady=(8, 0))

    def on_wheel_any(self, event):
        """Roda do mouse: zoom na forma de onda, rolagem no painel de ajustes."""
        target = str(event.widget)
        if target == str(self.canvas):
            self.on_wheel(event)
        elif target.startswith(str(self.settings)):
            self.settings.yview_scroll(-1 if event.delta > 0 else 1, "units")

    # ---------- controles ----------
    def _format_changed(self):
        edl = self.fmt.get() == "edl"
        for value, rb in self.mode_buttons.items():
            rb.state(["disabled"] if edl and value in ("disable", "mute") else ["!disabled"])
        if edl and self.mode.get() in ("disable", "mute"):
            self.mode.set("remove")
        can_fade = not edl and self.mode.get() == "remove"
        for rb in self.xfade_buttons:
            rb.state(["!disabled"] if can_fade else ["disabled"])
        self.xfade_note.config(text="" if can_fade else "Transição só com XML + “Remover silêncios”.")

    def _xfade_duration_changed(self):
        if self.xfade.get() == "none" and self.mode.get() == "remove" and self.fmt.get() == "xml":
            self.xfade.set("audio")
        self.schedule_update()

    def _auto_changed(self):
        if self.auto_threshold.get():
            self.suggest()

    def apply_preset(self, name):
        for key, value in zip(TIME_FIELDS, PRESETS[name]):
            self.ms[key].set(str(value))

    def _highlight_preset(self):
        current = tuple(self.ms[k].get().strip() for k in TIME_FIELDS)
        for name, b in self.preset_buttons.items():
            active = current == tuple(str(v) for v in PRESETS[name])
            b.set_colors(TAB_ON if active else CARD, ON_FG if active else TEXT)

    def tools(self):
        d = self.ffmpeg_dir.get().strip()
        ffmpeg = engine.find_tool("ffmpeg", os.path.join(d, "ffmpeg.exe") if d else "")
        ffprobe = engine.find_tool("ffprobe", os.path.join(d, "ffprobe.exe") if d else "")
        if not ffmpeg or not ffprobe:
            raise RuntimeError("ffmpeg/ffprobe não encontrados. Instale o ffmpeg ou clique em "
                               "“escolher pasta” no rodapé para indicar onde ele está.")
        return ffmpeg, ffprobe

    def pick_ffmpeg(self):
        d = filedialog.askdirectory(title="Pasta que contém ffmpeg.exe e ffprobe.exe")
        if d:
            self.ffmpeg_dir.set(d)
            self.status.set(f"ffmpeg: {d}")

    # ---------- conexão com Premiere / DaVinci ----------
    def _build_link_bar(self, root):
        box = RoundFrame(root, PANEL, radius=12, padx=10, pady=6)
        box.pack(fill="x", padx=16, pady=(0, 6))
        bar = box.inner
        self.link_dot = tk.Canvas(bar, width=12, height=12, bg=PANEL, highlightthickness=0)
        self.link_dot.pack(side="left")
        self.link_label = tk.Label(bar, text="Procurando Premiere / DaVinci…", bg=PANEL, fg=MUTED,
                                   font=(FONT, 9), anchor="w")
        self.link_label.pack(side="left", fill="x", expand=True, padx=6)
        Tooltip(self.link_label, "Com o Premiere (extensão Jrector Link) ou o DaVinci Resolve aberto, o Jrector lê a "
                                 "timeline ativa. “Acompanhar” traz para cá os arquivos que você joga na timeline; "
                                 "“Aplicar cortes” cria no editor uma sequência nova já cortada.")
        self.btn_apply = make_button(bar, "Aplicar cortes", self.apply_to_editor, small=True)
        self.btn_apply.set_colors(_mix(ACCENT, PANEL, 0.35), "white", hover=ACCENT)
        self.btn_apply.set_enabled(False)
        self.btn_apply.pack(side="right")
        self.link_pref = self.cfg.get("link_pref", "premiere")
        self.link_strict = bool(self.cfg.get("link_strict", False))   # True: só o editor escolhido na cápsula do status
        self.btn_switch = make_button(bar, "⇄", self._switch_editor, small=True)
        Tooltip(self.btn_switch, "Mais de um editor está aberto: clique para trocar o editor usado.")
        self._switch_shown = False
        self.link_follow = tk.BooleanVar(value=self.cfg.get("link_follow", True))
        tk.Label(bar, text="Acompanhar", bg=PANEL, fg=MUTED, font=(FONT, 9)).pack(side="right", padx=(4, 10))
        Toggle(bar, self.link_follow, PANEL, command=self._link_tick).pack(side="right")
        self.link_state = None
        self._link_files = []
        self._resolve_state = None
        self._editors = []
        self._link_busy = False
        self._draw_link_dot(False)

    def _switch_editor(self):
        """Passa para o próximo editor aberto (Premiere, DaVinci)."""
        if self._editors:
            names = [n for n, _ in self._editors]
            current = names.index(self.link_pref) if self.link_pref in names else 0
            self.link_pref = names[(current + 1) % len(names)]
        self._link_files = []
        self._link_tick()

    def _show_switch(self, show, label=""):
        if show:
            self.btn_switch.set_text(label)
            if not self._switch_shown:
                self.btn_switch.pack(side="right", padx=(6, 0), before=self.btn_apply)
        elif self._switch_shown:
            self.btn_switch.pack_forget()
        self._switch_shown = show

    def _draw_link_dot(self, on, color=None):
        c = self.link_dot
        c.delete("all")
        fill = color or ("#3fae6f" if on else G("#444444"))
        c.create_oval(1, 1, 11, 11, fill=fill, outline=fill)

    def _start_link(self):
        self.premiere = link.PremiereLink()
        if not self.premiere.start():
            self.link_label.config(text="Outro Jrector já está conectado aos editores.")
        self._install_premiere_extension()
        self.resolve = link.ResolveLink()
        self._resolve_jobs = queue.Queue()
        self._rs_seen = self._rs_retry_at = 0.0   # quando o Resolve.exe apareceu / quando tentar conectar de novo
        self._rs_good, self._rs_fails = None, 0   # última leitura boa e quantas falhas seguidas depois dela
        threading.Thread(target=self._resolve_loop, daemon=True).start()
        self.root.after(1000, self._link_tick)

    def _install_premiere_extension(self):
        """Copia a extensão Jrector Link para a pasta de extensões do Premiere (só se mudou)."""
        source = os.path.join(ASSETS, "premiere_ext")
        target = os.path.join(os.environ.get("APPDATA", ""), "Adobe", "CEP", "extensions", "JrectorLink")
        if not os.path.isdir(source):
            return
        try:
            same = os.path.isdir(target) and all(
                os.path.isfile(os.path.join(target, rel)) and
                open(os.path.join(source, rel), "rb").read() == open(os.path.join(target, rel), "rb").read()
                for rel in ("index.html", "host.jsx", os.path.join("CSXS", "manifest.xml"),
                            os.path.join("META-INF", "signatures.xml")))
            if not same:
                # a extensão é assinada: troca a pasta inteira para não sobrar arquivo fora da assinatura
                shutil.rmtree(target, ignore_errors=True)
                shutil.copytree(source, target)
                self._ext_fresh = True
        except OSError:
            pass

    def _resolve_running(self):
        """O Resolve.exe está aberto? Guarda o caminho dele: a instalação pode estar fora da pasta padrão."""
        path = link.resolve_process()
        if path is None:
            return False
        if path:
            self.resolve.running_path = path
        return True

    RESOLVE_WARMUP = 20.0   # s depois que o Resolve.exe aparece: conectar enquanto ele abre trava o DaVinci
    RESOLVE_RETRY = 10.0    # s entre tentativas de conexão depois de uma falha
    RESOLVE_TOLERATE = 3    # leituras ruins seguidas que ainda mantêm o "conectado" (falha passageira não pisca)

    def _resolve_loop(self):
        """Única thread que fala com o DaVinci (a API dele trava se usada de mais de uma): o Downloader, a Galeria,
        o Finder etc. mandam os pedidos por self._resolve_jobs."""
        while True:
            # primeiro os pedidos pendentes (importar timeline, Forçar conexão), depois a leitura da timeline
            try:
                job, done = self._resolve_jobs.get_nowait()
                try:
                    result = job()
                except Exception as e:  # noqa: BLE001
                    result = {"ok": False, "error": str(e)}
                done(result)
                continue
            except queue.Empty:
                pass
            self._resolve_state = self._resolve_read()
            try:  # espera 2 s, mas acorda na hora se chegar um pedido
                job = self._resolve_jobs.get(timeout=2.0)
                self._resolve_jobs.put(job)
            except queue.Empty:
                pass

    def _resolve_read(self, force=False):
        """Uma leitura do DaVinci (só na thread dele). force=True ignora a espera de abertura e o intervalo entre
        tentativas. Devolve o estado, None (fechado / ainda abrindo) ou um estado com error=True e o motivo."""
        now = time.monotonic()
        r = self.resolve
        if not (self._resolve_running() and r.installed()):
            self._rs_seen, self._rs_good, self._rs_fails = 0.0, None, 0
            r.resolve = None   # DaVinci fechado: a próxima abertura conecta do zero
            return None
        self._rs_seen = self._rs_seen or now
        if not force:
            if now - self._rs_seen < self.RESOLVE_WARMUP:
                return None   # ainda abrindo: nem conecta
            if now < self._rs_retry_at:
                return self._resolve_state
        try:
            state = r.snapshot()
        except Exception:  # noqa: BLE001 - a API do Resolve pode falhar a qualquer momento
            state = None
        if state is not None:
            self._rs_good, self._rs_fails = state, 0
            return state
        self._rs_fails += 1
        if self._rs_good is not None and self._rs_fails <= self.RESOLVE_TOLERATE and not force:
            return self._rs_good   # falha passageira: mantém a última leitura boa em vez de piscar "desconectado"
        self._rs_good = None
        if r.resolve is None and not force:
            self._rs_retry_at = now + self.RESOLVE_RETRY
        return {"app": "resolve", "error": True, "blocked": r.reason(), "waiting": r.no_project}

    def force_resolve(self, done):
        """Botão Forçar conexão: larga a conexão e o teste da API, pula a espera e conecta agora. done(resultado)
        roda na thread da interface com {"ok", "message"} (message curta; "detail" é a explicação completa)."""
        def job():
            r = self.resolve
            r.reset()
            self._rs_seen = time.monotonic() - self.RESOLVE_WARMUP - 1
            self._rs_retry_at, self._rs_good, self._rs_fails = 0.0, None, 0
            running = self._resolve_running()
            state = self._resolve_read(force=True)
            self._resolve_state = state
            if state and not state.get("error"):
                self.link_pref = "resolve"   # quem clicou em forçar quer o DaVinci como editor ativo
                where = state.get("timeline") or state.get("project") or ""
                return {"ok": True, "message": "DaVinci conectado" + (f" · {where}" if where else ""),
                        "detail": "Conectado ao DaVinci Resolve."}
            if not running:
                msg = "Abra o DaVinci Resolve e clique de novo."
                return {"ok": False, "message": msg, "detail": msg}
            if not r.installed():
                msg = "Não encontrei o DaVinci instalado."
            elif r.no_project:
                msg = "Conectado — abra um projeto no DaVinci."
            else:
                msg = "O DaVinci não respondeu aos scripts."
            return {"ok": False, "message": msg, "detail": (state or {}).get("blocked") or r.reason()}

        self._resolve_jobs.put((job, lambda res: self.root.after(0, lambda: self._forced(res, done))))

    def _forced(self, res, done):
        self._link_tick()   # a barra e o resto da interface já mostram o novo estado
        done(res)

    def _link_tick(self):
        if getattr(self, "_link_job", None):
            self.root.after_cancel(self._link_job)
        self._link_job = self.root.after(1500, self._link_tick)
        premiere_state = self.premiere.snapshot() if hasattr(self, "premiere") else None
        resolve_state = self._resolve_state
        resolve_ok = resolve_state if resolve_state and not resolve_state.get("error") else None
        editors = [(n, st) for n, st in (("premiere", premiere_state), ("resolve", resolve_ok)) if st]
        if self.link_strict:   # o usuário escolheu um editor na cápsula do status: os outros não valem
            editors = [(n, st) for n, st in editors if n == self.link_pref]
        self._editors = editors
        if len(editors) > 1:
            names = [n for n, _ in editors]
            at = names.index(self.link_pref) if self.link_pref in names else 0
            state = editors[at][1]
            self._show_switch(True, "⇄ " + EDITOR_NAMES[names[(at + 1) % len(names)]])
        else:
            state = editors[0][1] if editors else None
            self._show_switch(False)
        self.link_state = state
        if state is None:
            self._link_files = []
            self.btn_apply.set_enabled(False)
            if resolve_state and resolve_state.get("error"):
                self._draw_link_dot(False, MAX_LINE)
                self.link_label.config(text=resolve_state.get("blocked") or
                                       "DaVinci aberto, mas sem acesso aos scripts — ative em Preferências > "
                                       "Sistema > Geral > Script externo: Local", fg=MAX_LINE)
            elif getattr(self, "_ext_fresh", False):
                self._draw_link_dot(False, MAX_LINE)
                self.link_label.config(text="Extensão do Premiere instalada — reinicie o Premiere para conectar.",
                                       fg=MAX_LINE)
            else:
                self._draw_link_dot(False)
                self.link_label.config(text=(f"{EDITOR_NAMES.get(self.link_pref, 'Premiere')} escolhido, mas não "
                                             "conectado" if self.link_strict else
                                             "Nenhum editor conectado (abra o Premiere ou o DaVinci)"), fg=MUTED)
            return
        name = EDITOR_NAMES.get(state["app"], "Premiere")
        files = link.timeline_files(state)
        self._link_files = files
        self._draw_link_dot(True)
        if not state.get("timeline"):
            self.link_label.config(text=f"{name} · nenhuma sequência aberta", fg=TEXT)
            self.btn_apply.set_enabled(False)
            return
        self.link_label.config(text=f"{name} · {state['timeline']} · {len(files)} clipe(s)", fg=TEXT)
        self.btn_apply.set_enabled(bool(files) and not self._link_busy)
        if self.link_follow.get() and files:
            known = {os.path.normcase(os.path.abspath(e["path"])) for e in self.files}
            new = []
            for c in files:
                key = os.path.normcase(os.path.abspath(c["path"]))
                if key not in known:
                    known.add(key)
                    new.append(c["path"].replace("\\", "/"))
            if new:
                self.status.set(f"{len(new)} arquivo(s) novo(s) na timeline do {name} — analisando…")
                self._add_paths(new)

    def apply_to_editor(self):
        state, clips = self.link_state, list(self._link_files)
        if not state or not clips or self._link_busy:
            return
        by_path = {os.path.normcase(os.path.abspath(e["path"])): e for e in self.files}
        entries = [by_path.get(os.path.normcase(os.path.abspath(c["path"]))) for c in clips]
        if any(e is None or e["levels"] is None for e in entries):
            missing = [c for c, e in zip(clips, entries) if e is None]
            if missing:
                self._add_paths([c["path"] for c in missing])
            messagebox.showinfo("Jrector", "Ainda estou analisando os arquivos da timeline. "
                                           "Tente de novo quando a análise terminar.")
            return
        self._save_thresholds()
        self._cut_in_place(state, clips, entries)

    def _premiere_ranges(self, clips, entries):
        """Trechos a cortar em segundos da sequência, a partir dos clipes da trilha principal."""
        ranges = []
        for clip, entry in zip(clips, entries):
            for s, e, active in self._file_segments(entry):
                a, b = max(s, clip["in"]), min(e, clip["out"])
                if b > a and not active:
                    ranges.append([clip["start"] + a - clip["in"], clip["start"] + b - clip["in"]])
        ranges.sort()
        merged = []
        for s, e in ranges:
            if merged and s <= merged[-1][1] + 1e-6:
                merged[-1][1] = max(merged[-1][1], e)
            else:
                merged.append([s, e])
        return merged

    def _cut_in_place(self, state, clips, entries):
        """Corta na própria timeline (Premiere pela extensão, DaVinci pela API), com backup se ligado."""
        ranges = self._premiere_ranges(clips, entries)
        if not ranges:
            self.status.set("Nada para cortar nesta timeline com os ajustes atuais.")
            return
        fps = state.get("fps") or 30
        try:
            xfade_frames = int(round(float(self.xfade_ms.get().replace(",", ".")) / 1000 * fps))
        except ValueError:
            xfade_frames = 0
        kinds = self.xfade.get()
        mode = self.mode.get()
        job = {"sequenceId": state.get("id", ""), "ranges": ranges, "mode": mode, "backup": self.link_backup.get(),
               "xfade": {"audio": kinds in ("audio", "both"), "video": kinds == "both", "frames": xfade_frames}}
        self._link_busy = True
        self.btn_apply.set_enabled(False)
        self.btn_apply.set_text("Aplicando…")
        self.status.set(f"Cortando {len(ranges)} trechos na timeline “{state['timeline']}”…")
        if state["app"] == "resolve":
            # o DaVinci só aceita chamadas da thread dele: vai pela fila
            self._resolve_jobs.put((lambda: self.resolve.cut_in_place(
                ranges, mode, job["backup"], xfade_frames, job["xfade"]["audio"], job["xfade"]["video"],
                state["timeline"]), lambda result: self.root.after(0, lambda: self._applied(result, "DaVinci",
                                                                                          in_place=True))))
            return

        # O crossfade do Premiere é centrado na emenda e usa metade da duração de dentro do trecho cortado, de cada
        # lado. Quando ali tem fala (cortes da versão curta, repetições) ou o trecho é curto demais, o som cortado
        # toca por baixo da emenda e soa como eco. Então só leva crossfade o corte com silêncio de sobra nas duas
        # pontas; os outros vão sem.
        # A ORDEM IMPORTA: primeiro os cortes sem crossfade, por último os com crossfade. A extensão move os
        # clipes para fechar cada corte mas não move as transições que já estão na trilha: se o crossfade entrasse
        # antes, a passada seguinte o deixava solto no meio de um clipe (eco e, às vezes, o "Player:55").
        plain, faded = [], ranges
        if mode == "remove" and xfade_frames > 0 and (job["xfade"]["audio"] or job["xfade"]["video"]):
            faded, plain = self._split_for_xfade(clips, entries, ranges, xfade_frames / fps)

        def work():
            result = {"ok": True, "ranges": 0, "seconds": 0.0, "transitions": 0}
            if plain:   # 1) sem crossfade (com o backup, que é feito uma vez só, antes de qualquer corte)
                result = self.premiere.cut_in_place(dict(job, ranges=plain, xfade=dict(job["xfade"], frames=0)))
            if result.get("ok") and faded:   # 2) com crossfade, já nos tempos depois da passada 1
                later = self.premiere.cut_in_place(dict(job, ranges=_shifted(faded, plain, fps),
                                                        backup=job["backup"] and not plain))
                if later.get("ok"):
                    result = dict(later, ranges=result.get("ranges", 0) + later.get("ranges", 0),
                                  seconds=result.get("seconds", 0.0) + later.get("seconds", 0.0),
                                  backup=result.get("backup") or later.get("backup") or "")
                else:
                    result = dict(later, error=f"{result.get('ranges', 0)} cortes sem crossfade entraram, mas os "
                                               f"com crossfade não: {later.get('error', '')}")
            self.root.after(0, lambda: self._applied(result, "Premiere", in_place=True))

        threading.Thread(target=work, daemon=True).start()

    def _split_for_xfade(self, clips, entries, ranges, xfade_s):
        """(cortes que aceitam crossfade, cortes que vão sem). Aceita quem tem silêncio de pelo menos meio crossfade
        nas duas pontas do trecho cortado, e não fica a menos de um crossfade de um corte sem (as transições não
        podem encostar)."""
        half = xfade_s / 2 + 0.04   # + folga: respiração e fim de palavra baixo também soam como eco por baixo
        floors = {}

        def floor_of(entry):
            """silêncio de verdade: até 6 dB acima do ruído de fundo (e nunca acima do volume mínimo)"""
            key = id(entry["levels"])
            if key not in floors:
                vals = sorted(v for v in entry["levels"] if v > engine.FLOOR_DB + 1)
                noise = vals[int(len(vals) * 0.10)] if len(vals) > 10 else engine.FLOOR_DB
                lo = entry["min_db"] if entry.get("min_db") is not None else engine.suggest_thresholds(entry["levels"])[0]
                floors[key] = min(lo, noise + 6.0)
            return floors[key]

        def where(t, at_end):
            for clip, entry in zip(clips, entries):
                if (clip["start"] < t <= clip["end"]) if at_end else (clip["start"] <= t < clip["end"]):
                    return entry, t - clip["start"] + clip["in"]
            return None, None

        def quiet(entry, t, direction, limit):
            """quanto tempo de silêncio a partir de t (no arquivo), andando para frente (+1) ou para trás (-1)"""
            levels = entry["levels"]
            lo = floor_of(entry)
            i = int(t / engine.STEP) if direction > 0 else int(t / engine.STEP) - 1
            got = 0.0
            while 0 <= i < len(levels) and got < limit and levels[i] < lo:
                got += engine.STEP
                i += direction
            return got

        ok = []
        for s, e in ranges:
            ea, ta = where(s, False)
            eb, tb = where(e, True)
            fine = (e - s >= xfade_s and ea is not None and eb is not None
                    and quiet(ea, ta, +1, half) >= half - 1e-6 and quiet(eb, tb, -1, half) >= half - 1e-6)
            ok.append(fine)
        changed = True
        while changed:   # vizinho sem crossfade perto demais: este também vai sem
            changed = False
            for k in range(len(ranges)):
                if not ok[k]:
                    continue
                for j in (k - 1, k + 1):
                    if 0 <= j < len(ranges) and not ok[j]:
                        gap = ranges[k][0] - ranges[j][1] if j < k else ranges[j][0] - ranges[k][1]
                        if gap < xfade_s:
                            ok[k], changed = False, True
        return [r for r, f in zip(ranges, ok) if f], [r for r, f in zip(ranges, ok) if not f]

    def _applied(self, result, app_name, in_place=False):
        self._link_busy = False
        self.btn_apply.set_text("Aplicar cortes")
        self.btn_apply.set_enabled(bool(self._link_files))
        if result.get("ok") and in_place:
            text = f"Pronto: {result.get('ranges', 0)} cortes ({result.get('seconds', 0):.1f} s) em “{result.get('sequence', '')}”"
            if result.get("transitions"):
                text += f", {result['transitions']} crossfades"
            elif result.get("transitionError"):
                text += f" (o crossfade não entrou: {result['transitionError']})"
            if result.get("backup"):
                text += f". Backup: “{result['backup']}”"
            self.status.set(text + ".")
        elif result.get("ok"):
            self.status.set(f"Pronto: “{result.get('sequence', '')}” criada e aberta no {app_name}.")
        else:
            messagebox.showerror("Jrector", f"O {app_name} não aplicou os cortes: {result.get('error', '')}")

    # ---------- prévia de áudio ----------
    PLAY_MODES = [("original", "Sem cortes"), ("cuts", "Com cortes"), ("xfade", "Cortes + crossfade")]

    def _build_player(self, root):
        bar = tk.Frame(root, bg=BG)
        bar.pack(fill="x", padx=16, pady=(8, 0))
        self.btn_play = make_button(bar, "▶  Ouvir", self.toggle_play, primary=True, small=True)
        self.btn_play.set_enabled(False)
        self.btn_play.pack(side="left")
        Tooltip(self.btn_play, "Toca a partir do início da área visível. "
                               "Dê dois cliques na forma de onda para tocar a partir de um ponto.")
        seg = RoundFrame(bar, CARD, radius=14, padx=3, pady=3, fill_x=False)
        seg.pack(side="left", padx=10)
        self.play_buttons = {}
        for value, label in self.PLAY_MODES:
            b = make_button(seg.inner, label, lambda v=value: self.set_play_mode(v), small=True)
            b.pack(side="left", padx=1)
            self.play_buttons[value] = b
        self.play_time = tk.Label(bar, text="", bg=BG, fg=MUTED, font=(MONO, 9))
        self.play_time.pack(side="right")
        self._highlight_play_mode()

    def _highlight_play_mode(self):
        for value, b in self.play_buttons.items():
            active = value == self.play_mode.get()
            b.set_colors(TAB_ON if active else CARD, ON_FG if active else MUTED,
                         hover=TAB_ON_HOVER if active else BORDER)

    def set_play_mode(self, value):
        self.play_mode.set(value)
        self._highlight_play_mode()
        if self._play:  # trocou durante a reprodução: continua do mesmo ponto no novo modo
            self.start_playback(self._playhead or 0.0)

    def toggle_play(self):
        if self._play:
            self.stop_playback()
        else:
            self.start_playback(self.view_start)

    def on_wave_double(self, event):
        if not self.levels:
            return
        _, visible = self._visible()
        w = max(1, self.canvas.winfo_width() - GUTTER)
        self.start_playback(max(0.0, self.view_start + (event.x - GUTTER) / w * visible))

    def start_playback(self, start):
        if not self.info or not player.Player.available():
            return
        try:
            ffmpeg, _ = self.tools()
        except RuntimeError as e:
            messagebox.showerror("Jrector", str(e))
            return
        mode = self.play_mode.get()
        keep = [(s, e) for s, e, active in engine.keep_segments(self.cuts, self.info.duration) if active]
        try:
            xfade = max(0.0, float(self.xfade_ms.get().replace(",", "."))) / 1000
        except ValueError:
            xfade = 0.0
        if mode != "original" and not any(e > start for _, e in keep):
            start = 0.0  # depois do último trecho mantido: volta ao começo
        self.btn_play.set_text("…  Preparando")
        self.btn_play.set_enabled(False)
        info = self.info

        def work():
            try:
                result = player.render(info, ffmpeg, keep, start, mode, xfade)
                self.root.after(0, lambda: self._begin(result))
            except Exception as e:  # noqa: BLE001 - erro mostrado ao usuário
                msg = str(e)
                self.root.after(0, lambda: self._play_failed(msg))

        threading.Thread(target=work, daemon=True).start()

    def _begin(self, result):
        self.btn_play.set_enabled(True)
        if not result:
            self.btn_play.set_text("▶  Ouvir")
            return
        path, timemap, dur = result
        self.player.play(path, dur)
        self._play = (timemap, dur)
        self.btn_play.set_text("■  Parar")
        if self._play_job:
            self.root.after_cancel(self._play_job)
        self._tick_playback()

    def _play_failed(self, msg):
        self.btn_play.set_enabled(True)
        self.btn_play.set_text("▶  Ouvir")
        messagebox.showerror("Jrector", f"Não foi possível tocar a prévia: {msg}")

    def stop_playback(self):
        self.player.stop()
        if self._play_job:
            self.root.after_cancel(self._play_job)
        self._play = self._play_job = self._playhead = None
        self.btn_play.set_text("▶  Ouvir")
        self.play_time.config(text="")
        self._draw_playhead()

    def _tick_playback(self):
        if not self._play:
            return
        timemap, dur = self._play
        el = self.player.elapsed() or 0.0
        if el >= dur:
            self.stop_playback()
            return
        self._playhead = player.source_time(timemap, el)
        self.play_time.config(text=f"{fmt_time(el, decimals=False)} / {fmt_time(dur, decimals=False)}")
        total, visible = self._visible()
        if visible < total and not self.view_start <= self._playhead <= self.view_start + visible * 0.95:
            self.view_start = self._playhead - visible * 0.1
            self.update_preview()
        else:
            self._draw_playhead()
        self._play_job = self.root.after(30, self._tick_playback)

    def _draw_playhead(self):
        c, ov = self.canvas, self.overview
        c.delete("playhead")
        ov.delete("playhead")
        if self._playhead is None or not self.info:
            return
        total, visible = self._visible()
        w, h = c.winfo_width(), c.winfo_height()
        x = GUTTER + (self._playhead - self.view_start) / visible * (w - GUTTER)
        if GUTTER <= x <= w:
            c.create_line(x, RULER - 2, x, h - 4, fill="#ff3b30", width=2, tags="playhead")
            c.create_polygon(x - 6, 2, x + 6, 2, x + 6, RULER - 8, x, RULER - 2, x - 6, RULER - 8,
                             fill="#ff3b30", outline="#ff3b30", tags="playhead")
        ox = self._playhead / total * ov.winfo_width()
        ov.create_line(ox, 0, ox, ov.winfo_height(), fill="#ff3b30", width=2, tags="playhead")

    # ---------- arrastar e soltar ----------
    def _setup_drop(self):
        if DND_FILES is None or not getattr(self.root, "dnd_ok", hasattr(self.root, "TkdndVersion")):
            return

        def register(widget):
            try:
                widget.drop_target_register(DND_FILES)
                widget.dnd_bind("<<DropEnter>>", self._on_drag_enter)
                widget.dnd_bind("<<DropPosition>>", self._on_drag_enter)
                widget.dnd_bind("<<DropLeave>>", self._on_drag_leave)
                widget.dnd_bind("<<Drop>>", self._on_drop)
            except (tk.TclError, AttributeError):
                pass
            for child in widget.winfo_children():
                register(child)

        register(self.parent)

    def _on_drag_enter(self, event):
        if self._drop_job:
            self.root.after_cancel(self._drop_job)
            self._drop_job = None
        if not self._dropping:
            self._dropping = True
            self._draw_drop_hint()
        return event.action

    def _on_drag_leave(self, event):
        # a saída de um widget costuma vir junto com a entrada no vizinho: espera um pouco antes de esconder
        if self._drop_job:
            self.root.after_cancel(self._drop_job)
        self._drop_job = self.root.after(120, self._hide_drop_hint)
        return event.action

    def _hide_drop_hint(self):
        self._drop_job = None
        self._dropping = False
        self.canvas.delete("drop")

    def _draw_drop_hint(self):
        c = self.canvas
        c.delete("drop")
        w, h = c.winfo_width(), c.winfo_height()
        c.create_rectangle(0, 0, w, h, fill=PANEL, width=0, tags="drop")
        round_rect(c, 6, 6, w - 6, h - 6, 14, fill=BG, outline=ACCENT, width=2, dash=(6, 4), tags="drop")
        mask_corners(c, w, h, 14, BG)  # mesmos cantos da forma de onda: continuam certos ao esconder o aviso
        c.create_text(w / 2, h / 2 - 10, text="⤓", fill=ACCENT, font=(FONT, 22, "bold"), tags="drop")
        c.create_text(w / 2, h / 2 + 22, text="Solte vídeos/áudios para a lista ou o roteiro (.txt, .docx)", fill=TEXT,
                      font=(FONT, 11, "bold"), tags="drop")

    def _on_drop(self, event):
        self._hide_drop_hint()
        paths = []
        for item in self.root.tk.splitlist(event.data):
            if os.path.isdir(item):  # pasta: pega os arquivos de mídia de dentro dela
                for name in sorted(os.listdir(item)):
                    full = os.path.join(item, name)
                    if os.path.isfile(full) and os.path.splitext(name)[1].lower() in MEDIA_EXTS:
                        paths.append(full)
            elif os.path.isfile(item):
                paths.append(item)
        scripts = [p for p in paths if os.path.splitext(p)[1].lower() in failures.SCRIPT_EXTS]
        if scripts:
            self.load_script_file(scripts[0])
            paths = [p for p in paths if p not in scripts]
        media = [p for p in paths if os.path.splitext(p)[1].lower() in MEDIA_EXTS]
        others = [p for p in paths if p not in media]
        if not media and others:
            # extensão desconhecida: tenta assim mesmo (o ffprobe avisa se não tiver áudio)
            media = others
        if media:
            self.cfg["last_dir"] = os.path.dirname(media[0])
            self._add_paths([p.replace("\\", "/") for p in media])
        return event.action

    def _ask_files(self):
        paths = filedialog.askopenfilenames(title="Escolha um ou mais vídeos/áudios", filetypes=MEDIA_TYPES,
                                            initialdir=self.cfg.get("last_dir") or None)
        if paths:
            self.cfg["last_dir"] = os.path.dirname(paths[0])
        return list(paths)

    def open_file(self):
        """Abre um ou vários arquivos, substituindo a lista atual."""
        paths = self._ask_files()
        if not paths:
            return
        self.stop_playback()
        self.files = []
        self.current = -1
        self._add_paths(paths)

    def add_files(self):
        """Acrescenta arquivos à lista atual."""
        paths = self._ask_files()
        if paths:
            self._add_paths(paths)

    def _add_paths(self, paths):
        known = {e["path"] for e in self.files}
        first_new = len(self.files)
        for p in paths:
            if p not in known:
                self.files.append({"path": p, "info": None, "levels": None,
                                   "min_db": None, "max_db": None, "error": None,
                                   "words": None, "repeats": [], "failures": [], "missing": []})
        if first_new < len(self.files):
            self.select_file(first_new)
        self.analyze_pending()

    def _save_thresholds(self):
        if 0 <= self.current < len(self.files) and self.files[self.current]["levels"]:
            entry = self.files[self.current]
            p = self.params()
            entry["min_db"], entry["max_db"] = p.min_db, p.max_db

    def select_file(self, index):
        if not self.files:
            return
        index = max(0, min(len(self.files) - 1, index))
        if index != self.current:
            self._save_thresholds()
            self.stop_playback()
        self.current = index
        entry = self.files[index]
        self.path = entry["path"]
        self.info, self.levels = entry["info"], entry["levels"]
        self.silences, self.margins = [], []
        self._detect_key = self._overview_cache = None
        self.view_start = 0.0
        self.zoom.set(1.0)
        if self.levels:
            if entry["min_db"] is not None:
                self.min_db.set(entry["min_db"])
                self.max_db.set(entry["max_db"])
            elif self.auto_threshold.get():
                self.suggest()
            self._show_ready()
        self._update_file_bar()
        self._refresh_repeat_list()
        self._refresh_failure_list()
        self.schedule_update()

    def remove_file(self):
        if not self.files:
            return
        self.stop_playback()
        removed = self.current
        del self.files[removed]
        if not self.files:
            self.current = -1
            self.path = self.info = self.levels = None
            self.silences, self.margins = [], []
            self._update_file_bar()
            self.status.set("Abra um vídeo ou áudio para começar.")
            self.schedule_update()
            return
        self.current = -1
        self.select_file(min(len(self.files) - 1, removed))

    def _update_file_bar(self):
        n = len(self.files)
        ready = self.levels is not None
        if n == 0:
            self.file_label.config(text="Nenhum arquivo", fg=MUTED)
        else:
            entry = self.files[self.current]
            state = "" if ready else tr("  — erro na análise" if entry["error"] else "  — analisando…")
            prefix = f"{self.current + 1}/{n}  ·  " if n > 1 else ""
            self.file_label.config(text=prefix + os.path.basename(entry["path"]) + state, fg=TEXT)
        self.btn_prev.set_enabled(n > 1 and self.current > 0)
        self.btn_next.set_enabled(n > 1 and self.current < n - 1)
        self.btn_remove.set_enabled(n > 0)
        self.btn_analyze.set_enabled(n > 0 and not self._worker)
        self.btn_export.set_enabled(ready)
        self.btn_play.set_enabled(ready and player.Player.available())
        for rb in getattr(self, "scope_buttons", [])[1:]:
            rb.state(["!disabled"] if n > 1 else ["disabled"])
        if n <= 1 and self.export_scope.get() != "current":
            self.export_scope.set("current")

    def analyze(self):
        """Analisa de novo o arquivo atual."""
        if not self.files:
            return
        entry = self.files[self.current]
        entry.update(info=None, levels=None, error=None, min_db=None, max_db=None, words=None, repeats=[],
                     failures=[], missing=[])
        self.select_file(self.current)
        self.analyze_pending()

    def analyze_pending(self):
        """Analisa, um por vez, os arquivos da lista que ainda não foram analisados."""
        if self._worker:
            return
        pending = [e for e in self.files if e["levels"] is None and not e["error"]]
        if not pending:
            self.progress["value"] = 0
            return
        try:
            ffmpeg, ffprobe = self.tools()
        except RuntimeError as e:
            messagebox.showerror("Jrector", str(e))
            return
        entry = pending[0]
        done = len(self.files) - len(pending) + 1
        self._worker = True
        self.btn_analyze.set_enabled(False)
        self.status.set(f"Analisando {done} de {len(self.files)}: {os.path.basename(entry['path'])}…")
        self.progress["value"] = 0
        self.cancel = False

        def work():
            try:
                info = engine.probe(entry["path"], ffprobe)
                levels = engine.analyze_levels(
                    info, ffmpeg,
                    progress=lambda f: self.root.after(0, lambda: self.progress.configure(value=f)),
                    cancelled=lambda: self.cancel)
                self.root.after(0, lambda: self.on_analyzed(entry, info, levels))
            except Exception as e:  # noqa: BLE001 - erro mostrado ao usuário
                msg = str(e)
                self.root.after(0, lambda: self.on_failed(entry, msg))

        threading.Thread(target=work, daemon=True).start()

    def on_analyzed(self, entry, info, levels):
        self._worker = False
        entry["info"], entry["levels"] = info, levels
        entry["min_db"], entry["max_db"] = engine.suggest_thresholds(levels) if self.auto_threshold.get() else (None, None)
        if 0 <= self.current < len(self.files) and entry is self.files[self.current]:
            self.select_file(self.current)
        self._update_file_bar()
        self.analyze_pending()

    def on_failed(self, entry, msg):
        self._worker = False
        entry["error"] = msg
        self._update_file_bar()
        if msg == engine.NO_AUDIO:   # imagem/vídeo sem som na timeline: não tem o que cortar, só pula (sem aviso)
            entry["silent"] = True
            self.status.set(f"{os.path.basename(entry['path'])} não tem áudio: fica fora do corte.")
        else:
            self.status.set(f"Falha na análise de {os.path.basename(entry['path'])}.")
            messagebox.showerror("Jrector", f"{os.path.basename(entry['path'])}: {msg}")
        self.analyze_pending()

    def _show_ready(self):
        info = self.info
        kind = f"vídeo {info.width}x{info.height} • {info.fps:.3f} fps" if info.has_video else "somente áudio"
        self.status.set(f"Pronto — {fmt_time(info.duration)} • {kind} • {info.channels} canal(is)")
        self.total_label.config(text=fmt_time(info.duration, decimals=False))

    def suggest(self):
        if not self.levels:
            return
        lo, hi = engine.suggest_thresholds(self.levels)
        self.min_db.set(lo)
        self.max_db.set(hi)

    def params(self):
        defaults = engine.Params()
        values = {}
        for key, var in (("min_db", self.min_db), ("max_db", self.max_db)):
            try:
                values[key] = float(var.get())
            except (tk.TclError, ValueError):
                values[key] = getattr(defaults, key)
        for key in TIME_FIELDS:
            try:
                values[key] = max(0.0, float(self.ms[key].get().replace(",", "."))) / 1000
            except ValueError:
                values[key] = getattr(defaults, key)
        return engine.Params(**values)

    def _file_segments(self, entry):
        """Segmentos de um arquivo com o limiar dele e os tempos atuais."""
        p = self.params()
        if entry is not self.files[self.current]:
            lo, hi = entry["min_db"], entry["max_db"]
            if lo is None:
                lo, hi = engine.suggest_thresholds(entry["levels"]) if self.auto_threshold.get() else (p.min_db, p.max_db)
            p.min_db, p.max_db = lo, hi
        silences = engine.detect(entry["levels"], p, entry["info"].duration)[0]
        cuts = repeats.merge_cuts(silences, self._active_repeats(entry) + self._active_failures(entry) +
                                  (entry.get("ai") or []))   # versão curta com IA (ai_cut)
        cuts = engine.tidy_cuts(cuts, entry["levels"], entry["info"].duration)
        return engine.keep_segments(cuts, entry["info"].duration)

    def _fps_for(self, info):
        if info.has_video and info.fps > 0:
            return info.fps
        text = self.fps_audio.get().replace(",", ".")
        ntsc = {"23.976": 24000 / 1001, "29.97": 30000 / 1001, "59.94": 60000 / 1001}
        try:
            return ntsc.get(text) or float(text)
        except ValueError:
            return 30.0

    def timeline_fps(self):
        return self._fps_for(self.info)

    def _write(self, dest, items, name):
        fmt, mode = self.fmt.get(), self.mode.get()
        ref = next((info for info, _ in items if info.has_video), items[0][0])
        fps = self._fps_for(ref)
        if fmt == "xml":
            kinds = {"none": (), "audio": ("audio",), "both": ("audio", "video")}[self.xfade.get()]
            try:
                xfade_frames = int(round(float(self.xfade_ms.get().replace(",", ".")) / 1000 * fps))
            except ValueError:
                xfade_frames = 0
            frames = export.write_fcp_xml_multi(dest, items, fps, name, mode=mode,
                                                crossfade=kinds, crossfade_frames=xfade_frames)
        else:
            frames = export.write_edl_multi(dest, items, fps, name, mode=mode)
        return frames / fps

    def export(self):
        if not self.info:
            return
        scope = self.export_scope.get() if len(self.files) > 1 else "current"
        entries = [self.files[self.current]] if scope == "current" else self.files
        if any(e["levels"] is None for e in entries):
            messagebox.showinfo("Jrector", "Ainda há arquivos sendo analisados (ou com erro). "
                                           "Espere a análise terminar ou tire-os da lista.")
            return
        self._save_thresholds()
        ext = ".xml" if self.fmt.get() == "xml" else ".edl"
        types = [("FCP 7 XML", "*.xml")] if ext == ".xml" else [("EDL", "*.edl")]
        try:
            if scope == "each":
                folder = filedialog.askdirectory(title="Pasta onde salvar uma timeline por arquivo",
                                                 initialdir=os.path.dirname(self.info.path))
                if not folder:
                    return
                for e in entries:
                    base = os.path.splitext(os.path.basename(e["path"]))[0]
                    self._write(os.path.join(folder, f"{base}_autocut{ext}"),
                                [(e["info"], self._file_segments(e))], f"{base} - Jrector")
                done = f"{len(entries)} timelines salvas em {folder}"
            else:
                base = os.path.splitext(os.path.basename(self.info.path))[0]
                if scope == "all":
                    base = f"Jrector - {len(entries)} arquivos"
                dest = filedialog.asksaveasfilename(
                    title="Salvar timeline", defaultextension=ext, initialdir=os.path.dirname(self.info.path),
                    initialfile=f"{base}_autocut{ext}" if scope == "current" else f"{base}{ext}", filetypes=types)
                if not dest:
                    return
                seconds = self._write(dest, [(e["info"], self._file_segments(e)) for e in entries],
                                      f"{base} - Jrector" if scope == "current" else base)
                done = f"Exportado: {os.path.basename(dest)} ({fmt_time(seconds)})"
        except (OSError, ValueError) as e:
            messagebox.showerror("Jrector", f"Não foi possível exportar: {e}")
            return
        self.status.set(done)
        messagebox.showinfo("Jrector", done + "\n\n"
                            "Premiere: Arquivo > Importar… e escolha o arquivo.\n"
                            "DaVinci: File > Import > Timeline… e escolha o arquivo.\n\n"
                            "A mídia original precisa continuar no mesmo lugar.")

    # ---------- navegação na prévia ----------
    def _visible(self):
        total = self.info.duration
        return total, total / max(1.0, self.zoom.get())

    def _clamp_view(self):
        total, visible = self._visible()
        self.view_start = max(0.0, min(total - visible, self.view_start))

    def on_wheel(self, event):
        if not self.levels:
            return
        total, visible = self._visible()
        w = max(1, self.canvas.winfo_width() - GUTTER)
        frac = min(1.0, max(0.0, (event.x - GUTTER) / w))
        anchor = self.view_start + frac * visible
        self._zoom_target = max(1.0, min(200.0, getattr(self, "_zoom_target", self.zoom.get())
                                         * (1.35 if event.delta > 0 else 1 / 1.35)))
        start = self.zoom.get()

        def step(t):
            z = start + (self._zoom_target - start) * t
            self.view_start = anchor - frac * total / z
            self.zoom.set(z)
        self.view_anim.run(step, 180)

    def on_drag_start(self, event):
        self._drag = (event.x, self.view_start)

    def on_drag(self, event):
        if not self.levels or not self._drag:
            return
        _, visible = self._visible()
        w = max(1, self.canvas.winfo_width() - GUTTER)
        self.view_start = self._drag[1] - (event.x - self._drag[0]) / w * visible
        self.schedule_update()

    def on_overview(self, event, animate=False):
        if not self.levels:
            return
        total, visible = self._visible()
        w = max(1, self.overview.winfo_width())
        target = min(total - visible, max(0.0, event.x / w * total - visible / 2))
        if not animate:
            self.view_start = target
            self.schedule_update()
            return
        start = self.view_start

        def step(t):
            self.view_start = start + (target - start) * t
            self.update_preview()
        self.view_anim.run(step, 220)

    # ---------- desenho ----------
    def schedule_update(self):
        if self._redraw_job:
            self.root.after_cancel(self._redraw_job)
        self._redraw_job = self.root.after(15, self.update_preview)

    def _peaks(self, t0, t1, columns):
        """Maior volume em cada coluna de pixels entre t0 e t1."""
        n = len(self.levels)
        span = (t1 - t0) / engine.STEP
        out = []
        for x in range(columns):
            a = int(t0 / engine.STEP + x * span / columns)
            b = int(t0 / engine.STEP + (x + 1) * span / columns) + 1
            if a >= n:
                out.append(engine.FLOOR_DB)
                continue
            out.append(max(self.levels[a:min(n, b)]))
        return out

    @staticmethod
    def _region_lookup(regions):
        starts = [s for s, _ in regions]

        def inside(t):
            i = bisect.bisect_right(starts, t) - 1
            return i >= 0 and regions[i][1] > t
        return inside

    def _tick_step(self, visible, width):
        for step in (0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600):
            if step / visible * width >= 90:
                return step
        return 7200

    def update_preview(self):
        self._redraw_job = None
        c, ov = self.canvas, self.overview
        c.delete("all")
        ov.delete("all")
        w, h = max(10, c.winfo_width()), max(10, c.winfo_height())
        top, bottom = RULER + 4, h - 4
        p = self.params()

        def y_of(db):
            db = max(DB_BOTTOM, min(DB_TOP, db))
            return top + (DB_TOP - db) / (DB_TOP - DB_BOTTOM) * (bottom - top)

        c.create_rectangle(GUTTER, top, w, bottom, fill=G("#191919"), width=0)
        for db in range(0, -81, -20):
            y = y_of(db)
            c.create_text(GUTTER - 6, y, text=f"{db}dB", anchor="e", fill=TEXT, font=(FONT, 8, "bold"))
            c.create_line(GUTTER - 3, y, GUTTER, y, fill=MUTED)

        if not self.levels:
            c.create_text((w + GUTTER) / 2, h / 2,
                          text="Arraste vídeos ou áudios para cá\nou clique em “Abrir arquivos…”", justify="center",
                          fill=MUTED, font=(FONT, 11))
            for lbl in self.stat_labels.values():
                lbl.config(text="—")
            self._round(c, w, h, BORDER)
            ow, oh = max(10, ov.winfo_width()), max(10, ov.winfo_height())
            self._round(ov, ow, oh, BORDER, radius=10)
            self.draw_result()
            return

        key = (id(self.levels), p.min_db, p.max_db, *(getattr(p, k) for k in TIME_FIELDS))
        if key != self._detect_key:
            self.silences, self.margins = engine.detect(self.levels, p, self.info.duration)
            self._detect_key = key
        reps = self._active_repeats()
        fails = [f for f in self._active_failures() if f.active]
        entry = self.files[self.current] if 0 <= self.current < len(self.files) else {}
        self.cuts = engine.tidy_cuts(repeats.merge_cuts(self.silences, reps + fails + (entry.get("ai") or [])),
                                     self.levels, self.info.duration)   # + versão curta (IA); pontas e ilhas limpas
        total, visible = self._visible()
        self._clamp_view()
        t0, t1 = self.view_start, self.view_start + visible
        pw = w - GUTTER
        sx = pw / visible

        def x_of(t):
            return GUTTER + (t - t0) * sx

        rep_regions = [(r.start, r.end) for r in reps if r.active]
        fail_regions = [(f.start, f.end) for f in fails]
        for regions, color in ((self.margins, MARGIN_BG), (self.silences, CUT_BG), (rep_regions, REPEAT_BG),
                               (fail_regions, FAIL_BG)):
            for s, e in regions:
                if e >= t0 and s <= t1:
                    x1, x2 = max(GUTTER, x_of(s)), min(w, x_of(e))
                    if x2 - x1 > 10:
                        round_rect(c, x1 + 1, top + 1, x2 - 1, bottom - 1, 6, fill=color, outline=color)
                    else:
                        c.create_rectangle(x1, top, x2, bottom, fill=color, width=0)

        in_cut = self._region_lookup(self.silences)
        in_margin = self._region_lookup(self.margins)
        in_rep = self._region_lookup(sorted(rep_regions))
        in_fail = self._region_lookup(sorted(fail_regions))
        for x, peak in enumerate(self._peaks(t0, t1, pw)):
            t = t0 + (x + 0.5) / sx
            color = FAIL_FG if in_fail(t) else REPEAT_FG if in_rep(t) else CUT_FG if in_cut(t) else MARGIN_FG if in_margin(t) else WAVE
            c.create_line(GUTTER + x, bottom, GUTTER + x, y_of(peak), fill=color)

        for db, color in ((p.min_db, MIN_LINE), (p.max_db, MAX_LINE)):
            y = y_of(db)
            c.create_line(GUTTER, y, w, y, fill=color, width=2)
            c.create_polygon(GUTTER - 1, y - 5, GUTTER + 7, y, GUTTER - 1, y + 5, fill=color, outline=color)

        c.create_rectangle(GUTTER, 0, w, RULER, fill=PANEL, width=0)
        step = self._tick_step(visible, pw)
        t = (int(t0 / step) + 1) * step if t0 % step else t0
        while t <= t1:
            x = x_of(t)
            c.create_line(x, RULER - 6, x, RULER, fill=MUTED)
            c.create_text(x, 4, text=fmt_time(t, decimals=step < 1), anchor="n", fill=TEXT, font=(FONT, 8, "bold"))
            t += step
        c.create_line(GUTTER, RULER, w, RULER, fill=BORDER)
        self._round(c, w, h, BORDER)

        # visão geral com a janela visível
        ow, oh = max(10, ov.winfo_width()), max(10, ov.winfo_height())
        osx = ow / total
        for s, e in self.cuts:
            ov.create_rectangle(s * osx, 0, e * osx, oh, fill="#1f1817", width=0)
        cache_key = (id(self.levels), ow, oh)
        if not self._overview_cache or self._overview_cache[0] != cache_key:
            lines = []
            for x, peak in enumerate(self._peaks(0, total, ow)):
                hgt = (peak - DB_BOTTOM) / (DB_TOP - DB_BOTTOM) * (oh - 4)
                if hgt > 0:
                    lines.append((x, oh, x, oh - hgt))
            self._overview_cache = (cache_key, lines)
        for line in self._overview_cache[1]:
            ov.create_line(*line, fill=OVERVIEW_WAVE)
        if visible < total:
            ov.create_rectangle(0, 0, t0 * osx, oh, fill=BG, stipple="gray50", width=0)
            ov.create_rectangle(t1 * osx, 0, ow, oh, fill=BG, stipple="gray50", width=0)
            round_rect(ov, max(2, t0 * osx), 2, min(ow - 2, t1 * osx), oh - 2, 6, outline=VIEWPORT, fill="", width=2)
        self._round(ov, ow, oh, BORDER, radius=10)

        self.draw_result()
        self._draw_playhead()
        removed = sum(e - s for s, e in self.cuts)
        final = total if self.mode.get() in ("disable", "mute") else total - removed
        if self.mode.get() == "gap":
            final = total
        self.stat_labels["Cortes"].config(text=str(len(self.cuts)))
        self.stat_labels["Original"].config(text=fmt_time(total, decimals=False))
        self.stat_labels["Final"].config(text=fmt_time(final, decimals=False))
        self.stat_labels["Removido"].config(text=f"{removed / total * 100 if total else 0:.0f}%")

    def show_xfade_demo(self, seconds=3.0):
        """Mostra o exemplo do crossfade na faixa da timeline por alguns segundos."""
        self._demo_until = time.monotonic() + seconds
        if self._demo_job:
            self.root.after_cancel(self._demo_job)
        self._demo_job = self.root.after(int(seconds * 1000) + 50, self.draw_result)
        self.draw_result()

    def draw_xfade_demo(self, c):
        """Dois clipes de exemplo numa janela de 2 s mostrando como fica a junção."""
        c.delete("all")
        w, h = max(60, c.winfo_width()), max(40, c.winfo_height())
        kind = self.xfade.get()
        try:
            ms = max(0.0, float(self.xfade_ms.get().replace(",", ".")))
        except ValueError:
            ms = 0.0
        c.create_rectangle(0, 0, w, h, fill=G("#101010"), width=0)
        x0, x1 = 10, w - 10
        scale = (x1 - x0) / 2.0               # 2 segundos de timeline
        cut = x0 + scale * 1.0
        hw = min(scale * 0.9, ms / 2000 * scale) if kind != "none" else 0
        c.create_text(x0, 9, text="EXEMPLO", anchor="w", fill=MUTED, font=(FONT, 7, "bold"))
        rows = [("V1", VIDEO_CLIP, "video"), ("A1", AUDIO_CLIP, "audio")]
        gap, top = 3, 19
        row_h = (h - top - 6 - gap) / 2
        for r, (name, color, which) in enumerate(rows):
            y1 = top + r * (row_h + gap)
            y2 = y1 + row_h
            fade = kind == "both" or (kind == "audio" and which == "audio")
            h_px = hw if fade else 0
            round_rect(c, x0, y1, cut - 1 + (0 if fade else 0), y2, 5, fill=color, outline=_mix(color, G("#ffffff"), 0.15))
            round_rect(c, cut + 1, y1, x1, y2, 5, fill=color, outline=_mix(color, G("#ffffff"), 0.15))
            c.create_text(x0 + 8, (y1 + y2) / 2, text=f"{name} · Clipe A", anchor="w", fill="white", font=(FONT, 8, "bold"))
            c.create_text(x1 - 8, (y1 + y2) / 2, text=f"Clipe B · {name}", anchor="e", fill="white", font=(FONT, 8, "bold"))
            if h_px >= 1:
                draw_crossfade(c, cut - max(7, h_px), cut + max(7, h_px), y1, y2, color)
        if hw >= 1:
            label = f"Crossfade de {ms:.0f} ms" + (" (só áudio)" if kind == "audio" else " (áudio e vídeo)")
        else:
            label = "Corte seco — sem transição"
        c.create_line(cut, top - 2, cut, h - 4, fill="#ff3b30", width=2)
        c.create_polygon(cut - 4, top - 6, cut + 4, top - 6, cut, top - 1, fill="#ff3b30", outline="#ff3b30")
        c.create_text(w / 2, 9, text=label, fill=TEXT, font=(FONT, 8, "bold"))
        self._round(c, w, h, BORDER, radius=10)

    def draw_result(self):
        """Prévia da timeline final no estilo do DaVinci: clipes como blocos arredondados."""
        rc = self.result
        rc.delete("all")
        w, h = max(20, rc.winfo_width()), max(20, rc.winfo_height())
        if not self.levels or time.monotonic() < self._demo_until:
            self.draw_xfade_demo(rc)
            return
        mode, total = self.mode.get(), self.info.duration
        clips, pos = [], 0.0
        for s, e, active in engine.keep_segments(self.cuts, total):
            if mode == "gap":
                if active:
                    clips.append((s, e - s, True, True))
                continue
            if not active and mode == "remove":
                continue
            clips.append((pos, e - s, active or mode == "mute", active))
            pos += e - s
        length = total if mode == "gap" else max(pos, 1e-6)
        fade_kinds = ()
        if mode == "remove" and self.fmt.get() == "xml":
            fade_kinds = {"none": (), "audio": ("audio",), "both": ("audio", "video")}[self.xfade.get()]
        try:
            half = float(self.xfade_ms.get().replace(",", ".")) / 2000
        except ValueError:
            half = 0.0
        scale = (w - 16) / length
        rows = [(VIDEO_CLIP, 0), (AUDIO_CLIP, 1)] if self.info.has_video else [(AUDIO_CLIP, 1)]
        row_h = (h - 12 - 3 * (len(rows) - 1)) / len(rows)
        for r, (color, which) in enumerate(rows):
            y1 = 6 + r * (row_h + 3)
            y2 = y1 + row_h
            for n, (start, dur, video_on, audio_on) in enumerate(clips, start=1):
                on = video_on if which == 0 else audio_on
                fill = color if on else _mix(color, PANEL, 0.7)
                x1, x2 = 8 + start * scale + 1, 8 + (start + dur) * scale - 1
                if x2 - x1 >= 8:
                    round_rect(rc, x1, y1, x2, y2, 5, fill=fill, outline=_mix(fill, G("#ffffff"), 0.15))
                else:
                    rc.create_rectangle(x1, y1, max(x1 + 1, x2), y2, fill=fill, width=0)
                if x2 - x1 > 48:
                    rc.create_text(x1 + 6, (y1 + y2) / 2, text=f"C{n:03d}", anchor="w",
                                   fill="white" if on else MUTED, font=(FONT, 8, "bold"))
            if fade_kinds and ("video" if which == 0 else "audio") in fade_kinds:
                for start, dur, *_ in clips[1:]:
                    cx = 8 + start * scale
                    hw = max(7.0, half * scale)
                    draw_crossfade(rc, cx - hw, cx + hw, y1, y2, color)
        self._round(rc, w, h, BORDER, radius=10)

    @staticmethod
    def _round(c, w, h, outline, radius=14, mask=BG):
        """Arredonda os cantos de um Canvas desenhado (máscara com a cor do fundo + contorno)."""
        mask_corners(c, w, h, radius, mask)
        round_rect(c, 0, 0, w - 1, h - 1, radius, outline=outline, fill="", width=1)

    def on_close(self):
        self.save_state()
        self.root.destroy()

    def save_state(self):
        """Para o que está rodando e guarda os ajustes (o Jrector chama ao sair)."""
        self.cancel = True
        self.player.stop()
        if hasattr(self, "premiere"):
            self.premiere.stop()
        p = self.params()
        self.cfg.update({
            "params": {k: getattr(p, k) for k in ("min_db", "max_db", *TIME_FIELDS)},
            "mode": self.mode.get(), "format": self.fmt.get(), "fps_audio": self.fps_audio.get(),
            "ffmpeg_dir": self.ffmpeg_dir.get(), "auto_threshold": self.auto_threshold.get(),
            "xfade": self.xfade.get(), "xfade_ms": self.xfade_ms.get(),
            "tab": self.current_tab, "rep_on": self.rep_on.get(), "link_follow": self.link_follow.get(),
            "link_pref": self.link_pref, "link_strict": self.link_strict,
            "fail_on": self.fail_on.get(), "fail_hes": self.fail_hes.get(), "fail_lowconf": self.fail_lowconf.get(),
            "fail_nospeech": self.fail_nospeech.get(), "rep_quality": self.rep_quality.get(),
            "link_backup": self.link_backup.get(),
            "rep_sim": int(self._rep_similarity() * 100), "rep_stutter": self.rep_stutter.get(),
        })
        save_config(self.cfg)


def main():
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    root = tk.Tk()
    root.dnd_ok = False
    if TkinterDnD:
        try:
            TkinterDnD.require(root)
            root.dnd_ok = True
        except (RuntimeError, tk.TclError):
            # ex.: pasta com caminho longo demais para o Windows carregar a DLL — segue sem arrastar e soltar
            pass
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
