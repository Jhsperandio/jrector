"""Exporta a timeline cortada em FCP 7 XML e EDL (importáveis no Premiere e no DaVinci Resolve).

Modos de silêncio:
  remove  — remove os silêncios e junta as falas
  disable — mantém os silêncios na timeline, desativados (para revisão)
  mute    — mantém tudo, mas desativa só o áudio dos silêncios
  gap     — remove os silêncios mas deixa o espaço vazio no lugar
"""
import os
import urllib.parse
from xml.sax.saxutils import escape

MODES = ("remove", "disable", "mute", "gap")
TICKS_PER_SECOND = 254016000000  # unidade interna de tempo do Premiere (pproTicks)


def _rate(fps):
    timebase = int(round(fps))
    ntsc = abs(fps - timebase) > 0.01
    return timebase, ntsc


def _frames(segments, fps):
    """Converte segmentos em segundos para frames, descartando os que somem no arredondamento."""
    out = []
    for s, e, active in segments:
        a, b = int(round(s * fps)), int(round(e * fps))
        if b > a:
            out.append((a, b, active))
    return out


def _placements(segments, fps, mode):
    """Lista (in, out, início na timeline, vídeo ativo, áudio ativo) para cada clipe a colocar."""
    out, pos = [], 0
    for a, b, active in _frames(segments, fps):
        if mode == "gap":
            if active:
                out.append((a, b, a, True, True))
            continue
        if not active and mode == "remove":
            continue
        video_on = active or mode == "mute"
        out.append((a, b, pos, video_on, active))
        pos += b - a
    return out


def _tc_to_frames(tc, timebase):
    try:
        h, m, s, f = [int(x) for x in tc.replace(";", ":").split(":")]
        return ((h * 60 + m) * 60 + s) * timebase + f
    except ValueError:
        return 0


def _frames_to_tc(frames, timebase):
    f = frames % timebase
    s = frames // timebase
    return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}:{f:02d}"


def _pathurl(path):
    p = os.path.abspath(path).replace("\\", "/")
    if not p.startswith("/"):
        p = "/" + p
    return "file://localhost" + urllib.parse.quote(p, safe="/:")


TRANSITIONS = {
    "video": ("Cross Dissolve", "Cross Dissolve", "Dissolve"),
    "audio": ("Cross Fade (+3dB)", "KGAudioTransCrossFade3dB", ""),
}


def _crossfade_halves(clips, frames, file_dur):
    """Metade da duração do crossfade em cada junção (0 = corte seco).

    O crossfade é centrado no corte e usa a mídia que sobra além do corte como "handle",
    limitado a metade de cada clipe para que duas transições nunca se sobreponham.
    """
    halves = []
    for (a1, b1, s1, *_), (a2, b2, s2, *_) in zip(clips, clips[1:]):
        if frames <= 1 or s2 != s1 + (b1 - a1):
            halves.append(0)
            continue
        h = min(frames // 2, (b1 - a1) // 2, (b2 - a2) // 2, file_dur - b1, a2)
        halves.append(max(0, h))
    return halves


def _transition_xml(kind, start, end, rate, tpf):
    """Transição no mesmo formato que o próprio Premiere exporta."""
    name, effect_id, category = TRANSITIONS[kind]
    half = (end - start) // 2
    return f"""<transitionitem>
            <start>{start}</start>
            <end>{end}</end>
            <pproTicksIn>{start * tpf}</pproTicksIn>
            <pproTicksOut>{end * tpf}</pproTicksOut>
            <alignment>center</alignment>
            <cutPointTicks>{half * tpf}</cutPointTicks>
            {rate}
            <effect>
              <name>{name}</name>
              <effectid>{effect_id}</effectid>
              {f'<effectcategory>{category}</effectcategory>' if category else ''}
              <effecttype>transition</effecttype>
              <mediatype>{kind}</mediatype>
              <wipecode>0</wipecode>
              <wipeaccuracy>100</wipeaccuracy>
              <startratio>0</startratio>
              <endratio>1</endratio>
              <reverse>FALSE</reverse>
            </effect>
          </transitionitem>"""


def _file_xml(fid, info, fps, rate):
    timebase, _ = _rate(fps)
    video = (f'<video><samplecharacteristics>{rate}<width>{info.width}</width><height>{info.height}</height>'
             f'<anamorphic>FALSE</anamorphic><pixelaspectratio>square</pixelaspectratio>'
             f'<fielddominance>none</fielddominance></samplecharacteristics></video>') if info.has_video else ""
    return f"""<file id="{fid}">
              <name>{escape(os.path.basename(info.path))}</name>
              <pathurl>{escape(_pathurl(info.path))}</pathurl>
              {rate}
              <duration>{int(round(info.duration * fps))}</duration>
              <timecode>{rate}<string>{escape(info.timecode)}</string><frame>{_tc_to_frames(info.timecode, timebase)}</frame><displayformat>NDF</displayformat></timecode>
              <media>
                {video}
                <audio><samplecharacteristics><depth>16</depth><samplerate>{info.sample_rate}</samplerate></samplecharacteristics><channelcount>{info.channels}</channelcount></audio>
              </media>
            </file>"""


def write_fcp_xml(dest, info, segments, fps, seq_name, mode="remove", crossfade=(), crossfade_frames=0):
    """Timeline de um arquivo. crossfade: trilhas com transição ("audio", "video"); só no modo remove."""
    return write_fcp_xml_multi(dest, [(info, segments)], fps, seq_name, mode, crossfade, crossfade_frames)


def write_fcp_xml_multi(dest, items, fps, seq_name, mode="remove", crossfade=(), crossfade_frames=0,
                        video_format=True):
    """Timeline com vários arquivos em sequência. items: lista de (MediaInfo, segmentos).

    video_format=False omite o <format> de vídeo da sequência (o editor usa a resolução do projeto).
    """
    timebase, ntsc = _rate(fps)
    rate = f"<rate><timebase>{timebase}</timebase><ntsc>{'TRUE' if ntsc else 'FALSE'}</ntsc></rate>"
    tpf = int(round(TICKS_PER_SECOND / fps))
    any_video = any(info.has_video for info, _ in items)
    audio_tracks = 2 if any(info.channels >= 2 for info, _ in items) else 1
    kinds = (["video"] if any_video else []) + ["audio"] * audio_tracks

    def trackindex(k):
        return 1 if kinds[k] == "video" else k + 1 - (1 if any_video else 0)

    tracks = {k: [] for k in range(len(kinds))}
    counters = {k: 0 for k in range(len(kinds))}   # clipindex de cada trilha
    end = offset = 0
    for f, (info, segments) in enumerate(items, start=1):
        clips = _placements(segments, fps, mode)
        file_dur = int(round(info.duration * fps))
        if mode == "remove" and crossfade:
            halves = _crossfade_halves(clips, crossfade_frames, file_dur) + [0]
        else:
            halves = [0] * len(clips)
        name = escape(os.path.basename(info.path))
        fid = f"file-{f}"
        # trilhas que este arquivo ocupa (arquivo mono só entra na primeira trilha de áudio)
        present = [k for k, kind in enumerate(kinds)
                   if (kind == "video" and info.has_video)
                   or (kind == "audio" and trackindex(k) <= max(1, min(info.channels, audio_tracks)))]
        first = True
        file_end = offset
        for n, (a, b, start, video_on, audio_on) in enumerate(clips, start=1):
            start += offset
            length = b - a
            ids, idx = {}, {}
            for k in present:
                counters[k] += 1
                ids[k], idx[k] = f"clipitem-{k + 1}-{f}-{n}", counters[k]
            links = "".join(
                f"<link><linkclipref>{ids[k]}</linkclipref><mediatype>{kinds[k]}</mediatype>"
                f"<trackindex>{trackindex(k)}</trackindex><clipindex>{idx[k]}</clipindex></link>"
                for k in present)
            h_before = halves[n - 2] if n > 1 else 0
            h_after = halves[n - 1]
            for k in present:
                kind = kinds[k]
                enabled = video_on if kind == "video" else audio_on
                file_el = _file_xml(fid, info, fps, rate) if first else f'<file id="{fid}"/>'
                first = False
                hb, ha = (h_before, h_after) if kind in crossfade else (0, 0)
                # Com transição, o início/fim do clipe é definido por ela (-1) e o in/out inclui o handle.
                tracks[k].append(f"""<clipitem id="{ids[k]}">
            <masterclipid>masterclip-{f}</masterclipid>
            <name>{name}</name>
            <enabled>{'TRUE' if enabled else 'FALSE'}</enabled>
            <duration>{file_dur}</duration>
            {rate}
            <start>{-1 if hb else start}</start>
            <end>{-1 if ha else start + length}</end>
            <in>{a - hb}</in>
            <out>{b + ha}</out>
            <pproTicksIn>{(a - hb) * tpf}</pproTicksIn>
            <pproTicksOut>{(b + ha) * tpf}</pproTicksOut>
            {file_el}
            <sourcetrack><mediatype>{kind}</mediatype><trackindex>{trackindex(k)}</trackindex></sourcetrack>
            {links}
          </clipitem>""")
                if ha:
                    cut = start + length
                    tracks[k].append(_transition_xml(kind, cut - ha, cut + ha, rate, tpf))
            file_end = max(file_end, start + length)
        # no modo "manter espaços" cada arquivo ocupa a duração original inteira
        offset = offset + file_dur if mode == "gap" else file_end
        end = max(end, file_end)

    def track_xml(k):
        return "<track>\n          " + "\n          ".join(tracks[k]) + "\n        </track>"

    ref = next((info for info, _ in items if info.has_video), items[0][0])
    video_xml = ""
    if any_video:
        fmt = (f"<format><samplecharacteristics>{rate}<width>{ref.width}</width><height>{ref.height}</height>"
               f"<anamorphic>FALSE</anamorphic><pixelaspectratio>square</pixelaspectratio>"
               f"<fielddominance>none</fielddominance></samplecharacteristics></format>") if video_format else ""
        video_xml = f"""<video>
        {fmt}
        {track_xml(0)}
      </video>"""
    audio_start = 1 if any_video else 0
    audio_xml = f"""<audio>
        <numOutputChannels>2</numOutputChannels>
        <format><samplecharacteristics><depth>16</depth><samplerate>{ref.sample_rate}</samplerate></samplecharacteristics></format>
        {''.join(track_xml(k) for k in range(audio_start, len(kinds)))}
      </audio>"""

    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE xmeml>
<xmeml version="4">
  <sequence id="sequence-1">
    <name>{escape(seq_name)}</name>
    <duration>{end}</duration>
    {rate}
    <timecode>{rate}<string>00:00:00:00</string><frame>0</frame><displayformat>NDF</displayformat></timecode>
    <media>
      {video_xml}
      {audio_xml}
    </media>
  </sequence>
</xmeml>
"""
    with open(dest, "w", encoding="utf-8") as fh:
        fh.write(xml)
    return end


def write_edl(dest, info, segments, fps, seq_name, mode="remove"):
    return write_edl_multi(dest, [(info, segments)], fps, seq_name, mode)


def write_edl_multi(dest, items, fps, seq_name, mode="remove"):
    """EDL CMX3600. O formato não tem clipes desativados, então só aceita os modos remove e gap."""
    if mode not in ("remove", "gap"):
        raise ValueError("A EDL só aceita “Remover silêncios” ou “Remover mas manter espaços”. Use XML para os outros modos.")
    timebase, _ = _rate(fps)
    lines = [f"TITLE: {seq_name}", "FCM: NON-DROP FRAME", ""]
    end = offset = 0
    n = 0
    for info, segments in items:
        src_tc = _tc_to_frames(info.timecode, timebase)
        name = os.path.basename(info.path)
        reel = os.path.splitext(name)[0][:8].replace(" ", "_") or "AX"
        track = "B" if info.has_video else "A"
        file_end = offset
        for a, b, start, _, _ in _placements(segments, fps, mode):
            n += 1
            start += offset
            length = b - a
            lines.append(
                f"{n:03d}  {reel:<8} {track:<5} C        "
                f"{_frames_to_tc(src_tc + a, timebase)} {_frames_to_tc(src_tc + b, timebase)} "
                f"{_frames_to_tc(start, timebase)} {_frames_to_tc(start + length, timebase)}"
            )
            lines.append(f"* FROM CLIP NAME: {name}")
            lines.append("")
            file_end = start + length
        offset = offset + int(round(info.duration * fps)) if mode == "gap" else file_end
        end = max(end, file_end)
    with open(dest, "w", encoding="utf-8", newline="\r\n") as fh:
        fh.write("\n".join(lines))
    return end
