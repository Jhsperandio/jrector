"""CapMarker: acha os capítulos de uma timeline já decupada.

Com a copy: cada capítulo da copy é casado com a fala transcrita (alinhamento palavra a palavra),
e o capítulo começa onde a primeira fala dele aparece na timeline.
Sem a copy: os capítulos saem das mudanças de assunto (vocabulário que muda entre um trecho e outro),
sempre cortando numa pausa entre frases.
"""
import math
import re
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher

from .repeats import Word, _normalize

STOPWORDS = set("""
a à ao aos as às até com como da das de dela dele deles do dos e é ela elas ele eles em entre era essa essas
esse esses esta está estão estas este estes eu foi for há isso isto já la lá lhe mais mas me mesmo meu minha
muito na nas não nem no nos nós num numa o os ou para pela pelas pelo pelos por qual quando que quem se sem
ser seu sua são só também te tem tá tão tu um uma umas uns vai vão você vocês vou pra pro né aí então assim
aqui ali gente coisa porque bem tipo agora sobre ter fazer faz vamos depois antes ainda cada onde
""".split())
STOPWORDS = {_normalize(w) for w in STOPWORDS}

HEADING = re.compile(r"^\s*(#{1,6}\s+|(cap[ií]tulo|parte|bloco|cena|se[cç][aã]o|t[oó]pico|tema|passo|etapa)\b"
                     r"|\[|\d{1,2}\s*[.)\-–—:]\s+\S)", re.IGNORECASE)


@dataclass
class Chapter:
    start: float
    end: float
    title: str
    score: float = 1.0     # quanto da copy deste capítulo foi encontrado na fala (0–1)
    found: bool = True


def timeline_words(clips, transcripts):
    """Palavras no tempo da timeline. clips: [{path, start, in, out}]; transcripts: {path: [Word]}."""
    out = []
    for c in clips:
        for w in transcripts.get(c["path"], []):
            mid = (w.start + w.end) / 2
            if c["in"] <= mid < c["out"]:
                shift = c["start"] - c["in"]
                out.append(Word(w.start + shift, w.end + shift, w.text, w.prob))
    out.sort(key=lambda w: w.start)
    return out


# ---------- copy ----------
def _clean_title(line):
    t = re.sub(r"^\s*#+\s*", "", line).strip().strip("[]").strip()
    return t[:80]


def parse_copy(text):
    """Capítulos da copy: [(título, texto falado)]. Usa títulos (Capítulo 1, ## Tema, 1. Abertura, [BLOCO]);
    sem títulos, cada parágrafo vira um capítulo."""
    lines = [ln.rstrip() for ln in text.splitlines()]
    heads = []
    for i, ln in enumerate(lines):
        s = ln.strip()
        if not s:
            continue
        words = s.split()
        short = len(words) <= 10 and not s.endswith((".", "!", "?", ",", ";", "…"))
        if HEADING.match(s) and len(words) <= 14:
            heads.append(i)
        elif short and s == s.upper() and any(ch.isalpha() for ch in s):
            heads.append(i)   # TÍTULO EM MAIÚSCULAS
    chapters = []
    if len(heads) >= 2 or (heads and heads[0] > 0 and any(l.strip() for l in lines[:heads[0]])):
        bounds = heads + [len(lines)]
        if heads[0] > 0 and any(l.strip() for l in lines[:heads[0]]):
            chapters.append(("Abertura", "\n".join(lines[:heads[0]])))
        for a, b in zip(bounds, bounds[1:]):
            chapters.append((_clean_title(lines[a]) or f"Capítulo {len(chapters) + 1}", "\n".join(lines[a + 1:b])))
    else:
        paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
        if len(paras) < 2:
            paras = [p.strip() for p in text.splitlines() if p.strip()]
        for p in paras:
            first = re.split(r"(?<=[.!?…])\s", p)[0]
            title = " ".join(first.split()[:7])
            chapters.append((title + ("…" if len(first.split()) > 7 else ""), p))
    # instruções entre colchetes/parênteses não são faladas
    out = []
    for title, body in chapters:
        spoken = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", body)
        tokens = [n for n in (_normalize(w) for w in spoken.split()) if n]
        if tokens:
            out.append((title, tokens))
    return out


def align(copy_chapters, words, duration):
    """Casa cada capítulo da copy com a fala da timeline."""
    trans = [(_normalize(w.text), w) for w in words]
    trans = [(n, w) for n, w in trans if n]
    tokens = [n for n, _ in trans]
    flat, owner = [], []
    for i, (_, toks) in enumerate(copy_chapters):
        flat += toks
        owner += [i] * len(toks)
    sm = SequenceMatcher(None, flat, tokens, autojunk=False)
    first = {}       # capítulo -> índice (na fala) da primeira palavra casada dele
    matched = Counter()
    for b in sm.get_matching_blocks():
        if not b.size:
            continue
        for k in range(b.size):
            ch = owner[b.a + k]
            matched[ch] += 1
            # um bloco de 1 palavra solta ("de", "o") não marca o começo de um capítulo
            if ch not in first and b.size >= 2:
                first[ch] = b.b + k
    chapters, last = [], -1
    for i, (title, toks) in enumerate(copy_chapters):
        score = matched[i] / max(1, len(toks))
        idx = first.get(i)
        if idx is None or idx <= last or score < 0.15:
            chapters.append(Chapter(-1, -1, title, score, found=False))
            continue
        last = idx
        w = trans[idx][1]
        prev_end = trans[idx - 1][1].end if idx > 0 else 0.0
        start = max(prev_end, w.start - 0.15) if idx > 0 else 0.0
        chapters.append(Chapter(start, 0, title, score))
    return _close(chapters, duration)


# ---------- automático ----------
def _content(tokens):
    return [t for t in tokens if t not in STOPWORDS and len(t) > 2 and not t.isdigit()]


def _cosine(a, b):
    if not a or not b:
        return 0.0
    dot = sum(a[k] * b.get(k, 0) for k in a)
    return dot / (math.sqrt(sum(v * v for v in a.values())) * math.sqrt(sum(v * v for v in b.values())))


def auto(words, duration, avg_len=60.0, window=40):
    """Capítulos por mudança de assunto. avg_len: duração média desejada (s)."""
    if not words:
        return []
    norm = [_normalize(w.text) for w in words]
    spelled = {}   # forma normalizada -> como foi falada (com acento), para o nome do capítulo
    for w, n in zip(words, norm):
        spelled.setdefault(n, w.text.strip(".,!?…;:\"'").lower())
    # candidatos: fim de frase (pontuação) ou pausa de respiro
    cands = [i for i in range(1, len(words))
             if words[i].start - words[i - 1].end >= 0.5 or words[i - 1].text[-1:] in ".?!…"]
    sims = []
    for i in cands:
        left = Counter(_content(norm[max(0, i - window):i]))
        right = Counter(_content(norm[i:i + window]))
        sims.append(_cosine(left, right))
    # profundidade do "vale": quanto a semelhança cai em relação aos picos dos dois lados
    depth = []
    for k, s in enumerate(sims):
        lmax = max(sims[max(0, k - 6):k + 1])
        rmax = max(sims[k:k + 7])
        pause = min(1.0, words[cands[k]].start - words[cands[k] - 1].end)
        depth.append((lmax - s) + (rmax - s) + 0.15 * pause)
    count = max(1, int(round(duration / max(10.0, avg_len))))
    min_gap = max(8.0, avg_len * 0.45)
    chosen = []
    for k in sorted(range(len(cands)), key=lambda k: -depth[k]):
        if len(chosen) >= count - 1:
            break
        t = words[cands[k]].start
        if t < min_gap or duration - t < min_gap or any(abs(t - c) < min_gap for c in chosen):
            continue
        chosen.append(t)
    starts = [0.0] + sorted(chosen)
    chapters = []
    for n, s in enumerate(starts):
        e = starts[n + 1] if n + 1 < len(starts) else duration
        part = [norm[i] for i, w in enumerate(words) if s <= w.start < e]
        chapters.append(Chapter(s, e, f"Capítulo {n + 1}" + _keywords(part, norm, spelled)))
    return chapters


def _keywords(part, everything, spelled, n=3):
    """As palavras mais típicas do trecho (frequentes nele, raras no resto) viram o nome do capítulo."""
    here = Counter(_content(part))
    total = Counter(_content(everything))
    ranked = sorted(here, key=lambda k: -(here[k] ** 1.5 / total[k]))
    picks = [k for k in ranked if here[k] >= 2][:n]
    return (" · " + ", ".join(spelled.get(k, k) for k in picks)) if picks else ""


def _close(chapters, duration):
    """Fim de cada capítulo = começo do próximo encontrado."""
    found = [c for c in chapters if c.found]
    if found:
        found[0].start = 0.0
    for a, b in zip(found, found[1:]):
        a.end = b.start
    if found:
        found[-1].end = duration
    return chapters


def fmt(t):
    t = max(0, int(round(t)))
    return f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60:02d}:{t % 60:02d}"
