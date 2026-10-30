"""Jrector · SpeedRamp: editor de curva (estilo Easify) que aplica a curva entre os keyframes do Premiere.

O Premiere não deixa o script mexer nas alças Bezier dos keyframes, e um preset com keyframes guarda os valores
de quando foi salvo. Então a curva é "assada": entre cada par de keyframes do clipe, um keyframe por frame com
o valor que a curva manda, sempre partindo dos valores originais daquele clipe.
"""
import json
import math
import os
import threading
import time
import tkinter as tk
from tkinter import simpledialog

from . import curves
from .app import (G, ON_FG, TStringVar, tr, ACCENT, ACCENT_HOVER, TAB_ON, TAB_ON_HOVER, BG, BORDER, CARD, CONFIG_DIR, FONT, MUTED, PANEL, TEXT, RoundFrame, Slider,
                  ResizeGrip, Tooltip, info_icon, make_button)

STATE_FILE = os.path.join(CONFIG_DIR, "ramp.json")
CURVE_COLOR = "#1fa1e8"
HANDLE = "#2bd94f"
AXIS = "#b8620e"
MODES = [("bezier", "Bezier"), ("back", "Back"), ("elastic", "Elastic"), ("bounce", "Bounce")]
DIRS = [("in", "In"), ("inout", "InOut"), ("out", "Out")]


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


class Ramp:
    def __init__(self, root, parent, host):
        self.root, self.parent, self.host = root, parent, host
        st = load_state()
        self.user_presets = st.get("presets", [])           # [{name, curve}]
        self.originals = st.get("originals", {})            # keyframes de antes da curva, por propriedade
        self.baked = st.get("baked", {})
        self.curve = curves.Curve.from_dict(st["curve"]) if st.get("curve") else curves.bezier(0.42, 0, 0.58, 1)
        self.lut = curves.sample(self.curve)
        self._drag = None
        self._anim_t0 = time.monotonic()
        self.status = TStringVar(value="Selecione um clipe com dois ou mais keyframes (Premiere, ou Fusion no DaVinci) e clique em Aplicar.")
        self.amp = tk.DoubleVar(value=self.curve.amp)
        self.freq = tk.DoubleVar(value=self.curve.freq)
        self.decay = tk.DoubleVar(value=self.curve.decay)
        self.bounces = tk.DoubleVar(value=self.curve.bounces)
        for var, attr in ((self.amp, "amp"), (self.freq, "freq"), (self.decay, "decay"), (self.bounces, "bounces")):
            var.trace_add("write", lambda *_, v=var, a=attr: self._param(a, v))
        self._build()
        self._sync_controls()
        self._animate()

    # ---------- interface ----------
    def _build(self):
        r = self.parent
        head = tk.Frame(r, bg=BG)
        head.pack(fill="x", padx=16, pady=(12, 4))
        tk.Label(head, text="Curva de keyframes", bg=BG, fg=TEXT, font=(FONT, 13, "bold")).pack(side="left")
        info_icon(head, "Aplica a curva entre cada par de keyframes do clipe selecionado, a partir dos valores "
                        "originais do clipe. Premiere: um keyframe por frame (qualquer propriedade). DaVinci: "
                        "animações da página Fusion, com alças Bezier de verdade. Aplicar outra curva ou Desfazer "
                        "volta sempre aos keyframes originais.", BG).pack(side="left", padx=6)

        # prévia: uma bolinha andando com a curva, e o rastro mostra a velocidade
        self.preview = tk.Canvas(r, height=46, bg=BG, highlightthickness=0)
        self.preview.pack(fill="x", padx=16, pady=(2, 0))
        ResizeGrip(r, self.preview, "ramp_preview", 46, 30, 160, BG).pack(fill="x", padx=16)

        box = RoundFrame(r, PANEL, radius=16, padx=10, pady=10, stretch=True)
        box.pack(fill="both", expand=True, padx=16, pady=(6, 0))
        f = box.inner
        bar = tk.Frame(f, bg=PANEL)
        bar.pack(fill="x")
        seg = RoundFrame(bar, CARD, radius=12, padx=3, pady=3, fill_x=False)
        seg.pack(side="left")
        self.mode_buttons = {}
        for key, label in MODES:
            b = make_button(seg.inner, label, lambda k=key: self.set_mode(k), small=True)
            b.pack(side="left", padx=1)
            self.mode_buttons[key] = b
        self.dir_seg = RoundFrame(bar, CARD, radius=12, padx=3, pady=3, fill_x=False)
        self.dir_buttons = {}
        for key, label in DIRS:
            b = make_button(self.dir_seg.inner, label, lambda k=key: self.set_direction(k), small=True)
            b.pack(side="left", padx=1)
            self.dir_buttons[key] = b
        make_button(bar, "↺", self.reset, small=True).pack(side="right")

        self.params = tk.Frame(f, bg=PANEL)
        self.params.pack(fill="x", pady=(6, 0))
        self.param_rows = {}
        for key, label, var, lo, hi, step in (("amp", "Força", self.amp, 0.0, 3.0, 0.05),
                                              ("freq", "Oscilações", self.freq, 0.5, 8.0, 0.1),
                                              ("decay", "Amortecer", self.decay, 1.0, 15.0, 0.1),
                                              ("bounces", "Quicadas", self.bounces, 1, 6, 1)):
            row = tk.Frame(self.params, bg=PANEL)
            tk.Label(row, text=label, bg=PANEL, fg=MUTED, font=(FONT, 9), width=10, anchor="w").pack(side="left")
            val = tk.Label(row, text="", bg=PANEL, fg=TEXT, font=(FONT, 9, "bold"), width=5, anchor="e")
            val.pack(side="right")
            Slider(row, var, lo, hi, step, PANEL, height=20).pack(side="left", fill="x", expand=True, padx=6)
            var.trace_add("write", lambda *_, v=var, w=val: w.config(text=f"{v.get():.2f}".rstrip("0").rstrip(".")))
            val.config(text=f"{var.get():.2f}".rstrip("0").rstrip("."))
            self.param_rows[key] = row

        self.graph = tk.Canvas(f, bg=G("#111111"), highlightthickness=0, height=300, cursor="crosshair")
        self.graph.pack(fill="both", expand=True, pady=(8, 0))
        self.graph.bind("<Configure>", lambda e: self.draw())
        self.graph.bind("<ButtonPress-1>", self._press)
        self.graph.bind("<B1-Motion>", self._move)
        self.graph.bind("<ButtonRelease-1>", lambda e: self._release())
        self.graph.bind("<Double-Button-1>", self._double)
        self.hint = tk.Label(f, text="Arraste as bolinhas verdes · Ctrl+clique na curva: novo ponto · "
                                     "duplo clique no ponto: remove", bg=PANEL, fg=G("#6a6a6a"), font=(FONT, 8), anchor="w")
        self.hint.pack(fill="x", pady=(4, 0))

        # presets
        pbox = RoundFrame(r, PANEL, radius=16, padx=12, pady=10)
        pbox.pack(fill="x", padx=16, pady=(8, 0))
        top = tk.Frame(pbox.inner, bg=PANEL)
        top.pack(fill="x")
        tk.Label(top, text="PRESETS", bg=PANEL, fg=MUTED, font=(FONT, 9, "bold")).pack(side="left")
        make_button(top, "+ Salvar curva", self.save_preset, small=True).pack(side="right")
        self.preset_box = tk.Frame(pbox.inner, bg=PANEL)
        self.preset_box.pack(fill="x", pady=(6, 0))
        self._render_presets()

        foot = tk.Frame(r, bg=BG)
        foot.pack(fill="x", padx=16, pady=(8, 12))
        tk.Label(foot, textvariable=self.status, bg=BG, fg=MUTED, font=(FONT, 9), anchor="w", justify="left",
                 wraplength=580).pack(fill="x", pady=(0, 6))
        acts = tk.Frame(foot, bg=BG)
        acts.pack(fill="x")
        self.btn_apply = make_button(acts, "Aplicar no clipe selecionado", self.apply, primary=True)
        self.btn_apply.pack(side="right")
        self.btn_undo = make_button(acts, "Desfazer curva", self.undo)
        self.btn_undo.pack(side="right", padx=8)

    def _render_presets(self):
        for child in self.preset_box.winfo_children():
            child.destroy()
        items = [(name, c, False) for name, c in curves.builtin_presets()]
        items += [(p["name"], curves.Curve.from_dict(p["curve"]), True) for p in self.user_presets]
        cols = 5
        for i, (name, c, user) in enumerate(items):
            cell = tk.Frame(self.preset_box, bg=CARD, cursor="hand2")
            cell.grid(row=i // cols, column=i % cols, padx=2, pady=2, sticky="ew")
            self.preset_box.columnconfigure(i % cols, weight=1, uniform="p")
            thumb = tk.Canvas(cell, width=34, height=24, bg=CARD, highlightthickness=0)
            thumb.pack(side="left", padx=(4, 2), pady=3)
            ys = curves.sample(c, 30)
            lo, hi = min(0, min(ys)), max(1, max(ys))
            pts = []
            for k, y in enumerate(ys):
                pts += [3 + k / 30 * 28, 21 - (y - lo) / (hi - lo) * 18]
            thumb.create_line(*pts, fill=CURVE_COLOR, width=2, smooth=True)
            lab = tk.Label(cell, text=name, bg=CARD, fg=TEXT, font=(FONT, 8), anchor="w")
            lab.pack(side="left", fill="x", expand=True)
            for w in (cell, thumb, lab):
                w.bind("<Button-1>", lambda e, c=c: self.load_curve(c))
                if user:
                    w.bind("<Button-3>", lambda e, n=name: self.delete_preset(n))
            if user:
                Tooltip(lab, "Clique: usar · botão direito: apagar")

    # ---------- estado da curva ----------
    def _changed(self):
        self.lut = curves.sample(self.curve)
        self.draw()
        self._save()

    def _param(self, attr, var):
        try:
            v = var.get()
        except tk.TclError:
            return
        setattr(self.curve, attr, int(round(v)) if attr == "bounces" else v)
        if self.curve.mode != "bezier":
            self._changed()

    def set_mode(self, mode):
        if mode == self.curve.mode:
            return
        if mode == "bezier":
            self.curve = curves.bezier(0.42, 0, 0.58, 1)
        else:
            keep = self.curve
            self.curve = curves.Curve(mode, direction=keep.direction if keep.mode != "bezier" else "out",
                                      amp=self.amp.get(), freq=self.freq.get(), decay=self.decay.get(),
                                      bounces=int(self.bounces.get()))
        self._sync_controls()
        self._changed()

    def set_direction(self, d):
        self.curve.direction = d
        self._sync_controls()
        self._changed()

    def load_curve(self, c):
        self.curve = c.copy()
        for var, attr in ((self.amp, "amp"), (self.freq, "freq"), (self.decay, "decay"), (self.bounces, "bounces")):
            var.set(getattr(self.curve, attr))
        self._sync_controls()
        self._changed()

    def reset(self):
        self.load_curve(curves.bezier(0.42, 0, 0.58, 1) if self.curve.mode == "bezier"
                        else curves.Curve(self.curve.mode, direction=self.curve.direction))

    def _sync_controls(self):
        m = self.curve.mode
        for k, b in self.mode_buttons.items():
            on = k == m
            b.set_colors(TAB_ON if on else CARD, ON_FG if on else MUTED, hover=TAB_ON_HOVER if on else BORDER)
        if m == "bezier":
            self.dir_seg.pack_forget()
        else:
            self.dir_seg.pack(side="left", padx=10)
            for k, b in self.dir_buttons.items():
                on = k == self.curve.direction
                b.set_colors(CURVE_COLOR if on else CARD, "white" if on else MUTED, hover=BORDER)
        show = {"back": ("amp",), "elastic": ("amp", "freq", "decay"), "bounce": ("bounces",)}.get(m, ())
        for k, row in self.param_rows.items():
            row.pack_forget()
            if k in show:
                row.pack(fill="x")
        if hasattr(self, "hint"):
            self.hint.config(text="Arraste as bolinhas verdes · Ctrl+clique na curva: novo ponto · duplo clique no "
                                  "ponto: remove" if m == "bezier" else "Ajuste com os controles acima")

    # ---------- desenho ----------
    def _frame(self):
        c = self.graph
        w, h = max(100, c.winfo_width()), max(100, c.winfo_height())
        ys = self.lut
        lo, hi = min(0.0, min(ys)), max(1.0, max(ys))
        if self.curve.mode == "bezier":
            for p in self.curve.points:
                lo = min(lo, p.y + p.hin[1], p.y + p.hout[1])
                hi = max(hi, p.y + p.hin[1], p.y + p.hout[1])
        pad = (hi - lo) * 0.12 + 0.05
        lo, hi = lo - pad, hi + pad
        mx = 46
        sx = lambda u: mx + u * (w - 2 * mx)
        sy = lambda y: h - 14 - (y - lo) / (hi - lo) * (h - 28)
        ux = lambda x: (x - mx) / (w - 2 * mx)
        uy = lambda y: lo + (h - 14 - y) / (h - 28) * (hi - lo)
        return sx, sy, ux, uy

    def draw(self):
        c = self.graph
        c.delete("all")
        sx, sy, _, _ = self._frame()
        w, h = c.winfo_width(), c.winfo_height()
        for k in range(0, 11):
            x = sx(k / 10)
            c.create_line(x, 0, x, h, fill=G("#1c1c1c"))
        for k in range(-10, 21):
            y = sy(k / 10)
            if 0 <= y <= h:
                c.create_line(0, y, w, y, fill=G("#1c1c1c"))
        c.create_line(sx(0), sy(0), sx(1), sy(0), fill=AXIS, width=2)
        c.create_line(sx(0), sy(0), sx(0), sy(1), fill=AXIS, width=2)
        c.create_line(sx(0), sy(1), sx(1), sy(1), fill="#3a3216", dash=(3, 3))
        # velocidade (suave, ao fundo)
        sp = curves.speed(self.lut)
        top = max(1e-6, max(abs(v) for v in sp))
        pts = []
        for i in range(0, len(sp), 4):
            pts += [sx(i / (len(sp) - 1)), sy(sp[i] / top)]
        c.create_line(*pts, fill="#2c4a63", width=2, smooth=True)
        pts = []
        n = len(self.lut) - 1
        for i in range(0, n + 1, 2):
            pts += [sx(i / n), sy(self.lut[i])]
        c.create_line(*pts, fill=CURVE_COLOR, width=3, smooth=True, capstyle="round")
        if self.curve.mode == "bezier":
            for p in self.curve.points:
                px, py = sx(p.x), sy(p.y)
                for hd in (p.hin, p.hout):
                    if hd == (0.0, 0.0) or hd == (0, 0):
                        continue
                    hx, hy = sx(p.x + hd[0]), sy(p.y + hd[1])
                    c.create_line(px, py, hx, hy, fill="#1f8f3a", width=2)
                    c.create_oval(hx - 6, hy - 6, hx + 6, hy + 6, fill=HANDLE, outline=HANDLE)
                end = p.x in (0, 1)
                c.create_oval(px - 6, py - 6, px + 6, py + 6, fill=AXIS if end else CURVE_COLOR,
                              outline=HANDLE if not end else "#e07a1f", width=2)
        top_speed = top / 1.0
        c.create_text(w - 10, 12, text=f"×{top_speed:.1f}", anchor="ne", fill="#9a5a15", font=(FONT, 9))

    def _animate(self):
        """bolinha andando na velocidade da curva + rastro (pontos mais espaçados = mais rápido)"""
        c = self.preview
        try:
            w, cy = c.winfo_width(), c.winfo_height() // 2
        except tk.TclError:
            return
        c.delete("all")
        if w > 20:
            cycle = 1.4
            t = (time.monotonic() - self._anim_t0) % (cycle + 0.6)
            u = min(1.0, t / cycle)
            x0, x1 = 24, w - 24
            ys = self.lut
            n = len(ys) - 1
            for k in range(0, 25):
                y = ys[int(k / 24 * n)]
                x = x0 + (x1 - x0) * y
                c.create_oval(x - 2, cy - 2, x + 2, cy + 2, fill=G("#555555"), outline="")
            y = ys[int(u * n)]
            x = x0 + (x1 - x0) * y
            c.create_oval(x - 6, cy - 6, x + 6, cy + 6, fill=CURVE_COLOR, outline="")
        self.root.after(16 if self.parent.winfo_ismapped() else 250, self._animate)

    # ---------- edição com o mouse ----------
    def _hit(self, ex, ey):
        sx, sy, _, _ = self._frame()
        best = None
        for i, p in enumerate(self.curve.points):
            for kind, (dx, dy) in (("hout", p.hout), ("hin", p.hin), ("pt", (0, 0))):
                if kind != "pt" and (dx, dy) in ((0, 0), (0.0, 0.0)):
                    continue
                d = (sx(p.x + dx) - ex) ** 2 + (sy(p.y + dy) - ey) ** 2
                if d < 100 and (best is None or d < best[0]):
                    best = (d, i, kind)
        return best

    def _press(self, e):
        if self.curve.mode != "bezier":
            return
        hit = self._hit(e.x, e.y)
        if e.state & 0x4 and not hit:   # Ctrl+clique: novo ponto na curva
            _, _, ux, _ = self._frame()
            u = min(0.98, max(0.02, ux(e.x)))
            y = curves.value(self.curve, u)
            self.curve.points.append(curves.Point(u, y, (-0.08, 0.0), (0.08, 0.0)))
            self.curve.points.sort(key=lambda p: p.x)
            self._changed()
            return
        self._drag = hit[1:] if hit else None

    def _move(self, e):
        if not self._drag:
            return
        i, kind = self._drag
        _, _, ux, uy = self._frame()
        p = self.curve.points[i]
        x, y = ux(e.x), uy(e.y)
        if kind == "pt":
            if p.x in (0, 1):
                return   # os pontos das pontas são os keyframes: ficam onde estão
            prev_x = self.curve.points[i - 1].x
            next_x = self.curve.points[i + 1].x
            p.x = min(next_x - 0.01, max(prev_x + 0.01, x))
            p.y = y
        else:
            moved = (max(0.0, x - p.x), y - p.y) if kind == "hout" else (min(0.0, x - p.x), y - p.y)
            setattr(p, kind, moved)
            if 0 < p.x < 1:   # ponto do meio: a outra alça gira junto (curva lisa) e mantém o tamanho dela
                other = "hin" if kind == "hout" else "hout"
                ox, oy = getattr(p, other)
                size = math.hypot(ox, oy) or 0.08
                norm = math.hypot(*moved) or 1.0
                setattr(p, other, (-moved[0] / norm * size, -moved[1] / norm * size))
        self.lut = curves.sample(self.curve)
        self.draw()

    def _release(self):
        if self._drag:
            self._drag = None
            self._changed()

    def _double(self, e):
        if self.curve.mode != "bezier":
            return
        hit = self._hit(e.x, e.y)
        if hit and hit[2] == "pt" and self.curve.points[hit[1]].x not in (0, 1):
            del self.curve.points[hit[1]]
            self._changed()

    # ---------- presets ----------
    def save_preset(self):
        name = simpledialog.askstring("Salvar curva", "Nome do preset:", parent=self.root)
        if not name:
            return
        self.user_presets = [p for p in self.user_presets if p["name"] != name]
        self.user_presets.append({"name": name, "curve": self.curve.to_dict()})
        self._save()
        self._render_presets()
        self.status.set(f"Curva “{name}” salva nos presets.")

    def delete_preset(self, name):
        self.user_presets = [p for p in self.user_presets if p["name"] != name]
        self._save()
        self._render_presets()
        self.status.set(f"Preset “{name}” apagado.")

    def _save(self):
        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            with open(STATE_FILE, "w", encoding="utf-8") as fh:
                json.dump({"curve": self.curve.to_dict(), "presets": self.user_presets,
                           "originals": self.originals, "baked": self.baked}, fh)
        except OSError:
            pass

    # ---------- Premiere ----------
    def apply(self, restore=False):
        cut = self.host.cut
        state = cut.link_state   # o mesmo editor do Autocut (⇄ troca quando os dois estão abertos)
        if not state:
            self.status.set("Abra o Premiere (com a extensão Jrector Link), o DaVinci ou o FilmCraft para aplicar.")
            return
        lut = [round(v, 5) for v in self.lut]
        self.btn_apply.set_enabled(False)
        self.btn_undo.set_enabled(False)
        done = lambda res: self.root.after(0, lambda: self._done(res, restore))
        if state.get("app") == "filmcraft":
            # FilmCraft: um keyframe por frame, como no Premiere
            self.status.set("Desfazendo a curva no FilmCraft…" if restore else "Aplicando a curva no FilmCraft…")
            threading.Thread(target=lambda: done(cut.filmcraft.ease(None if restore else lut, self.originals, self.baked,
                                                                    restore)), daemon=True).start()
            return
        if state.get("app") == "resolve":
            # DaVinci: animações da página Fusion, com alças Bezier de verdade quando a curva é Bezier
            self.status.set("Desfazendo a curva no DaVinci…" if restore else "Aplicando a curva no DaVinci…")
            curve = self.curve.to_dict()
            cut._resolve_jobs.put((lambda: cut.resolve.dv_ease(curve, lut, self.originals, self.baked, restore), done))
            return
        job = {"lut": None if restore else lut, "originals": self.originals, "baked": self.baked}
        self.status.set("Desfazendo a curva…" if restore else "Aplicando a curva frame a frame…")
        threading.Thread(target=lambda: done(cut.premiere.request({"cmd": "call", "fn": "autocutEase", "job": job},
                                                                  timeout=180)), daemon=True).start()

    def undo(self):
        self.apply(restore=True)

    def _done(self, res, restore):
        self.btn_apply.set_enabled(True)
        self.btn_undo.set_enabled(True)
        if not res.get("ok"):
            self.status.set(res.get("error") or "Não foi possível aplicar.")
            return
        self.originals.update(res.get("originals") or {})
        self.baked.update(res.get("baked") or {})
        if len(self.originals) > 400:   # não deixa o arquivo crescer para sempre
            for k in list(self.originals)[:-400]:
                self.originals.pop(k, None)
                self.baked.pop(k, None)
        self._save()
        names = ", ".join(dict.fromkeys(res.get("names") or []))
        if restore:
            self.status.set(f"Keyframes originais de volta em {res.get('params', 0)} propriedade(s): {names}.")
        else:
            self.status.set(f"Curva aplicada em {res.get('params', 0)} propriedade(s), {res.get('segments', 0)} "
                            f"trecho(s): {names}.")

    def save_state(self):
        self._save()
