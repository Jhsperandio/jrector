"""Versão curta com IA: o Claude lê a transcrição (frase a frase, com o tempo de cada uma) e escolhe o que tirar
para o vídeo chegar à duração pedida, mantendo o sentido. Só tira frases inteiras e nunca muda a ordem.

O resultado são trechos (AiCut) que entram nos cortes do Autocut como as repetições e os erros de fala: aparecem na
onda, dá para ligar/desligar antes de aplicar, e o "Aplicar no Premiere" leva junto.

A chave da API fica em <dados>/claude_key.bin, criptografada pelo Windows (DPAPI) para este usuário; a variável
ANTHROPIC_API_KEY, se existir, tem prioridade.
"""
import ctypes
import json
import os
from ctypes import wintypes
from dataclasses import dataclass

from . import paths, repeats

MODEL = "claude-opus-5-5"
KEY_FILE = os.path.join(paths.DATA_DIR, "claude_key.bin")
KEY_URL = "https://console.anthropic.com/settings/keys"

SYSTEM = """Você é um editor de vídeo experiente. Recebe a transcrição de um vídeo falado, dividida em frases \
numeradas com o tempo de cada uma, e decide quais frases tirar para fazer uma versão mais curta.

Regras:
- Só tire frases inteiras. Nunca mude a ordem nem reescreva nada: o vídeo é cortado, não remontado.
- A versão curta precisa continuar fazendo sentido para quem assiste: sem frases soltas, sem referências a algo \
que foi tirado, sem cortar uma ideia no meio.
- Mantenha o gancho do começo e a conclusão (ou a chamada final), a não ser que o objetivo diga outra coisa.
- Tire primeiro o que menos faz falta: desvios do assunto, explicações repetidas, exemplos a mais, enrolação, \
frases que só preparam outra frase.
- Chegue o mais perto possível da duração pedida (some as durações das frases que você tira). Se para chegar \
nela o vídeo perderia o sentido, pare antes e diga isso no resumo.
- Se o editor descrever um objetivo, ele vale mais que as regras acima.
- Responda em português, com o motivo de cada frase tirada em poucas palavras."""

SCHEMA = {
    "type": "object",
    "properties": {
        "remove": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "integer"}, "reason": {"type": "string"}},
                "required": ["id", "reason"],
                "additionalProperties": False,
            },
        },
        "summary": {"type": "string"},
    },
    "required": ["remove", "summary"],
    "additionalProperties": False,
}


@dataclass
class Segment:
    id: int
    start: float
    end: float
    text: str


@dataclass
class AiCut:
    start: float
    end: float
    text: str
    reason: str
    active: bool = True


def segments(words, gap=0.45):
    """Frases da transcrição (as mesmas das repetições), numeradas a partir de 1."""
    out = []
    for i, p in enumerate(repeats.phrases(words, gap), 1):
        out.append(Segment(i, p.words[0].start, p.words[-1].end, " ".join(w.text.strip() for w in p.words)))
    return out


def _clock(t):
    m, s = divmod(max(0.0, t), 60)
    return f"{int(m):02d}:{s:04.1f}"


def to_cuts(segs, remove, total):
    """Frases tiradas -> trechos de corte. Cada corte vai até o meio da pausa de cada lado, para não sobrar um
    pedaço de silêncio entre duas frases que ficam; frases vizinhas tiradas viram um corte só."""
    reasons = {r["id"]: r.get("reason", "") for r in remove}
    out = []
    for k, s in enumerate(segs):
        if s.id not in reasons:
            continue
        a = s.start if k == 0 else (segs[k - 1].end + s.start) / 2
        b = total if k == len(segs) - 1 else (s.end + segs[k + 1].start) / 2
        if out and abs(out[-1].end - a) < 1e-6:
            prev = out[-1]
            why = prev.reason if reasons[s.id] in prev.reason.split("; ") else prev.reason + "; " + reasons[s.id]
            out[-1] = AiCut(prev.start, b, prev.text + " " + s.text, why)
        else:
            out.append(AiCut(a, b, s.text, reasons[s.id]))
    return out


class AiError(RuntimeError):
    pass


# ---------- offline: resumo automático, sem internet e sem custo ----------
STOPWORDS = set("""a o e é de do da dos das em no na nos nas um uma uns umas que se por para pra pro com sem como
mais mas ou ao aos à às eu tu ele ela nós vós eles elas você vocês me te lhe nos vos lhes meu minha seu sua nosso
nossa isso isto aquilo esse essa este esta aquele aquela aqui ali lá já não sim só também muito muita bem então
porque quando onde quem qual quais foi ser ter tem está estou estão era são vai vou vamos fazer faz tipo né aí daí
assim ainda até sobre entre depois antes agora gente coisa coisas lo la le les the and of to in is it you that for
on with this be are was i we they he she el los las y es un una por con para lo""".split())


def _tokens(text):
    out = []
    for w in text.lower().replace("’", "'").split():
        w = repeats._normalize(w)
        if len(w) > 2 and w not in STOPWORDS:
            out.append(w[:6])   # radical simples: "editar", "editando", "edição" ficam próximos
    return out


def summarize(segs, total, current_final, target):
    """Escolhe as frases que saem sem IA externa: dá a cada frase uma nota pelo quanto ela se liga ao resto do
    vídeo (TextRank sobre TF-IDF) e tira primeiro as repetidas e as de nota mais baixa, até chegar à duração alvo.
    Mantém a primeira e a última frase (gancho e fechamento). Devolve (cortes, resumo)."""
    import numpy as np

    # unidades = frases completas (até o ponto final): o Whisper quebra a fala em pedaços nas pausas, e tirar só
    # um pedaço deixava a frase pela metade
    units, cur = [], []
    for k, s in enumerate(segs):
        cur.append(s)
        nxt = segs[k + 1] if k + 1 < len(segs) else None
        if s.text.rstrip()[-1:] in ".?!" or nxt is None or nxt.start - s.end > 1.2:
            units.append(cur)
            cur = []
    full = segs
    segs = [Segment(i, u[0].start, u[-1].end, " ".join(x.text for x in u)) for i, u in enumerate(units)]
    n = len(segs)
    need = max(0.0, current_final - target)
    if n < 3 or need <= 0:
        return [], "Nada a tirar: o vídeo já está na duração pedida." if need <= 0 else "Fala curta demais."
    docs = [_tokens(s.text) for s in segs]
    vocab = {w: i for i, w in enumerate(sorted({w for d in docs for w in d}))}
    if not vocab:
        return [], "Não deu para ler o texto da fala."
    tf = np.zeros((n, len(vocab)))
    for i, d in enumerate(docs):
        for w in d:
            tf[i, vocab[w]] += 1
    idf = np.log((1 + n) / (1 + (tf > 0).sum(0))) + 1
    m = tf * idf
    norm = np.linalg.norm(m, axis=1, keepdims=True)
    m = np.divide(m, norm, out=np.zeros_like(m), where=norm > 0)
    sim = m @ m.T
    np.fill_diagonal(sim, 0.0)
    # TextRank: frases ligadas a muitas outras são centrais para o assunto
    w = sim / np.maximum(sim.sum(1, keepdims=True), 1e-9)
    score = np.ones(n) / n
    for _ in range(50):
        score = 0.15 / n + 0.85 * w.T @ score
    dur = np.array([s.end - s.start for s in segs])
    keep_always = {0, n - 1}
    removed, reasons, gone = set(), {}, 0.0
    # 1) repetidas: a mais fraca de cada par muito parecido sai primeiro
    pairs = sorted(((sim[i, j], i, j) for i in range(n) for j in range(i + 1, n) if sim[i, j] >= 0.5), reverse=True)
    for _, i, j in pairs:
        if gone >= need:
            break
        weak, strong = (i, j) if score[i] < score[j] else (j, i)
        if weak in keep_always or weak in removed or strong in removed:
            continue
        removed.add(weak)
        reasons[segs[weak].id] = f"repete o que foi dito em {_clock(segs[strong].start)}"
        gone += dur[weak]
    # 2) depois, as que menos se ligam ao resto (nota por segundo: frase longa e fraca sai antes)
    for i in sorted(range(n), key=lambda k: score[k]):
        if gone >= need:
            break
        if i in keep_always or i in removed:
            continue
        removed.add(i)
        reasons[segs[i].id] = "pouco ligada ao resto do assunto"
        gone += dur[i]
    # 3) frase curta que só anuncia a seguinte ("agora vamos falar de…") não fica sozinha: sai junto com ela
    for i in range(1, n - 1):
        if i not in removed and i + 1 in removed and dur[i] < 3.0 and len(docs[i]) <= 7:
            removed.add(i)
            reasons[segs[i].id] = "anuncia a frase que saiu"
    remove = [{"id": x.id, "reason": reasons[segs[i].id]} for i in sorted(removed) for x in units[i]]
    cuts = to_cuts(full, remove, total)
    rep = sum(1 for i in removed if reasons[segs[i].id].startswith("repete"))
    summary = (f"Resumo automático (offline): {len(removed)} frase(s) a menos"
               + (f", {rep} repetida(s)" if rep else "") + ". Confira na onda: ele não entende o vídeo como uma IA.")
    return cuts, summary


def plan(segs, total, current_final, target, goal, api_key):
    """Pergunta ao Claude o que tirar. Devolve (cortes, resumo). Levanta AiError com uma mensagem para o usuário."""
    import anthropic

    lines = "\n".join(f"[{s.id}] {_clock(s.start)}–{_clock(s.end)} ({s.end - s.start:.1f}s) {s.text}" for s in segs)
    ask = (f"Duração do vídeo: {_clock(total)}. Depois dos cortes de silêncio que já existem ele fica com "
           f"{_clock(current_final)}.\nDuração que o editor quer: {_clock(target)} (tire cerca de "
           f"{max(0.0, current_final - target):.0f}s de fala).\n"
           + (f"Objetivo do editor: {goal.strip()}\n" if goal.strip() else "")
           + f"\nTranscrição:\n{lines}")
    client = anthropic.Anthropic(api_key=api_key, timeout=180.0, max_retries=2)
    try:
        resp = client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",   # se o modelo recusar, outro modelo continua na mesma chamada
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
            system=SYSTEM,
            messages=[{"role": "user", "content": ask}],
        )
    except anthropic.AuthenticationError:
        raise AiError("A chave da API não foi aceita. Confira a chave em console.anthropic.com.")
    except anthropic.PermissionDeniedError:
        raise AiError("Essa chave não tem permissão para usar o Claude.")
    except anthropic.RateLimitError:
        raise AiError("Limite de uso da API atingido. Tente de novo em um minuto.")
    except anthropic.APIConnectionError:
        raise AiError("Sem conexão com a API do Claude. Confira a internet.")
    except anthropic.APIStatusError as e:
        raise AiError(f"A API do Claude respondeu com erro ({e.status_code}).")
    if resp.stop_reason == "refusal":
        raise AiError("O Claude recusou esse pedido.")
    if resp.stop_reason == "max_tokens":
        raise AiError("A resposta do Claude veio cortada. Tente com um vídeo menor.")
    text = next((b.text for b in resp.content if b.type == "text"), "")
    try:
        data = json.loads(text)
    except ValueError:
        raise AiError("A resposta do Claude não veio no formato esperado.")
    ids = {s.id for s in segs}
    remove = [r for r in data.get("remove", []) if r.get("id") in ids]
    return to_cuts(segs, remove, total), data.get("summary", "")


# ---------- chave da API (criptografada pelo Windows para este usuário) ----------
class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data, protect):
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(data, len(data))
    blob_in, blob_out = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), _Blob()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    if not fn(ctypes.byref(blob_in), None, None, None, None, 0x1, ctypes.byref(blob_out)):   # UI_FORBIDDEN
        raise OSError("DPAPI falhou")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def load_key():
    env = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if env:
        return env
    try:
        with open(KEY_FILE, "rb") as fh:
            return _dpapi(fh.read(), protect=False).decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def save_key(key):
    key = key.strip()
    os.makedirs(os.path.dirname(KEY_FILE), exist_ok=True)
    if not key:
        try:
            os.remove(KEY_FILE)
        except OSError:
            pass
        return
    with open(KEY_FILE, "wb") as fh:
        fh.write(_dpapi(key.encode("utf-8"), protect=True))
