"""Jrector · Davinci BKP: organiza um vídeo do DaVinci como um projeto do Premiere.

Copia as mídias do projeto aberto (cartão da câmera, Desktop, Downloads, Epidemic Sound, prints) para a pasta padrão
do vídeo, reaponta os clipes para as cópias, organiza os bins do Media Pool e exporta um .drp com tudo vinculado.
A lógica fica em davinci_bkp.py; aqui só a tela. O DaVinci só é chamado pela fila do Autocut (host.cut._resolve_jobs),
a única thread que fala com ele; a análise e a cópia rodam numa thread à parte, e a interface nunca espera.
"""
import os
import threading
import tkinter as tk
from tkinter import filedialog, simpledialog
from tkinter import font as tkfont

from . import davinci_bkp as bkp, ui_min
from .app import ACCENT, BG, FONT, MUTED, TEXT, Tooltip, tr
from .ui_min import BAD, BLOCK, OK, px

WAIT_S = 900   # o DaVinci pode levar um tempo para exportar um .drp grande
# ícone e cor de cada categoria na lista
LOOK = {bkp.VOICE: ("speech", ui_min.PURPLE), bkp.CAMERA: ("movie", ui_min.ORANGE), bkp.MUSIC: ("music", ui_min.PINK),
        bkp.SFX: ("sparkle", ui_min.YELLOW), bkp.PRINT: ("gallery", ui_min.TEAL),
        bkp.SCREEN: ("fullscreen", ui_min.INDIGO), bkp.UNSORTED: ("info", "#8e8e93")}
HINT = ("As locuções novas continuam indo para a pasta de gravação do DaVinci: a API não deixa o Jrector mudar. "
        "Para gravar direto na pasta do vídeo, no DaVinci abra File > Project Settings > Capture and Playback > "
        "Save clips to e escolha a pasta 1. Projeto.")


class _Queued:
    """O ResolveLink do Autocut visto de outra thread: cada chamada entra na fila do DaVinci e espera a resposta.
    Mesma interface que davinci_bkp.apply espera (cada método devolve (resultado, erro))."""

    def __init__(self, cut):
        self.cut = cut

    def _run(self, fn, *args):
        if threading.current_thread() is threading.main_thread():
            return None, "chamada ao DaVinci na thread da interface"
        box, ev = {}, threading.Event()

        def done(res):
            box["res"] = res
            ev.set()
        self.cut._resolve_jobs.put((lambda: fn(*args), done))
        if not ev.wait(WAIT_S):
            return None, "o DaVinci não respondeu"
        res = box["res"]
        if isinstance(res, dict):   # a fila devolve {"ok": False, "error"} quando a chamada estoura
            return None, res.get("error") or "erro na API do DaVinci"
        return res

    def media_items(self):
        return self._run(self.cut.resolve.media_items)

    def relink(self, item, path):
        return self._run(self.cut.resolve.relink, item, path)

    def organize_bins(self, mapping):
        return self._run(self.cut.resolve.organize_bins, mapping)

    def export_drp(self, path):
        return self._run(self.cut.resolve.export_drp, path)


class MinBkp:
    def __init__(self, parent, host):
        self.parent, self.host = parent, host
        self.root = parent.winfo_toplevel()
        self.u = ui_min.unit(parent)
        self.folder = host.state.get("bkp_folder") or ""
        self.project = ""
        self.items = []          # mídias do projeto (de media_items), com "category" e "offline"
        self.timelines = 0
        self.open_cats = {bkp.UNSORTED}   # categorias abertas na lista
        self.busy = False
        self._build()

    # ---------- interface ----------
    def _build(self):
        parent = self.parent
        f = tk.Frame(parent, bg=BG)
        f.pack(fill="both", expand=True, padx=px(parent, 16), pady=(0, px(parent, 16)))
        self.page = f
        # embaixo, fixos: o progresso e o botão principal
        self.btn = ui_min.PillButton(f, "Fazer BKP", self._run_bkp, glyph="save", primary=True)
        self.btn.pack(side="bottom", fill="x")
        self.prog = tk.Frame(f, bg=BG)
        self.bar = ui_min.Progress(self.prog, height=4)
        self.bar.pack(fill="x")
        self.prog_text = tk.Label(self.prog, text="", width=1, bg=BG, fg=MUTED, font=(FONT, 9), anchor="w")
        self.prog_text.pack(fill="x", pady=(px(f, 4), 0))
        self.status = tk.Label(f, text="", bg=BG, fg=MUTED, font=(FONT, 9), anchor="w", justify="left")
        self.status.pack(side="bottom", fill="x", pady=(px(f, 6), px(f, 6)))
        self.status.bind("<Configure>", lambda e: self.status.config(wraplength=max(50, e.width - 4)))

        scroll = ui_min.ScrollArea(f)
        scroll.pack(fill="both", expand=True)
        body = self.body = scroll.inner

        # ESTRUTURA: cria as pastas de um vídeo novo
        g = ui_min.Group(body, "Estrutura").place()
        r = g.row(pady=8)
        ui_min.SettingIcon(r, "plus", ui_min.GREEN).pack(side="left", padx=(0, px(f, 10)))
        tk.Label(r, text=tr("Pastas de um vídeo novo"), bg=BLOCK, fg=TEXT, font=(FONT, 10), anchor="w").pack(
            side="left")
        self.make_btn = ui_min.PillButton(r, "Criar estrutura", self._create, height=28, size=9)
        self.make_btn.pack(side="right")

        # PASTA DO VÍDEO: escolher, abrir e analisar
        g = ui_min.Group(body, "Pasta do vídeo").place()
        r = g.row(pady=6)
        ui_min.SettingIcon(r, "folder", ui_min.TEAL).pack(side="left", padx=(0, px(f, 10)))
        tk.Label(r, text=tr("Pasta"), bg=BLOCK, fg=TEXT, font=(FONT, 10), anchor="w").pack(side="left")
        ui_min.RoundIcon(r, "open", "Abrir pasta", self._open_folder, size=28, glyph_size=10).pack(side="right")
        ui_min.RoundIcon(r, "folder", "Escolher pasta", self._pick_folder, size=28, glyph_size=10).pack(
            side="right", padx=(0, px(f, 6)))
        self.folder_lbl = tk.Label(r, text="", bg=BLOCK, fg=MUTED, font=(FONT, 9), anchor="e", width=1,
                                   cursor="hand2")
        self.folder_lbl.pack(side="left", fill="x", expand=True, padx=(px(f, 10), px(f, 8)))
        self.folder_lbl.bind("<ButtonRelease-1>", lambda e: self._pick_folder())
        self.folder_lbl.bind("<Configure>", lambda e: self._paint_folder())
        self._folder_tip = Tooltip(self.folder_lbl, "")
        r = g.row(pady=8)
        self.scan_btn = ui_min.PillButton(r, "Analisar", self._analyze, glyph="search", height=32, size=10)
        self.scan_btn.pack(fill="x")

        # MÍDIAS (montada a cada análise), RESUMO (depois do BKP) e a dica da pasta de gravação
        self.list_box = tk.Frame(body, bg=BG)
        self.list_box.pack(fill="x")
        self.summary_box = tk.Frame(body, bg=BG)
        self.summary_box.pack(fill="x")
        tk.Label(body, text=tr(HINT), bg=BG, fg=MUTED, font=(FONT, 8), anchor="w", justify="left",
                 wraplength=px(f, 320)).pack(fill="x", padx=px(f, 12), pady=(0, px(f, 12)))
        self._render()

    def _say(self, text, color=MUTED):
        self.status.config(text=tr(text), fg=color)

    def _paint_folder(self):
        folder = os.path.normpath(self.folder) if self.folder else tr("nenhuma")
        w = self.folder_lbl.winfo_width()
        font = tkfont.Font(root=self.parent, font=(FONT, 9))
        text = folder
        if w > 20 and font.measure(text) > w - 4:   # corta pelo começo: o fim do caminho é o que importa
            while text and font.measure("…" + text) > w - 4:
                text = text[1:]
            text = "…" + text
        self.folder_lbl.config(text=text)
        self._folder_tip.text = folder

    def _set_folder(self, folder):
        self.folder = os.path.normpath(folder) if folder else ""
        self.host.state["bkp_folder"] = self.folder
        self.items, self.project = [], ""
        self._paint_folder()
        self._render()
        self._clear_summary()

    def _enable(self, on):
        self.busy = not on
        for b in (self.btn, self.make_btn, self.scan_btn):
            b.set_enabled(on)

    # ---------- ciclo ----------
    def on_show(self):
        self._paint_folder()

    def _worker(self, work, done):
        """roda work() fora da interface; done(resultado) volta na interface. Erros viram mensagem."""
        def run():
            try:
                res = work()
            except Exception as e:  # noqa: BLE001 - qualquer falha vira mensagem na tela
                res = {"error": f"{type(e).__name__}: {e}"}
            self.root.after(0, lambda: done(res))
        threading.Thread(target=run, daemon=True).start()

    # ---------- estrutura ----------
    def _create(self):
        if self.busy:
            return
        base = filedialog.askdirectory(title=tr("Onde criar a pasta do vídeo"), parent=self.root,
                                       initialdir=os.path.dirname(self.folder) if self.folder else None)
        if not base:
            return
        name = simpledialog.askstring(tr("Criar estrutura"), tr("Nome do vídeo:"), parent=self.root)
        if name is None:
            return
        self._enable(False)
        self._say("Criando as pastas…")

        def work():
            try:
                root, created = bkp.create_structure(base, name)
            except (OSError, ValueError) as e:
                return {"error": str(e)}
            return {"root": root, "created": created}
        self._worker(work, self._created)

    def _created(self, res):
        self._enable(True)
        if res.get("error"):
            self._say("Não criei a estrutura: " + res["error"], BAD)
            return
        self._set_folder(res["root"])
        n = len(res["created"])
        if n:
            self._say(f"Estrutura criada em {res['root']} ({n} pastas novas).", OK)
        else:
            self._say(f"A estrutura já existia em {res['root']}: nada foi mudado.", OK)

    def _pick_folder(self):
        if self.busy:
            return
        d = filedialog.askdirectory(title=tr("Pasta do vídeo"), parent=self.root, initialdir=self.folder or None)
        if d:
            self._set_folder(d)
            if not bkp.is_structure(self.folder):
                self._say("Essa pasta ainda não tem 1. Projeto e 2. Brutas: elas são criadas no BKP.")
            else:
                self._say("")

    def _open_folder(self):
        if self.folder and os.path.isdir(self.folder):
            os.startfile(self.folder)
        else:
            self._say("Escolha a pasta do vídeo primeiro.", BAD)

    # ---------- análise ----------
    def _ready(self):
        """motivo para não falar com o DaVinci agora ("" se pode)"""
        cut = self.host.cut
        if not hasattr(cut, "_resolve_jobs"):
            return "A conexão com os editores ainda não começou."
        if not cut.resolve.installed():
            return "O DaVinci Resolve não está instalado neste computador."
        if not cut._resolve_running():
            return "Abra o DaVinci Resolve Studio com o projeto do vídeo."
        return ""

    def _analyze(self, after_bkp=False):
        """after_bkp: releitura depois do BKP (mantém o resumo e a mensagem final)"""
        if self.busy:
            return
        if not self.folder:
            self._say("Escolha a pasta do vídeo primeiro.", BAD)
            return
        why = self._ready()
        if why:
            self._say(why, BAD)
            return
        self._enable(False)
        if not after_bkp:
            self._clear_summary()
            self._say("Lendo o Media Pool do DaVinci…")
        link = _Queued(self.host.cut)

        def work():
            data, err = link.media_items()
            if err:
                return {"error": err}
            for it in data["items"]:
                if it["path"]:
                    it["category"] = bkp.classify({"File Path": it["path"], "Type": it["type"],
                                                   "Resolution": it["resolution"], "Duration": it["duration"]})
                    it["offline"] = not os.path.isfile(it["path"])
            return data
        self._worker(work, lambda res: self._analyzed(res, after_bkp))

    def _analyzed(self, res, after_bkp=False):
        self._enable(True)
        if res.get("error"):
            if not after_bkp:
                self._say(res["error"], BAD)
            return
        self.project = res["project"]
        self.items = [it for it in res["items"] if it["path"]]
        self.timelines = sum(1 for it in res["items"] if not it["path"] and it["type"].lower() == "timeline")
        self._render()
        if after_bkp:
            return
        offline = sum(1 for it in self.items if it["offline"])
        self._say(f"{len(self.items)} mídias em “{self.project}”" + (f", {offline} offline." if offline else "."))

    def _render(self):
        for w in self.list_box.winfo_children():
            w.destroy()
        if not self.items:
            g = ui_min.Group(self.list_box, "Mídias").place()
            tk.Label(g.row(pady=10), text=tr("Escolha a pasta do vídeo e clique em Analisar."), bg=BLOCK, fg=MUTED,
                     font=(FONT, 9), anchor="w").pack(fill="x")
            return
        title = tr("Mídias") + (f" · {self.project}" if self.project else "")
        g = ui_min.Group(self.list_box, title).place()
        online = [it for it in self.items if not it["offline"]]
        for cat in bkp.CATEGORIES:
            group = [it for it in online if it["category"] == cat]
            if not group:
                continue
            opened = cat in self.open_cats
            r = g.row(pady=6)
            glyph, color = LOOK[cat]
            ui_min.SettingIcon(r, glyph, color).pack(side="left", padx=(0, px(r, 10)))
            name = tk.Label(r, text=tr(bkp.LABELS[cat]), bg=BLOCK, fg=TEXT, font=(FONT, 10), anchor="w",
                            cursor="hand2")
            name.pack(side="left")
            more = tk.Label(r, text=f"{len(group)}  {'▾' if opened else '▸'}", bg=BLOCK, fg=MUTED, font=(FONT, 10),
                            cursor="hand2")
            more.pack(side="right")
            for w in (r, name, more):
                w.bind("<ButtonRelease-1>", lambda e, c=cat: self._toggle(c))
            if opened:
                for it in group:
                    self._item_row(g, it)
        if self.timelines:
            g.value_row(tr("Timelines"), str(self.timelines), icon="list", icon_bg=ui_min.GREEN)
        offline = [it for it in self.items if it["offline"]]
        if offline:
            g = ui_min.Group(self.list_box, f"{tr('Offline')} · {len(offline)}").place()
            for it in offline:
                r = g.row(pady=4)
                lbl = tk.Label(r, text=it["name"], width=1, bg=BLOCK, fg=BAD, font=(FONT, 9), anchor="w")
                lbl.pack(fill="x")
                Tooltip(lbl, it["path"])
            tk.Label(g.row(pady=4, sep=False), text=tr("Ficam como estão: o arquivo não foi encontrado."), bg=BLOCK,
                     fg=MUTED, font=(FONT, 8), anchor="w").pack(fill="x")

    def _item_row(self, g, it):
        r = g.row(pady=3, sep=False)
        pick = tk.Label(r, text=tr(bkp.LABELS[it["category"]]) + " ▾", bg=BLOCK, fg=ACCENT, font=(FONT, 9),
                        cursor="hand2")
        pick.pack(side="right")
        pick.bind("<ButtonRelease-1>", lambda e, i=it: self._menu(e, i))
        name = tk.Label(r, text=it["name"], width=1, bg=BLOCK, fg=TEXT, font=(FONT, 9), anchor="w")
        name.pack(side="left", fill="x", expand=True, padx=(px(r, 34), px(r, 8)))
        Tooltip(name, it["path"])

    def _toggle(self, cat):
        self.open_cats ^= {cat}
        self._render()

    def _menu(self, e, it):
        if self.busy:
            return
        m = tk.Menu(self.root, tearoff=0)
        for cat in bkp.CATEGORIES:
            m.add_command(label=("✓ " if cat == it["category"] else "   ") + tr(bkp.LABELS[cat]),
                          command=lambda c=cat: self._recat(it, c))
        m.tk_popup(e.x_root, e.y_root)

    def _recat(self, it, cat):
        it["category"] = cat
        self.open_cats.add(cat)
        self._render()

    # ---------- BKP ----------
    def _run_bkp(self):
        if self.busy:
            return
        if not self.items:
            self._say("Clique em Analisar antes do BKP.", BAD)
            return
        why = self._ready()
        if why:
            self._say(why, BAD)
            return
        chosen = {it["id"]: it["category"] for it in self.items}
        project, folder = self.project, self.folder
        self._enable(False)
        self._clear_summary()
        self.prog.pack(side="bottom", fill="x", pady=(0, px(self.page, 8)), before=self.status)
        self.bar.set(0)
        link = _Queued(self.host.cut)

        def progress(frac, text):
            self.root.after(0, lambda: self._progress(frac, text))

        def work():
            data, err = link.media_items()   # de novo: ids frescos e o projeto ainda é o mesmo
            if err:
                return {"error": err}
            if data["project"] != project:
                return {"error": f"O projeto aberto no DaVinci mudou para “{data['project']}”: analise de novo."}
            p = bkp.plan(data["items"], folder, chosen, project=project)
            return bkp.apply(p, link, progress)
        self._worker(work, self._finished)

    def _progress(self, frac, text):
        self.bar.set(frac)
        self.prog_text.config(text=tr(text))

    def _finished(self, res):
        self._enable(True)
        self.prog.pack_forget()
        if res.get("error"):
            self._say(res["error"], BAD)
            return
        self._show_summary(res)
        errors = res["errors"]
        if errors:
            self._say(f"BKP terminou com {len(errors)} erro(s): veja o resumo.", BAD)
        else:
            self._say("BKP pronto: tudo vinculado à pasta do vídeo.", OK)
        self._analyze(after_bkp=True)   # a lista volta já com os caminhos novos

    def _clear_summary(self):
        for w in self.summary_box.winfo_children():
            w.destroy()

    def _show_summary(self, s):
        self._clear_summary()
        g = ui_min.Group(self.summary_box, "Resumo do BKP").place()
        g.value_row("Copiados", str(s["copied"]), icon="export", icon_bg=ui_min.GREEN)
        g.value_row("Reaproveitados", str(s["reused"] + s["in_place"]), icon="repeat", icon_bg=ui_min.TEAL)
        g.value_row("Reapontados", str(s["relinked"]), icon="refresh", icon_bg=ui_min.INDIGO)
        g.value_row("Offline", str(s["offline"]), color=BAD if s["offline"] else MUTED, icon="close",
                    icon_bg=ui_min.ORANGE)
        if s["skipped"]:
            g.value_row("Não classificados (ficaram)", str(s["skipped"]), icon="info", icon_bg="#8e8e93")
        g.value_row("Erros", str(len(s["errors"])), color=BAD if s["errors"] else MUTED, icon="info",
                    icon_bg=ui_min.RED)
        for err in s["errors"][:12]:
            tk.Label(g.row(pady=2, sep=False), text="• " + tr(err), bg=BLOCK, fg=BAD, font=(FONT, 8), anchor="w",
                     justify="left", wraplength=px(self.page, 300)).pack(fill="x")
        if len(s["errors"]) > 12:
            tk.Label(g.row(pady=2, sep=False), text=f"… +{len(s['errors']) - 12}", bg=BLOCK, fg=BAD,
                     font=(FONT, 8), anchor="w").pack(fill="x")
        if s["drp"]:
            r = g.row(pady=6)
            tk.Label(r, text=tr("Projeto (.drp)"), bg=BLOCK, fg=TEXT, font=(FONT, 10), anchor="w").pack(side="left")
            path = tk.Label(r, text=os.path.basename(s["drp"]), width=1, bg=BLOCK, fg=ACCENT, font=(FONT, 9),
                            anchor="e", cursor="hand2")
            path.pack(side="left", fill="x", expand=True, padx=(px(r, 10), 0))
            path.bind("<ButtonRelease-1>", lambda e: os.startfile(os.path.dirname(s["drp"])))
            Tooltip(path, s["drp"])
