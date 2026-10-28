"""Preenche a janela de arquivo (Abrir) que outro programa abrir: o Color usa para pôr o LUT no Procurar… do Lumetri.

O script do Premiere não carrega um LUT no Lumetri e o Premiere não guarda o efeito copiado na área de transferência do
Windows, então o LUT entra pelo Procurar… do próprio Premiere. Essa janela é a padrão do Windows: depois do Copiar cor,
o Jrector espera ela abrir no Premiere, escreve o caminho do LUT no campo do nome do arquivo e clica em Abrir.
"""
import ctypes
import ctypes.wintypes as w
import os
import threading
import time

u32 = ctypes.windll.user32
k32 = ctypes.windll.kernel32
u32.FindWindowExW.restype = w.HWND
u32.FindWindowExW.argtypes = [w.HWND, w.HWND, w.LPCWSTR, w.LPCWSTR]
u32.GetDlgItem.restype = w.HWND
u32.GetDlgItem.argtypes = [w.HWND, ctypes.c_int]
u32.SendMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
u32.SendMessageW.restype = w.LPARAM
u32.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
k32.OpenProcess.restype = w.HANDLE
k32.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
k32.CloseHandle.argtypes = [w.HANDLE]

WM_SETTEXT, WM_GETTEXT, BM_CLICK = 0x000C, 0x000D, 0x00F5
ID_FILENAME, ID_OPEN = 1148, 1   # campo "Nome:" (ComboBoxEx32) e botão Abrir da janela padrão do Windows
ENUM_PROC = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)


def _exe(hwnd):
    pid = w.DWORD()
    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = k32.OpenProcess(0x1000, False, pid.value)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf, size = ctypes.create_unicode_buffer(1024), w.DWORD(1024)
        if not k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return ""
        return os.path.basename(buf.value).lower()
    finally:
        k32.CloseHandle(h)


def _class(hwnd):
    buf = ctypes.create_unicode_buffer(64)
    u32.GetClassNameW(hwnd, buf, 64)
    return buf.value


def _name_edit(dlg):
    """o Edit do campo do nome do arquivo (dentro do ComboBoxEx32 de ID 1148), ou None se não for uma janela Abrir"""
    combo = u32.GetDlgItem(dlg, ID_FILENAME)
    if not combo:
        return None
    inner = u32.FindWindowExW(combo, None, "ComboBox", None) or combo
    return u32.FindWindowExW(inner, None, "Edit", None)


def open_dialogs(exe):
    """janelas Abrir/Salvar (#32770 com o campo do nome) visíveis do programa exe"""
    found = []

    def each(hwnd, _):
        if u32.IsWindowVisible(hwnd) and _class(hwnd) == "#32770" and _exe(hwnd) == exe and _name_edit(hwnd):
            found.append(hwnd)
        return True
    u32.EnumWindows(ENUM_PROC(each), 0)
    return found


def fill(dlg, path):
    """escreve path no nome do arquivo e clica em Abrir"""
    edit = _name_edit(dlg)
    if not edit:
        return False
    text = ctypes.create_unicode_buffer(path)   # guardado numa variável: o ponteiro precisa viver durante o envio
    u32.SendMessageW(edit, WM_SETTEXT, 0, ctypes.cast(text, ctypes.c_void_p).value)
    # GetWindowText não lê o texto de um campo de outro programa: WM_GETTEXT lê
    buf = ctypes.create_unicode_buffer(len(path) + 2)
    u32.SendMessageW(edit, WM_GETTEXT, len(path) + 2, ctypes.cast(buf, ctypes.c_void_p).value)
    if buf.value != path:
        return False
    ok = u32.GetDlgItem(dlg, ID_OPEN)
    if not ok:
        return False
    u32.PostMessageW(ok, BM_CLICK, 0, 0)
    return True


class Filler:
    """Espera (até timeout segundos) uma janela Abrir nova do programa exe e a preenche com path, uma vez.
    Janelas que já estavam abertas quando começou são ignoradas; start() de novo troca o caminho."""

    def __init__(self, exe="adobe premiere pro.exe"):
        self.exe = exe
        self._job = None
        self._lock = threading.Lock()

    def start(self, path, timeout=180, done=None):
        with self._lock:
            self._job = job = {"path": path, "end": time.monotonic() + timeout, "done": done,
                               "seen": set(open_dialogs(self.exe))}
        threading.Thread(target=self._watch, args=(job,), daemon=True).start()

    def cancel(self):
        with self._lock:
            self._job = None

    def _watch(self, job):
        while time.monotonic() < job["end"]:
            if self._job is not job:
                return
            for dlg in open_dialogs(self.exe):
                if dlg in job["seen"]:
                    continue
                time.sleep(0.4)   # deixa a janela terminar de montar os campos
                ok = fill(dlg, job["path"])
                with self._lock:
                    if self._job is job:
                        self._job = None
                if job["done"]:
                    job["done"](ok)
                return
            time.sleep(0.25)
        with self._lock:
            if self._job is job:
                self._job = None
        if job["done"]:
            job["done"](None)
