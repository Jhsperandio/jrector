"""Jrector · Downloader: baixa vídeos do YouTube e joga direto numa pasta "YouTube" do Premiere ou do DaVinci."""
import json
import os
import queue
import subprocess
import threading
import time
import tkinter as tk
import urllib.request
from tkinter import filedialog, messagebox, ttk

from . import engine, filmcraft, link, paths, preview, ytdl
from .app import (EDITOR_NAMES, G, ON_FG, TStringVar, tr, ACCENT, ACCENT_HOVER, TAB_ON, TAB_ON_HOVER, ASSETS, BG, BORDER, CARD, CUT_FG, DND_FILES, FIELD, FONT, MARGIN_FG, MAX_LINE,
                  MUTED, PANEL, TEXT, ResizeGrip, RoundFrame, ThinScrollbar, Toggle, Tooltip, TkinterDnD, info_icon, make_button,
                  round_rect)

try:
    from tkinterdnd2 import DND_TEXT
except ImportError:
    DND_TEXT = None

CONFIG_FILE = os.path.join(paths.DATA_DIR, "downloader.json")
DEFAULT_FOLDER = os.path.join(os.path.expanduser("~"), "Videos", "Jrector Downloads")
THUMB_W, THUMB_H = 112, 63
TRIM_W, TRIM_H = 400, 225   # prévia do trecho
TRIM_CHUNK = 30.0           # a prévia toca em pedaços: o som de cada pedaço é preparado antes de tocar
BRACKET = "#4a8ef0"         # colchetes de início e fim (os mesmos da Galeria)


def load_config():
    try:
        with open(CONFIG_FILE, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def save_config(data):
    try:
        os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
        with open(CONFIG_FILE, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
    except OSError:
        pass


def premiere_title_path():
    """Lê o caminho do projeto no título da janela do Premiere ("Adobe Premiere - C:\\...\\x.prproj *")."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    found = []

    def callback(hwnd, _):
        length = user32.GetWindowTextLengthW(hwnd)
        if length and user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value
            if title.startswith("Adobe Premiere") and ".prproj" in title:
                found.append(title[title.index(" - ") + 3:title.index(".prproj") + 7])
        return True

    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(callback)
    user32.EnumWindows(proc, 0)
    return found[0] if found else None


def fmt_duration(sec):
    if not sec:
        return ""
    sec = int(sec)
    h, m, s = sec // 3600, sec // 60 % 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fmt_clock(sec):
    """1:23.4 (ou 1:02:03.4): tempo dentro do vídeo, com décimo"""
    sec = max(0.0, sec or 0.0)
    h, rest = divmod(sec, 3600)
    m, s = divmod(rest, 60)
    return f"{int(h)}:{int(m):02d}:{s:04.1f}" if h else f"{int(m)}:{s:04.1f}"


def draw_wave(c, peaks, w, h, color):
    """forma de onda num desenho só (o contorno de cima e o de baixo)"""
    mid, n, amp = h / 2, len(peaks), h / 2 - 3
    if n < 2:
        return
    top = [v for i, p in enumerate(peaks) for v in (i / (n - 1) * w, mid - max(p * amp, 0.5))]
    bottom = [v for i in range(n - 1, -1, -1) for v in (i / (n - 1) * w, mid + max(peaks[i] * amp, 0.5))]
    c.create_polygon(top + bottom, fill=color, outline=color)


def fmt_speed(bps):
    if not bps:
        return ""
    return f"{bps / 1e6:.1f} MB/s" if bps >= 1e6 else f"{bps / 1e3:.0f} KB/s"


class ProgressBar(tk.Canvas):
    """Barra fina e arredondada, com animação suave entre valores."""

    def __init__(self, parent, bg, color=ACCENT):
        super().__init__(parent, height=6, bg=bg, highlightthickness=0)
        self.value, self.target, self.color = 0.0, 0.0, color
        self.bind("<Configure>", lambda e: self.draw())
        self._job = None

    def set(self, value, color=None):
        self.target = max(0.0, min(1.0, value))
        if color:
            self.color = color
        if not self._job:
            self._step()

    def _step(self):
        self.value += (self.target - self.value) * 0.35
        if abs(self.target - self.value) < 0.002:
            self.value = self.target
        self.draw()
        self._job = self.after(16, self._step) if self.value != self.target else None

    def draw(self):
        self.delete("all")
        w = max(10, self.winfo_width())
        round_rect(self, 0, 0, w, 6, 3, fill=BORDER, outline=BORDER)
        if self.value > 0.005:
            round_rect(self, 0, 0, max(6, w * self.value), 6, 3, fill=self.color, outline=self.color)


class Item:
    """Um link na fila."""

    def __init__(self, url):
        self.url = url
        self.title = url
        self.channel = ""
        self.duration = 0
        self.thumb_url = ""
        self.path = ""
        self.state = "queued"      # queued | info | download | merge | convert | send | done | error | cancelled
        self.message = "Na fila"
        self.cancel = False
        self.section = None        # (início, fim) em segundos: baixa só esse trecho
        self.quality = None        # qualidade só deste item (None = a escolhida na tela)
        self.h264 = None           # garantir H.264 só deste item (None = o interruptor da tela)
        self.widgets = {}

    def section_text(self):
        return f"✂ {fmt_clock(self.section[0])}–{fmt_clock(self.section[1])}" if self.section else ""


class Downloader:
    def __init__(self, root, parent=None, host=None):
        self.root = root
        self.parent = parent or root
        self.host = host
        self.cfg = load_config()
        self.items = []
        self.jobs = queue.Queue()
        self._thumbs = {}
        if host is None:
            root.title("Jrector · Downloader")
            root.configure(bg=BG)
            root.geometry("620x900+60+20")
            root.minsize(540, 680)
            try:
                root.iconbitmap(default=os.path.join(ASSETS, "downloader.ico"))
            except tk.TclError:
                pass
        self._styles()

        self.quality = tk.StringVar(value=self.cfg.get("quality", "1080"))
        self.h264 = tk.BooleanVar(value=self.cfg.get("h264", True))
        self.playlist = tk.BooleanVar(value=self.cfg.get("playlist", False))
        self.folder = tk.StringVar(value=self.cfg.get("folder", DEFAULT_FOLDER))
        self.sync = tk.BooleanVar(value=self.cfg.get("sync", True))
        self.dest_shown = tk.StringVar(value=self.folder.get())
        self.bin_name = tk.StringVar(value=self.cfg.get("bin", "YouTube"))
        self.auto_send = tk.BooleanVar(value=self.cfg.get("auto_send", True))
        self.url_var = tk.StringVar()
        self.status = TStringVar(value="Cole um link do YouTube para começar.")
        self.link_pref = self.cfg.get("link_pref", "premiere")
        ytdl.cookies_browser = self.cfg.get("cookies_browser", "") or ""

        self._build()
        self._start_link()
        threading.Thread(target=self._worker, daemon=True).start()
        if host is None:
            root.protocol("WM_DELETE_WINDOW", self.on_close)

    def _styles(self):
        s = ttk.Style(self.root)
        s.theme_use("clam")
        s.configure("DL.TCombobox", fieldbackground=FIELD, background=CARD, foreground=TEXT, arrowcolor=TEXT,
                    bordercolor=BORDER, lightcolor=FIELD, darkcolor=FIELD, padding=6)
        s.map("DL.TCombobox", fieldbackground=[("readonly", FIELD)], foreground=[("readonly", TEXT)],
              selectbackground=[("readonly", FIELD)], selectforeground=[("readonly", TEXT)])
        self.root.option_add("*TCombobox*Listbox.background", FIELD)
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        self.root.option_add("*TCombobox*Listbox.font", (FONT, 10))

    # ---------- interface ----------
    def _build(self):
        root = self.parent
        header = tk.Frame(root, bg=BG)
        header.pack(fill="x", padx=16, pady=(12, 6))
        if self.host is None:
            try:
                self.logo = tk.PhotoImage(file=os.path.join(ASSETS, "logo_40.png"))
                tk.Label(header, image=self.logo, bg=BG).pack(side="left", padx=(0, 8))
            except tk.TclError:
                pass
            tk.Label(header, text="Jrector", bg=BG, fg=TEXT, font=(FONT, 16, "bold")).pack(side="left")
            tk.Label(header, text=" Downloader", bg=BG, fg=ACCENT, font=(FONT, 16, "bold")).pack(side="left")
        else:
            tk.Label(header, text="Download do YouTube", bg=BG, fg=TEXT, font=(FONT, 13, "bold")).pack(side="left")

        self._build_link_bar(root)

        # campo do link
        box = RoundFrame(root, FIELD, radius=14, padx=10, pady=6, outline=BORDER)
        box.pack(fill="x", padx=16, pady=(4, 0))
        self.url_box = box
        row = box.inner
        tk.Label(row, text="🔗", bg=FIELD, fg=MUTED, font=(FONT, 12)).pack(side="left")
        self.entry = tk.Entry(row, textvariable=self.url_var, bg=FIELD, fg=TEXT, insertbackground=TEXT,
                              relief="flat", font=(FONT, 11), highlightthickness=0)
        self.entry.pack(side="left", fill="x", expand=True, padx=6, pady=6)
        self.entry.bind("<Return>", lambda e: self.add_from_entry())
        self.entry.bind("<FocusIn>", lambda e: (box.set_outline(ACCENT), self._placeholder(False)))
        self.entry.bind("<FocusOut>", lambda e: (box.set_outline(BORDER), self._placeholder(True)))
        make_button(row, "Colar", self.paste, small=True).pack(side="left", padx=(0, 6))
        trim = make_button(row, "✂  Trecho", self.open_trim, small=True)
        trim.pack(side="left", padx=(0, 6))
        Tooltip(trim, "Ver o vídeo e escolher só o trecho que vai baixar")
        self.btn_go = make_button(row, "↓  Baixar", self.add_from_entry, primary=True, small=True)
        self.btn_go.pack(side="left")
        self._placeholder(True)
        self._build_trim(root)

        # status por baixo de tudo, depois os ajustes; a fila ocupa o que sobrar
        tk.Label(root, textvariable=self.status, bg=BG, fg=MUTED, font=(FONT, 9), anchor="w").pack(
            side="bottom", fill="x", padx=16, pady=(4, 10))
        settings = RoundFrame(root, PANEL, radius=16, padx=12, pady=10)
        settings.pack(side="bottom", fill="x", padx=16, pady=(8, 0))
        self._build_settings(settings.inner)

        title = tk.Frame(root, bg=BG)
        title.pack(fill="x", padx=16, pady=(12, 4))
        tk.Label(title, text="Downloads", bg=BG, fg=TEXT, font=(FONT, 11, "bold")).pack(side="left")
        self.count_label = tk.Label(title, text="", bg=BG, fg=MUTED, font=(FONT, 9))
        self.count_label.pack(side="left", padx=8)
        make_button(title, "Abrir pasta", self.open_folder, small=True).pack(side="right")
        self.btn_clear = make_button(title, "Limpar concluídos", self.clear_done, small=True)
        self.btn_clear.pack(side="right", padx=6)

        qbox = RoundFrame(root, PANEL, radius=16, padx=6, pady=8, stretch=True)
        qbox.pack(fill="both", expand=True, padx=16)
        self.qcanvas = tk.Canvas(qbox.inner, bg=PANEL, highlightthickness=0)
        bar = ThinScrollbar(qbox.inner, self.qcanvas.yview, PANEL)
        self.qcanvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.qcanvas.pack(side="left", fill="both", expand=True)
        self.qlist = tk.Frame(self.qcanvas, bg=PANEL)
        win = self.qcanvas.create_window(0, 0, window=self.qlist, anchor="nw")
        self.qlist.bind("<Configure>", lambda e: self.qcanvas.configure(scrollregion=self.qcanvas.bbox("all")))
        self.qcanvas.bind("<Configure>", lambda e: (self.qcanvas.itemconfigure(win, width=e.width), self._empty_hint()))
        root.bind_all("<MouseWheel>", lambda e: self.qcanvas.yview_scroll(-1 if e.delta > 0 else 1, "units")
                      if str(e.widget).startswith(str(self.qcanvas)) else None, add="+")
        self._empty_hint()
        self._setup_drop()

    # ---------- trecho: ver o vídeo direto do YouTube e marcar início e fim antes de baixar ----------
    def _build_trim(self, root):
        self.trim = None            # {url, meta, dur, start, end, pos, peaks} do vídeo aberto no painel
        self._trim_token = 0        # muda a cada vídeo aberto/fechado: respostas atrasadas são ignoradas
        self._frame_req = 0
        self._t_drag = None
        self._t_active = False      # tocando (inclui a espera entre um pedaço e outro)
        self._t_ticking = False
        self.tplayer = preview.Player(self.root, size=(TRIM_W, TRIM_H), wav_name="jrector_downloader_preview.wav")
        self.tplayer.max_dur = TRIM_CHUNK
        box = RoundFrame(root, PANEL, radius=16, padx=10, pady=8)
        self.trim_box = box
        f = box.inner
        top = tk.Frame(f, bg=PANEL)
        top.pack(fill="x")
        self.t_title = tk.Label(top, text="", bg=PANEL, fg=TEXT, font=(FONT, 10, "bold"), anchor="w")
        self.t_title.pack(side="left", fill="x", expand=True)
        make_button(top, "✕", self.close_trim, small=True).pack(side="right")
        self.t_view = tk.Canvas(f, height=TRIM_H, bg=G("#0b0b0b"), highlightthickness=0)
        self.t_view.pack(fill="x", pady=(6, 0))
        grip = ResizeGrip(f, self.t_view, "downloader_trim", 225, 120, 540, PANEL, on_resize=self._trim_resize)
        grip.pack(fill="x")
        self._trim_size(grip.h)
        # barra de tempo: colchetes azuis = início e fim do trecho; a linha branca = onde o vídeo está.
        # Clique perto de um colchete para movê-lo; em qualquer outro ponto, o vídeo vai para lá
        self.t_bar = tk.Canvas(f, height=46, bg=G("#0b0b0b"), highlightthickness=0, cursor="sb_h_double_arrow")
        self.t_bar.pack(fill="x", pady=(4, 0))
        ResizeGrip(f, self.t_bar, "downloader_bar", 46, 30, 160, PANEL).pack(fill="x")
        self.t_bar.bind("<Button-1>", self._trim_press)
        self.t_bar.bind("<B1-Motion>", self._trim_drag)
        self.t_bar.bind("<ButtonRelease-1>", self._trim_release)
        self.t_bar.bind("<Configure>", lambda e: self._trim_draw())
        row = tk.Frame(f, bg=PANEL)
        row.pack(fill="x", pady=(6, 0))
        self.t_play = make_button(row, "▶  Tocar", self._trim_toggle, small=True)
        self.t_play.pack(side="left")
        Tooltip(self.t_play, "Toca a partir da linha branca")
        sec = make_button(row, "▶  Trecho", self._trim_play_section, small=True)
        sec.pack(side="left", padx=(6, 0))
        Tooltip(sec, "Toca só o trecho marcado, do início ao fim")
        self.t_times = tk.Label(row, text="", bg=PANEL, fg=MUTED, font=(FONT, 9))
        self.t_times.pack(side="left", padx=10)
        mrow = tk.Frame(f, bg=PANEL)
        mrow.pack(fill="x", pady=(6, 0))
        tk.Label(mrow, text="No ponto do vídeo:", bg=PANEL, fg=MUTED, font=(FONT, 8)).pack(side="left")
        for label, which in (("{  Início", "start"), ("Fim  }", "end")):
            make_button(mrow, label, lambda w=which: self._trim_set_here(w), small=True).pack(side="left", padx=(6, 0))
        make_button(mrow, "Inteiro", self._trim_reset, small=True).pack(side="left", padx=(6, 0))
        self.t_go = make_button(mrow, "↓  Baixar trecho", self._trim_download, primary=True, small=True)
        self.t_go.pack(side="right")

    def open_trim(self):
        text = self.url_var.get()
        from_entry = not text.startswith("Cole aqui")
        if not from_entry:
            try:
                text = self.root.clipboard_get()
            except tk.TclError:
                text = ""
        urls = ytdl.find_urls(text)
        if not urls:
            self.status.set("Cole o link do vídeo e clique em “✂ Trecho” para escolher o pedaço que vai baixar.")
            return
        if from_entry:
            self.url_var.set("")
        self.close_trim()
        self._trim_token += 1
        token, url = self._trim_token, urls[0]
        self.trim = {"url": url, "meta": None, "dur": 0.0, "start": 0.0, "end": 0.0, "pos": 0.0, "peaks": []}
        self.t_title.config(text="Abrindo o vídeo…")
        self.t_go.set_enabled(False)
        self.trim_box.pack(fill="x", padx=16, pady=(8, 0), after=self.url_box)
        self._trim_message("Carregando a prévia do YouTube…")
        self._trim_draw()
        if len(urls) > 1:
            self.status.set("O trecho é escolhido um vídeo por vez: abri o primeiro link.")

        def work():
            try:
                meta = ytdl.preview_streams(url)
            except Exception as e:  # noqa: BLE001 - erro mostrado no painel
                msg = ytdl.friendly_error(e)
                self.root.after(0, lambda: self._trim_failed(token, msg))
                return
            self.root.after(0, lambda: self._trim_loaded(token, meta))

        threading.Thread(target=work, daemon=True).start()

    def close_trim(self):
        self._trim_token += 1
        self._trim_stop()
        self.trim = None
        self.trim_box.pack_forget()

    def _trim_size(self, h):
        """tamanho da prévia do trecho (16:9) pela altura que o usuário deixou na alça"""
        global TRIM_W, TRIM_H
        TRIM_H, TRIM_W = h, round(h * 16 / 9)
        self.tplayer.size = (TRIM_W, TRIM_H)

    def _trim_resize(self, h):
        self._trim_stop()
        self._trim_size(h)
        if self.trim and self.trim["meta"]:
            self._trim_frame(self.trim["pos"])

    def _trim_message(self, text, color=MUTED):
        c = self.t_view
        c.delete("all")
        c.create_text(12, 12, anchor="nw", text=text, fill=color, font=(FONT, 9), width=max(200, c.winfo_width() - 24))

    def _trim_failed(self, token, msg):
        if token != self._trim_token:
            return
        self.t_title.config(text="Não deu para abrir o vídeo")
        self._trim_message(f"Erro: {msg[:300]}", CUT_FG)

    def _trim_loaded(self, token, meta):
        t = self.trim
        if token != self._trim_token or not t:
            return
        t.update(meta=meta, dur=meta["duration"], end=meta["duration"])
        self.t_title.config(text=meta["title"])
        if t["dur"] <= 0:   # transmissão ao vivo: não tem como marcar o fim
            self._trim_message("Esse vídeo não informa a duração (transmissão ao vivo?): baixe pelo botão “Baixar”.",
                               MAX_LINE)
            return
        self.t_go.set_enabled(True)
        self._trim_draw()
        self._trim_cover(token, meta["thumbnail"])
        ffmpeg = engine.find_tool("ffmpeg")
        if ffmpeg and meta["audio_url"] and t["dur"] <= 3 * 3600:   # forma de onda: lê só o áudio, em segundo plano
            def work():
                pk = preview.peaks(meta["audio_url"], ffmpeg, n=400, input_args=meta["audio_args"])
                self.root.after(0, lambda: self._trim_peaks(token, pk))
            threading.Thread(target=work, daemon=True).start()

    def _trim_peaks(self, token, pk):
        if token == self._trim_token and self.trim:
            self.trim["peaks"] = pk
            self._trim_draw()

    def _trim_cover(self, token, url):
        """ao abrir, a miniatura do YouTube (o primeiro quadro costuma ser preto); sem ela, o quadro do início"""
        size = (TRIM_W, TRIM_H)

        def work():
            try:
                from io import BytesIO
                from PIL import Image
                img = Image.open(BytesIO(urllib.request.urlopen(url, timeout=10).read())).convert("RGB")
                img.thumbnail(size)
                back = Image.new("RGB", size, (16, 18, 22))
                back.paste(img, ((size[0] - img.width) // 2, (size[1] - img.height) // 2))
                data = back.tobytes()
            except Exception:  # noqa: BLE001 - sem miniatura: mostra o quadro do início
                self.root.after(0, lambda: self._trim_frame(0.0) if token == self._trim_token else None)
                return
            self.root.after(0, lambda: self._trim_show(self._frame_req, token, data, size))

        if url:
            threading.Thread(target=work, daemon=True).start()
        else:
            self._trim_frame(0.0)

    def _trim_frame(self, at):
        """mostra o quadro do vídeo em 'at' (s), lido direto do YouTube"""
        t, ffmpeg = self.trim, engine.find_tool("ffmpeg")
        if not t or not t["meta"] or not ffmpeg:
            return
        self._frame_req += 1
        req, token, meta, size = self._frame_req, self._trim_token, t["meta"], (TRIM_W, TRIM_H)

        def work():
            data = preview.grab_frame(meta["video_url"], at, ffmpeg, size, meta["video_args"])
            if data:
                self.root.after(0, lambda: self._trim_show(req, token, data, size))

        threading.Thread(target=work, daemon=True).start()

    def _trim_show(self, req, token, data, size):
        if req != self._frame_req or token != self._trim_token or self._t_active or size != (TRIM_W, TRIM_H):
            return
        self._t_img = tk.PhotoImage(data=b"P6 %d %d 255\n" % size + data, format="PPM")
        c = self.t_view
        c.delete("all")
        c.create_image(c.winfo_width() // 2, c.winfo_height() // 2, image=self._t_img)

    def _trim_draw(self):
        c = self.t_bar
        c.delete("all")
        w, h = max(20, c.winfo_width()), max(20, c.winfo_height())
        t = self.trim
        if t and t["peaks"]:
            draw_wave(c, t["peaks"], w, h, "#3fae6f")
        else:
            c.create_rectangle(0, h / 2 - 2, w, h / 2 + 2, fill=BORDER, width=0)
        if not t or t["dur"] <= 0:
            self.t_times.config(text="")
            return
        dur = t["dur"]
        xs, xe = t["start"] / dur * w, t["end"] / dur * w
        c.create_rectangle(0, 0, xs, h, fill=G("#000000"), stipple="gray50", width=0)   # o que fica de fora
        c.create_rectangle(xe, 0, w, h, fill=G("#000000"), stipple="gray50", width=0)
        for x, d in ((xs, 1), (xe, -1)):   # colchetes { }
            c.create_line(x, 2, x, h - 2, fill=BRACKET, width=2)
            c.create_line(x, 2, x + 6 * d, 2, fill=BRACKET, width=2)
            c.create_line(x, h - 2, x + 6 * d, h - 2, fill=BRACKET, width=2)
        px = t["pos"] / dur * w
        c.create_line(px, 0, px, h, fill="white", width=1, tags="pos")
        self.t_times.config(text=f"Início {fmt_clock(t['start'])} · Fim {fmt_clock(t['end'])} · "
                                 f"trecho de {fmt_clock(t['end'] - t['start'])}")

    def _trim_x_to_time(self, x):
        t = self.trim
        return max(0.0, min(t["dur"], x / max(1, self.t_bar.winfo_width()) * t["dur"]))

    def _trim_press(self, e):
        t = self.trim
        if not t or t["dur"] <= 0:
            return
        w = max(1, self.t_bar.winfo_width())
        dist, which = min((abs(e.x - t["start"] / t["dur"] * w), "start"), (abs(e.x - t["end"] / t["dur"] * w), "end"))
        self._t_drag = which if dist <= 8 else "pos"
        self._t_resume = self._t_active and self._t_drag == "pos"
        self._trim_stop()
        self._trim_drag(e)

    def _trim_drag(self, e):
        t = self.trim
        if not t or t["dur"] <= 0 or not self._t_drag:
            return
        x = self._trim_x_to_time(e.x)
        if self._t_drag == "start":
            t["start"] = t["pos"] = min(x, t["end"] - 0.1)
        elif self._t_drag == "end":
            t["end"] = t["pos"] = max(x, t["start"] + 0.1)
        else:
            t["pos"] = x
        self._trim_draw()

    def _trim_release(self, e):
        if not self._t_drag or not self.trim:
            return
        self._t_drag = None
        if self._t_resume:   # estava tocando: continua do ponto novo
            self._trim_play(self.trim["pos"], self.trim["dur"])
        else:
            self._trim_frame(self.trim["pos"])

    def _trim_toggle(self):
        t = self.trim
        if self._t_active:
            self._trim_stop()
        elif t and t["meta"] and t["dur"] > 0:
            self._trim_play(t["pos"] if t["pos"] < t["dur"] - 0.2 else 0.0, t["dur"])

    def _trim_play_section(self):
        t = self.trim
        if t and t["meta"] and t["dur"] > 0:
            self._trim_play(t["start"], t["end"])

    def _trim_play(self, start, until):
        t, ffmpeg = self.trim, engine.find_tool("ffmpeg")
        if not t or not t["meta"] or not ffmpeg:
            return
        meta, token = t["meta"], self._trim_token
        chunk_end = min(until, start + TRIM_CHUNK)
        pmeta = {"duration": t["dur"], "video": True, "audio": bool(meta["audio_url"]),
                 "audio_path": meta["audio_url"], "input_args": meta["video_args"], "audio_args": meta["audio_args"]}

        def ended():
            if token != self._trim_token or not self._t_active:
                return
            if chunk_end < until - 0.05:
                self._trim_play(chunk_end, until)   # emenda o próximo pedaço
            else:
                t["pos"] = until
                self._trim_stop()
                self._trim_draw()

        self._t_active = True
        self.t_play.set_text("■  Parar")
        t["pos"] = start
        self.tplayer.play(meta["video_url"], pmeta, start, ffmpeg, canvas=self.t_view, on_end=ended, end=chunk_end)
        if not self._t_ticking:
            self._t_ticking = True
            self._trim_tick()

    def _trim_tick(self):
        t = self.trim
        if not self._t_active or not t:
            self._t_ticking = False
            return
        if self.tplayer.playing and t["dur"] > 0:
            t["pos"] = self.tplayer.position()
            c = self.t_bar
            px = min(c.winfo_width(), t["pos"] / t["dur"] * c.winfo_width())
            c.coords("pos", px, 0, px, c.winfo_height())
        self.root.after(50, self._trim_tick)

    def _trim_stop(self):
        if self.trim and self.tplayer.playing:
            self.trim["pos"] = self.tplayer.position()
        self._t_active = False
        self.tplayer.stop()
        self.t_play.set_text("▶  Tocar")

    def _trim_set_here(self, which):
        """início ou fim do trecho no ponto onde o vídeo está"""
        t = self.trim
        if not t or t["dur"] <= 0:
            return
        at = self.tplayer.position() if self.tplayer.playing else t["pos"]
        if which == "start":
            t["start"] = min(at, t["end"] - 0.1)
        else:
            t["end"] = max(at, t["start"] + 0.1)
        self._trim_draw()

    def _trim_reset(self):
        t = self.trim
        if t and t["dur"] > 0:
            t["start"], t["end"] = 0.0, t["dur"]
            self._trim_draw()

    def _trim_download(self):
        t = self.trim
        if not t or not t["meta"] or t["dur"] <= 0:
            return
        item = Item(t["url"])
        item.title = t["meta"]["title"]
        if t["start"] > 0.05 or t["end"] < t["dur"] - 0.05:   # o vídeo inteiro marcado = download normal
            item.section = (round(t["start"], 3), round(t["end"], 3))
        self.close_trim()
        self._enqueue([item])

    def _placeholder(self, show):
        hint = tr("Cole aqui o link do YouTube (ou vários)…")
        if show and not self.url_var.get():
            self.entry.config(fg=MUTED)
            self.url_var.set(hint)
        elif not show and self.url_var.get() == hint:
            self.url_var.set("")
            self.entry.config(fg=TEXT)

    def _build_settings(self, f):
        tabbar = RoundFrame(f, CARD, radius=14, padx=3, pady=3)
        tabbar.pack(fill="x")
        self.tabs, self.tab_buttons = {}, {}
        for col, (key, label) in enumerate((("quality", "Qualidade"), ("dest", "Destino"))):
            tabbar.inner.columnconfigure(col, weight=1, uniform="tab")
            b = make_button(tabbar.inner, label, lambda k=key: self.show_tab(k), small=True)
            b.grid(row=0, column=col, sticky="ew", padx=1)
            self.tab_buttons[key] = b
            self.tabs[key] = tk.Frame(f, bg=PANEL)

        q = self.tabs["quality"]
        top = tk.Frame(q, bg=PANEL)
        top.pack(fill="x", pady=(10, 0))
        tk.Label(top, text="Qualidade do vídeo", bg=PANEL, fg=TEXT, font=(FONT, 10, "bold")).pack(side="left")
        info_icon(top, "Se o vídeo não tiver a resolução escolhida, baixa a maior abaixo dela.", PANEL).pack(
            side="left", padx=4)
        labels = [tr(label) for _, label in ytdl.QUALITIES]
        self.quality_label = tk.StringVar(value=tr(dict(ytdl.QUALITIES).get(self.quality.get(), ytdl.QUALITIES[3][1])))
        combo = ttk.Combobox(top, textvariable=self.quality_label, values=labels, state="readonly", width=20,
                             style="DL.TCombobox", font=(FONT, 10))
        combo.pack(side="right")
        combo.bind("<<ComboboxSelected>>", lambda e: self._quality_changed())
        self.quality_hint = tk.Label(q, text="", bg=PANEL, fg=MUTED, font=(FONT, 9), anchor="w", justify="left",
                                     wraplength=520)
        self.quality_hint.pack(fill="x", pady=(6, 0))
        r = tk.Frame(q, bg=PANEL)
        r.pack(fill="x", pady=(8, 0))
        Toggle(r, self.h264, PANEL, command=self._quality_changed).pack(side="left")
        tk.Label(r, text="Garantir H.264 (abre liso no Premiere e no DaVinci)", bg=PANEL, fg=TEXT,
                 font=(FONT, 10)).pack(side="left", padx=8)
        r = tk.Frame(q, bg=PANEL)
        r.pack(fill="x", pady=(8, 0))
        Toggle(r, self.playlist, PANEL).pack(side="left")
        tk.Label(r, text="Link de playlist: baixar todos os vídeos", bg=PANEL, fg=TEXT,
                 font=(FONT, 10)).pack(side="left", padx=8)
        self._quality_changed()

        d = self.tabs["dest"]
        tk.Label(d, text="PASTA DE DOWNLOAD", bg=PANEL, fg=MUTED, font=(FONT, 9, "bold")).pack(anchor="w", pady=(10, 4))
        row = tk.Frame(d, bg=PANEL)
        row.pack(fill="x")
        pbox = RoundFrame(row, FIELD, radius=10, padx=8, pady=4, outline=BORDER)
        pbox.pack(side="left", fill="x", expand=True)
        self.dest_label = tk.Label(pbox.inner, textvariable=self.dest_shown, bg=FIELD, fg=TEXT, font=(FONT, 9),
                                   anchor="w")
        self.dest_label.pack(fill="x", pady=2)
        Tooltip(self.dest_label, "Onde o próximo vídeo vai ser salvo")
        self.btn_browse = make_button(row, "Procurar…", self.pick_folder, small=True)
        self.btn_browse.pack(side="left", padx=(6, 0))
        r = tk.Frame(d, bg=PANEL)
        r.pack(fill="x", pady=(10, 0))
        Toggle(r, self.sync, PANEL, command=self._refresh_dest).pack(side="left")
        tk.Label(r, text="Sincronizar com a pasta do projeto", bg=PANEL, fg=TEXT, font=(FONT, 10, "bold")).pack(
            side="left", padx=8)
        self.sync_hint = tk.Label(d, text="", bg=PANEL, fg=MUTED, font=(FONT, 9), anchor="w", justify="left",
                                  wraplength=520)
        self.sync_hint.pack(fill="x", pady=(4, 0))
        tk.Label(d, text="Pasta no projeto do editor", bg=PANEL, fg=TEXT, font=(FONT, 10, "bold")).pack(anchor="w", pady=(10, 2))
        bbox = RoundFrame(d, FIELD, radius=10, padx=8, pady=2, outline=BORDER, fill_x=False)
        bbox.pack(anchor="w")
        tk.Entry(bbox.inner, textvariable=self.bin_name, bg=FIELD, fg=TEXT, insertbackground=TEXT, relief="flat",
                 font=(FONT, 10), width=24, highlightthickness=0).pack(pady=4)
        r = tk.Frame(d, bg=PANEL)
        r.pack(fill="x", pady=(10, 0))
        Toggle(r, self.auto_send, PANEL).pack(side="left")
        tk.Label(r, text="Enviar para o Premiere/DaVinci assim que terminar", bg=PANEL, fg=TEXT,
                 font=(FONT, 10)).pack(side="left", padx=8)
        self.show_tab(self.cfg.get("tab", "quality"))

    def show_tab(self, key):
        if key not in self.tabs:
            key = "quality"
        self.current_tab = key
        for k, frame in self.tabs.items():
            frame.pack_forget()
            active = k == key
            self.tab_buttons[k].set_colors(TAB_ON if active else CARD, ON_FG if active else MUTED,
                                           hover=TAB_ON_HOVER if active else BORDER)
        self.tabs[key].pack(fill="x")

    def _quality_changed(self):
        label = self.quality_label.get()
        self.quality.set(next((k for k, v in ytdl.QUALITIES if tr(v) == label), "1080"))
        q = self.quality.get()
        if q == "audio":
            hint = "Baixa só o som, em MP3 192 kbps."
        elif q in ("2160", "1440", "best") and self.h264.get():
            hint = ("O YouTube só oferece H.264 até 1080p: acima disso o vídeo é convertido depois do download "
                    "(usa a placa de vídeo se tiver; pode demorar em vídeos longos).")
        else:
            hint = "MP4 com vídeo H.264 e áudio AAC, pronto para editar."
        self.quality_hint.config(text=hint)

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
        self.btn_switch = make_button(bar, "⇄", self._switch_editor, small=True)
        self._switch_shown = False
        self._dot(False)

    def _dot(self, on, color=None):
        self.link_dot.delete("all")
        fill = color or ("#3fae6f" if on else G("#444444"))
        self.link_dot.create_oval(1, 1, 11, 11, fill=fill, outline=fill)

    def _switch_editor(self):
        """Passa para o próximo editor aberto (Premiere, DaVinci, FilmCraft)."""
        names = [n for n, _ in self._editors()]
        if names:
            current = names.index(self.link_pref) if self.link_pref in names else 0
            self.link_pref = names[(current + 1) % len(names)]
        self._link_tick()

    def _start_link(self):
        self.premiere = link.PremiereLink(link.DOWNLOADER_PORT)
        self.premiere.start()
        self._link_job = None
        self._resolve_state = None
        if self.host is not None:
            # dentro do Jrector: usa a conexão e a fila do Autocut. Duas threads falando com a API do DaVinci ao mesmo
            # tempo travam o DaVinci (e às vezes a máquina)
            self.resolve, self._resolve_jobs = self.host.cut.resolve, self.host.cut._resolve_jobs
        else:
            self.resolve = link.ResolveLink()
            self._resolve_jobs = queue.Queue()
            threading.Thread(target=self._resolve_loop, daemon=True).start()
        if self.host is not None:
            self.filmcraft = self.host.cut.filmcraft
        else:
            self.filmcraft = filmcraft.FilmCraftLink()
            self._own_fc_state = None

            def fc_loop():
                while True:
                    try:
                        self._own_fc_state = self.filmcraft.snapshot()
                    except Exception:  # noqa: BLE001
                        self._own_fc_state = None
                    time.sleep(1.5)

            threading.Thread(target=fc_loop, daemon=True).start()
        self.root.after(800, self._link_tick)

    @property
    def _filmcraft_state(self):
        return self.host.cut._filmcraft_state if self.host is not None else self._own_fc_state

    @property
    def _resolve_state(self):
        return self.host.cut._resolve_state if self.host is not None else self._own_resolve_state

    @_resolve_state.setter
    def _resolve_state(self, value):
        self._own_resolve_state = value

    @staticmethod
    def _resolve_running():
        try:
            out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Resolve.exe", "/NH"], capture_output=True,
                                 text=True, creationflags=0x08000000).stdout
            return "Resolve.exe" in out
        except OSError:
            return False

    def _resolve_loop(self):
        while True:
            try:   # pedidos ao Resolve rodam sempre nesta thread (a API dele trava se usada de outra)
                job, done = self._resolve_jobs.get_nowait()
                try:
                    done(job())
                except Exception as e:  # noqa: BLE001
                    done({"ok": False, "error": str(e)})
                continue
            except queue.Empty:
                pass
            state = None
            if self.resolve.installed() and self._resolve_running():
                try:
                    state = self.resolve.snapshot()
                except Exception:  # noqa: BLE001
                    state = None
                state = state or {"app": "resolve", "error": True, "blocked": self.resolve.blocked()}
            self._resolve_state = state
            try:
                item = self._resolve_jobs.get(timeout=2.0)
                self._resolve_jobs.put(item)
            except queue.Empty:
                pass

    def _editors(self):
        """Editores abertos e prontos: [(nome, estado)]."""
        r = self._resolve_state if self._resolve_state and not self._resolve_state.get("error") else None
        return [(n, st) for n, st in (("premiere", self.premiere.snapshot()), ("resolve", r),
                                      ("filmcraft", self._filmcraft_state)) if st]

    def target(self):
        """Editor que vai receber os vídeos: (nome, estado) ou (None, None)."""
        editors = self._editors()
        if not editors:
            return None, None
        return next(((n, st) for n, st in editors if n == self.link_pref), editors[0])

    def _link_tick(self):
        if self._link_job:
            self.root.after_cancel(self._link_job)
        self._link_job = self.root.after(1500, self._link_tick)
        app_name, state = self.target()
        names = [n for n, _ in self._editors()]
        if len(names) > 1:
            following = names[(names.index(app_name) + 1) % len(names)]
            self.btn_switch.set_text("⇄ " + EDITOR_NAMES[following])
            if not self._switch_shown:
                self.btn_switch.pack(side="right")
                self._switch_shown = True
        elif self._switch_shown:
            self.btn_switch.pack_forget()
            self._switch_shown = False
        if not app_name:
            rs = self._resolve_state
            if rs and rs.get("error"):
                self._dot(False, MAX_LINE)
                self.link_label.config(text=rs.get("blocked") or
                                       "DaVinci aberto, mas sem acesso aos scripts (Preferências > Sistema > "
                                       "Geral > Script externo: Local)", fg=MAX_LINE)
            else:
                self._dot(False)
                self.link_label.config(text="Nenhum editor aberto — os vídeos ficam só na pasta do computador",
                                       fg=MUTED)
            self._refresh_dest()
            return
        name = EDITOR_NAMES[app_name]
        self._dot(True)
        self._refresh_dest()
        self.link_label.config(text=f"{name} · {state.get('project') or 'projeto sem nome'} · pasta "
                                    f"“{self.bin_name.get() or 'YouTube'}”", fg=TEXT)

    def send_to_editor(self, paths, done):
        """Importa os arquivos no editor conectado. done(resultado, nome do editor)."""
        app_name, _ = self.target()
        bin_name = self.bin_name.get().strip() or "YouTube"
        if app_name == "premiere":
            threading.Thread(target=lambda: done(self.premiere.import_files(paths, bin_name), "Premiere"),
                             daemon=True).start()
        elif app_name == "resolve":
            self._resolve_jobs.put((lambda: self.resolve.import_media(paths, bin_name),
                                    lambda result: done(result, "DaVinci")))
        elif app_name == "filmcraft":
            threading.Thread(target=lambda: done(self.filmcraft.import_media(paths, bin_name), "FilmCraft"),
                             daemon=True).start()
        else:
            done({"ok": False, "error": "nenhum editor aberto"}, None)

    # ---------- fila ----------
    def _empty_hint(self):
        if self.items:
            return
        for child in self.qlist.winfo_children():
            child.destroy()
        hint = tk.Frame(self.qlist, bg=PANEL)
        hint.pack(fill="both", expand=True, pady=60)
        tk.Label(hint, text="↓", bg=PANEL, fg=ACCENT, font=(FONT, 26, "bold")).pack()
        tk.Label(hint, text="Cole um link acima ou arraste o link do navegador para cá", bg=PANEL, fg=MUTED,
                 font=(FONT, 10)).pack()
        tk.Label(hint, text="O vídeo baixa e entra sozinho na pasta “YouTube” do seu projeto", bg=PANEL, fg=MUTED,
                 font=(FONT, 9)).pack(pady=(2, 0))

    def paste(self):
        try:
            text = self.root.clipboard_get()
        except tk.TclError:
            text = ""
        self.add_urls(text)

    def add_from_entry(self):
        text = self.url_var.get()
        if text.startswith("Cole aqui"):
            return self.paste()
        self.add_urls(text)
        self.url_var.set("")

    def add_urls(self, text):
        urls = ytdl.find_urls(text)
        if not urls:
            self.status.set("Nenhum link encontrado. Copie o endereço do vídeo no navegador e cole aqui.")
            return
        self._enqueue([Item(url) for url in urls])

    def _enqueue(self, items):
        if not self.items:
            for child in self.qlist.winfo_children():
                child.destroy()
        for item in items:
            self.items.append(item)
            self._card(item)
            self.jobs.put(item)
        self.status.set(f"{len(items)} link(s) adicionado(s) à fila." if len(items) > 1 or not items[0].section
                        else f"Trecho {items[0].section_text()[2:]} adicionado à fila.")
        self._update_count()

    def _card(self, item):
        card = RoundFrame(self.qlist, CARD, radius=12, padx=8, pady=8)
        card.pack(fill="x", pady=3, padx=2)
        inner = card.inner
        thumb = tk.Canvas(inner, width=THUMB_W, height=THUMB_H, bg=CARD, highlightthickness=0)
        thumb.pack(side="left", anchor="n")
        round_rect(thumb, 0, 0, THUMB_W, THUMB_H, 8, fill=G("#141414"), outline=G("#141414"), tags="ph")
        thumb.create_text(THUMB_W / 2, THUMB_H / 2, text="▶", fill=G("#444444"), font=(FONT, 16), tags="ph")
        body = tk.Frame(inner, bg=CARD)
        body.pack(side="left", fill="x", expand=True, padx=(10, 4))
        title = tk.Label(body, text=item.title, bg=CARD, fg=TEXT, font=(FONT, 10, "bold"), anchor="w",
                         justify="left", wraplength=330)
        title.pack(fill="x")
        meta = tk.Label(body, text=item.section_text(), bg=CARD, fg=MUTED, font=(FONT, 9), anchor="w")
        meta.pack(fill="x")
        bar = ProgressBar(body, CARD)
        bar.pack(fill="x", pady=(6, 2))
        msg = tk.Label(body, text=item.message, bg=CARD, fg=MUTED, font=(FONT, 9), anchor="w")
        msg.pack(fill="x")
        side = tk.Frame(inner, bg=CARD)
        side.pack(side="right", anchor="n")
        cancel = make_button(side, "✕", lambda: self.cancel_item(item), small=True)
        cancel.pack()
        Tooltip(cancel, "Cancelar / tirar da lista")
        resend = make_button(side, "Enviar", lambda: self.resend(item), small=True)
        Tooltip(resend, "Enviar de novo para o editor")
        opener = make_button(side, "Pasta", lambda: self.reveal(item), small=True)
        Tooltip(opener, "Mostrar o arquivo na pasta")
        item.widgets = {"card": card, "thumb": thumb, "title": title, "meta": meta, "bar": bar, "msg": msg,
                        "cancel": cancel, "resend": resend, "open": opener}

    def _update(self, item, **kw):
        """Atualiza o cartão (sempre chamado na thread da interface)."""
        w = item.widgets
        if not w or not w["card"].winfo_exists():
            return
        if "title" in kw:
            w["title"].config(text=kw["title"])
        if "meta" in kw:
            w["meta"].config(text=kw["meta"])
        if "progress" in kw:
            w["bar"].set(kw["progress"], kw.get("color"))
        if "message" in kw:
            w["msg"].config(text=kw["message"], fg=kw.get("msg_color", MUTED))
        if item.state in ("done", "error", "cancelled") and not w.get("finished"):
            w["finished"] = True
            if item.path and os.path.exists(item.path):
                w["open"].pack(pady=(4, 0))
                w["resend"].pack(pady=(4, 0))
        self._update_count()

    def _update_count(self):
        active = sum(1 for i in self.items if i.state not in ("done", "error", "cancelled"))
        done = sum(1 for i in self.items if i.state == "done")
        parts = []
        if active:
            parts.append(f"{active} em andamento")
        if done:
            parts.append(f"{done} concluído(s)")
        self.count_label.config(text=" · ".join(parts))

    def ui(self, item, **kw):
        self.root.after(0, lambda: self._update(item, **kw))

    def _thumb(self, item):
        """Baixa a miniatura e mostra no cartão (precisa do Pillow para JPG/WebP)."""
        try:
            from io import BytesIO
            from PIL import Image, ImageDraw, ImageTk
            data = urllib.request.urlopen(item.thumb_url, timeout=10).read()
            img = Image.open(BytesIO(data)).convert("RGB")
            ratio = max(THUMB_W / img.width, THUMB_H / img.height)
            img = img.resize((int(img.width * ratio) + 1, int(img.height * ratio) + 1))
            left, top = (img.width - THUMB_W) // 2, (img.height - THUMB_H) // 2
            img = img.crop((left, top, left + THUMB_W, top + THUMB_H))
            mask = Image.new("L", img.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, THUMB_W - 1, THUMB_H - 1), radius=8, fill=255)
            bg = Image.new("RGB", img.size, CARD)
            bg.paste(img, (0, 0), mask)

            def show():
                photo = ImageTk.PhotoImage(bg)
                self._thumbs[id(item)] = photo
                c = item.widgets.get("thumb")
                if c and c.winfo_exists():
                    c.delete("ph")
                    c.create_image(0, 0, image=photo, anchor="nw")
            self.root.after(0, show)
        except Exception:  # noqa: BLE001 - miniatura é só enfeite
            pass

    def _worker(self):
        while True:
            item = self.jobs.get()
            if item.cancel:
                continue
            try:
                self._process(item)
            except ytdl.Cancelled:
                item.state = "cancelled"
                self.ui(item, message="Cancelado", progress=0)
            except Exception as e:  # noqa: BLE001 - erro mostrado no cartão
                item.state = "error"
                msg = ytdl.friendly_error(e)
                self.ui(item, message=f"Erro: {msg[:240]}", msg_color=CUT_FG, progress=1, color=CUT_FG)

    def _process(self, item):
        ffmpeg = engine.find_tool("ffmpeg")
        ffprobe = engine.find_tool("ffprobe")
        if not ffmpeg or not ffprobe:
            raise RuntimeError("ffmpeg não encontrado. Reinstale o Jrector (ele traz o ffmpeg).")
        item.state = "info"
        self.ui(item, message="Lendo informações do vídeo…")
        info = ytdl.fetch_info(item.url, playlist=self.playlist.get() and not item.section)
        if info.get("_type") == "playlist" and info.get("entries"):
            # playlist: cada vídeo vira um item próprio na fila
            entries = [e for e in info["entries"] if e]
            urls = [e.get("url") or e.get("webpage_url") for e in entries]
            item.state = "done"
            self.ui(item, title=f"Playlist: {info.get('title', '')}", meta=f"{len(urls)} vídeos adicionados à fila",
                    progress=1, color=MARGIN_FG, message="Vídeos separados na fila abaixo")
            self.root.after(0, lambda: self.add_urls("\n".join(u for u in urls if u)))
            return
        item.title = info.get("title") or item.url
        item.channel = info.get("channel") or info.get("uploader") or ""
        item.duration = info.get("duration") or 0
        item.thumb_url = info.get("thumbnail") or ""
        quality = item.quality or self.quality.get()
        qlabel = dict(ytdl.QUALITIES)[quality]
        parts = (item.channel, fmt_duration(item.duration), qlabel, item.section_text())
        self.ui(item, title=item.title, meta=" · ".join(x for x in parts if x))
        if item.thumb_url:
            threading.Thread(target=self._thumb, args=(item,), daemon=True).start()

        item.state = "download"
        if item.section:
            # só o trecho: o ffmpeg lê do YouTube a partir do início marcado e grava o pedaço já em H.264
            start, end = item.section
            self.ui(item, progress=0.02, message="Baixando o trecho…")
            path, _ = ytdl.download_section(
                item.url, self.target_folder()[0], quality, ffmpeg, start, end,
                progress=lambda f: self.ui(item, progress=0.02 + f * 0.95, message=f"Baixando o trecho… {f * 100:.0f}%"),
                cancelled=lambda: item.cancel)
            item.path = path
            ytdl.wait_file(path)
        else:
            self._download_whole(item, quality, ffmpeg, ffprobe)
        path = item.path

        size = os.path.getsize(path) / 1e6
        if self.auto_send.get() and self.target()[0]:
            item.state = "send"
            self.ui(item, message="Enviando para o editor…", progress=0.99)
            done = threading.Event()
            self.send_to_editor([path], lambda r, name: (self._sent(item, r, name, size), done.set()))
            done.wait(150)
        else:
            item.state = "done"
            self.ui(item, progress=1, color=MARGIN_FG, message=f"Pronto · {size:.0f} MB · salvo na pasta")

    def _download_whole(self, item, quality, ffmpeg, ffprobe):
        def progress(p):
            if p["phase"] == "download":
                eta = f" · faltam {fmt_duration(p['eta'])}" if p.get("eta") else ""
                label = "vídeo" if p.get("part") else "áudio"
                self.ui(item, progress=p["fraction"] * 0.9,
                        message=f"Baixando {label}… {p['fraction'] * 100:.0f}% · {fmt_speed(p['speed'])}{eta}")
            elif p["phase"] == "merge":
                item.state = "merge"
                self.ui(item, progress=0.92, message="Juntando vídeo e áudio…")

        h264 = self.h264.get() if item.h264 is None else item.h264
        path, _ = ytdl.download(item.url, self.target_folder()[0], quality, ffmpeg, prefer_h264=h264,
                                progress=progress, cancelled=lambda: item.cancel)
        item.path = path
        ytdl.wait_file(path)

        if quality != "audio" and h264:
            vcodec, _, _ = ytdl.probe_codecs(path, ffprobe)
            if vcodec and vcodec != "h264":
                item.state = "convert"
                self.ui(item, message=f"Convertendo {vcodec.upper()} → H.264…", progress=0.92)
                ytdl.to_h264(path, ffmpeg, ffprobe,
                             progress=lambda f: self.ui(item, progress=0.92 + f * 0.07,
                                                        message=f"Convertendo para H.264… {f * 100:.0f}%"),
                             cancelled=lambda: item.cancel)

    def _sent(self, item, result, editor, size):
        item.state = "done"
        if result.get("ok"):
            self.ui(item, progress=1, color=MARGIN_FG,
                    message=f"Pronto · {size:.0f} MB · no {editor}, pasta “{result.get('bin', '')}”",
                    msg_color=MARGIN_FG)
            self.root.after(0, lambda: self.status.set(f"“{item.title[:60]}” entrou no {editor}."))
        else:
            self.ui(item, progress=1, color=MAX_LINE, msg_color=MAX_LINE,
                    message=f"Baixado ({size:.0f} MB), mas o {editor} não importou: {result.get('error', '')[:90]}")

    def cancel_item(self, item):
        if item.state in ("done", "error", "cancelled"):
            self.items.remove(item)
            item.widgets["card"].destroy()
            self._update_count()
            self._empty_hint()
            return
        item.cancel = True
        if item.state == "queued":
            item.state = "cancelled"
            self._update(item, message="Cancelado")

    def resend(self, item):
        if not item.path or not os.path.exists(item.path):
            return
        if not self.target()[0]:
            messagebox.showinfo("Jrector", "Abra o Premiere ou o DaVinci para enviar o vídeo.")
            return
        size = os.path.getsize(item.path) / 1e6
        self._update(item, message="Enviando para o editor…")
        self.send_to_editor([item.path], lambda r, name: self._sent(item, r, name, size))

    def reveal(self, item):
        if item.path and os.path.exists(item.path):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(item.path)])

    def clear_done(self):
        for item in [i for i in self.items if i.state in ("done", "error", "cancelled")]:
            self.items.remove(item)
            item.widgets["card"].destroy()
        self._update_count()
        self._empty_hint()

    def premiere_project_path(self):
        """Caminho do .prproj aberto: vem da extensão ou, se ela ainda não mandar, do título da janela."""
        state = self.premiere.snapshot()
        if state and state.get("path"):
            return state["path"]
        if not state:
            return None
        return premiere_title_path()

    def target_folder(self):
        """(pasta onde salvar, explicação)."""
        app_name, _ = self.target()
        bin_name = (self.bin_name.get().strip() or "YouTube")
        if self.sync.get():
            if app_name == "premiere":
                project = self.premiere_project_path()
                if project and os.path.isabs(project):
                    return (os.path.join(os.path.dirname(project), bin_name),
                            f"Salvando ao lado do projeto “{os.path.basename(project)}”, na pasta “{bin_name}”. "
                            "Cada projeto novo ganha a sua pasta automaticamente.")
                return self.folder.get(), ("Salve o projeto do Premiere para sincronizar — por enquanto, usando a "
                                           "pasta escolhida acima.")
            if app_name == "filmcraft":
                project = (self._filmcraft_state or {}).get("path")
                if project and os.path.isabs(project):
                    return (os.path.join(os.path.dirname(project), bin_name),
                            f"Salvando ao lado do projeto “{os.path.basename(project)}”, na pasta “{bin_name}”.")
                return self.folder.get(), ("Salve o projeto do FilmCraft para sincronizar — por enquanto, usando a "
                                           "pasta escolhida acima.")
            if app_name == "resolve":
                return self.folder.get(), ("O DaVinci guarda os projetos num banco de dados (sem pasta), então "
                                           "os vídeos vão para a pasta escolhida.")
            return self.folder.get(), "Abra um projeto no Premiere para salvar ao lado dele."
        return self.folder.get(), "Os vídeos vão sempre para a pasta escolhida."

    def _refresh_dest(self):
        folder, why = self.target_folder()
        self.dest_shown.set(folder)
        self.sync_hint.config(text=why)
        synced = self.sync.get() and folder != self.folder.get()
        self.dest_label.config(fg=MARGIN_FG if synced else TEXT)

    def open_folder(self):
        folder = self.target_folder()[0]
        os.makedirs(folder, exist_ok=True)
        os.startfile(folder)

    def pick_folder(self):
        d = filedialog.askdirectory(title="Pasta onde salvar os vídeos", initialdir=self.folder.get())
        if d:
            self.folder.set(os.path.normpath(d))
            self._refresh_dest()

    # ---------- arrastar e soltar ----------
    def _setup_drop(self):
        if not getattr(self.root, "dnd_ok", False) or DND_TEXT is None:
            return

        def register(widget):
            try:
                widget.drop_target_register(DND_TEXT, DND_FILES)
                widget.dnd_bind("<<Drop>>", self._on_drop)
                widget.dnd_bind("<<DropEnter>>", lambda e: (self.url_box.set_outline(ACCENT), e.action)[1])
                widget.dnd_bind("<<DropLeave>>", lambda e: (self.url_box.set_outline(BORDER), e.action)[1])
            except (tk.TclError, AttributeError):
                pass
            for child in widget.winfo_children():
                register(child)

        register(self.parent)

    def _on_drop(self, event):
        self.url_box.set_outline(BORDER)
        data = event.data or ""
        # atalho .url do navegador arrastado como arquivo
        for path in self.root.tk.splitlist(data) if data.lower().endswith(".url}") or data.lower().endswith(".url") else []:
            try:
                data += "\n" + open(path, encoding="utf-8", errors="ignore").read()
            except OSError:
                pass
        self.add_urls(data)
        return event.action

    def on_close(self):
        self.save_state()
        self.root.destroy()

    def save_state(self):
        self.close_trim()
        for item in self.items:
            item.cancel = True
        self.premiere.stop()
        self.cfg.update({"quality": self.quality.get(), "h264": self.h264.get(), "playlist": self.playlist.get(),
                         "folder": self.folder.get(), "sync": self.sync.get(), "bin": self.bin_name.get(), "auto_send": self.auto_send.get(),
                         "link_pref": self.link_pref, "tab": self.current_tab,
                         "cookies_browser": ytdl.cookies_browser})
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
            pass
    Downloader(root)
    root.mainloop()


if __name__ == "__main__":
    main()
