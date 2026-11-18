"""Atalhos de efeito do Finder: escuta o teclado e só age quando o Premiere está em primeiro plano.

Usa um gancho de teclado de baixo nível (WH_KEYBOARD_LL): quando a combinação bate com um atalho e a janela
da frente é o editor daquele atalho (Premiere ou DaVinci), a tecla é "engolida" e o efeito é aplicado; em qualquer outro programa a tecla passa
normalmente (o F3 continua funcionando no navegador, por exemplo).
"""
import ctypes
import glob
import os
import threading
import xml.etree.ElementTree as ET
from ctypes import wintypes

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

WH_KEYBOARD_LL, WM_KEYDOWN, WM_SYSKEYDOWN = 13, 0x0100, 0x0104
LLKHF_INJECTED = 0x10
MOD_ALT, MOD_CTRL, MOD_SHIFT, MOD_WIN = 0x1, 0x2, 0x4, 0x8
MODIFIER_VKS = {0x10, 0x11, 0x12, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5}

LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
user32.SetWindowsHookExW.restype = ctypes.c_void_p
user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.CallNextHookEx.restype = LRESULT
kernel32.GetModuleHandleW.restype = wintypes.HMODULE


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_void_p)]


def current_mods():
    mods = 0
    for vk, mod in ((0x11, MOD_CTRL), (0x12, MOD_ALT), (0x10, MOD_SHIFT), (0x5B, MOD_WIN), (0x5C, MOD_WIN)):
        if user32.GetAsyncKeyState(vk) & 0x8000:
            mods |= mod
    return mods


DV_KINDS = ("dvfx", "dvtrans", "dvatrans", "drx", "dvsave")   # itens do Finder que são do DaVinci
FC_KINDS = ("fcfx", "fcafx", "fcvtrans", "fcatrans", "fcpreset", "fclook")   # itens do Finder que são do FilmCraft


def host_of(kind):
    """editor de um item do Finder: "resolve", "filmcraft", "premiere" (ou None para a Galeria, que vale nos três)"""
    if kind == "lib":
        return None
    return "resolve" if kind in DV_KINDS else "filmcraft" if kind in FC_KINDS else "premiere"


def front_editor():
    """"premiere", "resolve", "filmcraft" ou None, conforme a janela que está na frente."""
    hwnd = user32.GetForegroundWindow()
    buf = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, buf, 256)
    if buf.value.startswith("Adobe Premiere"):
        return "premiere"
    if buf.value.startswith("DaVinci Resolve"):
        return "resolve"
    if buf.value.startswith("FilmCraft"):
        return "filmcraft"
    return None


def premiere_in_front():
    return front_editor() == "premiere"


def editor_for(binding):
    """editor em que o atalho vale; None = qualquer um (presets da Galeria funcionam nos dois)"""
    return host_of(str(binding.get("kind", "")))


class KeyHook(threading.Thread):
    """bindings: {(mods, vk): qualquer coisa}; on_fire(binding) é chamado (em outra thread) ao apertar."""

    def __init__(self, on_fire):
        super().__init__(daemon=True)
        self.bindings = {}
        self.on_fire = on_fire
        self.enabled = True
        self.should_fire = None   # opcional: should_fire(binding) -> False deixa a tecla passar (ex.: sem imagem)
        self._proc = HOOKPROC(self._callback)   # guarda a referência: se o Python coletar, o Windows trava a tecla
        self._hook = None

    def set_bindings(self, bindings):
        self.bindings = dict(bindings)

    def _callback(self, code, wparam, lparam):
        try:
            if code == 0 and wparam in (WM_KEYDOWN, WM_SYSKEYDOWN) and self.enabled and self.bindings:
                kb = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                if not kb.flags & LLKHF_INJECTED and kb.vkCode not in MODIFIER_VKS:
                    binding = self.bindings.get((current_mods(), kb.vkCode))
                    # só age com o editor do atalho na frente (efeito do DaVinci só no DaVinci, e vice-versa)
                    front = front_editor()
                    want = editor_for(binding) if binding is not None else None
                    if binding is not None and front and (want is None or front == want) and                             (self.should_fire is None or self.should_fire(binding)):
                        self.on_fire(binding)
                        return 1   # engole a tecla: o Premiere não recebe
        except Exception:  # noqa: BLE001 - erro aqui não pode travar o teclado do usuário
            pass
        return user32.CallNextHookEx(None, code, wparam, lparam)

    def run(self):
        self._hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, kernel32.GetModuleHandleW(None), 0)
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))


def premiere_shortcuts():
    """{(mods, vk): "comando"} lido do arquivo de atalhos (.kys) mais recente do Premiere."""
    docs = os.path.join(os.path.expanduser("~"), "Documents", "Adobe", "Premiere Pro")
    files = glob.glob(os.path.join(docs, "*", "Profile-*", "Win", "*.kys"))
    if not files:
        return {}
    out = {}
    try:
        root = ET.parse(max(files, key=os.path.getmtime)).getroot()
    except (OSError, ET.ParseError):
        return {}
    for item in root.iter():
        vk_text = item.findtext("virtualkey")
        if not vk_text:
            continue
        try:
            vk = int(vk_text) & 0xFFFF
        except ValueError:
            continue
        mods = ((MOD_CTRL if item.findtext("modifier.ctrl") == "true" else 0)
                | (MOD_ALT if item.findtext("modifier.alt") == "true" else 0)
                | (MOD_SHIFT if item.findtext("modifier.shift") == "true" else 0))
        out.setdefault((mods, vk), item.findtext("commandname") or "")
    return out


def pretty_command(cmd):
    """"cmd.timeline.razor" -> "timeline razor" (nome legível o bastante para o aviso)."""
    return cmd.replace("cmd.", "").replace(".", " ")
