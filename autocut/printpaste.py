"""Jrector · colar print: com uma imagem na área de transferência (print do Windows, Win+Shift+S, Ctrl+C numa
imagem), Ctrl+V no Premiere, no DaVinci ou no FilmCraft põe a imagem na timeline, no cursor, numa trilha livre.

O gancho de teclado só engole o Ctrl+V quando o editor está na frente, a área de transferência tem uma imagem e
essa imagem ainda não foi usada. Cada print é colado uma vez; Ctrl+C/Ctrl+X dentro do editor também "gasta" o print
que estava copiado (o editor guarda os clipes copiados por conta própria e a imagem continua na área de
transferência do Windows: sem isso, o Ctrl+V seguinte colava o print em vez dos clipes). O print é
salvo como PNG em Imagens\\Jrector Prints e entra no projeto na pasta "Prints" da Galeria. No Premiere a imagem é
escalada para caber inteira no quadro da sequência.
"""
import ctypes
import json
import os
import threading
import time
from ctypes import wintypes

from . import keybinds, paths

CONFIG_FILE = os.path.join(paths.DATA_DIR, "printpaste.json")
OUT_DIR = os.path.join(os.path.expanduser("~"), "Pictures", "Jrector Prints")
CATEGORY = "Prints"
VK_V, VK_C, VK_X = 0x56, 0x43, 0x58
CF_DIB, CF_DIBV5 = 8, 17

user32 = ctypes.windll.user32
user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
CF_PNG = user32.RegisterClipboardFormatW("PNG")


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
            json.dump(data, fh, indent=2)
    except OSError:
        pass


def clipboard_has_image():
    return any(user32.IsClipboardFormatAvailable(f) for f in (CF_DIB, CF_DIBV5, CF_PNG) if f)


class PrintPaste:
    def __init__(self, host):
        self.host, self.root = host, host.root
        self.cfg = load_config()
        self.on = bool(self.cfg.get("on", True))
        self._last = None   # (número da área de transferência, arquivo salvo): o mesmo print não vira outro PNG
        self._busy = False
        # número da área de transferência já usado (colado ou "gasto" por um Ctrl+C no editor). Começa com o de agora:
        # um print que já estava copiado antes de o Jrector abrir não sequestra o primeiro Ctrl+V
        self._used = user32.GetClipboardSequenceNumber()
        self.hook = keybinds.KeyHook(lambda b: self.root.after(0, self.paste))
        # "lib": vale nos três editores. Ctrl+C / Ctrl+X nunca são engolidos: só marcam o print como gasto
        self.hook.set_bindings({(keybinds.MOD_CTRL, VK_V): {"kind": "lib", "act": "paste"},
                                (keybinds.MOD_CTRL, VK_C): {"kind": "lib", "act": "copy"},
                                (keybinds.MOD_CTRL, VK_X): {"kind": "lib", "act": "copy"}})
        self.hook.enabled = self.on
        self.hook.should_fire = self._should_fire
        self.hook.start()

    def _should_fire(self, binding):
        seq = user32.GetClipboardSequenceNumber()
        if binding.get("act") == "copy":   # copiou no editor: o Ctrl+V seguinte é dele
            self._used = seq
            return False
        return self.on and seq != self._used and clipboard_has_image()

    def set_on(self, on):
        self.on = bool(on)
        self.hook.enabled = self.on
        self.cfg["on"] = self.on
        save_config(self.cfg)

    # ---------- print -> arquivo ----------
    def _save_clipboard(self):
        seq = user32.GetClipboardSequenceNumber()
        if self._last and self._last[0] == seq and os.path.isfile(self._last[1]):
            return self._last[1], None
        from PIL import ImageGrab   # só aqui: o Pillow demora para carregar
        img = ImageGrab.grabclipboard()
        if img is None or isinstance(img, list):
            return None, None
        os.makedirs(OUT_DIR, exist_ok=True)
        path = os.path.join(OUT_DIR, time.strftime("print_%Y-%m-%d_%H-%M-%S.png"))
        img.save(path)
        self._last = (seq, path)
        return path, img.size

    # ---------- arquivo -> timeline ----------
    def paste(self):
        if self._busy:
            return
        cut = self.host.cut
        state = getattr(cut, "link_state", None) or {}
        app = state.get("app")
        if not app:
            return self._toast("Abra o Premiere, o DaVinci ou o FilmCraft com o Jrector conectado para colar o print.",
                               False)
        try:
            path, size = self._save_clipboard()
        except OSError as e:
            return self._toast(f"Não deu para salvar o print: {e}", False)
        if not path:
            return
        self._used = user32.GetClipboardSequenceNumber()   # cada print entra uma vez só
        name = os.path.splitext(os.path.basename(path))[0]
        self._busy = True

        def finish(res):
            def done():
                self._busy = False
                ok = bool(res.get("ok"))
                self._toast("Print colado na timeline" if ok else (res.get("error") or "O print não entrou."), ok)
            self.root.after(0, done)

        if app == "resolve":
            cut._resolve_jobs.put((lambda: cut.resolve.dv_insert_media(path, False, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0,
                                                                       0.0, CATEGORY), finish))
            return
        if app == "filmcraft":
            threading.Thread(target=lambda: finish(cut.filmcraft.insert_media(path, False, 0.0, 0.0, 0.0, 0.0, 1.0,
                                                                              0.0, 0.0)), daemon=True).start()
            return

        def premiere():
            scale = 1.0
            if size is None:
                try:
                    from PIL import Image
                    with Image.open(path) as im:
                        size_ = im.size
                except OSError:
                    size_ = None
            else:
                size_ = size
            # tamanho da sequência ativa (o caminho "mogrt" do autocutLibInfo devolve o da sequência aberta)
            info = cut.premiere.request({"cmd": "call", "fn": "autocutLibInfo",
                                         "job": {"kind": "mogrt", "path": path}}, timeout=30)
            if size_ and info.get("ok") and info.get("width") and info.get("height"):
                scale = min(float(info["width"]) / size_[0], float(info["height"]) / size_[1])
            job = {"path": path, "name": name, "key": name, "category": CATEGORY, "where": "cursor", "start": 0.0,
                   "end": 0.0, "gain": 0.0, "anchor": 0.0, "scale": scale, "time": 1.0, "dx": 0.0, "dy": 0.0,
                   "kind": "media", "audio": False}
            finish(cut.premiere.request({"cmd": "call", "fn": "autocutLibInsert", "job": job}, timeout=120))
        threading.Thread(target=premiere, daemon=True).start()

    def _toast(self, text, ok):
        from .app import ACCENT, CUT_FG
        try:
            self.host.effects.toast(text, ACCENT if ok else CUT_FG)
        except Exception:  # noqa: BLE001 - aviso é só aviso
            pass
