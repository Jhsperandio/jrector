"""Leitura dos presets de efeito do Premiere (.prfpset).

O arquivo é um grafo de objetos: cada elemento com ObjectID pode ser apontado por outro via ObjectRef.
Um preset é:  FilterPresetItem (nome na árvore) -> FilterPreset -> VideoFilterComponent(s)
              -> parâmetros (VideoComponentParam / PointComponentParam / ...) com CurrentValue e Keyframes.
"""
import glob
import os
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

PARAM_TAGS = ("VideoComponentParam", "PointComponentParam", "ArbVideoComponentParam", "AudioComponentParam")


@dataclass
class PresetParam:
    index: int
    name: str
    value: str            # CurrentValue como está no arquivo (número, "x:y" para pontos, etc.)
    keyframes: str = ""   # texto bruto dos keyframes, se o parâmetro for animado
    animated: bool = False


@dataclass
class PresetComponent:
    match_name: str
    display_name: str
    params: list = field(default_factory=list)
    intrinsic: bool = False   # Movimento, Opacidade…: já existem em todo clipe, só recebem os valores


@dataclass
class Preset:
    name: str
    folder: str           # pasta na árvore do painel Efeitos ("Desfoques", "PiPs"…)
    source: str           # arquivo de origem
    description: str = ""
    components: list = field(default_factory=list)
    anchor_type: int = 1  # keyframes presos ao início (1), ao fim (2) ou proporcionais (0)
    anchor_in: int = 0
    anchor_out: int = 0

    @property
    def search_text(self):
        return f"{self.name} {self.folder} {self.description}".lower()


def _int(text, default=0):
    try:
        return int(float(text))
    except (TypeError, ValueError):
        return default


def parse_value(text):
    """CurrentValue do arquivo -> valor que o Premiere aceita (número, [x, y] ou booleano). None = não aplicável."""
    text = (text or "").strip()
    if text in ("true", "false"):
        return text == "true"
    for sep in (":", ","):   # pontos ("x:y" ou "x,y")
        if sep in text:
            parts = text.split(sep)
            try:
                return [float(p) for p in parts[:2]]
            except ValueError:
                return None
    try:
        return float(text)
    except ValueError:
        return None


def parse_keyframes(text):
    """"tempo,valor,…;tempo,valor,…" -> [[ticks, valor], ...] (só os keyframes com valor legível)."""
    keys = []
    for chunk in (text or "").split(";"):
        fields = chunk.split(",")
        if len(fields) < 2:
            continue
        try:
            ticks = int(fields[0])
        except ValueError:
            continue
        value = parse_value(fields[1])
        if value is not None:
            keys.append([ticks, value])
    return keys


# Efeitos que só existem como "legado" e não aparecem na lista do Premiere: presets com eles ficam de fora
UNSUPPORTED = {"AE.ADBE Lumetri"}


def supported(preset, known_match_names=None):
    """O preset dá para aplicar? (Lumetri não: guarda a cor como LUT embutida, que o script não preenche)."""
    for c in preset.components:
        if c.match_name in UNSUPPORTED:
            return False
        if not c.intrinsic and known_match_names is not None and c.match_name not in known_match_names:
            return False
    return bool(preset.components)


def to_command(preset, name_for):
    """Monta o comando apply_preset. name_for(match_name, display_name_en) -> nome do efeito no Premiere."""
    comps = []
    for c in preset.components:
        params = []
        for p in c.params:
            keys = parse_keyframes(p.keyframes) if p.animated else []
            value = parse_value(p.value)
            if keys or value is not None:
                params.append({"index": p.index, "value": value, "keys": keys})
        comps.append({"matchName": c.match_name, "intrinsic": c.intrinsic,
                      "qeName": "" if c.intrinsic else name_for(c.match_name, c.display_name), "params": params})
    return {"name": preset.name, "type": preset.anchor_type, "anchorIn": preset.anchor_in,
            "anchorOut": preset.anchor_out, "components": comps}


def _index(root):
    return {el.get("ObjectID"): el for el in root.iter() if el.get("ObjectID")}


def _ref(objs, el, tag):
    """Segue <tag ObjectRef="n"/> (filho direto ou neto) até o objeto apontado."""
    if el is None:
        return None
    node = el.find(f".//{tag}")
    if node is None or node.get("ObjectRef") is None:
        return None
    return objs.get(node.get("ObjectRef"))


def _text(el, path, default=""):
    if el is None:
        return default
    node = el.find(path)
    return node.text if node is not None and node.text is not None else default


def _component(objs, comp):
    c = PresetComponent(match_name=_text(comp, ".//MatchName"), display_name=_text(comp, ".//DisplayName") or
                        _text(comp, ".//Name"), intrinsic=_text(comp, ".//Intrinsic") == "true")
    params = comp.find(".//Params")
    if params is None:
        return c
    for p in params.findall("Param"):
        target = objs.get(p.get("ObjectRef"))
        if target is None or target.tag not in PARAM_TAGS:
            continue
        keys = _text(target, ".//Keyframes")
        # o valor parado de verdade é o do StartKeyframe ("tempo,valor,…"); o CurrentValue muitas vezes
        # guarda lixo (ex.: Opacidade 0 num preset de Transformar com opacidade 100)
        start = _text(target, ".//StartKeyframe").split(",")
        value = start[1] if len(start) > 1 and start[1] != "" else _text(target, ".//CurrentValue")
        c.params.append(PresetParam(index=int(p.get("Index", len(c.params))), name=_text(target, ".//Name"),
                                    value=value, keyframes=keys,
                                    animated=_text(target, ".//IsTimeVarying") == "true"))
    return c


def read_presets(path):
    """Todos os presets de um .prfpset, com a pasta em que aparecem no painel Efeitos."""
    root = ET.parse(path).getroot()
    objs = _index(root)
    parents = {}   # ObjectID do item -> nome da pasta que o contém
    for el in objs.values():
        if el.tag == "BinTreeItem":
            folder = _text(el, "TreeItemBase/Name")
            items = el.find("Items")
            if items is not None:
                for item in items.findall("Item"):
                    parents[item.get("ObjectRef")] = folder
    out = []
    # o nome fica no TreeItem (item da árvore do painel Efeitos), que aponta para o FilterPresetItem
    for oid, tree_item in objs.items():
        if tree_item.tag != "TreeItem":
            continue
        item = _ref(objs, tree_item, "Data")
        if item is None or item.tag != "FilterPresetItem":
            continue
        preset_el = _ref(objs, item, "FilterPreset")
        if preset_el is None:
            continue
        preset = Preset(name=_text(tree_item, "TreeItemBase/Name") or "(sem nome)", folder=parents.get(oid, ""),
                        source=path, description=_text(preset_el, "Description"),
                        anchor_type=_int(_text(preset_el, "Type"), 1),
                        anchor_in=_int(_text(preset_el, "AnchorInPoint")),
                        anchor_out=_int(_text(preset_el, "AnchorOutPoint")))
        for comp_ref in preset_el.iter("Component"):
            comp = objs.get(comp_ref.get("ObjectRef"))
            if comp is not None and comp.tag.endswith("FilterComponent"):
                preset.components.append(_component(objs, comp))
        out.append(preset)
    return out


def preset_files(premiere_dir=None, language="pt_BR"):
    """Arquivos de preset: os de fábrica (no idioma do Premiere) e os do usuário (Documentos)."""
    files = []
    premiere_dir = premiere_dir or next(iter(sorted(glob.glob(r"C:\Program Files\Adobe\Adobe Premiere Pro *"),
                                                    reverse=True)), "")
    for lang in (language, "en_US"):
        found = glob.glob(os.path.join(premiere_dir, "LocalizedPresets", lang, "Effect Presets", "*.prfpset"))
        if found:
            files += found
            break
    docs = os.path.join(os.path.expanduser("~"), "Documents", "Adobe", "Premiere Pro")
    files += glob.glob(os.path.join(docs, "*", "Profile-*", "*.prfpset"))
    return files
