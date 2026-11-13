"""Análise de áudio e detecção de silêncio (usa ffmpeg/ffprobe)."""
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass

STEP = 0.01          # janela de análise: 10 ms
SAMPLE_RATE = 48000  # mede em 48 kHz: abaixo disso os agudos ("s", "f", "x") somem e parecem silêncio
FLOOR_DB = -100.0    # valor usado para silêncio digital (-inf)

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def find_tool(name, configured=""):
    if configured and os.path.isfile(configured):
        return configured
    if configured:
        sibling = os.path.join(os.path.dirname(configured), name + (".exe" if sys.platform == "win32" else ""))
        if os.path.isfile(sibling):
            return sibling
    # Versão .exe: procura o ffmpeg na mesma pasta do executável (ou numa subpasta "ffmpeg").
    if getattr(sys, "frozen", False):
        base = os.path.dirname(sys.executable)
        # o Downloader fica em C:\AutoCut\Downloader e usa o ffmpeg do AutoCut (C:\AutoCut\ffmpeg)
        for folder in (base, os.path.join(base, "ffmpeg"), os.path.join(os.path.dirname(base), "ffmpeg")):
            candidate = os.path.join(folder, name + ".exe")
            if os.path.isfile(candidate):
                return candidate
    return shutil.which(name)


@dataclass
class MediaInfo:
    path: str
    duration: float
    has_video: bool
    fps: float
    width: int
    height: int
    sample_rate: int
    channels: int
    timecode: str


def _parse_rate(text):
    try:
        num, den = text.split("/")
        num, den = float(num), float(den)
        return num / den if den else 0.0
    except (ValueError, AttributeError):
        return 0.0


NO_AUDIO = "O arquivo não tem trilha de áudio."


def probe(path, ffprobe):
    out = subprocess.run(
        [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
        capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=_NO_WINDOW,
    )
    if out.returncode != 0:
        raise RuntimeError("ffprobe falhou: " + out.stderr.strip())
    data = json.loads(out.stdout)
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if audio is None:
        raise RuntimeError(NO_AUDIO)
    fmt = data.get("format", {})
    duration = float(fmt.get("duration") or audio.get("duration") or 0)
    # câmeras (Sony, Canon…) guardam o timecode numa trilha de dados "tmcd", não na de vídeo
    timecode = (fmt.get("tags", {}).get("timecode")
                or (video or {}).get("tags", {}).get("timecode")
                or next((s["tags"]["timecode"] for s in streams if s.get("tags", {}).get("timecode")), None)
                or "00:00:00:00")
    return MediaInfo(
        path=path,
        duration=duration,
        has_video=video is not None,
        fps=_parse_rate(video.get("r_frame_rate")) if video else 0.0,
        width=int(video.get("width", 1920)) if video else 1920,
        height=int(video.get("height", 1080)) if video else 1080,
        sample_rate=int(audio.get("sample_rate", 48000)),
        channels=int(audio.get("channels", 2)),
        timecode=timecode,
    )


def analyze_levels(info, ffmpeg, progress=None, cancelled=None):
    """Retorna uma lista com o volume RMS (dBFS) de cada janela de 10 ms."""
    af = (f"aformat=sample_fmts=flt:sample_rates={SAMPLE_RATE}:channel_layouts=mono,"
          f"asetnsamples=n={int(SAMPLE_RATE * STEP)},"
          "astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=RMS_level,"
          "ametadata=mode=print:key=lavfi.astats.Overall.RMS_level:file=-")
    cmd = [ffmpeg, "-v", "error", "-nostdin", "-i", info.path, "-map", "0:a:0", "-vn", "-af", af, "-f", "null", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace", creationflags=_NO_WINDOW)
    levels = []
    key = "lavfi.astats.Overall.RMS_level="
    total = max(1, int(info.duration / STEP))
    for line in proc.stdout:
        if not line.startswith(key):
            continue
        value = line[len(key):].strip()
        try:
            db = float(value)
        except ValueError:
            db = FLOOR_DB
        levels.append(max(FLOOR_DB, db) if db == db else FLOOR_DB)
        if progress and len(levels) % 2000 == 0:
            progress(min(1.0, len(levels) / total))
        if cancelled and cancelled():
            proc.kill()
            raise RuntimeError("Análise cancelada.")
    err = proc.stderr.read()
    if proc.wait() != 0:
        raise RuntimeError("ffmpeg falhou: " + err.strip())
    if not levels:
        raise RuntimeError("Não foi possível ler o volume do áudio.")
    levels = Levels(levels)
    levels.speech = speech_regions(info, ffmpeg, cancelled)
    if progress:
        progress(1.0)
    return levels


class Levels(list):
    """Volumes de 10 ms + .speech: os trechos com fala (detector de voz) ou None se ele não rodou."""
    speech = None


VAD_RATE, VAD_WIN = 16000, 512          # o Silero lê 16 kHz em janelas de 32 ms
VAD_ON, VAD_OFF = 0.5, 0.35             # entra na fala acima de 0.5, sai abaixo de 0.35
VAD_CHUNK = VAD_WIN * 1875              # ~60 s de áudio por vez (memória baixa em vídeos longos)


def speech_regions(info, ffmpeg, cancelled=None):
    """Trechos com fala, pelo detector de voz Silero que já vem com o faster-whisper.

    O volume sozinho confunde o fim de uma frase dita baixo (ou a última palavra isolada entre duas pausas) com
    silêncio; o detector de voz não. Devolve [(início, fim)] em segundos, ou None se o detector não estiver
    disponível (aí o corte volta a ser só pelo volume, como antes).
    """
    try:
        import numpy as np
        from faster_whisper.vad import get_vad_model
        model = get_vad_model()
    except Exception:  # noqa: BLE001 - sem onnxruntime/modelo: segue só com o volume
        return None
    cmd = [ffmpeg, "-v", "error", "-nostdin", "-i", info.path, "-map", "0:a:0", "-vn", "-ac", "1",
           "-ar", str(VAD_RATE), "-f", "f32le", "-"]
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=_NO_WINDOW)
    except OSError:
        return None
    probs = []
    try:
        while True:
            raw = proc.stdout.read(VAD_CHUNK * 4)
            if not raw:
                break
            audio = np.frombuffer(raw, dtype=np.float32)
            audio = np.pad(audio, (0, (-len(audio)) % VAD_WIN))
            probs.append(np.asarray(model(audio)).reshape(-1))
            if cancelled and cancelled():
                proc.kill()
                raise RuntimeError("Análise cancelada.")
    except RuntimeError:
        raise
    except Exception:  # noqa: BLE001 - qualquer falha do detector: só o volume
        proc.kill()
        return None
    proc.wait()
    if not probs:
        return None
    win = VAD_WIN / VAD_RATE
    out, start, on = [], 0.0, False
    for i, pr in enumerate(np.concatenate(probs)):
        if not on and pr >= VAD_ON:
            on, start = True, i * win
        elif on and pr < VAD_OFF:
            on = False
            out.append([start, i * win])
    if on:
        out.append([start, len(np.concatenate(probs)) * win])
    merged = []
    for s, e in out:   # respiros de menos de 100 ms dentro da frase continuam fala
        if merged and s - merged[-1][1] < 0.1:
            merged[-1][1] = e
        else:
            merged.append([s, e])
    return [(s, e) for s, e in merged if e - s >= 0.06]


SPEECH_PRE, SPEECH_POST = 0.25, 0.08   # folga antes/depois da fala que nenhum corte pode invadir (s): o detector
# de voz percebe o começo da fala com 100–250 ms de atraso, então a folga antes é maior
SNAP = 0.04           # quanto a ponta do corte pode andar para cair no ponto mais quieto (s)
LOUD_KEEP = 0.06      # trecho entre duas pausas com pelo menos isso acima do volume máximo é fala: não vira corte (s)


def _outside_speech(silences, speech, pre=SPEECH_PRE, post=SPEECH_POST):
    """Tira da lista de silêncios tudo o que encosta na fala (com folga): o corte nunca come palavra."""
    out, j = [], 0
    for s, e in silences:
        while j < len(speech) and speech[j][1] + post <= s:
            j += 1
        pos, k = s, j
        while k < len(speech) and speech[k][0] - pre < e:
            a, b = speech[k][0] - pre, speech[k][1] + post
            if a > pos:
                out.append([pos, a])
            pos = max(pos, b)
            k += 1
        if e > pos:
            out.append([pos, e])
    return out


def _quietest(levels, t0, t1):
    """Começo da janela de 10 ms mais quieta entre t0 e t1 (onde cortar não estala)."""
    i0, i1 = max(0, int(round(t0 / STEP))), min(len(levels), int(round(t1 / STEP)))
    if i1 - i0 < 2:
        return t0
    i = min(range(i0, i1), key=lambda k: levels[k])
    return i * STEP


@dataclass
class Params:
    min_db: float = -40.0        # abaixo disso começa o silêncio
    max_db: float = -30.0        # acima disso a fala volta
    min_silence: float = 0.5     # silêncios mais curtos que isso não são cortados
    min_gap: float = 0.3         # intervalo mínimo entre cortes (fala menor é unida ao corte)
    pad_before: float = 0.10     # margem mantida antes da fala recomeçar
    pad_after: float = 0.15      # margem mantida depois da fala terminar
    protect_speech: bool = False  # True: fala do detector de voz nunca é cortada, mesmo abaixo do volume mínimo


def detect_silences(levels, p, duration=None):
    return detect(levels, p, duration)[0]


def detect(levels, p, duration=None):
    """Detecta silêncios com histerese: entra abaixo de min_db, sai acima de max_db.

    Retorna (cortes, margens): as margens são os pedaços de silêncio mantidos como respiro.
    """
    lo, hi = sorted((p.min_db, p.max_db))
    total = duration if duration else len(levels) * STEP
    raw = []
    silent, start = False, 0
    for i, db in enumerate(levels):
        if not silent and db < lo:
            silent, start = True, i
        elif silent and db > hi:
            silent = False
            raw.append([start * STEP, i * STEP])
    if silent:
        raw.append([start * STEP, total])

    # Intervalo entre cortes: trechos curtos demais entre dois silêncios viram parte do corte (estalos, respiros)…
    # … só se o trecho não for fala pelo volume: com mais de LOUD_KEEP acima do volume máximo ele fica (palavra curta)
    merged = []
    for s, e in raw:
        if merged and s - merged[-1][1] < p.min_gap:
            i0, i1 = int(merged[-1][1] / STEP), int(s / STEP)
            loud = sum(1 for db in levels[i0:i1] if db > hi) * STEP
            if loud < LOUD_KEEP:
                merged[-1][1] = e
                continue
        merged.append([s, e])
    # … mas fala de verdade (detector de voz) nunca: a última palavra de uma frase dita baixo ou isolada entre
    # duas pausas era engolida pelo corte. Sem o detector, fica como antes (só o volume).
    speech = getattr(levels, "speech", None)
    if speech and p.protect_speech:   # desligado: tudo abaixo do volume mínimo vira corte
        merged = _outside_speech(merged, speech)

    result, margins = [], []
    for s, e in merged:
        if e - s < p.min_silence:
            continue
        cs = s if s <= 0 else s + p.pad_after
        ce = e if e >= total else e - p.pad_before
        if ce - cs > STEP:
            # as pontas caem no ponto mais quieto ali perto (dentro do silêncio): sem estalo no corte
            if cs > 0:
                cs = _quietest(levels, cs, min(cs + SNAP, ce - STEP))
            if ce < total:
                ce = _quietest(levels, max(ce - SNAP, cs + STEP), ce)
            cs, ce = max(0.0, cs), min(total, ce)
            if ce - cs <= STEP:
                continue
            result.append((cs, ce))
            if cs > s:
                margins.append((s, cs))
            if e > ce:
                margins.append((ce, min(total, e)))
    return result, margins


ISLAND_MAX = 0.20     # pedaço mantido mais curto que isso, sem fala, entra no corte (s)
ISLAND_ANY = 0.06     # pedaço mantido mais curto que isso entra no corte de qualquer jeito (s)


def tidy_cuts(cuts, levels, duration):
    """Limpa a lista final de cortes (silêncios + repetições + erros + versão curta) para a fala não picotar: pedaço
    mantido muito curto entre dois cortes (resto de pausa, respiração) entra no corte."""
    # (as pontas ficam onde estão: medido com os tempos de palavra do Whisper, mover a ponta para o "ponto mais
    # quieto" em volta cortava mais palavras ao meio do que deixar no meio do intervalo entre elas)
    if not cuts:
        return cuts
    speech = getattr(levels, "speech", None) or []
    out = sorted([s, e] for s, e in cuts if e - s > STEP)
    merged = []
    for s, e in out:
        if merged:
            gap0, gap1 = merged[-1][1], s
            talk = sum(max(0.0, min(gap1, b) - max(gap0, a)) for a, b in speech)
            if gap1 - gap0 <= ISLAND_ANY or (gap1 - gap0 < ISLAND_MAX and talk < 0.05):
                merged[-1][1] = max(merged[-1][1], e)
                continue
        merged.append([s, e])
    return [(s, e) for s, e in merged]


def keep_segments(silences, duration):
    """Complemento dos silêncios: lista de (início, fim, ativo)."""
    segs, pos = [], 0.0
    for s, e in silences:
        if s > pos:
            segs.append((pos, s, True))
        segs.append((s, e, False))
        pos = e
    if pos < duration:
        segs.append((pos, duration, True))
    return segs


def suggest_thresholds(levels):
    """Sugere volume mínimo/máximo a partir do ruído de fundo e do nível da fala."""
    vals = sorted(v for v in levels if v > FLOOR_DB + 1)
    if len(vals) < 10:
        return -40.0, -30.0
    noise = vals[int(len(vals) * 0.10)]
    speech = vals[int(len(vals) * 0.70)]
    span = max(6.0, speech - noise)
    return round(noise + span * 0.30), round(noise + span * 0.50)
