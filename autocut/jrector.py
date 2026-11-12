"""Jrector: Autocut, Downloader, Finder e CapMarker numa janela só, com abas, rodando em segundo plano nos ícones ocultos."""
import ctypes
import json
import os
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox
from tkinter import font as tkfont

from . import finder, i18n, paths, settings, tray, updater
from .capmarker import CapMarker
from .ramp import Ramp
from .color import Color
from .gallery import Gallery
from .app import (G, ON_FG, ACCENT, ACCENT_HOVER, TAB_ON, TAB_ON_HOVER, ASSETS, BG, BORDER, CARD, FIELD, FONT, MUTED, TEXT, THEME,
                  THEME_SPEC, App, RoundFrame, TkinterDnD, Tooltip, make_button, round_rect, tr)
from .downloader import Downloader, ProgressBar
from .version import VERSION

STATE_FILE = os.path.join(paths.DATA_DIR, "jrector.json")
# barra de cima: só ícones (o nome aparece passando o mouse). O Finder, a Galeria e o CapMarker ficam na engrenagem.
NAV = (("cut", "", "Autocut"), ("color", "", "Color"), ("ramp", "", "SpeedRamp"),
       ("download", "", "Downloader"))
SETTINGS_GLYPH = ""
PAGES = ("cut", "color", "ramp", "download", "settings", "chapters", "gallery")
ICON_FONTS = ("Segoe Fluent Icons", "Segoe MDL2 Assets")   # Windows 11 / Windows 10
CLOSE_HOVER = "#c42b1c"

user32 = ctypes.windll.user32
GWL_EXSTYLE, WS_EX_APPWINDOW, WS_EX_TOOLWINDOW = -20, 0x00040000, 0x00000080
SW_MINIMIZE, SW_RESTORE = 6, 9


def icon_font(root):
    families = set(tkfont.families(root))
    return next((f for f in ICON_FONTS if f in families), FONT)


class IconTile(tk.Canvas):
    """Botão quadrado arredondado com um ícone: fundo escuro próprio, azul quando é a tela aberta."""

    def __init__(self, parent, glyph, tip, command, bg, family, unit, size=(38, 34), glyph_size=13):
        w, h = int(size[0] * unit), int(size[1] * unit)
        super().__init__(parent, width=w, height=h, bg=bg, highlightthickness=0, cursor="hand2")
        self.w, self.h, self.unit, self.on, self.hover = w, h, unit, False, False
        self.glyph, self.family, self.glyph_size, self.command = glyph, family, glyph_size, command
        self.bind("<Enter>", lambda e: self._set_hover(True), add="+")
        self.bind("<Leave>", lambda e: self._set_hover(False), add="+")
        self.bind("<ButtonRelease-1>", lambda e: self.command())
        Tooltip(self, tip)
        self._draw()

    def _set_hover(self, value):
        self.hover = value
        self._draw()

    def set_on(self, value):
        if value != self.on:
            self.on = value
            self._draw()

    def _draw(self):
        self.delete("all")
        if self.on:
            fill, outline, fg = ACCENT, ACCENT, ON_FG
        else:
            fill, outline, fg = (TAB_ON if self.hover else CARD), BORDER, (TEXT if self.hover else MUTED)
        round_rect(self, 1, 1, self.w - 1, self.h - 1, int(10 * self.unit), fill=fill, outline=outline)
        self.create_text(self.w / 2, self.h / 2, text=self.glyph, fill=fg, font=(self.family, self.glyph_size))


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
        k = settings.scale_factor()   # tamanho da interface: as fontes já crescem pelo tk scaling, a janela acompanha
        h = min(int(1010 * k), root.winfo_screenheight() - 80)
        root.geometry(f"{int(720 * k)}x{h}+40+10")
        root.minsize(int(680 * k), min(int(720 * k), root.winfo_screenheight() - 80))
        if THEME["alpha"] < 1:   # Liquid Glass: janela levemente transparente
            root.attributes("-alpha", THEME["alpha"])

        # barra de título própria: arrasta pela faixa de cima; só minimizar e fechar
        root.configure(highlightthickness=1, highlightbackground=BORDER, highlightcolor=BORDER)
        title = tk.Frame(root, bg=BG, height=30)
        title.pack(fill="x")
        for text, cmd, hover in (("✕", self.hide, CLOSE_HOVER), ("—", self.minimize, CARD)):
            b = tk.Label(title, text=text, bg=BG, fg=MUTED, font=(FONT, 10), width=5, cursor="hand2")
            b.pack(side="right", fill="y")
            b.bind("<Enter>", lambda e, w=b, h=hover: w.config(bg=h, fg="white" if h == CLOSE_HOVER else TEXT))
            b.bind("<Leave>", lambda e, w=b: w.config(bg=BG, fg=MUTED))
            b.bind("<ButtonRelease-1>", lambda e, c=cmd: c())
        credit = tk.Label(title, text="Jrector · por Jhsperandio", bg=BG, fg=G("#5a5a5a"), font=(FONT, 8))
        credit.pack(side="left", padx=12)
        top = tk.Frame(root, bg=BG)
        top.pack(fill="x", padx=16, pady=(0, 0))
        drag = [title, top, credit]
        try:
            self.logo = tk.PhotoImage(file=os.path.join(ASSETS, "logo_40.png"))
            drag.append(tk.Label(top, image=self.logo, bg=BG))
            drag[-1].pack(side="left", padx=(0, 8))
        except tk.TclError:
            pass
        drag.append(tk.Label(top, text="Jrector", bg=BG, fg=TEXT, font=(FONT, 18, "bold")))
        drag[-1].pack(side="left")
        for w in drag:
            w.bind("<ButtonPress-1>", self._drag_start)
            w.bind("<B1-Motion>", self._drag_move)
        for w in drag[3:]:   # botão direito na logo (ou no nome): configurações
            w.bind("<Button-3>", lambda e: SettingsDialog(self))
        # navegação só com ícones, cada um no seu quadrado; a engrenagem separada à direita
        unit = max(1.0, root.winfo_fpixels("1i") / 96) * k
        family = icon_font(root)
        nav = tk.Frame(top, bg=BG)
        nav.pack(side="right")
        self.tiles, self.pages = {}, {key: tk.Frame(root, bg=BG) for key in PAGES}
        for key, glyph, tip in NAV:
            t = IconTile(nav, glyph, tip, lambda k=key: self.show(k), BG, family, unit)
            t.pack(side="left", padx=(0, int(6 * unit)))
            self.tiles[key] = t
        tk.Frame(nav, bg=BORDER, width=1, height=int(20 * unit)).pack(side="left", padx=(0, int(6 * unit)))
        self.tiles["settings"] = IconTile(nav, SETTINGS_GLYPH, "Configurações e Finder", lambda: self.show("settings"),
                                          BG, family, unit)
        self.tiles["settings"].pack(side="left")

        self.cut = App(root, parent=self.pages["cut"], host=self)
        self.download = Downloader(root, parent=self.pages["download"], host=self)
        self.effects = finder.Finder(root, parent=self._build_settings(self.pages["settings"], family, unit), host=self)
        self.chapters = CapMarker(root, self.pages["chapters"], self)
        self.ramp = Ramp(root, self.pages["ramp"], self)
        self.gallery = Gallery(root, self.pages["gallery"], self)
        self.color = Color(root, self.pages["color"], self)
        self.effects._rebuild_items()   # presets da Galeria entram no buscador e nos atalhos
        # largura: a da tela mais larga, não mais os 720 px fixos de quando havia sete abas com nome
        root.update_idletasks()
        # (a Galeria e o aviso de conexão do Autocut só crescem depois de abertos: 610 é o que eles pedem)
        self.min_w = max([p.winfo_reqwidth() + 2 for p in self.pages.values()] + [int(610 * k)])
        root.geometry(f"{self.min_w}x{h}")
        root.minsize(self.min_w, min(int(720 * k), root.winfo_screenheight() - 80))
        self._migrate_startup()

        self.current = None
        self.show(self.state.get("tab", "cut"))
        root.protocol("WM_DELETE_WINDOW", self.hide)
        self.tray = tray.Tray(os.path.join(ASSETS, "icon.ico"), f"Jrector {VERSION} · por Jhsperandio",
                              lambda: root.after(0, self.show_window), [
            ("Abrir o Jrector", lambda: root.after(0, self.show_window)),
            None,
            ("Autocut", lambda: root.after(0, lambda: self.show_window("cut"))),
            ("Downloader", lambda: root.after(0, lambda: self.show_window("download"))),
            ("Finder", lambda: root.after(0, lambda: self.show_window("effects"))),
            ("CapMarker", lambda: root.after(0, lambda: self.show_window("chapters"))),
            ("SpeedRamp", lambda: root.after(0, lambda: self.show_window("ramp"))),
            ("Galeria", lambda: root.after(0, lambda: self.show_window("gallery"))),
            ("Color", lambda: root.after(0, lambda: self.show_window("color"))),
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
        self.root.geometry(f"{max(self.min_w, w + e.x_root - x)}x{max(720, h + e.y_root - y)}")

    def _build_settings(self, page, family, unit):
        """A engrenagem: atalhos para o resto das configurações e ferramentas, e o Finder embaixo (atalho do buscador
        e teclas de efeito/preset). Devolve a moldura onde o Finder se monta."""
        row = tk.Frame(page, bg=BG)
        row.pack(fill="x", padx=20, pady=(14, 0))
        for glyph, tip, cmd in (("", "Idioma, tema e tamanho", lambda: SettingsDialog(self)),
                                ("", "Pasta de dados", lambda: DataDirDialog(self)),
                                ("", "Procurar atualizações", lambda: self.check_updates(manual=True)),
                                ("", "Galeria de presets", lambda: self.show("gallery")),
                                ("", "CapMarker", lambda: self.show("chapters"))):
            IconTile(row, glyph, tip, cmd, BG, family, unit).pack(side="left", padx=(0, int(6 * unit)))
        holder = tk.Frame(page, bg=BG)
        holder.pack(fill="both", expand=True)
        return holder

    def show(self, key):
        if key == "effects":   # a aba Finder de antes agora é a engrenagem
            key = "settings"
        if key not in self.pages:
            key = "cut"
        if key == self.current:
            return
        for page in self.pages.values():
            page.pack_forget()
        lit = key if key in self.tiles else "settings"   # Galeria e CapMarker abrem pela engrenagem
        for k, tile in self.tiles.items():
            tile.set_on(k == lit)
        self.pages[key].pack(fill="both", expand=True)
        self.current = key
        self.state["tab"] = key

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
        for part in (self.cut, self.download, self.chapters, self.ramp, self.gallery):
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
