"""Jrector · Autocut na coluna estreita: arquivo, onda com os cortes, intensidade, dois interruptores, números e o
botão de aplicar no editor.

Quem faz o trabalho é o Autocut completo de antes (host.cut, o App), montado escondido: aqui só se lê o estado dele
e se chamam os métodos dele. Enquanto a tela está aberta, um relógio de ~400 ms acompanha o App (análise, cortes,
conexão com o editor) e só redesenha o que mudou.
"""
import bisect
import os
import tkinter as tk
from tkinter import font as tkfont

import threading

from . import ai_cut, player, repeats, ui_min
from .engine import STEP
from .app import (ACCENT, AUDIO_CLIP, BG, DND_FILES, FIELD, EDITOR_NAMES, FONT, MAX_LINE, MIN_LINE, MUTED, TEXT,
                  VIDEO_CLIP, G, _mix,
                  draw_crossfade, fmt_time, round_rect, tr)
from .ui_min import BLOCK, CUT, PillButton, RoundIcon, Switch, px

KEPT = G("#888780")                  # barras do que fica
CUT_BAND = _mix(BLOCK, CUT, 0.16)    # faixa vermelha translúcida atrás do que sai
DB_LO = -60.0                        # piso da onda (abaixo disso a barra fica mínima)
PREV, NEXT = "", ""      # setas da fonte de ícones
TICK_MS = 400
AI_GLYPH, AI_FG = "\uF4A5", "#9b7bff"                  # brilhos (Segoe Fluent Icons)


class MinCut:
    def __init__(self, parent, host):
        self.host, self.app, self.root, self.page = host, host.cut, host.root, parent
        self.u = ui_min.unit(parent)
        self._job = None
        self._wave_sig = None        # o que a onda mostra agora (para não redesenhar à toa)
        self.view = None             # (início, fim) em s do trecho que a onda mostra com zoom; None = tudo
        self._pan = None
        self._peaks_cache = None
        self._dropping = False
        self._drop_job = None
        self._msg = ""               # aviso curto acima do botão (vazio = nenhum)
        self._was_busy = False
        self._name_sig = None

        pad = px(parent, 16)
        outer = tk.Frame(parent, bg=BG)
        outer.pack(fill="both", expand=True, padx=pad, pady=(0, pad))
        # embaixo, fixo: o aviso curto e o botão principal (azul, como na Apple)
        self.btn = PillButton(outer, "Aplicar no Premiere", self._apply, glyph="cut", primary=True)
        self.btn.pack(side="bottom", fill="x")
        self.note = tk.Label(outer, text="", bg=BG, fg=MUTED, font=(FONT, 9), anchor="w", justify="left",
                             wraplength=px(parent, 330))
        self.note.pack(side="bottom", fill="x", pady=(px(parent, 6), px(parent, 6)))
        scroll = ui_min.ScrollArea(outer)
        scroll.pack(fill="both", expand=True)
        body = self.body = scroll.inner

        # 1. arquivo · duração … ouvir (a linha cinza embaixo do título)
        head = tk.Frame(body, bg=BG)
        head.pack(fill="x")
        self.play = RoundIcon(head, "play", "Ouvir resultado", self._toggle_play, size=28, glyph_size=10)
        self.play.pack(side="right")
        self.nav = tk.Frame(head, bg=BG)       # ◂ 1/3 ▸ só com mais de um arquivo
        self.btn_prev = RoundIcon(self.nav, PREV, "Arquivo anterior", lambda: self._step_file(-1), size=24,
                                  glyph_size=8)
        self.btn_prev.pack(side="left")
        self.nav_label = tk.Label(self.nav, text="", bg=BG, fg=MUTED, font=(FONT, 9))
        self.nav_label.pack(side="left", padx=px(parent, 4))
        self.btn_next = RoundIcon(self.nav, NEXT, "Próximo arquivo", lambda: self._step_file(1), size=24,
                                  glyph_size=8)
        self.btn_next.pack(side="left")
        self.name = tk.Label(head, text="", bg=BG, fg=MUTED, font=(FONT, 9), anchor="w")
        self.name.pack(side="left")
        self.dur = tk.Label(head, text="", bg=BG, fg=MUTED, font=(FONT, 9), anchor="w")
        self.dur.pack(side="left")
        self.head = head
        head.bind("<Configure>", lambda e: self._paint_name(force=True))

        # 2. onda com os cortes (a roda do mouse aqui dá zoom, não rola a tela)
        self.wave = tk.Canvas(body, height=px(parent, 90), width=1, bg=BG, highlightthickness=0)
        self.wave.own_wheel = True
        self.wave.pack(fill="x", pady=(px(parent, 10), px(parent, 18)))
        self.wave.bind("<Configure>", lambda e: self._paint_wave(force=True))
        self.wave.bind("<ButtonRelease-1>", self._wave_click)
        # zoom: roda do mouse (no ponto do mouse); arrastar anda pela onda; duplo clique volta a mostrar tudo
        self.wave.bind("<MouseWheel>", self._wave_wheel)
        self.wave.bind("<ButtonPress-1>", self._pan_start)
        self.wave.bind("<B1-Motion>", self._pan_move)
        self.wave.bind("<Double-Button-1>", lambda e: self._set_view(None))
        # segurando a rodinha (botão do meio) e arrastando também anda pela onda
        self.wave.bind("<ButtonPress-2>", self._pan_start_mid)
        self.wave.bind("<B2-Motion>", self._pan_move)
        self.wave.bind("<ButtonRelease-2>", lambda e: (setattr(self, "_pan", None), self.wave.config(cursor="")))
        self._ph_job = None          # relógio do marcador do que está tocando

        # (repetições e erros de fala não existem mais nesta tela: ficam desligados por dentro)
        self.app.rep_on.set(False)
        self.app.fail_on.set(False)

        # 3. CORTES: pausa mínima e as margens antes e depois da fala (ms do Autocut)
        g = ui_min.Group(body, "Cortes").place()
        self.margin_labels = {}
        for key, title, lo, hi in (("min_silence", "Pausa mínima", 50, 1500), ("pad_before", "Margem antes da fala", 0, 500),
                                   ("pad_after", "Margem depois da fala", 0, 500)):
            self.margin_labels[key] = g.value_row(title)
            g.slider_row(self.app.ms[key], lo, hi, 10)
            self.app.ms[key].trace_add("write", lambda *_, k=key: self._paint_margin(k))
            self._paint_margin(key)
        self.pause_label = self.margin_labels["min_silence"]

        # 4. VOLUME: abaixo do mínimo começa um silêncio; ele só termina quando o volume passa do máximo (linhas das
        # mesmas cores na onda). "Automático" calcula pelo ruído de fundo e pela fala.
        g = ui_min.Group(body, "Volume").place()
        g.switch_row("Automático", self.app.auto_threshold, command=self._auto_db, icon="wand", icon_bg=ui_min.INDIGO)
        self.db_labels = {}
        for key, var, title, color in (("min", self.app.min_db, "Mínimo", MIN_LINE),
                                       ("max", self.app.max_db, "Máximo", MAX_LINE)):
            lbl = g.value_row(title, color=color)
            self.db_labels[key] = (lbl, var)
            sl = g.slider_row(var, -80, 0, 1)
            sl.bind("<ButtonPress-1>", lambda e: self.app.auto_threshold.set(False), add="+")   # mexeu: manual
            var.trace_add("write", lambda *_, k=key: self._db_changed(k))
        self._db_changed("min")

        # 5. EMENDAS: crossfade (none / audio / both) com a duração e o exemplo da emenda, só com ele ligado
        g = self.xf_group = ui_min.Group(body, "Emendas").place()
        self.xf_on = tk.BooleanVar(value=self.app.xfade.get() != "none")
        self._xf_kind = self.app.xfade.get() if self.app.xfade.get() != "none" else "audio"
        g.switch_row("Crossfade", self.xf_on, command=self._xfade_switched, icon="swap", icon_bg=ui_min.ORANGE)
        self.xf_more = tk.Frame(g.body, bg=BLOCK)   # as linhas abaixo aparecem com o crossfade ligado
        i12 = px(parent, 12)

        def sub_row(pady=8):
            tk.Frame(self.xf_more, bg=ui_min.SEP, height=1).pack(fill="x", padx=(i12, 0))
            r = tk.Frame(self.xf_more, bg=BLOCK)
            r.pack(fill="x", padx=i12, pady=px(parent, pady))
            return r
        r = sub_row(6)
        tk.Label(r, text=tr("Em"), bg=BLOCK, fg=TEXT, font=(FONT, 10)).pack(side="left")
        self.xf_seg = ui_min.Segmented(r, (("audio", "Áudio"), ("both", "Áudio e vídeo")), self._xfade_kind,
                                       value=self._xf_kind)
        self.xf_seg.pack(side="right")
        r = sub_row(8)
        self.xf_demo = tk.Canvas(r, height=px(parent, 62), width=1, bg=BLOCK, highlightthickness=0)
        self.xf_demo.pack(fill="x")
        self.xf_demo.bind("<Configure>", lambda e: self._paint_xf_demo())
        r = sub_row()
        tk.Label(r, text=tr("Duração"), bg=BLOCK, fg=TEXT, font=(FONT, 10)).pack(side="left")
        self.xf_ms_label = tk.Label(r, text="", bg=BLOCK, fg=MUTED, font=(FONT, 10))
        self.xf_ms_label.pack(side="right")
        r = sub_row(4)
        ui_min.MinSlider(r, self.app.xfade_ms, 20, 1000, 10, BLOCK).pack(fill="x")
        self.app.xfade.trace_add("write", lambda *_: self._paint_xfade())
        self.app.xfade_ms.trace_add("write", lambda *_: self._paint_xf_demo())
        self._paint_xfade()

        # 6. versão curta com IA (botão secundário; o painel abre embaixo dele)
        self._build_ai(body, parent)

        # 7. números, sem caixa, centralizados
        nums = self.nums = tk.Frame(body, bg=BG)
        nums.pack(fill="x", pady=(px(parent, 4), px(parent, 4)))
        self.metrics = {}
        for col, title in enumerate(("Original", "Final", "Removido")):
            nums.columnconfigure(col, weight=1, uniform="m")
            card, value, pct = self._metric(nums, title)
            card.grid(row=0, column=col, sticky="nsew")
            self.metrics[title] = (value, pct)

        self._setup_drop()
        self._sync()

    # ---------- crossfade ----------
    def _xfade_switched(self):
        self.app.xfade.set(self._xf_kind if self.xf_on.get() else "none")

    def _xfade_kind(self, kind):
        self._xf_kind = kind
        self.app.xfade.set(kind)

    def _paint_xfade(self, force=False):
        kind = self.app.xfade.get()
        on = kind != "none"
        if on:
            self._xf_kind = kind
            self.xf_seg.set(kind)
        if self.xf_on.get() != on:
            self.xf_on.set(on)
        if on != bool(self.xf_more.winfo_manager()):   # as linhas do crossfade só aparecem com ele ligado
            if on:
                self.xf_more.pack(fill="x")
            else:
                self.xf_more.pack_forget()
        self._paint_xf_demo()

    def _xf_ms(self):
        try:
            return max(0.0, float(str(self.app.xfade_ms.get()).replace(",", ".")))
        except ValueError:
            return 0.0

    def _paint_xf_demo(self):
        """Exemplo da emenda: dois clipes (V1 e A1) em 2 s de timeline e o crossfade do tamanho escolhido."""
        c, u = self.xf_demo, self.u
        w, h = c.winfo_width(), c.winfo_height()
        ms, kind = self._xf_ms(), self.app.xfade.get()
        self.xf_ms_label.config(text=f"{ms:.0f} ms")
        if w < 40:
            return
        c.delete("all")
        round_rect(c, 1, 1, w - 1, h - 1, 12 * u, fill=BLOCK, outline=BLOCK)
        x0, x1 = 12 * u, w - 12 * u
        cut = (x0 + x1) / 2
        hw = min((x1 - x0) * 0.45, ms / 2000 * (x1 - x0) / 2)   # metade do crossfade, em 2 s de largura
        gap, top = 4 * u, 8 * u
        row_h = (h - 2 * top - gap) / 2
        for r, (name, color, which) in enumerate((("V1", VIDEO_CLIP, "video"), ("A1", AUDIO_CLIP, "audio"))):
            y1 = top + r * (row_h + gap)
            y2 = y1 + row_h
            fade = kind == "both" or which == "audio"
            edge = _mix(color, "#ffffff", 0.15)
            round_rect(c, x0, y1, cut - 1, y2, 6 * u, fill=color, outline=edge)
            round_rect(c, cut + 1, y1, x1, y2, 6 * u, fill=color, outline=edge)
            c.create_text(x0 + 8 * u, (y1 + y2) / 2, text=f"{name} · A", anchor="w", fill="white", font=(FONT, 8, "bold"))
            c.create_text(x1 - 8 * u, (y1 + y2) / 2, text=f"B · {name}", anchor="e", fill="white", font=(FONT, 8, "bold"))
            if fade and hw >= 1:
                draw_crossfade(c, cut - max(6 * u, hw), cut + max(6 * u, hw), y1, y2, color)

    # ---------- montagem ----------
    def _metric(self, parent, title):
        """Número de resumo à Apple: rótulo cinza e o número grande, centralizados, sem caixa."""
        m = ui_min.Metric(parent, title)
        if title == "Removido":
            m.value.config(fg=ui_min.RED)
        pct = tk.Label(m, text="", bg=BG, fg=MUTED, font=(FONT, 8))   # (sem uso no visual atual)
        return m, m.value, pct

    def _setup_drop(self):
        if DND_FILES is None or not getattr(self.root, "dnd_ok", False):
            return

        def register(widget):
            try:
                widget.drop_target_register(DND_FILES)
                widget.dnd_bind("<<DropEnter>>", self._drag_enter)
                widget.dnd_bind("<<DropPosition>>", self._drag_enter)
                widget.dnd_bind("<<DropLeave>>", self._drag_leave)
                widget.dnd_bind("<<Drop>>", self._drop)
            except (tk.TclError, AttributeError):
                pass
            for child in widget.winfo_children():
                register(child)

        register(self.page)

    # ---------- estado do Autocut ----------
    def _entry(self):
        a = self.app
        return a.files[a.current] if 0 <= a.current < len(a.files) else None

    def _ready(self):
        return self._entry() is not None and self.app.levels is not None and self.app.info is not None

    def _db_changed(self, key):
        """mostra os dB e mantém o mínimo abaixo do máximo (a faixa entre os dois evita cortes picotados)"""
        lo, hi = self._db(self.app.min_db), self._db(self.app.max_db)
        if lo > hi:
            (self.app.max_db if key == "min" else self.app.min_db).set(lo if key == "min" else hi)
            return
        for k, (lbl, var) in self.db_labels.items():
            lbl.config(text=f"{self._db(var):.0f} dB")
        self.wave.after_idle(self._paint_wave)

    @staticmethod
    def _db(var):
        try:
            return float(var.get())
        except (tk.TclError, ValueError):
            return -40.0

    def _auto_db(self):
        if self.app.auto_threshold.get():
            self.app.suggest()   # recalcula pelo ruído de fundo e pelo nível da fala deste arquivo

    def _paint_margin(self, key):
        try:
            ms = int(float(str(self.app.ms[key].get()).replace(",", ".")))
        except ValueError:
            ms = 0
        self.margin_labels[key].config(text=f"{ms} ms")

    # ---------- versão curta com IA ----------
    def _build_ai(self, body, parent):
        p = lambda v: px(parent, v)   # noqa: E731
        self.ai_on = tk.BooleanVar(value=True)
        self.ai_target = tk.DoubleVar(value=0.6)   # fração da duração atual (já sem os silêncios)
        self._ai_busy = self._ai_pending = False
        self._ai_status = ("", MUTED)
        self._has_key = None
        wrap = tk.Frame(body, bg=BG)
        wrap.pack(fill="x", pady=(0, p(16)))
        self.ai_btn = PillButton(wrap, "Versão curta com IA", self._ai_toggle, glyph=AI_GLYPH, height=36, size=10)
        self.ai_btn.pack(fill="x")
        # o painel é um bloco agrupado, como os outros
        self.ai_panel = panel_group = ui_min.Group(wrap, "")
        panel = panel_group.body

        row = panel_group.row()
        tk.Label(row, text=tr("Duração final"), bg=BLOCK, fg=TEXT, font=(FONT, 10)).pack(side="left")
        self.ai_target_label = tk.Label(row, text="", bg=BLOCK, fg=MUTED, font=(FONT, 10))
        self.ai_target_label.pack(side="right")
        panel_group.slider_row(self.ai_target, 0.2, 0.95, 0.05)
        self.ai_target.trace_add("write", lambda *_: self._paint_ai())

        r = panel_group.row(pady=6)
        self.ai_goal = self._pill_entry(r, "O que manter ou tirar (opcional)")
        self.ai_goal_box.pack(fill="x")

        self.ai_key_row = tk.Frame(panel, bg=BLOCK)   # só aparece sem chave salva
        key_inner = tk.Frame(self.ai_key_row, bg=BLOCK)
        key_inner.pack(fill="x", padx=p(12), pady=(0, p(6)))
        self.ai_key = self._pill_entry(key_inner, "Chave da API do Claude (sk-ant-…)", secret=True)
        self.ai_key_box.pack(side="left", fill="x", expand=True)
        PillButton(key_inner, "Salvar", self._ai_save_key, height=28, size=9).pack(side="left", padx=(p(6), 0))
        self.ai_key_hint = tk.Label(panel, text=tr("Crie a chave em console.anthropic.com (cada versão curta custa "
                                                   "centavos de dólar)"), bg=BLOCK, fg=ACCENT, font=(FONT, 8),
                                    cursor="hand2", anchor="w", justify="left", wraplength=p(300))
        self.ai_key_hint.bind("<ButtonRelease-1>", lambda e: os.startfile(ai_cut.KEY_URL))

        act = self.ai_act = panel_group.row(pady=6)
        self.ai_go = PillButton(act, "Gerar", self._ai_generate, glyph=AI_GLYPH, height=28, size=9, min_width=120)
        self.ai_go.pack(side="left")
        self.ai_result = tk.Frame(act, bg=BLOCK)
        self.ai_clear = RoundIcon(self.ai_result, "close", "Descartar a versão curta", self._ai_clear, size=24,
                                  glyph_size=8)
        self.ai_clear.pack(side="right", padx=(p(6), 0))
        self.ai_switch = tk.Frame(self.ai_result, bg=BLOCK)
        self.ai_switch.pack(side="right")
        Switch(self.ai_switch, self.ai_on, command=self._ai_switched).pack(side="right")
        tk.Label(self.ai_switch, text="", bg=BLOCK, fg=TEXT, font=(FONT, 9)).pack(side="right", padx=(0, p(6)))
        self.ai_note = tk.Label(panel, text="", bg=BLOCK, fg=MUTED, font=(FONT, 9), anchor="w", justify="left",
                                wraplength=p(300))
        self.ai_note.pack(fill="x", padx=p(12), pady=(0, p(8)))
        self._paint_ai()

    def _pill_entry(self, parent, placeholder, secret=False):
        """Campo em pílula com texto de exemplo (some ao digitar)."""
        box = ui_min.Card(parent, FIELD, radius=8, padx=10, pady=5)
        var = tk.StringVar()
        e = tk.Entry(box.inner, textvariable=var, bg=box.fill, fg=MUTED, insertbackground=TEXT, relief="flat",
                     font=(FONT, 9), highlightthickness=0)
        e.pack(fill="x")
        e.insert(0, tr(placeholder))
        e._ph, e._secret = tr(placeholder), secret

        def focus_in(_):
            if e.get() == e._ph and e.cget("fg") == MUTED:
                e.delete(0, "end")
                e.config(fg=TEXT, show="•" if secret else "")

        def focus_out(_):
            if not e.get():
                e.config(fg=MUTED, show="")
                e.insert(0, e._ph)
        e.bind("<FocusIn>", focus_in)
        e.bind("<FocusOut>", focus_out)
        if secret:
            self.ai_key_box = box
        else:
            self.ai_goal_box = box
        return e

    @staticmethod
    def _entry_text(e):
        return "" if e.cget("fg") == MUTED else e.get().strip()

    def _ai_toggle(self):
        # com o painel aberto, os números (e o exemplo do crossfade) saem para caber tudo na coluna
        # (a tela rola: abrir o painel não esconde mais nada)
        if self.ai_panel.winfo_manager():
            self.ai_panel.pack_forget()
        else:
            self.ai_panel.pack(fill="x", pady=(px(self.page, 8), 0))
        self._paint_ai()

    def _ai_save_key(self):
        key = self._entry_text(self.ai_key)
        if not key.startswith("sk-ant-"):
            self._ai_status = (tr("Essa não parece uma chave da API do Claude (começa com sk-ant-)."), CUT)
        else:
            try:
                ai_cut.save_key(key)
                self._has_key = True
                self._ai_status = (tr("Chave salva neste computador (criptografada pelo Windows)."), ui_min.OK)
            except OSError:
                self._ai_status = (tr("Não deu para salvar a chave."), CUT)
        self.ai_key.delete(0, "end")
        self.root.focus_set()
        self._paint_ai()

    def _ai_final(self, entry=None):
        """(duração do vídeo, duração depois dos cortes que não são da IA)"""
        a = self.app
        total = a.info.duration if self._ready() else 0.0
        fails = [f for f in a._active_failures() if f.active]
        base = repeats.merge_cuts(a.silences, a._active_repeats() + fails)   # tudo menos os cortes da IA
        return total, total - sum(e - s for s, e in base)

    def _ai_generate(self):
        a, entry = self.app, self._entry()
        if self._ai_busy or not self._ready() or not entry:
            if not self._ready():
                self._ai_status = (tr("Abra um vídeo primeiro."), CUT)
                self._paint_ai()
            return
        key = ai_cut.load_key()
        if not key:
            self._ai_status = (tr("Cole a chave da API do Claude e clique em Salvar."), CUT)
            self._paint_ai()
            return
        if entry.get("words") is None:   # a IA lê a transcrição: transcreve antes
            self._ai_pending = True
            self._ai_status = (tr("Transcrevendo o vídeo… depois a IA lê o texto."), MUTED)
            if not a._transcribing:
                a.transcribe_all()
            self._paint_ai()
            return
        segs = ai_cut.segments(entry["words"])
        if not segs:
            self._ai_status = (tr("Não achei fala neste vídeo."), CUT)
            self._paint_ai()
            return
        total, final = self._ai_final()
        target = final * float(self.ai_target.get())
        goal = self._entry_text(self.ai_goal)
        self._ai_busy, self._ai_pending = True, False
        self._ai_status = (tr("O Claude está lendo a transcrição…"), MUTED)
        self._paint_ai()

        def work():
            try:
                cuts, summary = ai_cut.plan(segs, total, final, target, goal, key)
                res = (cuts, summary, None)
            except ai_cut.AiError as e:
                res = (None, "", str(e))
            except Exception as e:  # noqa: BLE001 - qualquer outra falha vira recado na tela
                res = (None, "", tr("Falhou: ") + str(e))
            self.root.after(0, lambda: self._ai_done(entry, *res))
        threading.Thread(target=work, daemon=True).start()

    def _ai_done(self, entry, cuts, summary, err):
        self._ai_busy = False
        if err:
            self._ai_status = (err, CUT)
        else:
            entry["ai"] = cuts
            self.ai_on.set(True)
            gone = sum(c.end - c.start for c in cuts)
            self._ai_status = (f"{len(cuts)} " + tr("trecho(s) a menos") + f" · −{fmt_time(gone, decimals=False)}"
                               + (f"\n{summary}" if summary else ""), ui_min.OK if cuts else MUTED)
            self.app.schedule_update()
        self._paint_ai()

    def _ai_switched(self):
        for c in (self._entry() or {}).get("ai") or []:
            c.active = self.ai_on.get()
        self.app.schedule_update()

    def _ai_clear(self):
        entry = self._entry()
        if entry:
            entry["ai"] = []
            self.app.schedule_update()
        self._ai_status = ("", MUTED)
        self._paint_ai()

    def _paint_ai(self):
        if not hasattr(self, "ai_note"):
            return
        total, final = self._ai_final() if self._ready() else (0.0, 0.0)
        frac = float(self.ai_target.get())
        self.ai_target_label.config(text=(f"{fmt_time(final * frac, decimals=False)}  ({frac * 100:.0f}%)"
                                          if final else f"{frac * 100:.0f}%"))
        if self._has_key is None:
            self._has_key = bool(ai_cut.load_key())
        has_key = self._has_key
        show_key = not has_key and bool(self.ai_panel.winfo_manager())
        if show_key != bool(self.ai_key_row.winfo_manager()):
            if show_key:
                self.ai_key_row.pack(fill="x", before=self.ai_act)
                self.ai_key_hint.pack(fill="x", padx=px(self.page, 12), pady=(0, px(self.page, 6)), after=self.ai_key_row)
            else:
                self.ai_key_row.pack_forget()
                self.ai_key_hint.pack_forget()
        cuts = (self._entry() or {}).get("ai") or []
        if bool(cuts) != bool(self.ai_result.winfo_manager()):
            if cuts:
                self.ai_result.pack(side="right")
            else:
                self.ai_result.pack_forget()
        if cuts:
            self.ai_switch.winfo_children()[-1].config(text=f"{tr('Cortes da IA')} ({len(cuts)})")
        self.ai_go.set_text(tr("Gerando…") if self._ai_busy else (tr("Gerar de novo") if cuts else tr("Gerar")))
        self.ai_go.set_enabled(not self._ai_busy)
        text, color = self._ai_status
        self.ai_note.config(text=text, fg=color)

    def _editor(self):
        state = self.app.link_state
        if state:
            return EDITOR_NAMES.get(state.get("app"), "Premiere")
        return EDITOR_NAMES.get(getattr(self.app, "link_pref", "premiere"), "Premiere")

    # ---------- ações ----------
    def _toggle_play(self):
        a = self.app
        if a._play:
            a.stop_playback()
        elif self._ready() and player.Player.available() and a.btn_play.enabled:
            if a.play_mode.get() == "original":   # aqui "ouvir" é sempre o resultado, com os cortes
                a.set_play_mode("xfade")
            a.start_playback(0.0)
        self._paint_play()
        self._ph_tick()

    def _ph_tick(self):
        """Marcador do trecho que está tocando: anda com o som (30 ms) e, com zoom, a onda acompanha."""
        if self._ph_job:
            self.root.after_cancel(self._ph_job)
            self._ph_job = None
        a = self.app
        preparing = not a._play and not a.btn_play.enabled   # o Autocut ainda está montando a prévia
        t = getattr(a, "_playhead", None) if a._play else None
        if t is not None and self.view:
            total, v0, v1 = self._span()
            span = v1 - v0
            if not v0 <= t <= v0 + span * 0.92:   # saiu da parte visível: a onda vai junto
                self._set_view((t - span * 0.1, t - span * 0.1 + span))
        self._draw_ph(t)
        if a._play or preparing:
            self._ph_job = self.root.after(30, self._ph_tick)
        else:
            self._paint_play()

    def _draw_ph(self, t=None):
        c, u = self.wave, self.u
        c.delete("ph")
        if t is None or not self._ready():
            return
        total, v0, v1 = self._span()
        if not v0 <= t <= v1:
            return
        x0, x1 = self._wave_x0x1()
        x = x0 + (t - v0) / max(1e-9, v1 - v0) * (x1 - x0)
        h = c.winfo_height()
        c.create_line(x, 9 * u, x, h - 6 * u, fill="#ffffff", width=max(1, int(1.5 * u)), tags="ph")
        r = 4.5 * u   # o "ping": bolinha com um anel em volta, no topo da linha
        c.create_oval(x - r - 3 * u, 6 * u - 3 * u, x + r + 3 * u, 6 * u + 2 * r + 3 * u,
                      outline=_mix(BLOCK, "#ffffff", 0.35), width=1, tags="ph")
        c.create_oval(x - r, 6 * u, x + r, 6 * u + 2 * r, fill=ACCENT, outline="#ffffff", width=1, tags="ph")
        label = fmt_time(t, decimals=self.view is not None)   # com zoom, com centésimos
        anchor = "w" if x < (x0 + x1) / 2 else "e"
        c.create_text(x + (8 if anchor == "w" else -8) * u, 6 * u + r, text=label, anchor=anchor, fill="#ffffff",
                      font=(FONT, 7, "bold"), tags="ph")

    def _step_file(self, d):
        a = self.app
        if 0 <= a.current + d < len(a.files):
            a.select_file(a.current + d)
            self._sync()

    # ---------- zoom na onda ----------
    def _span(self):
        total = self.app.info.duration if self._ready() else 0.0
        v0, v1 = self.view or (0.0, total)
        return total, v0, v1

    def _set_view(self, view):
        total = self.app.info.duration if self._ready() else 0.0
        if view is not None and total:
            v0, v1 = view
            span = min(total, max(0.25, v1 - v0))   # até 0,25 s na largura toda (25 janelas de 10 ms)
            v0 = max(0.0, min(total - span, v0))
            view = None if span >= total - 1e-6 else (v0, v0 + span)
        if view != self.view:
            self.view = view
            self._paint_wave(force=True)

    def _wave_x0x1(self):
        m = 10 * self.u
        return m, self.wave.winfo_width() - m

    def _time_at(self, x):
        total, v0, v1 = self._span()
        x0, x1 = self._wave_x0x1()
        return v0 + (min(x1, max(x0, x)) - x0) / max(1, x1 - x0) * (v1 - v0)

    def _wave_wheel(self, e):
        if not self._ready():
            return
        total, v0, v1 = self._span()
        if e.state & 0x0001:   # Shift + roda: anda para os lados
            step = (v1 - v0) * 0.15 * (-1 if e.delta > 0 else 1)
            self._set_view((v0 + step, v1 + step))
            return
        at = self._time_at(e.x)
        f = 1 / 1.35 if e.delta > 0 else 1.35
        frac = (at - v0) / max(1e-9, v1 - v0)
        span = (v1 - v0) * f
        self._set_view((at - frac * span, at - frac * span + span))

    def _pan_start(self, e):
        self._pan = (e.x, self._span()[1:]) if self.view else None

    def _pan_start_mid(self, e):
        if self.view:
            self._pan = (e.x, self._span()[1:])
            self.wave.config(cursor="fleur")

    def _pan_move(self, e):
        if not self._pan or not self.view:
            return
        x, (v0, v1) = self._pan
        x0, x1 = self._wave_x0x1()
        dt = (e.x - x) / max(1, x1 - x0) * (v1 - v0)
        self._set_view((v0 - dt, v1 - dt))

    def _wave_click(self, _):
        self._pan = None
        if not self.app.files:
            self.app.open_file()
            self._sync()

    def _apply(self):
        a = self.app
        name = self._editor()
        if a._link_busy:
            return
        state = a.link_state
        if not state:
            self._say(tr("Abra o ") + name + tr(" com a extensão Jrector Link") if name == "Premiere" else
                      tr("Abra o ") + name + tr(" para aplicar os cortes"))
            return
        if not state.get("timeline"):
            self._say(tr("Abra uma sequência no ") + name)
            return
        clips = list(a._link_files)
        if not clips:
            self._say(tr("A sequência aberta não tem clipes para cortar"))
            return
        by_path = {os.path.normcase(os.path.abspath(e["path"])): e for e in a.files}
        entries = [by_path.get(os.path.normcase(os.path.abspath(c["path"]))) for c in clips]
        if any(e is None or e["levels"] is None for e in entries):
            missing = [c["path"] for c, e in zip(clips, entries) if e is None]
            if missing:
                a._add_paths(missing)
            self._say(tr("Analisando os arquivos da timeline… aplique de novo quando terminar"))
            self._sync()
            return
        self._say("")
        a.apply_to_editor()
        self._sync()

    def _say(self, text):
        self._msg = text
        self._paint_note()

    # ---------- arrastar e soltar ----------
    def _drag_enter(self, event):
        if self._drop_job:
            self.root.after_cancel(self._drop_job)
            self._drop_job = None
        if not self._dropping:
            self._dropping = True
            self._paint_wave(force=True)
        return event.action

    def _drag_leave(self, event):
        if self._drop_job:
            self.root.after_cancel(self._drop_job)
        self._drop_job = self.root.after(120, self._drop_end)
        return event.action

    def _drop_end(self):
        self._drop_job = None
        self._dropping = False
        self._paint_wave(force=True)

    def _drop(self, event):
        self._drop_end()
        action = self.app._on_drop(event)   # mesma regra do Autocut (pastas, roteiro .txt/.docx, mídia)
        self._sync()
        return action

    # ---------- acompanhar o Autocut ----------
    def on_show(self):
        self._sync()
        if self._job is None:
            self._job = self.root.after(TICK_MS, self._tick)

    def _tick(self):
        self._job = None
        if not self.page.winfo_ismapped():
            return   # tela fechada: para de acompanhar até abrir de novo (on_show)
        self._sync()
        self._job = self.root.after(TICK_MS, self._tick)

    def _sync(self):
        a = self.app
        if self._was_busy and not a._link_busy:
            self._msg = a.status.get()   # resultado do "aplicar" (Pronto: N cortes…)
        self._was_busy = a._link_busy
        self._paint_name()
        self._paint_play()
        self._paint_wave()
        self._paint_metrics()
        self._paint_button()
        self._paint_note()
        if self._ai_pending and not a._transcribing:   # a transcrição que a IA pediu terminou
            entry = self._entry()
            if entry and entry.get("words") is not None:
                self._ai_generate()
            elif entry and entry.get("words") is None and not a._transcribing:
                self._ai_pending = False
                self._ai_status = (tr("A transcrição não terminou. Tente de novo."), CUT)
        if self.ai_panel.winfo_manager():
            self._paint_ai()
        if a._play and not self._ph_job:   # tocando (começou por outro caminho): o marcador acompanha
            self._ph_tick()

    def _paint_name(self, force=False):
        a, entry = self.app, self._entry()
        n = len(a.files)
        dur = a.info.duration if self._ready() else (entry["info"].duration if entry and entry.get("info") else None)
        sig = (entry["path"] if entry else None, dur, n, a.current, self.head.winfo_width())
        if sig == self._name_sig and not force:
            return
        self._name_sig = sig
        if n > 1:
            self.nav_label.config(text=f"{a.current + 1}/{n}")
            self.btn_prev.set_enabled(a.current > 0)
            self.btn_next.set_enabled(a.current < n - 1)
            if not self.nav.winfo_ismapped():
                self.nav.pack(side="right", padx=(0, px(self.page, 8)), before=self.play)
        elif self.nav.winfo_manager():
            self.nav.pack_forget()
        dur_text = f" · {fmt_time(dur, decimals=False)}" if dur else ""
        self.dur.config(text=dur_text)
        name = os.path.basename(entry["path"]) if entry else tr("Nenhum arquivo")
        self.name.config(fg=TEXT if entry else MUTED)
        # cabe na linha: corta o nome com … (a duração e os botões ficam inteiros)
        f = tkfont.Font(root=self.page, font=(FONT, 10))
        room = self.head.winfo_width() - self.play.winfo_reqwidth() - px(self.page, 36) - \
            f.measure(dur_text) - (self.nav.winfo_reqwidth() + px(self.page, 8) if n > 1 else 0)
        if room > 20 and f.measure(name) > room:
            while name and f.measure(name + "…") > room:
                name = name[:-1]
            name += "…"
        self.name.config(text=name)

    def _paint_play(self):
        a = self.app
        if a._play:
            self.play.set_glyph("pause", "Parar")
        else:
            self.play.set_glyph("play", "Ouvir resultado")
        can = bool(a._play) or (self._ready() and player.Player.available() and a.btn_play.enabled)
        if can != self.play.enabled:
            self.play.set_enabled(can)

    def _paint_metrics(self):
        a = self.app
        if not self._ready():
            for value, pct in self.metrics.values():
                value.config(text="—")
                pct.config(text="")
            return
        total = a.info.duration
        removed = sum(e - s for s, e in a.cuts)
        mode = a.mode.get()
        final = total if mode in ("disable", "mute", "gap") else total - removed
        share = removed / total if total else 0.0
        # como no mockup: Original e Final em tempo, Removido em porcentagem
        rows = {"Original": fmt_time(total, decimals=False), "Final": fmt_time(final, decimals=False),
                "Removido": f"{share * 100:.0f}%"}
        for title, text in rows.items():
            value, pct = self.metrics[title]
            value.config(text=text)
            pct.config(text="")

    def _paint_button(self):
        a = self.app
        if a._link_busy:
            self.btn.set_text("Aplicando…")
            if self.btn.enabled:
                self.btn.set_enabled(False)
            return
        text = tr("Aplicar no ") + self._editor()
        if text != self.btn.text:
            self.btn.set_text(text)
        if not self.btn.enabled:
            self.btn.set_enabled(True)

    def _paint_note(self):
        a = self.app
        text, color = self._msg, MUTED
        if a._transcribing:
            text = a.rep_status.cget("text") or tr("Transcrevendo…")
        if text != self.note.cget("text"):
            self.note.config(text=text, fg=color)

    # ---------- onda ----------
    def _paint_wave(self, force=False):
        a, entry = self.app, self._entry()
        w, h = self.wave.winfo_width(), self.wave.winfo_height()
        if w < 20:
            return
        if self._ready() and getattr(self, "_view_for", None) != id(a.levels):   # outro arquivo: sem zoom
            self._view_for, self.view = id(a.levels), None
        if self._ready():
            ai_sig = tuple((round(c.start, 3), c.active) for c in (entry or {}).get("ai") or [])
            sig = ("wave", id(a.levels), hash(tuple((round(s, 3), round(e, 3)) for s, e in a.cuts)), w, h, ai_sig,
                   self.view, self._db(a.min_db), self._db(a.max_db))
        elif entry and entry.get("error"):
            sig = ("error", entry["path"], w, h)
        elif entry:
            sig = ("busy", entry["path"], round(float(a.progress["value"]), 2), w, h)
        else:
            sig = ("empty", w, h)
        sig += (self._dropping,)
        if sig == self._wave_sig and not force:
            return
        self._wave_sig = sig
        c, u = self.wave, self.u
        c.delete("all")
        c.config(cursor="hand2" if not entry else "")
        if self._dropping:
            round_rect(c, 2, 2, w - 2, h - 2, 12 * u, fill=BLOCK, outline=ACCENT, width=2, dash=(6, 4))
        else:
            round_rect(c, 1, 1, w - 1, h - 1, 12 * u, fill=BLOCK, outline=BLOCK)
        if self._dropping:
            c.create_text(w / 2, h / 2, text=tr("Solte para abrir"), fill=ACCENT, font=(FONT, 10, "bold"))
            return
        if sig[0] == "empty":
            c.create_text(w / 2, h / 2 - 11 * u, text=ui_min.GLYPH["open"], fill=MUTED,
                          font=(ui_min.icon_font(c), 14))
            c.create_text(w / 2, h / 2 + 12 * u, text=tr("Arraste um vídeo ou clique para abrir"), fill=MUTED,
                          font=(FONT, 9))
            return
        if sig[0] == "error":
            c.create_text(w / 2, h / 2, text=tr("Não deu para analisar este arquivo"), fill=MUTED, font=(FONT, 9),
                          width=w - 24 * u, justify="center")
            return
        if sig[0] == "busy":
            frac = max(0.0, min(1.0, float(a.progress["value"]))) if a._worker else 0.0
            c.create_text(w / 2, h / 2 - 8 * u, text=tr("Analisando…") + (f" {frac * 100:.0f}%" if frac else ""),
                          fill=MUTED, font=(FONT, 9))
            x0, x1, y = w * 0.25, w * 0.75, h / 2 + 10 * u
            c.create_line(x0, y, x1, y, fill=_mix(BLOCK, MUTED, 0.35), width=max(2, int(3 * u)), capstyle="round")
            if frac > 0:
                c.create_line(x0, y, x0 + (x1 - x0) * frac, y, fill=ACCENT, width=max(2, int(3 * u)),
                              capstyle="round")
            return
        self._draw_bars(c, w, h)
        a = self.app
        self._draw_ph(getattr(a, "_playhead", None) if a._play else None)

    def _peaks(self, n, t0, t1):
        """maior volume (dB) de cada uma das n barras entre t0 e t1; guardado enquanto nada disso muda"""
        levels = self.app.levels
        key = (id(levels), n, round(t0, 4), round(t1, 4))
        if self._peaks_cache and self._peaks_cache[0] == key:
            return self._peaks_cache[1]
        total = len(levels)
        i0, i1 = t0 / STEP, t1 / STEP
        out = []
        for i in range(n):
            a = int(i0 + (i1 - i0) * i / n)
            b = max(a + 1, int(i0 + (i1 - i0) * (i + 1) / n))
            out.append(max(levels[a:min(b, total)]) if a < total else DB_LO)
        self._peaks_cache = (key, out)
        return out

    def _draw_bars(self, c, w, h):
        a, u = self.app, self.u
        total, t0, t1 = self._span()
        total = total or 1.0
        span = max(1e-6, t1 - t0)
        m = 10 * u                              # margem dentro do bloco
        x0, x1 = m, w - m
        # com zoom, uma barra por janela de 10 ms quando cabe (até 3 px de passo)
        pitch = max(2.0, 3 * u, (x1 - x0) / max(1.0, span / STEP))
        bw = max(1, int(round(min(pitch * 0.66, 2 * u if span / STEP * 3 * u > x1 - x0 else pitch * 0.6))))
        n = max(1, int((x1 - x0) / pitch))
        pitch = (x1 - x0) / n
        sx = (x1 - x0) / span
        cuts = sorted((s, e) for s, e in a.cuts)
        zoomed = self.view is not None
        # faixas vermelhas atrás do que sai (com zoom, a borda de cada corte vira uma linha)
        for s, e in cuts:
            if e < t0 or s > t1:
                continue
            bx1, bx2 = x0 + (max(s, t0) - t0) * sx, x0 + (min(e, t1) - t0) * sx
            if bx2 - bx1 < 1:
                bx2 = bx1 + 1
            if bx2 - bx1 > 8 * u:
                round_rect(c, bx1, 6 * u, bx2, h - 6 * u, 4 * u, fill=CUT_BAND, outline=CUT_BAND)
            else:
                c.create_rectangle(bx1, 6 * u, bx2, h - 6 * u, fill=CUT_BAND, width=0)
            if zoomed:
                for t in (s, e):
                    if t0 <= t <= t1:
                        x = x0 + (t - t0) * sx
                        c.create_line(x, 4 * u, x, h - 4 * u, fill=CUT, width=max(1, int(u)))
        starts = [s for s, _ in cuts]
        ai = sorted((c.start, c.end) for c in (self._entry() or {}).get("ai") or [] if c.active)
        ai_starts = [s for s, _ in ai]
        half = h / 2 - 10 * u
        mid = h / 2
        for i, db in enumerate(self._peaks(n, t0, t1)):
            t = t0 + (i + 0.5) / n * span
            j = bisect.bisect_right(starts, t) - 1
            cut = j >= 0 and cuts[j][1] > t
            k = bisect.bisect_right(ai_starts, t) - 1
            by_ai = cut and k >= 0 and ai[k][1] > t
            frac = max(0.0, min(1.0, (db - DB_LO) / -DB_LO))
            hh = max(1.0, half * frac ** 1.6)
            x = x0 + (i + 0.5) * pitch
            color = AI_FG if by_ai else (CUT if cut else KEPT)   # roxo: o que a versão curta com IA tirou
            c.create_line(x, mid - hh, x, mid + hh, fill=color, width=bw, capstyle="round")
        for db, color in ((self._db(a.min_db), MIN_LINE), (self._db(a.max_db), MAX_LINE)):
            # volume mínimo e máximo na mesma escala das barras (acima e abaixo do meio)
            frac = max(0.0, min(1.0, (db - DB_LO) / -DB_LO))
            hh = max(1.0, half * frac ** 1.6)
            for y in (mid - hh, mid + hh):
                c.create_line(x0, y, x1, y, fill=color, dash=(4, 3), width=max(1, int(u)))
        if zoomed:   # onde está: o tempo nas pontas e a parte visível numa linha fina embaixo
            for x, anchor, t in ((x0 + 2 * u, "nw", t0), (x1 - 2 * u, "ne", t1)):
                c.create_text(x, 5 * u, text=fmt_time(t), anchor=anchor, fill=MUTED, font=(FONT, 7))
            y = h - 5 * u
            c.create_line(x0, y, x1, y, fill=_mix(BLOCK, MUTED, 0.3), width=max(2, int(2 * u)), capstyle="round")
            c.create_line(x0 + (x1 - x0) * t0 / total, y, x0 + (x1 - x0) * t1 / total, y, fill=ACCENT,
                          width=max(2, int(2 * u)), capstyle="round")
