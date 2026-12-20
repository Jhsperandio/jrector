"""Jrector: Autocut, Color, SpeedRamp, Downloader e Galeria numa janela estreita, com navegação só por ícones; o Finder
fica na engrenagem. Roda em segundo plano nos ícones ocultos.

Cada ferramenta tem duas telas: a mínima (min_*.py, a que aparece nos ícones) e a completa de antes (App, Color,
Ramp, Downloader), que continua montada por baixo e faz o trabalho; a mínima só chama os métodos dela. As completas nunca
aparecem.
"""
import ctypes
import ctypes.wintypes
import json
import os
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox

from . import finder, i18n, paths, printpaste, settings, tray, ui_min, updater
from .ramp import Ramp
from .color import Color
from .gallery import Gallery
from .app import (G, ON_FG, PANEL, TAB_ON, TAB_ON_HOVER, ASSETS, BG, BORDER, CARD, FIELD, FONT, MUTED, TEXT, THEME,
                  THEME_SPEC, App, RoundFrame, TkinterDnD, make_button, round_rect, tr)
from .downloader import Downloader, ProgressBar
from .min_color import MinColor
from .min_cut import MinCut
from .min_download import MinDownload
from .min_gallery import MinGallery
from .min_ramp import MinRamp
from .min_settings import MinSettings
from .version import VERSION

STATE_FILE = os.path.join(paths.DATA_DIR, "jrector.json")
# barra de cima: só ícones (o nome aparece passando o mouse)
NAV = (("cut", "cut", "Autocut"), ("color", "color", "Color"), ("ramp", "ramp", "SpeedRamp"),
       ("download", "download", "Downloader"), ("gallery", "gallery", "Galeria"))
MINIMAL = ("cut", "color", "ramp", "download", "gallery", "settings")   # as telas (coluna estreita)
# as telas completas de antes: ficam escondidas fazendo o trabalho, nunca aparecem
HIDDEN = ("cut_full", "color_full", "ramp_full", "download_full", "finder_full", "gallery_full")
TITLES = {"cut": "Autocut", "color": "Color", "ramp": "SpeedRamp", "download": "Downloader", "gallery": "Galeria",
          "settings": "Ajustes"}
EDITOR_SHORT = {"premiere": "Pr", "resolve": "Dv"}
EDITOR_NAME = {"premiere": "Premiere", "resolve": "DaVinci"}

user32 = ctypes.windll.user32
GWL_EXSTYLE, WS_EX_APPWINDOW, WS_EX_TOOLWINDOW = -20, 0x00040000, 0x00000080
SW_MINIMIZE, SW_RESTORE = 6, 9


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def save_state(data):
    try:
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        with open(STATE_FILE, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
    except OSError:
        pass


class Jrector:
    def __init__(self, root, background=False):
        self.root = root
        self.state = load_state()
        root.title("Jrector")
        root.configure(bg=BG)
        try:
            root.iconbitmap(default=os.path.join(ASSETS, "icon.ico"))
        except tk.TclError:
            pass
        u = ui_min.unit(root)   # DPI x tamanho da interface (as fontes já crescem pelo tk scaling)
        root.geometry(f"{int(380 * u)}x{int(660 * u)}+40+10")
        if THEME["alpha"] < 1:   # Liquid Glass: janela levemente transparente
            root.attributes("-alpha", THEME["alpha"])

        # barra da janela no estilo Apple: os três botões coloridos (fechar, minimizar, maximizar) à esquerda, a
        # navegação num controle de segmentos no meio e a cápsula da conexão à direita; arrasta pela barra
        root.configure(highlightthickness=1, highlightbackground=BORDER, highlightcolor=BORDER)
        bar = tk.Frame(root, bg=PANEL)
        bar.pack(fill="x")
        inner = tk.Frame(bar, bg=PANEL)
        inner.pack(fill="x", padx=int(12 * u), pady=int(8 * u))
        self.lights = ui_min.TrafficLights(inner, self.hide, self.minimize, self.toggle_zoom)
        self.lights.pack(side="left")
        self.status = ui_min.StatusPill(inner)
        self.status.pack(side="right")
        self.status.config(cursor="hand2")
        self.status.bind("<ButtonRelease-1>", self._pick_editor)   # clicar na cápsula escolhe o editor
        # botão ao lado do status: força a conexão com o DaVinci na hora (sem esperar a abertura nem o intervalo)
        self._forcing = False
        self._force_note = ""   # por que a última tentativa falhou (aparece no balão do status)
        self.force_btn = ui_min.RoundIcon(inner, "refresh", self.FORCE_TIP, self.force_connect, size=22, glyph_size=9)
        self.force_btn.pack(side="right", padx=(0, int(6 * u)))
        self.nav = ui_min.NavSegments(inner, self._nav_items(), self.show)
        self.nav.pack(side="left", expand=True)
        tk.Frame(root, bg=BORDER, height=1).pack(fill="x")
        for w in (bar, inner):
            w.bind("<ButtonPress-1>", self._drag_start)
            w.bind("<B1-Motion>", self._drag_move)
            w.bind("<Double-Button-1>", lambda e: self.toggle_zoom())
            w.bind("<Button-3>", lambda e: SettingsDialog(self))
        self._zoomed = None
        # título grande da tela aberta (como nos apps da Apple)
        head = tk.Frame(root, bg=BG)
        head.pack(fill="x", padx=int(16 * u), pady=(int(12 * u), int(2 * u)))
        self.page_title = tk.Label(head, text="", bg=BG, fg=TEXT, font=(FONT, 17, "bold"), anchor="w")
        self.page_title.pack(fill="x")

        # as telas completas de antes: fazem o trabalho por baixo das mínimas
        self.pages = {key: tk.Frame(root, bg=BG) for key in MINIMAL + HIDDEN}
        self.cut = App(root, parent=self.pages["cut_full"], host=self)
        self.download = Downloader(root, parent=self.pages["download_full"], host=self)
        self.effects = finder.Finder(root, parent=self.pages["finder_full"], host=self)
        self.ramp = Ramp(root, self.pages["ramp_full"], self)
        self.gallery = Gallery(root, self.pages["gallery_full"], self)
        self.color = Color(root, self.pages["color_full"], self)
        self.effects._rebuild_items()   # presets da Galeria entram no buscador e nos atalhos
        self.prints = printpaste.PrintPaste(self)   # Ctrl+V com um print na área de transferência: vai para a timeline
        # as mínimas
        self.screens = {"cut": MinCut(self.pages["cut"], self), "color": MinColor(self.pages["color"], self),
                        "ramp": MinRamp(self.pages["ramp"], self), "download": MinDownload(self.pages["download"], self),
                        "gallery": MinGallery(self.pages["gallery"], self),
                        "settings": MinSettings(self.pages["settings"], self)}
        root.update_idletasks()
        self.min_w = max([self.pages[k].winfo_reqwidth() for k in MINIMAL] +
                         [inner.winfo_reqwidth() + int(24 * u), int(380 * u)])
        self.min_h = int(560 * u)
        root.minsize(self.min_w, self.min_h)
        root.geometry(f"{self.min_w}x{max(self.min_h, int(760 * u))}")
        self._migrate_startup()
        self._status_tick()

        self.current = None
        tab = self.state.get("tab", "cut")
        if tab not in [k for k, _, _ in self._nav_items()]:   # a aba de antes foi tirada da barra
            tab = self._nav_items()[0][0]
        self.show(tab)
        root.protocol("WM_DELETE_WINDOW", self.hide)
        self.tray = tray.Tray(os.path.join(ASSETS, "icon.ico"), f"Jrector {VERSION} · por Jhsperandio",
                              lambda: root.after(0, self.show_window), [
            ("Abrir o Jrector", lambda: root.after(0, self.show_window)),
            None,
            ("Autocut", lambda: root.after(0, lambda: self.show_window("cut"))),
            ("Color", lambda: root.after(0, lambda: self.show_window("color"))),
            ("SpeedRamp", lambda: root.after(0, lambda: self.show_window("ramp"))),
            ("Downloader", lambda: root.after(0, lambda: self.show_window("download"))),
            ("Finder", lambda: root.after(0, lambda: self.show_window("effects"))),
            ("Galeria", lambda: root.after(0, lambda: self.show_window("gallery"))),
            ("Buscar efeito  (" + self.effects.hotkey_combo["label"] + ")",
             lambda: root.after(0, self.effects.show_popup)),
            None,
            ("Configurações…", lambda: root.after(0, lambda: SettingsDialog(self))),
            ("Pasta de dados…", lambda: root.after(0, lambda: DataDirDialog(self))),
            ("Procurar atualizações", lambda: root.after(0, lambda: self.check_updates(manual=True))),
            ("Sair do Jrector", lambda: root.after(0, self.quit)),
        ])
        self.tray.menu = [(tr(e[0]), e[1]) if e else None for e in self.tray.menu]   # o menu é nativo do Windows
        # atualização: confere logo depois de abrir e a cada 6 horas
        self._update_busy, self._update_declined = False, None
        root.after(20000, self._auto_update)
        root.after(5000, lambda: threading.Thread(target=updater.cleanup, daemon=True).start())
        self.tray.start()
        # alça para redimensionar no canto de baixo (a janela não tem mais borda do Windows)
        grip = tk.Canvas(root, width=14, height=14, bg=BG, highlightthickness=0, cursor="size_nw_se")
        for i in range(3):
            grip.create_line(13, 4 + i * 4, 4 + i * 4, 13, fill=BORDER)
        grip.place(relx=1.0, rely=1.0, anchor="se")
        grip.bind("<ButtonPress-1>", self._resize_start)
        grip.bind("<B1-Motion>", self._resize_move)
        self._borderless(show=not background)

    # ---------- janela sem a barra do Windows ----------
    def _hwnd(self):
        return user32.GetParent(self.root.winfo_id())

    def _borderless(self, show=True):
        """tira a moldura do Windows mas mantém o botão na barra de tarefas e o Alt+Tab"""
        root = self.root
        root.overrideredirect(True)
        root.update_idletasks()
        hwnd = self._hwnd()
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, (style & ~WS_EX_TOOLWINDOW) | WS_EX_APPWINDOW)
        try:   # cantos arredondados do Windows 11
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(ctypes.c_int(2)), 4)
        except (AttributeError, OSError):
            pass
        root.withdraw()
        if show:
            root.after(10, root.deiconify)

    def toggle_zoom(self):
        """botão verde: ocupa a área de trabalho da tela; de novo, volta ao tamanho de antes"""
        r = self.root
        if self._zoomed:
            r.geometry(self._zoomed)
            self._zoomed = None
            return
        self._zoomed = r.geometry()
        rect = ctypes.wintypes.RECT()
        ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(rect), 0)   # SPI_GETWORKAREA
        r.geometry(f"{rect.right - rect.left}x{rect.bottom - rect.top}+{rect.left}+{rect.top}")

    def minimize(self):
        user32.ShowWindow(self._hwnd(), SW_MINIMIZE)

    def _drag_start(self, e):
        self._drag = (e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y())

    def _drag_move(self, e):
        dx, dy = self._drag
        self.root.geometry(f"+{e.x_root - dx}+{max(0, e.y_root - dy)}")

    def _resize_start(self, e):
        self._resize = (e.x_root, e.y_root, self.root.winfo_width(), self.root.winfo_height())

    def _resize_move(self, e):
        x, y, w, h = self._resize
        lo = self.root.minsize()
        self.root.geometry(f"{max(lo[0], w + e.x_root - x)}x{max(lo[1], h + e.y_root - y)}")

    # ---------- abas da barra ----------
    def _nav_items(self):
        """as abas que aparecem na barra (escolhidas nos Ajustes) e, sempre por último, a engrenagem"""
        hidden = set(self.state.get("hidden_tabs") or [])
        return [n for n in NAV if n[0] not in hidden] + [("settings", "settings", "Ajustes e Finder")]

    def tab_visible(self, key):
        return key not in (self.state.get("hidden_tabs") or [])

    def set_tab_visible(self, key, on):
        hidden = [k for k in (self.state.get("hidden_tabs") or []) if k != key]
        if not on:
            hidden.append(key)
        self.state["hidden_tabs"] = hidden
        save_state(self.state)
        self.nav.set_items(self._nav_items())
        self.nav.set_on(self.current)

    def show(self, key):
        key = {"effects": "settings", "finder": "settings"}.get(key, key)   # a aba Finder de antes é a engrenagem
        key = key.replace("_full", "")
        if key not in self.screens:
            key = "cut"
        if key == self.current:
            return
        for page in self.pages.values():
            page.pack_forget()
        self.nav.set_on(key)
        self.page_title.config(text=tr(TITLES.get(key, "")))
        self.pages[key].pack(fill="both", expand=True)
        self.current = key
        self.state["tab"] = key
        hook = getattr(self.screens[key], "on_show", None)
        if hook:
            hook()

    FORCE_TIP = "Forçar a conexão com o DaVinci Resolve agora (use se ele está aberto e o Jrector não conectou)"

    def _status_tick(self):
        """"Pr" verde quando o Autocut vê um editor; vermelho quando não."""
        self.root.after(1500, self._status_tick)
        self._status_refresh()

    def _status_refresh(self):
        state = getattr(self.cut, "link_state", None)
        if state:
            app = state.get("app", "premiere")
            self._force_note = ""
            self.status.set(EDITOR_SHORT.get(app, "Pr"), True, tr("Conectado ao ") + EDITOR_NAME.get(app, "Premiere"))
        else:
            rs = getattr(self.cut, "_resolve_state", None) or {}
            why = (rs.get("blocked") if rs.get("error") else "") or self._force_note   # o motivo, quando se sabe
            strict = getattr(self.cut, "link_strict", False)
            short = EDITOR_SHORT.get(self.cut.link_pref, "Pr") if strict else "Pr"
            self.status.set(short, False, tr("Nenhum editor conectado (abra o Premiere ou o DaVinci)")
                            + (("\n" + tr(why)) if why else "") + "\n" + tr("Clique para escolher o editor."))

    def _pick_editor(self, e=None):
        """Menu da cápsula: Automático (o que estiver aberto), só Premiere ou só DaVinci."""
        cut = self.cut
        mode = cut.link_pref if cut.link_strict else "auto"
        on = {n for n, _ in getattr(cut, "_editors", [])}
        menu = tk.Menu(self.root, tearoff=0, bg=CARD, fg=TEXT, activebackground=TAB_ON, activeforeground="white",
                       bd=0, relief="flat", font=(FONT, 10))
        var = tk.StringVar(value=mode)
        for key, name in (("auto", "Automático"), ("premiere", "Premiere"), ("resolve", "DaVinci")):
            menu.add_radiobutton(label=tr(name) + ("   ●" if key in on else ""), variable=var, value=key,
                                 command=lambda k=key: self._set_editor(k))
        menu.tk_popup(self.status.winfo_rootx(), self.status.winfo_rooty() + self.status.winfo_height() + 2)

    def _set_editor(self, key):
        cut = self.cut
        if key == "auto":
            cut.link_strict = False
        else:
            cut.link_pref, cut.link_strict = key, True
        cut._link_files = []
        cut._link_tick()
        self._status_refresh()

    def force_connect(self):
        """Botão ao lado do status: conecta ao DaVinci agora e avisa o resultado."""
        if self._forcing:
            return
        self._forcing = True
        self.force_btn.set_enabled(False)
        self.force_btn.set_glyph("refresh", "Conectando ao DaVinci…")
        self.cut.force_resolve(self._force_done)

    def _force_done(self, res):
        from .app import ACCENT, CUT_FG
        self._forcing = False
        self.force_btn.set_enabled(True)
        self.force_btn.set_glyph("refresh", self.FORCE_TIP)
        self._force_note = "" if res.get("ok") else (res.get("detail") or res.get("message") or "")
        self._status_refresh()
        try:
            self.effects.toast(tr(res.get("message") or ""), ACCENT if res.get("ok") else CUT_FG)
        except Exception:  # noqa: BLE001 - o aviso é só um aviso
            pass

    def show_window(self, tab=None):
        if tab:
            self.show(tab)
        self.root.deiconify()
        user32.ShowWindow(self._hwnd(), SW_RESTORE)   # também volta se estava minimizada
        self.root.lift()
        self.root.focus_force()

    def hide(self):
        """o X só esconde: o Jrector continua nos ícones ocultos (atalhos de efeito e downloads seguem rodando)"""
        self.root.withdraw()
        save_state(self.state)
        if not self.state.get("tray_hint"):
            self.state["tray_hint"] = True
            save_state(self.state)
            self.tray.notify("O Jrector continua aberto",
                             "Ele fica nos ícones ocultos, perto do relógio. Clique no ícone para voltar ou use "
                             "o botão direito para sair.")

    def save_all(self):
        save_state(self.state)
        for part in (self.cut, self.download, self.ramp, self.gallery):
            try:
                part.save_state()
            except Exception:  # noqa: BLE001 - sair nunca pode travar
                pass

    def quit(self, save=True):
        """save=False: o estado já foi salvo (a pasta de dados acabou de mudar e a antiga não existe mais)"""
        if save:
            self.save_all()
        self.effects.link.stop()
        self.tray.stop()
        self.root.destroy()

    # ---------- atualização automática ----------
    def _auto_update(self):
        self.root.after(6 * 3600 * 1000, self._auto_update)
        self.check_updates(manual=False)

    def check_updates(self, manual=False):
        if self._update_busy:
            return
        self._update_busy = True

        def work():
            try:
                info, err = updater.latest(), None
            except Exception as e:  # noqa: BLE001 - sem internet, GitHub fora…: tenta de novo mais tarde
                info, err = None, str(e)
            self.root.after(0, lambda: self._update_checked(info, err, manual))
        threading.Thread(target=work, daemon=True).start()

    def _update_checked(self, info, err, manual):
        self._update_busy = False
        if err:
            if manual:
                messagebox.showinfo("Jrector", f"Não deu para procurar atualizações agora.\n\n{err}")
            return
        if not updater.is_newer(info):
            if manual:
                messagebox.showinfo("Jrector", f"Você já está com a versão mais nova do Jrector ({VERSION}).")
            return
        if not manual and self._update_declined == info["version"]:
            return   # já disse "Depois" para esta versão: pergunta de novo só na próxima vez que abrir
        UpdateDialog(self, info)

    def _migrate_startup(self):
        """quem usava 'iniciar com o Windows' no antigo Finder passa a iniciar o Jrector"""
        if os.path.exists(finder.OLD_STARTUP_LNK):
            try:
                os.remove(finder.OLD_STARTUP_LNK)
            except OSError:
                return
            self.effects.startup.set(True)
            self.effects._toggle_startup()


class UpdateDialog:
    """"Jrector X disponível, atualizar agora?": baixa o instalador, abre no modo atualização e fecha o Jrector."""

    def __init__(self, app, info):
        self.app, self.info, self.cancel = app, info, False
        root = app.root
        self.win = w = tk.Toplevel(root)
        w.title("Atualização do Jrector")
        w.configure(bg=BG)
        w.resizable(False, False)
        w.attributes("-topmost", True)
        f = tk.Frame(w, bg=BG)
        f.pack(fill="both", expand=True, padx=22, pady=18)
        tk.Frame(f, bg=BG, width=440, height=0).pack()   # largura fixa: as novidades quebram linha dentro dela
        tk.Label(f, text=f"Jrector {info['version']} disponível", bg=BG, fg=TEXT, font=(FONT, 14, "bold"),
                 anchor="w").pack(fill="x")
        tk.Label(f, text=f"Você está com a versão {VERSION}.", bg=BG, fg=MUTED, font=(FONT, 9),
                 anchor="w").pack(fill="x", pady=(2, 0))
        notes = info.get("notes") or ""
        if notes:
            box = RoundFrame(f, CARD, radius=12, padx=12, pady=10)
            box.pack(fill="x", pady=(12, 0))
            tk.Label(box.inner, text=notes[:700] + ("…" if len(notes) > 700 else ""), bg=CARD, fg=TEXT,
                     font=(FONT, 9), justify="left", anchor="w", wraplength=400).pack(fill="x")
        self.bar = ProgressBar(f, BG)
        self.status = tk.Label(f, text="", bg=BG, fg=MUTED, font=(FONT, 9), anchor="w")
        self.row = row = tk.Frame(f, bg=BG)
        row.pack(fill="x", pady=(16, 0))
        self.btn = make_button(row, "Atualizar agora", self.start, primary=True)
        self.btn.pack(side="right")
        self.btn_later = make_button(row, "Depois", self.later)
        self.btn_later.pack(side="right", padx=8)
        w.protocol("WM_DELETE_WINDOW", self.later)
        w.update_idletasks()
        if root.winfo_viewable():
            x = root.winfo_x() + (root.winfo_width() - w.winfo_reqwidth()) // 2
            y = root.winfo_y() + 120
        else:
            x = (w.winfo_screenwidth() - w.winfo_reqwidth()) // 2
            y = (w.winfo_screenheight() - w.winfo_reqheight()) // 3
        w.geometry(f"+{max(0, x)}+{max(0, y)}")
        w.focus_force()

    def later(self):
        self.cancel = True
        self.app._update_declined = self.info["version"]
        self.win.destroy()

    def start(self):
        if not updater.install_dir():
            messagebox.showinfo("Jrector", "Este Jrector está rodando sem instalar (modo de desenvolvimento): "
                                        "use o instalador.", parent=self.win)
            return
        self.btn.set_enabled(False)
        self.bar.pack(fill="x", pady=(14, 4), before=self.row)
        self.status.pack(fill="x", before=self.row)
        self.status.config(text="Baixando a atualização…")

        def ui(fn):
            self.app.root.after(0, fn)

        def work():
            try:
                path = updater.download(self.info, progress=lambda v: ui(lambda: self._progress(v)),
                                        cancelled=lambda: self.cancel)
            except Exception as e:  # noqa: BLE001
                msg = str(e)
                ui(lambda: self._failed(msg))
                return
            ui(lambda: self._install(path))
        threading.Thread(target=work, daemon=True).start()

    def _progress(self, v):
        self.bar.set(v)
        self.status.config(text=f"Baixando a atualização… {v * 100:.0f}%")

    def _failed(self, msg):
        if self.cancel:
            return
        self.btn.set_enabled(True)
        self.status.config(text="Não deu para baixar: " + msg)

    def _install(self, path):
        self.status.config(text="Instalando… o Jrector fecha e abre de novo sozinho.")
        self.app.root.update()
        updater.run_installer(path)
        self.app.quit()


class DataDirDialog:
    """Troca a pasta de dados: copia tudo para a nova, apaga a antiga e abre o Jrector de novo já usando ela."""

    def __init__(self, app):
        self.app = app
        root = app.root
        self.win = w = tk.Toplevel(root)
        w.title("Pasta de dados do Jrector")
        w.configure(bg=BG)
        w.resizable(False, False)
        w.attributes("-topmost", True)
        f = tk.Frame(w, bg=BG)
        f.pack(fill="both", expand=True, padx=22, pady=18)
        tk.Frame(f, bg=BG, width=440, height=0).pack()
        tk.Label(f, text="Pasta de dados", bg=BG, fg=TEXT, font=(FONT, 14, "bold"), anchor="w").pack(fill="x")
        tk.Label(f, text="Configurações das abas, modelos de transcrição e cache de prévias da Galeria. "
                         "Os arquivos vão junto para a pasta nova e o Jrector reinicia.",
                 bg=BG, fg=MUTED, font=(FONT, 9), anchor="w", justify="left", wraplength=440).pack(fill="x", pady=(2, 0))
        self.new = tk.StringVar(value=paths.DATA_DIR)
        row = tk.Frame(f, bg=BG)
        row.pack(fill="x", pady=(12, 0))
        box = RoundFrame(row, FIELD, radius=10, padx=8, pady=4, outline=BORDER)
        box.pack(side="left", fill="x", expand=True)
        tk.Label(box.inner, textvariable=self.new, bg=FIELD, fg=TEXT, font=(FONT, 9), anchor="w").pack(fill="x", pady=2)
        self.btn_pick = make_button(row, "Procurar…", self.pick, small=True)
        self.btn_pick.pack(side="left", padx=(6, 0))
        self.bar = ProgressBar(f, BG)
        self.status = tk.Label(f, text="", bg=BG, fg=MUTED, font=(FONT, 9), anchor="w")
        self.row = row = tk.Frame(f, bg=BG)
        row.pack(fill="x", pady=(16, 0))
        self.btn = make_button(row, "Mover e reiniciar", self.start, primary=True)
        self.btn.pack(side="right")
        self.btn_cancel = make_button(row, "Cancelar", w.destroy)
        self.btn_cancel.pack(side="right", padx=8)
        w.update_idletasks()
        if root.winfo_viewable():
            x = root.winfo_x() + (root.winfo_width() - w.winfo_reqwidth()) // 2
            y = root.winfo_y() + 120
        else:
            x = (w.winfo_screenwidth() - w.winfo_reqwidth()) // 2
            y = (w.winfo_screenheight() - w.winfo_reqheight()) // 3
        w.geometry(f"+{max(0, x)}+{max(0, y)}")
        w.focus_force()

    def pick(self):
        d = filedialog.askdirectory(title="Pasta de dados", initialdir=os.path.dirname(self.new.get()), parent=self.win)
        if d:
            self.new.set(paths.suggest(d))

    def start(self):
        new = self.new.get()
        if paths.same(new, paths.DATA_DIR):
            self.win.destroy()
            return
        why = paths.problem(new, paths.DATA_DIR, updater.install_dir())
        if why:
            messagebox.showwarning("Jrector", why, parent=self.win)
            return
        for b in (self.btn, self.btn_cancel, self.btn_pick):
            b.set_enabled(False)
        self.win.protocol("WM_DELETE_WINDOW", lambda: None)   # no meio da cópia não fecha
        self.bar.pack(fill="x", pady=(14, 4), before=self.row)
        self.status.pack(fill="x", before=self.row)
        self.status.config(text="Copiando…")
        self.app.save_all()   # o que está na tela vai junto

        def ui(fn):
            self.app.root.after(0, fn)

        def work():
            try:
                paths.move(paths.DATA_DIR, new, progress=lambda v: ui(lambda: self._progress(v)))
            except Exception as e:  # noqa: BLE001
                msg = str(e)
                ui(lambda: self._failed(msg))
                return
            ui(self._done)
        threading.Thread(target=work, daemon=True).start()

    def _progress(self, v):
        self.bar.set(v)
        self.status.config(text=f"Copiando… {v * 100:.0f}%")

    def _failed(self, msg):
        for b in (self.btn, self.btn_cancel, self.btn_pick):
            b.set_enabled(True)
        self.win.protocol("WM_DELETE_WINDOW", self.win.destroy)
        self.status.config(text="Não deu para mover: " + msg + " (a pasta atual continua valendo)")

    def _done(self):
        self.status.config(text="Pronto. Abrindo o Jrector de novo…")
        self.app.root.update()
        restart()
        self.app.quit(save=False)


class SettingsDialog:
    """Configurações gerais (botão direito na logo ou no ícone perto do relógio): idioma, tema e tamanho da interface.

    Cada escolha é salva na hora; como cores e fontes são montadas ao abrir, valem depois de reiniciar o Jrector.
    """

    def __init__(self, app):
        old = getattr(app, "_settings_win", None)
        if old is not None and old.winfo_exists():
            old.deiconify()
            old.lift()
            old.focus_force()
            return
        self.app, root = app, app.root
        self.data = settings.load()
        self.win = w = app._settings_win = tk.Toplevel(root)
        w.title("Configurações do Jrector")
        w.configure(bg=BG)
        w.resizable(False, False)
        w.attributes("-topmost", True)
        if THEME["alpha"] < 1:
            w.attributes("-alpha", THEME["alpha"])
        f = tk.Frame(w, bg=BG)
        f.pack(fill="both", expand=True, padx=22, pady=18)
        tk.Frame(f, bg=BG, width=440, height=0).pack()
        tk.Label(f, text="Configurações", bg=BG, fg=TEXT, font=(FONT, 14, "bold"), anchor="w").pack(fill="x")

        self.buttons = {}
        self._segment(f, "IDIOMA", "lang", list(settings.LANGS))
        self._themes(f)
        self._segment(f, "TAMANHO DA INTERFACE", "scale", [(k, name) for k, name, _ in settings.SCALES])
        start = tk.Frame(f, bg=BG)   # (antes ficava na aba Finder, que virou a engrenagem)
        start.pack(fill="x", pady=(16, 0))
        ui_min.Switch(start, app.effects.startup, command=app.effects._toggle_startup).pack(side="left")
        tk.Label(start, text=tr("Iniciar o Jrector junto com o Windows"), bg=BG, fg=TEXT,
                 font=(FONT, 10)).pack(side="left", padx=8)

        self.note = tk.Label(f, text="", bg=BG, fg=MUTED, font=(FONT, 9), anchor="w", justify="left", wraplength=440)
        self.note.pack(fill="x", pady=(16, 0))
        row = tk.Frame(f, bg=BG)
        row.pack(fill="x", pady=(10, 0))
        self.btn_restart = make_button(row, "Reiniciar agora", self._restart, primary=True)
        self.btn_restart.pack(side="right")
        make_button(row, "Fechar", w.destroy).pack(side="right", padx=8)
        self._refresh()

        w.update_idletasks()
        if root.winfo_viewable():
            x = root.winfo_x() + (root.winfo_width() - w.winfo_reqwidth()) // 2
            y = root.winfo_y() + 90
        else:
            x = (w.winfo_screenwidth() - w.winfo_reqwidth()) // 2
            y = (w.winfo_screenheight() - w.winfo_reqheight()) // 3
        w.geometry(f"+{max(0, x)}+{max(0, y)}")
        w.focus_force()

    def _segment(self, parent, title, key, options):
        tk.Label(parent, text=title, bg=BG, fg=MUTED, font=(FONT, 9, "bold"), anchor="w").pack(fill="x", pady=(16, 6))
        bar = RoundFrame(parent, CARD, radius=10, padx=3, pady=3)
        bar.pack(fill="x")
        for col, (value, label) in enumerate(options):
            bar.inner.columnconfigure(col, weight=1, uniform=key)
            b = make_button(bar.inner, label, lambda v=value: self._pick(key, v), small=True)
            b.grid(row=0, column=col, sticky="ew", padx=1)
            self.buttons[(key, value)] = b

    def _themes(self, parent):
        tk.Label(parent, text="TEMA", bg=BG, fg=MUTED, font=(FONT, 9, "bold"), anchor="w").pack(fill="x", pady=(16, 6))
        row = tk.Frame(parent, bg=BG)
        row.pack(fill="x")
        self.theme_cards = {}
        for col, (value, label) in enumerate(settings.THEMES):
            row.columnconfigure(col, weight=1, uniform="theme")
            c = tk.Canvas(row, width=136, height=92, bg=BG, highlightthickness=0, cursor="hand2")
            c.grid(row=0, column=col, padx=(0 if col == 0 else 6, 0), sticky="ew")
            c.bind("<Button-1>", lambda e, v=value: self._pick("theme", v))
            c.bind("<Configure>", lambda e: self._draw_themes())
            self.theme_cards[value] = (c, THEME_SPEC[value], label)

    def _draw_themes(self):
        """miniatura de cada tema: fundo, um painel com slider e botão, e o nome"""
        for value, (c, spec, label) in self.theme_cards.items():
            c.delete("all")
            w, h = max(c.winfo_width(), 60), int(c.cget("height"))
            on = self.data["theme"] == value
            accent = spec["accent"][0]
            round_rect(c, 1, 1, w - 1, h - 1, 12, fill=G("#0e0e0e", spec), outline=accent if on else BORDER)
            round_rect(c, 9, 9, w - 9, 44, 8, fill=G("#1c1c1c", spec), outline="")
            c.create_line(17, 27, w * 0.55, 27, fill=G("#3a3a3a", spec), width=2, capstyle="round")
            c.create_line(17, 27, w * 0.35, 27, fill=accent, width=2, capstyle="round")
            c.create_oval(w * 0.35 - 4, 23, w * 0.35 + 4, 31, fill=G("#d9d9d9", spec), outline="")
            round_rect(c, w - 44, 19, w - 17, 35, 7, fill=accent, outline="")
            c.create_text(12, h - 18, text=label, anchor="w", fill=G("#d4d4d4", spec),
                          font=(FONT, 10, "bold" if on else "normal"))
            if on:
                c.create_text(w - 12, h - 18, text="✓", anchor="e", fill=accent, font=(FONT, 11, "bold"))

    def _pick(self, key, value):
        self.data[key] = value
        settings.save(self.data)
        self._refresh()

    def _refresh(self):
        for (key, value), b in self.buttons.items():
            on = self.data[key] == value
            b.set_colors(TAB_ON if on else CARD, ON_FG if on else MUTED, hover=TAB_ON_HOVER if on else BORDER)
        self._draw_themes()
        changed = any(self.data[k] != settings.CURRENT[k] for k in settings.DEFAULTS)
        self.note.config(text="Reinicie o Jrector para aplicar as mudanças." if changed else
                         "Idioma, tema e tamanho são aplicados quando o Jrector reinicia.")
        self.btn_restart.set_enabled(changed)

    def _restart(self):
        self.app.save_all()
        restart()
        self.app.quit(save=False)


def restart():
    """Abre outra cópia do Jrector que espera esta fechar (senão ela só acordaria esta, que está saindo)."""
    cmd = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, os.path.abspath(sys.argv[0])]
    subprocess.Popen(cmd + ["--after", str(os.getpid())], close_fds=True,
                     creationflags=0x00000008 | 0x00000200)   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


def _wait_exit(pid, timeout_ms=20000):
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x00100000, False, pid)   # SYNCHRONIZE
    if h:
        k32.WaitForSingleObject(h, timeout_ms)
        k32.CloseHandle(h)


def main():
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    if "--after" in sys.argv:   # reinício: espera a cópia anterior fechar
        try:
            _wait_exit(int(sys.argv[sys.argv.index("--after") + 1]))
        except (IndexError, ValueError):
            pass
    if tray.already_running():
        return   # a cópia aberta recebeu o aviso e aparece sozinha
    i18n.install()
    root = tk.Tk()
    root.tk.call("tk", "scaling", float(root.tk.call("tk", "scaling")) * settings.scale_factor())
    root.dnd_ok = False
    if TkinterDnD:
        try:
            TkinterDnD.require(root)
            root.dnd_ok = True
        except (RuntimeError, tk.TclError):
            pass
    Jrector(root, background="--background" in sys.argv)
    root.mainloop()
    os._exit(0)   # tudo já foi salvo em quit(); conexões presas não podem segurar o processo aberto


if __name__ == "__main__":
    main()
