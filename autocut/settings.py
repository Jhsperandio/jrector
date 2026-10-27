"""Preferências gerais do Jrector (idioma, tema e tamanho da interface), lidas uma vez ao abrir.

Ficam em settings.json na pasta de dados. Como as cores e as fontes são definidas quando a interface é montada,
uma mudança vale a partir da próxima vez que o Jrector abre (a janela de configurações oferece reiniciar).
"""
import json
import os

from . import paths

FILE = os.path.join(paths.DATA_DIR, "settings.json")
LANGS = (("pt", "Português"), ("en", "English"), ("es", "Español"))
THEMES = (("black", "Black"), ("davinci", "DaVinci"), ("glass", "Liquid Glass"))
SCALES = (("small", "Pequeno", 0.9), ("medium", "Médio", 1.0), ("large", "Grande", 1.15))
DEFAULTS = {"lang": "pt", "theme": "black", "scale": "medium"}


def load():
    try:
        with open(FILE, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        data = {}
    out = dict(DEFAULTS)
    for key, options in (("lang", LANGS), ("theme", THEMES), ("scale", SCALES)):
        if data.get(key) in {o[0] for o in options}:
            out[key] = data[key]
    return out


def save(data):
    try:
        os.makedirs(os.path.dirname(FILE), exist_ok=True)
        with open(FILE, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
    except OSError:
        pass


CURRENT = load()   # o que vale nesta execução (o que for salvo depois só entra ao reiniciar)


def scale_factor():
    return next(f for key, _, f in SCALES if key == CURRENT["scale"])
