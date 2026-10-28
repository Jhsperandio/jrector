"""Instalador do Jrector (Autocut, Downloader e Finder num programa só; sem precisar de administrador).

O pacote (payload.zip) vem dentro do Setup.exe com as pastas:
  jrector/    Jrector.exe + _internal
  ffmpeg/  ffmpeg.exe + ffprobe.exe
  node/    node.exe   (o Downloader usa para ler o YouTube)
"""
import os
import shutil
import subprocess
import sys
import threading
import tkinter as tk
import winreg
import zipfile
from tkinter import filedialog, messagebox

from . import paths
from .app import ASSETS, BG, BORDER, CARD, FIELD, FONT, MARGIN_FG, MUTED, PANEL, TEXT, RoundFrame, Toggle, make_button
from .downloader import ProgressBar

from .version import VERSION
APP_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Jrector"
DEFAULT_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Programs", "Jrector")
APPDATA = os.environ.get("APPDATA", "")
PROGRAMS = os.path.join(APPDATA, r"Microsoft\Windows\Start Menu\Programs")
STARTUP = os.path.join(PROGRAMS, "Startup")
DESKTOP = os.path.join(os.path.expanduser("~"), "Desktop")
CEP_EXT = os.path.join(APPDATA, r"Adobe\CEP\extensions\JrectorLink")
EXE = "Jrector.exe"
FUNCTIONS = [("Autocut", "corte automático de silêncios, repetições e falhas, direto na timeline"),
             ("Downloader", "baixa vídeos do YouTube direto para a pasta do projeto no Premiere ou no DaVinci"),
             ("Finder", "busca e aplica efeitos, transições, presets e grades por atalho de teclado"),
             ("CapMarker", "marca os capítulos da timeline, sozinho ou batendo com a copy"),
             ("SpeedRamp", "curvas de animação (estilo Easify) aplicadas nos keyframes"),
             ("Galeria", "presets em pastas do computador (zoom, transição, SFX, MOGRT) inseridos por atalho")]


def payload_path():
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "payload.zip")


def payload_size_mb():
    try:
        with zipfile.ZipFile(payload_path()) as z:
            return sum(i.file_size for i in z.infolist()) / 1e6
    except (OSError, zipfile.BadZipFile):
        return 0


def make_shortcut(lnk, target, icon, description, args=""):
    os.makedirs(os.path.dirname(lnk), exist_ok=True)
    script = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');"
              f"$s.TargetPath='{target}';$s.Arguments='{args}';$s.WorkingDirectory='{os.path.dirname(target)}';"
              f"$s.IconLocation='{icon},0';$s.Description='{description}';$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", script], creationflags=0x08000000)


def running_apps():
    out = subprocess.run(["tasklist", "/NH", "/FO", "CSV"], capture_output=True, text=True,
                         creationflags=0x08000000).stdout
    return [name[:-4] for name in (EXE,) if f'"{name}"' in out]


UNINSTALL_PS1 = r'''# Desinstalador do Jrector
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
Get-Process -Name "Jrector" -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Milliseconds 800
$desk = [Environment]::GetFolderPath("Desktop")
Remove-Item "$desk\Jrector.lnk" -Force -ErrorAction SilentlyContinue
Remove-Item "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup\Jrector.lnk" -Force -ErrorAction SilentlyContinue
Remove-Item "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Jrector.lnk" -Force -ErrorAction SilentlyContinue
Remove-Item "$env:APPDATA\Adobe\CEP\extensions\JrectorLink" -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Jrector" -Recurse -Force -ErrorAction SilentlyContinue
# a pasta de dados (e a escolha dela, em HKCU:\Software\Jrector) fica: reinstalando, tudo volta como estava
$data = (Get-ItemProperty "HKCU:\Software\Jrector" -ErrorAction SilentlyContinue).DataDir
if (-not $data) { $data = "$env:APPDATA\Jrector" }
Add-Type -AssemblyName PresentationFramework
[System.Windows.MessageBox]::Show("Jrector removido. Suas configurações em $data foram mantidas.", "Jrector") | Out-Null
# apaga a pasta do programa depois que este script terminar
Start-Process cmd -ArgumentList "/c timeout /t 2 /nobreak >nul & rmdir /s /q `"$dir`"" -WindowStyle Hidden
'''


def install(target, desktop, startup, progress, status, register=True, data_dir=None):
    """Extrai o pacote e registra tudo. progress(0–1), status(texto). register=False só extrai (teste).

    data_dir: pasta de dados escolhida (None mantém a atual); os dados que já existem vão junto para ela.
    """
    os.makedirs(target, exist_ok=True)
    shutil.rmtree(os.path.join(target, "_internal"), ignore_errors=True)   # instala por cima da versão antiga
    with zipfile.ZipFile(payload_path()) as z:
        members = [m for m in z.infolist() if not m.is_dir()]
        total = sum(m.file_size for m in members) or 1
        done = 0
        for m in members:
            name = m.filename[len("jrector/"):] if m.filename.startswith("jrector/") else m.filename
            dest = os.path.join(target, *name.split("/"))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            status(f"Copiando {os.path.basename(dest)}…")
            with z.open(m) as src, open(dest, "wb") as out:
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    out.write(chunk)
                    done += len(chunk)
                    progress(min(0.95, done / total * 0.95))

    if not register:
        progress(1.0)
        return
    if data_dir and not paths.same(data_dir, paths.DATA_DIR):
        status("Movendo suas configurações e modelos…")
        paths.move(paths.DATA_DIR, data_dir)

    status("Instalando a extensão do Premiere…")
    ext_src = os.path.join(target, "_internal", "autocut", "assets", "premiere_ext")
    if os.path.isdir(ext_src):
        shutil.rmtree(CEP_EXT, ignore_errors=True)
        shutil.copytree(ext_src, CEP_EXT)

    status("Criando atalhos…")
    exe = os.path.join(target, EXE)
    icon = os.path.join(target, "_internal", "autocut", "assets", "icon.ico")
    make_shortcut(os.path.join(PROGRAMS, "Jrector.lnk"), exe, icon, "Jrector")
    if desktop:
        make_shortcut(os.path.join(DESKTOP, "Jrector.lnk"), exe, icon, "Jrector")
    if startup:   # abre escondido, direto nos ícones ocultos
        make_shortcut(os.path.join(STARTUP, "Jrector.lnk"), exe, icon, "Jrector", args="--background")
    progress(0.97)

    status("Registrando no Windows…")
    uninstaller = os.path.join(target, "Desinstalar Jrector.ps1")
    with open(uninstaller, "w", encoding="utf-8-sig") as fh:
        fh.write(UNINSTALL_PS1)
    size_kb = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(target) for f in fs) // 1024
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, APP_KEY) as key:
        for name, value in (("DisplayName", "Jrector"), ("DisplayVersion", VERSION), ("Publisher", "Jhsperandio"),
                            ("InstallLocation", target), ("DisplayIcon", icon),
                            ("UninstallString", f'powershell -NoProfile -ExecutionPolicy Bypass -File "{uninstaller}"')):
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
        winreg.SetValueEx(key, "EstimatedSize", 0, winreg.REG_DWORD, int(size_kb))
        winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)
    progress(1.0)


class Setup:
    def __init__(self, root):
        self.root = root
        root.title("Instalar Jrector")
        root.configure(bg=BG)
        root.resizable(False, False)
        try:
            root.iconbitmap(default=os.path.join(ASSETS, "icon.ico"))
        except tk.TclError:
            pass
        self.target = tk.StringVar(value=DEFAULT_DIR)
        self.data = tk.StringVar(value=paths.DATA_DIR)
        self.desktop = tk.BooleanVar(value=True)
        self.startup = tk.BooleanVar(value=True)
        # zoom do Windows (125% / 150%): fontes maiores, então a janela e as quebras de linha crescem junto
        self.k = max(1.0, root.winfo_fpixels("1i") / 96)
        self._build()
        root.geometry(f"{int(560 * self.k)}x620")
        # os painéis arredondados só sabem a altura depois de desenhados: mede de novo logo depois de abrir
        root.after(60, self._fit_window)
        root.after(250, self._fit_window)

    def _fit_window(self):
        r = self.root
        r.update_idletasks()
        others = sum(w.winfo_reqheight() for w in r.pack_slaves() if w is not self.body)
        need = others + self.body.inner.winfo_reqheight() + 2 * 16 + 14 + 2 * 16 + 24
        r.geometry(f"{int(560 * self.k)}x{min(max(620, need), r.winfo_screenheight() - 80)}")

    def _build(self):
        r = self.root
        head = tk.Frame(r, bg=BG)
        head.pack(fill="x", padx=24, pady=(22, 4))
        try:
            self.logo = tk.PhotoImage(file=os.path.join(ASSETS, "logo_40.png"))
            tk.Label(head, image=self.logo, bg=BG).pack(side="left", padx=(0, 10))
        except tk.TclError:
            pass
        tk.Label(head, text="Instalar Jrector", bg=BG, fg=TEXT, font=(FONT, 18, "bold")).pack(side="left")
        tk.Label(r, text=f"Versão {VERSION} · criado por Jhsperandio", bg=BG, fg=MUTED, font=(FONT, 9)).pack(anchor="w", padx=24)

        # o rodapé (botões) é reservado antes do resto: nunca fica espremido, qualquer que seja o zoom do Windows
        foot = tk.Frame(r, bg=BG)
        foot.pack(side="bottom", fill="x", padx=24, pady=16)
        self.body = RoundFrame(r, PANEL, radius=16, padx=18, pady=16)
        self.body.pack(fill="both", expand=True, padx=24, pady=(14, 0))
        f = self.body.inner

        tk.Label(f, text="UM PROGRAMA, SEIS FUNÇÕES (EM ABAS)", bg=PANEL, fg=MUTED,
                 font=(FONT, 9, "bold")).pack(anchor="w")
        card = RoundFrame(f, CARD, radius=12, padx=12, pady=10)
        card.pack(fill="x", pady=(6, 0))
        for name, text in FUNCTIONS:
            row = tk.Frame(card.inner, bg=CARD)
            row.pack(fill="x", pady=2)
            tk.Label(row, text=name, bg=CARD, fg=TEXT, font=(FONT, 10, "bold"), width=11, anchor="w").pack(side="left")
            tk.Label(row, text=text, bg=CARD, fg=MUTED, font=(FONT, 9), anchor="w", justify="left",
                     wraplength=int(350 * self.k)).pack(side="left", fill="x")
        size = payload_size_mb()
        tk.Label(card.inner, text=f"Espaço necessário: cerca de {size / 1000:.1f} GB" if size >= 1000 else
                 f"Espaço necessário: cerca de {size:.0f} MB", bg=CARD, fg=MUTED, font=(FONT, 9),
                 anchor="w").pack(fill="x", pady=(6, 0))

        for title, var, pick in (("PASTA DE INSTALAÇÃO", self.target, self.pick),
                                 ("PASTA DE DADOS (CONFIGURAÇÕES E MODELOS)", self.data, self.pick_data)):
            tk.Label(f, text=title, bg=PANEL, fg=MUTED, font=(FONT, 9, "bold")).pack(anchor="w", pady=(16, 4))
            row = tk.Frame(f, bg=PANEL)
            row.pack(fill="x")
            pbox = RoundFrame(row, FIELD, radius=10, padx=8, pady=4, outline=BORDER)
            pbox.pack(side="left", fill="x", expand=True)
            tk.Label(pbox.inner, textvariable=var, bg=FIELD, fg=TEXT, font=(FONT, 9), anchor="w").pack(fill="x", pady=2)
            make_button(row, "Procurar…", pick, small=True).pack(side="left", padx=(6, 0))
        for var, text in ((self.desktop, "Criar atalho na Área de Trabalho"),
                          (self.startup, "Iniciar com o Windows (fica nos ícones ocultos, perto do relógio)")):
            t = tk.Frame(f, bg=PANEL)
            t.pack(fill="x", pady=(12, 0))
            Toggle(t, var, PANEL).pack(side="left")
            tk.Label(t, text=text, bg=PANEL, fg=TEXT, font=(FONT, 10)).pack(side="left", padx=8)
        tk.Label(f, text="Funciona com o Premiere e com o DaVinci Resolve. Também instala a extensão Jrector Link no Premiere (reinicie o Premiere depois).",
                 bg=PANEL, fg=MUTED, font=(FONT, 9), anchor="w", justify="left", wraplength=int(455 * self.k)).pack(fill="x", pady=(12, 0))

        self.bar = ProgressBar(f, PANEL)
        self.status = tk.Label(f, text="", bg=PANEL, fg=MUTED, font=(FONT, 9), anchor="w")

        self.btn = make_button(foot, "Instalar", self.start, primary=True)
        self.btn.pack(side="right")
        self.btn_cancel = make_button(foot, "Cancelar", self.root.destroy)
        self.btn_cancel.pack(side="right", padx=8)

    def pick(self):
        d = filedialog.askdirectory(title="Pasta de instalação", initialdir=os.path.dirname(self.target.get()))
        if d:
            self.target.set(os.path.join(os.path.normpath(d), "Jrector")
                            if os.path.basename(d).lower() != "jrector" else os.path.normpath(d))

    def pick_data(self):
        d = filedialog.askdirectory(title="Pasta de dados", initialdir=os.path.dirname(self.data.get()))
        if d:
            self.data.set(paths.suggest(d))

    def start(self):
        running = running_apps()
        if running:
            messagebox.showinfo("Instalar Jrector", "Feche " + " e ".join(running) + " antes de instalar "
                                "(se estiver nos ícones ocultos: botão direito no ícone > Sair).")
            return
        target = self.target.get()
        if len(target) > 120:
            messagebox.showwarning("Instalar Jrector", "Escolha uma pasta com caminho mais curto.")
            return
        data = self.data.get()
        why = paths.problem(data, paths.DATA_DIR, target)
        if why:
            messagebox.showwarning("Instalar Jrector", "Pasta de dados: " + why)
            return
        self.btn.set_enabled(False)
        self.btn_cancel.set_enabled(False)
        self.bar.pack(fill="x", pady=(16, 4))
        self.status.pack(fill="x")

        def work():
            try:
                install(target, self.desktop.get(), self.startup.get(),
                        progress=lambda v: self.root.after(0, lambda: self.bar.set(v)),
                        status=lambda s: self.root.after(0, lambda: self.status.config(text=s)), data_dir=data)
                self.root.after(0, lambda: self.finished(target))
            except Exception as e:  # noqa: BLE001
                msg = str(e)
                self.root.after(0, lambda: self.failed(msg))

        threading.Thread(target=work, daemon=True).start()

    def failed(self, msg):
        self.btn.set_enabled(True)
        self.btn_cancel.set_enabled(True)
        self.status.config(text="A instalação falhou.")
        messagebox.showerror("Instalar Jrector", f"Não foi possível instalar: {msg}")

    def finished(self, target):
        for child in self.body.inner.winfo_children():
            child.destroy()
        f = self.body.inner
        tk.Label(f, text="✓", bg=PANEL, fg=MARGIN_FG, font=(FONT, 34, "bold")).pack(pady=(30, 0))
        tk.Label(f, text="Instalação concluída", bg=PANEL, fg=TEXT, font=(FONT, 15, "bold")).pack()
        tk.Label(f, text="O Jrector está pronto. O atalho está no Menu Iniciar" +
                         (" e na Área de Trabalho." if self.desktop.get() else ".") +
                         "\nFechar a janela deixa ele rodando nos ícones ocultos, perto do relógio.",
                 bg=PANEL, fg=MUTED, font=(FONT, 10), wraplength=int(440 * self.k), justify="center").pack(pady=(6, 0))
        tk.Label(f, text="Jrector · criado por Jhsperandio", bg=PANEL, fg=TEXT, font=(FONT, 9, "bold")).pack(pady=(10, 0))
        tk.Label(f, text="Se o Premiere estiver aberto, reinicie ele para conectar.\n"
                         "No DaVinci: Preferências > Sistema > Geral > Script externo: Local.",
                 bg=PANEL, fg=MUTED, font=(FONT, 9), justify="center").pack(pady=(14, 0))
        for child in self.btn.master.winfo_children():
            child.destroy()
        foot = self.btn.master
        make_button(foot, "Fechar", self.root.destroy).pack(side="right")
        exe = os.path.join(target, EXE)
        make_button(foot, "Abrir o Jrector", lambda: (subprocess.Popen([exe], cwd=target), self.root.destroy()),
                    primary=True).pack(side="right", padx=(0, 8))


class Updating:
    """Modo atualização (aberto pelo próprio Jrector): espera ele fechar, instala por cima e abre de novo."""

    def __init__(self, root, target, pid):
        self.root, self.target, self.pid = root, target, pid
        root.title("Atualizando o Jrector")
        root.configure(bg=BG)
        root.resizable(False, False)
        try:
            root.iconbitmap(default=os.path.join(ASSETS, "icon.ico"))
        except tk.TclError:
            pass
        k = max(1.0, root.winfo_fpixels("1i") / 96)
        root.geometry(f"{int(420 * k)}x{int(150 * k)}")
        f = tk.Frame(root, bg=BG)
        f.pack(fill="both", expand=True, padx=22, pady=18)
        tk.Label(f, text=f"Atualizando o Jrector para a versão {VERSION}", bg=BG, fg=TEXT,
                 font=(FONT, 12, "bold"), anchor="w").pack(fill="x")
        self.status = tk.Label(f, text="Esperando o Jrector fechar…", bg=BG, fg=MUTED, font=(FONT, 9), anchor="w")
        self.status.pack(fill="x", pady=(8, 6))
        self.bar = ProgressBar(f, BG)
        self.bar.pack(fill="x")
        threading.Thread(target=self.work, daemon=True).start()

    def _wait_closed(self):
        import ctypes
        import time
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x00100000, False, int(self.pid or 0))   # SYNCHRONIZE
        if h:
            k32.WaitForSingleObject(h, 20000)
            k32.CloseHandle(h)
        for _ in range(20):   # algum Jrector ainda aberto (outra janela, travado): fecha
            if EXE[:-4] not in running_apps():
                return
            subprocess.run(["taskkill", "/IM", EXE, "/F"], capture_output=True, creationflags=0x08000000)
            time.sleep(0.5)

    def work(self):
        def ui(fn):
            self.root.after(0, fn)
        try:
            self._wait_closed()
            install(self.target, os.path.exists(os.path.join(DESKTOP, "Jrector.lnk")),
                    os.path.exists(os.path.join(STARTUP, "Jrector.lnk")),
                    progress=lambda v: ui(lambda: self.bar.set(v)),
                    status=lambda s: ui(lambda: self.status.config(text=s)))
            subprocess.Popen([os.path.join(self.target, EXE)], cwd=self.target)
            ui(self.root.destroy)
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            ui(lambda: (messagebox.showerror("Atualizando o Jrector", f"Não foi possível atualizar: {msg}\n\n"
                                                                   "Rode o instalador de novo manualmente."),
                        self.root.destroy()))


def installed_dir():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APP_KEY) as key:
            return winreg.QueryValueEx(key, "InstallLocation")[0]
    except OSError:
        return DEFAULT_DIR


def main():
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    if "--update" in sys.argv:   # Jrector-Setup.exe --update <pasta> <pid do Jrector>
        args = sys.argv[sys.argv.index("--update") + 1:]
        target = args[0] if args and args[0] else installed_dir()
        pid = args[1] if len(args) > 1 else 0
        try:
            import pyi_splash
            pyi_splash.close()
        except ImportError:
            pass
        root = tk.Tk()
        Updating(root, target, pid)
        root.mainloop()
        return
    try:  # fecha a tela de abertura do PyInstaller, se houver
        import pyi_splash
        pyi_splash.close()
    except ImportError:
        pass
    root = tk.Tk()
    Setup(root)
    root.mainloop()
