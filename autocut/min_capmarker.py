"""Jrector · CapMarker na coluna estreita: a sequência aberta, a copy (opcional), a lista de capítulos e o botão de
marcar no editor.

Quem trabalha é o CapMarker completo de antes (host.chapters), montado escondido: esta tela passa a copy para ele,
chama analyze() / mark() e, enquanto está aberta, acompanha o estado dele (status, barra, resultado) num relógio.
Tamanho médio, transcrição e cor dos marcadores ficam como estavam no CapMarker.
"""
import os
import tkinter as tk
from tkinter import font as tkfont

from . import chapters, failures, link, ui_min
from .app import BG, CUT_FG, EDITOR_NAMES, FIELD, FONT, MONO, MUTED, TEXT, Tooltip, round_rect, tr
from .min_download import ellipsize
from .ui_min import ACCENT, BLOCK, PillButton, RoundIcon, glyph_label, px

try:
    from tkinterdnd2 import DND_FILES
except ImportError:  # pragma: no cover
    DND_FILES = None

PLACEHOLDER = "Cole a copy (opcional): um capítulo por linha"
TICK_MS = 400


class CopyBox(tk.Canvas):
    """Caixa de texto de várias linhas, 12 px de raio, fundo BLOCK, com texto de exemplo."""

    def __init__(self, parent, placeholder, lines=4):
        u = ui_min.unit(parent)
        super().__init__(parent, height=int((lines * 18 + 20) * u), width=1, bg=parent.cget("bg"),
                         highlightthickness=0, cursor="xterm")
        self.u, self.focused = u, False
        self.text = tk.Text(self, bg=BLOCK, fg=TEXT, insertbackground=TEXT, relief="flat", bd=0,
                            highlightthickness=0, font=(FONT, 10), wrap="word", height=lines, undo=True,
                            selectbackground=ACCENT)
        self._win = self.create_window(0, 0, window=self.text, anchor="nw")
        self.hint = tk.Label(self, text=tr(placeholder), bg=BLOCK, fg=MUTED, font=(FONT, 10), cursor="xterm",
                             anchor="nw", justify="left")
        self.hint.bind("<Button-1>", lambda e: self.text.focus_set())
        self.bind("<Button-1>", lambda e: self.text.focus_set())
        self.text.bind("<FocusIn>", lambda e: self._focus(True), add="+")
        self.text.bind("<FocusOut>", lambda e: self._focus(False), add="+")
        self.text.bind("<<Modified>>", self._modified, add="+")
        self.on_change = None
        self.bind("<Configure>", lambda e: self.draw())

    def get(self):
        return self.text.get("1.0", "end-1c")

    def set(self, value):
        self.text.delete("1.0", "end")
        self.text.insert("1.0", value)
        self._hint()

    def _modified(self, _=None):
        if self.text.edit_modified():
            self.text.edit_modified(False)
            self._hint()
            if self.on_change:
                self.on_change()

    def _focus(self, on):
        self.focused = on
        self.draw()

    def _hint(self):
        w = self.winfo_width()
        if self.get().strip() or self.focused or w < 4:
            self.hint.place_forget()
        else:
            pad = 12 * self.u
            self.hint.place(x=pad, y=pad - 2 * self.u, anchor="nw")
            self.hint.config(wraplength=max(40, int(w - 2 * pad)))

    def draw(self):
        self.delete("bg")
        w, h = self.winfo_width(), self.winfo_height()
        round_rect(self, 1, 1, w - 1, h - 1, 12 * self.u, fill=BLOCK, outline=ACCENT if self.focused else BLOCK,
                   tags="bg")
        self.tag_lower("bg")
        pad = 12 * self.u
        self.coords(self._win, pad, pad - 2 * self.u)
        self.itemconfigure(self._win, width=max(10, int(w - 2 * pad)), height=max(10, int(h - 2 * pad + 4 * self.u)))
        self._hint()


class MinCapMarker:
    def __init__(self, parent, host):
        self.host, self.root, self.page = host, host.root, parent
        self.u = ui_min.unit(parent)
        self._job = None
        self._result_id = None        # id() da lista de capítulos já desenhada
        self._sig = None              # (sequência, copy) da última análise pedida por esta tela
        self._note = ""               # aviso desta tela (sem sequência, copy sem fala…) no lugar do status
        self._head_sig = None
        self._rows = []
        self._initial_status = host.chapters.status.get()
        self.fonts = {"title": tkfont.Font(root=parent, font=(FONT, 10)),
                      "small": tkfont.Font(root=parent, font=(FONT, 9))}

        pad = px(parent, 16)
        body = tk.Frame(parent, bg=BG)
        body.pack(fill="both", expand=True, padx=pad, pady=(px(parent, 4), pad))
        self.body = body

        # 1. a sequência que vai ser marcada · duração
        head = tk.Frame(body, bg=BG)
        head.pack(fill="x")
        glyph_label(head, "movie", BG, fg=TEXT, size=12).pack(side="left")
        self.seq = tk.Label(head, text="", bg=BG, fg=TEXT, font=(FONT, 10), anchor="w")
        self.seq.pack(side="left", padx=(px(parent, 8), 0))
        self.dur = tk.Label(head, text="", bg=BG, fg=MUTED, font=(FONT, 10), anchor="w")
        self.dur.pack(side="left")
        self.head = head
        head.bind("<Configure>", lambda e: self._paint_head(force=True))

        # 2. copy (opcional)
        self.copy = CopyBox(body, PLACEHOLDER)
        self.copy.pack(fill="x", pady=(px(parent, 12), 0))
        self.copy.on_change = self._copy_changed
        if self.host.chapters.copy_text.strip():
            self.copy.set(self.host.chapters.copy_text.strip())

        # 5. marcar no editor (embaixo) + analisar de novo / abrir copy; progresso e status logo acima
        foot = tk.Frame(body, bg=BG)
        foot.pack(side="bottom", fill="x")
        self.btn_open = RoundIcon(foot, "folder", "Abrir copy (.txt, .docx, .md)", self._open_copy, size=44,
                                  glyph_size=12)
        self.btn_open.pack(side="right", padx=(px(parent, 8), 0))
        self.btn_redo = RoundIcon(foot, "refresh", "Analisar de novo", self._analyze, size=44, glyph_size=12)
        self.btn_redo.pack(side="right", padx=(px(parent, 8), 0))
        self.btn = PillButton(foot, "Analisar a timeline", self._main, glyph="search", primary=True, height=44)
        self.btn.pack(side="left", fill="x", expand=True)

        self.state_box = tk.Frame(body, bg=BG)
        self.state_box.pack(side="bottom", fill="x", pady=(0, px(parent, 10)))
        self.bar = ui_min.Progress(self.state_box, height=6)
        self._bar_shown = False
        self.status = tk.Label(self.state_box, text="", bg=BG, fg=MUTED, font=(FONT, 9), anchor="w")
        self.status.pack(side="bottom", fill="x")
        self.state_box.bind("<Configure>", lambda e: self._paint_status(force=True))
        self._status_sig = None

        # 3. capítulos (lista rolável)
        lst = tk.Frame(body, bg=BG)
        lst.pack(fill="both", expand=True, pady=(px(parent, 12), px(parent, 10)))
        self.canvas = tk.Canvas(lst, bg=BG, highlightthickness=0, width=1, height=1)
        self.canvas.pack(fill="both", expand=True)
        self.list = tk.Frame(self.canvas, bg=BG)
        self._win = self.canvas.create_window(0, 0, window=self.list, anchor="nw")
        self.list.bind("<Configure>", lambda e: self._scrollregion())
        self.canvas.bind("<Configure>", self._list_resized)
        self.root.bind_all("<MouseWheel>", self._wheel, add="+")
        self.empty = tk.Label(self.list, text=tr("Os capítulos aparecem aqui"), bg=BG, fg=MUTED, font=(FONT, 9),
                              anchor="w")

        self._setup_drop()
        self._render()
        self._sync()

    # ---------- estado do CapMarker ----------
    @property
    def cm(self):
        return self.host.chapters

    def _state(self):
        return getattr(self.host.cut, "link_state", None)

    def _editor(self):
        state = self._state()
        if state:
            return EDITOR_NAMES.get(state.get("app"), "Premiere")
        return EDITOR_NAMES.get(getattr(self.host.cut, "link_pref", "premiere"), "Premiere")

    @staticmethod
    def _seq_id(state):
        return (state["app"], state.get("id") or state["timeline"]) if state and state.get("timeline") else None

    def _fresh(self):
        """há capítulos desta sequência com esta copy (o botão marca em vez de analisar)"""
        cm = self.cm
        if not cm.result or not any(c.found for c in cm.result):
            return False
        state = self._state()
        if state and self._seq_id(state) != cm.result_seq:
            return False
        return self._sig is None or self._sig[1] == self.copy.get().strip()

    # ---------- relógio ----------
    def on_show(self):
        self._sync()
        if self._job is None:
            self._job = self.root.after(TICK_MS, self._tick)

    def _tick(self):
        self._job = None
        if not self.page.winfo_ismapped():
            return   # só acompanha com a tela aberta; on_show retoma
        self._sync()
        self._job = self.root.after(TICK_MS, self._tick)

    def _sync(self):
        self._paint_head()
        cm = self.cm
        if id(cm.result) != self._result_id:
            self._render()
        busy = cm._busy
        marking = cm.status.get().startswith(tr("Criando os marcadores"))
        if busy:
            self._show_bar(True)
            self.bar.set(cm.bar.target)
        else:
            self._show_bar(False)
        self._paint_status()
        if self._fresh():
            self.btn.set_text(tr("Marcar capítulos no ") + self._editor(), glyph="flag")
        else:
            self.btn.set_text("Analisar a timeline", glyph="search")
        self.btn.set_enabled(not busy and not marking)
        self.btn_redo.set_enabled(not busy and not marking and bool(cm.result))
        self.btn_open.set_enabled(not busy)

    def _paint_head(self, force=False):
        state = self._state()
        if not state:
            name, dur = tr("Abra uma sequência no ") + self._editor(), ""
            color = MUTED
        elif not state.get("timeline"):
            name, dur, color = tr("Nenhuma sequência aberta no ") + self._editor(), "", MUTED
        else:
            end = max((c.get("end", 0) for c in state.get("clips") or []), default=0.0)
            name, dur, color = state["timeline"], (" · " + chapters.fmt(end)) if end else "", TEXT
        sig = (name, dur, color, self.head.winfo_width())
        if sig == self._head_sig and not force:
            return
        self._head_sig = sig
        width = self.head.winfo_width() or px(self.page, 328)
        room = width - px(self.page, 30) - self.fonts["title"].measure(dur)
        f = self.fonts["title"]
        self.seq.config(text=name if f.measure(name) <= room else ellipsize(name, f, room, lines=1), fg=color)
        self.dur.config(text=dur)

    def _status_text(self):
        cm = self.cm
        if cm._busy:
            return cm.status.get(), MUTED
        if self._note:
            return self._note, CUT_FG
        text = cm.status.get()
        if text == self._initial_status or text.startswith(tr("Copy carregada")):
            return "", MUTED   # os textos de ajuda do CapMarker explicam a tela antiga; aqui a lista vazia já diz
        cut = text.find(tr(". Confira a lista"))
        return (text[:cut] + "." if cut > 0 else text), MUTED

    def _paint_status(self, force=False):
        text, color = self._status_text()
        w = self.state_box.winfo_width()
        sig = (text, color, w)
        if sig == self._status_sig and not force:
            return
        self._status_sig = sig
        w = w if w > 20 else px(self.page, 328)
        f = self.fonts["small"]
        self.status.config(text=text if f.measure(text) <= w - 6 else ellipsize(text, f, w - 6, lines=1), fg=color)

    def _show_bar(self, on):
        if on and not self._bar_shown:
            self.bar.pack(side="top", fill="x", pady=(0, px(self.page, 8)))
        elif not on and self._bar_shown:
            self.bar.pack_forget()
        self._bar_shown = on

    # ---------- lista ----------
    def _scrollregion(self):
        self.canvas.configure(scrollregion=(0, 0, self.canvas.winfo_width(), self.list.winfo_reqheight()))

    def _list_resized(self, e):
        self.canvas.itemconfigure(self._win, width=e.width)
        self._fit_titles()

    def _wheel(self, e):
        if not str(e.widget).startswith(str(self.canvas)):
            return
        if self.list.winfo_reqheight() > self.canvas.winfo_height():
            self.canvas.yview_scroll(-1 if e.delta > 0 else 1, "units")

    def _render(self):
        cm = self.cm
        self._result_id = id(cm.result)
        for child in self.list.winfo_children():
            if child is not self.empty:
                child.destroy()
        self._rows = []
        self.canvas.yview_moveto(0)
        if not cm.result:
            self.empty.pack(fill="x", padx=px(self.page, 2), pady=px(self.page, 2))
            return
        self.empty.pack_forget()
        gap = px(self.page, 5)
        for c in cm.result:
            card = ui_min.Card(self.list, fill=BLOCK, radius=12, padx=12, pady=7)
            card.pack(fill="x", pady=(0, gap))
            row = card.inner
            tc = chapters.fmt(c.start) if c.found else "--:--"
            tk.Label(row, text=tc, bg=BLOCK, fg=MUTED if c.found else CUT_FG, font=(MONO, 9),
                     anchor="w").pack(side="left")
            title = tk.Label(row, text="", bg=BLOCK, fg=TEXT if c.found else MUTED, font=(FONT, 10), anchor="w",
                             cursor="xterm" if c.found else "arrow")
            title.pack(side="left", fill="x", expand=True, padx=(px(self.page, 10), 0))
            if c.found:
                title.bind("<Button-1>", lambda e, ch=c, lbl=title: self._edit(ch, lbl))
                Tooltip(title, tr("Clique para renomear"))
            else:
                Tooltip(title, tr("Não aparece na fala da timeline"))
            self._rows.append((c, title))
        self._fit_titles()

    def _fit_titles(self):
        width = self.canvas.winfo_width()
        if width < 40:
            width = px(self.page, 328)
        room = width - px(self.page, 24) - tkfont.Font(root=self.page, font=(MONO, 9)).measure("00:00") \
            - px(self.page, 16)
        f = self.fonts["title"]
        for c, lbl in self._rows:
            if lbl.winfo_exists():
                lbl.config(text=c.title if f.measure(c.title) <= room else ellipsize(c.title, f, room, lines=1))

    def _edit(self, ch, lbl):
        """renomeia o capítulo ali mesmo (Enter ou clicar fora grava; Esc desiste)"""
        var = tk.StringVar(value=ch.title)
        entry = tk.Entry(lbl.master, textvariable=var, bg=FIELD, fg=TEXT, insertbackground=TEXT, relief="flat",
                         font=(FONT, 10), highlightthickness=0, bd=0)
        lbl.pack_forget()
        entry.pack(side="left", fill="x", expand=True, padx=(px(self.page, 10), 0))
        entry.focus_set()
        entry.select_range(0, "end")
        done = {"v": False}

        def finish(save):
            if done["v"]:
                return
            done["v"] = True
            if save and var.get().strip():
                ch.title = var.get().strip()[:80]
            entry.destroy()
            lbl.pack(side="left", fill="x", expand=True, padx=(px(self.page, 10), 0))
            self._fit_titles()

        entry.bind("<Return>", lambda e: finish(True))
        entry.bind("<FocusOut>", lambda e: finish(True))
        entry.bind("<Escape>", lambda e: finish(False))

    # ---------- copy ----------
    def _copy_changed(self):
        self._note = ""
        self._sync()

    def _open_copy(self, path=None):
        from tkinter import filedialog
        path = path or filedialog.askopenfilename(title=tr("Escolha a copy"),
                                                  filetypes=[("Copy", "*.txt *.docx *.md *.srt *.rtf"),
                                                             ("Todos", "*.*")])
        if not path:
            return
        try:
            text = failures.read_script(path)
        except (OSError, ValueError, KeyError) as e:
            self._note = tr("Não foi possível ler a copy: ") + str(e)
            self._paint_status()
            return
        self.copy.set(text.strip())
        self._copy_changed()

    def _setup_drop(self):
        if DND_FILES is None or not getattr(self.root, "dnd_ok", False):
            return
        for w in (self.copy, self.copy.text, self.copy.hint):
            try:
                w.drop_target_register(DND_FILES)
                w.dnd_bind("<<Drop>>", self._on_drop)
            except (tk.TclError, AttributeError):
                pass

    def _on_drop(self, event):
        for p in self.root.tk.splitlist(event.data):
            if os.path.splitext(p)[1].lower() in failures.SCRIPT_EXTS:
                self._open_copy(p)
                break
        else:
            self._note = tr("Solte um arquivo de texto (.txt, .docx, .md) com a copy.")
            self._paint_status()
        return event.action

    # ---------- ações ----------
    def _main(self):
        if self._fresh():
            self._note = ""
            self.cm.mark()
            self._sync()
        else:
            self._analyze()

    def _say(self, text):
        self._note = text
        self._sync()

    def _analyze(self):
        cm = self.cm
        if cm._busy:
            return
        state = self._state()
        name = self._editor()
        if not state:
            return self._say(tr("Abra o ") + name + (tr(" com a extensão Jrector Link") if name == "Premiere" else ""))
        if not state.get("timeline"):
            return self._say(tr("Abra uma sequência no ") + name)
        if not link.timeline_files(state):
            return self._say(tr("A trilha principal não tem clipes com arquivo de mídia"))
        text = self.copy.get().strip()
        if text:
            if not chapters.parse_copy(text):
                return self._say(tr("Não achei texto falado nessa copy"))
            cm.set_copy(text, tr("texto colado"))
        else:
            cm.clear_copy()
        self._note = ""
        self._sig = (self._seq_id(state), text)
        cm.analyze()
        self._sync()
