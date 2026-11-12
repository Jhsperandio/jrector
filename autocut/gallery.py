"""Jrector · Galeria: biblioteca de presets em pastas do computador (zoom, transição, camada de ajuste, SFX, MOGRT).

Tudo fica numa pasta local (Documentos\\Jrector\\Galeria), uma subpasta por categoria. O que você coloca ou tira
dessa pasta aparece/some na Galeria sozinho, em qualquer projeto. Tipos de arquivo:
  .prproj  sequência salva pelo Jrector (os clipes dela entram no cursor, com efeitos e keyframes)
  .mogrt   Motion Graphics Template
  .jzoom   zoom do DaVinci (o Fusion de um Adjustment Clip: ferramentas, valores e keyframes)
  áudio    SFX (.wav .mp3 .aif .m4a .ogg .flac)
  vídeo / imagem  overlays (.mov .mp4 .png .jpg …)
"""
import gzip
import json
import os
import glob
import re
import shutil
import tempfile
import subprocess
import threading
import time
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from . import preview, zoompreset
from .app import (G, ON_FG, TStringVar, tr, ACCENT, ACCENT_HOVER, TAB_ON, TAB_ON_HOVER, BG, BORDER, CARD, CONFIG_DIR, FIELD, FONT, MARGIN_FG, MUTED, PANEL, TEXT,
                  ResizeGrip, RoundFrame, Slider, ThinScrollbar, Toggle, info_icon, make_button)

LIB_DIR = os.path.join(os.path.expanduser("~"), "Documents", "Jrector", "Galeria")
CONFIG_FILE = os.path.join(CONFIG_DIR, "gallery.json")
PROJECT_FOLDER = "Jrector Galeria"   # nome da pasta da Galeria dentro da pasta do projeto (pasta padrão)
DEFAULT_FOLDERS = ("Zooms", "Transições", "Camadas de ajuste", "SFX", "MOGRT")
AUDIO = {".wav", ".mp3", ".aif", ".aiff", ".m4a", ".ogg", ".flac"}
VISUAL = {".mov", ".mp4", ".mxf", ".avi", ".webm", ".png", ".jpg", ".jpeg", ".gif", ".psd", ".tif", ".tiff"}
MARK_LANE = 14   # altura da faixa do marcador, embaixo da barra de tempo
WHERE = [("cursor", "No cursor"), ("selected", "No clipe selecionado"), ("replace", "Substituir selecionados")]
KIND_INFO = {"sequence": ("Sequência", "#4a8ef0"), "mogrt": ("MOGRT", "#b46bd6"),
             "audio": ("SFX", "#3fae6f"), "visual": ("Mídia", "#f0883e"), "dvzoom": ("Zoom DaVinci", "#e0b03a"),
             "dvadj": ("Adjustment Clip", "#e0b03a")}
ZOOM_KINDS = ("dvzoom", "dvadj")   # zoom do DaVinci: Escala = força, Tempo = duração, sem posição nem trecho


def kind_of(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".prproj":
        return "sequence"
    if ext == ".mogrt":
        return "mogrt"
    if ext == zoompreset.EXT:
        return "dvzoom"
    if ext in AUDIO:
        return "audio"
    if ext in VISUAL:
        return "visual"
    return None


def sequence_ids(path):
    """IDs das sequências dentro de um .prproj (XML compactado): o Premiere importa por esses IDs."""
    try:
        with gzip.open(path) as fh:
            text = fh.read().decode("utf-8", "replace")
    except OSError:
        return []
    return list(dict.fromkeys(re.findall(r'<Sequence ObjectUID="([0-9a-fA-F-]{36})"', text)))


def find_project_gallery(prproj):
    """Pasta "Jrector Galeria" do projeto: ao lado do .prproj ou até 3 pastas acima, direto dentro delas ou um nível
    abaixo (ex.: Pasta Padrão/Jrector Galeria, Pasta Padrão/0. Assets/Jrector Galeria). A mais perto vence."""
    if not prproj:
        return None
    want = PROJECT_FOLDER.lower()
    d = os.path.dirname(prproj)
    for _ in range(4):
        try:
            subs = [os.path.join(d, n) for n in os.listdir(d) if os.path.isdir(os.path.join(d, n))]
        except OSError:
            subs = []
        for sub in subs:
            if os.path.basename(sub).lower() == want:
                return sub
        for sub in subs:
            try:
                for n in os.listdir(sub):
                    if n.lower() == want and os.path.isdir(os.path.join(sub, n)):
                        return os.path.join(sub, n)
            except OSError:
                continue
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return None


def scan(project_dir=None):
    """Itens da galeria: só a pasta "Jrector Galeria" do projeto aberto. [{key, name, kind, category, path, mtime, source}]"""
    if project_dir and os.path.isdir(project_dir):
        return _scan_dir(project_dir, "projeto")
    return []


def _scan_dir(base, source):
    items = []
    for d, dirs, files in os.walk(base):
        # pastas de prévia que o Premiere cria ao abrir um preset não são itens
        dirs[:] = sorted(x for x in dirs if not x.startswith("Adobe Premiere Pro "))
        rel = os.path.relpath(d, base)
        category = "" if rel == "." else rel.split(os.sep)[0]
        for f in sorted(files):
            path = os.path.join(d, f)
            kind = kind_of(path)
            if not kind or f.lower().endswith((".preview.mp4", ".preview.mov")):   # prévia de uma sequência salva
                continue
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                continue
            prefix = "lib:" if source == "geral" else "proj:"
            items.append({"key": prefix + os.path.relpath(path, base), "name": os.path.splitext(f)[0],
                          "kind": kind, "category": category or "Geral", "path": path, "mtime": mtime,
                          "source": source})
    return items


def signature(project_dir=None):
    """muda quando qualquer arquivo da galeria (geral ou do projeto) muda (para sincronizar sozinho)"""
    sig = []
    for d, _, files in (os.walk(project_dir) if project_dir else ()):
        for f in files:
            try:
                st = os.stat(os.path.join(d, f))
                sig.append((d, f, st.st_mtime, st.st_size))
            except OSError:
                pass
    return hash((project_dir, tuple(sorted(sig))))


class Gallery:
    def __init__(self, root, parent, host):
        self.root, self.parent, self.host = root, parent, host
        self.prproj = None        # projeto aberto no Premiere
        self.project_dir = None   # pasta "Jrector Galeria" desse projeto (achada sozinha): a Galeria é ela
        self.items = []
        self.tree = []            # pastas de "Jrector Galeria" no painel de projeto (ordem e sequências de lá)
        self._sig = signature()
        self.category = "Todas"
        try:
            with open(CONFIG_FILE, encoding="utf-8") as fh:
                cfg = json.load(fh)
        except (OSError, ValueError):
            cfg = {}
        self.mirror = tk.BooleanVar(value=cfg.get("mirror", True))   # espelhar a pasta no projeto do Premiere
        self.copy = tk.BooleanVar(value=cfg.get("copy", True))       # copiar o que usar para a pasta do projeto
        self.starts = cfg.get("starts", {})          # ponto de início escolhido na prévia, por item (s)
        self.ends = cfg.get("ends", {})              # ponto de fim (s); sem fim = até o final do arquivo
        self.gains = cfg.get("gains", {})            # volume ao inserir (dB)
        self.marks = cfg.get("marks", {})            # marcador de sincronia (s): é ele que cai no cursor
        self.scales = cfg.get("scales", {})          # escala ao inserir (%), para vídeo, MOGRT e sequência
        self.times = cfg.get("times", {})            # tempo do preset de sequência (%): 200 = dura o dobro
        self.dv_curves = cfg.get("dv_curves", {})    # curva do zoom de cada Adjustment Clip do DaVinci (já inserido)
        self.time_var = tk.DoubleVar(value=100.0)
        self.scale = tk.DoubleVar(value=100.0)
        self.positions = cfg.get("positions", {})    # posição ao inserir: [x, y] em % do quadro (0 = centro)
        self.posx, self.posy = tk.DoubleVar(value=0.0), tk.DoubleVar(value=0.0)
        # prévia por cima do quadro atual do projeto (exportado do Premiere no cursor)
        self.on_frame = tk.BooleanVar(value=bool(cfg.get("on_frame", False)))
        self.bg = self.bg_path = None
        self._bg_t, self._bg_busy = 0.0, False
        self.proj_prev = {}                          # prévia de sequência renderizada sobre o quadro do projeto
        self.zoom_anim = tk.BooleanVar(value=bool(cfg.get("zoom_anim", True)))   # MOGRT: aproxima na animação
        self._crop_thumbs = {}
        self._auto_render = set()
        self._cards = {}
        self._watching = False
        self._key = None              # projeto aberto (o .prproj, ou "davinci:<nome>")
        self.dv_project = None        # projeto aberto no DaVinci (quando não tem Premiere)
        self._dv_found, self._dv_t, self._dv_busy = {}, 0.0, False
        self._finding = False         # procurando a pasta do projeto em segundo plano
        self._dv_tree, self._dv_media = {}, {}   # por projeto do DaVinci: pastas do Media Pool e pasta do projeto
        self._user_stopped = False
        self._rendering = set()
        self._last_pos = 0.0
        self.gain = tk.DoubleVar(value=0.0)
        self._drag_mark = "start"
        self.where = cfg.get("where", "cursor")      # onde inserir: cursor, clipe selecionado ou substituir
        self.meta = {}                               # miniatura / duração / forma de onda de cada item
        self._thumbs = {}
        self._meta_job = False
        self.selected = None
        self.player = preview.Player(root)
        self.card_size = tk.DoubleVar(value=float(cfg.get("card_size", 200)))   # largura dos cartões da lista
        self._cols = 3
        self._synced = None      # (projeto, assinatura da pasta) da última sincronização
        self._syncing = False
        self.query = tk.StringVar()
        self.status = TStringVar(value="Clique para pré-visualizar · duplo clique (ou atalho) para inserir.")
        self._build()
        self.query.trace_add("write", lambda *_: self._render())
        self.root.after(2000, self._watch)

    # ---------- interface ----------
    def _build(self):
        r = self.parent
        head = tk.Frame(r, bg=BG)
        head.pack(fill="x", padx=16, pady=(12, 4))
        tk.Label(head, text="Galeria de presets", bg=BG, fg=TEXT, font=(FONT, 13, "bold")).pack(side="left")
        info_icon(head, "A Galeria é a pasta “Jrector Galeria” do projeto aberto no Premiere (ao lado do .prproj ou até 3 "
                        "pastas acima). Uma subpasta por categoria. Colocou um arquivo lá (SFX, MOGRT, vídeo) e ele "
                        "aparece aqui na hora; fechou o projeto, a lista esvazia. Para zoom, transição ou camada de "
                        "ajuste: monte numa sequência e use “Salvar sequência”.",
                  BG).pack(side="left", padx=6)
        make_button(head, "Abrir pasta", self.open_folder, small=True).pack(side="right")
        self.save_btn = make_button(head, "+ Salvar sequência", self.save_preset, primary=True, small=True)
        self.save_btn.pack(side="right", padx=6)

        box = RoundFrame(r, FIELD, radius=12, padx=10, pady=4, outline=BORDER)
        box.pack(fill="x", padx=16, pady=(6, 0))
        tk.Label(box.inner, text="⌕", bg=FIELD, fg=MUTED, font=(FONT, 12)).pack(side="left")
        tk.Entry(box.inner, textvariable=self.query, bg=FIELD, fg=TEXT, insertbackground=TEXT, relief="flat",
                 font=(FONT, 11), highlightthickness=0).pack(side="left", fill="x", expand=True, padx=6, pady=5)

        self.cats = tk.Frame(r, bg=BG)
        self.cats.pack(fill="x", padx=16, pady=(8, 0))
        wrow = tk.Frame(r, bg=BG)
        wrow.pack(fill="x", padx=16, pady=(6, 0))
        tk.Label(wrow, text="Inserir", bg=BG, fg=MUTED, font=(FONT, 9, "bold")).pack(side="left", padx=(0, 8))
        seg = RoundFrame(wrow, CARD, radius=12, padx=3, pady=3, fill_x=False)
        seg.pack(side="left")
        self.where_buttons = {}
        for key, label in WHERE:
            b = make_button(seg.inner, label, lambda k=key: self._set_where(k), small=True)
            b.pack(side="left", padx=1)
            self.where_buttons[key] = b
        self._set_where(self.where, save=False)
        # tamanho dos cartões: menor = mais itens por linha
        Slider(wrow, self.card_size, 90, 320, 10, BG, height=20).pack(side="right")
        tk.Label(wrow, text="Tamanho", bg=BG, fg=MUTED, font=(FONT, 9, "bold")).pack(side="right", padx=(12, 6))
        self.card_size.trace_add("write", lambda *_: self._resize_cards())

        foot = tk.Frame(r, bg=BG)
        foot.pack(side="bottom", fill="x", padx=16, pady=(6, 12))
        self.foot = foot
        row = tk.Frame(foot, bg=BG)
        row.pack(fill="x", pady=(0, 4))
        Toggle(row, self.mirror, BG, command=self._mirror_changed).pack(side="left")
        tk.Label(row, text="Criar as pastas da Galeria no painel de projeto e importar os arquivos sozinho", bg=BG,
                 fg=TEXT, font=(FONT, 9)).pack(side="left", padx=8)
        prow = tk.Frame(foot, bg=BG)
        prow.pack(fill="x", pady=(0, 4))
        self.proj_label = tk.Label(prow, text="", bg=BG, fg=MUTED, font=(FONT, 8), anchor="w", justify="left",
                                   wraplength=560)
        self.proj_label.pack(side="left", fill="x", expand=True)
        self.btn_proj = make_button(prow, "Abrir", lambda: self.project_dir and subprocess.Popen(
            ["explorer", self.project_dir]), small=True)
        self._project_label()
        tk.Label(foot, textvariable=self.status, bg=BG, fg=MUTED, font=(FONT, 9), anchor="w", justify="left",
                 wraplength=640).pack(fill="x")
        self._build_preview(r)

        gbox = RoundFrame(r, PANEL, radius=16, padx=6, pady=8, stretch=True)
        gbox.pack(fill="both", expand=True, padx=16, pady=(8, 0))
        self.canvas = tk.Canvas(gbox.inner, bg=PANEL, highlightthickness=0)
        sb = ThinScrollbar(gbox.inner, self.canvas.yview, PANEL)
        self.canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.grid = tk.Frame(self.canvas, bg=PANEL)
        win = self.canvas.create_window(0, 0, window=self.grid, anchor="nw")
        self.grid.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: (self.canvas.itemconfigure(win, width=e.width),
                                                   self._resize_cards(save=False)))
        self.root.bind_all("<MouseWheel>", lambda e: self.canvas.yview_scroll(-1 if e.delta > 0 else 1, "units")
                           if str(e.widget).startswith(str(self.canvas)) else None, add="+")
        self._render()

    def _categories(self):
        """as abas seguem as pastas de "Jrector Galeria" no painel de projeto, na mesma ordem; depois as do disco"""
        cats = [b["name"] for b in self.tree]
        for c in sorted({i["category"] for i in self.items}):
            if c not in cats:
                cats.append(c)
        return ["Todas"] + cats

    def _render(self):
        for child in self.cats.winfo_children():
            child.destroy()
        for c in self._categories():
            n = sum(1 for i in self.items if c in ("Todas", i["category"]))
            b = make_button(self.cats, f"{c} {n}" if n else c, lambda c=c: self._set_category(c), small=True)
            on = c == self.category
            b.set_colors(TAB_ON if on else CARD, ON_FG if on else MUTED, hover=TAB_ON_HOVER if on else BORDER)
            b.pack(side="left", padx=(0, 4), pady=2)
        for child in self.grid.winfo_children():
            child.destroy()
        self._cards = {}
        self._load_meta()
        q = self.query.get().strip().lower()
        shown = [i for i in self.items if self.category in ("Todas", i["category"])
                 and (not q or q in i["name"].lower() or q in i["category"].lower())]
        if not shown:
            if not self.prproj and not self.dv_project:
                msg = "Abra um projeto no Premiere ou no DaVinci: a Galeria mostra a pasta “Jrector Galeria” dele."
            elif not self.project_dir:
                msg = ("Este projeto não tem uma pasta “Jrector Galeria” (nem ao lado do .prproj, nem até 3 pastas acima). "
                       "Use “Abrir pasta” para criar uma ao lado do projeto.")
            elif not self.items:
                msg = ("A pasta “Jrector Galeria” do projeto está vazia. Coloque SFX, MOGRTs e vídeos nela, ou monte um "
                       "zoom/transição numa sequência e clique em “+ Salvar sequência”.")
            else:
                msg = "Nada encontrado."
            tk.Label(self.grid, text=msg, bg=PANEL, fg=G("#6a6a6a"), font=(FONT, 10), wraplength=520,
                     justify="left").pack(anchor="w", padx=10, pady=10)
            return
        bound = self._bound_keys()
        size = float(self.card_size.get())
        cols = self._cols = self._fit_cols()
        th = max(40, round(size * 0.42))   # altura da miniatura acompanha o tamanho do cartão
        for col in range(12):
            self.grid.columnconfigure(col, weight=0, uniform="")
        for n, it in enumerate(shown):
            label, color = KIND_INFO[it["kind"]]
            card = tk.Frame(self.grid, bg=CARD, cursor="hand2", highlightthickness=1, highlightbackground=CARD)
            self._cards[it["key"]] = card
            card.grid(row=n // cols, column=n % cols, padx=4, pady=4, sticky="nsew")
            self.grid.columnconfigure(n % cols, weight=1, uniform="g")
            stripe = tk.Frame(card, bg=color, height=4)
            stripe.pack(fill="x")
            thumb = tk.Canvas(card, height=th, bg=G("#0b0b0b"), highlightthickness=0)
            thumb.pack(fill="x", padx=6, pady=(6, 0))
            thumb.bind("<Configure>", lambda e, c=thumb, it=it: self._draw_thumb(c, it))
            if it["key"] == (self.selected or {}).get("key"):
                card.config(highlightbackground=ACCENT)
            name = tk.Label(card, text=it["name"], bg=CARD, fg=TEXT, font=(FONT, 10, "bold"), anchor="w",
                            justify="left", wraplength=max(80, size - 30))
            name.pack(fill="x", padx=8, pady=(6, 0))
            sub = f"{label} · {it['category']}"
            if it["key"] in bound:
                sub += f"  ·  ⌨ {bound[it['key']]}"
            meta = tk.Label(card, text=sub, bg=CARD, fg=MUTED, font=(FONT, 8), anchor="w")
            meta.pack(fill="x", padx=8, pady=(2, 8))
            for w in (card, stripe, thumb, name, meta):
                w.bind("<Button-1>", lambda e, it=it: self.select(it))
                w.bind("<Double-Button-1>", lambda e, it=it: self.insert(it))
                w.bind("<Button-3>", lambda e, it=it: self._menu(e, it))
                w.bind("<Enter>", lambda e, c=card: c.config(highlightbackground=ACCENT), add="+")
                w.bind("<Leave>", lambda e, c=card, it=it: c.config(
                    highlightbackground=ACCENT if it["key"] == (self.selected or {}).get("key") else CARD), add="+")

    def _set_category(self, c):
        self.category = c
        self._render()

    def _bound_keys(self):
        finder = getattr(self.host, "effects", None)
        binds = finder.cache.get("bindings", []) if finder else []
        return {b["key"]: b["label"] for b in binds}

    def _menu(self, event, it):
        m = tk.Menu(self.root, tearoff=0, bg=CARD, fg=TEXT, activebackground=ACCENT, activeforeground="white",
                    relief="flat", font=(FONT, 10))
        m.add_command(label="Inserir", command=lambda: self.insert(it))
        m.add_command(label="Pré-visualizar", command=lambda: self.select(it))
        m.add_command(label="Definir atalho de tecla…", command=lambda: self.bind_key(it))
        if it.get("projectSeqId") or it.get("dvId") or it["key"][:3] == "pm:":   # mora no projeto: renomeia/apaga lá
            m.tk_popup(event.x_root, event.y_root)
            return
        m.add_separator()
        m.add_command(label="Renomear…", command=lambda: self.rename(it))
        m.add_command(label="Mostrar na pasta", command=lambda: subprocess.Popen(["explorer", "/select,", it["path"]]))
        m.add_command(label="Apagar", command=lambda: self.delete(it))
        m.tk_popup(event.x_root, event.y_root)

    # ---------- sincronização com a pasta ----------
    def _project_label(self):
        n = len(self.items)
        if self.project_dir:
            where = f"DaVinci · {self.dv_project}" if self.dv_project and not self.prproj else "projeto"
            self.proj_label.config(text=f"Pasta da Galeria ({where}): {self.project_dir}  ·  {n} item(ns)",
                                   fg=MARGIN_FG)
            self.btn_proj.pack(side="right")
        else:
            self.btn_proj.pack_forget()
            self.proj_label.config(fg=MUTED, text=(
                "Este projeto não tem uma pasta “Jrector Galeria” por perto." if self.prproj
                else (f"O projeto do DaVinci ainda não tem a pasta “Jrector Galeria”: clique em Abrir pasta para criar em "
                      f"{self._dv_media[self.dv_project]}.") if self._dv_media.get(self.dv_project)
                else "Procurando a pasta da Galeria do projeto do DaVinci…" if self.dv_project
                else "Nenhum projeto aberto no Premiere, no DaVinci ou no FilmCraft."))

    def _check_project(self):
        """o projeto aberto mudou? acha a pasta "Jrector Galeria" dele (Premiere: perto do .prproj;
        DaVinci: perto da pasta do projeto, a "Project Media Location"). Com os dois abertos, vale o editor
        que o Jrector está usando (o mesmo do Autocut)."""
        cut = self.host.cut
        on_davinci = (cut.link_state or {}).get("app") == "resolve"
        label = "+ Salvar zoom" if on_davinci else "+ Salvar sequência"
        if getattr(self, "_save_label", None) != label:
            self._save_label = label
            self.save_btn.set_text(label)
        # FilmCraft: a pasta "Jrector Galeria" fica perto do .fcproj, como no Premiere
        on_filmcraft = (cut.link_state or {}).get("app") == "filmcraft"
        state = None if on_davinci else cut.link_state if on_filmcraft else cut.premiere.snapshot()
        prproj = (state or {}).get("path") or None
        dv = None
        if not prproj:
            rs = getattr(cut, "_resolve_state", None)
            if rs and not rs.get("error") and rs.get("project"):
                dv = rs["project"]
                self._poll_davinci(dv)
        key = prproj or (f"davinci:{dv}" if dv else None)
        if dv:
            found = self._dv_found.get(dv)
            self._set_project(key, prproj, dv, found, signature(found) if found != self.project_dir else None)
            return
        if key == self._key and (not prproj or self.project_dir is None) \
                and not (self.project_dir is None and prproj and int(time.monotonic()) % 10 == 0):
            return   # nada mudou (sem pasta: procura de novo a cada ~10 s, ela pode ter sido criada agora)
        if self._finding:
            return
        # o projeto costuma estar no Google Drive: conferir a pasta e procurar outra leva segundos e não pode travar a
        # tela, então vai em segundo plano e volta por _set_project
        self._finding = True
        old = self.project_dir if key == self._key else None

        def work():
            found, sig = None, None
            try:
                found = old if old and os.path.isdir(old) else find_project_gallery(prproj)
                sig = signature(found) if found != self.project_dir else None
            except Exception:  # noqa: BLE001
                pass
            finally:
                self.root.after(0, lambda: self._set_project(key, prproj, None, found, sig))

        threading.Thread(target=work, daemon=True).start()

    def _set_project(self, key, prproj, dv, found, sig):
        if dv is None:
            self._finding = False
        changed = key != self._key or found != self.project_dir
        self._key, self.prproj, self.dv_project = key, prproj, dv
        if changed:
            self.project_dir = found
            self._sig = sig if sig is not None else signature(found)
            self.reload()   # fechou o projeto: a lista esvazia; abriu outro: mostra a pasta dele
        self._project_label()

    def _poll_davinci(self, dv):
        """pede ao DaVinci (no máximo a cada 5 s) a pasta do projeto e as pastas de "Jrector Galeria" do Media Pool"""
        if self._dv_busy or (dv in self._dv_found and time.time() - self._dv_t < 5):
            return
        self._dv_busy = True
        cut = self.host.cut

        def done(res):   # roda na fila do DaVinci (fora da tela)
            found, media = None, ""
            if res.get("ok"):
                media = res.get("media_location") or ""
                # mesma busca do Premiere: ao lado da pasta do projeto ou até 3 pastas acima
                found = find_project_gallery(os.path.join(media, "_.drp")) if media else None
                self._dv_tree[dv] = res.get("bins") or []
            if not found and not media and os.path.isdir(LIB_DIR):
                found = LIB_DIR   # projeto sem pasta definida no DaVinci: a Galeria geral do computador
            self._dv_media[dv] = media
            self._dv_found[dv], self._dv_t, self._dv_busy = found, time.time(), False
        cut._resolve_jobs.put((cut.resolve.gallery_state, done))

    def _project_root(self):
        """onde copiar: a "Jrector Galeria" do projeto, ou uma nova ao lado do .prproj (DaVinci: na pasta do projeto)"""
        dv_media = self._dv_media.get(self.dv_project) if self.dv_project and not self.prproj else ""
        if self.project_dir and not (dv_media and self.project_dir == LIB_DIR):
            return self.project_dir
        if not self.prproj and not dv_media:
            return None
        root = os.path.join(dv_media or os.path.dirname(self.prproj), PROJECT_FOLDER)
        os.makedirs(root, exist_ok=True)
        self.project_dir = root
        self.root.after(0, self._project_label)
        return root

    def _copy_to_project(self, it):
        """copia um arquivo da Galeria geral para a pasta do projeto (só SFX e mídia; uma vez) e devolve o caminho"""
        if not self.copy.get() or it.get("source") != "geral" or it["kind"] not in ("audio", "visual"):
            return it["path"]
        root = self._project_root()
        if not root:
            return it["path"]
        dst = os.path.join(root, it["category"], os.path.basename(it["path"]))
        try:
            if not os.path.exists(dst) or os.path.getsize(dst) != os.path.getsize(it["path"]):
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(it["path"], dst)
            return dst
        except OSError:
            return it["path"]

    def _watch(self):
        self.root.after(2000, self._watch)
        self._check_project()
        if self._watching:
            return
        self._watching = True
        project_dir = self.project_dir

        # Ler as pastas do painel de projeto é um comando no Premiere (que ainda relê o script da extensão): a
        # cada 2 s ele chegava no meio das edições e o Premiere travava ao remover algo da timeline. Agora só com
        # a Galeria aberta (a cada 5 s) ou, fechada, a cada 30 s (o Finder também usa os presets do projeto).
        now = time.monotonic()
        visible = getattr(self.host, "current", None) == "gallery"
        fetch = now - getattr(self, "_tree_at", 0.0) >= (5 if visible else 30) or project_dir != getattr(
            self, "_tree_dir", None)
        if fetch:
            self._tree_at, self._tree_dir = now, project_dir

        def work():   # varrer as pastas (o projeto pode estar no Google Drive) não pode travar a tela
            try:
                sig = signature(project_dir)
            except Exception:  # noqa: BLE001
                sig = self._sig
            try:
                if fetch:
                    self._fetch_tree()
            except Exception:  # noqa: BLE001 - o Premiere pode estar ocupado
                pass

            def done():
                self._watching = False
                if project_dir != self.project_dir:
                    return
                if sig != self._sig:
                    self._sig = sig
                    self.reload()
                self.sync_project()
            self.root.after(0, done)
        threading.Thread(target=work, daemon=True).start()

    def _save_cfg(self):
        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            with open(CONFIG_FILE, "w", encoding="utf-8") as fh:
                json.dump({"mirror": self.mirror.get(), "copy": self.copy.get(), "starts": self.starts,
                           "ends": self.ends, "gains": self.gains, "marks": self.marks, "scales": self.scales, "times": self.times, "dv_curves": self.dv_curves,
                           "positions": self.positions, "on_frame": self.on_frame.get(),
                           "zoom_anim": self.zoom_anim.get(), "card_size": self.card_size.get(),
                           "where": self.where}, fh)
        except OSError:
            pass

    def _set_where(self, key, save=True):
        self.where = key if key in dict(WHERE) else "cursor"
        for k, b in self.where_buttons.items():
            on = k == self.where
            b.set_colors(TAB_ON if on else CARD, ON_FG if on else MUTED, hover=TAB_ON_HOVER if on else BORDER)
        if save:
            self._save_cfg()

    # ---------- miniaturas ----------
    def _tools(self):
        try:
            return self.host.cut.tools()
        except RuntimeError:
            return None, None

    def _load_meta(self):
        """gera em segundo plano a miniatura / forma de onda de quem ainda não tem"""
        missing = [it for it in self.items if it["key"] not in self.meta and it["kind"] != "dvadj"
                   and (it["kind"] != "sequence" or preview.preview_file(it["path"]))]   # sequência: só com prévia
        if not missing or self._meta_job:
            return
        ffmpeg, ffprobe = self._tools()
        if not ffmpeg:
            return
        self._meta_job = True

        def work():
            for it in missing:
                try:
                    m = self._zoom_meta(it["path"]) if it["kind"] == "dvzoom" else preview.info(it["path"], ffmpeg,
                                                                                              ffprobe)
                except Exception:  # noqa: BLE001 - arquivo estranho: fica sem miniatura
                    m = None
                self.meta[it["key"]] = m or {}
            def done():
                self._meta_job = False
                self._render()
                if self.selected:
                    self._show_preview(self.selected)
            self.root.after(0, done)

        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _zoom_meta(path):
        """curva de tamanho e duração de um .jzoom (para a miniatura)"""
        pre = zoompreset.load(path)
        return {"curve": zoompreset.size_curve(pre), "frames": zoompreset.length(pre), "fps": pre.get("fps") or 24}

    def _zoom_curve(self, c, it, m, w, h, big):
        """desenha o zoom como curva: tamanho (altura) no tempo; na prévia grande, com a força e o tempo escolhidos"""
        color = KIND_INFO["dvzoom"][1]
        if it["kind"] == "dvadj":
            m = self.dv_curves.get(it["key"]) or {}
        curve = m.get("curve") or []
        if len(curve) < 2:
            self._zoom_icon(c, w // 2, h // 2 - (4 if it["kind"] == "dvadj" else 0), 13 if big else 10, color)
            if it["kind"] == "dvadj":
                fps = float(it.get("fps") or 24)
                frames = it.get("frames") or 0
                c.create_text(w // 2, h // 2 + (26 if big else 18), fill=MUTED, font=(FONT, 9 if big else 8),
                              text=f"{frames / fps:.2f} s" if frames else "")
                if big:
                    c.create_text(10, 10, anchor="nw", fill=MUTED, font=(FONT, 9),
                                  text="Adjustment Clip do Media Pool (com o zoom dele) · entra no cursor, numa trilha "
                                       "acima dos clipes")
            return
        strength = float(self.scales.get(it["key"], 100) or 100) / 100 if big else 1.0
        stretch = float(self.times.get(it["key"], 100) or 100) / 100 if big else 1.0
        pts = [(f * stretch, 1 + (v - 1) * strength) for f, v in curve]
        span = max(curve[-1][0], pts[-1][0]) or 1
        if it["kind"] == "dvadj" and it.get("frames"):   # o clipe inteiro: depois do último keyframe o zoom segura
            frames = float(it["frames"]) * float(m.get("fps") or 24) / float(it.get("fps") or m.get("fps") or 24)
            if frames > pts[-1][0]:
                pts = pts + [(frames, pts[-1][1])]
            span = max(span, frames)
        lo, hi = min(1.0, *(v for _, v in pts)), max(1.0, *(v for _, v in pts))
        hi = hi if hi - lo > 1e-6 else lo + 0.1
        pad = 14 if big else 8
        x = lambda f: pad + (w - 2 * pad) * f / span
        top = 32 if big else pad   # na prévia grande, espaço para o texto em cima
        y = lambda v: h - pad - (h - pad - top) * (v - lo) / (hi - lo)
        c.create_line(pad, y(1.0), w - pad, y(1.0), fill=BORDER, dash=(3, 3))
        coords = [xy for f, v in pts for xy in (x(f), y(v))]
        c.create_line(*coords, fill=color, width=3 if big else 2)
        for f, v in pts[:len(curve)]:   # pontos só nos keyframes
            r = 4 if big else 2.5
            c.create_oval(x(f) - r, y(v) - r, x(f) + r, y(v) + r, fill=color, outline="")
        if big:
            fps = float(m.get("fps") or 24)
            peak = max(pts, key=lambda p: abs(p[1] - 1))[1]
            where = ("entra no cursor, numa trilha acima dos clipes" if it["kind"] == "dvadj"
                     else "aplica no Fusion do Adjustment Clip selecionado no DaVinci")
            c.create_text(10, 10, anchor="nw", fill=MUTED, font=(FONT, 9),
                          text=f"Zoom até {peak * 100:.0f}% em {pts[len(curve) - 1][0] / fps:.2f} s · {where}")

    @staticmethod
    def _zoom_icon(c, x, y, r, color):
        """ícone de zoom: um quadro pequeno dentro de um maior, com as setas dos cantos"""
        c.create_rectangle(x - r, y - r * 0.7, x + r, y + r * 0.7, outline=color, width=2)
        c.create_rectangle(x - r * 0.45, y - r * 0.3, x + r * 0.45, y + r * 0.3, outline=color, width=2)
        for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
            c.create_line(x + sx * r * 0.45, y + sy * r * 0.3, x + sx * r * 0.85, y + sy * r * 0.6, fill=color, width=2)

    def _photo(self, png, sub=1):
        key = (png, sub)
        if key not in self._thumbs:
            try:
                img = tk.PhotoImage(file=png)
                self._thumbs[key] = img.subsample(sub) if sub > 1 else img
            except tk.TclError:
                self._thumbs[key] = None
        return self._thumbs[key]

    def _draw_thumb(self, c, it, big=False):
        c.delete("all")
        w, h = max(20, c.winfo_width()), max(20, c.winfo_height())
        m = self.meta.get(it["key"]) or {}
        _, color = KIND_INFO[it["kind"]]
        if it["kind"] in ZOOM_KINDS:
            self._zoom_curve(c, it, m, w, h, big)
            return
        if big and self.on_frame.get() and it["key"] in self.proj_prev:
            m = dict(m, thumb=self.proj_prev[it["key"]]["thumb"])
        if m.get("thumb"):
            look = self._look(it) if big else None
            zoomed = it["kind"] == "mogrt" and self.zoom_anim.get() and m.get("bbox") and m.get("preview_path") \
                and not (big and self.on_frame.get() and self.bg is not None)
            if zoomed:   # na lista também: o texto aparece grande
                img = self._crop_photo(m, big, h)
            elif big:
                img = self._look_photo(m["thumb"], look, m) if not preview.plain(look) else self._photo(m["thumb"], 1)
            else:
                img = self._photo(m["thumb"], max(2, -(-preview.VH // h)))   # cabe na altura do cartão
            if img:
                c.create_image(w // 2, h // 2, image=img)
        elif m.get("peaks"):
            self._wave(c, m["peaks"], 0, 0, w, h, color)
        else:
            icon = {"sequence": "▤", "mogrt": "T", "audio": "♪", "visual": "▣", "dvzoom": "", "dvadj": ""}[it["kind"]]
            c.create_text(w // 2, h // 2, text=icon, fill=color, font=(FONT, 20 if big else 16, "bold"))

    def _look_photo(self, png, look, m=None):
        try:
            from PIL import Image, ImageTk
            box, sharp = preview.zoomed_look(look)
            ffmpeg, _ = self._tools()
            if box and sharp is not None and m and m.get("preview_path") and ffmpeg:   # pedaço ampliado: recorta do original
                cut_png = preview.crop_thumb(m["preview_path"], box, ffmpeg, at=(m.get("duration") or 0) / 2)
                if cut_png:
                    png, look = cut_png, sharp
            img = Image.open(png)
            img = img.convert("RGBA" if "A" in img.getbands() else "RGB")
            if img.size != (preview.VW, preview.VH):
                img = img.resize((preview.VW, preview.VH))
            self._big = ImageTk.PhotoImage(preview.compose(img, look))
            return self._big
        except Exception:  # noqa: BLE001
            return self._photo(png, 1)

    def _crop_photo(self, m, big, h=None):
        h = min(preview.VH // 2, (h or preview.VH // 2) // 2 * 2)
        size = (preview.VW, preview.VH) if big else (round(h * 16 / 9 / 2) * 2, h)
        key = (m["preview_path"], tuple(m["bbox"]), size)
        if key not in self._crop_thumbs:
            ffmpeg, _ = self._tools()
            png = preview.crop_thumb(m["preview_path"], m["bbox"], ffmpeg, at=(m.get("duration") or 0) / 2, size=size) \
                if ffmpeg else ""
            try:
                self._crop_thumbs[key] = tk.PhotoImage(file=png) if png else self._photo(m["thumb"], 1 if big else 2)
            except tk.TclError:
                self._crop_thumbs[key] = self._photo(m["thumb"], 1 if big else 2)
        return self._crop_thumbs[key]

    def _look(self, it):
        """como a prévia monta o item: escala, posição e (se ligado) o quadro do projeto por baixo"""
        if not it or it["kind"] in ("audio",) + ZOOM_KINDS:
            return None
        m = self.meta.get(it["key"]) or {}
        dx, dy = self.positions.get(it["key"], (0, 0))
        look = {"scale": float(self.scales.get(it["key"], 100) or 100) / 100, "dx": dx / 100, "dy": dy / 100,
                "item": (m.get("w") or preview.VW, m.get("h") or preview.VH)}
        pp = self.proj_prev.get(it["key"]) if self.on_frame.get() else None
        if pp:   # renderizado sobre o quadro do projeto: o vídeo já é o resultado final (com escala e posição)
            return {"item": (pp.get("w") or preview.VW, pp.get("h") or preview.VH)}
        elif self.on_frame.get() and self.bg is not None and it["kind"] in ("visual", "mogrt"):
            look.update(bg=self.bg, seq=self.bg.size, fit=it["kind"] == "mogrt",
                        blend="alpha" if m.get("alpha") else ("screen" if it["kind"] == "mogrt" else "normal"))
        elif it["kind"] == "mogrt" and self.zoom_anim.get() and m.get("bbox"):
            # só para ver a animação de perto: escala e posição valem quando a prévia é sobre o quadro do projeto
            look.update(crop=m["bbox"], scale=1.0, dx=0.0, dy=0.0)
        return look

    def _zoom_toggled(self):
        self._save_cfg()
        self._crop_thumbs.clear()
        self._render()
        self._update_look()

    def _update_look(self):
        it = self.selected
        if not it:
            return
        self.player.look = self._look(it)
        if not self.player.playing:
            self._draw_thumb(self.p_view, it, big=True)
        elif preview.zoomed_look(self.player.look)[0] or preview.zoomed_look(self.player._frame_look)[0]:
            # o recorte é feito pelo ffmpeg: com escala/posição nova, recomeça a prévia (sem pressa)
            if getattr(self, "_replay_job", None):
                self.root.after_cancel(self._replay_job)
            self._replay_job = self.root.after(350, self._play_selected)

    def _pos_changed(self):
        x, y = int(round(float(self.posx.get()))), int(round(float(self.posy.get())))
        self.p_pos.config(text=f"{x}, {y}")
        if getattr(self, "_loading_gain", False) or not self.selected:
            return
        if x or y:
            self.positions[self.selected["key"]] = [x, y]
        else:
            self.positions.pop(self.selected["key"], None)
        self._update_look()
        if getattr(self, "_scale_job", None):
            self.root.after_cancel(self._scale_job)
        self._scale_job = self.root.after(500, self._save_cfg)

    def _center(self):
        self.posx.set(0.0)
        self.posy.set(0.0)

    def _drag_start(self, e):
        it = self.selected
        if not it or it["kind"] == "audio":
            self._drag = None
            return
        x, y = self.positions.get(it["key"], (0, 0))
        self._drag = (e.x, e.y, x, y)

    def _drag_move(self, e):
        if not getattr(self, "_drag", None) or not self.selected:
            return
        ex, ey, x, y = self._drag
        sw, sh = preview.screen_size(self._look(self.selected))
        self.posx.set(max(-100.0, min(100.0, x + (e.x - ex) / sw * 100)))
        self.posy.set(max(-100.0, min(100.0, y + (e.y - ey) / sh * 100)))

    # ---------- quadro do projeto ----------
    def _frame_toggled(self):
        self._save_cfg()
        if self.on_frame.get():
            self.refresh_frame()
        else:
            self._update_look()
            if self.selected and self.selected["kind"] == "sequence" and self.player.playing:
                self._play_selected()

    def refresh_frame(self, quiet=False):
        """pede ao Premiere o quadro da sequência ativa na posição do cursor"""
        cut = self.host.cut
        if not cut.premiere.connected():
            if not quiet:
                self.status.set("Abra o Premiere para ver a prévia sobre o quadro do projeto.")
            return
        if self._bg_busy:
            return
        self._bg_busy = True
        os.makedirs(preview.CACHE_DIR, exist_ok=True)
        out = os.path.join(preview.CACHE_DIR, f"quadro_{int(time.time() * 1000)}")

        def work():
            res = cut.premiere.request({"cmd": "call", "fn": "autocutLibFrame", "job": {"out": out}}, timeout=60)
            img, path = None, None
            if res.get("ok"):
                t = time.time()
                while time.time() - t < 15 and img is None:   # o Premiere grava o PNG em segundo plano
                    path = next((p for p in (out + ".png", out) if os.path.exists(p) and os.path.getsize(p) > 0), None)
                    if path:
                        try:
                            from PIL import Image
                            time.sleep(0.2)
                            img = Image.open(path)
                            img.load()
                            img = img.convert("RGB")
                        except Exception:  # noqa: BLE001 - ainda gravando
                            img = None
                    time.sleep(0.2)

            def done():
                self._bg_busy = False
                if img is None:
                    self.status.set("Não consegui pegar o quadro do projeto: " + (res.get("error") or "o Premiere não exportou."))
                    return
                old = self.bg_path
                self.bg, self.bg_path, self._bg_t = img, path, time.time()
                if old and old != path:
                    try:
                        os.remove(old)
                    except OSError:
                        pass
                self.proj_prev.clear()   # o quadro mudou: as prévias renderizadas nele ficaram velhas
                self._update_look()
                if self.player.playing and self.selected:
                    self.player.look = self._look(self.selected)
            self.root.after(0, done)

        threading.Thread(target=work, daemon=True).start()

    def _time_changed(self):
        v = int(round(float(self.time_var.get()) / 5) * 5)
        dur = self._duration()
        if self.selected and self.selected["kind"] == "dvzoom":
            m = self.meta.get(self.selected["key"]) or {}
            dur = float(m.get("frames") or 0) / float(m.get("fps") or 24)
        elif self.selected and self.selected["kind"] == "dvadj":
            dur = float(self.selected.get("frames") or 0) / float(self.selected.get("fps") or 24)
        self.p_time.config(text=f"{v}%" + (f"  ·  {dur * v / 100:.2f} s" if dur else ""))
        if getattr(self, "_loading_gain", False) or not self.selected \
                or self.selected["kind"] not in ("sequence",) + ZOOM_KINDS:
            return
        if v != 100:
            self.times[self.selected["key"]] = v
        else:
            self.times.pop(self.selected["key"], None)
        if self.selected["kind"] in ZOOM_KINDS:
            self._draw_thumb(self.p_view, self.selected, big=True)
        else:
            self.player.stretch = v / 100
        if getattr(self, "_time_job", None):
            self.root.after_cancel(self._time_job)
        self._time_job = self.root.after(500, self._save_cfg)

    def _scale_changed(self):
        v = int(round(float(self.scale.get()) / 5) * 5)
        self.p_scale.config(text=f"{v}%")
        if getattr(self, "_loading_gain", False) or not self.selected:
            return
        if v != 100:
            self.scales[self.selected["key"]] = v
        else:
            self.scales.pop(self.selected["key"], None)
        self._update_look()
        if getattr(self, "_scale_job", None):
            self.root.after_cancel(self._scale_job)
        self._scale_job = self.root.after(500, self._save_cfg)

    # ---------- prévia renderizada das sequências ----------
    def render_preview(self, it, on_frame=False):
        """o Premiere monta o preset sobre um vídeo de amostra e exporta; vira Nome.preview.mp4 ao lado do preset.
        on_frame: usa o quadro atual do projeto como amostra (a prévia fica só no cache)"""
        if not it or it["kind"] not in ("sequence", "mogrt") or it["key"] in self._rendering:
            return
        if on_frame and not self.bg_path:
            self.on_frame.set(True)
            self.status.set("Pegando o quadro do projeto… clique em “Renderizar no quadro” de novo em seguida.")
            self.refresh_frame()
            return
        frame = self.bg_path if on_frame else None
        cut = self.host.cut
        if not cut.premiere.connected():
            self.status.set("Abra o Premiere para gerar a prévia.")
            return
        ffmpeg, ffprobe = self._tools()
        epr = next(iter(sorted(glob.glob(r"C:\Program Files\Adobe\Adobe Premiere Pro *\MediaIO\systempresets\*"
                                         r"\H264 Match Source - High bitrate.epr"), reverse=True)), "")
        if not ffmpeg or not epr:
            self.status.set("Não achei o ffmpeg ou o preset de exportação H.264 do Premiere.")
            return
        self._rendering.add(it["key"])
        self.status.set(f"Renderizando “{it['name']}” no Premiere…")
        base_job = self.job_for(it)
        mogrt = it["kind"] == "mogrt"
        if mogrt:   # o tempo do gráfico: o trecho escolhido, ou a duração da prévia dele (até 20 s)
            st, en = self._trim(it) if self.meta.get(it["key"]) else (0.0, 0.0)
            full = float((self.meta.get(it["key"]) or {}).get("duration") or 5)
            base_job.update(length=min(20.0, (en or full) - st), maxLen=20)

        def work():
            res = {"ok": False}
            tmp = tempfile.mkdtemp(prefix="jrector_prev_")
            try:
                info = cut.premiere.request({"cmd": "call", "fn": "autocutLibInfo", "job": base_job}, timeout=120)
                if not info.get("ok"):
                    res = info
                    return
                w, h = int(info["width"]), int(info["height"])
                dur = float(info.get("length") or 3) + 1
                sample = os.path.join(tmp, "amostra.mp4")
                if mogrt and not frame:   # MOGRT: fundo preto (dá para achar onde a animação acontece)
                    src = ["-f", "lavfi", "-i", f"color=c=black:s={w}x{h}:d={dur:.2f},format=yuv420p"]
                elif frame:   # o quadro do projeto parado, do tamanho do preset
                    src = ["-loop", "1", "-i", frame, "-t", f"{dur:.2f}", "-vf",
                           f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},format=yuv420p"]
                else:
                    src = ["-f", "lavfi", "-i",
                           f"gradients=s={w}x{h}:c0=0x1e2a4a:c1=0xf0883e:c2=0x3fae6f:speed=0.03:d={dur:.2f},"
                           f"drawgrid=w={max(16, w // 8)}:h={max(16, h // 8)}:t=3:c=white@0.35,format=yuv420p"]
                subprocess.run([ffmpeg, "-v", "error", "-y"] + src +
                               ["-r", "30", "-c:v", "libx264", "-preset", "ultrafast", sample],
                               capture_output=True, creationflags=0x08000000)
                big = os.path.join(tmp, "render.mov")
                side = 1920 if mogrt else 640   # MOGRT: grande o bastante para aproximar no texto sem borrar
                res = cut.premiere.request({"cmd": "call", "fn": "autocutLibPreview",
                                            "job": dict(base_job, sample=sample, out=big, epr=epr,
                                                        onFrame=bool(frame))}, timeout=900)
                if res.get("ok") and os.path.exists(big):
                    small = os.path.splitext(it["path"])[0] + ".preview.mp4"
                    os.makedirs(os.path.dirname(small), exist_ok=True)
                    if frame:
                        small = os.path.join(preview.CACHE_DIR, f"no_quadro_{abs(hash(it['path']))}.mp4")
                    subprocess.run([ffmpeg, "-v", "error", "-y", "-i", big, "-vf",
                                    (f"scale='if(gt(iw,ih),{side},-2)':'if(gt(iw,ih),-2,{side})'"), "-c:v", "libx264",
                                    "-crf", "26", "-preset", "veryfast", "-c:a", "aac", "-b:a", "96k", small],
                                   capture_output=True, creationflags=0x08000000)
                    res["ok"] = os.path.exists(small)
                    if frame and res["ok"]:
                        thumb = small[:-4] + ".png"
                        subprocess.run([ffmpeg, "-v", "error", "-y", "-ss", f"{dur / 2:.2f}", "-i", small, "-frames:v",
                                        "1", "-vf", f"scale={preview.VW}:{preview.VH}:force_original_aspect_ratio=decrease,"
                                        f"pad={preview.VW}:{preview.VH}:(ow-iw)/2:(oh-ih)/2:color=0x101216", thumb],
                                       capture_output=True, creationflags=0x08000000)
                        pd, pv, pa = preview.probe(small, ffprobe)
                        pw, ph, _ = preview.stream_info(small, ffprobe)
                        res["proj"] = {"path": small, "thumb": thumb, "duration": pd, "video": pv, "audio": pa,
                                       "w": pw, "h": ph}
            finally:
                shutil.rmtree(tmp, ignore_errors=True)

                def done():
                    self._rendering.discard(it["key"])
                    if res.get("ok") and res.get("proj"):
                        self.proj_prev[it["key"]] = res["proj"]
                        self.status.set(f"✓ “{it['name']}” renderizado sobre o quadro do projeto.")
                        if self.selected is it:
                            self._show_preview(it)
                            self._play_selected()
                    elif res.get("ok"):
                        self.meta.pop(it["key"], None)
                        self.status.set(f"✓ Prévia de “{it['name']}” pronta.")
                        self._load_meta()
                    else:
                        self.status.set("Não deu para gerar a prévia: " + (res.get("error") or "erro no Premiere"))
                self.root.after(0, done)

        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _wave(c, peaks, x0, y0, w, h, color):
        """forma de onda num desenho só (o contorno de cima e o de baixo)"""
        mid, n = y0 + h / 2, len(peaks)
        if n < 2:
            return
        amp = h / 2 - 3
        top = [v for i, p in enumerate(peaks) for v in (x0 + i / (n - 1) * w, mid - max(p * amp, 0.5))]
        bottom = [v for i in range(n - 1, -1, -1) for v in (x0 + i / (n - 1) * w, mid + max(peaks[i] * amp, 0.5))]
        c.create_polygon(top + bottom, fill=color, outline=color)

    # ---------- pré-visualização ----------
    def _build_preview(self, r):
        self.pbox = RoundFrame(r, PANEL, radius=16, padx=10, pady=8)
        f = self.pbox.inner
        top = tk.Frame(f, bg=PANEL)
        top.pack(fill="x")
        self.p_name = tk.Label(top, text="", bg=PANEL, fg=TEXT, font=(FONT, 10, "bold"), anchor="w")
        self.p_name.pack(side="left")
        make_button(top, "✕", self.close_preview, small=True).pack(side="right")
        self.frow = tk.Frame(f, bg=PANEL)
        self.frow.pack(fill="x", pady=(6, 0))
        Toggle(self.frow, self.on_frame, PANEL, command=self._frame_toggled).pack(side="left")
        tk.Label(self.frow, text="Ver sobre o quadro do projeto (no cursor)", bg=PANEL, fg=TEXT,
                 font=(FONT, 9)).pack(side="left", padx=8)
        make_button(self.frow, "↻ Quadro", lambda: self.refresh_frame(), small=True).pack(side="left")
        self.p_render_frame = make_button(self.frow, "Renderizar no quadro",
                                          lambda: self.render_preview(self.selected, on_frame=True), small=True)
        self.arow = tk.Frame(f, bg=PANEL)   # só MOGRT
        Toggle(self.arow, self.zoom_anim, PANEL, command=self._zoom_toggled).pack(side="left")
        tk.Label(self.arow, text="Aproximar na animação", bg=PANEL, fg=TEXT, font=(FONT, 9)).pack(side="left", padx=8)
        self.p_render_mg = make_button(self.arow, "Renderizar no Premiere",
                                       lambda: self.render_preview(self.selected), small=True)
        self.p_render_mg.pack(side="left")
        self.p_view = tk.Canvas(f, height=preview.VH, bg=G("#0b0b0b"), highlightthickness=0, cursor="fleur")
        self.p_view.pack(fill="x", pady=(6, 0))
        # arraste na prévia = posição; roda do mouse = escala
        self.p_view.bind("<Button-1>", self._drag_start)
        self.p_view.bind("<B1-Motion>", self._drag_move)
        self.p_view.bind("<ButtonRelease-1>", lambda e: self._save_cfg())
        self.p_view.bind("<MouseWheel>", lambda e: self.scale.set(
            min(400, max(10, float(self.scale.get()) + (5 if e.delta > 0 else -5)))))
        # barra de tempo: colchetes azuis = início e fim; laranja = marcador (o ponto que cai no cursor);
        # a linha branca anda durante a prévia
        self.p_bar = tk.Canvas(f, height=58, bg=G("#0b0b0b"), highlightthickness=0, cursor="sb_h_double_arrow")
        self.p_bar.pack(fill="x", pady=(4, 0))
        ResizeGrip(f, self.p_bar, "gallery_bar", 58, 36, 180, PANEL).pack(fill="x")
        self.p_bar.bind("<Button-1>", self._pick_mark)
        self.p_bar.bind("<B1-Motion>", self._move_mark)
        self.p_bar.bind("<ButtonRelease-1>", lambda e: (self._save_cfg(), self._play_selected()))
        self.p_bar.bind("<Configure>", lambda e: self._draw_bar())
        vrow = tk.Frame(f, bg=PANEL)
        vrow.pack(fill="x", pady=(6, 0))
        tk.Label(vrow, text="Volume", bg=PANEL, fg=MUTED, font=(FONT, 9, "bold")).pack(side="left")
        self.p_gain = tk.Label(vrow, text="0 dB", bg=PANEL, fg=TEXT, font=(FONT, 9, "bold"), width=8, anchor="e")
        self.p_gain.pack(side="right")
        Slider(vrow, self.gain, -24, 12, 0.5, PANEL, height=20).pack(side="left", fill="x", expand=True, padx=8)
        self.gain.trace_add("write", lambda *_: self._gain_changed())
        self.srow = tk.Frame(f, bg=PANEL)
        tk.Label(self.srow, text="Escala", bg=PANEL, fg=MUTED, font=(FONT, 9, "bold")).pack(side="left")
        self.p_scale = tk.Label(self.srow, text="100%", bg=PANEL, fg=TEXT, font=(FONT, 9, "bold"), width=8, anchor="e")
        self.p_scale.pack(side="right")
        Slider(self.srow, self.scale, 10, 400, 5, PANEL, height=20).pack(side="left", fill="x", expand=True, padx=8)
        self.scale.trace_add("write", lambda *_: self._scale_changed())
        self.trow = tk.Frame(f, bg=PANEL)   # só preset de sequência
        tk.Label(self.trow, text="Tempo", bg=PANEL, fg=MUTED, font=(FONT, 9, "bold")).pack(side="left")
        self.p_time = tk.Label(self.trow, text="100%", bg=PANEL, fg=TEXT, font=(FONT, 9, "bold"), width=14, anchor="e")
        self.p_time.pack(side="right")
        Slider(self.trow, self.time_var, 25, 400, 5, PANEL, height=20).pack(side="left", fill="x", expand=True, padx=8)
        self.time_var.trace_add("write", lambda *_: self._time_changed())
        self.prow = tk.Frame(f, bg=PANEL)
        tk.Label(self.prow, text="Posição", bg=PANEL, fg=MUTED, font=(FONT, 9, "bold")).pack(side="left")
        tk.Label(self.prow, text="X", bg=PANEL, fg=MUTED, font=(FONT, 9)).pack(side="left", padx=(8, 0))
        Slider(self.prow, self.posx, -100, 100, 1, PANEL, height=20).pack(side="left", fill="x", expand=True, padx=6)
        tk.Label(self.prow, text="Y", bg=PANEL, fg=MUTED, font=(FONT, 9)).pack(side="left")
        Slider(self.prow, self.posy, -100, 100, 1, PANEL, height=20).pack(side="left", fill="x", expand=True, padx=6)
        make_button(self.prow, "Centro", self._center, small=True).pack(side="right")
        self.p_pos = tk.Label(self.prow, text="0, 0", bg=PANEL, fg=TEXT, font=(FONT, 9, "bold"), width=9, anchor="e")
        self.p_pos.pack(side="right")
        self.posx.trace_add("write", lambda *_: self._pos_changed())
        self.posy.trace_add("write", lambda *_: self._pos_changed())
        self.vrow = vrow
        row = tk.Frame(f, bg=PANEL)
        row.pack(fill="x", pady=(6, 0))
        self.p_play = make_button(row, "▶  Tocar", self._toggle_play, small=True)
        self.p_play.pack(side="left")
        self.p_start = tk.Label(row, text="", bg=PANEL, fg=MUTED, font=(FONT, 9))
        self.p_start.pack(side="left", padx=10)
        make_button(row, "Zerar", self._reset_start, small=True).pack(side="left")
        self.p_render = make_button(row, "Gerar prévia", lambda: self.render_preview(self.selected), small=True)
        mrow = tk.Frame(f, bg=PANEL)
        mrow.pack(fill="x", pady=(6, 0))
        tk.Label(mrow, text="Na posição da prévia:", bg=PANEL, fg=MUTED, font=(FONT, 8)).pack(side="left")
        self.mark_buttons = {}
        for label, which in (("{  Início", "start"), ("◆  Marcador", "mark"), ("Fim  }", "end")):
            b = make_button(mrow, label, lambda w=which: self._set_here(w), small=True)
            b.pack(side="left", padx=(6, 0))
            self.mark_buttons[which] = b
        make_button(row, "Inserir", lambda: self.insert(self.selected) if self.selected else None,
                    primary=True, small=True).pack(side="right")

    def select(self, it):
        self.selected = it
        if it["kind"] in ("mogrt", "sequence") and not preview.preview_file(it["path"]) and it["key"] not in self._auto_render \
                and self.host.cut.premiere.connected():
            self._auto_render.add(it["key"])   # a prévia da Adobe é pequena e quase parada: o Premiere renderiza a real
            self.root.after(300, lambda: self.render_preview(it))
        if self.on_frame.get() and it["kind"] not in ("audio",) + ZOOM_KINDS and time.time() - self._bg_t > 3:
            self.refresh_frame(quiet=True)   # o cursor pode ter andado: pega o quadro de novo
        self._highlight()
        self._show_preview(it)
        self._play_selected()

    def close_preview(self):
        self.player.stop()
        self.selected = None
        self.pbox.pack_forget()
        self._highlight()

    def _fit_cols(self):
        width = max(200, self.canvas.winfo_width() - 8)
        return max(1, min(12, int(width // (float(self.card_size.get()) + 8))))

    def _resize_cards(self, save=True):
        """slider de tamanho / janela mudou de largura: refaz a lista só se precisar"""
        if getattr(self, "_size_job", None):
            self.root.after_cancel(self._size_job)

        def apply():
            self._size_job = None
            if save or self._fit_cols() != self._cols:
                self._render()
            if save:
                self._save_cfg()
        self._size_job = self.root.after(150, apply)

    def _highlight(self):
        sel = (self.selected or {}).get("key")
        for key, card in self._cards.items():
            try:
                card.config(highlightbackground=ACCENT if key == sel else CARD)
            except tk.TclError:
                pass

    def _show_preview(self, it):
        if not self.pbox.winfo_ismapped():
            self.pbox.pack(side="bottom", fill="x", padx=16, pady=(8, 0), after=self.foot)
        self.p_name.config(text=f"{it['name']}  ·  {KIND_INFO[it['kind']][0]} · {it['category']}")
        self._loading_gain = True
        self.gain.set(float(self.gains.get(it["key"], 0) or 0))
        self.scale.set(float(self.scales.get(it["key"], 100) or 100))
        self.time_var.set(float(self.times.get(it["key"], 100) or 100))
        self.player.stretch = float(self.times.get(it["key"], 100) or 100) / 100 if it["kind"] == "sequence" else 1.0
        px, py = self.positions.get(it["key"], (0, 0))
        self.posx.set(float(px))
        self.posy.set(float(py))
        self._loading_gain = False
        media = it["kind"] in ("audio", "visual")
        # volume: só arquivos de som/vídeo; escala: o que tem imagem; início/fim: só arquivos (o marcador vale p/ todos)
        self.vrow.pack_forget()
        self.srow.pack_forget()
        self.prow.pack_forget()
        self.trow.pack_forget()
        self.frow.pack_forget()
        self.arow.pack_forget()
        if media:
            self.vrow.pack(fill="x", pady=(6, 0), after=self.p_bar)
        if it["kind"] not in ("audio",) + ZOOM_KINDS:
            self.prow.pack(fill="x", pady=(6, 0), after=self.p_bar)
            self.frow.pack(fill="x", pady=(6, 0), before=self.p_view)
        if it["kind"] != "audio":   # zoom do DaVinci: a escala é a força do zoom
            self.srow.pack(fill="x", pady=(6, 0), after=self.p_bar)
        if it["kind"] in ("sequence",) + ZOOM_KINDS:   # preset de sequência: o tempo estica/encolhe tudo (keyframes juntos)
            self.trow.pack(fill="x", pady=(6, 0), after=self.srow)
        if it["kind"] in ("sequence", "mogrt"):
            self.p_render_frame.pack(side="left", padx=(6, 0))
        else:
            self.p_render_frame.pack_forget()
        if it["kind"] == "mogrt":
            self.arow.pack(fill="x", pady=(6, 0), before=self.p_view)
            has = preview.preview_file(it["path"])
            self.p_render_mg.set_text("Renderizar de novo" if has else "Renderizar no Premiere")
        for w, b in self.mark_buttons.items():
            b.set_enabled(it["kind"] not in ZOOM_KINDS)
        if it["kind"] == "sequence":
            has = preview.preview_file(it["path"])
            self.p_render.set_text("Refazer prévia" if has else "Gerar prévia")
            self.p_render.pack(side="left", padx=(6, 0))
        else:
            self.p_render.pack_forget()
        self.player.look = self._look(it)
        m = self.meta.get(it["key"]) or {}
        playable = bool(m.get("audio") or m.get("video"))
        self.p_view.config(height=preview.VH if (m.get("thumb") or it["kind"] != "audio") else 0)
        self.p_view.update_idletasks()
        self._draw_thumb(self.p_view, it, big=True)
        if not playable and it["kind"] == "sequence":
            self.p_view.create_text(10, 10, anchor="nw", fill=MUTED, font=(FONT, 9),
                                    text="Sem prévia ainda: clique em “Gerar prévia” (o Premiere renderiza o preset "
                                         "sobre um vídeo de amostra).")
        self._draw_bar()
        self.p_play.set_enabled(playable)

    def _duration(self):
        m = self.meta.get((self.selected or {}).get("key")) or {}
        return float(m.get("duration") or 0)

    def _draw_bar(self, pos=None):
        c = self.p_bar
        c.delete("all")
        it = self.selected
        if not it:
            return
        w, h = max(20, c.winfo_width()), max(20, c.winfo_height())
        m = self.meta.get(it["key"]) or {}
        dur = self._duration()
        if m.get("peaks"):
            self._wave(c, m["peaks"], 0, 0, w, h, KIND_INFO[it["kind"]][1])
        else:
            c.create_rectangle(0, h / 2 - 2, w, h / 2 + 2, fill=BORDER, width=0)
        start, end = self._trim(it)
        mark = self._mark(it)
        if dur > 0:
            xs, xe, xm = start / dur * w, end / dur * w, mark / dur * w
            c.create_rectangle(0, 0, xs, h, fill=G("#000000"), stipple="gray50", width=0)   # o que fica de fora
            c.create_rectangle(xe, 0, w, h, fill=G("#000000"), stipple="gray50", width=0)
            # faixa de baixo é só do marcador; os colchetes ficam na parte de cima (um não pega o outro)
            lane = h - MARK_LANE
            c.create_rectangle(0, lane, w, h, fill="#0c0d10", width=0)
            for x, d in ((xs, 1), (xe, -1)):   # colchetes { }
                c.create_line(x, 2, x, lane - 2, fill="#4a8ef0", width=2)
                c.create_line(x, 2, x + 6 * d, 2, fill="#4a8ef0", width=2)
                c.create_line(x, lane - 2, x + 6 * d, lane - 2, fill="#4a8ef0", width=2)
            c.create_line(xm, 0, xm, h, fill="#f0a030", width=2)
            c.create_polygon(xm - 6, h, xm + 6, h, xm + 6, h - 6, xm, h - 11, xm - 6, h - 6, fill="#f0a030", outline="")
            if pos is not None:
                px = min(w, pos / dur * w)
                c.create_line(px, 0, px, h, fill="white", width=1, tags="pos")
            self.p_start.config(text=f"Início {start:.2f} · Marcador {mark:.2f} · Fim {end:.2f} s")
        else:
            self.p_start.config(text="")

    def _mark(self, it):
        """marcador de sincronia dentro do trecho (sem marcador = no início)"""
        start, end = self._trim(it)
        m = self.marks.get(it["key"])
        return start if m is None else min(max(float(m), start), end)

    def _set_here(self, which):
        """define início / marcador / fim na posição atual da prévia"""
        it, dur = self.selected, self._duration()
        if not it or dur <= 0:
            return
        t = self.player.position() if self.player.playing else self._last_pos
        self._apply_mark(which, t)
        self._save_cfg()
        self._draw_bar(t)

    def _trim(self, it):
        """(início, fim) em segundos do item, dentro da duração"""
        dur = float((self.meta.get(it["key"]) or {}).get("duration") or 0)
        start = float(self.starts.get(it["key"], 0) or 0)
        end = float(self.ends.get(it["key"], 0) or 0)
        if not end or end > dur:
            end = dur
        return min(start, max(0.0, end - 0.05)), end

    def _pick_mark(self, e):
        """clique: pega a marca (início ou fim) mais perto e já move ela para lá"""
        it, dur = self.selected, self._duration()
        if not it or dur <= 0:
            return
        start, end = self._trim(it)
        t = e.x / max(1, self.p_bar.winfo_width()) * dur
        near = {"start": abs(t - start), "end": abs(t - end)}
        # o marcador laranja só se move quando você pega nele (na linha ou no triângulo);
        # qualquer outro clique pega o colchete de início/fim mais perto (vale para tudo, sequência também)
        W = max(1, self.p_bar.winfo_width())
        dm = abs(e.x - self._mark(it) / dur * W)
        in_lane = e.y >= self.p_bar.winfo_height() - MARK_LANE
        bracket_px = min(near.values()) / dur * W
        on_mark = dm <= (10 if in_lane else 5) and (in_lane or dm < bracket_px)
        self._drag_mark = "mark" if on_mark else min(near, key=near.get)
        self._move_mark(e)

    def _move_mark(self, e):
        it, dur = self.selected, self._duration()
        if not it or dur <= 0 or not getattr(self, "_drag_mark", None):
            return
        self.player.stop()
        t = max(0.0, min(dur, e.x / max(1, self.p_bar.winfo_width()) * dur))
        self._apply_mark(self._drag_mark, t)
        self._draw_bar()

    def _apply_mark(self, which, t):
        it, dur = self.selected, self._duration()
        start, end = self._trim(it)
        if which == "start":
            self.starts[it["key"]] = round(min(t, end - 0.05), 3)
        elif which == "mark":
            self.marks[it["key"]] = round(min(max(t, start), end), 3)
        else:
            new_end = round(max(t, start + 0.05), 3)
            if new_end >= dur - 0.01:
                self.ends.pop(it["key"], None)   # no final = sem corte no fim
            else:
                self.ends[it["key"]] = new_end

    def _reset_start(self):
        if self.selected:
            self.starts.pop(self.selected["key"], None)
            self.ends.pop(self.selected["key"], None)
            self.marks.pop(self.selected["key"], None)
            self._save_cfg()
            self._draw_bar()
            self._play_selected()

    def _gain_changed(self):
        g = round(float(self.gain.get()) * 2) / 2
        self.p_gain.config(text="0 dB" if not g else f"{g:+.1f} dB")
        if getattr(self, "_loading_gain", False) or not self.selected:
            return
        if g:
            self.gains[self.selected["key"]] = g
        else:
            self.gains.pop(self.selected["key"], None)
        if getattr(self, "_gain_job", None):
            self.root.after_cancel(self._gain_job)
        self._gain_job = self.root.after(500, self._save_cfg)

    def _toggle_play(self):
        if self.player.playing:
            self._user_stopped = True
            self.player.stop()
            self.p_play.set_text("▶  Tocar")
        else:
            self._play_selected()

    def _play_selected(self):
        it = self.selected
        if not it:
            return
        self._save_cfg()
        ffmpeg, _ = self._tools()
        m = self.meta.get(it["key"])
        if not ffmpeg or not m:
            return
        pp = self.proj_prev.get(it["key"]) if self.on_frame.get() else None
        if pp:   # sequência renderizada sobre o quadro do projeto
            m = dict(m, preview_path=pp["path"], duration=pp["duration"], video=pp["video"], audio=pp["audio"],
                     w=pp["w"], h=pp["h"])
        if not (m.get("audio") or m.get("video")):
            return
        start, end = self._trim(it)
        self._user_stopped = False
        self.p_play.set_text("■  Parar")

        def ended():
            self.p_play.set_text("▶  Tocar")
        self._draw_thumb(self.p_view, it, big=True)
        self.player.play(it["path"], m, start, ffmpeg, canvas=self.p_view if m.get("video") else None,
                         on_end=ended, end=end,
                         gain_db=float(self.gains.get(it["key"], 0) or 0))
        self._tick_bar()

    def _tick_bar(self):
        if self.player.playing and self.selected:
            self._last_pos = self.player.position()
            dur, c = self._duration(), self.p_bar
            if dur > 0 and c.find_withtag("pos"):
                px = min(c.winfo_width(), self._last_pos / dur * c.winfo_width())
                c.coords("pos", px, 0, px, c.winfo_height())
            else:
                self._draw_bar(self._last_pos)
            self.root.after(33, self._tick_bar)
        elif self.selected:
            self._draw_bar()

    def _mirror_changed(self):
        self._save_cfg()
        self._synced = None
        self.sync_project()

    def sync_project(self):
        """Espelha a pasta da Galeria no projeto aberto: pasta "Jrector Galeria" com uma subpasta por categoria e os
        arquivos importados. Roda quando a pasta muda ou quando outro projeto é aberto."""
        if not self.mirror.get() or self._syncing:
            return
        cut = self.host.cut
        if not self.prproj and self.dv_project and self.project_dir:   # DaVinci: disco -> Media Pool
            mark = (f"davinci:{self.dv_project}", self.project_dir, self._sig)
            if mark == self._synced:
                return
            jobs = [{"category": it["category"], "path": it["path"]} for it in self.items
                    if it["kind"] in ("audio", "visual") and it["key"][:3] != "pm:"]
            self._syncing = True

            def done(res):
                def apply():
                    self._syncing = False
                    self._synced = mark
                    if res.get("ok") and res.get("added"):
                        self._dv_t = 0
                        self.status.set(f"✓ {res['added']} item(ns) da Galeria no Media Pool (pasta Jrector Galeria).")
                self.root.after(0, apply)
            cut._resolve_jobs.put((lambda: cut.resolve.gallery_sync(jobs), done))
            return
        state = cut.premiere.snapshot()
        if not state or not cut.premiere.connected():
            return
        mark = (state.get("path") or state.get("project"), self._sig)
        if mark == self._synced:
            return
        jobs = [self.job_for(it) for it in self.items if not it.get("projectSeqId") and it["key"][:3] != "pm:"]
        if not jobs:
            self._synced = mark
            return
        self._syncing = True

        def work():
            res = cut.premiere.request({"cmd": "call", "fn": "autocutLibSync", "job": {"items": jobs}}, timeout=300)

            def done():
                self._syncing = False
                if res.get("ok"):
                    self._synced = mark
                    if res.get("added"):
                        self.status.set(f"✓ {res['added']} item(ns) novo(s) da Galeria no projeto (pasta Jrector Galeria).")
                else:
                    self._synced = mark   # não tenta de novo em loop; volta a tentar quando algo mudar
                    self.status.set("Não deu para espelhar a Galeria no projeto: " + (res.get("error") or ""))
            self.root.after(0, done)

        threading.Thread(target=work, daemon=True).start()

    def reload(self):
        disk = scan(self.project_dir)
        self.items = disk + self._project_items(disk)
        keys = {i["key"] for i in self.items}
        if self.selected and self.selected["key"] not in keys:   # o item sumiu (projeto fechado / arquivo apagado)
            self.close_preview()
        self._project_label()
        self._render()
        finder = getattr(self.host, "effects", None)
        if finder:
            finder._rebuild_items()

    def _project_items(self, disk):
        """o que está só no painel de projeto (não na pasta do disco): sequências e mídias de fora"""
        on_disk = {(i["category"].lower(), i["name"].lower()) for i in disk}
        paths = {os.path.normcase(i["path"]) for i in disk}
        out = []
        for b in self.tree:
            for e in b["items"]:
                if e["holder"] and (b["name"].lower(), e["holder"].lower()) in on_disk:
                    continue   # preset salvo no disco e importado: já aparece pelo arquivo
                if e["kind"] == "dvadj":   # DaVinci: Adjustment Clip guardado no Media Pool (sem arquivo)
                    out.append({"key": "dvadj:" + e["id"], "name": e["name"], "kind": "dvadj", "category": b["name"],
                                "path": "", "mtime": 0, "source": "projeto", "dvId": e["id"],
                                "frames": e.get("frames") or 0, "fps": e.get("fps") or 0})
                elif e["kind"] == "sequence":
                    stem = os.path.join(self.project_dir or os.path.join(preview.CACHE_DIR, "projeto"), b["name"], e["name"])
                    out.append({"key": "seq:" + e["id"], "name": e["name"], "kind": "sequence", "category": b["name"],
                                "path": stem + ".prproj", "mtime": 0, "source": "projeto", "projectSeqId": e["id"]})
                elif os.path.normcase(e["path"]) not in paths and kind_of(e["path"]) and os.path.exists(e["path"]):
                    out.append({"key": "pm:" + e["path"], "name": os.path.splitext(e["name"])[0],
                                "kind": kind_of(e["path"]), "category": b["name"], "path": e["path"],
                                "mtime": 0, "source": "projeto"})
        return out

    def _fetch_tree(self):
        """lê as pastas de "Jrector Galeria" no painel de projeto (em segundo plano; recarrega se mudou)"""
        cut = self.host.cut
        if not self.prproj and self.dv_project:   # DaVinci: as pastas vêm junto com o estado do projeto
            tree = self._dv_tree.get(self.dv_project, [])
        elif not self.prproj or not cut.premiere.connected():
            tree = []
        else:
            res = cut.premiere.request({"cmd": "call", "fn": "autocutLibTree", "job": {}}, timeout=20)
            tree = res.get("bins") if res.get("ok") else None
        if tree is not None and tree != self.tree:
            def apply():
                self.tree = tree
                self.reload()
            self.root.after(0, apply)

    def open_folder(self):
        """abre a "Jrector Galeria" do projeto (cria ao lado do .prproj, com as pastas padrão, se não tiver)"""
        if not self.prproj and self.dv_project:   # DaVinci: a "Jrector Galeria" na pasta do projeto (cria se não tiver)
            root = self._project_root() or self.project_dir
            if not root:
                messagebox.showinfo("Jrector", "Defina a pasta do projeto no DaVinci (Configurações do projeto > "
                                            "Opções gerais > Local de mídia do projeto).")
                return
            for name in DEFAULT_FOLDERS:
                os.makedirs(os.path.join(root, name), exist_ok=True)
            subprocess.Popen(["explorer", root])
            self._dv_t = 0   # procura de novo já
            self.root.after(800, self._check_project)
            return
        if not self.prproj:
            messagebox.showinfo("Jrector", "Abra um projeto no Premiere: a Galeria é a pasta “Jrector Galeria” dele.")
            return
        root = self._project_root()
        for name in DEFAULT_FOLDERS:
            os.makedirs(os.path.join(root, name), exist_ok=True)
        subprocess.Popen(["explorer", root])
        self.root.after(500, self.reload)

    # ---------- ações ----------
    def save_preset(self):
        if (self.host.cut.link_state or {}).get("app") == "resolve":
            self.save_dv_zoom()
        else:
            self.save_sequence()

    def save_dv_zoom(self):
        """lê o zoom do Adjustment Clip selecionado no DaVinci e salva como .jzoom na "Jrector Galeria" do projeto"""
        cut = self.host.cut
        if not self._project_root():
            messagebox.showinfo("Jrector", "Defina a pasta do projeto no DaVinci (Configurações do projeto > Opções "
                                        "gerais > Local de mídia do projeto): o preset vai para a “Jrector Galeria” dela.")
            return
        self.status.set("Lendo o zoom do clipe selecionado no DaVinci…")

        def done(res):
            def ask():
                if not res.get("ok"):
                    self.status.set(res.get("error") or "Não consegui ler o zoom no DaVinci.")
                    return
                info = f"Clipe: {res.get('clip', '')}"
                if res.get("skipped"):
                    info += f" · fica de fora (caminho animado): {', '.join(res['skipped'][:2])}"
                self._save_dialog("Salvar zoom na Galeria", info, "Zoom", "Zooms",
                                  lambda n, c: self._write_zoom(res["preset"], n, c))
            self.root.after(0, ask)
        cut._resolve_jobs.put((cut.resolve.dv_zoom_read, done))

    def _write_zoom(self, preset, name, cat):
        folder = os.path.join(self._project_root(), cat)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, name + zoompreset.EXT)
        if os.path.exists(path) and not messagebox.askyesno("Jrector", f"Já existe “{name}” em {cat}. Substituir?"):
            return
        try:
            zoompreset.save(path, preset)
        except OSError as e:
            self.status.set(f"Não consegui salvar: {e}")
            return
        self.status.set(f"✓ Zoom “{name}” salvo em {cat}. Selecione outro Adjustment Clip e dê duplo clique.")
        self.reload()
        it = next((i for i in self.items if os.path.normcase(i["path"]) == os.path.normcase(path)), None)
        if it:
            self.meta.pop(it["key"], None)
            self._load_meta()
            self.select(it)

    def _save_dialog(self, title, info, default, default_cat, on_ok):
        """nome + categoria do preset; on_ok(nome, categoria) com os dois já limpos para virar arquivo"""
        dlg = tk.Toplevel(self.root)
        dlg.title(title)
        dlg.configure(bg=BG)
        dlg.transient(self.root)
        dlg.resizable(False, False)
        f = tk.Frame(dlg, bg=BG)
        f.pack(padx=18, pady=16)
        tk.Label(f, text=info, bg=BG, fg=MUTED, font=(FONT, 9)).pack(anchor="w")
        tk.Label(f, text="Nome do preset", bg=BG, fg=TEXT, font=(FONT, 10, "bold")).pack(anchor="w", pady=(10, 2))
        name = tk.StringVar(value=default)
        e = tk.Entry(f, textvariable=name, bg=FIELD, fg=TEXT, insertbackground=TEXT, relief="flat", font=(FONT, 11),
                     width=34)
        e.pack(fill="x", ipady=4)
        e.select_range(0, "end")
        e.focus_set()
        tk.Label(f, text="Categoria (pasta)", bg=BG, fg=TEXT, font=(FONT, 10, "bold")).pack(anchor="w", pady=(10, 2))
        cats = [c for c in self._categories() if c not in ("Todas", "SFX", "MOGRT")] or [default_cat or "Geral"]
        first = self.category if self.category in cats else (default_cat if default_cat in cats else cats[0])
        cat = tk.StringVar(value=first)
        ttk.Combobox(f, textvariable=cat, values=cats, style="Dark.TCombobox", font=(FONT, 10)).pack(fill="x")
        row = tk.Frame(f, bg=BG)
        row.pack(fill="x", pady=(14, 0))

        def ok():
            n, c = name.get().strip(), cat.get().strip() or "Geral"
            n = "".join(ch for ch in n if ch not in '\\/:*?"<>|').strip()
            c = "".join(ch for ch in c if ch not in '\\/:*?"<>|').strip()
            if not n:
                return
            dlg.destroy()
            on_ok(n, c)

        e.bind("<Return>", lambda _e: ok())
        make_button(row, "Salvar", ok, primary=True, small=True).pack(side="right")
        make_button(row, "Cancelar", dlg.destroy, small=True).pack(side="right", padx=6)
        return dlg

    def save_sequence(self):
        state = self.host.cut.link_state
        if not self.prproj:
            messagebox.showinfo("Jrector", "Abra um projeto no Premiere: o preset vai para a pasta “Jrector Galeria” dele.")
            return
        if not state or state.get("app") != "premiere" or not state.get("timeline"):
            messagebox.showinfo("Jrector", "Abra no Premiere a sequência que vai virar preset (zoom, transição, camada "
                                        "de ajuste, SFX montado…).")
            return
        def ok(n, c):
            folder = os.path.join(self._project_root(), c)   # vai para a "Jrector Galeria" do projeto
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, n + ".prproj")
            if os.path.exists(path) and not messagebox.askyesno("Jrector", f"Já existe “{n}” em {c}. Substituir?"):
                return
            self.status.set(f"Salvando “{n}”…")
            job = {"path": path, "sequenceId": state.get("id", "")}

            def work():
                res = self.host.cut.premiere.request({"cmd": "call", "fn": "autocutLibSave", "job": job}, timeout=120)
                self.root.after(0, lambda: self._saved(res, n, c, path))

            threading.Thread(target=work, daemon=True).start()

        self._save_dialog("Salvar sequência na Galeria", f"Sequência: {state['timeline']}", state["timeline"], "", ok)

    def _saved(self, res, name, cat, path):
        if res.get("ok") and os.path.exists(path):
            self.status.set(f"✓ “{name}” salvo em {cat}. Gerando a prévia…")
            self.reload()
            it = next((i for i in self.items if os.path.normcase(i["path"]) == os.path.normcase(path)), None)
            if it:
                self.render_preview(it)
        else:
            self.status.set(res.get("error") or "O Premiere não salvou a sequência.")

    def job_for(self, it):
        # no projeto, cada sequência salva fica numa pasta com o nome do preset, dentro da pasta da categoria
        job = {"path": it["path"], "name": it["name"], "key": it["name"], "category": it["category"],
               "where": self.where, "start": float(self.starts.get(it["key"], 0) or 0),
               "end": float(self.ends.get(it["key"], 0) or 0), "gain": float(self.gains.get(it["key"], 0) or 0),
               "anchor": self._anchor(it), "scale": float(self.scales.get(it["key"], 100) or 100) / 100,
               "time": float(self.times.get(it["key"], 100) or 100) / 100 if it["kind"] == "sequence" else 1.0,
               "dx": self.positions.get(it["key"], (0, 0))[0] / 100, "dy": self.positions.get(it["key"], (0, 0))[1] / 100}
        if it["kind"] == "sequence":
            job.update(kind="sequence", sequenceIds=sequence_ids(it["path"]) if not it.get("projectSeqId") else [],
                       projectSeqId=it.get("projectSeqId", ""))
        elif it["kind"] == "mogrt":
            job.update(kind="mogrt")
        else:
            job.update(kind="media", audio=it["kind"] == "audio")
        return job

    def _anchor(self, it):
        """quanto o som começa antes do cursor: do início do trecho até o marcador (s)"""
        if it["key"] not in self.marks:
            return 0.0
        start = float(self.starts.get(it["key"], 0) or 0)
        return max(0.0, float(self.marks[it["key"]]) - start)

    def insert(self, it, prefix="", done=None):
        """insere no cursor do editor conectado (Premiere: tudo; DaVinci: SFX e mídia)"""
        cut = self.host.cut
        state = cut.link_state
        if not state:
            self.status.set("Abra o Premiere, o DaVinci ou o FilmCraft para inserir.")
            return
        if not it.get("projectSeqId") and not it.get("dvId") and not os.path.exists(it["path"]):
            self.status.set(f"“{it['name']}” não está mais na pasta da Galeria.")
            self.reload()
            return
        finish = done or (lambda res: self.root.after(0, lambda: self._inserted(it, res, prefix)))
        self.status.set(f"Inserindo “{it['name']}”…")
        if it["kind"] == "dvadj":
            if state.get("app") != "resolve":
                self.status.set("Esse Adjustment Clip é do DaVinci: abra o projeto dele no DaVinci.")
                return
            strength = float(self.scales.get(it["key"], 100) or 100) / 100
            stretch = float(self.times.get(it["key"], 100) or 100) / 100
            cut._resolve_jobs.put((lambda: cut.resolve.dv_insert_adjustment(it["dvId"], strength, stretch), finish))
            return
        if it["kind"] == "dvzoom":
            if state.get("app") != "resolve":
                self.status.set("Esse é um zoom do DaVinci: abra o DaVinci e selecione o Adjustment Clip.")
                return
            try:
                preset = zoompreset.load(it["path"])
            except (OSError, ValueError) as e:
                self.status.set(f"Não consegui ler “{it['name']}”: {e}")
                return
            strength = float(self.scales.get(it["key"], 100) or 100) / 100
            stretch = float(self.times.get(it["key"], 100) or 100) / 100
            cut._resolve_jobs.put((lambda: cut.resolve.dv_zoom_apply(preset, strength, stretch), finish))
            return
        if state.get("app") == "filmcraft":
            if it["kind"] not in ("audio", "visual"):
                self.status.set("No FilmCraft a Galeria insere SFX e mídia; sequências e MOGRTs são do Premiere.")
                return
            st, en = self._trim(it) if self.meta.get(it["key"]) else (0.0, 0.0)
            en = float(self.ends.get(it["key"], 0) or 0) and en
            gain = float(self.gains.get(it["key"], 0) or 0)
            anchor = self._anchor(it)
            job = self.job_for(it)

            def fc_work():
                path = self._copy_to_project(it)
                finish(cut.filmcraft.insert_media(path, it["kind"] == "audio", st, en, gain, anchor, job["scale"],
                                                  job["dx"], job["dy"]))

            threading.Thread(target=fc_work, daemon=True).start()
            return
        if state.get("app") == "resolve":
            if it["kind"] not in ("audio", "visual"):
                self.status.set("No DaVinci a Galeria insere SFX, mídia e zoom; sequências e MOGRTs são do Premiere.")
                return
            st, en = self._trim(it) if self.meta.get(it["key"]) else (0.0, 0.0)
            en = float(self.ends.get(it["key"], 0) or 0) and en
            gain = float(self.gains.get(it["key"], 0) or 0)
            anchor = self._anchor(it)
            job = self.job_for(it)
            cut._resolve_jobs.put((lambda: cut.resolve.dv_insert_media(it["path"], it["kind"] == "audio", st, en,
                                                                       gain, anchor, job["scale"], job["dx"],
                                                                       job["dy"], it["category"]), finish))
            return
        def work():
            job = self.job_for(it)
            job["path"] = self._copy_to_project(it)   # usa a cópia na pasta do projeto (se estiver ligado)
            finish(cut.premiere.request({"cmd": "call", "fn": "autocutLibInsert", "job": job}, timeout=180))

        threading.Thread(target=work, daemon=True).start()

    def _inserted(self, it, res, prefix=""):
        pre = f"{prefix} · " if prefix else ""
        if not res.get("ok"):
            self.status.set(pre + (res.get("error") or f"Não foi possível inserir “{it['name']}”."))
            return
        if it["kind"] == "dvadj" and len(res.get("curve") or []) >= 2:   # agora o cartão mostra a curva do zoom
            self.dv_curves[it["key"]] = {"curve": res["curve"], "fps": res.get("fps") or 24}
            self._save_cfg()
            self._render()
            if self.selected and self.selected["key"] == it["key"]:
                self._draw_thumb(self.p_view, it, big=True)
        text = f"{pre}✓ “{it['name']}” " + ("aplicado no Fusion" if it["kind"] == "dvzoom" else "inserido")
        if res.get("videoTrack") and res.get("kind") == "sequence":
            text += f" (a partir da V{res['videoTrack']})"
        elif res.get("track"):
            text += f" na trilha {res['track']}"
        if res.get("skipped"):
            text += f" · ficaram de fora (sem mídia): {', '.join(res['skipped'][:3])}"
        if res.get("missing"):
            text += f" · efeitos não encontrados: {', '.join(dict.fromkeys(res['missing']))}"
        self.status.set(text)

    def bind_key(self, it):
        finder = self.host.effects
        finder.new_binding(item={"key": it["key"], "kind": "lib", "name": it["name"]},
                           status=lambda text, color=MUTED: self.status.set(text))

    def rename(self, it):
        new = simpledialog.askstring("Renomear preset", "Novo nome:", initialvalue=it["name"], parent=self.root)
        if not new:
            return
        new = "".join(ch for ch in new if ch not in '\\/:*?"<>|').strip()
        dst = os.path.join(os.path.dirname(it["path"]), new + os.path.splitext(it["path"])[1])
        try:
            os.rename(it["path"], dst)
        except OSError as e:
            messagebox.showerror("Jrector", f"Não foi possível renomear: {e}")
            return
        self.reload()

    def delete(self, it):
        if not messagebox.askyesno("Jrector", f"Apagar “{it['name']}” da Galeria? O arquivo vai para a Lixeira."):
            return
        try:
            from send2trash import send2trash   # Lixeira, se disponível
            send2trash(it["path"])
        except ImportError:
            subprocess.run(["powershell", "-NoProfile", "-Command",
                            "Add-Type -AssemblyName Microsoft.VisualBasic; [Microsoft.VisualBasic.FileIO.FileSystem]::"
                            "DeleteFile('" + it["path"].replace("'", "''") + "', 'OnlyErrorDialogs', 'SendToRecycleBin')"],
                           creationflags=0x08000000)
        self.reload()

    def save_state(self):
        self.player.stop()
        self._save_cfg()
