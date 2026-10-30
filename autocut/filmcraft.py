"""Conexão ao vivo com o FilmCraft, pelo canal de controle dele (uma linha JSON por pedido, outra por resposta).

O FilmCraft aberto com --control grava a porta e a credencial em control.json, na pasta de dados dele
(%APPDATA%\\FilmCraft); é dali que o Jrector tira os dois. Cada pedido abre a própria conexão, então qualquer
thread pode chamar. O estado sai no mesmo formato do Premiere e do DaVinci (link.py), com "app": "filmcraft".
Os tempos do FilmCraft são ticks (254016000000 por segundo, como no Premiere); aqui fora tudo é em segundos.
"""
import json
import os
import socket
import tempfile
import time

TICKS = 254016000000
TIMEOUT = 60.0
DISCOVERY = "control.json"
# cor de marcador do Premiere (índice 0-7) -> etiqueta do FilmCraft
MARKER_COLORS = {0: "green", 1: "rose", 2: "purple", 3: "mango", 4: "yellow", 5: "lavender", 6: "blue", 7: "caribbean"}
MARKER_TAG = "[CapMarker]"
BACKUP_PREFIX = "Autocut backup - "


def data_dir():
    """A pasta de dados do FilmCraft (a mesma regra dele: FILMCRAFT_DATA_DIR ou %APPDATA%\\FilmCraft)."""
    return os.environ.get("FILMCRAFT_DATA_DIR") or os.path.join(os.environ.get("APPDATA", ""), "FilmCraft")


def ticks(seconds):
    return int(round(seconds * TICKS))


def secs(t):
    return (t or 0) / TICKS


class FilmCraftError(Exception):
    pass


class FilmCraftLink:
    def __init__(self):
        self._found = None   # (porta, credencial, mtime do arquivo)

    # ---------- conexão ----------
    def _discover(self):
        path = os.path.join(data_dir(), DISCOVERY)
        try:
            mtime = os.path.getmtime(path)
            if self._found and self._found[2] == mtime:
                return self._found
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            port, token = int(data["port"]), str(data["token"])
        except (OSError, ValueError, KeyError, TypeError):
            self._found = None
            return None
        self._found = (port, token, mtime)
        return self._found

    def installed(self):
        return os.path.isdir(data_dir())

    def call(self, method, params=None, timeout=TIMEOUT):
        found = self._discover()
        if not found:
            raise FilmCraftError("O FilmCraft não está aberto com o canal de controle (--control).")
        port, token, _ = found
        line = json.dumps({"id": 1, "token": token, "method": method, "params": params or {}}) + "\n"
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
                sock.settimeout(timeout)
                sock.sendall(line.encode("utf-8"))
                buf = b""
                while not buf.endswith(b"\n"):
                    chunk = sock.recv(1 << 16)
                    if not chunk:
                        break
                    buf += chunk
        except OSError as e:
            raise FilmCraftError(f"O FilmCraft não respondeu ({e}).") from None
        try:
            reply = json.loads(buf.decode("utf-8"))
        except ValueError:
            raise FilmCraftError("Resposta inválida do FilmCraft.") from None
        if not reply.get("ok"):
            raise FilmCraftError(str(reply.get("error") or "O FilmCraft recusou o pedido."))
        return reply.get("result")

    def run(self, command, timeout=TIMEOUT, **params):
        return self.call("engine.execute", {"command": command, "params": params}, timeout=timeout)

    def connected(self):
        try:
            self.call("engine.execute", {"command": "state.inspect", "params": {}}, timeout=3)
            return True
        except FilmCraftError:
            return False

    # ---------- estado ----------
    def _sequence(self):
        seq = self.run("sequence.inspect")
        if not seq or seq.get("id") is None:
            raise FilmCraftError("Nenhuma sequência aberta no FilmCraft.")
        return seq

    @staticmethod
    def _fps(seq):
        rate = (seq.get("settings") or {}).get("frame_rate") or {}
        num, den = rate.get("num") or 24, rate.get("den") or 1
        return num / den if den else 24.0

    def snapshot(self):
        """Estado no formato comum (link.py), ou None sem FilmCraft/sequência."""
        try:
            project = self.run("project.inspect", timeout=10) or {}
            seq = self.run("sequence.inspect", timeout=10)
            if not seq or seq.get("id") is None:
                return None
            paths = {m["item"]: m.get("path") for m in (self.run("media.status", timeout=10) or [])}
        except FilmCraftError:
            return None
        selected = set(seq.get("selection") or [])
        clips = []
        for kind in ("video", "audio"):
            for n, track in enumerate(seq.get(kind) or []):
                for it in track.get("items") or []:
                    if it.get("clip") is None:
                        continue
                    clips.append({"kind": kind, "track": n, "name": it.get("name", ""), "path": paths.get(it.get("item")) or "",
                                  "start": secs(it.get("start")), "end": secs(it.get("end")),
                                  "in": secs(it.get("sourceIn")), "out": secs(it.get("sourceOut")),
                                  "selected": it["clip"] in selected, "clip": it["clip"], "item": it.get("item"),
                                  "enabled": it.get("enabled", True)})
        return {"app": "filmcraft", "project": project.get("name") or "", "path": project.get("path") or "",
                "timeline": seq.get("name") or "", "id": seq["id"], "fps": self._fps(seq), "clips": clips,
                "playhead": secs(seq.get("playhead"))}

    def _check_sequence(self, seq_id):
        seq = self._sequence()
        if seq_id not in (None, "") and seq["id"] != seq_id:
            raise FilmCraftError("A sequência ativa mudou. Confira e aplique de novo.")
        return seq

    def _selected_clips(self, seq, kind=None):
        """Clipes selecionados na timeline, como (tipo, item da trilha)."""
        selected = set(seq.get("selection") or [])
        return [(k, it) for k in ("video", "audio") if kind in (None, k)
                for track in seq.get(k) or [] for it in track.get("items") or [] if it.get("clip") in selected]

    # ---------- Autocut ----------
    def cut_in_place(self, ranges, mode="remove", backup=True, xfade_frames=0, xfade_audio=False, xfade_video=False,
                     seq_id=None):
        """Corta a sequência ativa nos trechos (segundos da timeline). remove = Extract (fecha o buraco nas trilhas),
        gap = Lift (deixa o buraco), disable/mute = corta nas bordas e desativa os pedaços (mute: só o áudio)."""
        try:
            seq = self._check_sequence(seq_id)
            fps = self._fps(seq)
            frame = 1.0 / fps
            spans = []   # trechos encaixados em frames, sem sobreposição
            for s, e in sorted(ranges):
                s, e = round(s * fps) / fps, round(e * fps) / fps
                if e - s < frame / 2:
                    continue
                if spans and s <= spans[-1][1] + 1e-9:
                    spans[-1][1] = max(spans[-1][1], e)
                else:
                    spans.append([s, e])
            if not spans:
                return {"ok": False, "error": "Nenhum trecho para cortar."}
            backup_name = self._backup(seq) if backup else ""
            if mode in ("remove", "gap"):
                cmd = "sequence.extract" if mode == "remove" else "sequence.lift"
                for s, e in reversed(spans):   # do fim para o começo: os tempos de antes não andam
                    self.run("markers.markIn", target="program", time=ticks(s))
                    self.run("markers.markOut", target="program", time=ticks(e - frame))   # a saída inclui o frame
                    self.run(cmd)
                self.run("markers.clearInOut", target="program")
            else:
                for s, e in spans:
                    self.run("timeline.razor", time=ticks(s))
                    self.run("timeline.razor", time=ticks(e))
                inside = []
                kinds = ("audio",) if mode == "mute" else ("video", "audio")
                for kind in kinds:
                    for track in self._sequence().get(kind) or []:
                        for it in track.get("items") or []:
                            a, b = secs(it.get("start")), secs(it.get("end"))
                            if it.get("enabled", True) and any(a >= s - frame / 2 and b <= e + frame / 2 for s, e in spans):
                                inside.append(it["clip"])
                if inside:
                    self.run("clip.enable", clips=inside)   # alterna: os pedaços estavam ativos
            transitions, xerror = 0, ""
            if mode == "remove" and xfade_frames > 0 and (xfade_audio or xfade_video):
                transitions, xerror = self._crossfades(spans, xfade_frames, xfade_audio, xfade_video)
            seconds = sum(e - s for s, e in spans)
            return {"ok": True, "sequence": seq.get("name", ""), "ranges": len(spans), "seconds": seconds,
                    "backup": backup_name, "transitions": transitions, "transitionError": xerror}
        except FilmCraftError as e:
            return {"ok": False, "error": str(e)}

    def _backup(self, seq):
        """Copia a sequência no painel de projeto antes de cortar."""
        self.run("project.select", items=[seq["id"]])
        made = (self.run("edit.duplicate") or {}).get("items") or []
        self.run("project.deselectAll")
        return _item_name(self.run("project.inspect") or {}, made[0]) if made else ""

    def _crossfades(self, spans, frames, audio, video):
        """Transição em cada emenda que os cortes deixaram (tempo já deslocado pelo que saiu antes)."""
        seams, removed = [], 0.0
        for s, e in spans:
            seams.append(s - removed)
            removed += e - s
        seq = self._sequence()
        frame = 1.0 / self._fps(seq)
        done, error = 0, ""
        for kind, cmd in (("video", "sequence.applyVideoTransition"), ("audio", "sequence.applyAudioTransition")):
            if not (video if kind == "video" else audio):
                continue
            for track in seq.get(kind) or []:
                for it in track.get("items") or []:
                    if any(abs(secs(it.get("start")) - t) < frame / 2 for t in seams):
                        try:
                            self.run(cmd, clip=it["clip"], edge="in", frames=int(frames))
                            done += 1
                        except FilmCraftError as e:
                            error = str(e)
        return done, error

    # ---------- Downloader ----------
    def _bin(self, name):
        project = self.run("project.inspect") or {}
        for child in (project.get("root") or {}).get("children") or []:
            if child.get("name") == name and "id" in child and "item" not in child:
                return child["id"]
        made = self.run("file.newBin", name=name) or {}
        return made.get("bin", made.get("id"))

    def import_media(self, paths, bin_name):
        try:
            bin_id = self._bin(bin_name)
            params = {"paths": [os.path.normpath(p) for p in paths]}
            if bin_id is not None:
                params["bin"] = bin_id
            result = self.run("file.import", timeout=120, **params) or {}
            count = len(result.get("items") or []) if isinstance(result, dict) else 0
            return {"ok": True, "bin": bin_name, "count": count or len(paths)}
        except FilmCraftError as e:
            return {"ok": False, "error": str(e)}

    # ---------- CapMarker ----------
    def set_markers(self, markers, seq_id=None):
        """Marcadores com duração na sequência ativa; os do CapMarker de antes (comentário com a marca) saem."""
        try:
            seq = self._check_sequence(seq_id)
            fps = self._fps(seq)
            playhead = seq.get("playhead") or 0
            removed = 0
            for m in seq.get("markers") or []:
                if str(m.get("comment", "")).startswith(MARKER_TAG):
                    self.run("playhead.set", time=m.get("start", 0))
                    self.run("markers.clearCurrent", target="program")
                    removed += 1
            added = 0
            for m in markers:
                start = round(m["start"] * fps) / fps
                frames = max(1, int(round((m["end"] - start) * fps)))
                comment = f"{MARKER_TAG} {m.get('comment', '')}".strip()
                self.run("markers.add", target="program", time=ticks(start), name=m["name"], comment=comment,
                         color=MARKER_COLORS.get(m.get("color", 0), "green"), durationFrames=frames)
                added += 1
            self.run("playhead.set", time=playhead)
            return {"ok": True, "sequence": seq.get("name", ""), "added": added, "removed": removed}
        except FilmCraftError as e:
            return {"ok": False, "error": str(e)}

    # ---------- Finder ----------
    def list_effects(self):
        """Efeitos, transições e presets do FilmCraft, pelo nome que aparece no painel."""
        try:
            def names(kind):
                return [e["name"] for e in self.run("effects.list", kind=kind) or [] if e.get("name")]
            presets = [p["name"] for p in (self.run("presets.list") or {}).get("presets") or []]
            looks = [p["name"] for p in (self.run("lumetri.presets") or {}).get("presets") or []]
            return {"ok": True, "video": names("Video"), "audio": names("Audio"), "vtrans": names("VideoTransition"),
                    "atrans": names("AudioTransition"), "presets": presets, "looks": looks}
        except FilmCraftError as e:
            return {"ok": False, "error": str(e)}

    def apply(self, kind, name):
        """Aplica nos clipes selecionados: efeito (video/audio), transição no começo (vtrans/atrans), preset de
        efeitos (fcpreset) ou look do Lumetri (fclook)."""
        try:
            seq = self._sequence()
            want = {"video": "video", "vtrans": "video", "fclook": "video", "audio": "audio", "atrans": "audio"}.get(kind)
            clips = [it["clip"] for _, it in self._selected_clips(seq, want)]
            if not clips:
                return {"ok": False, "error": "Selecione o clipe na timeline do FilmCraft."}
            if kind in ("video", "audio"):
                self.run("effects.apply", clips=clips, effect=name)
            elif kind in ("vtrans", "atrans"):
                cmd = "sequence.applyVideoTransition" if kind == "vtrans" else "sequence.applyAudioTransition"
                for clip in clips:
                    self.run(cmd, clip=clip, effect=name, edge="in")
            elif kind == "fcpreset":
                self.run("presets.apply", preset=name, clips=clips)
            elif kind == "fclook":
                self.run("lumetri.applyPreset", name=name, clips=clips)
            else:
                return {"ok": False, "error": f"Tipo desconhecido no FilmCraft: {kind}"}
            return {"ok": True, "count": len(clips)}
        except FilmCraftError as e:
            return {"ok": False, "error": str(e)}

    # ---------- Color ----------
    def set_input_lut(self, path):
        """LUT de entrada do Lumetri nos clipes de vídeo selecionados (o FilmCraft cria o Lumetri se faltar)."""
        try:
            seq = self._sequence()
            clips = [it["clip"] for _, it in self._selected_clips(seq, "video")]
            if not clips:
                return {"ok": False, "error": "Selecione no FilmCraft o clipe que vai receber a cor."}
            for clip in clips:
                self.run("lumetri.setInputLut", clip=clip, path=os.path.normpath(path))
            return {"ok": True, "clips": len(clips)}
        except FilmCraftError as e:
            return {"ok": False, "error": str(e)}

    # ---------- Galeria ----------
    def insert_media(self, path, audio=False, start=0.0, end=0.0, gain=0.0, anchor=0.0, scale=1.0, dx=0.0, dy=0.0):
        """Importa (uma vez) e coloca a mídia no cursor: vídeo/imagem numa trilha nova acima, som numa trilha de
        áudio livre. start/end recortam a mídia (s), anchor adianta o som (s antes do cursor), gain em dB."""
        try:
            seq = self._sequence()
            item = self._item_for(path)
            at = max(0.0, secs(seq.get("playhead")) - (anchor if audio else 0.0))
            params = {"item": item, "time": ticks(at), "insert": False}
            if start > 0:
                params["sourceIn"] = ticks(start)
            if end > start:
                params["duration"] = ticks(end - start)
            if audio:
                params.update(audioTrack="new", video=False)
            else:
                params.update(track="new", audio=False)
            placed = self.run("timeline.place", **params) or {}
            clips = placed.get("clips") or placed.get("placed") or []
            for clip in clips:
                if audio and gain:
                    self.run("clip.audioGain", clips=[clip], mode="set", db=float(gain))
                if not audio and (abs(scale - 1) > 1e-3 or dx or dy):
                    w, h = (seq.get("settings") or {}).get("width") or 1920, (seq.get("settings") or {}).get("height") or 1080
                    self.run("effects.setParam", clip=clip, effect="motion", param="scale", value=scale * 100)
                    if dx or dy:
                        self.run("effects.setParam", clip=clip, effect="motion", param="position",
                                 value=[w / 2 + dx * w, h / 2 + dy * h])
            return {"ok": True, "kind": "audio" if audio else "video", "track": "A" if audio else "V"}
        except FilmCraftError as e:
            return {"ok": False, "error": str(e)}

    def _item_for(self, path):
        want = os.path.normcase(os.path.normpath(path))
        for m in self.run("media.status") or []:
            if m.get("path") and os.path.normcase(os.path.normpath(m["path"])) == want:
                return m["item"]
        made = self.run("file.import", paths=[os.path.normpath(path)], timeout=120) or {}
        items = made.get("items") if isinstance(made, dict) else made
        if not items:
            raise FilmCraftError("O FilmCraft não importou o arquivo.")
        first = items[0]
        return first.get("item", first.get("id")) if isinstance(first, dict) else first

    # ---------- SpeedRamp ----------
    def ease(self, lut, originals, baked, restore=False):
        """Curva entre cada par de keyframes dos clipes selecionados, um keyframe por frame (como no Premiere).

        originals: id -> [[tempo de mídia em ticks, valor], ...] dos keyframes de antes, para voltar a eles
        (lut None = restaurar). baked: id -> quantos keyframes a última curva deixou. O id é
        clip|efeito|parâmetro."""
        try:
            seq = self._sequence()
            selected = self._selected_clips(seq)
            if not selected:
                return {"ok": False, "error": "Selecione o clipe na timeline do FilmCraft."}
            fps = self._fps(seq)
            keys = self._keyframes([it["clip"] for _, it in selected])
            places = {it["clip"]: (it.get("start") or 0, it.get("sourceIn") or 0, it.get("speed") or 1.0) for _, it in selected}
            originals, baked = dict(originals or {}), dict(baked or {})
            params, segments, names = 0, 0, []
            for clip, effects in keys.items():
                for index, effect, param, frames in effects:
                    ident = f"{clip}|{effect}|{param}"
                    if ident in originals:
                        base = originals[ident]
                    elif len(frames) >= 2:
                        base = originals[ident] = [[k["time"], k["value"]] for k in frames]
                    else:
                        continue
                    if len(base) < 2:
                        continue
                    for k in frames:   # tira tudo e põe de volta só o que vale agora
                        self.run("effects.deleteKeyframe", clip=clip, effect=index, param=param, mediaTime=k["time"])
                    if lut is None:
                        for t, v in base:
                            self._key(places[clip], clip, index, param, t, v)
                        originals.pop(ident, None)
                        baked.pop(ident, None)
                    else:
                        count = 0
                        for (t0, v0), (t1, v1) in zip(base, base[1:]):
                            n = max(1, int(round(secs(t1 - t0) * fps)))
                            for i in range(n):
                                u = i / n
                                y = lut[min(len(lut) - 1, int(round(u * (len(lut) - 1))))]
                                self._key(places[clip], clip, index, param, t0 + (t1 - t0) * i // n, _mix(v0, v1, y))
                                count += 1
                            segments += 1
                        self._key(places[clip], clip, index, param, base[-1][0], base[-1][1])
                        baked[ident] = count + 1
                    params += 1
                    names.append(f"{effect} › {param}")
            if not params:
                return {"ok": False, "error": "Nenhuma propriedade com 2 ou mais keyframes nos clipes selecionados."}
            return {"ok": True, "params": params, "segments": segments, "names": names, "originals": originals,
                    "baked": baked}
        except FilmCraftError as e:
            return {"ok": False, "error": str(e)}

    def _key(self, place, clip, effect, param, media_time, value):
        """Keyframe no tempo de mídia media_time (o setParam pede o tempo da timeline)."""
        start, source_in, speed = place
        at = start + int((media_time - source_in) / (speed or 1.0))
        self.run("effects.setParam", clip=clip, effect=effect, param=param, value=_plain(value), time=at, keyframe=True)

    def _keyframes(self, clips):
        """{clip: [(índice do efeito, nome, parâmetro, [{time, value}])]} lidos do projeto exportado (o inspect só
        conta os keyframes)."""
        seq = self._sequence()
        with tempfile.TemporaryDirectory(prefix="jrector_fc_") as tmp:
            path = os.path.join(tmp, "sel.fcproj")
            self.run("file.exportSelectionProject", path=path.replace("\\", "/"), items=[seq["id"]], timeout=60)
            for _ in range(50):
                if os.path.exists(path):
                    break
                time.sleep(0.1)
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        node = ((data.get("project") or {}).get("items") or {}).get(str(seq["id"])) or {}
        tracks = ((node.get("kind") or {}).get("Sequence") or {})
        want, out = set(clips), {}
        for key in ("video_tracks", "audio_tracks"):
            for track in tracks.get(key) or []:
                for it in track.get("items") or []:
                    clip = it.get("id", it.get("clip"))
                    if clip not in want:
                        continue
                    for index, fx in enumerate(it.get("effects") or []):
                        for param, spec in (fx.get("params") or {}).items():
                            frames = spec.get("keyframes") if isinstance(spec, dict) else None
                            if frames:
                                name = fx.get("effect") or fx.get("name") or str(index)
                                out.setdefault(clip, []).append((index, name, param,
                                                                 [{"time": k["time"], "value": k["value"]} for k in frames]))
        return out


def _item_name(project, item):
    def walk(node):
        for child in node.get("children") or []:
            if child.get("item") == item:
                return child.get("name", "")
            found = walk(child)
            if found:
                return found
        return ""
    return walk(project.get("root") or {})


def _plain(value):
    """Valor de keyframe do projeto ({"Float": 1.0}, {"Point": [x, y]}...) no formato que o setKeyframe aceita."""
    if isinstance(value, dict) and len(value) == 1:
        return next(iter(value.values()))
    return value


def _mix(a, b, y):
    a, b = _plain(a), _plain(b)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a + (b - a) * y
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [p + (q - p) * y for p, q in zip(a, b)]
    return a if y < 0.5 else b
