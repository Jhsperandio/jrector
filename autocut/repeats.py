"""Falas repetidas: transcreve com Whisper (local) e marca as tomadas que foram refeitas.

Regra: quando uma frase é repetida logo depois (ou começada e refeita, o "falso começo"),
fica a última versão e as anteriores são cortadas.
"""
import os
import subprocess
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from . import paths
from .engine import _NO_WINDOW

MODELS = {"fast": "base", "accurate": "small"}
MODELS_DIR = os.path.join(paths.DATA_DIR, "models")


@dataclass
class Word:
    start: float
    end: float
    text: str
    prob: float = 1.0     # confiança do Whisper nesta palavra (0–1)


@dataclass
class Phrase:
    words: list
    norm: list = field(default_factory=list)

    @property
    def start(self):
        return self.words[0].start

    @property
    def end(self):
        return self.words[-1].end

    @property
    def text(self):
        return " ".join(w.text for w in self.words)


@dataclass
class Repeat:
    start: float          # trecho que sai (tomada descartada)
    end: float
    text: str             # o que foi dito na tomada descartada
    kept: str             # a versão que fica
    score: float
    active: bool = True


def available():
    # find_spec não importa o pacote (o Whisper é pesado e só carrega quando for transcrever)
    import importlib.util
    return importlib.util.find_spec("faster_whisper") is not None


def model_ready(quality):
    """True se o modelo já foi baixado (senão a primeira transcrição baixa da internet)."""
    name = MODELS[quality]
    folder = os.path.join(MODELS_DIR, f"models--Systran--faster-whisper-{name}")
    return os.path.isdir(folder)


_model_cache = {}


def transcribe(info, ffmpeg, quality="accurate", progress=None, cancelled=None, start=0.0, end=None):
    """Lista de Word com o tempo de cada palavra no arquivo original (só o trecho start–end, se indicado)."""
    import numpy as np
    from faster_whisper import WhisperModel

    span = []
    if start > 0:
        span += ["-ss", f"{start:.3f}"]
    if end is not None:
        span += ["-t", f"{max(0.1, end - start):.3f}"]
    raw = subprocess.run([ffmpeg, "-v", "error", "-nostdin", *span, "-i", info.path, "-map", "0:a:0", "-vn",
                          "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
                         capture_output=True, creationflags=_NO_WINDOW)
    if raw.returncode != 0:
        raise RuntimeError("ffmpeg falhou: " + raw.stderr.decode("utf-8", "replace").strip())
    audio = np.frombuffer(raw.stdout, dtype=np.float32)

    name = MODELS[quality]
    if name not in _model_cache:
        os.makedirs(MODELS_DIR, exist_ok=True)
        _model_cache[name] = WhisperModel(name, device="cpu", compute_type="int8", download_root=MODELS_DIR)
    model = _model_cache[name]
    # sem condicionar no texto anterior: o Whisper tende a "limpar" repetições se usar o contexto
    segments, _ = model.transcribe(audio, word_timestamps=True, condition_on_previous_text=False, beam_size=5)
    words = []
    for seg in segments:
        for w in seg.words or []:
            text = w.word.strip()
            if text:
                words.append(Word(start + float(w.start), start + float(w.end), text,
                                  float(getattr(w, "probability", 1.0))))
        if progress:
            progress(min(1.0, seg.end / max(0.1, (end if end is not None else info.duration) - start)))
        if cancelled and cancelled():
            raise RuntimeError("Transcrição cancelada.")
    if progress:
        progress(1.0)
    return words


def _normalize(word):
    text = unicodedata.normalize("NFKD", word.lower())
    text = "".join(ch for ch in text if ch.isalnum())
    return text


def phrases(words, gap=0.45):
    """Agrupa palavras em frases: quebra em pausas maiores que gap ou em pontuação final."""
    out, cur = [], []
    for w in words:
        if cur and (w.start - cur[-1].end > gap or cur[-1].text[-1:] in ".?!"):
            out.append(cur)
            cur = []
        cur.append(w)
    if cur:
        out.append(cur)
    result = []
    for ws in out:
        p = Phrase(ws, [n for n in (_normalize(w.text) for w in ws) if n])
        if p.norm:
            result.append(p)
    return result


def detect(words, similarity=0.7, lookahead=3, max_distance=20.0, stutter=False):
    """Encontra tomadas repetidas. similarity: 0–1 (quanto as frases precisam se parecer)."""
    ps = phrases(words)
    found = []
    for i, p in enumerate(ps):
        if len(p.norm) < 2:
            continue
        for j in range(i + 1, min(len(ps), i + 1 + lookahead)):
            q = ps[j]
            if q.start - p.end > max_distance:
                break
            whole = SequenceMatcher(None, p.norm, q.norm).ratio()
            # falso começo: a frase inteira é o começo da próxima ("hoje a gente vai" → "hoje a gente vai falar…")
            prefix = SequenceMatcher(None, p.norm, q.norm[:len(p.norm)]).ratio() if len(q.norm) > len(p.norm) else 0.0
            score = max(whole, prefix if prefix >= max(similarity, 0.8) else 0.0)
            if score >= similarity:
                # se a repetida vem logo em seguida, corta até ela começar (inclui a pausa entre as duas)
                end = q.start - 0.05 if j == i + 1 else p.end + 0.1
                found.append(Repeat(max(0.0, p.start - 0.05), max(p.end, end), p.text, q.text, score))
                break
    if stutter:  # palavra repetida em sequência: "eu eu vou" → "eu vou"
        for a, b in zip(words, words[1:]):
            na, nb = _normalize(a.text), _normalize(b.text)
            if na and na == nb and b.start - a.end < 0.6:
                found.append(Repeat(a.start, b.start, a.text, b.text, 1.0))
    found.sort(key=lambda r: r.start)
    return found


def merge_cuts(silences, repeats):
    """Une os silêncios com as repetições ativas numa lista ordenada de cortes sem sobreposição."""
    ranges = sorted([tuple(s) for s in silences] + [(r.start, r.end) for r in repeats if r.active])
    merged = []
    for s, e in ranges:
        if merged and s <= merged[-1][1] + 1e-6:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged
