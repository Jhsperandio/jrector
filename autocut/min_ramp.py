"""Jrector · SpeedRamp na coluna estreita.

Só chama a tela completa (host.ramp, autocut/ramp.py), que continua montada por baixo e faz o trabalho:
  - os chips carregam uma curva em host.ramp.load_curve (o editor completo fica igual, e o estado é salvo);
  - a força ajusta a curva do chip: 0,5 é exatamente o preset de fábrica do Ramp (curves.builtin_presets),
    0 é a reta (Linear) e 1 é a versão forte. Nas curvas Bezier as alças são interpoladas reta -> preset -> forte
    (na Suave, a forte é o preset "Forte" do Ramp); no Elástico a força é a amplitude (amp 0,2 … 1,8; 1,0 no meio);
    no Linear a força não muda nada;
  - "Aplicar no trecho" é host.ramp.apply(); a mensagem embaixo é o host.ramp.status (numa linha só).
Se a curva mudar no editor completo, a tela reconhece o chip/força quando dá (senão nenhum chip fica aceso).
"""
import tkinter as tk
from tkinter import font as tkfont

from . import curves, ui_min
from .app import ACCENT, BG, BORDER, FONT, MUTED, TEXT, Tooltip, round_rect, tr

LINEAR = (1 / 3, 1 / 3, 2 / 3, 2 / 3)
# chave, nome (tooltip), preset do Ramp que é a força 0,5, versão forte (força 1)
BEZIER = {"in": ("Entrada", (0.9, 0.0, 1.0, 1.0)),
          "inout": ("Suave", "Forte"),
          "out": ("Saída", (0.0, 0.0, 0.1, 1.0))}
CHIPS = (("linear", "Linear"), ("in", "Entrada"), ("inout", "Suave"), ("out", "Saída"), ("elastic", "Elástico"))
EL_LO, EL_HI = 0.2, 1.8   # amplitude do Elastic com força 0 e 1 (1,0 no meio = preset do Ramp)
NO_CLIP = "Selecione um clipe com dois ou mais keyframes"


def _handles(c):
    """(x1, y1, x2, y2) de uma curva Bezier de 2 pontos, como no CSS; None se não for desse tipo."""
    if c.mode != "bezier" or len(c.points) != 2:
        return None
    a, b = sorted(c.points, key=lambda p: p.x)
    if (a.x, a.y, b.x, b.y) != (0, 0, 1, 1):
        return None
    return a.hout[0], a.hout[1], 1 + b.hin[0], 1 + b.hin[1]


def _preset_handles():
    found = {name: _handles(c) for name, c in curves.builtin_presets()}
    out = {}
    for key, (mid, strong) in BEZIER.items():
        out[key] = (found.get(mid), found.get(strong) if isinstance(strong, str) else strong)
    return out


PRESETS = _preset_handles()


def _lerp(a, b, t):
    return tuple(x + (y - x) * t for x, y in zip(a, b))


def _bezier_at(key, s):
    mid, strong = PRESETS[key]
    return _lerp(LINEAR, mid, s / 0.5) if s <= 0.5 else _lerp(mid, strong, (s - 0.5) / 0.5)


def make_curve(key, s):
    """Curva do chip `key` com força s (0–1)."""
    if key == "linear":
        return dict(curves.builtin_presets())["Linear"].copy()
    if key == "elastic":
        return curves.Curve("elastic", direction="out", amp=round(EL_LO + (EL_HI - EL_LO) * s, 3), freq=3.0,
                            decay=6.0)
    return curves.bezier(*_bezier_at(key, s))


def classify(c):
    """(chip, força) que geram a curva c, ou (None, None) se ela foi feita à mão no editor completo."""
    if c.mode == "elastic" and c.direction == "out" and abs(c.freq - 3.0) < 1e-6 and abs(c.decay - 6.0) < 1e-6:
        return "elastic", min(1.0, max(0.0, (c.amp - EL_LO) / (EL_HI - EL_LO)))
    h = _handles(c)
    if h is None:
        return None, None
    if abs(h[0] - h[1]) < 0.02 and abs(h[2] - h[3]) < 0.02:
        return "linear", None
    best = None
    for key in BEZIER:
        if None in PRESETS[key]:
            continue
        for i in range(101):
            s = i / 100
            d = max(abs(x - y) for x, y in zip(h, _bezier_at(key, s)))
            if best is None or d < best[0]:
                best = (d, key, s)
    if best and best[0] < 0.02:
        return best[1], best[2]
    return None, None


def _clock(sec):
    sec = max(0, int(round(sec or 0)))
    h, m, s = sec // 3600, sec // 60 % 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _fit(widget, text, font, width):
    """corta o texto com … para caber em width px"""
    f = tkfont.Font(root=widget, font=font)
    if width <= 1 or f.measure(text) <= width:
        return text
    while text and f.measure(text + "…") > width:
        text = text[:-1]
    return text.rstrip() + "…"


class MinRamp:
    def __init__(self, parent, host):
        self.host, self.page = host, parent
        self.u = ui_min.unit(parent)
        self.key, self.strength = None, tk.DoubleVar(value=0.5)
        self._seen = None          # curva do Ramp que a tela já mostra (to_dict)
        self._job = self._tick_job = None
        self._msg = ""
        p = ui_min.px
        S = ui_min.SURFACE

        card = ui_min.Card(parent, fill=S, radius=16, padx=0, pady=0)
        card.pack(fill="x", padx=p(parent, 16), pady=(p(parent, 4), 0))
        f = card.inner

        # 1. trecho entre os keyframes onde está o cursor
        row = tk.Frame(f, bg=S)
        row.pack(fill="x")
        ui_min.glyph_label(row, "timer", S, fg=MUTED, size=11).pack(side="left", padx=(0, p(row, 6)))
        self.seg_name = tk.Label(row, text="", bg=S, fg=TEXT, font=(FONT, 10), padx=0)
        self.seg_time = tk.Label(row, text="", bg=S, fg=MUTED, font=(FONT, 10), anchor="w", width=1, padx=0)
        self.seg_name.pack(side="left")
        self.seg_time.pack(side="left", fill="x", expand=True)

        # 2. a curva
        self.graph = tk.Canvas(f, height=p(f, 170), bg=S, highlightthickness=0)
        self.graph.pack(fill="x", pady=(p(f, 10), 0))
        self.graph.bind("<Configure>", lambda e: self.draw())

        # 3. chips
        chips = tk.Frame(f, bg=S)
        chips.pack(pady=(p(f, 12), 0))
        self.chips = {}
        for i, (key, name) in enumerate(CHIPS):
            icon = make_curve(key, 0.5)
            c = ui_min.Chip(chips, name, lambda k=key: self.pick(k), draw_icon=lambda cv, *a, ic=icon: _icon(cv, ic, *a))
            c.pack(side="left", padx=(0 if i == 0 else p(f, 6), 0))
            self.chips[key] = c

        # 4. força
        sl = ui_min.icon_slider(f, self.strength, 0.0, 1.0, 0.05, "gauge", "", S, left_tip="Força")
        sl.pack(fill="x", pady=(p(f, 14), p(f, 2)))
        self.strength.trace_add("write", lambda *_: self._strength_moved())

        # 5. aplicar
        # (embaixo, como em todas as telas: o recado logo acima do botão)
        self.btn = ui_min.PillButton(parent, "Aplicar no trecho", self.apply, glyph="ramp", primary=True)
        self.btn.pack(side="bottom", fill="x", padx=p(parent, 16), pady=(p(parent, 8), p(parent, 16)))
        self.status = tk.Label(parent, text="", bg=BG, fg=MUTED, font=(FONT, 9), anchor="w", width=1)
        self.status.pack(side="bottom", fill="x", padx=p(parent, 18))
        self.status.bind("<Configure>", lambda e: self._show_msg())
        self.status_tip = Tooltip(self.status, "")

        self.host.ramp.status.trace_add("write", lambda *_: self._ramp_status())
        self.sync()

    # ---------- estado ----------
    def sync(self):
        """reflete a curva e o trecho do Ramp (chamado ao abrir e a cada meio segundo enquanto aparece)"""
        ramp = self.host.ramp
        now = ramp.curve.to_dict()
        if now != self._seen:
            self._seen = now
            key, s = classify(ramp.curve)
            self.key = key
            if s is not None and abs(self.strength.get() - s) > 1e-6:
                self._quiet = True
                self.strength.set(round(s, 2))
                self._quiet = False
            for k, chip in self.chips.items():
                chip.set_on(k == key)
            self.draw()
        self._segment()
        busy = not getattr(ramp.btn_apply, "enabled", True)
        if self.btn.enabled == busy:
            self.btn.set_enabled(not busy)

    def _segment(self):
        seg = getattr(self.host.ramp, "segment", None)   # {index, count, start, end} se o editor informar
        name = when = ""
        if seg:
            name = f"Trecho {seg['index']} de {seg['count']}"
            when = f" · {_clock(seg['start'])} → {_clock(seg['end'])}"
        else:
            state = getattr(self.host.cut, "link_state", None) or {}
            sel = [c for c in state.get("clips") or [] if c.get("selected")]
            sel.sort(key=lambda c: c.get("kind") != "video")
            if sel:
                c = sel[0]
                name = _fit(self.seg_name, c.get("name") or tr("Clipe"), (FONT, 10), 150 * self.u)
                when = f" · {_clock(c.get('start'))} → {_clock(c.get('end'))}"
        size = 10 if name else 9
        if not name:
            self.seg_name.pack_forget()
            when = tr(NO_CLIP)
        elif not self.seg_name.winfo_ismapped():
            self.seg_name.pack(side="left", before=self.seg_time)
        if self.seg_name.cget("text") != name:
            self.seg_name.config(text=name)
        if self.seg_time.cget("text") != when:
            self.seg_time.config(text=when, font=(FONT, size))

    def on_show(self):
        self.sync()
        if self._tick_job is None:
            self._tick()

    def _tick(self):
        if not self.page.winfo_ismapped():
            self._tick_job = None
            return
        self.sync()
        self._tick_job = self.page.after(500, self._tick)

    # ---------- curva ----------
    def pick(self, key):
        self.key = key
        for k, chip in self.chips.items():
            chip.set_on(k == key)
        self._load()

    _quiet = False

    def _strength_moved(self):
        if self._quiet or self.key in (None, "linear"):
            return
        if self._job:
            self.page.after_cancel(self._job)
        self._job = self.page.after(60, self._load)   # arrastar não grava o ramp.json a cada pixel

    def _load(self):
        self._job = None
        if self.key is None:
            return
        ramp = self.host.ramp
        ramp.load_curve(make_curve(self.key, self.strength.get()))
        self._seen = ramp.curve.to_dict()
        self.draw()

    def draw(self):
        c = self.graph
        c.delete("all")
        w, h = c.winfo_width(), c.winfo_height()
        if w < 20:
            return
        u = self.u
        round_rect(c, 0, 0, w, h, 12 * u, fill=ui_min.BLOCK, outline=ui_min.BLOCK)
        ys = self.host.ramp.lut
        lo, hi = min(0.0, min(ys)), max(1.0, max(ys))
        mx, my = 22 * u, 24 * u
        sx = lambda t: mx + t * (w - 2 * mx)
        sy = lambda y: h - my - (y - lo) / (hi - lo) * (h - 2 * my)
        c.create_line(sx(0), sy(0), sx(1), sy(0), fill=BORDER, width=max(1, int(u)))
        c.create_line(sx(0), sy(1), sx(1), sy(1), fill=BORDER, width=max(1, int(u)), dash=(4, 4))
        n = len(ys) - 1
        step = max(1, n // 150)
        pts = []
        for i in list(range(0, n, step)) + [n]:
            pts += [sx(i / n), sy(ys[i])]
        c.create_line(*pts, fill=ACCENT, width=3 * u, capstyle="round", joinstyle="round")
        r = 5 * u
        for x, y in ((sx(0), sy(0)), (sx(1), sy(1))):
            c.create_oval(x - r, y - r, x + r, y + r, fill=ACCENT, outline=ACCENT)

    # ---------- aplicar ----------
    def apply(self):
        if not getattr(self.host.cut, "link_state", None):
            self._set_msg("Nenhum editor conectado. Abra o Premiere.")
            return
        self.host.ramp.apply()

    def _ramp_status(self):
        self._set_msg(self.host.ramp.status.get())
        self.sync()

    def _set_msg(self, text):
        self._msg = tr(text)
        self.status_tip.text = self._msg
        self._show_msg()

    def _show_msg(self):
        width = self.status.winfo_width()
        text = self._msg if width <= 1 else _fit(self.status, self._msg, (FONT, 9), width - 4)
        if self.status.cget("text") != text:
            self.status.config(text=text)


def _icon(canvas, curve, x0, y0, x1, y1, color):
    """mini curva do chip"""
    ys = curves.sample(curve, 40)
    lo, hi = min(0.0, min(ys)), max(1.0, max(ys))
    pts = []
    for i, y in enumerate(ys):
        pts += [x0 + i / 40 * (x1 - x0), y1 - (y - lo) / (hi - lo) * (y1 - y0)]
    canvas.create_line(*pts, fill=color, width=2 * canvas.u, capstyle="round", joinstyle="round")
