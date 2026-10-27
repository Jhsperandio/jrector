"""Curvas de animação do SpeedRamp: Bezier com vários pontos, Back, Elastic e Bounce.

Toda curva vai de (0, 0) a (1, 1): x é o tempo entre dois keyframes e y é quanto do caminho entre o valor
do primeiro e o do segundo já foi percorrido (y pode passar de 1 ou ficar abaixo de 0: é o "overshoot").
"""
import math
from dataclasses import dataclass, field


@dataclass
class Point:
    x: float
    y: float
    hin: tuple = (-0.15, 0.0)    # alça de entrada (relativa ao ponto)
    hout: tuple = (0.15, 0.0)    # alça de saída (relativa ao ponto)


@dataclass
class Curve:
    mode: str = "bezier"                     # bezier | back | elastic | bounce
    points: list = field(default_factory=list)
    direction: str = "out"                   # in | out | inout (Back, Elastic, Bounce)
    amp: float = 1.0                         # Elastic: amplitude / Back: força do overshoot
    freq: float = 3.0                        # Elastic: oscilações
    decay: float = 6.0                       # Elastic: quão rápido acalma
    bounces: int = 3                         # Bounce: quicadas

    def to_dict(self):
        return {"mode": self.mode, "direction": self.direction, "amp": self.amp, "freq": self.freq,
                "decay": self.decay, "bounces": self.bounces,
                "points": [[p.x, p.y, list(p.hin), list(p.hout)] for p in self.points]}

    @staticmethod
    def from_dict(d):
        c = Curve(mode=d.get("mode", "bezier"), direction=d.get("direction", "out"), amp=d.get("amp", 1.0),
                  freq=d.get("freq", 3.0), decay=d.get("decay", 6.0), bounces=int(d.get("bounces", 3)))
        c.points = [Point(x, y, tuple(hi), tuple(ho)) for x, y, hi, ho in d.get("points", [])]
        if c.mode == "bezier" and len(c.points) < 2:
            c.points = bezier(0.42, 0.0, 0.58, 1.0).points
        return c

    def copy(self):
        return Curve.from_dict(self.to_dict())


def bezier(x1, y1, x2, y2):
    """Curva de 2 pontos como no CSS: cubic-bezier(x1, y1, x2, y2)."""
    return Curve("bezier", [Point(0.0, 0.0, (0.0, 0.0), (x1, y1)), Point(1.0, 1.0, (x2 - 1.0, y2 - 1.0), (0.0, 0.0))])


# ---------- avaliação ----------
def _cubic(a, b, c, d, s):
    m = 1 - s
    return m * m * m * a + 3 * m * m * s * b + 3 * m * s * s * c + s * s * s * d


def _segment_y(p0, p1, u):
    """y no tempo u dentro de um trecho Bezier entre dois pontos (acha o s que dá x = u)."""
    x0, y0 = p0.x, p0.y
    x3, y3 = p1.x, p1.y
    # alças presas dentro do trecho no eixo do tempo: a curva nunca "volta no tempo"
    x1 = min(max(x0 + p0.hout[0], x0), x3)
    x2 = min(max(x3 + p1.hin[0], x0), x3)
    y1, y2 = y0 + p0.hout[1], y3 + p1.hin[1]
    lo, hi = 0.0, 1.0
    for _ in range(40):
        mid = (lo + hi) / 2
        if _cubic(x0, x1, x2, x3, mid) < u:
            lo = mid
        else:
            hi = mid
    return _cubic(y0, y1, y2, y3, (lo + hi) / 2)


def _ease_out(curve, t):
    if curve.mode == "back":
        s = 1.70158 * max(0.0, curve.amp)
        t -= 1
        return t * t * ((s + 1) * t + s) + 1
    if curve.mode == "elastic":
        if t <= 0:
            return 0.0
        # mola amortecida; amp aumenta ou diminui só as oscilações (o começo continua saindo de 0)
        swing = 1 + (curve.amp - 1) * min(1.0, t * 4)
        return 1 - math.exp(-curve.decay * t) * math.cos(2 * math.pi * curve.freq * t) * swing
    if curve.mode == "bounce":
        n = max(1, int(curve.bounces))
        # quicadas cada vez menores: cada uma tem 1/4 da altura e metade da duração da anterior
        widths = [1.0] + [0.5 ** k for k in range(1, n + 1)]
        total = widths[0] / 2 + sum(widths[1:])
        pos = t * total
        if pos < widths[0] / 2:
            x = pos / (widths[0] / 2)
            return x * x
        pos -= widths[0] / 2
        for k, w in enumerate(widths[1:], start=1):
            if pos <= w:
                x = pos / w * 2 - 1
                return 1 - (0.25 ** k) * (1 - x * x)
            pos -= w
        return 1.0
    return t


def value(curve, u):
    """y da curva no tempo u (0–1)."""
    u = min(1.0, max(0.0, u))
    if curve.mode == "bezier":
        pts = sorted(curve.points, key=lambda p: p.x)
        for a, b in zip(pts, pts[1:]):
            if u <= b.x:
                return _segment_y(a, b, u) if b.x > a.x else b.y
        return pts[-1].y
    if curve.direction == "in":
        return 1 - _ease_out(curve, 1 - u)
    if curve.direction == "inout":
        return (1 - _ease_out(curve, 1 - 2 * u)) / 2 if u < 0.5 else (1 + _ease_out(curve, 2 * u - 1)) / 2
    return _ease_out(curve, u)


def sample(curve, n=600):
    """Tabela com n + 1 valores de y para u = 0, 1/n, …, 1 (o que vai para o Premiere)."""
    ys = [value(curve, i / n) for i in range(n + 1)]
    ys[0], ys[-1] = 0.0, 1.0   # os keyframes originais ficam exatamente onde estavam
    return ys


def speed(ys):
    """Velocidade (derivada) a partir da tabela, para o gráfico de velocidade."""
    n = len(ys) - 1
    return [(ys[min(n, i + 1)] - ys[max(0, i - 1)]) * n / (2 if 0 < i < n else 1) for i in range(n + 1)]


# ---------- presets de fábrica ----------
def builtin_presets():
    out = [
        ("Linear", Curve("bezier", [Point(0, 0, (0, 0), (0.33, 0.33)), Point(1, 1, (-0.33, -0.33), (0, 0))])),
        ("Suave", bezier(0.42, 0.0, 0.58, 1.0)),
        ("Entrada", bezier(0.6, 0.0, 1.0, 1.0)),
        ("Saída", bezier(0.0, 0.0, 0.4, 1.0)),
        ("Forte", bezier(0.85, 0.0, 0.15, 1.0)),
        ("Speed ramp", Curve("bezier", [Point(0, 0, (0, 0), (0.06, 0.38)), Point(0.5, 0.5, (-0.3, 0.0), (0.3, 0.0)),
                                        Point(1, 1, (-0.06, -0.38), (0, 0))])),
        ("Ramp rápido", Curve("bezier", [Point(0, 0, (0, 0), (0.02, 0.45)), Point(0.5, 0.5, (-0.4, 0.0), (0.4, 0.0)),
                                         Point(1, 1, (-0.02, -0.45), (0, 0))])),
        ("Back", Curve("back", direction="out", amp=1.0)),
        ("Elastic", Curve("elastic", direction="out", amp=1.0, freq=3.0, decay=6.0)),
        ("Bounce", Curve("bounce", direction="out", bounces=3)),
    ]
    return out
