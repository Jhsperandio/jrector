"""Atualização automática: confere a versão publicada nas Releases do repositório jrector-releases no GitHub.

As releases ficam num repositório separado do código: o token só de leitura que vai dentro do Jrector (arquivo
update_token.txt em %APPDATA%\\Jrector ou junto do programa, em assets) enxerga só os instaladores, nunca o código.
Sem token, o atualizador fica desligado. Cada versão é uma release com a tag vX.Y.Z e o instalador anexado
(Jrector-Setup.exe).
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

from . import paths
from .app import ASSETS
from .version import VERSION

REPO = "Jhsperandio/jrector-releases"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
ASSET_RE = re.compile(r"^jrector[ ._-]?setup\.exe$", re.I)
TOKEN_FILES = (os.path.join(paths.DEFAULT_DIR, "update_token.txt"),
               os.path.join(ASSETS, "update_token.txt"))


def token():
    for path in TOKEN_FILES:
        try:
            with open(path, encoding="utf-8") as fh:
                value = fh.read().strip()
        except OSError:
            continue
        if value:
            return value
    return ""


def parse(version):
    return tuple(int(n) for n in re.findall(r"\d+", version or "")[:3])


def _headers(accept="application/vnd.github+json"):
    return {"Authorization": f"Bearer {token()}", "Accept": accept, "User-Agent": "Jrector",
            "X-GitHub-Api-Version": "2022-11-28"}


def latest():
    """A versão publicada: {version, notes, url, size} (ou None se não houver instalador anexado)."""
    if not token():
        raise RuntimeError("O atualizador não tem o token de acesso ao repositório.")
    try:
        with urllib.request.urlopen(urllib.request.Request(API, headers=_headers()), timeout=15) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as e:
        if e.code == 404:   # nenhuma versão publicada ainda (ou o token não enxerga o repositório)
            return None
        raise RuntimeError(f"O GitHub respondeu {e.code}.") from e
    asset = next((a for a in data.get("assets", []) if ASSET_RE.match(a.get("name", ""))), None)
    if not asset:
        return None
    notes = (data.get("body") or "").replace("\r\n", "\n").strip()   # o GitHub manda as quebras como CRLF
    return {"version": data.get("tag_name", "").lstrip("vV"), "notes": notes,
            "url": asset["url"], "size": asset.get("size", 0)}


def is_newer(info):
    return bool(info) and parse(info["version"]) > parse(VERSION)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def download(info, progress=None, cancelled=None):
    """Baixa o instalador da versão nova para a pasta temporária e devolve o caminho."""
    req = urllib.request.Request(info["url"], headers=_headers("application/octet-stream"))
    try:
        resp = urllib.request.build_opener(_NoRedirect).open(req, timeout=30)
    except urllib.error.HTTPError as e:
        if e.code not in (301, 302, 303, 307, 308):
            raise RuntimeError(f"O GitHub respondeu {e.code}.") from e
        # o GitHub manda para um link assinado, que não aceita o token junto
        resp = urllib.request.urlopen(urllib.request.Request(e.headers["Location"], headers={"User-Agent": "Jrector"}),
                                      timeout=30)
    out = os.path.join(tempfile.gettempdir(), f"Jrector-Setup-{info['version']}.exe")
    total = int(resp.headers.get("Content-Length") or info.get("size") or 0)
    done = 0
    with resp, open(out + ".part", "wb") as fh:
        while True:
            if cancelled and cancelled():
                raise RuntimeError("Atualização cancelada.")
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            fh.write(chunk)
            done += len(chunk)
            if progress and total:
                progress(done / total)
    if total and done < total:
        raise RuntimeError("O download da atualização veio incompleto.")
    os.replace(out + ".part", out)
    return out


def cleanup():
    """apaga os instaladores baixados em atualizações anteriores (o Jrector só abre depois que eles terminam)"""
    folder = tempfile.gettempdir()
    for name in os.listdir(folder):
        if name.startswith("Jrector-Setup-") and name.endswith((".exe", ".exe.part")):
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                pass


def install_dir():
    """Pasta onde este Jrector está instalado (o instalador atualiza ali mesmo)."""
    return os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else ""


def run_installer(path):
    """Abre o instalador no modo atualização: ele espera o Jrector fechar, instala por cima e abre de novo."""
    subprocess.Popen([path, "--update", install_dir(), str(os.getpid())], close_fds=True,
                     creationflags=0x00000008 | 0x00000200)   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
