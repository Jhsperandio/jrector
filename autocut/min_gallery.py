"""Jrector · Galeria na coluna estreita: procura, filtra por categoria, escolhe o preset e insere.

Quem faz o trabalho é a Galeria completa (host.gallery), montada escondida: ela acha a pasta "Jrector Galeria" do
projeto aberto, lê os itens e as miniaturas, guarda as escolhas (onde inserir, trecho, volume…) e insere no editor.
Esta tela só mostra os itens dela em cartões, toca a prévia dentro do cartão e chama as ações dela.
"""
import math
import tkinter as tk
from tkinter import font as tkfont

from . import preview, ui_min
from .app import BG, FONT, MONO, MUTED, TAB_ON, TEXT, G, _mix, round_rect, tr
from .gallery import WHERE, ZOOM_KINDS
from .min_download import ellipsize
from .ui_min import ACCENT, BLOCK, LINE_HOVER, px

KIND_TAG = {"sequence": "Sequência", "mogrt": "MOGRT", "audio": "SFX", "visual": "Mídia", "dvzoom": "Zoom",
            "dvadj": "Zoom"}
WHERE_TEXT = {"cursor": "No cursor", "selected": "No clipe", "replace": "Substituir"}
SAVE_GLYPH = ""
MIN_CARD = 140     # largura mínima do cartão (px de 100%): 2 colunas na coluna de 360 px
GAP = 8            # espaço entre os cartões
PAD = 6            # margem da miniatura dentro do cartão
THUMB_BG = G("#0b0b0b")
WAVE = _mix(BLOCK, TEXT, 0.4)
MARK = "#f0a030"                   # ponto de início (âmbar, como na Galeria completa)      # forma de onda (cinza: azul só no que está escolhido)
ICON = G("#4a4a4a")                # ícone do tipo quando ainda não há miniatura
KIND_GLYPH = {"sequence": ui_min.GLYPH["movie"], "audio": ui_min.GLYPH["music"], "visual": ui_min.GLYPH["gallery"]}


def fit(text, font, width):
    """uma linha: corta com … se não couber"""
    if font.measure(text) <= width:
        return text
    while text and font.measure(text + "…") > width:
        text = text[:-1]
    return text.rstrip() + "…"


class SearchField(tk.Canvas):
    """Campo de busca da Apple: caixa arredondada (8 px) com a lupa à esquerda e o texto de exemplo em cinza.
    fill: a cor da caixa (BLOCK solto na tela; FIELD dentro de um grupo)."""

    def __init__(self, parent, variable, placeholder, bg=None, fill=BLOCK, height=34):
        u = ui_min.unit(parent)
        bg = bg or parent.cget("bg")
        super().__init__(parent, width=int(60 * u), height=int(height * u), bg=bg, highlightthickness=0,
                         cursor="xterm")
        self.u, self.var, self.fill, self.focused = u, variable, fill, False
        self.entry = tk.Entry(self, textvariable=variable, bg=fill, fg=TEXT, insertbackground=TEXT, relief="flat",
                              font=(FONT, 10), highlightthickness=0, bd=0)
        self._win = self.create_window(0, 0, window=self.entry, anchor="w")
        self.hint = tk.Label(self, text=tr(placeholder), bg=fill, fg=MUTED, font=(FONT, 10), cursor="xterm")
        for w in (self, self.hint):
            w.bind("<Button-1>", lambda e: self.entry.focus_set())
        self.entry.bind("<FocusIn>", lambda e: self._focus(True), add="+")
        self.entry.bind("<FocusOut>", lambda e: self._focus(False), add="+")
        variable.trace_add("write", lambda *a: self._hint())
        self.bind("<Configure>", lambda e: self.draw())

    def _focus(self, on):
        self.focused = on
        self.draw()

    def _left(self):
        return 30 * self.u

    def draw(self):
        self.delete("bg", "glyph")
        w, h = self.winfo_width(), self.winfo_height()
        round_rect(self, 0.5, 0.5, w - 0.5, h - 0.5, 8 * self.u, fill=self.fill,
                   outline=ACCENT if self.focused else self.fill, tags="bg")
        self.tag_lower("bg")
        self.create_text(16 * self.u, h / 2, text=ui_min.GLYPH["search"], fill=MUTED, tags="glyph",
                         font=(ui_min.icon_font(self), 10))
        self.coords(self._win, self._left(), h / 2)
        self.itemconfigure(self._win, width=max(10, int(w - self._left() - 10 * self.u)))
        self._hint()

    def _hint(self):
        w, h = self.winfo_width(), self.winfo_height()
        if self.var.get() or self.focused or w < 4:
            self.hint.place_forget()
        else:
            self.hint.place(x=self._left(), y=h / 2, anchor="w")


class CatTag(ui_min._Canvas):
    """Categoria num segmento pequeno: cinza com texto cinza-claro; a escolhida em cinza-claro com texto branco."""

    def __init__(self, parent, text, command, on=False, height=28):
        self.text, self.command, self.on = text, command, on
        u = ui_min.unit(parent)
        width = tkfont.Font(root=parent, font=(FONT, 9, "bold")).measure(text) + 26 * u
        super().__init__(parent, width / u, height)
        self.bind("<ButtonRelease-1>", lambda e: self.command())
        self.draw()

    def set_on(self, v):
        if v != self.on:
            self.on = v
            self.draw()

    def draw(self):
        self.delete("all")
        w, h = self.size()
        if self.on:
            fill, fg = TAB_ON, "#ffffff"
        else:
            fill, fg = (ui_min.FILL4 if self.hover else BLOCK), ui_min.SECONDARY
        round_rect(self, 0.5, 0.5, w - 0.5, h - 0.5, 8 * self.u, fill=fill, outline=fill)
        self.create_text(w / 2, h / 2, text=self.text, fill=fg, font=(FONT, 9, "bold" if self.on else "normal"))


class WideSegmented(ui_min.Segmented):
    """Segmented que estica na largura da linha (os segmentos dividem a largura toda)."""

    def _click(self, e):
        w, _ = self.size()
        n = len(self.options)
        i = int((e.x - 2 * self.u) / max(1, (w - 4 * self.u) / n))
        if 0 <= i < n:
            self.set(self.options[i][0])
            if self.command:
                self.command(self.options[i][0])


class PresetCard(tk.Canvas):
    """Cartão de 12 px: miniatura em cima, nome, tipo e a tecla do Finder (se tiver)."""

    def __init__(self, parent, screen, it):
        super().__init__(parent, bg=parent.cget("bg"), highlightthickness=0, width=1, height=1, cursor="hand2")
        self.screen, self.it, self.u = screen, it, ui_min.unit(parent)
        self.hover = False
        self.thumb = tk.Canvas(self, bg=BLOCK, highlightthickness=0, width=1, height=1, cursor="hand2")
        self._win = self.create_window(PAD * self.u, PAD * self.u, window=self.thumb, anchor="nw")
        self._thumb_size = None
        for w in (self, self.thumb):
            w.bind("<Button-1>", lambda e: screen.select(it))
            w.bind("<Double-Button-1>", lambda e: screen.insert(it))
            w.bind("<Button-3>", lambda e: screen.g._menu(e, it))
            w.bind("<Enter>", lambda e: self._hov(True))
            w.bind("<Leave>", lambda e: self._hov(self.winfo_containing(e.x_root, e.y_root) in (self, self.thumb)))
        self.bind("<Configure>", self._layout)
        self.thumb.bind("<Configure>", lambda e: self.screen._playing is not self and self.draw_thumb())

    def heights(self, width):
        u = self.u
        th = int((width - 2 * PAD * u) * 9 / 16)
        return th, int(PAD * u + th + 52 * u)

    def _layout(self, e=None):
        w = self.winfo_width()
        th, h = self.heights(w)
        if int(self.cget("height")) != h:
            self.config(height=h)
        tw = max(10, int(w - 2 * PAD * self.u))
        self.itemconfigure(self._win, width=tw, height=th)
        if self._thumb_size != (tw, th):
            self._thumb_size = (tw, th)
            self.thumb.config(width=tw, height=th)   # desenha quando o tamanho chegar (<Configure>)
        self.draw()

    def _hov(self, v):
        if v != self.hover:
            self.hover = v
            self.draw()

    def draw(self):
        self.delete("bg", "txt")
        w, h, u = self.winfo_width(), self.winfo_height(), self.u
        if w < 20:
            return
        sel = self.screen.is_selected(self.it)
        outline = ACCENT if sel else (LINE_HOVER if self.hover else BLOCK)
        round_rect(self, 1, 1, w - 1, h - 1, 12 * u, fill=BLOCK, outline=outline,
                   width=max(2, int(2 * u)) if sel else 1, tags="bg")
        self.tag_lower("bg")
        th, _ = self.heights(w)
        x0, y = 9 * u, PAD * u + th + 15 * u
        fonts = self.screen.fonts
        keytext = self.screen.bound.get(self.it["key"])
        self.create_text(x0, y, text=fit(self.it["name"], fonts["name"], w - 2 * x0), anchor="w", fill=TEXT,
                         font=(FONT, 9, "bold"), tags="txt")
        # tipo (pílula discreta) + tecla do Finder à direita
        y = PAD * u + th + 38 * u
        tag = tr(KIND_TAG.get(self.it["kind"], ""))
        tw = fonts["tag"].measure(tag) + 14 * u
        round_rect(self, x0 - 2 * u, y - 9 * u, x0 - 2 * u + tw, y + 9 * u, 6 * u, fill=ui_min.FILL4,
                   outline=ui_min.FILL4, tags="txt")
        self.create_text(x0 - 2 * u + tw / 2, y, text=tag, fill=ui_min.SECONDARY, font=(FONT, 8), tags="txt")
        if keytext:
            room = w - x0 - (x0 - 2 * u + tw) - 8 * u
            text = fit(keytext, fonts["key"], room - 12 * u)
            kw = fonts["key"].measure(text) + 12 * u
            x1 = w - x0 + 2 * u
            round_rect(self, x1 - kw, y - 9 * u, x1, y + 9 * u, 6 * u, fill=BG, outline=BG, tags="txt")
            self.create_text(x1 - kw / 2, y, text=text, fill=TEXT, font=(MONO, 8, "bold"), tags="txt")

    def draw_thumb(self):
        if self._thumb_size:
            self.screen.draw_thumb(self.thumb, self.it, *self._thumb_size)


class TrimStrip:
    """Trecho do preset escolhido (SFX, mídia, MOGRT, sequência com prévia), num bloco arredondado acima dos botões:
    alças azuis = início e fim; bandeira âmbar = ponto de início (o marcador de sincronia: é ele que cai no cursor).
    Guarda tudo na Galeria (starts / ends / marks), que usa na hora de inserir."""

    BAR, LANE = 40, 12   # altura da barra e da faixa da bandeira, embaixo (px de 100%)

    def __init__(self, parent, screen):
        self.screen, self.g = screen, screen.g
        self.u = ui_min.unit(parent)
        self.key = None
        self._drag = None
        self._tick_job = None
        self._last = None
        self.card = ui_min.Group(parent, "Trecho", pady=(0, 10))   # (aparece com um preset que tem trecho)
        self.bar = tk.Canvas(self.card.row(pady=10), height=int(self.BAR * self.u), bg=BLOCK, highlightthickness=0,
                             width=1, cursor="sb_h_double_arrow")
        self.bar.own_wheel = True
        self.bar.pack(fill="x")
        self.bar.bind("<Configure>", lambda e: self.draw())
        self.bar.bind("<Button-1>", self._pick)
        self.bar.bind("<B1-Motion>", self._move)
        self.bar.bind("<ButtonRelease-1>", self._release)
        row = self.card.row(pady=6)
        self.info = tk.Label(row, text="", width=1, bg=BLOCK, fg=MUTED, font=(FONT, 9), anchor="w")
        self.info.pack(side="left", fill="x", expand=True)
        ui_min.RoundIcon(row, "refresh", "Zerar trecho e ponto de início", self.reset, size=28,
                         glyph_size=10).pack(side="right")
        ui_min.RoundIcon(row, "flag", "Ponto de início aqui (na posição da prévia)", self.mark_here, size=28,
                         glyph_size=10).pack(side="right", padx=(0, int(6 * self.u)))

    def _item(self):
        it = self.g.selected
        if not it or it["kind"] in ZOOM_KINDS or it["key"] not in {i["key"] for i in self.g.items}:
            return None
        return it if self.g._duration() > 0 else None

    def update(self):
        """mostra/esconde conforme o preset escolhido (e redesenha se mudou)"""
        it = self._item()
        if it is None:
            if self.card.winfo_manager():
                self.card.pack_forget()
            self.key = None
            return
        if not self.card.winfo_manager():
            self.card.pack(side="top", fill="x", pady=(0, int(10 * self.u)))
        if it["key"] != self.key:
            self.key = it["key"]
            self.draw()

    def _x(self, t, dur):
        w, m = max(20, self.bar.winfo_width()), 4 * self.u   # margem: as alças das pontas não saem do bloco
        return m + (w - 2 * m) * t / dur

    def _t(self, x, dur):
        w, m = max(20, self.bar.winfo_width()), 4 * self.u
        return max(0.0, min(dur, (x - m) / max(1, w - 2 * m) * dur))

    def draw(self, pos=None):
        c, u = self.bar, self.u
        c.delete("all")
        it = self._item()
        if not it:
            return
        g, dur = self.g, self.g._duration()
        h = max(20, c.winfo_height())
        lane = h - self.LANE * u
        start, end = g._trim(it)
        mark = g._mark(it)
        xs, xe, xm = self._x(start, dur), self._x(end, dur), self._x(mark, dur)
        x0, x1 = self._x(0, dur), self._x(dur, dur)
        dim = ui_min.FILL4
        peaks = (g.meta.get(it["key"]) or {}).get("peaks") or []
        if len(peaks) > 2:   # forma de onda: apagada fora do trecho, clara dentro
            g._wave(c, peaks, x0, 2 * u, x1 - x0, lane - 4 * u, dim)
            n = len(peaks)
            i0, i1 = int(start / dur * (n - 1)), min(n - 1, int(math.ceil(end / dur * (n - 1))))
            if i1 - i0 >= 1:
                a, b = self._x(i0 / (n - 1) * dur, dur), self._x(i1 / (n - 1) * dur, dur)
                g._wave(c, peaks[i0:i1 + 1], a, 2 * u, b - a, lane - 4 * u, WAVE)
        else:                # sem som: um trilho, mais claro dentro do trecho
            cy = lane / 2
            round_rect(c, x0, cy - 2 * u, x1, cy + 2 * u, 2 * u, fill=dim, outline=dim)
            round_rect(c, xs, cy - 2 * u, xe, cy + 2 * u, 2 * u, fill=WAVE, outline=WAVE)
        for x in (xs, xe):   # alças de início e fim
            round_rect(c, x - 2.5 * u, 1, x + 2.5 * u, lane - 1, 2.5 * u, fill=ACCENT, outline=ACCENT)
        # ponto de início (marcador de sincronia): linha fina e bandeirinha na faixa de baixo
        c.create_line(xm, 2 * u, xm, h - 1, fill=MARK, width=max(1, int(1.5 * u)))
        c.create_polygon(xm, lane + 1 * u, xm + 9 * u, lane + 5 * u, xm, lane + 9 * u, fill=MARK, outline=MARK)
        if pos is not None and start <= pos <= end:
            xp = self._x(pos, dur)
            c.create_line(xp, 0, xp, lane, fill=TEXT, width=1)
        tail = f"  ·  {start:.2f}–{end:.2f} s  ·  " + tr("início") + f" {mark:.2f}"
        f = self.screen.fonts["small"]
        room = self.info.winfo_width() - 6 if self.info.winfo_width() > 20 else int(220 * u)
        self.info.config(text=fit(it["name"], f, max(int(30 * u), room - f.measure(tail))) + tail)

    # ---------- arrastar ----------
    def _pick(self, e):
        it = self._item()
        if not it:
            return
        dur = self.g._duration()
        start, end = self.g._trim(it)
        xs, xe, xm = self._x(start, dur), self._x(end, dur), self._x(self.g._mark(it), dur)
        lane = self.bar.winfo_height() - self.LANE * self.u
        # a bandeira só se move quando você pega nela (ou na faixa de baixo); o resto pega a alça mais perto
        near = min(abs(e.x - xs), abs(e.x - xe))
        if e.y >= lane or (abs(e.x - xm) <= 5 * self.u and abs(e.x - xm) < near):
            self._drag = "mark"
        else:
            self._drag = "start" if abs(e.x - xs) <= abs(e.x - xe) else "end"
        self._move(e)

    def _move(self, e):
        if not self._item() or not self._drag:
            return
        self.screen._stop()
        self.g._apply_mark(self._drag, self._t(e.x, self.g._duration()))
        self.draw()

    def _release(self, e):
        if self._drag:
            self._drag = None
            self.g._save_cfg()
            self.screen.play_selected()   # ouve / vê o trecho novo

    def mark_here(self):
        """põe o ponto de início onde a prévia está tocando (ou onde parou)"""
        it = self._item()
        p = self.screen.player
        t = p.position() if p.playing else self._last
        if not it or t is None:
            return
        self.g._apply_mark("mark", t)
        self.g._save_cfg()
        self.draw(t)

    def reset(self):
        it = self._item()
        if not it:
            return
        for d in (self.g.starts, self.g.ends, self.g.marks):
            d.pop(it["key"], None)
        self.g._save_cfg()
        self.draw()
        self.screen.play_selected()

    def follow(self):
        """linha da posição enquanto a prévia toca"""
        if self._tick_job:
            self.bar.after_cancel(self._tick_job)
            self._tick_job = None
        p = self.screen.player
        if p.playing and self._item():
            self._last = p.position()
            if self._drag is None:
                self.draw(self._last)
            self._tick_job = self.bar.after(40, self.follow)
        elif self._drag is None:
            self.draw()

class MinGallery:
    def __init__(self, parent, host):
        self.host, self.page, self.g = host, parent, host.gallery
        self.root = parent.winfo_toplevel()
        self.query = tk.StringVar()
        self.category = "Todas"
        self.cards = {}
        self.bound = {}
        self._photos = {}           # miniaturas arredondadas: (png, w, h) -> PhotoImage
        self._sig = None            # o que a lista mostrou da última vez (refaz quando muda)
        self._cols = 2
        self._tick_job = None
        self._playing = None        # cartão tocando a prévia
        self._status0 = self.g.status.get()   # a dica inicial da Galeria (não mostrada aqui)
        self.player = preview.Player(self.root, size=(160, 90), wav_name="jrector_galeria_min.wav")
        self.fonts = {"name": tkfont.Font(root=parent, font=(FONT, 9, "bold")),
                      "tag": tkfont.Font(root=parent, font=(FONT, 8)),
                      "key": tkfont.Font(root=parent, font=(MONO, 8, "bold")),
                      "small": tkfont.Font(root=parent, font=(FONT, 9))}

        wrap = tk.Frame(parent, bg=BG)
        wrap.pack(fill="both", expand=True, padx=px(parent, 16), pady=(0, px(parent, 16)))

        # embaixo, fixos: pasta, salvar sequência e o principal (Inserir)
        foot = tk.Frame(wrap, bg=BG)
        foot.pack(side="bottom", fill="x")
        ui_min.RoundIcon(foot, "folder", "Abrir pasta", self.g.open_folder, size=40).pack(side="left")
        self.save_btn = ui_min.RoundIcon(foot, SAVE_GLYPH, "Salvar seleção do Premiere como preset",
                                         self.g.save_preset, size=40)
        self.save_btn.pack(side="left", padx=(px(parent, 8), 0))
        self.btn = ui_min.PillButton(foot, "Inserir", self.insert_selected, glyph="plus", primary=True)
        self.btn.pack(side="left", fill="x", expand=True, padx=(px(parent, 8), 0))
        # acima dos botões: o trecho do preset escolhido (grupo TRECHO) e o aviso da última ação
        self.mid = tk.Frame(wrap, bg=BG)
        self.mid.pack(side="bottom", fill="x", pady=(px(parent, 8), 0))
        self.trim = TrimStrip(self.mid, self)
        self.status = tk.Label(self.mid, text="", bg=BG, fg=MUTED, font=(FONT, 9), anchor="w", justify="left")
        self.foot = foot
        self.g.status.trace_add("write", lambda *a: self._show_status())

        self.scroll = ui_min.ScrollArea(wrap)
        self.scroll.pack(side="top", fill="both", expand=True)
        body = self.body = self.scroll.inner

        # 1. busca
        self.field = SearchField(body, self.query, "Procurar preset")
        self.field.pack(side="top", fill="x")
        self.query.trace_add("write", lambda *a: self.refresh(force=True))

        # 2. categorias (uma linha; a roda do mouse anda para os lados quando não cabem)
        self.cat_canvas = tk.Canvas(body, bg=BG, highlightthickness=0, width=1, height=px(parent, 28))
        self.cat_canvas.own_wheel = False
        self.cat_canvas.pack(side="top", fill="x", pady=(px(parent, 10), px(parent, 18)))
        self.cat_row = tk.Frame(self.cat_canvas, bg=BG)
        self.cat_canvas.create_window(0, 0, window=self.cat_row, anchor="nw")
        self.cat_row.bind("<Configure>", lambda e: self._cats_resized())
        self.cat_canvas.bind("<Configure>", lambda e: self._cats_resized())
        self.cat_tags = {}

        # 3. INSERIR: onde o preset entra
        g = ui_min.Group(body, "Inserir").place()
        self.where_seg = WideSegmented(g.row(pady=8, sep=False), [(k, WHERE_TEXT[k]) for k, _ in WHERE],
                                       self._set_where, value=self.g.where, height=30)
        self.where_seg.pack(fill="x")
        self._sync_where()

        # 4. PRESETS: os cartões (o nome da seção à esquerda e quantos itens à direita)
        head = tk.Frame(body, bg=BG)
        head.pack(fill="x", padx=px(parent, 12), pady=(0, px(parent, 5)))
        tk.Label(head, text=tr("Presets").upper(), bg=BG, fg=MUTED, font=(FONT, 8), anchor="w").pack(side="left")
        self.count = tk.Label(head, text="", bg=BG, fg=MUTED, font=(FONT, 8))
        self.count.pack(side="right")
        box = ui_min.Card(body, BLOCK, radius=12, padx=10, pady=10)
        box.pack(fill="x", pady=(0, px(parent, 8)))
        self.grid = tk.Frame(box.inner, bg=BLOCK)
        self.grid.pack(fill="x")
        self.grid.bind("<Configure>", self._list_resized)
        self.empty = tk.Label(self.grid, text="", bg=BLOCK, fg=MUTED, font=(FONT, 10), justify="left", anchor="w")

        self.root.bind_all("<MouseWheel>", self._wheel, add="+")
        parent.bind("<Unmap>", lambda e: e.widget is parent and self._stop(), add="+")
        self.refresh(force=True)
        self._show_status()

    # ---------- lista ----------
    def _items(self):
        q = self.query.get().strip().lower()
        return [i for i in self.g.items if self.category in ("Todas", i["category"])
                and (not q or q in i["name"].lower() or q in i["category"].lower())]

    def _signature(self):
        g = self.g
        return (tuple(i["key"] for i in g.items), tuple(k for k, v in g.meta.items() if v),
                tuple(sorted(self.bound.items())), tuple(g._categories()), g.prproj, g.dv_project, g.project_dir,
                len(g.dv_curves), self.query.get(), self.category, self._cols)

    def refresh(self, force=False):
        """refaz as categorias e os cartões se algo mudou na Galeria (itens, miniaturas, teclas, filtro)"""
        try:
            self.bound = self.g._bound_keys()
        except Exception:  # noqa: BLE001 - Finder ainda montando
            self.bound = {}
        sig = self._signature()
        if not force and sig == self._sig:
            return
        self._sig = sig
        self._render_cats()
        self._render_cards()

    def _render_cats(self):
        cats = self.g._categories()
        if self.category not in cats:
            self.category = "Todas"
        if list(self.cat_tags) != cats:
            for t in self.cat_tags.values():
                t.destroy()
            self.cat_tags = {}
            for i, c in enumerate(cats):
                t = CatTag(self.cat_row, tr(c), lambda c=c: self._set_category(c))
                t.pack(side="left", padx=(0 if i == 0 else px(self.page, 6), 0))
                self.cat_tags[c] = t
        for c, t in self.cat_tags.items():
            t.set_on(c == self.category)

    def _set_category(self, c):
        self.category = c
        for k, t in self.cat_tags.items():
            t.set_on(k == c)
        self.refresh(force=True)

    def _empty_text(self):
        g = self.g
        if not g.prproj and not g.dv_project:
            return "Abra um projeto no Premiere ou no DaVinci"
        if not g.project_dir:
            return "Este projeto não tem a pasta “Jrector Galeria”: o botão da pasta cria uma"
        if not g.items:
            return "A pasta “Jrector Galeria” está vazia"
        return "Nada encontrado"

    def _render_cards(self):
        self._stop()
        for card in self.cards.values():
            card.destroy()
        self.cards = {}
        shown = self._items()
        total = len(self.g.items)
        self.count.config(text=(f"{len(shown)}/{total}" if len(shown) != total else str(total)) if total else "")
        if not shown:
            self.empty.config(text=tr(self._empty_text()), wraplength=max(120, self.grid.winfo_width() - 8))
            self.empty.grid(row=0, column=0, columnspan=self._cols, sticky="w", pady=(px(self.page, 4), 0))
            self._refresh_button()
            return
        self.empty.grid_forget()
        gap = px(self.page, GAP)
        for col in range(12):
            self.grid.columnconfigure(col, weight=1 if col < self._cols else 0, uniform="c" if col < self._cols else "")
        for n, it in enumerate(shown):
            card = PresetCard(self.grid, self, it)
            r, c = divmod(n, self._cols)
            card.grid(row=r, column=c, sticky="ew", padx=(0 if c == 0 else gap // 2, 0 if c == self._cols - 1
                                                            else gap - gap // 2), pady=(0, gap))
            self.cards[it["key"]] = card
        self.g._load_meta()   # miniaturas que faltam (a Galeria avisa por _render e a lista se refaz)
        self._refresh_button()

    def _list_resized(self, e):
        gap = ui_min.unit(self.page) * GAP
        cols = max(1, int((e.width + gap) // (MIN_CARD * ui_min.unit(self.page) + gap)))
        if cols != self._cols:
            self._cols = cols
            self.refresh(force=True)
        elif not self.cards:
            self.empty.config(wraplength=max(120, e.width - 8))

    def _cats_resized(self):
        c = self.cat_canvas
        c.configure(scrollregion=(0, 0, self.cat_row.winfo_reqwidth(), self.cat_row.winfo_reqheight()))
        c.own_wheel = self.cat_row.winfo_reqwidth() > c.winfo_width()   # a roda anda para os lados só se não couber

    def _wheel(self, e):
        if not self.page.winfo_ismapped():
            return
        w = self.root.winfo_containing(e.x_root, e.y_root)
        name = str(w) if w else ""
        step = -1 if e.delta > 0 else 1
        if name.startswith(str(self.cat_canvas)) and self.cat_canvas.own_wheel:
            self.cat_canvas.xview_scroll(step * 2, "units")

    # ---------- miniatura ----------
    def draw_thumb(self, c, it, w, h):
        c.delete("all")
        m = self.g.meta.get(it["key"]) or {}
        r = px(c, 8)
        plain = m.get("thumb") and it["kind"] not in ZOOM_KINDS and not (
            it["kind"] == "mogrt" and self.g.zoom_anim.get() and m.get("bbox") and m.get("preview_path"))
        photo = self._rounded(m["thumb"], w, h, r) if plain else None
        if photo:
            c.create_image(0, 0, image=photo, anchor="nw")
            return
        if m.get("peaks") and not m.get("thumb"):   # som: a forma de onda, discreta
            self.g._wave(c, m["peaks"], px(c, 8), h * 0.2, w - px(c, 16), h * 0.6, WAVE)
        elif it["kind"] in ZOOM_KINDS or m.get("thumb"):
            try:
                self.g._draw_thumb(c, it)   # curva do zoom ou MOGRT ampliado (desenhos da Galeria)
            except Exception:  # noqa: BLE001 - miniatura é só enfeite
                c.delete("all")
        elif it["kind"] == "mogrt":
            c.create_text(w / 2, h / 2, text="T", fill=ICON, font=(FONT, 18, "bold"))
        else:
            c.create_text(w / 2, h / 2, text=KIND_GLYPH.get(it["kind"], ""), fill=ICON,
                          font=(ui_min.icon_font(c), 18))
        round_rect(c, 0, 0, w - 1, h - 1, r, fill=THUMB_BG, outline=THUMB_BG, tags="back")
        c.tag_lower("back")

    def _rounded(self, png, w, h, r):
        key = (png, w, h)
        if key not in self._photos:
            try:
                from PIL import Image, ImageDraw, ImageTk
                img = Image.open(png).convert("RGB")
                ratio = max(w / img.width, h / img.height)
                img = img.resize((int(img.width * ratio) + 1, int(img.height * ratio) + 1), Image.LANCZOS)
                left, top = (img.width - w) // 2, (img.height - h) // 2
                img = img.crop((left, top, left + w, top + h))
                mask = Image.new("L", (w * 4, h * 4), 0)
                ImageDraw.Draw(mask).rounded_rectangle((0, 0, w * 4 - 1, h * 4 - 1), radius=r * 4, fill=255)
                back = Image.new("RGB", (w, h), BLOCK)
                back.paste(img, (0, 0), mask.resize((w, h), Image.LANCZOS))
                self._photos[key] = ImageTk.PhotoImage(back)
            except Exception:  # noqa: BLE001
                self._photos[key] = None
        return self._photos[key]

    # ---------- escolher / tocar / inserir ----------
    def is_selected(self, it):
        return (self.g.selected or {}).get("key") == it["key"]

    def select(self, it):
        """escolhe o preset e toca a prévia dentro do cartão (como o clique da Galeria)"""
        g = self.g
        g.player.stop()
        old = (g.selected or {}).get("key")
        g.selected = it
        if it["kind"] in ("mogrt", "sequence") and not preview.preview_file(it["path"]) \
                and it["key"] not in g._auto_render and self.host.cut.premiere.connected():
            g._auto_render.add(it["key"])   # a prévia da Adobe é pequena e quase parada: o Premiere renderiza a real
            self.root.after(300, lambda: g.render_preview(it))
        for key in (old, it["key"]):
            if key in self.cards:
                self.cards[key].draw()
        self._refresh_button()
        self.trim.update()
        self._play(it)

    def _play(self, it):
        self._stop()
        card = self.cards.get(it["key"])
        ffmpeg, _ = self.g._tools()
        m = self.g.meta.get(it["key"])
        if not card or not ffmpeg or not m or not (m.get("audio") or m.get("video")):
            return
        tw, th = card._thumb_size or (160, 90)
        self.player.size = (tw, th)
        self.player.look = None
        self.player.stretch = float(self.g.times.get(it["key"], 100) or 100) / 100 if it["kind"] == "sequence" else 1.0
        start, end = self.g._trim(it)
        self._playing = card
        self.player.play(it["path"], m, start, ffmpeg, canvas=card.thumb if m.get("video") else None,
                         on_end=lambda: self._ended(card), end=end,
                         gain_db=float(self.g.gains.get(it["key"], 0) or 0))
        self.trim.follow()

    def play_selected(self):
        it = self.g.selected
        if it and it["key"] in self.cards:
            self._play(it)

    def _ended(self, card):
        if self._playing is card:
            self._playing = None
        try:
            card.draw_thumb()
        except tk.TclError:
            pass

    def _stop(self):
        self.player.stop()
        card, self._playing = self._playing, None
        if card is not None:
            self._ended(card)

    def insert(self, it):
        if not self.is_selected(it):
            self.select(it)
        self._stop()
        self.g.insert(it)

    def insert_selected(self):
        it = self.g.selected
        if it and it["key"] in {i["key"] for i in self.g.items}:
            self.insert(it)

    def _refresh_button(self):
        it = self.g.selected
        self.btn.set_enabled(bool(it and it["key"] in self.cards))

    # ---------- onde inserir / avisos ----------
    def _set_where(self, key):
        self.g._set_where(key)
        self._sync_where()

    def _sync_where(self):
        self.where_seg.set(self.g.where)

    def _show_status(self):
        text = self.g.status.get()
        if text == self._status0:
            text = ""
        w = self.status.winfo_width()
        w = w if w > 20 else px(self.page, 328)
        self.status.config(text=ellipsize(text, self.fonts["small"], w - 6, lines=2))
        if text and not self.status.winfo_manager():
            self.status.pack(side="bottom", fill="x", pady=(0, px(self.page, 8)))
        elif not text and self.status.winfo_manager():
            self.status.pack_forget()

    # ---------- acompanhar a Galeria ----------
    def _tick(self):
        self._tick_job = None
        if not self.page.winfo_ismapped():
            return   # tela fechada: para até abrir de novo (on_show)
        self._tick_job = self.root.after(500, self._tick)
        self.refresh()
        self._sync_where()
        self.trim.update()
        on_davinci = (self.host.cut.link_state or {}).get("app") == "resolve"
        self.save_btn.tip.text = tr("Salvar zoom do DaVinci como preset" if on_davinci
                                    else "Salvar seleção do Premiere como preset")

    def on_show(self):
        if self._tick_job:
            self.root.after_cancel(self._tick_job)
            self._tick_job = None
        self.refresh()
        self.host.gallery._tree_at = 0.0   # abriu a Galeria: lê as pastas do projeto já no próximo ciclo
        self.root.after(50, self._tick)
