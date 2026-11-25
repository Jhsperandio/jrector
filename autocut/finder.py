"""Jrector · Finder: aperte o atalho, digite e aplique efeitos, transições e presets no clipe selecionado do Premiere."""
import ctypes
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
import unicodedata
from ctypes import wintypes
from tkinter import font as tkfont
from tkinter import messagebox

from . import glass, keybinds, link, paths, presets
from .app import (G, ON_FG, ACCENT, TAB_ON, TAB_ON_HOVER, ASSETS, BG, BORDER, CARD, CUT_FG, FIELD, FONT, MARGIN_FG, MAX_LINE, MUTED,
                  MONO, PANEL, TEXT, RoundFrame, Toggle, make_button, round_rect)

CACHE_FILE = os.path.join(paths.DATA_DIR, "finder.json")
STARTUP_LNK = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup",
                           "Jrector.lnk")
OLD_STARTUP_LNK = STARTUP_LNK.replace("Jrector.lnk", "AutoCut Finder.lnk")
KEY_COLOR = "#010203"   # cor "transparente" da janela do buscador (deixa os cantos arredondados de verdade)
# tamanhos do buscador (escolhidos nas configurações): escala de fontes/linhas, largura e linhas visíveis
SIZES = {"small": ("Pequeno", 0.9, 320, 7), "medium": ("Médio", 1.0, 380, 9), "large": ("Grande", 1.2, 460, 11)}
SCALE, ROW_H, HEAD_H, VISIBLE_ROWS, WIDTH, LIST_W = 1.0, 36, 26, 9, 380, 356
# visual do buscador (Spotlight do Mac): painel arredondado com borda fina, lupa e texto grande, linha fina embaixo
# do campo, linhas com ícone num quadradinho colorido, a escolhida em azul
POP_BG, POP_LINE, POP_SEP = PANEL, G("#4a4a4a"), BORDER
POP_RADIUS = 18   # canto do painel (liso: desenhado pelo glass.GlassBackdrop)
POP_KEY = G("#3a3a3c")   # fundo da tecla (como as teclas dos Ajustes)
KIND_COLOR = {"video": "#5e5ce6", "dvfx": "#5e5ce6", "fcfx": "#5e5ce6", "audio": "#ff375f", "fcafx": "#ff375f",
              "vtrans": "#bf5af2", "atrans": "#bf5af2", "dvtrans": "#bf5af2", "dvatrans": "#bf5af2",
              "fcvtrans": "#bf5af2", "fcatrans": "#bf5af2", "preset": "#ff9f0a", "fcpreset": "#ff9f0a",
              "lib": "#30b0c7", "drx": "#ff453a", "fclook": "#ff453a", "dvsave": "#8e8e93"}
KIND_ICON = {"video": "\uE9E9", "audio": "\uE8D6", "vtrans": "\uE8AB", "atrans": "\uE8AB", "preset": "\uE8EC",
             "lib": "\uF0E2", "dvfx": "\uE9E9", "dvtrans": "\uE8AB", "dvatrans": "\uE8AB", "drx": "\uE790",
             "dvsave": "\uE74E", "fcfx": "\uE9E9", "fcafx": "\uE8D6", "fcvtrans": "\uE8AB", "fcatrans": "\uE8AB",
             "fcpreset": "\uE8EC", "fclook": "\uE790"}
ICON_FONTS = ("Segoe Fluent Icons", "Segoe MDL2 Assets")


def set_size(name):
    global SCALE, ROW_H, HEAD_H, VISIBLE_ROWS, WIDTH, LIST_W
    _, SCALE, WIDTH, VISIBLE_ROWS = SIZES.get(name, SIZES["medium"])
    ROW_H, HEAD_H = round(36 * SCALE), round(26 * SCALE)
    LIST_W = WIDTH - 24   # a lista fica dentro da borda arredondada


def fs(size):
    """tamanho de fonte do buscador, na escala escolhida"""
    return max(7, round(size * SCALE))

DRX_DIR = os.path.join(os.path.expanduser("~"), "Documents", "Jrector", "Grades DaVinci")   # grades .drx do Finder
LIB_TAGS = {"sequence": "galeria", "mogrt": "MOGRT", "audio": "SFX", "visual": "mídia"}
DV_TAGS = {"dvfx": "Fusion", "dvtrans": "transição DV", "dvatrans": "transição DV", "drx": "grade DV", "dvsave": "ação"}
FC_TAGS = {"fcfx": "FilmCraft", "fcafx": "áudio FC", "fcvtrans": "transição FC", "fcatrans": "transição FC",
           "fcpreset": "preset FC", "fclook": "look FC"}
# item do Finder -> o que o FilmCraftLink.apply espera
FC_APPLY = {"fcfx": "video", "fcafx": "audio", "fcvtrans": "vtrans", "fcatrans": "atrans", "fcpreset": "fcpreset",
            "fclook": "fclook"}
SECTIONS = [("recent", "RECENTES"), ("video", "EFEITOS DE VÍDEO"), ("audio", "EFEITOS DE ÁUDIO"),
            ("vtrans", "TRANSIÇÕES DE VÍDEO"), ("atrans", "TRANSIÇÕES DE ÁUDIO"), ("preset", "PRESETS"),
            ("dvsave", "AÇÕES · DAVINCI"), ("dvfx", "EFEITOS NO FUSION · DAVINCI"), ("dvtrans", "TRANSIÇÕES · DAVINCI"), ("dvatrans", "TRANSIÇÕES DE ÁUDIO · DAVINCI"),
            ("drx", "GRADES · DAVINCI"), ("lib", "GALERIA")]

# nomes em português dos efeitos usados pelos presets de fábrica (o resto o Finder aprende ao aplicar)
BUILTIN_NAMES = {
    "pt": {"AE.ADBE Fast Blur": "Desfoque rápido", "AE.ADBE Gaussian Blur 2": "Desfoque gaussiano",
           "AE.ADBE Motion": "Movimento", "AE.ADBE Opacity": "Opacidade", "AE.ADBE Geometry": "Transformar",
           "AE.ADBE Crop": "Cortar", "AE.ADBE Mirror": "Espelho", "AE.ADBE Invert": "Inverter",
           "AE.ADBE Drop Shadow": "Sombra projetada", "AE.ADBE Tint": "Tonalidade"},
}
LEGACY = {"AE.ADBE Bevel Edges", "PR.ADBE Solarize", "PR.ADBE Convolution Kernel New", "AE.ADBE Lumetri"}

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
MOD_ALT, MOD_CTRL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
WM_HOTKEY, WM_APP = 0x0312, 0x8000
DEFAULT_HOTKEY = {"mods": MOD_CTRL, "vk": 0x20, "label": "Ctrl + Espaço"}


def norm(text):
    text = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def match_score(query, text):
    """Pontuação de busca: nome exato > começa com > palavra começa com > contém > letras em ordem."""
    t = norm(text)
    total = 0
    for token in norm(query).split():
        if t == token:
            s = 100
        elif t.startswith(token):
            s = 90
        elif any(w.startswith(token) for w in t.replace("(", " ").split()):
            s = 75
        elif token in t:
            s = 60
        else:
            pos = 0
            for ch in token:
                pos = t.find(ch, pos) + 1
                if pos == 0:
                    return None
            s = 25
        total += s
    return total - len(t) * 0.05


def load_cache():
    try:
        with open(CACHE_FILE, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def save_cache(data):
    try:
        os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
        with open(CACHE_FILE, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
    except OSError:
        pass


def ui_language():
    lang = kernel32.GetUserDefaultUILanguage() & 0x3FF
    return "pt" if lang == 0x16 else "en"


class Hotkey(threading.Thread):
    """Atalho global do Windows numa thread própria (RegisterHotKey + fila de mensagens)."""

    RETRY_S = 3   # sem conseguir registrar, tenta de novo a cada 3 s

    def __init__(self, combo, callback, on_status):
        super().__init__(daemon=True)
        self.combo, self.callback, self.on_status = combo, callback, on_status
        self.tid = None
        self.paused = False
        self._retry = None

    def run(self):
        self.tid = kernel32.GetCurrentThreadId()
        self._register()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
            if msg.message == WM_HOTKEY:
                self._safe(self.callback)
            elif msg.message == WM_APP:
                user32.UnregisterHotKey(None, 1)
                if msg.wParam != 1:   # 1 = pausa (a captura de um atalho recebe a tecla); 0 = registra de novo
                    self._register()

    @staticmethod
    def _safe(fn, *args):
        """um erro do aviso não pode matar a thread: com ela morre o atalho (o Windows solta a combinação)"""
        try:
            fn(*args)
        except Exception:  # noqa: BLE001
            pass

    def _register(self):
        ok = bool(user32.RegisterHotKey(None, 1, self.combo["mods"] | MOD_NOREPEAT, self.combo["vk"]))
        self._safe(self.on_status, ok)
        if not ok and not self.paused:
            # a combinação pode estar presa só por um instante (a cópia anterior do Jrector ainda fechando, depois de
            # uma atualização): tenta de novo, em vez de ficar sem atalho até reabrir
            if self._retry:
                self._retry.cancel()
            self._retry = threading.Timer(self.RETRY_S, self._try_again)
            self._retry.daemon = True
            self._retry.start()

    def _try_again(self):
        if not self.paused:
            self.resume()

    def change(self, combo):
        self.combo = combo
        self.resume()

    def pause(self):
        """solta a combinação (só a thread que registrou pode soltar) enquanto o usuário escolhe uma tecla"""
        self.paused = True
        if self._retry:
            self._retry.cancel()
        if self.tid:
            user32.PostThreadMessageW(self.tid, WM_APP, 1, 0)

    def resume(self):
        self.paused = False
        if self.tid:
            user32.PostThreadMessageW(self.tid, WM_APP, 0, 0)


def event_mods(event):
    """Ctrl/Alt/Shift/Win da tecla apertada: do próprio evento (o estado do teclado na hora em que a interface trata
    a tecla pode já estar sem o Ctrl, se ele foi solto rápido) somado ao que ainda está apertado"""
    mods = keybinds.current_mods()
    if event.state & 0x4:
        mods |= MOD_CTRL
    if event.state & 0x1:
        mods |= MOD_SHIFT
    if event.state & 0x20000:
        mods |= MOD_ALT
    return mods


def force_foreground(hwnd):
    """O Windows só deixa trocar o foco para a janela de quem recebeu a última tecla: um Alt solto destrava."""
    user32.keybd_event(0x12, 0, 0, 0)
    user32.keybd_event(0x12, 0, 2, 0)
    user32.SetForegroundWindow(hwnd)


class Finder:
    def __init__(self, root, background=False, parent=None, host=None):
        self.root = root
        self.parent = parent or root
        self.host = host
        self.cache = load_cache()
        self.cache.setdefault("names", {})
        self.cache.setdefault("usage", {})
        self.cache.setdefault("recent", [])
        self.cache.setdefault("bindings", [])   # atalhos de efeito: [{mods, vk, label, key, kind, name}]
        self._pick = None                        # modo "escolher efeito para um atalho"
        self._pending_combo = None
        self.premiere_keys = {}
        self.lang = ui_language()
        self.effects = self.cache.get("effects") or {}
        self.dv = self.cache.get("dv") or {}      # efeitos e transições do DaVinci
        self._dv_job = False
        self.fc = self.cache.get("fc") or {}      # efeitos, transições, presets e looks do FilmCraft
        self._fc_job = False
        self.target = None                        # editor na frente quando o buscador abriu
        self.presets = []
        self.items = []
        self.rows = []          # linhas desenhadas: ("head", texto) ou ("item", item)
        self.sel = 0
        self.scroll = 0
        self._effects_job = None

        if host is None:
            root.title("Jrector · Finder")
            root.configure(bg=BG)
            root.geometry("470x650+120+80")
            root.resizable(False, False)
            try:
                root.iconbitmap(default=os.path.join(ASSETS, "finder.ico"))
            except tk.TclError:
                pass
        set_size(self.cache.get("size", "medium"))
        self.link = link.PremiereLink(link.FINDER_PORT)
        if not self.link.start():
            if host is None:
                messagebox.showinfo("Jrector", "O Jrector já está aberto. Use o atalho para buscar.")
                root.destroy()
                return
        self.hotkey_combo = self.cache.get("hotkey") or DEFAULT_HOTKEY
        self.startup = tk.BooleanVar(value=os.path.exists(STARTUP_LNK))
        self._build_main()
        self._build_popup()
        # as threads do atalho e das teclas só põem o aviso numa fila; quem mexe na interface é a própria interface
        # (o Tk recusa root.after de outra thread antes da janela abrir, e o erro matava a thread do atalho)
        self._events = queue.Queue()
        root.after(30, self._pump)
        self.hotkey = Hotkey(self.hotkey_combo, lambda: self._events.put((self.show_popup, ())),
                             lambda ok: self._events.put((self._hotkey_status, (ok,))))
        self.hotkey.start()
        self.keyhook = keybinds.KeyHook(lambda b: self._events.put((self.fire_binding, (b,))))
        self.keyhook.start()
        self._sync_bindings()
        threading.Thread(target=lambda: setattr(self, "premiere_keys", keybinds.premiere_shortcuts()),
                         daemon=True).start()
        threading.Thread(target=self._load_presets, daemon=True).start()
        self._rebuild_items()
        root.after(800, self._tick)
        if host is None:
            root.protocol("WM_DELETE_WINDOW", self.hide_main)
            if background:
                root.withdraw()

    # ---------- janela principal (configurações) ----------
    def _build_main(self):
        r = self.parent
        head = tk.Frame(r, bg=BG)
        head.pack(fill="x", padx=20, pady=(16 if self.host is None else 12, 6))
        if self.host is None:
            try:
                self.logo = tk.PhotoImage(file=os.path.join(ASSETS, "logo_40.png"))
                tk.Label(head, image=self.logo, bg=BG).pack(side="left", padx=(0, 8))
            except tk.TclError:
                pass
            tk.Label(head, text="Jrector", bg=BG, fg=TEXT, font=(FONT, 16, "bold")).pack(side="left")
            tk.Label(head, text=" Finder", bg=BG, fg=ACCENT, font=(FONT, 16, "bold")).pack(side="left")
        else:
            tk.Label(head, text="Finder", bg=BG, fg=TEXT, font=(FONT, 13, "bold")).pack(side="left")

        bar = RoundFrame(r, PANEL, radius=12, padx=10, pady=6)
        bar.pack(fill="x", padx=20, pady=(4, 0))
        self.dot = tk.Canvas(bar.inner, width=12, height=12, bg=PANEL, highlightthickness=0)
        self.dot.pack(side="left")
        self.link_label = tk.Label(bar.inner, text="Procurando o Premiere…", bg=PANEL, fg=MUTED, font=(FONT, 9))
        self.link_label.pack(side="left", padx=6)

        tabs = RoundFrame(r, CARD, radius=14, padx=3, pady=3)
        tabs.pack(fill="x", padx=20, pady=(10, 0))
        self.pages, self.tab_buttons = {}, {}
        for col, (key, label) in enumerate((("search", "Buscador"), ("keys", "Atalhos de efeito"))):
            tabs.inner.columnconfigure(col, weight=1, uniform="tab")
            b = make_button(tabs.inner, label, lambda k=key: self.show_page(k), small=True)
            b.grid(row=0, column=col, sticky="ew", padx=1)
            self.tab_buttons[key] = b
            self.pages[key] = tk.Frame(r, bg=BG)
        page = self.pages["search"]

        card = RoundFrame(page, PANEL, radius=16, padx=16, pady=14)
        card.pack(fill="x", padx=20, pady=(10, 0))
        f = card.inner
        tk.Label(f, text="ATALHO PARA ABRIR O BUSCADOR", bg=PANEL, fg=MUTED, font=(FONT, 9, "bold")).pack(anchor="w")
        row = tk.Frame(f, bg=PANEL)
        row.pack(fill="x", pady=(8, 0))
        self.key_box = RoundFrame(row, FIELD, radius=10, padx=14, pady=6, outline=BORDER, fill_x=False)
        self.key_box.pack(side="left")
        self.key_label = tk.Label(self.key_box.inner, text=self.hotkey_combo["label"], bg=FIELD, fg=TEXT,
                                  font=(FONT, 13, "bold"))
        self.key_label.pack()
        self.btn_change = make_button(row, "Alterar", self.capture_hotkey, small=True)
        self.btn_change.pack(side="left", padx=10)
        self.key_status = tk.Label(f, text="", bg=PANEL, fg=MUTED, font=(FONT, 9), anchor="w", justify="left",
                                   wraplength=400)
        self.key_status.pack(fill="x", pady=(8, 0))

        t = tk.Frame(f, bg=PANEL)
        t.pack(fill="x", pady=(12, 0))
        Toggle(t, self.startup, PANEL, command=self._toggle_startup).pack(side="left")
        tk.Label(t, text="Iniciar o Jrector junto com o Windows", bg=PANEL, fg=TEXT, font=(FONT, 10)).pack(side="left", padx=8)

        tk.Label(f, text="TAMANHO DO BUSCADOR", bg=PANEL, fg=MUTED, font=(FONT, 9, "bold")).pack(anchor="w",
                                                                                                pady=(14, 6))
        seg = RoundFrame(f, CARD, radius=12, padx=3, pady=3)
        seg.pack(fill="x")
        self.size_buttons = {}
        for col, (key, (label, *_)) in enumerate(SIZES.items()):
            seg.inner.columnconfigure(col, weight=1, uniform="size")
            b = make_button(seg.inner, label, lambda k=key: self.set_popup_size(k), small=True)
            b.grid(row=0, column=col, sticky="ew", padx=1)
            self.size_buttons[key] = b
        self._paint_size()

        info = RoundFrame(page, PANEL, radius=16, padx=16, pady=12)
        info.pack(fill="x", padx=20, pady=(10, 0))
        self.counts = tk.Label(info.inner, text="", bg=PANEL, fg=TEXT, font=(FONT, 10, "bold"), anchor="w")
        self.counts.pack(fill="x")
        tk.Label(info.inner, text="Como usar: selecione um ou mais clipes na timeline do Premiere, aperte o atalho, "
                                  "digite o nome do efeito ou preset e confirme com Enter (↑ ↓ para escolher, "
                                  "Esc para fechar).", bg=PANEL, fg=MUTED, font=(FONT, 9), anchor="w",
                 justify="left", wraplength=400).pack(fill="x", pady=(6, 0))

        foot = tk.Frame(r, bg=BG)
        foot.pack(fill="x", padx=20, pady=14, side="bottom")
        if self.host is None:
            make_button(foot, "Sair", self.quit, small=True).pack(side="left")
        make_button(foot, "Abrir o buscador", self.show_popup, primary=True, small=True).pack(side="right")
        tk.Label(r, text="Fechar a janela deixa o Jrector rodando nos ícones ocultos (perto do relógio).", bg=BG,
                 fg=MUTED, font=(FONT, 9)).pack(side="bottom", pady=(0, 2))
        self._build_keys_page(self.pages["keys"])
        self.show_page(self.cache.get("page", "search"))
        self._dot(False)

    def _paint_size(self):
        current = self.cache.get("size", "medium")
        for k, b in self.size_buttons.items():
            active = k == current
            b.set_colors(TAB_ON if active else CARD, ON_FG if active else MUTED,
                         hover=TAB_ON_HOVER if active else BORDER)

    def set_popup_size(self, key):
        """troca o tamanho e mostra o buscador já no tamanho novo"""
        self.cache["size"] = key
        save_cache(self.cache)
        set_size(key)
        self._paint_size()
        self.pop.destroy()
        self._build_popup()
        self.show_popup()

    def show_page(self, key):
        if key not in self.pages:
            key = "search"
        for k, page in self.pages.items():
            page.pack_forget()
            active = k == key
            self.tab_buttons[k].set_colors(TAB_ON if active else CARD, ON_FG if active else MUTED,
                                           hover=TAB_ON_HOVER if active else BORDER)
        self.pages[key].pack(fill="both", expand=True)
        self.cache["page"] = key

    # ---------- atalhos de efeito ----------
    def _build_keys_page(self, page):
        box = RoundFrame(page, PANEL, radius=16, padx=16, pady=14)
        box.pack(fill="x", padx=20, pady=(10, 0))
        f = box.inner
        tk.Label(f, text="ATALHOS DE EFEITO", bg=PANEL, fg=MUTED, font=(FONT, 9, "bold")).pack(anchor="w")
        tk.Label(f, text="Com o Premiere na frente e um clipe selecionado, aperte a tecla e o efeito entra na "
                         "hora. Fora do Premiere a tecla funciona normalmente.", bg=PANEL, fg=MUTED,
                 font=(FONT, 9), anchor="w", justify="left", wraplength=400).pack(fill="x", pady=(4, 8))
        self.bind_list = tk.Frame(f, bg=PANEL)
        self.bind_list.pack(fill="x")
        row = tk.Frame(f, bg=PANEL)
        row.pack(fill="x", pady=(10, 0))
        self.btn_new_bind = make_button(row, "+ Novo atalho", self.new_binding, primary=True, small=True)
        self.btn_new_bind.pack(side="left")
        self.bind_status = tk.Label(f, text="", bg=PANEL, fg=MUTED, font=(FONT, 9), anchor="w", justify="left",
                                    wraplength=400)
        self.bind_status.pack(fill="x", pady=(8, 0))
        self._refresh_bindings()

    def _refresh_bindings(self):
        for child in self.bind_list.winfo_children():
            child.destroy()
        binds = self.cache["bindings"]
        if not binds:
            tk.Label(self.bind_list, text="Nenhum atalho ainda. Ex.: F3 → Desfoque gaussiano.", bg=PANEL,
                     fg=G("#6a6a6a"), font=(FONT, 10), anchor="w").pack(fill="x", pady=4)
            return
        kinds = {"video": "efeito de vídeo", "audio": "efeito de áudio", "vtrans": "transição de vídeo",
                 "atrans": "transição de áudio", "preset": "preset", "dvfx": "efeito no DaVinci",
                 "dvtrans": "transição no DaVinci", "dvatrans": "transição de áudio no DaVinci",
                 "drx": "grade no DaVinci", "lib": "preset da Galeria", "fcfx": "efeito no FilmCraft",
                 "fcafx": "efeito de áudio no FilmCraft", "fcvtrans": "transição no FilmCraft",
                 "fcatrans": "transição de áudio no FilmCraft", "fcpreset": "preset do FilmCraft",
                 "fclook": "look do FilmCraft"}
        for b in sorted(binds, key=lambda x: x["label"]):
            card = RoundFrame(self.bind_list, CARD, radius=10, padx=8, pady=6)
            card.pack(fill="x", pady=2)
            pill = RoundFrame(card.inner, FIELD, radius=8, padx=10, pady=2, outline=BORDER, fill_x=False)
            pill.pack(side="left")
            tk.Label(pill.inner, text=b["label"], bg=FIELD, fg=ACCENT, font=(FONT, 11, "bold")).pack()
            txt = tk.Frame(card.inner, bg=CARD)
            txt.pack(side="left", fill="x", expand=True, padx=10)
            tk.Label(txt, text=b["name"], bg=CARD, fg=TEXT, font=(FONT, 10, "bold"), anchor="w").pack(fill="x")
            tk.Label(txt, text=kinds.get(b["kind"], ""), bg=CARD, fg=MUTED, font=(FONT, 8), anchor="w").pack(fill="x")
            make_button(card.inner, "✕", lambda b=b: self.remove_binding(b), small=True).pack(side="right")

    def _sync_bindings(self):
        self.keyhook.set_bindings({(b["mods"], b["vk"]): b for b in self.cache["bindings"]})

    def new_binding(self, item=None, status=None):
        """1) espera a tecla; 2) abre o buscador para escolher o efeito (ou liga direto ao item dado, ex.: Galeria)."""
        say = status or (lambda text, fg=MUTED: self.bind_status.config(text=text, fg=fg))
        self._bind_item = item
        say("Aperte a tecla do atalho (ex.: F3, Ctrl+1)… · Esc cancela", ACCENT)
        self.keyhook.enabled = False
        self.hotkey.pause()   # senão o atalho do buscador (Ctrl+Espaço) pega a tecla e abre o buscador

        def on_key(event):
            if event.keysym in ("Control_L", "Control_R", "Shift_L", "Shift_R", "Alt_L", "Alt_R", "Win_L", "Win_R"):
                return "break"
            self.root.unbind("<KeyPress>")
            self.keyhook.enabled = True
            self.hotkey.resume()
            mods = event_mods(event)
            vk = event.keycode
            if event.keysym == "Escape" and not mods:
                say("", MUTED)
                return "break"
            is_fkey = 0x70 <= vk <= 0x87
            if not mods and not is_fkey:
                say("Use F1–F24 sozinha, ou uma tecla com Ctrl, Alt ou Shift (letras sozinhas "
                    "atrapalhariam a digitação no Premiere).", MAX_LINE)
                return "break"
            names = [n for m, n in ((keybinds.MOD_CTRL, "Ctrl"), (keybinds.MOD_ALT, "Alt"),
                                    (keybinds.MOD_SHIFT, "Shift"), (keybinds.MOD_WIN, "Win")) if mods & m]
            key = {"space": "Espaço", "Return": "Enter", "Tab": "Tab"}.get(event.keysym, event.keysym.upper())
            label = " + ".join(names + [key])
            if (mods, vk) == (self.hotkey_combo["mods"], self.hotkey_combo["vk"]):
                say(f"{label} já abre o buscador. Escolha outra tecla.", CUT_FG)
                return "break"
            same = next((b for b in self.cache["bindings"] if (b["mods"], b["vk"]) == (mods, vk)), None)
            warn = ""
            if same:
                warn = f" (vai substituir “{same['name']}”)"
            elif (mods, vk) in self.premiere_keys:
                warn = (f" · atenção: no Premiere essa tecla é “{keybinds.pretty_command(self.premiere_keys[(mods, vk)])}”"
                        " e deixa de funcionar com o Finder aberto")
            self._pending_combo = {"mods": mods, "vk": vk, "label": label}
            if not self._bind_item:
                say(f"{label}: agora escolha o efeito no buscador{warn}.", MAX_LINE if warn else MUTED)
            if self._bind_item:   # já sabe o item: liga direto, sem abrir o buscador
                self._finish_binding(self._bind_item, say)
                return "break"
            self._pick = self._finish_binding
            self.show_popup()
            return "break"

        self.root.bind("<KeyPress>", on_key)
        self.root.focus_force()

    def _finish_binding(self, item, say=None):
        say = say or (lambda text, fg=MUTED: self.bind_status.config(text=text, fg=fg))
        combo = self._pending_combo
        self._pending_combo = None
        if not combo or not item:
            say("Atalho cancelado.", MUTED)
            return
        binds = [b for b in self.cache["bindings"] if (b["mods"], b["vk"]) != (combo["mods"], combo["vk"])]
        binds.append(dict(combo, key=item["key"], kind=item["kind"], name=item["name"]))
        self.cache["bindings"] = binds
        save_cache(self.cache)
        self._sync_bindings()
        self._refresh_bindings()
        say(f"Pronto: {combo['label']} aplica “{item['name']}”.", MARGIN_FG)
        self.root.deiconify()
        gallery = getattr(self.host, "gallery", None)
        if gallery:
            gallery._render()   # mostra o atalho no cartão

    def remove_binding(self, b):
        self.cache["bindings"] = [x for x in self.cache["bindings"] if x is not b and
                                  (x["mods"], x["vk"]) != (b["mods"], b["vk"])]
        save_cache(self.cache)
        self._sync_bindings()
        self._refresh_bindings()
        self.bind_status.config(text=f"{b['label']} removido.", fg=MUTED)

    def item_for_binding(self, b):
        item = next((i for i in self.items if i["key"] == b["key"]), None)
        if item is None and b["kind"] != "preset":   # efeitos: dá para aplicar pelo nome mesmo sem a lista carregada
            item = {"kind": b["kind"], "name": b["name"], "sub": "", "key": b["key"]}
        return item

    def fire_binding(self, b):
        item = self.item_for_binding(b)
        if item is None:
            self.toast(f"{b['label']}: “{b['name']}” não foi encontrado (o preset foi apagado?)", CUT_FG)
            return
        self.apply_item(item, prefix=b["label"])

    def _dot(self, on):
        self.dot.delete("all")
        fill = "#3fae6f" if on else G("#444444")
        self.dot.create_oval(1, 1, 11, 11, fill=fill, outline=fill)

    def _hotkey_status(self, ok):
        label = self.hotkey_combo["label"]
        if ok:
            self.key_status.config(text=f"Pronto: aperte {label} em qualquer lugar para abrir o buscador.", fg=MUTED)
        else:
            self.key_status.config(text=f"{label} já está sendo usado por outro programa. Clique em Alterar e "
                                        "escolha outra combinação.", fg=CUT_FG)

    def capture_hotkey(self):
        """Espera a próxima combinação de teclas e passa a usá-la como atalho."""
        self.key_label.config(text="Aperte a combinação…", fg=ACCENT)
        self.key_box.set_outline(ACCENT)
        self.hotkey.pause()   # não dispara o atalho antigo enquanto escolhe

        def on_key(event):
            if event.keysym in ("Control_L", "Control_R", "Shift_L", "Shift_R", "Alt_L", "Alt_R", "Win_L", "Win_R"):
                return "break"
            mods = event_mods(event)
            names = [label for mod, label in ((MOD_CTRL, "Ctrl"), (MOD_ALT, "Alt"), (MOD_SHIFT, "Shift"),
                                              (MOD_WIN, "Win")) if mods & mod]
            if event.keysym == "Escape" and not mods:
                self._end_capture(self.hotkey_combo)
                return "break"
            if not mods and not event.keysym.startswith("F"):
                self.key_status.config(text="Use pelo menos Ctrl, Alt ou Shift junto (ou uma tecla F1–F12).", fg=MAX_LINE)
                return "break"
            key = {"space": "Espaço", "Return": "Enter", "Tab": "Tab"}.get(event.keysym, event.keysym.upper())
            self._end_capture({"mods": mods, "vk": event.keycode, "label": " + ".join(names + [key])})
            return "break"

        self.root.bind("<KeyPress>", on_key)
        self.root.focus_force()

    def _end_capture(self, combo):
        self.root.unbind("<KeyPress>")
        self.hotkey_combo = combo
        self.cache["hotkey"] = combo
        save_cache(self.cache)
        self.key_label.config(text=combo["label"], fg=TEXT)
        self.key_box.set_outline(BORDER)
        self.hotkey.change(combo)

    def _toggle_startup(self):
        if self.startup.get():
            exe = sys.executable if getattr(sys, "frozen", False) else ""
            if not exe:
                return
            script = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{STARTUP_LNK}');"
                      f"$s.TargetPath='{exe}';$s.Arguments='--background';"
                      f"$s.WorkingDirectory='{os.path.dirname(exe)}';$s.Save()")
            import subprocess
            subprocess.run(["powershell", "-NoProfile", "-Command", script], creationflags=0x08000000)
        else:
            try:
                os.remove(STARTUP_LNK)
            except OSError:
                pass

    def hide_main(self):
        self.root.withdraw()
        self.toast("O Jrector continua rodando — aperte " + self.hotkey_combo["label"], MUTED)

    def quit(self):
        self.link.stop()
        self.root.destroy()

    # ---------- dados ----------
    def _load_presets(self):
        lang = "pt_BR" if self.lang == "pt" else "en_US"
        found = []
        for path in presets.preset_files(language=lang):
            if "Lumetri" in os.path.basename(path):
                continue   # os presets Lumetri guardam a cor em LUTs embutidas, que o script não aplica
            try:
                found += presets.read_presets(path)
            except Exception:  # noqa: BLE001 - arquivo de preset corrompido não derruba o Finder
                continue
        ok = [p for p in found if p.components and not any(c.match_name in LEGACY for c in p.components)]
        self.presets = ok
        self._preset_stamp = self._stamp()
        self.root.after(0, self._rebuild_items)

    def _stamp(self):
        lang = "pt_BR" if self.lang == "pt" else "en_US"
        out = []
        for path in presets.preset_files(language=lang):
            try:
                out.append((path, os.path.getmtime(path)))
            except OSError:
                pass
        return tuple(sorted(out))

    def _check_presets(self):
        """Arquivo de presets mudou? Lê de novo em segundo plano."""
        if getattr(self, "_loading_presets", False) or getattr(self, "_preset_stamp", None) is None:
            return
        if self._stamp() != self._preset_stamp:
            self._loading_presets = True

            def work():
                try:
                    self._load_presets()
                finally:
                    self._loading_presets = False
            threading.Thread(target=work, daemon=True).start()

    def _pump(self):
        """leva para a interface os avisos das threads do atalho e das teclas (a cada 30 ms)"""
        try:
            while True:
                fn, args = self._events.get_nowait()
                try:
                    fn(*args)
                except Exception:  # noqa: BLE001
                    import traceback
                    traceback.print_exc()
        except queue.Empty:
            pass
        self.root.after(30, self._pump)

    def _tick(self):
        self.root.after(1500, self._tick)
        self._check_presets()
        state = self.link.snapshot()
        dv = self._davinci_state()
        fc = self._filmcraft_state()
        self._dot(bool(state or dv or fc))
        self._tick_filmcraft()
        if not state:
            if dv:
                self.link_label.config(text=f"DaVinci · {dv.get('project') or 'projeto'} · "
                                            f"{dv.get('timeline') or 'sem timeline aberta'}", fg=TEXT)
                self._tick_davinci()
            elif fc:
                self.link_label.config(text=f"FilmCraft · {fc.get('project') or 'projeto'} · "
                                            f"{fc.get('timeline') or 'sem sequência aberta'}", fg=TEXT)
            else:
                self.link_label.config(text="Abra o Premiere (com a extensão Jrector Link), o DaVinci ou o FilmCraft",
                                       fg=MUTED)
            return
        self.link_label.config(text=f"Premiere · {state.get('project') or 'projeto'} · "
                                    f"{state.get('timeline') or 'sem sequência aberta'}", fg=TEXT)
        stale = time.time() - self.cache.get("effects_time", 0) > 600
        self._tick_davinci()
        if (not self.effects or stale) and not self._effects_job:
            self._effects_job = True
            threading.Thread(target=self._fetch_effects, daemon=True).start()

    def _davinci_state(self):
        cut = getattr(self.host, "cut", None)
        st = getattr(cut, "_resolve_state", None) if cut else None
        return st if st and not st.get("error") else None

    def _filmcraft_state(self):
        cut = getattr(self.host, "cut", None)
        return getattr(cut, "_filmcraft_state", None) if cut else None

    def _tick_filmcraft(self):
        """lista do FilmCraft: busca uma vez (e a cada 10 min) quando ele está aberto"""
        if self._fc_job or not self._filmcraft_state():
            return
        if self.fc and time.time() - self.cache.get("fc_time", 0) < 600:
            return
        self._fc_job = True
        fc = self.host.cut.filmcraft

        def work():
            result = fc.list_effects()

            def apply():
                self._fc_job = False
                if result.get("ok"):
                    self.fc = {k: result.get(k) or [] for k in ("video", "audio", "vtrans", "atrans", "presets", "looks")}
                    self.cache["fc"], self.cache["fc_time"] = self.fc, time.time()
                    save_cache(self.cache)
                    self._rebuild_items()
            self.root.after(0, apply)

        threading.Thread(target=work, daemon=True).start()

    def _tick_davinci(self):
        """lista de efeitos do DaVinci: busca uma vez (e a cada 10 min) pela fila do DaVinci do Autocut"""
        if self._dv_job or not self._davinci_state():
            return
        if self.dv and time.time() - self.cache.get("dv_time", 0) < 600:
            return
        self._dv_job = True
        cut = self.host.cut

        def done(result):
            def apply():
                self._dv_job = False
                if result.get("ok"):
                    self.dv = {k: result.get(k) or [] for k in ("effects", "vtrans", "atrans", "grades")}
                    self.cache["dv"], self.cache["dv_time"] = self.dv, time.time()
                    save_cache(self.cache)
                    self._rebuild_items()
            self.root.after(0, apply)

        cut._resolve_jobs.put((cut.resolve.dv_effects, done))

    def _fetch_effects(self):
        result = self.link.request({"cmd": "list_effects"}, timeout=20)
        if result.get("ok"):
            self.effects = {k: result.get(k) or [] for k in ("video", "audio", "vtrans", "atrans")}
            self.cache["effects"] = self.effects
            self.cache["effects_time"] = time.time()
            if any("Desfoque" in n for n in self.effects["video"]):
                self.lang = "pt"
            save_cache(self.cache)
            self.root.after(0, self._rebuild_items)
        self._effects_job = None

    def name_for(self, match_name, display_en):
        return (self.cache["names"].get(match_name) or BUILTIN_NAMES.get(self.lang, {}).get(match_name)
                or display_en)

    def _rebuild_items(self):
        items = []
        for kind in ("video", "audio", "vtrans", "atrans"):
            seen = set()
            for name in self.effects.get(kind, []):
                if name in seen or name.startswith("Place captions"):
                    continue
                seen.add(name)
                items.append({"kind": kind, "name": name, "sub": "", "key": f"{kind}:{name}"})
        for e in self.dv.get("effects", []):
            items.append({"kind": "dvfx", "name": e["name"], "sub": f"vai para o Fusion do clipe · {e['category']}",
                          "key": f"dvfx:{e['id']}", "id": e["id"]})
        for g in self.dv.get("grades", []):
            items.append({"kind": "drx", "name": g["name"], "sub": f"PowerGrade · {g['album']}", "key": f"drx:{g['id']}",
                          "id": g["id"]})
        if self.dv:
            items.append({"kind": "dvsave", "name": "Salvar a grade do clipe atual como preset", "key": "dvsave",
                          "sub": "os nós da página Color viram uma grade aqui no buscador, para usar em outros clipes"})
        for kind in ("vtrans", "atrans"):
            for name in self.dv.get(kind, []):
                k = {"vtrans": "dvtrans", "atrans": "dvatrans"}[kind]
                items.append({"kind": k, "name": name, "sub": "", "key": f"{k}:{name}", "id": name})
        for src, kind, sub in (("video", "fcfx", ""), ("audio", "fcafx", ""), ("vtrans", "fcvtrans", ""),
                               ("atrans", "fcatrans", ""), ("presets", "fcpreset", "preset de efeitos do FilmCraft"),
                               ("looks", "fclook", "look do Lumetri no FilmCraft")):
            for name in self.fc.get(src, []):
                items.append({"kind": kind, "name": name, "sub": sub, "key": f"{kind}:{name}", "id": name})
        try:
            os.makedirs(DRX_DIR, exist_ok=True)
            for d, _, files in os.walk(DRX_DIR):
                for f in sorted(files):
                    if f.lower().endswith(".drx"):
                        path = os.path.join(d, f)
                        rel = os.path.relpath(d, DRX_DIR)
                        items.append({"kind": "drx", "name": os.path.splitext(f)[0], "sub": "" if rel == "." else rel,
                                      "key": f"drx:{path}", "id": path})
        except OSError:
            pass
        gallery = getattr(self.host, "gallery", None)
        for it in (gallery.items if gallery else []):
            items.append({"kind": "lib", "name": it["name"], "sub": f"Galeria · {it['category']}", "key": it["key"],
                          "lib": it})
        for p in self.presets:
            sub = " · ".join(x for x in (p.folder, p.description) if x)
            items.append({"kind": "preset", "name": p.name, "sub": sub, "key": f"preset:{p.source}:{p.name}",
                          "preset": p})
        self.items = items
        counts = {k: sum(1 for i in items if i["kind"] == k) for k in ("video", "audio", "vtrans", "atrans", "preset")}
        if hasattr(self, "counts"):
            if not self.effects:
                text = f"{counts['preset']} presets · os efeitos aparecem quando o Premiere conectar"
            else:
                text = (f"{counts['video']} efeitos de vídeo · {counts['audio']} de áudio · "
                        f"{counts['vtrans'] + counts['atrans']} transições · {counts['preset']} presets")
            self.counts.config(text=text)

    # ---------- buscador ----------
    def _build_popup(self):
        pop = tk.Toplevel(self.root)
        pop.withdraw()
        pop.overrideredirect(True)
        pop.attributes("-topmost", True)
        pop.configure(bg=POP_BG)
        self.pop = pop
        # o painel arredondado (borda lisa, aro e sombra) é outra janela, por baixo; esta fica retangular e recuada
        self.glass = glass.GlassBackdrop(pop, POP_BG, POP_LINE, radius=round(POP_RADIUS * SCALE))
        families = set(tkfont.families(pop))
        self.icon_family = next((f for f in ICON_FONTS if f in families), FONT)
        frame = RoundFrame(pop, POP_BG, radius=0, padx=0, pady=0, outline=POP_BG)
        frame.pack(fill="both", expand=True)
        self.pop_frame = frame
        frame.config(width=WIDTH - 2 * self.glass.inset)   # largura fixa; a altura acompanha os resultados
        pop.bind("<Configure>", lambda e: e.widget is pop and self.glass.sync())
        f = frame.inner
        self.query = tk.StringVar()
        top = tk.Frame(f, bg=POP_BG)
        top.pack(fill="x", padx=16 - self.glass.inset, pady=round(10 * SCALE) - self.glass.inset // 2)
        tk.Label(top, text="\uE721", bg=POP_BG, fg=MUTED, font=(self.icon_family, fs(15))).pack(side="left")
        self.entry = tk.Entry(top, textvariable=self.query, bg=POP_BG, fg=TEXT, insertbackground=ACCENT,
                              relief="flat", font=(FONT, fs(16)), highlightthickness=0, bd=0)
        self.entry.pack(side="left", fill="x", expand=True, padx=(12, 0))
        # a linha e a lista só aparecem quando se digita algo: vazio, o buscador é só a barra de busca
        self.sep = tk.Frame(f, bg=POP_SEP, height=1)
        self.list = tk.Canvas(f, bg=POP_BG, highlightthickness=0, width=LIST_W,
                              height=ROW_H * VISIBLE_ROWS)
        self.query.trace_add("write", lambda *_: self._search())
        for key, fn in (("<Escape>", lambda e: self.hide_popup()), ("<Return>", lambda e: self.apply_selected()),
                        ("<Down>", lambda e: self._move(1)), ("<Up>", lambda e: self._move(-1)),
                        ("<Next>", lambda e: self._move(VISIBLE_ROWS)), ("<Prior>", lambda e: self._move(-VISIBLE_ROWS))):
            self.entry.bind(key, fn)
        self.list.bind("<Motion>", self._hover)
        self.list.bind("<Button-1>", self._click)
        self.list.bind("<MouseWheel>", lambda e: self._move(-1 if e.delta > 0 else 1))
        pop.bind("<FocusOut>", lambda e: pop.after(120, self._maybe_hide))

    def show_popup(self):
        if not self.pop.winfo_exists():
            return
        # a lista mostra o editor que estava na frente (o buscador ainda não roubou o foco aqui)
        self.target = keybinds.front_editor()
        self._check_presets()
        self.query.set("")
        self._search()
        self.pop.update_idletasks()
        self.pop_frame._fit()            # mede o conteúdo agora (não espera o próximo ciclo da interface)
        self.pop.update_idletasks()
        # reserva a altura da lista cheia: ao digitar ela cresce e não pode passar da borda da tela
        w = WIDTH
        h = max(120, self.pop.winfo_reqheight() - self.list.winfo_reqheight() + ROW_H * VISIBLE_ROWS)
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        sw, sh = self.pop.winfo_screenwidth(), self.pop.winfo_screenheight()
        x = min(max(8, pt.x - w // 2), sw - w - 8)
        y = min(max(8, pt.y - 40), sh - h - 48)
        self.pop.geometry(f"+{x}+{y}")   # só a posição: a altura acompanha os resultados
        self.pop.deiconify()
        self.pop.lift()
        self.pop.update()
        self.glass.sync()
        force_foreground(int(self.pop.wm_frame(), 16))
        self.entry.focus_force()

    def _maybe_hide(self):
        focused = self.pop.focus_get() if self.pop.winfo_exists() else None
        if focused is None:
            self.hide_popup()

    def hide_popup(self):
        self.pop.withdraw()
        self.glass.hide()
        if self._pick:   # fechou sem escolher (Esc ou clicou fora)
            pick, self._pick = self._pick, None
            pick(None)

    def _search(self):
        q = self.query.get().strip()
        groups = {k: [] for k, _ in SECTIONS}
        usage = self.cache["usage"]
        pool = [i for i in self.items if self.target is None or keybinds.host_of(i["kind"]) in (None, self.target)]
        if q:
            for item in pool:
                s = match_score(q, item["name"])
                if s is None and item["kind"] == "preset" and all(t in norm(item["sub"]) for t in norm(q).split()):
                    s = 30   # achou só na pasta/descrição do preset: entra, mas depois dos nomes
                if s is not None:
                    groups[item["kind"]].append((s + min(10, usage.get(item["key"], 0) * 2), item))
        rows = []
        ordered = sorted((k for k in groups if groups[k]), key=lambda k: -max(s for s, _ in groups[k]))
        for kind in ordered:
            for _, item in sorted(groups[kind], key=lambda x: -x[0])[:12]:
                rows.append(("item", item))
        self.rows = rows
        first = next((i for i, r in enumerate(rows) if r[0] == "item"), 0)
        self.sel, self.scroll = first, 0
        self._draw()

    def _layout(self):
        y, out = 0, []
        for r in self.rows:
            h = HEAD_H if r[0] == "head" else ROW_H
            out.append((y, h))
            y += h
        return out

    def _draw(self):
        c = self.list
        c.delete("all")
        searching = bool(self.query.get().strip())
        if searching != bool(c.winfo_manager()):
            if searching:
                self.sep.pack(fill="x", pady=(round(10 * SCALE) - self.glass.inset // 2, 0))
                c.pack(fill="both", padx=12 - self.glass.inset, pady=(8, 10 - self.glass.inset // 2))
            else:
                self.sep.pack_forget()
                c.pack_forget()
        if not searching:
            if hasattr(self, "pop_frame"):
                self.pop.update_idletasks()
                self.pop_frame._fit()
            return
        layout = self._layout()
        view_h = ROW_H * VISIBLE_ROWS
        total = layout[-1][0] + layout[-1][1] if layout else 0
        c.config(height=min(view_h, max(ROW_H, total)))
        if hasattr(self, "pop_frame"):
            self.list.update_idletasks()   # a lista já mudou de altura: mede e ajusta a moldura agora
            self.pop_frame._fit()
        if not self.rows:
            msg = ("Digite o nome de um efeito, transição ou preset" if not self.query.get().strip()
                   else "Nada encontrado")
            c.config(height=ROW_H)
            c.create_text(10, ROW_H / 2, text=msg, anchor="w", fill=MUTED, font=(FONT, fs(10)))
            return
        if self.sel < len(layout):   # mantém a linha escolhida visível
            y, h = layout[self.sel]
            if y < self.scroll:
                self.scroll = y if self.sel == 0 or self.rows[self.sel - 1][0] != "head" else layout[self.sel - 1][0]
            elif y + h > self.scroll + view_h:
                self.scroll = y + h - view_h
        keys = {b["key"]: b["label"] for b in self.cache["bindings"]}
        tags = {"video": "efeito", "audio": "efeito", "vtrans": "transição", "atrans": "transição",
                "preset": "preset", "lib": "galeria", **DV_TAGS, **FC_TAGS}
        name_font, tag_font = (FONT, fs(11)), (FONT, fs(9))
        key_font = (MONO, fs(9))
        nf, tf, kf = (tkfont.Font(root=c, font=x) for x in (name_font, tag_font, key_font))
        sq = round(22 * SCALE)          # quadradinho do ícone
        x_name = 8 + sq + 12
        for i, (r, (y, h)) in enumerate(zip(self.rows, layout)):
            y -= self.scroll
            if y + h < 0 or y > view_h or r[0] == "head":
                continue
            item, on = r[1], i == self.sel
            cy = y + h / 2
            if on:
                round_rect(c, 0, y + 1, LIST_W, y + h - 1, 8, fill=ACCENT, outline=ACCENT)
            fg = "#ffffff" if on else TEXT
            color = KIND_COLOR.get(item["kind"], "#5e5ce6")
            round_rect(c, 8, cy - sq / 2, 8 + sq, cy + sq / 2, 6, fill=color, outline=color)
            c.create_text(8 + sq / 2, cy, text=KIND_ICON.get(item["kind"], "\uE9E9"), fill="#ffffff",
                          font=(self.icon_family, fs(9)))
            key = keys.get(item["key"])
            right = LIST_W - 10
            if key:   # a tecla do preset, numa tecla cinza (azul-clara na linha escolhida)
                kw = kf.measure(key) + 16
                kh = round(11 * SCALE)
                fill = "#3b9bff" if on else POP_KEY
                round_rect(c, right - kw, cy - kh, right, cy + kh, 6, fill=fill, outline=fill)
                c.create_text(right - kw / 2, cy, text=key, fill=fg, font=key_font)
                right -= kw + 10
            else:
                tag = tags.get(item["kind"], "")
                c.create_text(right, cy, text=tag, anchor="e", fill=fg if on else MUTED, font=tag_font)
                right -= tf.measure(tag) + 12
            name = item["name"]
            room = right - x_name
            if nf.measure(name) > room:
                while name and nf.measure(name + "…") > room:
                    name = name[:-1]
                name += "…"
            c.create_text(x_name, cy, text=name, anchor="w", fill=fg, font=name_font)

    def _move(self, step):
        if not self.rows:
            return "break"
        i = self.sel
        direction = 1 if step > 0 else -1
        for _ in range(abs(step)):
            j = i + direction
            while 0 <= j < len(self.rows) and self.rows[j][0] == "head":
                j += direction
            if 0 <= j < len(self.rows):
                i = j
        self.sel = i
        self._draw()
        return "break"

    def _row_at(self, y):
        y += self.scroll
        for i, (top, h) in enumerate(self._layout()):
            if top <= y < top + h:
                return i
        return None

    def _hover(self, event):
        i = self._row_at(event.y)
        if i is not None and self.rows[i][0] == "item" and i != self.sel:
            self.sel = i
            self._draw()

    def _click(self, event):
        i = self._row_at(event.y)
        if i is not None and self.rows[i][0] == "item":
            self.sel = i
            self.apply_selected()

    # ---------- aplicar ----------
    def apply_selected(self):
        if not self.rows or self.rows[self.sel][0] != "item":
            return "break"
        item = self.rows[self.sel][1]
        if self._pick:
            pick, self._pick = self._pick, None
            self.hide_popup()
            pick(item)
            return "break"
        self.hide_popup()
        self.apply_item(item)
        return "break"

    def apply_item(self, item, prefix=""):
        key = item["key"]
        self.cache["usage"][key] = self.cache["usage"].get(key, 0) + 1
        self.cache["recent"] = [key] + [k for k in self.cache["recent"] if k != key][:19]
        save_cache(self.cache)
        if item["kind"] == "lib":
            self._apply_gallery(item, prefix)
            return
        if item["kind"] in keybinds.DV_KINDS:
            self._apply_davinci(item, prefix)
            return
        if item["kind"] in keybinds.FC_KINDS:
            if not self._filmcraft_state():
                self.toast("Abra o FilmCraft com o canal de controle (--control) para aplicar.", CUT_FG)
                return
            fc = self.host.cut.filmcraft

            def fc_work():
                result = fc.apply(FC_APPLY[item["kind"]], item.get("id") or item["name"])
                self.root.after(0, lambda: self._applied(item, result, prefix))

            threading.Thread(target=fc_work, daemon=True).start()
            return
        if not self.link.connected():
            self.toast("Abra o Premiere para aplicar (a extensão Jrector Link precisa estar ativa).", CUT_FG)
            return
        if item["kind"] == "preset":
            cmd = {"cmd": "apply_preset", "preset": presets.to_command(item["preset"], self.name_for)}
        else:
            cmd = {"cmd": "apply_effect", "kind": item["kind"], "name": item["name"]}

        def work():
            result = self.link.request(cmd, timeout=20)
            self.root.after(0, lambda: self._applied(item, result, prefix))

        threading.Thread(target=work, daemon=True).start()

    def _apply_gallery(self, item, prefix):
        gallery = getattr(self.host, "gallery", None)
        if gallery is None:
            return
        it = item.get("lib") or next((i for i in gallery.items if i["key"] == item["key"]), None)
        if it is None:
            self.toast(f"“{item['name']}” não está mais na Galeria", CUT_FG)
            return

        def done(res):
            def show():
                gallery._inserted(it, res, prefix)
                if res.get("ok"):
                    self.toast((f"{prefix} · " if prefix else "") + f"✓ {it['name']} inserido", MARGIN_FG)
                else:
                    self.toast(res.get("error") or "Não foi possível inserir.", CUT_FG)
            self.root.after(0, show)

        gallery.insert(it, prefix, done=done)

    def _apply_davinci(self, item, prefix):
        if not self._davinci_state():
            self.toast("Abra o DaVinci para aplicar (Preferências > Sistema > Geral > Script externo: Local).", CUT_FG)
            return
        cut = self.host.cut
        if item["kind"] == "dvsave":
            from tkinter import simpledialog
            name = simpledialog.askstring("Salvar grade do DaVinci", "Nome da grade (ex.: CST Rec709):", parent=self.root)
            if not name:
                return

            def saved(result):
                def show():
                    if result.get("ok"):
                        self._rebuild_items()
                        self.toast(f"✓ Grade “{result['name']}” salva: procure por ela no buscador", MARGIN_FG)
                    else:
                        self.toast(result.get("error") or "Não foi possível salvar a grade.", CUT_FG)
                self.root.after(0, show)

            cut._resolve_jobs.put((lambda: cut.resolve.dv_save_grade(name, DRX_DIR), saved))
            return
        ident = item.get("id") or item["key"].split(":", 1)[1]
        done = lambda result: self.root.after(0, lambda: self._applied(item, result, prefix))
        cut._resolve_jobs.put((lambda: cut.resolve.dv_apply(item["kind"], ident), done))

    def _applied(self, item, result, prefix=""):
        if not result.get("ok"):
            self.toast((f"{prefix} · " if prefix else "") + (result.get("error") or "Não foi possível aplicar."), CUT_FG)
            return
        if result.get("matchName"):   # aprende a ligação nome traduzido <-> nome interno (para os presets)
            self.cache["names"][result["matchName"]] = item["name"]
            save_cache(self.cache)
        n = result.get("count", 1)
        text = (f"{prefix} · " if prefix else "") + f"✓ {item['name']} aplicado em {n} clipe{'s' if n != 1 else ''}"
        if item["kind"] == "dvfx":
            text += " (no Fusion do clipe)"
        if result.get("missing"):
            text += f" · faltou: {', '.join(result['missing'])}"
            self.toast(text, MAX_LINE)
        else:
            self.toast(text, MARGIN_FG)

    def toast(self, text, color):
        """Aviso discreto embaixo, no centro da tela, que some sozinho."""
        tw = tk.Toplevel(self.root)
        tw.overrideredirect(True)
        tw.attributes("-topmost", True)
        tw.configure(bg=KEY_COLOR)
        tw.attributes("-transparentcolor", KEY_COLOR)
        box = RoundFrame(tw, G("#141414"), radius=14, padx=16, pady=10, outline=color, fill_x=False)
        box.pack()
        tk.Label(box.inner, text=text, bg=G("#141414"), fg=TEXT, font=(FONT, 10)).pack()
        tw.update_idletasks()
        w, h = tw.winfo_reqwidth(), tw.winfo_reqheight()
        tw.geometry(f"+{(tw.winfo_screenwidth() - w) // 2}+{tw.winfo_screenheight() - h - 90}")
        tw.attributes("-alpha", 0.0)

        def fade(a, step):
            if not tw.winfo_exists():
                return
            a += step
            if a >= 1 and step > 0:
                tw.attributes("-alpha", 1.0)
                tw.after(1800, lambda: fade(1.0, -0.1))
                return
            if a <= 0:
                tw.destroy()
                return
            tw.attributes("-alpha", a)
            tw.after(20, lambda: fade(a, step))

        fade(0.0, 0.15)


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    root = tk.Tk()
    Finder(root, background="--background" in sys.argv)
    root.mainloop()
