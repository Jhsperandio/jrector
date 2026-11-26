"""Jrector · Color: copia a cor de um clipe do DaVinci para o Premiere.

A cor do clipe vira um LUT .cube renderizado pelo próprio DaVinci (ResolveLink.dv_export_lut); no Premiere o
clipe selecionado ganha um Lumetri: o script do Premiere não carrega um arquivo LUT no Lumetri (o caminho entra, a
imagem não muda), então o LUT entra pelo LUT de entrada > Procurar… do Premiere, sem fechar o projeto. Depois do
Copiar cor, o Jrector clica sozinho em LUT de entrada > Procurar… (lumetri_ui), preenche a janela com o LUT e clica em
Abrir (filedialog); o caminho também fica na área de transferência. Vai tudo o que é cor (inclusive OFX); não vai o
que depende da posição na imagem (janelas, máscaras) nem efeitos como desfoque, nitidez e grão.

A prévia tem duas linhas, sempre com o LUT aplicado pelo ffmpeg (a cor exatamente como ela chega no Premiere):
em cima, o clipe escolhido do DaVinci; embaixo, o clipe selecionado no Premiere com essa cor, como ele vai ficar
(muda sozinha quando a seleção do Premiere muda).
"""
import os
import shutil
import subprocess
import tempfile
import threading
import time
import tkinter as tk

from . import filedialog, lumetri_ui
from .link import is_file
from .app import (ACCENT, BG, BORDER, FIELD, FONT, MUTED, PANEL, TEXT, TStringVar, ResizeGrip, RoundFrame, ThinScrollbar,
                  info_icon, make_button, tr)

LUT_FOLDER = "LUTs DaVinci"   # como o Downloader: ao lado do .prproj aberto; sem projeto salvo, em Documentos\Jrector
LUT_DIR = os.path.join(os.path.expanduser("~"), "Documents", "Jrector", LUT_FOLDER)
PREVIEW_DIR = os.path.join(tempfile.gettempdir(), "jrector_color")
PREVIEW_H = 150   # altura mínima de cada quadro da prévia (DaVinci em cima, Premiere embaixo); cresce com a caixa
PREVIEW_MAX = (1280, 720)   # a prévia sai do ffmpeg nesse tamanho e a tela só reduz


class Color:
    def __init__(self, root, parent, host):
        self.root, self.parent, self.host = root, parent, host
        self.clips = []          # [{id, name, track, tc, current, path, mid}] da timeline do DaVinci
        self.timeline = ""
        self.last_path = ""
        self.luts = {}           # id do clipe -> LUT já exportado (a prévia não exporta de novo)
        self.stills = {}         # id do clipe -> quadro real renderizado pelo DaVinci (prévia de cima)
        self.fidelity = {}       # id do clipe -> diferença média (0-255) entre o DaVinci e o LUT no mesmo quadro
        self._rows = {}          # "dv"/"pr" -> imagem (PIL) ou texto
        self._photos = {}        # "dv"/"pr" -> (tamanho, PhotoImage, imagem) na tela (o Tk perde a imagem sem referência)
        self._names = {}         # "dv"/"pr" -> nome do clipe mostrado
        self._tokens = {}        # "dv"/"pr" -> pedido mais novo (descarta prévia velha que chegue depois)
        self._pr_key = None      # (arquivo, quadro) do clipe do Premiere da última prévia
        self._preview_for = None
        self._exporting = set()  # clipes com o LUT sendo gerado agora (a cópia espera, para não exportar duas vezes)
        self._busy = False
        self._filler = filedialog.Filler()   # preenche o Procurar… do Lumetri com o LUT copiado
        self.status = TStringVar(value="Abra o DaVinci (com a cor feita) e o Premiere, e clique em Atualizar.")
        self._build()
        self.root.after(1500, self._auto_refresh)
        self.root.after(2000, self._watch_premiere)

    # ---------- interface ----------
    def _build(self):
        r = self.parent
        head = tk.Frame(r, bg=BG)
        head.pack(fill="x", padx=16, pady=(12, 4))
        tk.Label(head, text="Cor do DaVinci para o Premiere", bg=BG, fg=TEXT, font=(FONT, 13, "bold")).pack(side="left")
        info_icon(head, "Escolha o clipe do DaVinci com a cor feita, selecione no Premiere o clipe que vai receber e "
                        "clique em Copiar cor. O LUT fica na pasta “LUTs DaVinci” ao lado do projeto do Premiere "
                        "(como o Downloader). A cor do clipe vira um LUT (tudo o que é cor, inclusive OFX como o "
                        "Color Space Transform; janelas, máscaras e efeitos como desfoque e grão não cabem num LUT) "
                        "e o clipe do Premiere "
                        "ganha um Lumetri com esse LUT. O Premiere não deixa o script carregar o LUT, então o "
                        "Jrector salva o projeto, fecha, grava o LUT no arquivo e reabre (alguns segundos).", BG).pack(side="left", padx=6)
        make_button(head, "Atualizar", self.refresh, small=True).pack(side="right")

        box = RoundFrame(r, PANEL, radius=16, padx=12, pady=10, stretch=True)
        box.pack(fill="both", expand=True, padx=16, pady=(6, 0))
        f = box.inner
        self.tl_label = tk.Label(f, text="CLIPES DO DAVINCI", bg=PANEL, fg=MUTED, font=(FONT, 9, "bold"), anchor="w")
        self.tl_label.pack(fill="x")
        wrap = tk.Frame(f, bg=FIELD, highlightthickness=1, highlightbackground=BORDER)
        wrap.pack(fill="x", pady=(6, 0))
        wrap.pack_propagate(False)   # a altura é a da alça embaixo da lista (o usuário arrasta)
        ResizeGrip(f, wrap, "color_list", 140, 60, 420, PANEL).pack(fill="x")
        self.listbox = tk.Listbox(wrap, bg=FIELD, fg=TEXT, selectbackground=ACCENT, selectforeground="white",
                                  activestyle="none", relief="flat", highlightthickness=0, font=(FONT, 10),
                                  exportselection=False, height=6)
        sb = ThinScrollbar(wrap, self.listbox.yview, FIELD)
        sb.configure(height=1)   # o Canvas da barra pediria ~260 px e esticaria a lista; ela acompanha a lista
        self.listbox.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.listbox.pack(side="left", fill="both", expand=True, padx=(6, 0), pady=4)
        self.listbox.bind("<Double-Button-1>", lambda e: self.copy_color())
        self.listbox.bind("<<ListboxSelect>>", lambda e: self.preview())

        prow = tk.Frame(f, bg=PANEL)
        prow.pack(fill="x", pady=(10, 0))
        tk.Label(prow, text="PRÉVIA", bg=PANEL, fg=MUTED, font=(FONT, 9, "bold")).pack(side="left")
        make_button(prow, "Atualizar prévia", lambda: self.preview(fresh=True), small=True).pack(side="right")
        self.canvas = tk.Canvas(f, bg=FIELD, highlightthickness=0, height=2 * (PREVIEW_H + 30))
        self.canvas.pack(fill="both", expand=True, pady=(6, 0))
        self.canvas.bind("<Configure>", lambda e: self._draw_preview())

        steps = RoundFrame(r, PANEL, radius=16, padx=12, pady=10)
        steps.pack(fill="x", padx=16, pady=(8, 0))
        tk.Label(steps.inner, text="NO PREMIERE, AO COPIAR", bg=PANEL, fg=MUTED, font=(FONT, 9, "bold"),
                 anchor="w").pack(fill="x")
        for n, text in enumerate(("O clipe selecionado ganha um Cor de Lumetri com o LUT: o Jrector clica sozinho "
                                  "em LUT de entrada > Procurar… e escolhe o LUT (o projeto continua aberto)",
                                  "Deixe o Lumetri à vista no Premiere (Controles de efeitos ou Cor de Lumetri, com a "
                                  "Correção básica aberta). Se não der, clique você em Procurar…: o LUT entra sozinho"),
                                 start=1):
            tk.Label(steps.inner, text=f"{n}.  {tr(text)}", bg=PANEL, fg=TEXT, font=(FONT, 9), anchor="w",
                     justify="left", wraplength=560).pack(fill="x", pady=(4, 0))
        self.path_label = tk.Label(steps.inner, text="", bg=PANEL, fg=MUTED, font=(FONT, 8), anchor="w",
                                   justify="left", wraplength=560)
        self.path_label.pack(fill="x", pady=(8, 0))
        row = tk.Frame(steps.inner, bg=PANEL)
        row.pack(fill="x", pady=(6, 0))
        make_button(row, "Copiar caminho", self.copy_path, small=True).pack(side="right")
        make_button(row, "Abrir pasta dos LUTs", self.open_folder, small=True).pack(side="right", padx=6)

        foot = tk.Frame(r, bg=BG)
        foot.pack(fill="x", padx=16, pady=(8, 12))
        tk.Label(foot, textvariable=self.status, bg=BG, fg=MUTED, font=(FONT, 9), anchor="w", justify="left",
                 wraplength=580).pack(fill="x", pady=(0, 6))
        acts = tk.Frame(foot, bg=BG)
        acts.pack(fill="x")
        self.btn_copy = make_button(acts, "Copiar cor para o clipe selecionado no Premiere", self.copy_color,
                                    primary=True)
        self.btn_copy.pack(side="right")
        make_button(acts, "Só exportar o LUT", lambda: self.copy_color(premiere=False)).pack(side="right", padx=8)

    def _render(self, keep=None):
        """keep: id do clipe que continua escolhido (a tela mínima atualiza a lista sem mudar a escolha)"""
        self.listbox.delete(0, "end")
        pick = None
        for i, c in enumerate(self.clips):
            mark = "  ◀ " + tr("cursor") if c["current"] else ""
            self.listbox.insert("end", f"  {c['tc']}   V{c['track']}   {c['name']}{mark}")
            if c["current"] and pick is None:
                pick = i
        if keep is not None:
            pick = next((i for i, c in enumerate(self.clips) if c["id"] == keep), pick)
        if self.clips:
            self.listbox.selection_set(pick or 0)
            self.listbox.see(pick or 0)
            self.preview()
        self.tl_label.config(text=tr("CLIPES DO DAVINCI") + (f" · {self.timeline}" if self.timeline else ""))

    def _on_filmcraft(self):
        """a cor vai para o FilmCraft? (aberto e é o editor do Autocut, ou o Premiere não está conectado)"""
        cut = self.host.cut
        if not getattr(cut, "_filmcraft_state", None):
            return False
        return (cut.link_state or {}).get("app") == "filmcraft" or not cut.premiere.connected()

    def lut_folder(self):
        """pasta dos LUTs: "LUTs DaVinci" ao lado do projeto do Premiere/FilmCraft (como o Downloader) ou a de
        Documentos"""
        if self._on_filmcraft():
            project = (self.host.cut._filmcraft_state or {}).get("path")
        else:
            project = self.host.download.premiere_project_path()
        if project and os.path.isabs(project):
            return os.path.join(os.path.dirname(project), LUT_FOLDER)
        return LUT_DIR

    # ---------- prévia ----------
    def _selected(self):
        sel = self.listbox.curselection()
        return self.clips[sel[0]] if sel and sel[0] < len(self.clips) else None

    def _premiere_clip(self):
        """o clipe de vídeo selecionado no Premiere (arquivo e quadro do meio do trecho usado), ou None"""
        snap = self.host.cut._filmcraft_state if self._on_filmcraft() else self.host.cut.premiere.snapshot()
        for c in (snap or {}).get("clips") or []:
            if c.get("kind") == "video" and c.get("selected") and c.get("path"):
                return {"name": c.get("name") or os.path.basename(c["path"]), "path": c["path"],
                        "mid": (float(c.get("in") or 0) + float(c.get("out") or 0)) / 2}
        return None

    def _watch_premiere(self):
        """a seleção do Premiere mudou: refaz a linha de baixo da prévia com a cor do clipe escolhido"""
        self.root.after(1500, self._watch_premiere)
        clip = self._selected()
        lut = self.luts.get(clip["id"]) if clip else None
        if lut and is_file(lut):   # o LUT fica ao lado do projeto, muitas vezes no Google Drive: não trava a tela
            self._render_premiere(lut)

    def _render_premiere(self, lut, force=False):
        pc = self._premiere_clip()
        key = (pc["path"], round(pc["mid"], 2), lut) if pc else None
        if key == self._pr_key and not force:
            return
        self._pr_key = key
        if pc is None:
            self._names["pr"] = ""
            self._set_row("pr", "Selecione um clipe no Premiere para ver como ele fica com essa cor.")
            return
        self._render_row("pr", pc, lut)

    def preview(self, fresh=False):
        """prévia do clipe escolhido. Sem LUT pronto, só lê a cor no DaVinci com fresh=True (o Atualizar cor): ler a
        cor troca a página e a timeline do DaVinci e importa imagens de cores, e isso não pode acontecer sozinho (ao
        abrir o DaVinci ou ao escolher um clipe), no meio do que a pessoa está fazendo lá."""
        clip, cut = self._selected(), self._resolve()
        if not clip or not cut:
            return
        self._preview_for = clip["id"]
        lut = self.luts.get(clip["id"])
        if lut and os.path.exists(lut) and not fresh:
            self._render_davinci(clip, lut)
            self._render_premiere(lut, force=True)
            return
        if not fresh:
            self._names["dv"] = clip.get("name") or ""
            self._set_row("dv", "Clique em Atualizar cor para ler a cor deste clipe no DaVinci "
                                "(ou em Copiar cor, que lê e aplica de uma vez).")
            self._set_row("pr", "")
            return
        if clip["id"] in self._exporting:
            return
        self._exporting.add(clip["id"])
        self._set_row("dv", "Gerando a prévia (o DaVinci exporta a cor do clipe)…")
        self._set_row("pr", "")

        def exported(res):
            def apply():
                self._exporting.discard(clip["id"])
                if self._preview_for != clip["id"]:
                    if res.get("ok"):
                        self._remember(clip, res)
                    return
                if not res.get("ok"):
                    self._set_row("dv", res.get("error") or "O DaVinci não exportou o LUT.")
                    return
                self._remember(clip, res)
                self._render_davinci(clip, res["path"])
                self._render_premiere(res["path"], force=True)
            if res.get("ok"):
                self.root.after(0, lambda: self._settle(clip, res, apply))
            else:
                self.root.after(0, apply)
        folder = self.lut_folder()
        cut._resolve_jobs.put((lambda: cut.resolve.dv_export_lut(clip["id"], folder), exported))

    def _remember(self, clip, res):
        self.luts[clip["id"]] = res["path"]
        if res.get("still"):
            self.stills[clip["id"]] = res["still"]
        if res.get("fidelity") is not None:
            self.fidelity[clip["id"]] = res["fidelity"]
        else:
            self.fidelity.pop(clip["id"], None)

    def _render_davinci(self, clip, lut):
        """em cima: o quadro real do DaVinci (com tudo da grade); sem ele, o arquivo bruto com o LUT"""
        still = self.stills.get(clip["id"])
        if still and os.path.exists(still):
            self._render_row("dv", clip, lut, still=still)
        else:
            self._render_row("dv", clip, lut)

    def _render_row(self, row, clip, lut, still=None):
        """um quadro do arquivo do clipe (no meio do trecho usado) com o LUT, pelo ffmpeg, fora da interface"""
        self._names[row] = clip.get("name") or ""
        if not clip.get("path") or not os.path.exists(clip["path"]):
            self._set_row(row, "O arquivo do clipe não está acessível neste computador.")
            return
        try:
            ffmpeg, _ = self.host.cut.tools()
        except RuntimeError as e:
            self._set_row(row, str(e))
            return
        token = object()
        self._tokens[row] = token
        self._set_row(row, "Gerando a prévia…")
        # o filtro do ffmpeg não lida bem com ":" e espaços no caminho: o LUT vai com nome simples na pasta de trabalho
        # (com a aba escondida o canvas ainda não tem largura: vale a da janela, menos as margens)
        scale = (f"scale={PREVIEW_MAX[0]}:{PREVIEW_MAX[1]}:force_original_aspect_ratio=decrease:"
                 "force_divisible_by=2")

        def run(cmd):
            return subprocess.run(cmd, cwd=PREVIEW_DIR, capture_output=True,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode == 0

        def work():
            os.makedirs(PREVIEW_DIR, exist_ok=True)
            name = f"lut_{row}.cube"
            shutil.copyfile(lut, os.path.join(PREVIEW_DIR, name))
            out = os.path.join(PREVIEW_DIR, f"previa_{row}.png")
            raw = [ffmpeg, "-v", "error", "-y", "-ss", f"{clip.get('mid') or 0:.3f}", "-i", clip["path"],
                   "-frames:v", "1"]
            if still:   # o quadro real do DaVinci, só redimensionado
                ok = run([ffmpeg, "-v", "error", "-y", "-i", still, "-vf", scale, out])
                if ok and clip["id"] not in self.fidelity:
                    self.fidelity[clip["id"]] = self._measure(run, raw, still, name)
            else:
                ok = run(raw + ["-vf", f"lut3d=file={name},{scale}", out])

            def show():
                if self._tokens.get(row) is not token:
                    return
                if not ok or not os.path.exists(out):
                    self._set_row(row, "O ffmpeg não conseguiu tirar o quadro do arquivo do clipe.")
                    return
                try:
                    from PIL import Image
                    with Image.open(out) as im:
                        self._set_row(row, im.convert("RGB"))
                except (OSError, ImportError):
                    self._set_row(row, "Não consegui abrir a prévia.")
            self.root.after(0, show)
        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _measure(run, raw, still, lut_name):
        """O quanto a cor do LUT difere da do DaVinci (0-255; 0 = igual): média e espalhamento de cada canal do quadro
        real do DaVinci x o mesmo quadro do arquivo com o LUT. Compara a distribuição das cores, não pixel a pixel,
        porque o DaVinci pode enquadrar diferente (recorte para encher a timeline, sizing, estabilização)."""
        a, b = os.path.join(PREVIEW_DIR, "fid_davinci.png"), os.path.join(PREVIEW_DIR, "fid_lut.png")
        if not (run([raw[0], "-v", "error", "-y", "-i", still, "-vf", "scale=320:180", a]) and
                run(raw + ["-vf", f"lut3d=file={lut_name},scale=320:180", b])):
            return None
        try:
            import numpy as np
            from PIL import Image
            x = np.asarray(Image.open(a).convert("RGB"), np.float64).reshape(-1, 3)
            y = np.asarray(Image.open(b).convert("RGB"), np.float64).reshape(-1, 3)
            return float(np.abs(x.mean(0) - y.mean(0)).mean() + 0.5 * np.abs(x.std(0) - y.std(0)).mean())
        except Exception:  # noqa: BLE001
            return None

    def _settle(self, clip, res, then):
        """Com o LUT renderizado e o do DaVinci em mãos, fica com o mais fiel ao quadro real (fora da interface) e
        segue com then(); a fidelidade escolhida vai em res["fidelity"]."""
        if res.get("settled"):   # já escolhido antes (na prévia)
            return then()
        still, alt = res.get("still"), res.get("alt")
        try:
            ffmpeg, _ = self.host.cut.tools()
        except RuntimeError:
            ffmpeg = None
        if not (ffmpeg and still and os.path.exists(still) and clip.get("path") and os.path.exists(clip["path"])):
            return then()

        def run(cmd):
            return subprocess.run(cmd, cwd=PREVIEW_DIR, capture_output=True,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode == 0

        def work():
            os.makedirs(PREVIEW_DIR, exist_ok=True)
            raw = [ffmpeg, "-v", "error", "-y", "-ss", f"{clip.get('mid') or 0:.3f}", "-i", clip["path"],
                   "-frames:v", "1"]
            scores = {}
            for name, lut in (("main", res["path"]), ("alt", alt)):
                if lut and os.path.exists(lut):
                    try:
                        shutil.copyfile(lut, os.path.join(PREVIEW_DIR, f"fid_{name}.cube"))
                    except OSError:
                        continue
                    scores[name] = self._measure(run, raw, still, f"fid_{name}.cube")
            main, other = scores.get("main"), scores.get("alt")
            if other is not None and (main is None or other < main - 0.5):
                # o do DaVinci ficou mais perto: ele vira o LUT do clipe. Numa pasta sincronizada (Google Drive) o
                # arquivo pode estar preso por um instante: tenta de novo e, se não der, usa o outro arquivo mesmo
                for _ in range(6):
                    try:
                        shutil.copyfile(alt, res["path"])
                        break
                    except OSError:
                        time.sleep(0.5)
                else:
                    res["path"] = alt
                res["how"], main = "export", other
            res["fidelity"] = main
            self.root.after(0, then)
        threading.Thread(target=work, daemon=True).start()

    def _fidelity_text(self, clip_id):
        d = self.fidelity.get(clip_id)
        if d is None:
            return ""
        if d <= 4:
            return " · " + tr("LUT fiel")
        return " · " + tr("LUT aproximado: a grade tem efeitos que não cabem num LUT (grão, halation, vinheta…)")

    def _set_row(self, row, content):
        self._rows[row] = content
        self._draw_preview()

    def _row_height(self):
        """altura de cada quadro: metade do que a caixa da prévia tem (ela cresce com a janela), no mínimo PREVIEW_H"""
        return max(PREVIEW_H, (self.canvas.winfo_height() - 6 - 2 * 30) // 2)

    def _fit(self, row, img, w, h):
        """a imagem da linha reduzida para caber em w x h (guardada: só refaz quando o tamanho muda)"""
        from PIL import ImageTk
        k = min(w / img.width, h / img.height, 1.0)
        size = (max(1, int(img.width * k)), max(1, int(img.height * k)))
        cached = self._photos.get(row)
        if cached and cached[0] == size and cached[2] is img:
            return cached[1]
        photo = ImageTk.PhotoImage(img.resize(size) if size != img.size else img)
        self._photos[row] = (size, photo, img)
        return photo

    def _draw_preview(self):
        c = self.canvas
        c.delete("all")
        w = max(40, c.winfo_width())
        rh = self._row_height()
        y = 6
        for row, label in (("dv", "DaVinci · {0}"), ("pr", "Premiere · {0} (como vai ficar)")):
            name = self._names.get(row) or ""
            text = tr(label.format(name) if name else label.split(" · ")[0])
            if row == "dv" and self._preview_for:
                text += self._fidelity_text(self._preview_for)
            c.create_text(12, y, text=text, anchor="nw", fill=MUTED, font=(FONT, 8, "bold"), width=w - 24)
            y += 18
            content = self._rows.get(row)
            if content is not None and not isinstance(content, str):
                c.create_image(w // 2, y, image=self._fit(row, content, w - 24, rh), anchor="n")
            elif content:
                c.create_text(w // 2, y + rh // 2, text=tr(content), fill=MUTED, font=(FONT, 9), width=w - 40)
            y += rh + 12

    # ---------- DaVinci ----------
    def _resolve(self):
        cut = self.host.cut
        rs = getattr(cut, "_resolve_state", None)
        if not rs or rs.get("error") or cut.resolve.resolve is None:
            return None
        return cut

    def _auto_refresh(self):
        """lista os clipes sozinho quando o DaVinci fica pronto (uma vez); depois, pelo botão Atualizar"""
        if self.clips:
            return
        if self._resolve():
            self.refresh(quiet=True)
        else:
            self.root.after(3000, self._auto_refresh)

    def refresh(self, quiet=False):
        cut = self._resolve()
        if not cut:
            if not quiet:
                self.status.set("Abra o DaVinci com o projeto (o Jrector conecta sozinho em alguns segundos).")
            return

        def done(res):
            def apply():
                if not res.get("ok"):
                    self.status.set(res.get("error") or "Não consegui ler a timeline do DaVinci.")
                    return
                self.clips, self.timeline = res.get("clips") or [], res.get("timeline") or ""
                self._render()
                self.status.set("Escolha o clipe do DaVinci, selecione o clipe no Premiere e clique em Copiar cor."
                                if self.clips else "A timeline do DaVinci não tem clipes de vídeo.")
            self.root.after(0, apply)
        cut._resolve_jobs.put((cut.resolve.dv_color_clips, done))

    # ---------- copiar ----------
    def copy_color(self, premiere=True):
        if self._busy:
            return
        cut = self._resolve()
        if not cut:
            self.status.set("Abra o DaVinci com o projeto (o Jrector conecta sozinho em alguns segundos).")
            return
        sel = self.listbox.curselection()
        if not sel or sel[0] >= len(self.clips):
            self.status.set("Escolha na lista o clipe do DaVinci com a cor.")
            return
        on_fc = premiere and self._on_filmcraft()
        if premiere and not on_fc and not cut.premiere.connected():
            self.status.set("Abra o Premiere com a extensão Jrector Link (ou use Só exportar o LUT).")
            return
        clip = self.clips[sel[0]]
        if clip["id"] in self._exporting:
            self.status.set("A prévia ainda está gerando o LUT desse clipe: espere um instante e clique de novo.")
            return
        self._busy = True
        self.btn_copy.set_enabled(False)
        if premiere and not on_fc:   # o OCR que acha o Procurar… já fica aberto enquanto o DaVinci exporta
            threading.Thread(target=lumetri_ui.warm, daemon=True).start()

        def exported(res):
            if not res.get("ok"):
                return self.root.after(0, lambda: self._finish(res, None))
            if not premiere:
                return self.root.after(0, lambda: self._settle(clip, res, lambda: self._finish(res, None)))

            def lumetri():
                if on_fc:   # o FilmCraft carrega o LUT de entrada direto, sem janela de Procurar…
                    out = dict(cut.filmcraft.set_input_lut(res["path"]), filmcraft=True)
                else:
                    out = cut.premiere.request({"cmd": "call", "fn": "autocutLumetriForLut", "job": {}}, timeout=60)
                self.root.after(0, lambda: self._finish(res, out))
            self.root.after(0, lambda: self._settle(clip, res, lambda: threading.Thread(target=lumetri,
                                                                                       daemon=True).start()))
        lut = self.luts.get(clip["id"])
        if lut and os.path.exists(lut):   # a prévia já gerou (e escolheu) o LUT desse clipe: usa ele mesmo
            res = {"ok": True, "path": lut, "name": clip["name"], "still": self.stills.get(clip["id"], ""),
                   "fidelity": self.fidelity.get(clip["id"]), "settled": True}
            return exported(res)
        self.status.set(f"Exportando a cor de “{clip['name']}” no DaVinci…")
        self._exporting.add(clip["id"])
        folder = self.lut_folder()

        def done(res):
            self.root.after(0, lambda: self._exporting.discard(clip["id"]))
            exported(res)
        cut._resolve_jobs.put((lambda: cut.resolve.dv_export_lut(clip["id"], folder), done))

    def _finish(self, res, premiere_res):
        self._busy = False
        self.btn_copy.set_enabled(True)
        if not res.get("ok"):
            self.status.set(res.get("error") or "O DaVinci não exportou o LUT.")
            return
        self.last_path = res["path"]
        clip = self._selected()
        if clip:   # a prévia usa o LUT novo (a cor pode ter mudado desde a última prévia)
            self._remember(clip, res)
            self._preview_for = clip["id"]
            self._render_davinci(clip, res["path"])
            self._render_premiere(res["path"], force=True)
        self.path_label.config(text=self.last_path)
        self.copy_path(quiet=True)
        if premiere_res is None:
            self.status.set(f"✓ LUT de “{res['name']}” exportado e com o caminho copiado.")
        elif premiere_res.get("filmcraft"):
            if premiere_res.get("ok"):
                self.status.set(f"✓ Cor de “{res['name']}” aplicada no Lumetri do FilmCraft "
                                f"({premiere_res.get('clips', 1)} clipe(s)).")
            else:
                self.status.set(f"LUT de “{res['name']}” exportado (caminho copiado), mas no FilmCraft: "
                                + (premiere_res.get("error") or "não deu para aplicar."))
        elif not premiere_res.get("ok"):
            self.status.set(f"LUT de “{res['name']}” exportado (caminho copiado), mas no Premiere: "
                            + (premiere_res.get("error") or "não deu para pôr o Lumetri."))
        else:
            how = (f"Lumetri adicionado em {premiere_res['added']} clipe(s)" if premiere_res.get("added")
                   else "o clipe já tinha Lumetri")
            self.status.set(f"✓ Cor de “{res['name']}” pronta: {how}. Abrindo o LUT de entrada > Procurar… no "
                            "Premiere…")
            name = res["name"]
            self._filler.start(os.path.abspath(res["path"]), timeout=180,
                               done=lambda ok: self.root.after(0, lambda: self._filled(name, ok)))

            def browse():
                time.sleep(0.2)   # o Premiere mostra o Lumetri novo nos Controles de efeitos
                try:
                    why = lumetri_ui.open_lut_browse()
                except Exception as e:  # noqa: BLE001
                    why = str(e)
                if why:
                    self.root.after(0, lambda: self.status.set(
                        tr("{0} Clique em Correção básica > LUT de entrada > Procurar… no Premiere: o Jrector "
                           "escolhe o LUT sozinho.").replace("{0}", tr(why))))
            threading.Thread(target=browse, daemon=True).start()

    def _filled(self, name, ok):
        if ok:
            self.status.set(f"✓ LUT de “{name}” aplicado no Lumetri do Premiere.")
        elif ok is False:
            self.status.set("Não consegui preencher a janela do Procurar…: o caminho do LUT está copiado, é só "
                            "Ctrl+V e Enter.")
        else:
            self.status.set("O Procurar… não abriu a tempo. Clique em Copiar cor de novo ou cole o caminho "
                            "(Ctrl+V) no Procurar….")

    def copy_path(self, quiet=False):
        if not self.last_path:
            if not quiet:
                self.status.set("Copie uma cor primeiro.")
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(self.last_path)
        if not quiet:
            self.status.set("Caminho do LUT copiado.")

    def open_folder(self):
        if self.last_path and os.path.exists(self.last_path):
            subprocess.Popen(["explorer", "/select,", self.last_path])
        else:
            folder = self.lut_folder()
            os.makedirs(folder, exist_ok=True)
            subprocess.Popen(["explorer", folder])
