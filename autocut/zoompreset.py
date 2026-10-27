"""Preset de zoom do DaVinci (.jzoom): as ferramentas do Fusion de um Adjustment Clip, com os valores e keyframes.

Formato (JSON): {"jrector": "dvzoom", "version": 1, "fps": 24.0, "length": 48.0,
                 "tools": [{"id": "Transform", "inputs": {"Size": {"keys": {...}}, "Center": {"value": {...}}}}]}
"""
import json

EXT = ".jzoom"
# entradas que são "tamanho" (1 = 100%): a Escala do preset muda a força delas (1 + (v - 1) × força).
# Fusion: Size, XSize…; Transform do ResolveFX (efeito do Edit): zoom, zoomX, zoomY
SIZE_INPUTS = {"size", "xsize", "ysize", "scale", "scalex", "scaley", "zoom", "zoomx", "zoomy"}


def is_size(name):
    return str(name).lower() in SIZE_INPUTS


def _to_json(value):
    """tabelas do Fusion ({1: x, 2: y}, {frame: {...}}) com chaves numéricas -> JSON (chaves viram texto)"""
    if isinstance(value, dict):
        return {str(k): _to_json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_to_json(v) for v in value]
    return value


def _from_json(value):
    """JSON -> tabelas do Fusion: chaves "1", "2", "24.0" voltam a ser números (LH/RH continuam texto)"""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            try:
                key = float(k)
                key = int(key) if key.is_integer() and "." not in k else key
            except ValueError:
                key = k
            out[key] = _from_json(v)
        return out
    if isinstance(value, list):
        return [_from_json(v) for v in value]
    return value


def save(path, preset):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(_to_json(preset), fh, ensure_ascii=False, indent=1)


def load(path):
    with open(path, encoding="utf-8") as fh:
        data = _from_json(json.load(fh))
    if data.get("jrector") != "dvzoom":
        raise ValueError("não é um preset de zoom do Jrector")
    return data


def _strong(value, strength):
    if isinstance(value, (int, float)):
        return 1 + (value - 1) * strength
    return value


def adjust_keys(keys, time, strength=1.0, size=False):
    """keyframes {frame: {1: valor, "LH": {1: dt, 2: dv}, "RH": {...}}} com o tempo e a força do preset.
    Tempo 2 = a animação dura o dobro; força só vale para entradas de tamanho."""
    out = {}
    for frame, key in keys.items():
        new = {}
        for k, v in key.items():
            if k in ("LH", "RH") and isinstance(v, dict):
                new[k] = {1: v.get(1, 0) * time, 2: v.get(2, 0) * (strength if size else 1)}
            elif k == 1 and size:
                new[k] = _strong(v, strength)
            else:
                new[k] = v
        out[float(frame) * time] = new
    return out


def length(preset):
    """quadros até o último keyframe"""
    last = 0.0
    for tool in preset.get("tools", []):
        for inp in tool.get("inputs", {}).values():
            for frame in (inp.get("keys") or {}):
                last = max(last, float(frame))
    return last


def size_curve(preset):
    """[(quadro, valor)] da primeira entrada de tamanho animada (para desenhar a miniatura)"""
    for tool in preset.get("tools", []):
        for name, inp in tool.get("inputs", {}).items():
            if is_size(name) and inp.get("keys"):
                return sorted((float(f), k.get(1, 1.0)) for f, k in inp["keys"].items()
                              if isinstance(k.get(1), (int, float)))
    return []
