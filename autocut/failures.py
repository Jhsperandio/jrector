"""Removedor de falhas: compara o que foi falado com o roteiro (a copy) e aponta o que sai.

Com roteiro:
  - fora do roteiro: falas que não correspondem a nenhum trecho da copy ("corta aí", "de novo"…)
  - tomada repetida/incompleta: o mesmo trecho da copy dito mais de uma vez — fica a tomada
    mais fiel ao texto (em empate, a última)
  - frases da copy que não aparecem no vídeo (só aviso)
Sem roteiro (ou além dele):
  - hesitações ("hã", "ahn", "hum"…)
  - palavras com pouca confiança na transcrição (só marca para revisar)
"""
import os
import re
import zipfile
from dataclasses import dataclass
from difflib import SequenceMatcher
from xml.etree import ElementTree

from .repeats import _normalize, phrases

SCRIPT_EXTS = {".txt", ".md", ".docx", ".srt", ".rtf"}
# "um", "an" etc. ficam de fora: em português são palavras normais ("um lugar")
HESITATIONS = {"ha", "haa", "ahn", "ahm", "hum", "hmm", "hm", "uhm", "eh", "ehh", "eee", "aaa", "hein"}

OFF_SCRIPT = 0.45        # abaixo disso a frase não corresponde a nada da copy
OFF_SCRIPT_SHORT = 0.75  # frases curtas casam por acaso ("que é"), então precisam bater mais


def _off_script(norm, score):
    return score < (OFF_SCRIPT_SHORT if len(norm) <= 5 else OFF_SCRIPT)


@dataclass
class Failure:
    start: float
    end: float
    text: str
    reason: str          # off_script | retake | incomplete | hesitation | low_confidence
    ref: str = ""        # trecho da copy relacionado (ou a tomada que fica)
    active: bool = True


REASONS = {
    "off_script": "fora do roteiro",
    "retake": "tomada repetida",
    "incomplete": "tomada incompleta",
    "hesitation": "hesitação",
    "low_confidence": "pouca confiança — revisar",
    "no_speech": "sem fala (barulho)",
}


# ---------- leitura do roteiro ----------
def read_script(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".docx":
        with zipfile.ZipFile(path) as z:
            root = ElementTree.fromstring(z.read("word/document.xml"))
        ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        paras = ["".join(t.text or "" for t in p.iter(ns + "t")) for p in root.iter(ns + "p")]
        return "\n".join(p for p in paras if p.strip())
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if ext == ".srt":  # tira numeração e tempos das legendas
        lines = [ln for ln in text.splitlines()
                 if ln.strip() and not ln.strip().isdigit() and "-->" not in ln]
        text = "\n".join(lines)
    if ext == ".rtf":  # rtf simples: remove comandos de formatação
        text = re.sub(r"\\[a-z]+-?\d* ?|[{}]", "", text)
    return text


def split_sentences(text):
    # instruções de roteiro não são faladas: [PASSO 1 — HOOK], (pausa), títulos em markdown
    text = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", text)
    text = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
    parts = re.split(r"(?<=[.!?…])\s+|\n+", text)
    out = []
    for part in parts:
        norm = [n for n in (_normalize(w) for w in part.split()) if n]
        if norm:
            out.append((part.strip(), norm))
    return out


# ---------- alinhamento ----------
def _locate(words, flat):
    """Melhor trecho da copy (início, fim, nota) para uma frase falada."""
    n = len(words)
    if not flat or not n:
        return 0, 0, 0.0
    sm = SequenceMatcher(None, flat, words, autojunk=False)
    candidates = {max(0, b.a - b.b) for b in sm.get_matching_blocks() if b.size}
    best = (0, 0, 0.0)
    slack = n // 4 + 1
    for start in candidates:
        for s in (start, max(0, start - slack), start + 1):
            # janelas um pouco menores e maiores que a frase: palavras a mais ou a menos na fala
            for length in (n - slack, n - 1, n, n + 1, n + slack):
                e = min(len(flat), s + max(1, length))
                if e <= s:
                    continue
                score = SequenceMatcher(None, words, flat[s:e], autojunk=False).ratio()
                if score > best[2]:
                    best = (s, e, score)
    return best


def no_speech_ranges(words, duration, join=1.0, pad=0.2, min_len=0.5):
    """Trechos sem nenhuma palavra transcrita: barulho, ruído, mexer no equipamento.

    O Whisper ignora o que não é fala, então tudo que fica entre as falas (e antes da primeira /
    depois da última) é som que não interessa. As falas são unidas quando a pausa é menor que join.
    """
    spans = []
    for w in words:
        if spans and w.start - spans[-1][1] < join:
            spans[-1][1] = max(spans[-1][1], w.end)
        else:
            spans.append([w.start, w.end])
    out, prev = [], None
    for s, e in spans:
        a = 0.0 if prev is None else prev + pad
        b = s - pad
        if b - a >= min_len:
            out.append((a, b))
        prev = e
    if prev is not None and duration - (prev + pad) >= min_len:
        out.append((prev + pad, duration))
    return out


def analyze(words, script_text=None, hesitations=True, low_confidence=True, low_conf_limit=0.35,
            no_speech=True, duration=None):
    """Lista de Failure e lista de frases da copy que não aparecem no vídeo."""
    found, missing = [], []
    ps = phrases(words)
    if no_speech and words and duration:
        for a, b in no_speech_ranges(words, duration):
            found.append(Failure(a, b, f"(sem fala · {b - a:.0f} s)" if b - a >= 1 else "(sem fala)", "no_speech"))

    if script_text and script_text.strip():
        sentences = split_sentences(script_text)
        flat, owner = [], []
        for idx, (_, norm) in enumerate(sentences):
            flat += norm
            owner += [idx] * len(norm)
        located = []
        for p in ps:
            s, e, score = _locate(p.norm, flat)
            located.append((p, s, e, score))

        takes = []
        for p, s, e, score in located:
            if _off_script(p.norm, score):
                if len(p.norm) >= 2:
                    found.append(Failure(max(0.0, p.start - 0.05), p.end + 0.05, p.text, "off_script"))
                continue
            takes.append([p, s, e, score, True])

        # tomadas que cobrem o mesmo trecho da copy: fica a melhor (em empate, a mais recente)
        for i, a in enumerate(takes):
            for b in takes[i + 1:]:
                if not (a[4] and b[4]):
                    continue
                overlap = min(a[2], b[2]) - max(a[1], b[1])
                if overlap <= 0 or overlap < 0.5 * min(a[2] - a[1], b[2] - b[1]):
                    continue
                loser, winner = (a, b) if a[3] <= b[3] + 0.08 else (b, a)
                loser[4] = False
                shorter = (loser[2] - loser[1]) < 0.7 * (winner[2] - winner[1])
                found.append(Failure(max(0.0, loser[0].start - 0.05), loser[0].end + 0.05, loser[0].text,
                                     "incomplete" if shorter else "retake", winner[0].text))

        covered = [0] * len(flat)
        for p, s, e, score, keep in takes:
            if keep:
                for k in range(s, e):
                    covered[k] = 1
        for idx, (text, norm) in enumerate(sentences):
            positions = [k for k, o in enumerate(owner) if o == idx]
            if positions and sum(covered[k] for k in positions) < 0.5 * len(positions):
                missing.append(text)

    if hesitations:
        for w in words:
            if _normalize(w.text) in HESITATIONS:
                found.append(Failure(w.start, w.end, w.text, "hesitation"))
    if low_confidence:
        for w in words:
            if w.prob < low_conf_limit and len(_normalize(w.text)) > 2 and w.end - w.start > 0.02:
                found.append(Failure(w.start, w.end, w.text, "low_confidence", active=False))

    found.sort(key=lambda f: f.start)
    return found, missing
