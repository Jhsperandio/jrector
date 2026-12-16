"""Jrector · Downloader na coluna estreita: cola o link, vê o vídeo, escolhe Vídeo / Só áudio / Trecho e baixa.

Quem baixa é o Downloader completo (host.download), montado escondido: esta tela só lê as informações do link,
põe o item na fila dele e mostra o progresso do download atual.
"""
import math
import os
import threading
import tkinter as tk
import urllib.request
from tkinter import font as tkfont

from . import downloader, ui_min, ytdl
from .app import (BG, BORDER, CUT_FG, EDITOR_NAMES, FIELD, FONT, MARGIN_FG, MAX_LINE, MONO, MUTED, TEXT, G, _mix,
                  round_rect, tr)
from .downloader import Item, fmt_clock
from .ui_min import ACCENT, BLOCK, px

THUMB_W, THUMB_H = 120, 68
PLACEHOLDER = "Cole o link do vídeo"
FINISHED = ("done", "error", "cancelled")


def fmt_time(sec):
    """03:12 (ou 1:02:03)"""
    sec = int(round(sec or 0))
    h, m, s = sec // 3600, sec // 60 % 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def best_height(info, h264):
    """altura do vídeo que vai ser baixado: com H.264 garantido, a maior em H.264 (o YouTube só tem até 1080p)"""
    formats = [f for f in info.get("formats") or [] if f.get("height") and f.get("vcodec") not in (None, "none")]
    if h264:
        avc = [f for f in formats if str(f.get("vcodec", "")).startswith("avc1")]
        formats = avc or formats
    return max((f["height"] for f in formats), default=info.get("height") or 0)


def ellipsize(text, font, width, lines=2):
    """quebra em até 'lines' linhas que cabem em 'width' px; a última termina em … se sobrar texto"""
    words, out = (text or "").split(), []
    while words and len(out) < lines:
        line = words.pop(0)
        while words and font.measure(line + " " + words[0]) <= width:
            line += " " + words.pop(0)
        if font.measure(line) > width or (words and len(out) == lines - 1):
            if words:
                line += " " + " ".join(words)
                words = []
            if font.measure(line) > width:
                while line and font.measure(line + "…") > width:
                    line = line[:-1]
                line = line.rstrip() + "…"
        out.append(line)
    return "\n".join(out)


class PillEntry(tk.Canvas):
    """Campo em pílula (fundo FIELD, contorno BORDER; azul enquanto digita) com texto de exemplo."""

    def __init__(self, parent, variable, placeholder, height=34, width=60, size=10, justify="left", radius=None):
        u = ui_min.unit(parent)
        super().__init__(parent, width=int(width * u), height=int(height * u), bg=parent.cget("bg"),
                         highlightthickness=0, cursor="xterm")
        self.u, self.var, self.placeholder, self.radius = u, variable, tr(placeholder), radius
        self.focused = False
        self.entry = tk.Entry(self, textvariable=variable, bg=FIELD, fg=TEXT, insertbackground=TEXT, relief="flat",
                              font=(FONT, size), highlightthickness=0, bd=0, justify=justify)
        self._win = self.create_window(0, 0, window=self.entry, anchor="w")
        self.hint = tk.Label(self, text=self.placeholder, bg=FIELD, fg=MUTED, font=(FONT, size), cursor="xterm")
        self.hint.bind("<Button-1>", lambda e: self.entry.focus_set())
        self.bind("<Button-1>", lambda e: self.entry.focus_set())
        self.entry.bind("<FocusIn>", lambda e: self._focus(True), add="+")
        self.entry.bind("<FocusOut>", lambda e: self._focus(False), add="+")
        variable.trace_add("write", lambda *a: self._hint())
        self.bind("<Configure>", lambda e: self.draw())

    def _focus(self, on):
        self.focused = on
        self.draw()

    def _hint(self):
        w, h = self.winfo_width(), self.winfo_height()
        if self.var.get() or self.focused or w < 4:
            self.hint.place_forget()
        else:
            pad = (h / 2 if self.radius is None else 8 * self.u)
            self.hint.place(x=pad, y=h / 2, anchor="w")

    def draw(self):
        self.delete("bg")
        w, h = self.winfo_width(), self.winfo_height()
        r = (h - 2) / 2 if self.radius is None else self.radius * self.u
        round_rect(self, 1, 1, w - 1, h - 1, r, fill=FIELD, outline=ACCENT if self.focused else BORDER, tags="bg")
        self.tag_lower("bg")
        pad = h / 2 if self.radius is None else 8 * self.u
        self.coords(self._win, pad, h / 2)
        self.itemconfigure(self._win, width=max(10, int(w - 2 * pad)))
        self._hint()


class RoundView(tk.Canvas):
    """Tela da prévia com cantos de 12 px. O player do Downloader apaga e redesenha o quadro a cada frame, então os
    cantos (da cor do fundo) voltam por cima a cada imagem ou texto novo."""

    def __init__(self, parent, radius=12, **kw):
        super().__init__(parent, bg=G("#0b0b0b"), highlightthickness=0, **kw)
        self.r, self.outer = radius * ui_min.unit(parent), parent.cget("bg")
        self.bind("<Configure>", lambda e: self.corners(), add="+")

    def create_image(self, *a, **kw):
        item = super().create_image(*a, **kw)
        self.corners()
        return item

    def create_text(self, *a, **kw):
        item = super().create_text(*a, **kw)
        self.corners()
        return item

    def corners(self):
        self.delete("corner")
        w, h, r = self.winfo_width(), self.winfo_height(), self.r
        if w < 4:
            return
        for cx, cy, x0, y0 in ((r, r, 0, 0), (w - r, r, w, 0), (w - r, h - r, w, h), (r, h - r, 0, h)):
            a0 = math.atan2(y0 - cy, x0 - cx)
            pts = [x0, y0]
            for i in range(9):   # o quarto de círculo virado para o canto
                ang = a0 - math.pi / 4 + math.pi / 2 * i / 8
                pts += [cx + r * math.cos(ang), cy + r * math.sin(ang)]
            self.create_polygon(pts, fill=self.outer, outline=self.outer, tags="corner")
        self.tag_raise("corner")


class _Quiet:
    """No lugar dos widgets do painel antigo que a tela mínima não mostra (título, Baixar trecho, a caixa)."""

    def __getattr__(self, name):
        return lambda *a, **k: None


class _PlayButton:
    """O Downloader troca o texto do botão (▶ Tocar / ■ Parar); aqui vira o ícone de tocar/pausar."""

    def __init__(self, icon):
        self.icon = icon

    def set_text(self, text):
        playing = text.startswith("■")
        self.icon.set_glyph("pause" if playing else "play", "Parar" if playing else "Tocar o trecho")


class MinDownload:
    def __init__(self, parent, host):
        self.host, self.page = host, parent
        self.root = parent.winfo_toplevel()
        self.url = tk.StringVar()
        self.audio, self.trim_on = False, False
        self.info = None              # {url, title, duration, height, thumbnail} do link carregado
        self._token = 0               # muda a cada link lido: respostas atrasadas são ignoradas
        self._fetch_job = self._poll_job = None
        self._loading_url = None
        self._last = None             # último item que esta tela pôs na fila (mostra o final dele)
        self._photo = None
        self._note = None             # aviso (trecho inválido) mostrado na linha do progresso
        self._saved = None            # widgets do painel de trecho antigo enquanto o Downloader usa os desta tela
        self._view_h = 0
        self._view_msg = ""
        u = ui_min.unit(parent)

        pad = px(parent, 16)
        outer = tk.Frame(parent, bg=BG)
        outer.pack(fill="both", expand=True, padx=pad, pady=(0, pad))
        # embaixo, fixo: o progresso do download atual (quando há) e o botão principal azul
        self.btn = ui_min.PillButton(outer, "Baixar", self.download, glyph="download", primary=True)
        self.btn.pack(side="bottom", fill="x")
        self.prog = tk.Frame(outer, bg=BG)
        self.bar = ui_min.Progress(self.prog, height=4)
        self.bar.pack(fill="x")
        self.prog_text = tk.Label(self.prog, text="", bg=BG, fg=MUTED, font=(FONT, 9), anchor="w", justify="left")
        self.prog_text.pack(fill="x", pady=(px(parent, 4), 0))
        self._prog_shown = False
        self.scroll = ui_min.ScrollArea(outer)
        self.scroll.pack(fill="both", expand=True)
        f = self.body = self.scroll.inner

        # 1. link + colar
        row = tk.Frame(f, bg=BG)
        row.pack(fill="x", pady=(0, pad))
        self.paste_btn = ui_min.RoundIcon(row, "paste", "Colar", self.paste, size=36)
        self.paste_btn.pack(side="right", padx=(px(parent, 8), 0))
        self.field = PillEntry(row, self.url, PLACEHOLDER, height=36, radius=10)
        self.field.pack(side="left", fill="x", expand=True)
        self.field.entry.bind("<Return>", lambda e: self._fetch_now())
        self.url.trace_add("write", lambda *a: self._url_changed())

        # 2. o vídeo (miniatura, título e duração · resolução)
        g = ui_min.Group(f, "Vídeo").place()
        v = g.row(pady=10)
        self.thumb = tk.Canvas(v, width=int(THUMB_W * u), height=int(THUMB_H * u), bg=BLOCK, highlightthickness=0)
        self.thumb.pack(side="left", anchor="n")
        self.text = tk.Frame(v, bg=BLOCK)
        self.text.pack(side="left", fill="both", expand=True, padx=(px(parent, 10), 0))
        self.title = tk.Label(self.text, text="", bg=BLOCK, fg=TEXT, font=(FONT, 10, "bold"), anchor="nw",
                              justify="left")
        self.title.pack(fill="x", anchor="n")
        self.meta = tk.Label(self.text, text="", bg=BLOCK, fg=MUTED, font=(FONT, 9), anchor="w")
        self.meta.pack(fill="x", anchor="n", pady=(px(parent, 2), 0))
        self.fonts = {True: tkfont.Font(root=parent, font=(FONT, 10, "bold")),
                      False: tkfont.Font(root=parent, font=(FONT, 10)),
                      "small": tkfont.Font(root=parent, font=(FONT, 9))}
        self._bold = False
        self.text.bind("<Configure>", lambda e: self._fit_title())
        self._title_full = ""

        # 3. DOWNLOAD: formato (Vídeo / Só áudio) e o interruptor do Trecho, que abre a escolha do trecho embaixo
        g = self.opts = ui_min.Group(f, "Download").place()
        r = g.row(pady=6)
        tk.Label(r, text=tr("Formato"), bg=BLOCK, fg=TEXT, font=(FONT, 10)).pack(side="left")
        self.fmt = ui_min.Segmented(r, (("video", "Vídeo"), ("audio", "Só áudio")),
                                    lambda k: self._mode(k == "audio"), value="video")
        self.fmt.pack(side="right")
        # pasta: onde o arquivo é salvo (a escolhida, ou a do projeto quando "sincronizar" está ligado),
        # com os botões de escolher outra e de abrir no Explorer
        r = g.row(pady=6)
        ui_min.SettingIcon(r, "folder", ui_min.TEAL).pack(side="left", padx=(0, px(parent, 10)))
        tk.Label(r, text=tr("Pasta"), bg=BLOCK, fg=TEXT, font=(FONT, 10), anchor="w").pack(side="left")
        ui_min.RoundIcon(r, "open", "Abrir pasta", self._open_folder, size=28, glyph_size=10).pack(
            side="right")
        ui_min.RoundIcon(r, "folder", "Escolher pasta", self._pick_folder, size=28, glyph_size=10).pack(
            side="right", padx=(0, px(parent, 6)))
        self.folder_lbl = tk.Label(r, text="", bg=BLOCK, fg=MUTED, font=(FONT, 9), anchor="e", width=1,
                                   cursor="hand2")
        self.folder_lbl.pack(side="left", fill="x", expand=True, padx=(px(parent, 10), px(parent, 8)))
        self.folder_lbl.bind("<ButtonRelease-1>", lambda e: self._pick_folder())
        self.folder_lbl.bind("<Configure>", lambda e: self._paint_folder())
        self._folder_tip = ui_min.Tooltip(self.folder_lbl, "")
        # login do YouTube: de qual navegador o yt-dlp lê o login (quando o YouTube pede "não é um robô")
        r = g.row(pady=6)
        ui_min.SettingIcon(r, "person", ui_min.RED).pack(side="left", padx=(0, px(parent, 10)))
        tk.Label(r, text=tr("Login do YouTube"), bg=BLOCK, fg=TEXT, font=(FONT, 10), anchor="w").pack(side="left")
        self.login_lbl = tk.Label(r, text="", bg=BLOCK, fg=MUTED, font=(FONT, 10), anchor="e", cursor="hand2")
        self.login_lbl.pack(side="right")
        self.login_lbl.bind("<ButtonRelease-1>", lambda e: self._pick_login())
        r.bind("<ButtonRelease-1>", lambda e: self._pick_login())
        ui_min.Tooltip(self.login_lbl, tr("Quando o YouTube pede para confirmar que não é um robô, o Jrector usa o "
                                          "login do navegador escolhido. Só lê o login desse navegador, no seu PC."))
        self._paint_login()
        self.trim_var = tk.BooleanVar(value=False)
        self.trim_row = g.switch_row("Trecho", self.trim_var, command=self._trim_switched, icon="cut",
                                     icon_bg=ui_min.ORANGE)

        # trecho: prévia do vídeo, barra de tempo (alças azuis + linha branca) e os botões do trecho
        i12 = px(parent, 12)
        self.trim_box = tk.Frame(g.body, bg=BLOCK)
        tk.Frame(self.trim_box, bg=ui_min.SEP, height=1).pack(fill="x", padx=(i12, 0))
        tb = tk.Frame(self.trim_box, bg=BLOCK)
        tb.pack(fill="x", padx=i12, pady=(i12, i12))
        self.view = RoundView(tb, radius=8, height=px(parent, 160))
        self.view.pack(fill="x")
        self.view.bind("<Configure>", lambda e: self._view_resized(), add="+")
        self.tbar = tk.Canvas(tb, height=px(parent, 40), bg=BLOCK, highlightthickness=0,
                              cursor="sb_h_double_arrow")
        self.tbar.pack(fill="x", pady=(px(parent, 8), 0))
        self.tbar.bind("<Configure>", lambda e: self._draw_bar())
        d = host.download
        self.tbar.bind("<Button-1>", lambda e: self._bridged() and d._trim_press(e))
        self.tbar.bind("<B1-Motion>", lambda e: self._bridged() and d._trim_drag(e))
        self.tbar.bind("<ButtonRelease-1>", lambda e: self._bridged() and d._trim_release(e))
        icons = tk.Frame(tb, bg=BLOCK)
        icons.pack(fill="x", pady=(px(parent, 10), 0))
        self.i_play = ui_min.RoundIcon(icons, "play", "Tocar o trecho", self._play)
        self.i_start = ui_min.RoundIcon(icons, "\ue892", "Início aqui", lambda: self._set_here("start"))
        self.i_end = ui_min.RoundIcon(icons, "\ue893", "Fim aqui", lambda: self._set_here("end"))
        self.i_reset = ui_min.RoundIcon(icons, "\ue7a7", "Vídeo inteiro", self._reset)
        for i, btn in enumerate((self.i_play, self.i_start, self.i_end, self.i_reset)):
            btn.pack(side="left", padx=(0 if i == 0 else px(parent, 6), 0))
        self.times = tk.Label(icons, text="", bg=BLOCK, fg=MUTED, font=(MONO, 9), anchor="e")
        self.times.pack(side="right")
        self.page.bind("<Unmap>", lambda e: e.widget is self.page and self._close_trim(), add="+")
        self.page.bind("<Map>", lambda e: e.widget is self.page and self.trim_on and self._open_trim(), add="+")

        self._show_empty()
        self._refresh_button()

    # ---------- login do YouTube ----------
    def _paint_login(self):
        name = dict(ytdl.BROWSERS).get(ytdl.cookies_browser, ytdl.cookies_browser)
        self.login_lbl.config(text=tr(name) + "  ›", fg=TEXT if ytdl.cookies_browser else MUTED)

    def _pick_login(self):
        menu = tk.Menu(self.root, tearoff=0, bg=BLOCK, fg=TEXT, activebackground=ui_min.ACCENT,
                       activeforeground="#ffffff", bd=0, font=(FONT, 10))
        for key, name in ytdl.BROWSERS:
            menu.add_radiobutton(label=tr(name), value=key, variable=tk.StringVar(value=ytdl.cookies_browser),
                                 command=lambda k=key: self._set_login(k))
        x, y = self.login_lbl.winfo_rootx(), self.login_lbl.winfo_rooty() + self.login_lbl.winfo_height()
        try:
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()

    def _set_login(self, key):
        ytdl.cookies_browser = key
        self.host.download.cfg["cookies_browser"] = key
        downloader.save_config(self.host.download.cfg)
        self._paint_login()
        self.info = self._loading_url = None   # lê o vídeo de novo, agora com o login
        if self.url.get().strip():
            self._fetch_now()

    # ---------- link ----------
    def paste(self):
        try:
            text = self.root.clipboard_get()
        except tk.TclError:
            text = ""
        urls = ytdl.find_urls(text)
        self.url.set(urls[0] if urls else text.strip())
        self._fetch_now()

    def _url_changed(self):
        if self._fetch_job:
            self.root.after_cancel(self._fetch_job)
        self._fetch_job = self.root.after(500, self._fetch_now)

    def _link(self):
        urls = ytdl.find_urls(self.url.get())
        return urls[0] if urls else None

    def _fetch_now(self):
        self._fetch_job = None
        url = self._link()
        if not url:
            if not self.url.get().strip():
                self._token += 1
                self.info, self._loading_url = None, None
                self._show_empty()
                self._open_trim()
            return
        if url == self._loading_url or (self.info and self.info["url"] == url):
            return
        self._token += 1
        token, self._loading_url, self.info = self._token, url, None
        self._last = self._note = None
        self._show_message("Lendo o vídeo…")
        h264 = self.host.download.h264.get()

        def work():
            try:
                info = ytdl.fetch_info(url, playlist=False)
                data = {"url": url, "title": info.get("title") or url, "duration": float(info.get("duration") or 0),
                        "height": best_height(info, h264), "thumbnail": info.get("thumbnail") or ""}
            except Exception as e:  # noqa: BLE001 - erro mostrado no cartão
                msg = ytdl.friendly_error(e)
                self.root.after(0, lambda: self._failed(token, msg))
                return
            self.root.after(0, lambda: self._loaded(token, data))

        threading.Thread(target=work, daemon=True).start()

    def _failed(self, token, msg):
        if token != self._token:
            return
        self._loading_url = None
        self._show_message("Não deu para ler esse link", msg[:120], CUT_FG)

    def _loaded(self, token, data):
        if token != self._token:
            return
        self.set_info(data)
        self._open_trim()
        if data["thumbnail"]:
            threading.Thread(target=self._load_thumb, args=(token, data["thumbnail"]), daemon=True).start()

    def set_info(self, data, image=None):
        """mostra o vídeo no cartão (image: PIL.Image opcional para a miniatura)"""
        self.info, self._loading_url = data, None
        self._title_full = data["title"]
        self.title.config(fg=TEXT)
        self._bold = True
        self._fit_title()
        parts = [fmt_time(data["duration"]) if data["duration"] else "", f"{data['height']}p" if data["height"] else ""]
        self.meta.config(text=" · ".join(p for p in parts if p), fg=MUTED)
        self._draw_thumb_placeholder()
        if image is not None:
            self._show_thumb(self._token, image)

    def _load_thumb(self, token, url):
        try:
            from io import BytesIO
            from PIL import Image
            img = Image.open(BytesIO(urllib.request.urlopen(url, timeout=10).read())).convert("RGB")
        except Exception:  # noqa: BLE001 - miniatura é só enfeite
            return
        self.root.after(0, lambda: self._show_thumb(token, img))

    def _show_thumb(self, token, img):
        if token != self._token:
            return
        from PIL import Image, ImageDraw, ImageTk
        w, h = int(self.thumb.cget("width")), int(self.thumb.cget("height"))
        ratio = max(w / img.width, h / img.height)
        img = img.resize((int(img.width * ratio) + 1, int(img.height * ratio) + 1), Image.LANCZOS)
        left, top = (img.width - w) // 2, (img.height - h) // 2
        img = img.crop((left, top, left + w, top + h))
        # cantos arredondados desenhados em 4x e reduzidos (borda lisa)
        mask = Image.new("L", (w * 4, h * 4), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, w * 4 - 1, h * 4 - 1), radius=px(self.thumb, 8) * 4, fill=255)
        back = Image.new("RGB", (w, h), BLOCK)
        back.paste(img, (0, 0), mask.resize((w, h), Image.LANCZOS))
        self._photo = ImageTk.PhotoImage(back)
        self.thumb.delete("all")
        self.thumb.create_image(0, 0, image=self._photo, anchor="nw")

    def _draw_thumb_placeholder(self, glyph="movie"):
        c = self.thumb
        c.delete("all")
        w, h = int(c.cget("width")), int(c.cget("height"))
        fill = G("#141414")
        round_rect(c, 0, 0, w - 1, h - 1, px(c, 8), fill=fill, outline=fill)
        c.create_text(w / 2, h / 2, text=ui_min.GLYPH.get(glyph, glyph), fill=G("#444444"),
                      font=(ui_min.icon_font(c), 16))

    def _fit_title(self):
        width = self.text.winfo_width()
        if width < 20:
            width = px(self.page, 170)
        self.title.config(text=ellipsize(self._title_full, self.fonts[self._bold], width - 6),
                          font=(FONT, 10, "bold" if self._bold else "normal"))

    def _show_empty(self):
        self._title_full = ""
        self.title.config(text="")
        self._show_message("O vídeo aparece aqui", "Cole um link acima")

    def _show_message(self, title, sub="", color=MUTED):
        """cartão sem vídeo: aviso no lugar do título; texto comprido (erro) continua no título, em 2 linhas"""
        self._draw_thumb_placeholder()
        short = len(sub) < 40
        self._title_full = tr(title) + ("" if short or not sub else " — " + sub)
        self.title.config(fg=color)
        self._bold = False
        self._fit_title()
        self.meta.config(text=tr(sub) if short else "", fg=MUTED)

    # ---------- opções ----------
    def _mode(self, audio):
        self.audio = audio
        self.fmt.set("audio" if audio else "video")

    def _trim_switched(self):
        if self.trim_var.get() != self.trim_on:
            self._toggle_trim()

    def _toggle_trim(self):
        self.trim_on, self._note = not self.trim_on, None
        if self.trim_var.get() != self.trim_on:
            self.trim_var.set(self.trim_on)
        if self.trim_on:
            self.thumb.pack_forget()   # a prévia grande já mostra o vídeo: o cartão fica só com o título
            self.text.pack_configure(padx=0)
            self.trim_box.pack(fill="x", after=self.trim_row)
            self._open_trim()
        else:
            self._close_trim()
            self.trim_box.pack_forget()
            self.thumb.pack(side="left", anchor="n", before=self.text)
            self.text.pack_configure(padx=(px(self.page, 10), 0))
        self._refresh_button()

    # ---------- trecho: quem toca, lê quadros e guarda início/fim é o Downloader (d.trim, d.tplayer) ----------
    def _bridged(self):
        return self._saved is not None

    def _bridge(self):
        """o painel de trecho do Downloader passa a desenhar nesta tela (até _unbridge)"""
        d = self.host.download
        if self._saved is None:
            d.close_trim()   # fecha o painel antigo, se estava aberto
            names = ("t_view", "t_bar", "t_times", "t_play", "t_title", "t_go", "trim_box")
            self._saved = ({n: getattr(d, n) for n in names}, downloader.TRIM_H)
            d.t_view, d.t_bar, d.t_times = self.view, self.tbar, self.times
            d.t_play, d.t_title, d.t_go, d.trim_box = _PlayButton(self.i_play), _Quiet(), _Quiet(), _Quiet()
            d._trim_draw = self._draw_bar          # a barra no visual novo; arrastar continua sendo dele
        if self._view_h:
            d._trim_size(self._view_h)

    def _unbridge(self):
        """devolve ao painel antigo os widgets dele (e para a prévia)"""
        d = self.host.download
        if self._saved is None:
            return
        d.close_trim()
        widgets, trim_h = self._saved
        for n, w in widgets.items():
            setattr(d, n, w)
        d.__dict__.pop("_trim_draw", None)
        d._trim_size(trim_h)
        self._saved = None

    def _open_trim(self):
        """abre a prévia do link atual (o Downloader lê o vídeo direto do YouTube)"""
        if not self.trim_on or not self.page.winfo_ismapped():
            return
        url, d = self._link(), self.host.download
        if not url:
            self._unbridge()
            self._view_message("Cole o link para escolher o trecho")
            self._draw_bar()
            return
        if self._saved is not None and d.trim and d.trim["url"] == url:
            return
        self._bridge()
        self._view_msg = ""
        d.url_var.set(url)
        d.open_trim()
        self.i_play.set_glyph("play", "Tocar o trecho")

    def _close_trim(self):
        self._unbridge()

    def _view_message(self, text=None):
        """aviso no meio da prévia enquanto não há vídeo (redesenhado quando a prévia muda de tamanho)"""
        if text is not None:
            self._view_msg = tr(text)
        v = self.view
        v.delete("all")
        w, h = v.winfo_width(), v.winfo_height()
        if w < 20:
            w, h = px(self.page, 320), self._view_h or px(self.page, 160)
        v.create_text(w / 2, h / 2, text=self._view_msg, fill=MUTED, font=(FONT, 9))

    def _view_resized(self):
        h = round(self.view.winfo_width() * 9 / 16)
        if h > 20 and abs(h - self._view_h) > 1:
            self._view_h = h
            self.view.config(height=h)
            if self._saved is None and self._view_msg:
                self.root.after_idle(self._view_message)
            if self._saved is not None:
                d = self.host.download
                d._trim_size(h)
                if d.trim and d.trim["meta"]:
                    d._trim_frame(d.trim["pos"])

    def _trim(self):
        d = self.host.download
        return d.trim if self._saved is not None and d.trim else None

    def _play(self):
        d = self.host.download
        if not self._trim():
            return
        if d._t_active:
            d._trim_toggle()
        else:
            d._trim_play_section()

    def _set_here(self, which):
        if self._trim():
            self.host.download._trim_set_here(which)

    def _reset(self):
        if self._trim():
            self.host.download._trim_reset()

    def _draw_bar(self):
        """barra do trecho: fundo BLOCK com a onda do áudio, alças azuis no início/fim e a linha branca"""
        c, t = self.tbar, self._trim()
        c.delete("all")
        w, h = c.winfo_width(), c.winfo_height()
        if w < 10:
            return
        u = ui_min.unit(c)
        round_rect(c, 0, 0, w, h, 12 * u, fill=BLOCK, outline=BLOCK)
        dim, lit = _mix(BLOCK, MUTED, 0.45), _mix(BLOCK, TEXT, 0.75)
        dur = t["dur"] if t else 0
        xs, xe = (t["start"] / dur * w, t["end"] / dur * w) if dur > 0 else (0, w)
        peaks, mid, amp = (t or {}).get("peaks") or [], h / 2, h / 2 - 7 * u
        if len(peaks) > 1:
            n = len(peaks)
            step = max(1, int(n / max(1, w / (3 * u))))   # uma barrinha a cada ~3 px
            for i in range(0, n, step):
                x = i / (n - 1) * w
                if x < 4 * u or x > w - 4 * u:
                    continue
                y = max(max(peaks[i:i + step]) * amp, 0.75 * u)
                c.create_line(x, mid - y, x, mid + y, fill=lit if xs <= x <= xe else dim, width=max(1, int(u)))
        else:
            c.create_line(8 * u, mid, w - 8 * u, mid, fill=dim, width=max(1, int(u)))
        if dur <= 0:
            self.times.config(text="")
            return
        hw, line = 6 * u, max(2, round(2 * u))
        a = min(max(0, xs - hw / 2), w - 2 * hw)
        b = max(min(w, xe + hw / 2), a + 2 * hw)
        c.create_line(a + hw / 2, line / 2, b - hw / 2, line / 2, fill=ACCENT, width=line)   # bordas do trecho
        c.create_line(a + hw / 2, h - line / 2, b - hw / 2, h - line / 2, fill=ACCENT, width=line)
        for x0 in (a, b - hw):   # alças de início e fim
            round_rect(c, x0, 0, x0 + hw, h, hw / 2, fill=ACCENT, outline=ACCENT)
            c.create_line(x0 + hw / 2, h / 2 - 5 * u, x0 + hw / 2, h / 2 + 5 * u, fill="#ffffff", width=1)
        p = t["pos"] / dur * w
        c.create_line(p, 3 * u, p, h - 3 * u, fill="#ffffff", width=max(1, round(1.5 * u)), tags="pos")
        self.times.config(text=f"{fmt_clock(t['start'])} – {fmt_clock(t['end'])}")

    def _section(self):
        """(início, fim) em segundos, None = vídeo inteiro; levanta ValueError com a explicação"""
        if not self.trim_on:
            return None
        t = self._trim()
        if not t or not t["meta"]:
            raise ValueError("Espere a prévia do vídeo abrir para marcar o trecho.")
        if t["dur"] <= 0:
            raise ValueError("Esse vídeo não informa a duração: desligue o Trecho para baixar.")
        if t["start"] > 0.05 or t["end"] < t["dur"] - 0.05:   # o vídeo inteiro marcado = download normal
            return round(t["start"], 3), round(t["end"], 3)
        return None

    # ---------- baixar ----------
    def download(self):
        url = self._link()
        if not url:
            self.field.entry.focus_set()
            self._show_message("Cole o link do vídeo primeiro", "", MAX_LINE)
            return
        try:
            section = self._section()
        except ValueError as e:
            self._note = tr(str(e))
            self._poll()
            return
        self._note = None
        d = self.host.download
        item = Item(url)
        item.quality = "audio" if self.audio else "best"
        item.h264 = True
        if self.info and self.info["url"] == url:
            item.title = self.info["title"]
        item.section = section
        d._enqueue([item])
        self._last = item
        self._poll()

    # ---------- progresso ----------
    def _current(self):
        items = self.host.download.items
        active = next((i for i in items if i.state not in FINISHED), None)
        if active:
            return active
        return self._last if self._last in items else None

    def _dest_text(self):
        d = self.host.download
        app_name, _ = d.target()
        bin_name = d.bin_name.get().strip() or "YouTube"
        if app_name:
            return tr("vai para a pasta %s do %s") % (bin_name, EDITOR_NAMES[app_name])
        return tr("vai para a pasta %s do computador") % os.path.basename(os.path.normpath(d.folder.get()))

    def _show_progress(self, frac, text, color=MUTED):
        self.bar.set(frac)
        self._prog_full = text
        self.prog_text.config(text=self._fit_line(text), fg=color)
        if not self._prog_shown:
            self.prog.pack(side="bottom", fill="x", pady=(px(self.page, 8), px(self.page, 10)), before=self.scroll)
            self._prog_shown = True
            self.root.after_idle(lambda: self.prog_text.config(text=self._fit_line(self._prog_full)))

    def _fit_line(self, text):
        """até 3 linhas (um erro com o que fazer não cabe numa só); corta com … se ainda sobrar texto"""
        w = self.prog.winfo_width() if self._prog_shown else 0
        if w < 20:
            w = px(self.page, 300)
        f = self.fonts["small"]
        return text if f.measure(text) <= w - 6 else ellipsize(text, f, w - 6, lines=3)

    def _hide_progress(self):
        if self._prog_shown:
            self.prog.pack_forget()
            self._prog_shown = False

    # ---------- pasta ----------
    def _paint_folder(self):
        folder = os.path.normpath(self.host.download.target_folder()[0])
        w = self.folder_lbl.winfo_width()
        text = folder if w < 20 or self.fonts["small"].measure(folder) <= w - 4 else "…" + folder[-200:]
        if text != folder:   # corta pelo começo: o fim do caminho é o que importa
            f = self.fonts["small"]
            while len(text) > 2 and f.measure(text) > w - 4:
                text = "…" + text[2:]
        if self.folder_lbl.cget("text") != text:
            self.folder_lbl.config(text=text)
        self._folder_tip.text = folder

    def _pick_folder(self):
        d = self.host.download
        d.pick_folder()
        d.cfg["folder"] = d.folder.get()   # guarda já (o Downloader só salvava ao fechar o Jrector)
        downloader.save_config(d.cfg)
        self._paint_folder()

    def _open_folder(self):
        try:
            self.host.download.open_folder()
        except OSError as e:
            self._show_progress(0, tr("Não deu para abrir a pasta: ") + str(e), CUT_FG)

    def _refresh_button(self):
        app_name, _ = self.host.download.target()
        verb = tr("Baixar trecho") if self.trim_on else tr("Baixar")
        self.btn.set_text(verb + tr(" para o ") + EDITOR_NAMES[app_name] if app_name else verb)

    def _poll(self):
        if self._poll_job:
            self.root.after_cancel(self._poll_job)
            self._poll_job = None
        if not self.page.winfo_ismapped():
            return   # só acompanha com a tela aberta; on_show retoma
        self._poll_job = self.root.after(250, self._poll)
        self._refresh_button()
        self._paint_folder()   # a pasta muda com o projeto aberto quando "sincronizar" está ligado
        if self._note:
            self._show_progress(0, self._note, CUT_FG)
            return
        item = self._current()
        if not item:
            self._hide_progress()
            return
        w = item.widgets or {}
        frac = w["bar"].target if w.get("bar") else 0.0
        msg = w["msg"].cget("text") if w.get("msg") and w["msg"].winfo_exists() else item.message
        if item.state == "queued":
            self._show_progress(0, tr("Na fila") + " · " + self._dest_text())
        elif item.state in ("info", "download", "merge", "convert"):
            self._show_progress(frac, f"{frac * 100:.0f}% · " + self._dest_text())
        elif item.state == "send":
            self._show_progress(frac, tr("Enviando para o editor…"))
        elif item.state == "done":
            fg = w["msg"].cget("fg") if w.get("msg") and w["msg"].winfo_exists() else MUTED
            self._show_progress(1, msg, MARGIN_FG if fg == MUTED else fg)
        else:   # erro / cancelado
            self._show_progress(frac if item.state == "error" else 0, msg, CUT_FG)

    def on_show(self):
        self._poll()
        if self.trim_on:
            self._open_trim()

