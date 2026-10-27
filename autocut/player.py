"""Prévia de áudio: monta um WAV com o resultado (sem cortes, com cortes ou com crossfade) e toca."""
import math
import os
import subprocess
import sys
import tempfile
import time
import wave
from array import array

try:
    import winsound
except ImportError:  # fora do Windows a prévia fica indisponível
    winsound = None

from .engine import _NO_WINDOW

SR = 44100
MAX_OUT = 120.0   # segundos de áudio montados por vez (mantém a prévia rápida)
_slot = [0]       # alterna entre dois arquivos para não escrever no que está tocando


def _decode(ffmpeg, path, start, dur):
    cmd = [ffmpeg, "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", path,
           "-map", "0:a:0", "-vn", "-ac", "2", "-ar", str(SR), "-f", "s16le", "-"]
    out = subprocess.run(cmd, capture_output=True, creationflags=_NO_WINDOW)
    if out.returncode != 0:
        raise RuntimeError("ffmpeg falhou: " + out.stderr.decode("utf-8", "replace").strip())
    data = out.stdout[: len(out.stdout) // 4 * 4]
    pcm = array("h")
    pcm.frombytes(data)
    if sys.byteorder == "big":
        pcm.byteswap()
    return pcm


def _pieces(info, keep, start, mode):
    """Trechos da fonte (início, fim) que vão tocar, a partir de start, até MAX_OUT de saída."""
    if mode == "original":
        return [(start, min(info.duration, start + MAX_OUT))]
    pieces, acc = [], 0.0
    for s, e in keep:
        if e <= start:
            continue
        s = max(s, start)
        e = min(e, s + (MAX_OUT - acc))
        if e - s > 0.005:
            pieces.append((s, e))
            acc += e - s
        if acc >= MAX_OUT - 1e-6:
            break
    return pieces


def render(info, ffmpeg, keep, start, mode, xfade_seconds):
    """Monta a prévia. mode: original | cuts | xfade.

    Retorna (caminho do wav, mapa [(início na saída, início na fonte, duração)], duração da saída).
    O crossfade é centrado no corte e usa curvas de potência constante (como o Cross Fade +3dB).
    """
    pieces = _pieces(info, keep, start, mode)
    if not pieces:
        return None
    half = xfade_seconds / 2 if mode == "xfade" else 0.0
    src0 = max(0.0, pieces[0][0] - half)
    src1 = min(info.duration, pieces[-1][1] + half)
    pcm = _decode(ffmpeg, info.path, src0, src1 - src0)

    def idx(t):
        return max(0, min(len(pcm), int(round((t - src0) * SR)) * 2))

    halves = []
    for (a1, b1), (a2, b2) in zip(pieces, pieces[1:]):
        h = min(half, (b1 - a1) / 2, (b2 - a2) / 2, src1 - b1, a2 - src0)
        halves.append(max(0.0, h) if mode == "xfade" else 0.0)
    halves.append(0.0)

    out = array("h")
    timemap = []
    next_start = 0.0
    for i, (s, e) in enumerate(pieces):
        hb = halves[i - 1] if i > 0 else 0.0
        ha = halves[i]
        timemap.append((next_start, s, e - s))
        out.extend(pcm[idx(s + hb):idx(e - ha)])
        if ha > 0:
            a_part = pcm[idx(e - ha):idx(e + ha)]
            b0 = pieces[i + 1][0]
            b_part = pcm[idx(b0 - ha):idx(b0 + ha)]
            n = min(len(a_part), len(b_part)) // 2 * 2
            frames = max(1, n // 2 - 1)
            mixed = array("h", bytes(n * 2))
            for k in range(0, n, 2):
                f = (k // 2) / frames
                ga, gb = math.cos(f * math.pi / 2), math.sin(f * math.pi / 2)
                for ch in (k, k + 1):
                    v = a_part[ch] * ga + b_part[ch] * gb
                    mixed[ch] = 32767 if v > 32767 else -32768 if v < -32768 else int(v)
            overlap_start = len(out) / 2 / SR
            out.extend(mixed)
            next_start = overlap_start + (n / 2 / SR) / 2   # o corte fica no meio da sobreposição
        else:
            next_start = len(out) / 2 / SR

    dur = len(out) / 2 / SR
    _slot[0] ^= 1
    path = os.path.join(tempfile.gettempdir(), f"jrector_preview_{_slot[0]}.wav")
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(out.tobytes())
    return path, timemap, dur


def source_time(timemap, t):
    """Converte o tempo decorrido da prévia no tempo correspondente do arquivo original."""
    cur = timemap[0]
    for entry in timemap:
        if entry[0] <= t:
            cur = entry
        else:
            break
    out_start, src_start, dur = cur
    return src_start + min(max(0.0, t - out_start), dur)


class Player:
    def __init__(self):
        self.t0 = None
        self.duration = 0.0

    @staticmethod
    def available():
        return winsound is not None

    def play(self, path, duration):
        self.stop()
        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        self.t0, self.duration = time.monotonic(), duration

    def stop(self):
        if winsound is not None:
            winsound.PlaySound(None, 0)
        self.t0 = None

    def elapsed(self):
        return None if self.t0 is None else time.monotonic() - self.t0
