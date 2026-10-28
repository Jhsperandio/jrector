"""LUT no Lumetri direto no .prproj (o script do Premiere não carrega arquivo de LUT: o caminho entra, a imagem não muda).

O Premiere guarda o LUT escolhido em "Procurar…" em três parâmetros do Cor de Lumetri:
- Blob (ParameterID 1): o estado do Lumetri em XML; o shader "LUT" (LUT de entrada) traz o caminho e o
  <embeddedlut> liga esse caminho a uma chave;
- ParameterID 4: o caminho do LUT de entrada (UTF-16);
- Embedded LUTs (ParameterID 98): os números do LUT (chave de 16 bytes, tamanho, "ITX3" e os floats do .cube),
  por isso o projeto abre com a cor mesmo sem o arquivo.

O Jrector marca os clipes pondo o caminho do LUT no ParameterID 4 pelo script (salvo no projeto) e, com o projeto
fechado, completa o Blob e o Embedded LUTs dos Lumetri marcados.
"""
import base64
import gzip
import hashlib
import os
import re
import shutil
import struct
import uuid

# Blob de um Lumetri novo com só o LUT de entrada (a partir de um salvo pelo Premiere)
TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "lumetri_lut.xml")
EMPTY_BLOB = b"\xfe\xfe"
VALUE = re.compile(r'<StartKeyframeValue Encoding="base64" BinaryHash="([^"]+)"(?:/>|>([^<]*)</StartKeyframeValue>)')


def _binary_hash(data):
    """o atributo BinaryHash: 12 bytes de identificação + (tamanho + 12) em hexa, no formato que o Premiere grava.
    O Premiere guarda cada conteúdo uma vez e os elementos iguais só apontam para o hash: um hash novo por escrita."""
    h = hashlib.md5(data + uuid.uuid4().bytes).hexdigest()[:24]
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:24]}{len(data) + 12:08x}"


def _value_xml(data):
    return (f'<StartKeyframeValue Encoding="base64" BinaryHash="{_binary_hash(data)}">'
            f'{base64.b64encode(data).decode("ascii")}\n\t\t</StartKeyframeValue>')


def read_cube(path):
    """(tamanho, floats RGB em float32 little-endian, na ordem do .cube: R varia mais rápido)"""
    size, values = 0, []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            parts = line.split()
            if not parts or parts[0].startswith("#"):
                continue
            if parts[0] == "LUT_3D_SIZE":
                size = int(parts[1])
            elif parts[0][0] in "0123456789-." and len(parts) == 3:
                values.extend(float(v) for v in parts)
    if not size or len(values) != size ** 3 * 3:
        raise ValueError("LUT .cube 3D inválido")
    return size, struct.pack(f"<{len(values)}f", *values)


def _embedded(key, size, floats):
    body = b"ITX3" + struct.pack("<II", size, 3) + bytes(16) + struct.pack("<3f", 1.0, 1.0, 1.0) + floats
    return key + struct.pack("<I", len(body)) + body


def _blob(old, path, key):
    """o Blob do Lumetri com o LUT de entrada = path (ligado à chave key); mantém o resto da cor do clipe"""
    text = old.decode("utf-8") if old and old != EMPTY_BLOB and b"<Lumetri>" in old else None
    if text is None:
        with open(TEMPLATE, encoding="utf-8") as f:
            text = f.read().replace("{GUID}", str(uuid.uuid4()))
    params = ('<parameters>\n        <__Embed>"1"</__Embed>\n        <LUT>"' + path + '"</LUT>\n      </parameters>')
    lut = re.search(r'(<shader>\s*<name>"LUT"</name>.*?)<parameters>.*?</parameters>', text, re.S)
    if not lut:
        raise ValueError("o Lumetri não tem o LUT de entrada")
    text = text[:lut.start()] + lut.group(1) + params + text[lut.end():]
    text = re.sub(r"\s*<embeddedlut>.*?</embeddedlut>", "", text, flags=re.S)
    emb = (f"\n  <embeddedlut>\n    <hash>{key.hex().upper()}</hash>\n    <filename>{path}</filename>\n"
           f"  </embeddedlut>")
    i = text.rfind("\n  <properties>")
    i = i if i >= 0 else text.rfind("\n</Lumetri>")
    return (text[:i] + emb + text[i:]).encode("utf-8")


class _Doc:
    def __init__(self, xml):
        self.xml = xml

    def obj(self, oid):
        """(início, fim) do objeto com esse ObjectID"""
        i = self.xml.find(f' ObjectID="{oid}"')
        if i < 0:
            return None
        st = self.xml.rfind("<", 0, i)
        tag = self.xml[st + 1:i].split()[0]
        end = self.xml.find(f"</{tag}>", i)
        return st, end + len(tag) + 3

    def text(self, oid):
        span = self.obj(oid)
        return self.xml[span[0]:span[1]] if span else ""

    def value(self, oid):
        m = VALUE.search(self.text(oid))
        if not m:
            return b""
        data = m.group(2)
        if data is None:   # só aponta para o hash: o conteúdo está no elemento que o guarda
            full = re.search(re.escape(f'BinaryHash="{m.group(1)}">') + r"([^<]*)<", self.xml)
            data = full.group(1) if full else ""
        return base64.b64decode(data) if data.strip() else b""

    def set_value(self, oid, data):
        a, b = self.obj(oid)
        m = VALUE.search(self.xml, a, b)
        if not m:
            raise ValueError("parâmetro sem valor no projeto")
        if m.group(2) is not None:
            # este elemento guarda o conteúdo do hash para o projeto inteiro: passa para o primeiro que aponta para ele
            ref = f'<StartKeyframeValue Encoding="base64" BinaryHash="{m.group(1)}"/>'
            at = self.xml.find(ref)
            if at >= 0:
                full = m.group(0)
                self.xml = self.xml[:at] + full + self.xml[at + len(ref):]
                if at < a:
                    a, b = a + len(full) - len(ref), b + len(full) - len(ref)
                m = VALUE.search(self.xml, a, b)
        self.xml = self.xml[:m.start()] + _value_xml(data) + self.xml[m.end():]

    def lumetri(self):
        """[{ParameterID: ObjectID}] de cada Cor de Lumetri do projeto"""
        out = []
        for m in re.finditer(r'<VideoFilterComponent ObjectID="(\d+)"', self.xml):
            comp = self.text(m.group(1))
            if "<MatchName>AE.ADBE Lumetri</MatchName>" not in comp:
                continue
            params = {}
            for oid in re.findall(r'<Param Index="\d+" ObjectRef="(\d+)"/>', comp):
                pid = re.search(r"<ParameterID>(\d+)</ParameterID>", self.text(oid))
                if pid:
                    params[int(pid.group(1))] = oid
            out.append(params)
        return out


def _norm(path):
    return os.path.normcase(os.path.normpath(path))


def apply_marked(project, luts):
    """Completa no .prproj (fechado) o LUT dos Lumetri marcados: luts = caminhos dos .cube que o script pôs no
    ParameterID 4. Guarda uma cópia do projeto antes (project + ".jrector-bak") e devolve quantos clipes mudou."""
    with gzip.open(project, "rb") as f:
        doc = _Doc(f.read().decode("utf-8"))
    wanted = {_norm(p): p for p in luts}
    cache, done = {}, 0
    for params in doc.lumetri():
        if not all(k in params for k in (1, 4, 98)):
            continue
        try:
            mark = doc.value(params[4]).decode("utf-16-le").rstrip("\x00")
        except UnicodeDecodeError:
            continue
        path = wanted.get(_norm(mark)) if mark else None
        if not path:
            continue
        if path not in cache:
            size, floats = read_cube(path)
            key = hashlib.md5(floats).digest()
            cache[path] = (key, _embedded(key, size, floats))
        key, emb = cache[path]
        doc.set_value(params[1], _blob(doc.value(params[1]), path, key))
        doc.set_value(params[4], (path + "\x00").encode("utf-16-le"))
        doc.set_value(params[98], emb)
        done += 1
    if done:
        shutil.copyfile(project, project + ".jrector-bak")
        tmp = project + ".jrector-tmp"
        with gzip.open(tmp, "wb") as f:
            f.write(doc.xml.encode("utf-8"))
        os.replace(tmp, project)
    return done
