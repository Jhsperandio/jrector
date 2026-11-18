"""Jrector · Color na coluna estreita.

Só a tela: quem faz o trabalho é o Color de antes (host.color, escondido), que guarda a lista de clipes do DaVinci
(clips + listbox com a escolha), as prévias (_rows["dv"] = quadro do DaVinci com a cor) e copia a cor (copy_color).
Aqui ficam:
  - a grade dos clipes do DaVinci com miniaturas (o quadro real do DaVinci quando o Color já tem; senão o arquivo
    com o LUT; senão o arquivo bruto), tiradas pelo ffmpeg numa linha de trabalho só;
  - o antes/depois: à esquerda o quadro do DaVinci com a cor, à direita o quadro do clipe selecionado no Premiere
    como ele está (sem o LUT), divididos por uma linha que se arrasta com o mouse;
  - o botão Copiar cor e o Só exportar o LUT, com uma linha de resultado embaixo.
"""
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
import tkinter as tk
from tkinter import font as tkfont

from . import lumetri_ui, ui_min
from .min_gallery import SearchField
from .app import ACCENT, BG, FONT, MUTED, TEXT, Tooltip, round_rect, tr
from .ui_min import BAD, BLOCK, FILL4, OK, px

WORK_DIR = os.path.join(tempfile.gettempdir(), "jrector_color", "min")
COLS = 4
THUMB_H = 46          # altura da miniatura (px de 100%)
CMP_H = 170           # altura do antes/depois
TICK_MS = 400         # olha o estado do Color enquanto a tela está aberta
PREMIERE_MS = 1500    # e a seleção do Premiere
SEARCH_FROM = 12      # a busca aparece com mais clipes que isso
MAX_ROWS = 3          # linhas da grade à vista (com mais, ela rola)


def _rgb(color):
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def _ellipsize(font, text, width):
    if font.measure(text) <= width:
        return text
    while text and font.measure(text + "…") > width:
        text = text[:-1]
    return text + "…"


def _rounded_mask(size, radius):
    """máscara de cantos arredondados suavizada (desenhada 4x maior e reduzida)"""
    from PIL import Image, ImageDraw
    w, h = size
    k = 4
    big = Image.new("L", (w * k, h * k), 0)
    ImageDraw.Draw(big).rounded_rectangle((0, 0, w * k - 1, h * k - 1), radius * k, fill=255)
    return big.resize((w, h), Image.LANCZOS)


def _cover(img, w, h):
    """a imagem cortada no centro para encher w x h"""
    from PIL import Image
    k = max(w / img.width, h / img.height)
    size = (max(w, round(img.width * k)), max(h, round(img.height * k)))
    big = img.resize(size, Image.LANCZOS)
    x, y = (size[0] - w) // 2, (size[1] - h) // 2
    return big.crop((x, y, x + w, y + h))


class _Frames:
    """Tira quadros pelo ffmpeg fora da interface, um de cada vez; done(imagem PIL ou None) volta na interface."""

    def __init__(self, root):
        self.root, self.jobs = root, queue.Queue()
        threading.Thread(target=self._loop, daemon=True).start()

    def get(self, ffmpeg, source, done, size=(320, 180)):
        """source: ("still", png) | ("raw", arquivo, segundos) | ("lut", arquivo, segundos, .cube)"""
        self.jobs.put((ffmpeg, source, done, size))

    def _loop(self):
        while True:
            ffmpeg, source, done, size = self.jobs.get()
            try:
                img = self._grab(ffmpeg, source, size)
            except Exception:  # noqa: BLE001 - sem quadro: a tela mostra o lugar vazio
                img = None
            self.root.after(0, lambda d=done, i=img: d(i))

    @staticmethod
    def _grab(ffmpeg, source, size):
        from PIL import Image
        if source[0] == "still":
            with Image.open(source[1]) as im:
                img = im.convert("RGB")
            img.thumbnail(size)
            return img
        path, mid = source[1], source[2]
        if not ffmpeg or not os.path.exists(path):
            return None
        os.makedirs(WORK_DIR, exist_ok=True)
        out = os.path.join(WORK_DIR, "quadro.png")
        scale = f"scale={size[0]}:{size[1]}:force_original_aspect_ratio=decrease"
        vf = scale
        if source[0] == "lut":   # o filtro do ffmpeg não lida com ":" e espaços: o LUT vai com nome simples
            shutil.copyfile(source[3], os.path.join(WORK_DIR, "lut.cube"))
            vf = "lut3d=file=lut.cube," + scale
        ok = subprocess.run([ffmpeg, "-v", "error", "-y", "-ss", f"{mid or 0:.3f}", "-i", path, "-frames:v", "1",
                             "-vf", vf, out], cwd=WORK_DIR, capture_output=True,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode == 0
        if not ok or not os.path.exists(out):
            return None
        with Image.open(out) as im:
            return im.convert("RGB")


class MinColor:
    def __init__(self, parent, host):
        self.parent, self.host = parent, host
        self.root = parent.winfo_toplevel()
        self.u = ui_min.unit(parent)
        self.frames = _Frames(self.root)
        self._thumbs = {}        # id do clipe -> (fonte, imagem PIL ou None)
        self._thumb_wait = set()  # fontes pedidas ao ffmpeg
        self._tphotos = {}       # id do clipe -> (chave, PhotoImage)
        self._pr = (None, None)  # (chave do clipe do Premiere, imagem PIL ou None)
        self._pr_wait = None
        self._split = 0.5
        self._cover_cache = {}
        self._cmp_photo = None
        self._mask = None
        self._grid_sig = self._cmp_sig = None
        self._visible_items = []
        self._grid_geom = None
        self._ticking = False
        self._fetching = False
        self._last_fetch = 0.0
        self._last_pr = 0.0
        self._fetch_error = ""
        self._armed = False      # a linha de resultado acompanha o status do Color depois de um clique aqui
        self._refresh_t = 0.0
        self._refreshing = None  # id do clipe cuja cor o Atualizar cor está exportando de novo
        self._hover = None
        self._tip = None
        self.small = tkfont.Font(root=parent, font=(FONT, 8))
        self._build()
        self.host.color.status.trace_add("write", lambda *_: self._on_status())

    @property
    def color(self):
        return self.host.color

    # ---------- interface ----------
    def _build(self):
        u, parent = self.u, self.parent
        f = tk.Frame(parent, bg=BG)
        f.pack(fill="both", expand=True, padx=px(parent, 16), pady=(0, px(parent, 16)))
        self.page = f

        # embaixo, fixos: o resultado da última ação e os botões (Só exportar o LUT + o principal, azul)
        row = tk.Frame(f, bg=BG)
        row.pack(side="bottom", fill="x")
        ui_min.RoundIcon(row, "export", "Só exportar o LUT", lambda: self._copy(premiere=False), size=40,
                         glyph_size=12).pack(side="left", padx=(0, px(f, 8)))
        self.refresh_btn = ui_min.RoundIcon(row, "refresh", "Atualizar cor: lê de novo a cor do clipe no DaVinci",
                                            self._refresh_color, size=40, glyph_size=12)
        self.refresh_btn.pack(side="left", padx=(0, px(f, 8)))
        self.btn = ui_min.PillButton(row, "Copiar cor", self._copy, glyph="color", primary=True)
        self.btn.pack(side="left", fill="x", expand=True)
        self.result = tk.Label(f, text="", width=1, bg=BG, fg=MUTED, font=(FONT, 9), anchor="w")
        self.result.pack(side="bottom", fill="x", pady=(px(f, 6), px(f, 6)))
        self.result_tip = Tooltip(self.result, "")
        self.result.bind("<Configure>", lambda e: self._show_result())
        self._result = ("", MUTED)

        scroll = ui_min.ScrollArea(f)
        scroll.pack(fill="both", expand=True)
        body = self.body = scroll.inner

        # CLIPES DO DAVINCI: busca (com muitos clipes) e a grade com as miniaturas
        g = ui_min.Group(body, "Clipes do DaVinci").place()
        self.search_row = g.row(pady=10, sep=False)
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._draw_grid(force=True))
        self.search = SearchField(self.search_row, self.search_var, "Procurar clipe", bg=BLOCK, fill=BG)
        self.search.pack(fill="x")
        self.search_row.pack_forget()
        grow = g.row(pady=10, sep=False)
        self.grid = tk.Canvas(grow, width=1, bg=BLOCK, highlightthickness=0, height=int(64 * u),
                              yscrollincrement=1)
        self.grid.own_wheel = False      # vira True quando a grade tem mais linhas do que mostra
        self.grid.pack(fill="x")
        self.grid.bind("<Configure>", lambda e: self._draw_grid(force=True))
        self.grid.bind("<ButtonRelease-1>", self._grid_click)
        self.grid.bind("<Motion>", self._grid_motion)
        self.grid.bind("<Leave>", lambda e: self._set_hover(None))
        self.grid.bind("<MouseWheel>", self._wheel)

        # COMPARAÇÃO: o antes/depois com a linha que se arrasta
        g = ui_min.Group(body, "Comparação", pady=(0, 6)).place()
        crow = g.row(pady=12, sep=False)
        self.cmp = tk.Canvas(crow, width=1, height=int(CMP_H * u), bg=BLOCK, highlightthickness=0,
                             cursor="sb_h_double_arrow")
        self.cmp.pack(fill="x")
        self.cmp.bind("<Configure>", lambda e: self._draw_cmp())
        self.cmp.bind("<Button-1>", self._drag)
        self.cmp.bind("<B1-Motion>", self._drag)
        # o rodapé cinza do grupo (como nos Ajustes da Apple)
        note = tk.Label(body, text=tr("Máscaras, desfoque e grão ficam no DaVinci."), bg=BG, fg=MUTED,
                        font=(FONT, 8), anchor="w", justify="left")
        note.pack(fill="x", padx=px(f, 12), pady=(0, px(f, 12)))

    # ---------- ciclo ----------
    def on_show(self):
        self._fetch()
        # o leitor de tela (OCR) do Copiar cor leva 1-2 s para abrir: abre já, e não no clique
        threading.Thread(target=lumetri_ui.warm, daemon=True).start()
        if not self._ticking:
            self._ticking = True
            self.root.after(50, self._tick)

    def _tick(self):
        if not self.page.winfo_ismapped():
            self._ticking = False
            return
        self.root.after(TICK_MS, self._tick)
        now = time.time()
        if not self.color.clips and now - self._last_fetch > 3:   # o DaVinci ainda não tinha aberto
            self._fetch()
        if now - self._last_pr > PREMIERE_MS / 1000:
            self._last_pr = now
            self._watch_premiere()
        if self.btn.enabled == self.color._busy:
            self.btn.set_enabled(not self.color._busy)
        if self._refreshing and self._refreshing not in self.color._exporting:
            self._refreshed(self._refreshing)
        self._draw_grid()
        self._draw_cmp()

    def _fetch(self):
        """relê os clipes da timeline do DaVinci (o mesmo pedido do Atualizar do Color); só mexe na lista do Color
        se ela mudou, e mantém o clipe escolhido"""
        cut = self.color._resolve()
        if not cut or self._fetching:
            return
        self._fetching = True

        def done(res):
            self.root.after(0, lambda: self._fetched(res))
        cut._resolve_jobs.put((cut.resolve.dv_color_clips, done))

    def _fetched(self, res):
        self._fetching, self._last_fetch = False, time.time()
        if not res.get("ok"):
            self._fetch_error = res.get("error") or "Não consegui ler a timeline do DaVinci."
            return
        self._fetch_error = ""
        clips, timeline = res.get("clips") or [], res.get("timeline") or ""

        def sig(cs):
            return [(c["id"], c["name"], c["tc"], c["track"]) for c in cs]
        if sig(clips) == sig(self.color.clips) and timeline == self.color.timeline:
            return
        sel = self._selected()
        self.color.clips, self.color.timeline = clips, timeline
        self.color._render(keep=sel["id"] if sel else None)

    # ---------- estado do Color ----------
    def _selected(self):
        return self.color._selected()

    def _sel_index(self):
        sel = self.color.listbox.curselection()
        return sel[0] if sel and sel[0] < len(self.color.clips) else None

    def _pick(self, i):
        lb = self.color.listbox
        if i == self._sel_index():
            return
        lb.selection_clear(0, "end")
        lb.selection_set(i)
        lb.see(i)
        self.color.preview()
        self._draw_grid(force=True)
        self._draw_cmp()

    def _ffmpeg(self):
        try:
            return self.host.cut.tools()[0]
        except RuntimeError:
            return None

    # ---------- miniaturas ----------
    def _thumb_source(self, clip):
        still = self.color.stills.get(clip["id"])
        if still:
            return ("still", still)
        lut = self.color.luts.get(clip["id"])
        if not clip.get("path"):
            return None
        if lut:
            return ("lut", clip["path"], clip.get("mid") or 0, lut)
        return ("raw", clip["path"], clip.get("mid") or 0)

    def _thumb(self, clip):
        """imagem PIL da miniatura (ou None) e pede ao ffmpeg a que falta / ficou velha"""
        src = self._thumb_source(clip)
        have = self._thumbs.get(clip["id"])
        if src and (not have or have[0] != src) and src not in self._thumb_wait:
            ffmpeg = self._ffmpeg() if src[0] != "still" else None
            if ffmpeg or src[0] == "still":
                self._thumb_wait.add(src)

                def done(img, cid=clip["id"], s=src):
                    self._thumb_wait.discard(s)
                    old = self._thumbs.get(cid)
                    if img is not None or not old or old[1] is None:
                        self._thumbs[cid] = (s, img)
                    self._grid_sig = None
                self.frames.get(ffmpeg, src, done)
        return have[1] if have else None

    def _thumb_photo(self, clip, w, h):
        img = self._thumb(clip)
        if img is None:
            return None
        key = (id(img), w, h)
        cached = self._tphotos.get(clip["id"])
        if cached and cached[0] == key:
            return cached[1]
        from PIL import Image, ImageTk
        pic = _cover(img, w, h)
        base = Image.new("RGB", (w, h), _rgb(BLOCK))
        base.paste(pic, (0, 0), _rounded_mask((w, h), int(8 * self.u)))
        photo = ImageTk.PhotoImage(base)
        self._tphotos[clip["id"]] = (key, photo)
        return photo

    # ---------- grade ----------
    def _items(self):
        clips = self.color.clips
        want = self.search_var.get().strip().lower() if len(clips) > SEARCH_FROM else ""
        return [i for i, c in enumerate(clips) if not want or want in (c.get("name") or "").lower()]

    def _geom(self):
        u, w = self.u, self.grid.winfo_width()
        gap = 8 * u
        cw = (w - (COLS - 1) * gap) / COLS
        pad = 2 * u                                  # espaço do contorno azul do escolhido
        ch = pad + THUMB_H * u + 5 * u + 15 * u
        return gap, cw, ch, pad

    def _fit_height(self, h):
        """a grade mostra até MAX_ROWS linhas; com mais, rola sozinha (e a roda fica com ela)"""
        h = int(h)
        if int(self.grid.cget("height")) != h:
            self.grid.config(height=h)

    def _draw_grid(self, force=False):
        c = self.grid
        w = c.winfo_width()
        if w < 20:
            return
        many = len(self.color.clips) > SEARCH_FROM
        if many != bool(self.search_row.winfo_manager()):
            if many:
                self.search_row.pack(fill="x", padx=px(c, 12), pady=(px(c, 12), 0), before=c.master)
            else:
                self.search_row.pack_forget()
        items = self._items()
        resolve = self.color._resolve() is not None
        thumbs = tuple((i, id(self._thumbs.get(self.color.clips[i]["id"], (0, None))[1])) for i in items)
        sig = (w, c.winfo_height(), thumbs, self._sel_index(), self._hover, resolve, self._fetch_error,
               tuple(self.color.clips[i]["name"] for i in items))
        if sig == self._grid_sig and not force:
            return
        self._grid_sig = sig
        c.delete("all")
        self._visible_items = items
        u = self.u
        if not items:
            if not resolve:
                msg = "Abra o DaVinci com o projeto: os clipes aparecem aqui sozinhos."
            elif self._fetch_error:
                msg = self._fetch_error
            elif self.color.clips:
                msg = "Nenhum clipe com esse nome."
            elif self._fetching or not self._last_fetch:
                msg = "Lendo a timeline do DaVinci…"
            else:
                msg = "A timeline do DaVinci não tem clipes de vídeo."
            h = int(64 * u)
            self._fit_height(h)
            c.own_wheel = False
            c.create_text(w / 2, h / 2, text=tr(msg), fill=MUTED, font=(FONT, 9), width=w - 32 * u, justify="center")
            c.configure(scrollregion=(0, 0, w, h))
            c.yview_moveto(0)
            return
        gap, cw, ch, pad = self._geom()
        sel = self._sel_index()
        tw, th = int(cw - 2 * pad), int(THUMB_H * u)
        for k, i in enumerate(items):
            clip = self.color.clips[i]
            r, col = divmod(k, COLS)
            x0, y0 = col * (cw + gap), r * (ch + gap)
            on = i == sel
            tx, ty = x0 + pad, y0 + pad
            photo = self._thumb_photo(clip, tw, th)
            if photo:
                c.create_image(tx, ty, image=photo, anchor="nw")
            else:
                round_rect(c, tx, ty, tx + tw, ty + th, 8 * u, fill=FILL4, outline=FILL4)
                c.create_text(tx + tw / 2, ty + th / 2, text=ui_min.GLYPH["movie"], fill=MUTED,
                              font=(ui_min.icon_font(c), 13))
            if on or i == self._hover:   # escolhido: contorno azul de 2 px em volta da miniatura
                o = 1 * u
                round_rect(c, tx - o, ty - o, tx + tw + o, ty + th + o, 9 * u, fill="",
                           outline=ACCENT if on else ui_min.LINE_HOVER, width=max(2, int(2 * u)) if on else 1)
            name = _ellipsize(self.small, clip.get("name") or "", cw - 2 * pad)
            c.create_text(x0 + cw / 2, ty + th + 5 * u + 7.5 * u, text=name, fill=TEXT if on else MUTED,
                          font=self.small)
        rows = (len(items) + COLS - 1) // COLS
        full = rows * (ch + gap) - gap
        self._fit_height(min(full, MAX_ROWS * (ch + gap) - gap))
        c.own_wheel = full > int(c.cget("height")) + 1
        c.configure(scrollregion=(0, 0, w, max(int(c.cget("height")), full)))

    def _hit(self, e):
        if not self._visible_items or self.grid.winfo_width() < 20:
            return None
        gap, cw, ch, _ = self._geom()
        x, y = self.grid.canvasx(e.x), self.grid.canvasy(e.y)
        col, r = int(x // (cw + gap)), int(y // (ch + gap))
        if not 0 <= col < COLS or x - col * (cw + gap) > cw or y - r * (ch + gap) > ch or y < 0:
            return None
        k = r * COLS + col
        return self._visible_items[k] if k < len(self._visible_items) else None

    def _grid_click(self, e):
        i = self._hit(e)
        if i is not None:
            self._pick(i)

    def _grid_motion(self, e):
        self._set_hover(self._hit(e), e)

    def _set_hover(self, i, e=None):
        if i == self._hover:
            return
        self._hover = i
        self.grid.config(cursor="hand2" if i is not None else "")
        if self._tip:
            self._tip.destroy()
            self._tip = None
        if i is not None and e is not None and i < len(self.color.clips):
            c = self.color.clips[i]
            self._tip = tk.Toplevel(self.grid)
            self._tip.wm_overrideredirect(True)
            self._tip.wm_geometry(f"+{e.x_root + 14}+{e.y_root + 18}")
            tk.Label(self._tip, text=f"{c.get('name', '')}\nV{c.get('track', '')} · {c.get('tc', '')}",
                     bg="#000000", fg=TEXT, font=(FONT, 9), justify="left", padx=8, pady=6).pack()
        self._draw_grid()

    def _wheel(self, e):
        region = self.grid.cget("scrollregion").split()
        if region and float(region[3]) > self.grid.winfo_height():
            self.grid.yview_scroll(int(-e.delta / 120 * 40 * self.u), "units")

    # ---------- antes/depois ----------
    def _watch_premiere(self):
        """quadro do clipe selecionado no Premiere, como ele está (sem o LUT)"""
        try:
            pc = self.color._premiere_clip()
        except Exception:  # noqa: BLE001
            pc = None
        key = (pc["path"], round(pc["mid"], 2)) if pc else None
        if key is None:
            self._pr = (None, None)
            return
        if key == self._pr[0] or key == self._pr_wait:
            return
        ffmpeg = self._ffmpeg()
        if not ffmpeg:
            return
        self._pr_wait = key

        def done(img):
            self._pr_wait = None
            self._pr = (key, img)
            self._draw_cmp()
        self.frames.get(ffmpeg, ("raw", pc["path"], pc["mid"]), done, size=(1280, 720))

    def _drag(self, e):
        w = self.cmp.winfo_width()
        if w > 20:
            self._split = min(0.97, max(0.03, e.x / w))
            self._draw_cmp(force=True)

    def _cmp_sides(self):
        """(imagem ou texto da esquerda, imagem ou texto da direita)"""
        color = self.color
        if color._resolve() is None:
            left = "Abra o DaVinci"
        elif not color.clips:
            left = "Sem clipes do DaVinci"
        elif color._selected() is None:
            left = "Escolha um clipe acima"
        else:
            left = color._rows.get("dv") or "Gerando a prévia…"
        cut = self.host.cut
        if not (color._on_filmcraft() or cut.premiere.connected()):
            right = "Abra o Premiere"
        elif self._pr[0] is None:
            right = "Selecione um clipe no Premiere"
        else:
            right = self._pr[1] or ("Lendo o quadro…" if self._pr_wait else "Sem quadro do Premiere")
        return left, right

    def _covered(self, img, w, h):
        key = (id(img), w, h)
        hit = self._cover_cache.get(key)
        if hit is None:
            if len(self._cover_cache) > 6:
                self._cover_cache.clear()
            hit = self._cover_cache[key] = _cover(img, w, h)
        return hit

    def _draw_cmp(self, force=False):
        c = self.cmp
        w, h = c.winfo_width(), c.winfo_height()
        if w < 40 or h < 40:
            return
        left, right = self._cmp_sides()
        sig = (w, h, self._split, id(left) if not isinstance(left, str) else left,
               id(right) if not isinstance(right, str) else right)
        if sig == self._cmp_sig and not force:
            return
        self._cmp_sig = sig
        from PIL import Image, ImageTk
        u = self.u
        split = int(round(w * self._split))
        base = Image.new("RGB", (w, h), _rgb(FILL4))
        if not isinstance(left, str):
            base.paste(self._covered(left, w, h).crop((0, 0, split, h)), (0, 0))
        if not isinstance(right, str):
            base.paste(self._covered(right, w, h).crop((split, 0, w, h)), (split, 0))
        if not self._mask or self._mask[0] != (w, h):
            self._mask = ((w, h), _rounded_mask((w, h), int(12 * u)))
        out = Image.new("RGB", (w, h), _rgb(BLOCK))
        out.paste(base, (0, 0), self._mask[1])
        self._cmp_photo = ImageTk.PhotoImage(out)
        c.delete("all")
        c.create_image(0, 0, image=self._cmp_photo, anchor="nw")
        for text, x0, x1 in ((left, 0, split), (right, split, w)):
            if isinstance(text, str) and x1 - x0 > 50 * u:
                c.create_text((x0 + x1) / 2, h / 2 - 8 * u, text=tr(text), fill=MUTED, font=(FONT, 9),
                              width=x1 - x0 - 20 * u, justify="center")
        # a linha e a alça
        c.create_line(split, 0, split, h, fill="white", width=max(2, int(2 * u)))
        r = 10 * u
        c.create_oval(split - r, h / 2 - r, split + r, h / 2 + r, fill="white", outline="white")
        a = 3.5 * u
        for sgn in (-1, 1):
            tip = split + sgn * 6.5 * u
            c.create_polygon(tip, h / 2, tip - sgn * a, h / 2 - a, tip - sgn * a, h / 2 + a, fill="#1c1c1c",
                             outline="")
        # os rótulos em pílula embaixo
        m, ph = 8 * u, 20 * u
        for text, side in (("Com a cor", "w"), ("Premiere agora", "e")):
            text = tr(text)
            tw = self.small.measure(text) + 16 * u
            x0 = m if side == "w" else w - m - tw
            y1 = h - m
            round_rect(c, x0, y1 - ph, x0 + tw, y1, ph / 2, fill="#101010", outline="#101010")
            c.create_text(x0 + tw / 2, y1 - ph / 2, text=text, fill="#e6e6e6", font=self.small)

    # ---------- atualizar ----------
    def _refresh_color(self):
        """relê os clipes e exporta de novo a cor do clipe escolhido (ela mudou no DaVinci); o Copiar cor depois
        usa esse LUT direto, sem esperar o DaVinci"""
        color = self.color
        if color._busy or self._refreshing:
            return
        if color._resolve() is None:
            return self._say("Abra o DaVinci com o projeto.", BAD)
        self._fetch()
        clip = color._selected()
        if clip is None:
            return self._say("Lista de clipes atualizada.", OK)
        if clip["id"] in color._exporting:
            return self._say("A cor desse clipe já está sendo lida no DaVinci…", MUTED)
        self._refreshing, self._refresh_t = clip["id"], time.time() - 1
        self.refresh_btn.set_enabled(False)
        self._say(tr("Atualizando a cor de “{0}” no DaVinci…").replace("{0}", clip["name"]), MUTED, raw=True)
        color.preview(fresh=True)
        if clip["id"] not in color._exporting:   # nada a exportar (sem DaVinci): libera de novo
            self._refreshed(clip["id"])

    def _refreshed(self, clip_id):
        self._refreshing = None
        self.refresh_btn.set_enabled(True)
        self._thumbs.pop(clip_id, None)    # o quadro do DaVinci tem o mesmo nome: força reler a miniatura
        self._tphotos.pop(clip_id, None)
        self._grid_sig = self._cmp_sig = None
        lut = self.color.luts.get(clip_id)
        try:
            fresh = bool(lut) and os.path.getmtime(lut) >= self._refresh_t
        except OSError:
            fresh = False
        if fresh:
            self._say("✓ Cor atualizada. O Copiar cor já usa a cor nova.", OK)
        else:
            self._say("Não consegui ler a cor do clipe no DaVinci. Tente de novo.", BAD)

    # ---------- copiar ----------
    def _copy(self, premiere=True):
        color, cut = self.color, self.host.cut
        if color._busy:
            return
        if color._resolve() is None:
            return self._say("Abra o DaVinci com o projeto.", BAD)
        if color._selected() is None:
            return self._say("Escolha um clipe do DaVinci.", BAD)
        if premiere:
            on_fc = color._on_filmcraft()
            if not on_fc and not cut.premiere.connected():
                return self._say("Abra o Premiere com a extensão Jrector Link.", BAD)
            if not on_fc and color._premiere_clip() is None:
                return self._say("Selecione um clipe na timeline do Premiere.", BAD)
        self._armed = True
        self._say("Copiando a cor…" if premiere else "Exportando o LUT…", MUTED)
        color.copy_color(premiere=premiere)
        self.btn.set_enabled(not color._busy)

    def _on_status(self):
        if not self._armed:
            return
        text = self.color.status.get()
        if text.startswith("✓"):
            fg = OK
        elif text.startswith(("Exportando", "Gerando", tr("Exportando"), tr("Gerando"))):
            fg = MUTED
        else:
            fg = BAD
        self._say(text.lstrip("✓ ").strip(), fg, raw=True)
        if not self.color._busy:
            self.btn.set_enabled(True)

    def _say(self, text, fg, raw=False):
        self._result = (text if raw else tr(text), fg)
        self._show_result()

    def _show_result(self):
        text, fg = self._result
        w = self.result.winfo_width()
        font = tkfont.Font(root=self.result, font=(FONT, 9))
        shown = _ellipsize(font, text, w - 4) if w > 20 else text
        self.result.config(text=shown, fg=fg)
        self.result_tip.text = text
