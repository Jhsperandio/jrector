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
    if progress:
        progress(1.0)
    return levels


@dataclass
class Params:
    min_db: float = -40.0        # abaixo disso começa o silêncio
    max_db: float = -30.0        # acima disso a fala volta
    min_silence: float = 0.5     # silêncios mais curtos que isso não são cortados
    min_gap: float = 0.3         # intervalo mínimo entre cortes (fala menor é unida ao corte)
    pad_before: float = 0.10     # margem mantida antes da fala recomeçar
    pad_after: float = 0.15      # margem mantida depois da fala terminar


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

    # Intervalo entre cortes: trechos de fala curtos demais entre dois silêncios viram parte do corte.
    merged = []
    for s, e in raw:
        if merged and s - merged[-1][1] < p.min_gap:
            merged[-1][1] = e
        else:
            merged.append([s, e])

    result, margins = [], []
    for s, e in merged:
        if e - s < p.min_silence:
            continue
        cs = s if s <= 0 else s + p.pad_after
        ce = e if e >= total else e - p.pad_before
        if ce - cs > STEP:
            cs, ce = max(0.0, cs), min(total, ce)
            result.append((cs, ce))
            if cs > s:
                margins.append((s, cs))
            if e > ce:
                margins.append((ce, min(total, e)))
    return result, margins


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
