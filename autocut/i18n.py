"""Tradução da interface (inglês e espanhol; o código continua escrito em português).

Os textos chegam traduzidos nos widgets sem mexer em cada tela: install() intercepta as opções text/label do Tk
(rótulos, botões, menus, textos de Canvas), os títulos de janela e as caixas de mensagem. A tradução vem de
assets/lang/<idioma>.json, gerado a partir dos textos do código: textos fixos por busca direta e f-strings por
modelo ("Analisando {0} de {1}…"), com as partes variáveis traduzidas também quando forem texto.
"""
import json
import os
import re
import tkinter as tk
from functools import lru_cache
from tkinter import messagebox

from . import settings

LANG = settings.CURRENT["lang"]
_plain, _patterns = {}, []   # _patterns: (regex, modelo traduzido)


def _load():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "lang", f"{LANG}.json")
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return
    for src, dst in data.items():
        if src == dst:
            continue
        if re.search(r"(?<!\{)\{\d+\}(?!\})", src):
            parts = re.split(r"(?<!\{)\{(\d+)\}(?!\})", src)
            rx = "".join(re.escape(p.replace("{{", "{").replace("}}", "}")) if i % 2 == 0 else f"(?P<g{p}>.*?)"
                         for i, p in enumerate(parts))
            # o pedaço fixo mais longo serve de filtro rápido antes do regex
            key = max((p for i, p in enumerate(parts) if i % 2 == 0), key=len).replace("{{", "{").replace("}}", "}")
            _patterns.append((key, re.compile(rx + r"\Z", re.S), dst))
        else:
            _plain[src] = dst


@lru_cache(maxsize=8192)
def tr(text):
    """Texto traduzido para o idioma escolhido (o próprio texto se não houver tradução)."""
    if LANG == "pt" or not isinstance(text, str) or not text.strip():
        return text
    hit = _plain.get(text)
    if hit is not None:
        return hit
    for key, rx, dst in _patterns:
        if key in text:
            m = rx.match(text)
            if m:
                groups = {int(k[1:]): v for k, v in m.groupdict().items()}
                return re.sub(r"(?<!\{)\{(\d+)\}(?!\})", lambda g: tr(groups.get(int(g.group(1)), "")), dst) \
                    .replace("{{", "{").replace("}}", "}")
    return text


class TStringVar(tk.StringVar):
    """StringVar de mensagens de status: o texto entra traduzido."""

    def __init__(self, master=None, value=None, name=None):
        super().__init__(master, tr(value) if isinstance(value, str) else value, name)

    def set(self, value):
        return super().set(tr(value) if isinstance(value, str) else value)


def install():
    """Liga a tradução nos widgets do Tk (chamar antes de montar a interface)."""
    if LANG == "pt":
        return
    _load()

    options = tk.Misc._options

    def _options(self, cnf, kw=None):
        for d in (cnf, kw):
            if isinstance(d, dict):
                for k in ("text", "label"):
                    if isinstance(d.get(k), str):
                        d[k] = tr(d[k])
        return options(self, cnf, kw)
    tk.Misc._options = _options

    wm_title = tk.Wm.wm_title

    def _title(self, string=None):
        return wm_title(self, tr(string) if isinstance(string, str) else string)
    tk.Wm.wm_title = tk.Wm.title = _title

    for name in ("showinfo", "showwarning", "showerror", "askyesno", "askokcancel", "askyesnocancel", "askquestion"):
        original = getattr(messagebox, name)

        def wrapped(title=None, message=None, _f=original, **kw):
            return _f(tr(title) if title else title, tr(message) if message else message, **kw)
        setattr(messagebox, name, wrapped)
