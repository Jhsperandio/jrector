"""Jrector · CapMarker: marca os capítulos da timeline do Premiere ou do DaVinci com marcadores de intervalo.

Transcreve só os trechos usados na timeline; com a copy, casa cada capítulo dela com a fala;
sem copy, divide pelas mudanças de assunto.
"""
import json
import os
import threading
import tkinter as tk
from tkinter import filedialog, messagebox

from . import chapters, engine, failures, link, repeats
from .app import (EDITOR_NAMES, G, ON_FG, TStringVar, tr, ACCENT, ACCENT_HOVER, TAB_ON, TAB_ON_HOVER, BG, BORDER, CARD, CONFIG_DIR, CUT_FG, FIELD, FONT, MUTED, PANEL, TEXT,
                  RoundFrame, Slider, ThinScrollbar, Tooltip, info_icon, make_button)
from .downloader import ProgressBar

try:
    from tkinterdnd2 import DND_FILES
except ImportError:  # pragma: no cover
    DND_FILES = None

CONFIG_FILE = os.path.join(CONFIG_DIR, "capmarker.json")
# cores de marcador do Premiere (índice do setColorByIndex)
COLORS = [("Verde", 0, "#3fae6f"), ("Vermelho", 1, "#e5484d"), ("Roxo", 2, "#b46bd6"), ("Laranja", 3, "#f0883e"),
          ("Amarelo", 4, "#e6c229"), ("Branco", 5, G("#e8e8e8")), ("Azul", 6, "#4a8ef0"), ("Ciano", 7, "#3ec6d6")]
HEX = {i: h for _, i, h in COLORS}
VARIED = -1                              # uma cor diferente para cada capítulo
CYCLE = [3, 4, 0, 7, 6, 2, 1]            # ordem das cores variadas (sem o branco)


def chapter_color(choice, n):
    """índice de cor do Premiere para o capítulo n (0, 1, 2…)"""
    return CYCLE[n % len(CYCLE)] if choice == VARIED else choice


def load_config():
    try:
        with open(CONFIG_FILE, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


class CapMarker:
    def __init__(self, root, parent, host):
        self.root, self.parent, self.host = root, parent, host
        self.cfg = load_config()
        self.copy_text, self.copy_name = "", ""
        self.copy_chapters = []
        self.avg = tk.DoubleVar(value=self.cfg.get("avg", 90))
        self.quality = self.cfg.get("quality", "accurate")
        self.color = self.cfg.get("color", VARIED)
        self.result = []          # [Chapter]
        self.result_seq = None    # sequência analisada: (editor, id ou nome)
        self._busy = False
        self._cache = {}          # (arquivo, início, fim, qualidade) -> palavras
        self.status = TStringVar(value="Abra a sequência decupada no Premiere ou no DaVinci e clique em Analisar.")
        self._build()
        self._setup_drop()
        self.root.after(1000, self._tick)

    # ---------- interface ----------
    def _build(self):
        r = self.parent
        head = tk.Frame(r, bg=BG)
        head.pack(fill="x", padx=16, pady=(12, 6))
        tk.Label(head, text="Marcador de capítulos", bg=BG, fg=TEXT, font=(FONT, 13, "bold")).pack(side="left")

        bar = RoundFrame(r, PANEL, radius=12, padx=10, pady=6)
        bar.pack(fill="x", padx=16, pady=(4, 0))
        self.dot = tk.Canvas(bar.inner, width=12, height=12, bg=PANEL, highlightthickness=0)
        self.dot.pack(side="left")
        self.link_label = tk.Label(bar.inner, text="Procurando o Premiere / DaVinci…", bg=PANEL, fg=MUTED, font=(FONT, 9))
        self.link_label.pack(side="left", padx=6)

        # copy (opcional)
        box = RoundFrame(r, PANEL, radius=16, padx=14, pady=12)
        box.pack(fill="x", padx=16, pady=(10, 0))
        self.copy_box = box
        f = box.inner
        row = tk.Frame(f, bg=PANEL)
        row.pack(fill="x")
        tk.Label(row, text="COPY (OPCIONAL)", bg=PANEL, fg=MUTED, font=(FONT, 9, "bold")).pack(side="left")
        info_icon(row, "Com a copy, cada capítulo dela é procurado na fala e o marcador começa onde ele aparece "
                       "na timeline. Títulos como “Capítulo 2”, “## Tema”, “1. Abertura”, “[BLOCO]” ou linhas "
                       "em MAIÚSCULAS viram capítulos; sem títulos, cada parágrafo é um capítulo.", PANEL).pack(
            side="left", padx=4)
        self.copy_label = tk.Label(f, text="Arraste a copy (.txt, .docx, .md) para cá — ou deixe sem copy e os "
                                           "capítulos saem das mudanças de assunto.",
                                   bg=PANEL, fg=MUTED, font=(FONT, 9), anchor="w", justify="left", wraplength=540)
        self.copy_label.pack(fill="x", pady=(6, 8))
        btns = tk.Frame(f, bg=PANEL)
        btns.pack(fill="x")
        make_button(btns, "Abrir copy…", self.open_copy, small=True).pack(side="left")
        make_button(btns, "Colar texto", self.paste_copy, small=True).pack(side="left", padx=6)
        self.btn_clear = make_button(btns, "Sem copy", self.clear_copy, small=True)
        self.btn_clear.pack(side="left")
        self.btn_clear.set_enabled(False)

        # ajustes
        opts = RoundFrame(r, PANEL, radius=16, padx=14, pady=12)
        opts.pack(fill="x", padx=16, pady=(10, 0))
        o = opts.inner
        self.avg_row = tk.Frame(o, bg=PANEL)
        self.avg_row.pack(fill="x")
        tk.Label(self.avg_row, text="Tamanho médio do capítulo (sem copy)", bg=PANEL, fg=TEXT,
                 font=(FONT, 10)).pack(side="left")
        self.avg_label = tk.Label(self.avg_row, text="", bg=PANEL, fg=ACCENT, font=(FONT, 10, "bold"))
        self.avg_label.pack(side="right")
        Slider(o, self.avg, 20, 600, 10, PANEL).pack(fill="x", pady=(2, 8))
        self.avg.trace_add("write", lambda *_: self._paint_avg())
        self._paint_avg()
        line = tk.Frame(o, bg=PANEL)
        line.pack(fill="x")
        tk.Label(line, text="Transcrição", bg=PANEL, fg=TEXT, font=(FONT, 10)).pack(side="left")
        seg = RoundFrame(line, CARD, radius=12, padx=3, pady=3, fill_x=False)
        seg.pack(side="left", padx=10)
        self.q_buttons = {}
        for key, label in (("fast", "Rápida"), ("accurate", "Precisa")):
            b = make_button(seg.inner, label, lambda k=key: self._set_quality(k), small=True)
            b.pack(side="left", padx=1)
            self.q_buttons[key] = b
        self._set_quality(self.quality)
        tk.Label(line, text="Cor", bg=PANEL, fg=TEXT, font=(FONT, 10)).pack(side="left", padx=(14, 6))
        self.color_dots = {}
        mix = tk.Canvas(line, width=18, height=18, bg=PANEL, highlightthickness=0, cursor="hand2")
        mix.pack(side="left", padx=(1, 6))
        mix.bind("<Button-1>", lambda e: self._set_color(VARIED))
        Tooltip(mix, "Cores variadas: cada capítulo com uma cor")
        self.color_dots[VARIED] = (mix, None)
        for name, idx, hexc in COLORS:
            c = tk.Canvas(line, width=18, height=18, bg=PANEL, highlightthickness=0, cursor="hand2")
            c.pack(side="left", padx=1)
            c.bind("<Button-1>", lambda e, i=idx: self._set_color(i))
            self.color_dots[idx] = (c, hexc)
        self._set_color(self.color)

        # ações e progresso (fixos embaixo)
        foot = tk.Frame(r, bg=BG)
        foot.pack(side="bottom", fill="x", padx=16, pady=(6, 12))
        tk.Label(foot, textvariable=self.status, bg=BG, fg=MUTED, font=(FONT, 9), anchor="w", justify="left",
                 wraplength=580).pack(fill="x")
        self.bar = ProgressBar(foot, BG)
        self.bar.pack(fill="x", pady=(6, 8))
        acts = tk.Frame(foot, bg=BG)
        acts.pack(fill="x")
        self.btn_mark = make_button(acts, "Marcar na timeline", self.mark, primary=True)
        self.btn_mark.pack(side="right")
        self.btn_mark.set_enabled(False)
        self.btn_analyze = make_button(acts, "Analisar timeline", self.analyze)
        self.btn_analyze.pack(side="right", padx=8)

        # capítulos encontrados
        title = tk.Frame(r, bg=BG)
        title.pack(fill="x", padx=16, pady=(12, 4))
        tk.Label(title, text="Capítulos", bg=BG, fg=TEXT, font=(FONT, 11, "bold")).pack(side="left")
        self.count_label = tk.Label(title, text="", bg=BG, fg=MUTED, font=(FONT, 9))
        self.count_label.pack(side="left", padx=8)
        lbox = RoundFrame(r, PANEL, radius=16, padx=6, pady=8, stretch=True)
        lbox.pack(fill="both", expand=True, padx=16)
        self.lcanvas = tk.Canvas(lbox.inner, bg=PANEL, highlightthickness=0)
        sb = ThinScrollbar(lbox.inner, self.lcanvas.yview, PANEL)
        self.lcanvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.lcanvas.pack(side="left", fill="both", expand=True)
        self.list = tk.Frame(self.lcanvas, bg=PANEL)
        win = self.lcanvas.create_window(0, 0, window=self.list, anchor="nw")
        self.list.bind("<Configure>", lambda e: self.lcanvas.configure(scrollregion=self.lcanvas.bbox("all")))
        self.lcanvas.bind("<Configure>", lambda e: self.lcanvas.itemconfigure(win, width=e.width))
        self.root.bind_all("<MouseWheel>", lambda e: self.lcanvas.yview_scroll(-1 if e.delta > 0 else 1, "units")
                           if str(e.widget).startswith(str(self.lcanvas)) else None, add="+")
        self._render()

    def _paint_avg(self):
        v = int(self.avg.get())
        self.avg_label.config(text=f"{v // 60} min {v % 60:02d} s" if v >= 60 else f"{v} s")

    def _set_quality(self, key):
        self.quality = key
        for k, b in self.q_buttons.items():
            active = k == key
            b.set_colors(TAB_ON if active else CARD, ON_FG if active else MUTED,
                         hover=TAB_ON_HOVER if active else BORDER)

    def _set_color(self, idx):
        changed = idx != self.color
        self.color = idx
        if changed:
            self.save_state()   # guarda na hora: a escolha vale mesmo se o Jrector for fechado à força
        for i, (c, hexc) in self.color_dots.items():
            c.delete("all")
            if i == idx:
                c.create_oval(1, 1, 17, 17, outline=TEXT, width=2)
            if hexc is None:   # bolinha "variadas": fatias com as cores do ciclo
                for k, ci in enumerate(CYCLE):
                    ext = 360 / len(CYCLE)
                    c.create_arc(4, 4, 14, 14, start=90 + k * ext, extent=ext, fill=HEX[ci], outline=HEX[ci])
            else:
                c.create_oval(4, 4, 14, 14, fill=hexc, outline=hexc)
        self._render()

    def _dot(self, on):
        self.dot.delete("all")
        fill = "#3fae6f" if on else G("#444444")
        self.dot.create_oval(1, 1, 11, 11, fill=fill, outline=fill)

    @staticmethod
    def _editor(state):
        return EDITOR_NAMES.get((state or {}).get("app"), "Premiere")

    def _tick(self):
        self.root.after(1500, self._tick)
        state = self.host.cut.link_state   # o mesmo editor do Autocut (⇄ troca quando os dois estão abertos)
        self._dot(bool(state))
        if not state:
            self.link_label.config(text="Abra o Premiere (com a extensão Jrector Link), o DaVinci ou o FilmCraft",
                                   fg=MUTED)
        elif not state.get("timeline"):
            self.link_label.config(text=f"{self._editor(state)} · nenhuma timeline aberta", fg=TEXT)
        else:
            n = len(link.timeline_files(state))
            self.link_label.config(text=f"{self._editor(state)} · {state['timeline']} · {n} clipe(s) na trilha "
                                        "principal", fg=TEXT)

    # ---------- copy ----------
    def open_copy(self, path=None):
        path = path or filedialog.askopenfilename(title="Escolha a copy",
                                                  filetypes=[("Copy", "*.txt *.docx *.md *.srt *.rtf"), ("Todos", "*.*")])
        if not path:
            return
        try:
            text = failures.read_script(path)
        except (OSError, ValueError, KeyError) as e:
            messagebox.showerror("Jrector", f"Não foi possível ler a copy: {e}")
            return
        self.set_copy(text, os.path.basename(path))

    def paste_copy(self):
        win = tk.Toplevel(self.root)
        win.title("Colar copy")
        win.configure(bg=BG)
        win.geometry("560x460")
        win.transient(self.root)
        txt = tk.Text(win, bg=FIELD, fg=TEXT, insertbackground=TEXT, relief="flat", font=(FONT, 10), wrap="word",
                      highlightthickness=1, highlightbackground=BORDER)
        txt.pack(fill="both", expand=True, padx=12, pady=(12, 8))
        txt.focus_set()
        row = tk.Frame(win, bg=BG)
        row.pack(fill="x", padx=12, pady=(0, 12))

        def ok():
            self.set_copy(txt.get("1.0", "end"), "texto colado")
            win.destroy()

        make_button(row, "Usar esta copy", ok, primary=True, small=True).pack(side="right")
        make_button(row, "Cancelar", win.destroy, small=True).pack(side="right", padx=6)

    def set_copy(self, text, name):
        parsed = chapters.parse_copy(text)
        if not parsed:
            messagebox.showinfo("Jrector", "Não achei texto falado nessa copy.")
            return
        self.copy_text, self.copy_name, self.copy_chapters = text, name, parsed
        titles = " · ".join(t for t, _ in parsed[:6]) + (" …" if len(parsed) > 6 else "")
        self.copy_label.config(text=f"{name}: {len(parsed)} capítulo(s) — {titles}", fg=TEXT)
        self.btn_clear.set_enabled(True)
        self.status.set("Copy carregada. Clique em Analisar timeline.")

    def clear_copy(self):
        self.copy_text, self.copy_name, self.copy_chapters = "", "", []
        self.copy_label.config(text="Sem copy: os capítulos saem das mudanças de assunto.", fg=MUTED)
        self.btn_clear.set_enabled(False)

    def _setup_drop(self):
        if DND_FILES is None or not getattr(self.root, "dnd_ok", False):
            return

        def register(widget):
            try:
                widget.drop_target_register(DND_FILES)
                widget.dnd_bind("<<Drop>>", self._on_drop)
                widget.dnd_bind("<<DropEnter>>", lambda e: (self.copy_box.set_outline(ACCENT), e.action)[1])
                widget.dnd_bind("<<DropLeave>>", lambda e: (self.copy_box.set_outline(None), e.action)[1])
            except (tk.TclError, AttributeError):
                pass
            for child in widget.winfo_children():
                register(child)

        register(self.parent)

    def _on_drop(self, event):
        self.copy_box.set_outline(None)
        paths = self.root.tk.splitlist(event.data)
        for p in paths:
            if os.path.splitext(p)[1].lower() in failures.SCRIPT_EXTS:
                self.open_copy(p)
                break
        else:
            self.status.set("Solte um arquivo de texto (.txt, .docx, .md) com a copy.")
        return event.action

    # ---------- análise ----------
    def analyze(self):
        if self._busy:
            return
        state = self.host.cut.link_state
        if not state or not state.get("timeline"):
            messagebox.showinfo("Jrector", "Abra a timeline no Premiere ou no DaVinci primeiro.")
            return
        clips = link.timeline_files(state)
        if not clips:
            messagebox.showinfo("Jrector", "A trilha principal da sequência não tem clipes com arquivo de mídia.")
            return
        try:
            ffmpeg, ffprobe = self.host.cut.tools()
        except RuntimeError as e:
            messagebox.showerror("Jrector", str(e))
            return
        duration = max((c["end"] for c in state.get("clips") or []), default=0.0)
        seq_id = (state["app"], state.get("id") or state["timeline"])
        copy = list(self.copy_chapters)
        avg, quality = float(self.avg.get()), self.quality
        self._busy = True
        self.btn_analyze.set_enabled(False)
        self.btn_mark.set_enabled(False)
        self.bar.set(0.02)

        def work():
            try:
                # cada arquivo é transcrito uma vez, só no trecho que a timeline usa
                spans = {}
                for c in clips:
                    a, b = spans.get(c["path"], (c["in"], c["out"]))
                    spans[c["path"]] = (min(a, c["in"]), max(b, c["out"]))
                total = sum(b - a for a, b in spans.values()) or 1
                done, transcripts = 0.0, {}
                for n, (path, (a, b)) in enumerate(spans.items(), start=1):
                    key = (path, round(a, 2), round(b, 2), quality)
                    if key not in self._cache:
                        info = engine.probe(path, ffprobe)
                        msg = f"Transcrevendo {os.path.basename(path)} ({n}/{len(spans)})…"
                        if not repeats.model_ready(quality):
                            msg += " Na primeira vez o modelo de voz é baixado (pode demorar)."
                        self.root.after(0, lambda m=msg: self.status.set(m))
                        base = done

                        def prog(v, base=base, span=b - a):
                            self.root.after(0, lambda: self.bar.set(0.02 + 0.93 * (base + v * span) / total))

                        self._cache[key] = repeats.transcribe(info, ffmpeg, quality, progress=prog,
                                                              start=max(0.0, a - 0.5), end=b + 0.5)
                    transcripts[path] = self._cache[key]
                    done += b - a
                words = chapters.timeline_words(clips, transcripts)
                if not words:
                    raise RuntimeError("Não encontrei fala na timeline.")
                if copy:
                    result = chapters.align(copy, words, duration)
                else:
                    result = chapters.auto(words, duration, avg_len=avg)
                self.root.after(0, lambda: self._analyzed(result, seq_id, bool(copy)))
            except Exception as e:  # noqa: BLE001
                msg = str(e)
                self.root.after(0, lambda: self._failed(msg))

        threading.Thread(target=work, daemon=True).start()

    def _failed(self, msg):
        self._busy = False
        self.btn_analyze.set_enabled(True)
        self.bar.set(0)
        self.status.set("A análise falhou.")
        messagebox.showerror("Jrector", f"Não foi possível analisar: {msg}")

    def _analyzed(self, result, seq_id, with_copy):
        self._busy = False
        self.btn_analyze.set_enabled(True)
        self.bar.set(1.0)
        self.result, self.result_seq = result, seq_id
        found = [c for c in result if c.found]
        missing = len(result) - len(found)
        text = f"{len(found)} capítulo(s) encontrados"
        if with_copy:
            text += " pela copy" + (f"; {missing} não apareceram na fala" if missing else "")
        self.status.set(text + ". Confira a lista e clique em Marcar na timeline.")
        self.btn_mark.set_enabled(bool(found))
        self._render()

    def _render(self):
        if not hasattr(self, "list"):
            return
        for child in self.list.winfo_children():
            child.destroy()
        if not self.result:
            self.count_label.config(text="")
            tk.Label(self.list, text="Nenhuma análise ainda.", bg=PANEL, fg=G("#6a6a6a"), font=(FONT, 10),
                     anchor="w").pack(fill="x", padx=8, pady=6)
            return
        found = [c for c in self.result if c.found]
        self.count_label.config(text=f"{len(found)} de {len(self.result)}")
        n = 0
        for c in self.result:
            hexc = HEX.get(chapter_color(self.color, n), ACCENT)
            n += 1 if c.found else 0
            row = RoundFrame(self.list, CARD, radius=10, padx=10, pady=6)
            row.pack(fill="x", pady=2, padx=2)
            tag = tk.Canvas(row.inner, width=6, height=30, bg=CARD, highlightthickness=0)
            tag.pack(side="left", padx=(0, 10))
            tag.create_rectangle(0, 0, 6, 30, fill=hexc if c.found else BORDER, width=0)
            txt = tk.Frame(row.inner, bg=CARD)
            txt.pack(side="left", fill="x", expand=True)
            tk.Label(txt, text=c.title, bg=CARD, fg=TEXT if c.found else MUTED, font=(FONT, 10, "bold"),
                     anchor="w").pack(fill="x")
            if c.found:
                sub = f"{chapters.fmt(c.start)} – {chapters.fmt(c.end)}  ·  {chapters.fmt(c.end - c.start)}"
                if self.copy_chapters:
                    sub += f"  ·  {int(c.score * 100)}% da copy na fala"
                color = MUTED
            else:
                sub, color = "não aparece na fala da timeline (ficou de fora da decupagem?)", CUT_FG
            tk.Label(txt, text=sub, bg=CARD, fg=color, font=(FONT, 8), anchor="w").pack(fill="x")

    # ---------- marcadores ----------
    def mark(self):
        found = [c for c in self.result if c.found and c.end > c.start]
        if not found:
            return
        app_name, seq = self.result_seq
        editor = EDITOR_NAMES.get(app_name, "Premiere")
        job = {"sequenceId": seq, "color": max(0, self.color),
               "markers": [{"start": c.start, "end": c.end, "name": c.title,
                            "color": chapter_color(self.color, i - 1),
                            "comment": f"capítulo {i}" + (f" · {int(c.score * 100)}% da copy" if self.copy_chapters else "")}
                           for i, c in enumerate(found, start=1)]}
        self.btn_mark.set_enabled(False)
        self.status.set(f"Criando os marcadores no {editor}…")
        done = lambda result: self.root.after(0, lambda: self._marked(result, editor))

        if app_name == "filmcraft":
            threading.Thread(target=lambda: done(self.host.cut.filmcraft.set_markers(job["markers"], seq)),
                             daemon=True).start()
        elif app_name == "resolve":
            # o DaVinci só aceita chamadas da thread dele: vai pela fila do Autocut
            cut = self.host.cut
            cut._resolve_jobs.put((lambda: cut.resolve.set_markers(job["markers"], seq), done))
        else:
            threading.Thread(target=lambda: done(self.host.cut.premiere.request(
                {"cmd": "set_markers", "job": job}, timeout=60)), daemon=True).start()

    def _marked(self, result, editor):
        self.btn_mark.set_enabled(True)
        if not result.get("ok"):
            messagebox.showerror("Jrector", f"O {editor} não criou os marcadores: {result.get('error', '')}")
            self.status.set("Os marcadores não foram criados.")
            return
        text = f"Pronto: {result.get('added', 0)} marcadores de capítulo em “{result.get('sequence', '')}”"
        if result.get("removed"):
            text += f" (substituíram {result['removed']} do CapMarker de antes)"
        self.status.set(text + ".")

    def save_state(self):
        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            with open(CONFIG_FILE, "w", encoding="utf-8") as fh:
                json.dump({"avg": int(self.avg.get()), "quality": self.quality, "color": self.color}, fh)
        except OSError:
            pass
