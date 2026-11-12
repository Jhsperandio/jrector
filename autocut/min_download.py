"""Jrector · Downloader na coluna estreita: cola o link, vê o vídeo, escolhe Vídeo / Só áudio / Trecho e baixa.

Quem baixa é o Downloader completo (host.download), montado escondido: esta tela só lê as informações do link,
põe o item na fila dele e mostra o progresso do download atual.
"""
import os
import re
import threading
import tkinter as tk
import urllib.request
from tkinter import font as tkfont

from . import ui_min, ytdl
from .app import BG, BORDER, CUT_FG, EDITOR_NAMES, FIELD, FONT, MARGIN_FG, MAX_LINE, MUTED, TEXT, G, round_rect, tr
from .downloader import Item
from .ui_min import ACCENT, BLOCK, SURFACE, px

THUMB_W, THUMB_H = 120, 68
PLACEHOLDER = "Cole o link do vídeo"
FINISHED = ("done", "error", "cancelled")


def fmt_time(sec):
    """03:12 (ou 1:02:03)"""
    sec = int(round(sec or 0))
    h, m, s = sec // 3600, sec // 60 % 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def parse_time(text):
    """'1:02:03.5', '03:12', '75' -> segundos (None se não der para ler)"""
    text = (text or "").strip().replace(",", ".")
    if not re.fullmatch(r"\d+(\.\d+)?(:\d+(\.\d+)?){0,2}", text):
        return None
    total = 0.0
    for part in text.split(":"):
        total = total * 60 + float(part)
    return total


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


class MinDownload:
    def __init__(self, parent, host):
        self.host, self.page = host, parent
        self.root = parent.winfo_toplevel()
        self.url = tk.StringVar()
        self.start, self.end = tk.StringVar(value="00:00"), tk.StringVar(value="00:00")
        self.audio, self.trim_on = False, False
        self.info = None              # {url, title, duration, height, thumbnail} do link carregado
        self._token = 0               # muda a cada link lido: respostas atrasadas são ignoradas
        self._fetch_job = self._poll_job = None
        self._loading_url = None
        self._last = None             # último item que esta tela pôs na fila (mostra o final dele)
        self._photo = None
        self._note = None             # aviso (trecho inválido) mostrado na linha do progresso
        u = ui_min.unit(parent)

        wrap = tk.Frame(parent, bg=BG)
        wrap.pack(fill="both", expand=True, padx=px(parent, 16), pady=(px(parent, 2), px(parent, 16)))
        self.btn = ui_min.PillButton(wrap, "Baixar", self.download, glyph="download", primary=True, height=44)
        self.btn.pack(side="bottom", fill="x")

        card = ui_min.Card(wrap, fill=SURFACE, radius=16, padx=0, pady=0)
        card.pack(side="top", fill="x")
        f = self.body = card.inner

        # 1. link + colar
        row = tk.Frame(f, bg=SURFACE)
        row.pack(fill="x")
        self.paste_btn = ui_min.RoundIcon(row, "paste", "Colar", self.paste, size=34)
        self.paste_btn.pack(side="right", padx=(px(parent, 8), 0))
        self.field = PillEntry(row, self.url, PLACEHOLDER)
        self.field.pack(side="left", fill="x", expand=True)
        self.field.entry.bind("<Return>", lambda e: self._fetch_now())
        self.url.trace_add("write", lambda *a: self._url_changed())

        # 2. o vídeo
        self.vcard = ui_min.Card(f, fill=BLOCK, radius=12, padx=10, pady=10)
        self.vcard.pack(fill="x", pady=(px(parent, 12), 0))
        v = self.vcard.inner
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

        # 3. Vídeo / Só áudio / Trecho
        tags = tk.Frame(f, bg=SURFACE)
        tags.pack(fill="x", pady=(px(parent, 12), 0))
        self.t_video = ui_min.PillTag(tags, "Vídeo", "movie", lambda: self._mode(False), on=True)
        self.t_audio = ui_min.PillTag(tags, "Só áudio", "music", lambda: self._mode(True))
        self.t_trim = ui_min.PillTag(tags, "Trecho", "cut", self._toggle_trim)
        for i, t in enumerate((self.t_video, self.t_audio, self.t_trim)):
            t.pack(side="left", padx=(0 if i == 0 else px(parent, 6), 0))

        # trecho: de 00:00 até 03:12
        self.trim_row = tk.Frame(f, bg=SURFACE)
        tk.Label(self.trim_row, text=tr("de"), bg=SURFACE, fg=MUTED, font=(FONT, 9)).pack(side="left")
        self.f_start = PillEntry(self.trim_row, self.start, "", height=28, width=78, size=9, justify="center")
        self.f_start.pack(side="left", padx=px(parent, 6))
        tk.Label(self.trim_row, text=tr("até"), bg=SURFACE, fg=MUTED, font=(FONT, 9)).pack(side="left")
        self.f_end = PillEntry(self.trim_row, self.end, "", height=28, width=78, size=9, justify="center")
        self.f_end.pack(side="left", padx=(px(parent, 6), 0))
        for fe in (self.f_start, self.f_end):
            fe.entry.bind("<FocusOut>", lambda e: self._tidy_times(), add="+")
            fe.entry.bind("<Return>", lambda e: self._tidy_times(), add="+")

        # 4. progresso do download atual
        self.prog = tk.Frame(f, bg=SURFACE)
        self.bar = ui_min.Progress(self.prog, height=6)
        self.bar.pack(fill="x")
        self.prog_text = tk.Label(self.prog, text="", bg=SURFACE, fg=MUTED, font=(FONT, 9), anchor="w")
        self.prog_text.pack(fill="x", pady=(px(parent, 6), 0))
        self._prog_shown = False

        self._show_empty()
        self._refresh_button()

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
                msg = str(e).replace("ERROR: ", "")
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
        self.start.set("00:00")
        self.end.set(fmt_time(data["duration"]) if data["duration"] else "00:00")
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
        self.t_video.set_on(not audio)
        self.t_audio.set_on(audio)

    def _toggle_trim(self):
        self.trim_on, self._note = not self.trim_on, None
        self.t_trim.set_on(self.trim_on)
        if self.trim_on:
            self.trim_row.pack(fill="x", pady=(px(self.page, 10), 0), after=self.t_video.master)
        else:
            self.trim_row.pack_forget()

    def _tidy_times(self):
        """reescreve os tempos no formato 00:00 (e dentro da duração)"""
        self._note = None
        dur = (self.info or {}).get("duration") or 0
        s, e = parse_time(self.start.get()), parse_time(self.end.get())
        if s is not None:
            self.start.set(fmt_time(min(s, dur) if dur else s))
        if e is not None:
            self.end.set(fmt_time(min(e, dur) if dur else e))

    def _section(self):
        """(início, fim) em segundos, None = vídeo inteiro; levanta ValueError com a explicação"""
        if not self.trim_on:
            return None
        dur = (self.info or {}).get("duration") or 0
        s, e = parse_time(self.start.get()), parse_time(self.end.get())
        if s is None or e is None:
            raise ValueError("Escreva o trecho como 01:20 até 02:45.")
        if dur:
            e = min(e, dur)
        if e - s < 0.1:
            raise ValueError("O fim do trecho precisa vir depois do início.")
        if s <= 0.05 and (not dur or e >= dur - 0.05):
            return None   # o vídeo inteiro marcado = download normal
        return round(s, 3), round(e, 3)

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
            self.prog.pack(fill="x", pady=(px(self.page, 14), 0))
            self._prog_shown = True
            self.root.after_idle(lambda: self.prog_text.config(text=self._fit_line(self._prog_full)))

    def _fit_line(self, text):
        """uma linha só: corta com … se não couber (o Label tem uns px de borda)"""
        w = self.prog.winfo_width() if self._prog_shown else 0
        if w < 20:
            w = px(self.page, 300)
        f = self.fonts["small"]
        return text if f.measure(text) <= w - 6 else ellipsize(text, f, w - 6, lines=1)

    def _hide_progress(self):
        if self._prog_shown:
            self.prog.pack_forget()
            self._prog_shown = False

    def _refresh_button(self):
        app_name, _ = self.host.download.target()
        self.btn.set_text(tr("Baixar para o ") + EDITOR_NAMES[app_name] if app_name else "Baixar")

    def _poll(self):
        if self._poll_job:
            self.root.after_cancel(self._poll_job)
            self._poll_job = None
        if not self.page.winfo_ismapped():
            return   # só acompanha com a tela aberta; on_show retoma
        self._poll_job = self.root.after(250, self._poll)
        self._refresh_button()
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

