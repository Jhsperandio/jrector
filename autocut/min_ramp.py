"""Jrector · SpeedRamp na coluna estreita.

Só chama a tela completa (host.ramp, autocut/ramp.py), que continua montada por baixo e faz o trabalho:
  - os chips carregam uma curva em host.ramp.load_curve (o editor completo fica igual, e o estado é salvo);
  - a força ajusta a curva do chip: 0,5 é exatamente o preset de fábrica do Ramp (curves.builtin_presets),
    0 é a reta (Linear) e 1 é a versão forte. Nas curvas Bezier as alças são interpoladas reta -> preset -> forte
    (na Suave, a forte é o preset "Forte" do Ramp); no Elástico a força é a amplitude (amp 0,2 … 1,8; 1,0 no meio);
    no Linear a força não muda nada;
  - "Aplicar no trecho" é host.ramp.apply(); a mensagem embaixo é o host.ramp.status (numa linha só).
Se a curva mudar no editor completo, a tela reconhece o chip/força quando dá (senão nenhum chip fica aceso).

Edição à mão: nas curvas Bezier de 2 pontos (todos os chips menos o Elástico) as duas alças aparecem na caixa e dá
para arrastá-las (x preso em 0–1, y pode passar do topo/da base até a borda da caixa). Se a curva arrastada não for
mais a de um chip, ela vira "sua curva": a força passa a 100% e, puxando para a esquerda, as alças vão em direção à
reta (0% = Linear). Curvas com mais pontos (feitas no editor completo) e o Elástico não têm alças aqui.
"""
import time
import tkinter as tk
from tkinter import font as tkfont

from . import curves, ui_min
from .app import ACCENT, BG, BORDER, FONT, MUTED, Tooltip, _aa_put, aa_circle, round_rect, tr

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
        self.base = None           # alças da "sua curva" (força 100%)
        self._drag = self._hover = self._preview = self._dframe = None
        p = ui_min.px
        pad = p(parent, 16)
        outer = tk.Frame(parent, bg=BG)
        outer.pack(fill="both", expand=True, padx=pad, pady=(0, pad))
        # embaixo, fixo (como em todas as telas): o recado do Ramp e o botão principal azul
        self.btn = ui_min.PillButton(outer, "Aplicar no trecho", self.apply, glyph="ramp", primary=True)
        self.btn.pack(side="bottom", fill="x")
        self.status = tk.Label(outer, text="", bg=BG, fg=MUTED, font=(FONT, 9), anchor="w", width=1)
        self.status.pack(side="bottom", fill="x", pady=(p(parent, 6), p(parent, 6)))
        self.status.bind("<Configure>", lambda e: self._show_msg())
        self.status_tip = Tooltip(self.status, "")
        scroll = ui_min.ScrollArea(outer)
        scroll.pack(fill="both", expand=True)
        body = self.body = scroll.inner

        # 1. trecho entre os keyframes onde está o cursor (a linha cinza embaixo do título)
        row = tk.Frame(body, bg=BG)
        row.pack(fill="x")
        self.seg_name = tk.Label(row, text="", bg=BG, fg=MUTED, font=(FONT, 9), padx=0)
        self.seg_time = tk.Label(row, text="", bg=BG, fg=MUTED, font=(FONT, 9), anchor="w", width=1, padx=0)
        self.seg_name.pack(side="left")
        self.seg_time.pack(side="left", fill="x", expand=True)

        # 2. a curva (bloco arredondado; as alças se arrastam com o mouse)
        self.graph = tk.Canvas(body, height=p(body, 170), width=1, bg=BG, highlightthickness=0)
        self.graph.pack(fill="x", pady=(p(body, 10), p(body, 8)))
        self.graph.bind("<Configure>", lambda e: self.draw())
        self.graph.bind("<Motion>", self._g_motion)
        self.graph.bind("<Leave>", lambda e: self._set_hover(None))
        self.graph.bind("<ButtonPress-1>", self._g_press)
        self.graph.bind("<B1-Motion>", self._g_drag)
        self.graph.bind("<ButtonRelease-1>", self._g_release)

        # 3. prévia do movimento: uma bolinha anda de um lado ao outro seguindo a curva (a apagada, em linha reta,
        # é a referência de velocidade constante); repete sozinha enquanto a tela está aberta
        self.motion = tk.Canvas(body, height=p(body, 46), width=1, bg=BG, highlightthickness=0)
        self.motion.pack(fill="x", pady=(0, p(body, 18)))
        self._anim_job, self._anim_t0 = None, 0.0

        # 4. CURVA: os chips (espalhados na largura do bloco) e a força
        g = ui_min.Group(body, "Curva").place()
        chips = g.row(pady=10)
        self.chips = {}
        for i, (key, name) in enumerate(CHIPS):
            icon = make_curve(key, 0.5)
            c = ui_min.Chip(chips, name, lambda k=key: self.pick(k), size=(54, 42),
                            draw_icon=lambda cv, *a, ic=icon: _icon(cv, ic, *a))
            c.grid(row=0, column=2 * i)
            if i:
                chips.columnconfigure(2 * i - 1, weight=1)
            self.chips[key] = c
        self.strength_label = g.value_row("Força")
        g.slider_row(self.strength, 0.0, 1.0, 0.05)
        self.strength.trace_add("write", lambda *_: self._strength_moved())
        self._paint_strength()

        self.host.ramp.status.trace_add("write", lambda *_: self._ramp_status())
        self.sync()

    # ---------- estado ----------
    def sync(self):
        """reflete a curva e o trecho do Ramp (chamado ao abrir e a cada meio segundo enquanto aparece)"""
        ramp = self.host.ramp
        now = ramp.curve.to_dict()
        if now != self._seen and self._drag is None:
            self._seen = now
            self._adopt(ramp.curve)
            self.draw()
        self._segment()
        busy = not getattr(ramp.btn_apply, "enabled", True)
        if self.btn.enabled == busy:
            self.btn.set_enabled(not busy)

    def _adopt(self, curve):
        """acende o chip da curva (e a força), ou trata como "sua curva" quando foi feita à mão"""
        key, s = classify(curve)
        h = _handles(curve)
        if key is None and h is not None:
            key, s, self.base = "custom", 1.0, h
        self.key = key
        if s is not None and abs(self.strength.get() - s) > 1e-6:
            self._quiet = True
            self.strength.set(round(s, 2))
            self._quiet = False
        for k, chip in self.chips.items():
            chip.set_on(k == key)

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
                name = _fit(self.seg_name, c.get("name") or tr("Clipe"), (FONT, 9), 170 * self.u)
                when = f" · {_clock(c.get('start'))} → {_clock(c.get('end'))}"
        if not name:
            self.seg_name.pack_forget()
            when = tr(NO_CLIP)
        elif not self.seg_name.winfo_ismapped():
            self.seg_name.pack(side="left", before=self.seg_time)
        if self.seg_name.cget("text") != name:
            self.seg_name.config(text=name)
        if self.seg_time.cget("text") != when:
            self.seg_time.config(text=when)

    def on_show(self):
        self.sync()
        if self._tick_job is None:
            self._tick()
        if self._anim_job is None:
            self._anim_t0 = time.monotonic()
            self._anim_job = self.page.after(100, self._animate)   # depois de a tela aparecer

    # ---------- prévia do movimento ----------
    MOVE, HOLD = 1.4, 0.6   # segundos andando e parada no fim, antes de recomeçar

    def _animate(self):
        if not self.page.winfo_ismapped():
            self._anim_job = None
            return
        cycle = self.MOVE + self.HOLD
        t = min(1.0, ((time.monotonic() - self._anim_t0) % cycle) / self.MOVE)
        self._paint_motion(t)
        self._anim_job = self.page.after(16, self._animate)

    def _value_at(self, t):
        ys = self._preview[1] if self._preview is not None else self.host.ramp.lut
        if not ys:
            return t
        x = t * (len(ys) - 1)
        i = min(int(x), len(ys) - 2)
        return ys[i] + (ys[i + 1] - ys[i]) * (x - i)

    def _paint_motion(self, t):
        c, u = self.motion, self.u
        c.delete("all")
        w, h = c.winfo_width(), c.winfo_height()
        if w < 40:
            return
        round_rect(c, 0, 0, w, h, 12 * u, fill=ui_min.BLOCK, outline=ui_min.BLOCK)
        pad, cy, r = 26 * u, h / 2, 7 * u
        x0, x1 = pad, w - pad
        c.create_line(x0, cy, x1, cy, fill=BORDER, width=max(1, int(2 * u)), capstyle="round")
        for x in (x0, x1):
            c.create_line(x, cy - 6 * u, x, cy + 6 * u, fill=BORDER, width=max(1, int(u)))
        lx = x0 + (x1 - x0) * t   # referência: velocidade constante
        aa_circle(c, lx, cy, r * 0.6, BORDER)
        y = self._value_at(t)
        bx = max(r, min(w - r, x0 + (x1 - x0) * y))   # o elástico passa do fim e volta
        aa_circle(c, bx, cy, r, ACCENT, "#ffffff", max(1, int(u)))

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

    def _paint_strength(self):
        self.strength_label.config(text=f"{self.strength.get() * 100:.0f}%")

    def _strength_moved(self):
        self._paint_strength()
        if self._quiet or self.key in (None, "linear"):
            return
        if self._job:
            self.page.after_cancel(self._job)
        self._job = self.page.after(60, self._load)   # arrastar não grava o ramp.json a cada pixel

    def _load(self):
        self._job = None
        if self.key is None:
            return
        if self.key == "custom":
            curve = curves.bezier(*_lerp(LINEAR, self.base, self.strength.get()))
        else:
            curve = make_curve(self.key, self.strength.get())
        self._push(curve)

    def _push(self, curve):
        ramp = self.host.ramp
        ramp.load_curve(curve)
        self._seen = ramp.curve.to_dict()
        if self._drag is None:
            self._preview = None
        self.draw()

    # ---------- alças (edição à mão) ----------
    def _cur_handles(self):
        if self._preview is not None:
            return self._preview[0]
        return _handles(self.host.ramp.curve)

    def _frame(self):
        """escala da caixa: tempo 0–1 na horizontal; na vertical cabem a curva e as alças"""
        if self._drag is not None and self._dframe:
            return self._dframe   # parada enquanto arrasta, senão a alça foge do mouse
        c, u = self.graph, self.u
        w, h = c.winfo_width(), c.winfo_height()
        ys = self._preview[1] if self._preview is not None else self.host.ramp.lut
        lo, hi = min(0.0, min(ys)), max(1.0, max(ys))
        hd = self._cur_handles()
        if hd:
            lo, hi = min(lo, hd[1], hd[3]), max(hi, hd[1], hd[3])
        mx, my = 22 * u, 24 * u
        sx = lambda t: mx + t * (w - 2 * mx)
        sy = lambda y: h - my - (y - lo) / (hi - lo) * (h - 2 * my)
        ux = lambda x: (x - mx) / (w - 2 * mx)
        uy = lambda y: lo + (h - my - y) / (h - 2 * my) * (hi - lo)
        return sx, sy, ux, uy

    def _hit(self, ex, ey):
        hd = self._cur_handles()
        if not hd:
            return None
        sx, sy, _, _ = self._frame()
        best = None
        for i, (x, y) in enumerate(((hd[0], hd[1]), (hd[2], hd[3]))):
            d = (sx(x) - ex) ** 2 + (sy(y) - ey) ** 2
            if d <= (11 * self.u) ** 2 and (best is None or d < best[0]):
                best = (d, i)
        return best[1] if best else None

    def _set_hover(self, i):
        if self._drag is not None:
            return
        if i != self._hover:
            self._hover = i
            self.graph.config(cursor="fleur" if i is not None else "")
            self.draw()

    def _g_motion(self, e):
        self._set_hover(self._hit(e.x, e.y))

    def _g_press(self, e):
        i = self._hit(e.x, e.y)
        if i is None:
            return
        self._dframe = self._frame()
        sx, sy, _, _ = self._dframe
        hd = self._cur_handles()
        self._grab = (sx(hd[2 * i]) - e.x, sy(hd[2 * i + 1]) - e.y)   # pega a alça de onde clicou, sem pular
        self._drag, self._hover, self._moved = i, i, False
        self._preview = (hd, self.host.ramp.lut)
        self.draw()

    def _g_drag(self, e):
        if self._drag is None:
            return
        _, _, ux, uy = self._dframe
        r = 7 * self.u
        ex, ey = e.x + self._grab[0], e.y + self._grab[1]
        x = min(1.0, max(0.0, ux(ex)))
        y = min(uy(r), max(uy(self.graph.winfo_height() - r), uy(ey)))   # dentro da caixa
        hd = list(self._cur_handles())
        hd[2 * self._drag], hd[2 * self._drag + 1] = round(x, 4), round(y, 4)
        hd = tuple(hd)
        self._moved = True
        self._preview = (hd, curves.sample(curves.bezier(*hd), 150))
        self.draw()
        if self._job:
            self.page.after_cancel(self._job)
        self._job = self.page.after(60, lambda: self._drag_push(hd))   # o Ramp (e o ramp.json) a cada 60 ms

    def _drag_push(self, hd):
        self._job = None
        self._push(curves.bezier(*hd))

    def _g_release(self, e):
        if self._drag is None:
            return
        if self._job:
            self.page.after_cancel(self._job)
            self._job = None
        hd = self._preview[0] if self._preview is not None else None
        moved = hd is not None and self._moved
        self._drag = self._dframe = None
        if moved:
            self._push(curves.bezier(*hd))
            self._adopt(self.host.ramp.curve)
        self._preview = None
        self._hover = -1
        self._set_hover(self._hit(e.x, e.y))

    def draw(self):
        c = self.graph
        c.delete("all")
        w, h = c.winfo_width(), c.winfo_height()
        if w < 20:
            return
        try:
            self._draw_smooth(c, w, h)
        except Exception:
            c.delete("all")
            self._draw_plain(c, w, h)

    def _draw_smooth(self, c, w, h):
        """O gráfico desenhado com o Pillow 3x maior e reduzido: o Canvas do Tk não suaviza a curva e as bolinhas."""
        from PIL import Image, ImageDraw, ImageTk
        k, u = 3, self.u

        def rgb(color):
            return tuple(v // 257 for v in c.winfo_rgb(color))

        def P(x, y):
            return (x * k, y * k)

        def dot(x, y, r, fill):
            d.ellipse((x * k - r * k, y * k - r * k, x * k + r * k, y * k + r * k), fill=rgb(fill))

        im = Image.new("RGB", (w * k, h * k), rgb(c.cget("bg")))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle((0, 0, w * k - 1, h * k - 1), radius=12 * u * k, fill=rgb(ui_min.BLOCK))
        ys = self._preview[1] if self._preview is not None else self.host.ramp.lut
        sx, sy, _, _ = self._frame()
        hd = self._cur_handles()
        lw = max(1, int(u)) * k
        d.line([P(sx(0), sy(0)), P(sx(1), sy(0))], fill=rgb(BORDER), width=lw)
        x, y, dash = sx(0), sy(1), 4 * max(1, int(u))
        while x < sx(1):
            d.line([P(x, y), P(min(x + dash, sx(1)), y)], fill=rgb(BORDER), width=lw)
            x += 2 * dash
        n = len(ys) - 1
        step = max(1, n // 300)
        pts = [P(sx(i / n), sy(ys[i])) for i in list(range(0, n, step)) + [n]]
        d.line(pts, fill=rgb(ACCENT), width=int(3 * u * k), joint="curve")
        if hd:
            for i, (ax, ay) in enumerate(((0, 0), (1, 1))):
                d.line([P(sx(ax), sy(ay)), P(sx(hd[2 * i]), sy(hd[2 * i + 1]))], fill=rgb(MUTED), width=lw)
        for x, y in ((sx(0), sy(0)), (sx(1), sy(1))):
            dot(x, y, 5 * u, ACCENT)
        if hd:
            for i in range(2):
                hx, hy = sx(hd[2 * i]), sy(hd[2 * i + 1])
                r = (8 if i in (self._hover, self._drag) else 6) * u
                dot(hx, hy, r, ACCENT)
                dot(hx, hy, r - 2 * u, ui_min.BLOCK)
        self._graph_img = ImageTk.PhotoImage(im.resize((w, h), Image.LANCZOS), master=c)
        c.create_image(0, 0, image=self._graph_img, anchor="nw")

    def _draw_plain(self, c, w, h):
        u = self.u
        round_rect(c, 0, 0, w, h, 12 * u, fill=ui_min.BLOCK, outline=ui_min.BLOCK)
        ys = self._preview[1] if self._preview is not None else self.host.ramp.lut
        sx, sy, _, _ = self._frame()
        hd = self._cur_handles()
        c.create_line(sx(0), sy(0), sx(1), sy(0), fill=BORDER, width=max(1, int(u)))
        c.create_line(sx(0), sy(1), sx(1), sy(1), fill=BORDER, width=max(1, int(u)), dash=(4, 4))
        n = len(ys) - 1
        step = max(1, n // 150)
        pts = []
        for i in list(range(0, n, step)) + [n]:
            pts += [sx(i / n), sy(ys[i])]
        c.create_line(*pts, fill=ACCENT, width=3 * u, capstyle="round", joinstyle="round")
        if hd:
            for i, (ax, ay) in enumerate(((0, 0), (1, 1))):
                c.create_line(sx(ax), sy(ay), sx(hd[2 * i]), sy(hd[2 * i + 1]), fill=MUTED, width=max(1, int(u)))
        r = 5 * u
        for x, y in ((sx(0), sy(0)), (sx(1), sy(1))):
            c.create_oval(x - r, y - r, x + r, y + r, fill=ACCENT, outline=ACCENT)
        if hd:
            for i in range(2):
                hx, hy = sx(hd[2 * i]), sy(hd[2 * i + 1])
                r = (8 if i in (self._hover, self._drag) else 6) * u
                c.create_oval(hx - r, hy - r, hx + r, hy + r, fill=ui_min.BLOCK, outline=ACCENT, width=2 * u)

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
    try:   # suavizada: desenhada 4x maior com o Pillow e reduzida, por cima do chip (fundo transparente)
        from PIL import Image, ImageDraw, ImageTk
        k, pad = 4, 3 * canvas.u
        X0, Y0 = int(x0 - pad), int(y0 - pad)
        W, H = int(x1 + pad) + 1 - X0, int(y1 + pad) + 1 - Y0
        rgb = tuple(v // 257 for v in canvas.winfo_rgb(color))
        im = Image.new("RGBA", (W * k, H * k), rgb + (0,))
        xy = [((pts[i] - X0) * k, (pts[i + 1] - Y0) * k) for i in range(0, len(pts), 2)]
        ImageDraw.Draw(im).line(xy, fill=rgb + (255,), width=int(2 * canvas.u * k), joint="curve")
        _aa_put(canvas, X0, Y0, ImageTk.PhotoImage(im.resize((W, H), Image.LANCZOS), master=canvas), None)
        return
    except Exception:
        pass
    canvas.create_line(*pts, fill=color, width=2 * canvas.u, capstyle="round", joinstyle="round")
