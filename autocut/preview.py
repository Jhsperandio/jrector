"""Prévia da Galeria: miniaturas (forma de onda / quadro do vídeo) e player de áudio e vídeo a partir de um início.

Tudo com o ffmpeg do Jrector: o áudio vira um WAV temporário tocado pelo Windows e o vídeo sai em quadros RGB pequenos
que são desenhados num Canvas, no mesmo relógio do áudio.
"""
import hashlib
import json
import os
import queue
import subprocess
import tempfile
import threading
import time
import zipfile
from array import array

try:
    import winsound
except ImportError:  # pragma: no cover
    winsound = None

from . import paths
from .engine import _NO_WINDOW

CACHE_DIR = os.path.join(paths.DATA_DIR, "galeria_cache")
VW, VH, FPS = 320, 180, 15          # tamanho e fluidez da prévia de vídeo
IMAGES = {".png", ".jpg", ".jpeg", ".gif", ".psd", ".tif", ".tiff"}


def _key(path, extra=""):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return hashlib.md5(f"{path}|{st.st_mtime}|{st.st_size}|{extra}".encode("utf-8")).hexdigest()


def preview_file(path):
    """prévia renderizada de uma sequência salva: fica ao lado dela (Nome.preview.mp4)"""
    stem = os.path.splitext(path)[0]
    for ext in (".preview.mp4", ".preview.mov"):
        if os.path.exists(stem + ext):
            return stem + ext
    return None


def probe(path, ffprobe):
    """(duração, tem vídeo, tem áudio)"""
    out = subprocess.run([ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
                         capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=_NO_WINDOW)
    try:
        data = json.loads(out.stdout or "{}")
    except ValueError:
        data = {}
    streams = data.get("streams", [])
    video = any(s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic") for s in streams)
    audio = any(s.get("codec_type") == "audio" for s in streams)
    try:
        dur = float(data.get("format", {}).get("duration") or 0)
    except ValueError:
        dur = 0.0
    return dur, video, audio


def content_box(path, ffmpeg, w, h):
    """Onde a animação acontece (fundo preto): [x, y, largura, altura] em fração do quadro, já com folga e
    no formato da prévia. None quando o conteúdo já ocupa quase tudo."""
    if not w or not h:
        return None
    from PIL import Image, ImageChops
    sw = min(w, 640)
    sh = max(2, round(h * sw / w / 2) * 2)
    raw = subprocess.run([ffmpeg, "-v", "error", "-nostdin", "-i", path, "-an", "-vf", f"fps=4,scale={sw}:{sh},format=gray",
                          "-f", "rawvideo", "-"], capture_output=True, creationflags=_NO_WINDOW).stdout
    n = sw * sh
    acc = None
    for i in range(0, len(raw) - n + 1, n):   # o quadro "mais claro" de todos: soma tudo que aparece em algum momento
        f = Image.frombytes("L", (sw, sh), raw[i:i + n])
        acc = f if acc is None else ImageChops.lighter(acc, f)
    box = acc.point(lambda p: 255 if p > 40 else 0).getbbox() if acc else None
    if not box:
        return None
    x0, y0, x1, y1 = box
    bw, bh = x1 - x0, y1 - y0
    if bw * bh > n * 0.6:
        return None
    # folga em volta e o mesmo formato da prévia (16:9), sem sair do quadro
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    bw, bh = max(bw * 1.5, sw * 0.12), max(bh * 1.5, sh * 0.12)
    if bw / bh > VW / VH:
        bh = bw * VH / VW
    else:
        bw = bh * VW / VH
    bw, bh = min(bw, sw), min(bh, sh)
    x = min(max(0, cx - bw / 2), sw - bw)
    y = min(max(0, cy - bh / 2), sh - bh)
    return [round(x / sw, 4), round(y / sh, 4), round(bw / sw, 4), round(bh / sh, 4)]


def _crop_vf(box):
    cx, cy, cw, ch = box
    return f"crop=trunc(iw*{cw}/2)*2:trunc(ih*{ch}/2)*2:trunc(iw*{cx}):trunc(ih*{cy})"


def crop_thumb(path, box, ffmpeg, at=0.0, size=(VW, VH)):
    """quadro recortado na área da animação, direto do vídeo (nítido), em cache"""
    try:
        st = os.stat(path)
    except OSError:
        return ""
    k = hashlib.md5(f"{path}|{st.st_mtime}|{box}|{size}|{at:.2f}".encode("utf-8")).hexdigest()
    out = os.path.join(CACHE_DIR, k + "_crop.png")
    if not os.path.exists(out):
        w, h = size
        cmd = [ffmpeg, "-v", "error", "-y"] + (["-ss", f"{at:.2f}"] if at else []) + [
            "-i", path, "-frames:v", "1", "-vf",
            _crop_vf(box) + f",scale={w}:{h}:force_original_aspect_ratio=decrease,"
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=0x101216", out]
        subprocess.run(cmd, capture_output=True, creationflags=_NO_WINDOW)
    return out if os.path.exists(out) else ""


def stream_info(path, ffprobe):
    """(largura, altura, tem transparência) do primeiro vídeo/imagem"""
    out = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height,pix_fmt", "-of", "json", path],
                         capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=_NO_WINDOW)
    try:
        s = (json.loads(out.stdout or "{}").get("streams") or [{}])[0]
    except ValueError:
        s = {}
    pf = s.get("pix_fmt", "")
    alpha = any(t in pf for t in ("rgba", "argb", "bgra", "abgr", "yuva", "gbrap", "ya8", "ya16"))
    return int(s.get("width") or 0), int(s.get("height") or 0), alpha


def info(path, ffmpeg, ffprobe):
    """Miniatura e dados da prévia, guardados em cache: {duration, video, audio, peaks[], thumb(png)}"""
    os.makedirs(CACHE_DIR, exist_ok=True)
    ext = os.path.splitext(path)[1].lower()
    pf = preview_file(path) if ext in (".prproj", ".mogrt") else None   # prévia renderizada no Premiere
    if ext == ".prproj" and not pf:
        return {"duration": 0.0, "video": False, "audio": False, "peaks": [], "thumb": ""}   # ainda sem prévia
    # sequência que só existe no projeto: não tem arquivo, a prévia é que identifica
    k = _key(path if os.path.exists(path) else (pf or path), "v3|" + (f"{pf}|{os.path.getmtime(pf)}" if pf else ""))
    if k is None:
        return None
    meta_path = os.path.join(CACHE_DIR, k + ".json")
    if os.path.exists(meta_path):
        try:
            with open(meta_path, encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            pass
    meta = {"duration": 0.0, "video": False, "audio": False, "peaks": [], "thumb": ""}
    source = path
    if pf:
        source = pf
        meta["preview_path"] = pf
    if ext == ".mogrt" and not pf:   # o .mogrt é um zip: quase sempre traz um vídeo de prévia (thumb.mp4) e uma imagem
        try:
            with zipfile.ZipFile(path) as z:
                names = z.namelist()
                vid = next((n for n in names if n.lower().endswith((".mp4", ".mov"))), "")
                if vid:
                    source = os.path.join(CACHE_DIR, k + "_prev" + os.path.splitext(vid)[1])
                    with open(source, "wb") as fh:
                        fh.write(z.read(vid))
                    meta["preview_path"] = source
                else:
                    imgs = [n for n in names if n.lower().endswith((".png", ".jpg"))]
                    pick = next((n for n in imgs if "thumb" in n.lower() or "poster" in n.lower()), imgs[0] if imgs else "")
                    if pick:
                        raw = os.path.join(CACHE_DIR, k + "_raw" + os.path.splitext(pick)[1])
                        with open(raw, "wb") as fh:
                            fh.write(z.read(pick))
                        meta["thumb"] = _scaled(raw, ffmpeg, k)
                    source = None
        except (OSError, zipfile.BadZipFile, KeyError):
            source = None
    if source and (ext not in (".mogrt",) or meta.get("preview_path")):
        path = source
        dur, video, audio = probe(path, ffprobe)
        meta.update(duration=dur, video=video, audio=audio)
        if video or ext in IMAGES:
            meta["w"], meta["h"], meta["alpha"] = stream_info(path, ffprobe)
            # MOGRT e sequência: o quadro do meio mostra melhor o efeito; vídeo comum: perto do começo
            at = dur / 2 if ext in (".mogrt", ".prproj") else min(1.0, dur / 3)
            meta["thumb"] = _scaled(path, ffmpeg, k, at=at if dur > 0.2 else 0)
        if audio:
            meta["peaks"] = peaks(path, ffmpeg)
        if ext == ".mogrt" and video:
            meta["bbox"] = content_box(path, ffmpeg, meta.get("w"), meta.get("h"))
    with open(meta_path, "w", encoding="utf-8") as fh:
        json.dump(meta, fh)
    return meta


def _scaled(path, ffmpeg, k, at=0.0):
    """um quadro em PNG, do tamanho da prévia (o Tk abre PNG direto)"""
    out = os.path.join(CACHE_DIR, k + ".png")
    cmd = [ffmpeg, "-v", "error", "-y"]
    if at:
        cmd += ["-ss", f"{at:.2f}"]
    cmd += ["-i", path, "-frames:v", "1", "-vf",
            f"scale={VW}:{VH}:force_original_aspect_ratio=decrease,format=rgba,"
            f"pad={VW}:{VH}:(ow-iw)/2:(oh-ih)/2:color=0x101216@0", out]   # mantém a transparência
    subprocess.run(cmd, capture_output=True, creationflags=_NO_WINDOW)
    return out if os.path.exists(out) else ""


def peaks(path, ffmpeg, n=240, input_args=()):
    """forma de onda resumida em n picos (0–1). input_args: opções do ffmpeg para um link (cabeçalhos etc.)"""
    raw = subprocess.run([ffmpeg, "-v", "error", "-nostdin", *input_args, "-i", path, "-map", "0:a:0", "-vn", "-ac", "1",
                          "-ar", "8000", "-f", "s16le", "-"], capture_output=True, creationflags=_NO_WINDOW).stdout
    pcm = array("h")
    pcm.frombytes(raw[: len(raw) // 2 * 2])
    if not pcm:
        return []
    step = max(1, len(pcm) // n)
    out = [max(abs(v) for v in pcm[i:i + step]) / 32768 for i in range(0, len(pcm), step)][:n]
    top = max(out) or 1
    return [round(v / top, 3) for v in out]


def grab_frame(path, at, ffmpeg, size=(VW, VH), input_args=()):
    """um quadro em RGB cru do tamanho pedido (com as bordas do encaixe), ou b"" se não deu"""
    w, h = size
    out = subprocess.run([ffmpeg, "-v", "error", "-nostdin", "-ss", f"{max(0.0, at):.3f}", *input_args, "-i", path,
                          "-frames:v", "1", "-vf", f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
                          f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=0x101216", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True, creationflags=_NO_WINDOW).stdout
    return out if len(out) == w * h * 3 else b""


def fit(w, h, W, H):
    """tamanho de (w, h) cabendo inteiro em (W, H)"""
    w, h = max(1, w or W), max(1, h or H)
    k = min(W / w, H / h)
    return max(1, round(w * k)), max(1, round(h * k))


def plain(look):
    """sem escala, posição nem quadro do projeto: mostra o quadro como veio"""
    return not look or (abs(look.get("scale", 1) - 1) < 0.01 and not look.get("dx") and not look.get("dy")
                        and look.get("bg") is None and not look.get("crop"))


def screen_size(look):
    """tamanho da "tela" (o quadro da sequência) dentro da prévia"""
    if look and look.get("bg") is not None and look.get("seq"):
        return fit(*look["seq"], VW, VH)
    iw, ih = (look or {}).get("item") or (VW, VH)
    if look and look.get("crop"):
        iw, ih = iw * look["crop"][2], ih * look["crop"][3]
    return fit(iw, ih, VW, VH)


_BG_CACHE = {}


def _small_bg(bg, sw, sh):
    """o quadro do projeto (4K) reduzido uma vez só, não a cada quadro da prévia"""
    key = (id(bg), sw, sh)
    if key not in _BG_CACHE:
        _BG_CACHE.clear()
        _BG_CACHE[key] = (bg, bg.resize((sw, sh)).convert("RGB"))
    return _BG_CACHE[key][1].copy()


def compose(img, look):
    """Monta a prévia como vai ficar no projeto: o item (com escala e posição) por cima do quadro da sequência.
    img: quadro do item do tamanho da prévia (com as bordas do encaixe), RGB ou RGBA."""
    from PIL import Image, ImageChops
    if plain(look):
        return img
    iw, ih = look.get("item") or (VW, VH)
    cw, ch = fit(iw, ih, VW, VH)
    x0, y0 = (VW - cw) // 2, (VH - ch) // 2
    content = img.crop((x0, y0, x0 + cw, y0 + ch))
    bg, seq = look.get("bg"), look.get("seq")
    if look.get("crop") and bg is None:   # aproxima na área da animação
        cx, cy, cwf, chf = look["crop"]
        content = content.crop((round(cx * cw), round(cy * ch), round((cx + cwf) * cw), round((cy + chf) * ch)))
        iw, ih = iw * cwf, ih * chf
    if bg is None or not seq:
        bg, seq = None, (iw or VW, ih or VH)   # sem o quadro do projeto: a tela é o próprio item
    sw, sh = fit(*seq, VW, VH)
    screen = _small_bg(bg, sw, sh) if bg is not None else Image.new("RGB", (sw, sh), (16, 18, 22))
    if look.get("place"):   # o pedaço visível já veio recortado (veja visible_part)
        x, y, tw, th = look["place"]
    else:
        x, y, tw, th = _placement(look, iw, ih, sw, sh, seq, bg is None)
        x, y, tw, th = round(x), round(y), max(1, round(tw)), max(1, round(th))
    piece = content.resize((tw, th))
    blend = look.get("blend", "normal")
    if piece.mode == "RGBA" and (blend == "alpha" or bg is None):
        screen.paste(piece.convert("RGB"), (x, y), piece.split()[3])
    elif blend == "screen" and bg is not None:   # MOGRT sem transparência na prévia: o preto some
        layer = Image.new("RGB", (sw, sh), (0, 0, 0))
        layer.paste(piece.convert("RGB"), (x, y))
        screen = ImageChops.screen(screen, layer)
    else:
        screen.paste(piece.convert("RGB"), (x, y))
    out = Image.new("RGB", (VW, VH), (16, 18, 22))
    out.paste(screen, ((VW - sw) // 2, (VH - sh) // 2))
    return out


def _placement(look, iw, ih, sw, sh, seq, no_bg=False):
    """onde o item fica na tela da prévia: (x, y, largura, altura)"""
    s = look.get("scale", 1.0)
    if look.get("fit") or no_bg:   # MOGRT (ou sem quadro): ocupa a tela
        tw, th = fit(iw, ih, sw, sh)
        tw, th = tw * s, th * s
    else:                          # mídia: tamanho real em pixels, como o Premiere coloca
        k = sw / seq[0]
        tw, th = iw * k * s, ih * k * s
    return sw / 2 + look.get("dx", 0) * sw - tw / 2, sh / 2 + look.get("dy", 0) * sh - th / 2, tw, th


def visible_part(look):
    """Sobre o quadro do projeto e com o item grande, só um pedaço dele aparece. Devolve (pedaço do item em fração,
    lugar dele na tela) para o ffmpeg recortar do vídeo original e ficar nítido; (None, None) se aparece inteiro."""
    if not look or look.get("bg") is None or not look.get("seq"):
        return None, None
    iw, ih = look.get("item") or (VW, VH)
    sw, sh = fit(*look["seq"], VW, VH)
    x, y, tw, th = _placement(look, iw, ih, sw, sh, look["seq"])
    vx0, vy0, vx1, vy1 = max(0, x), max(0, y), min(sw, x + tw), min(sh, y + th)
    if vx1 - vx0 < 2 or vy1 - vy0 < 2:
        return None, None
    box = [(vx0 - x) / tw, (vy0 - y) / th, (vx1 - vx0) / tw, (vy1 - vy0) / th]
    if box[2] * box[3] > 0.9 and tw <= sw * 1.1:
        return None, None
    place = (round(vx0), round(vy0), max(1, round(vx1 - vx0)), max(1, round(vy1 - vy0)))
    return [round(v, 4) for v in box], place


def zoomed_look(look):
    """(recorte para o ffmpeg, look para montar o quadro já recortado)"""
    if look and look.get("crop") and look.get("bg") is None:
        return look["crop"], None   # aproximado na animação: o quadro vem pronto
    box, place = visible_part(look)
    if not box:
        return None, look
    iw, ih = look.get("item") or (VW, VH)
    return box, dict(look, item=(iw * box[2], ih * box[3]), place=place)


def _atempo(rate):
    """filtro de velocidade do som (o atempo só aceita 0,5–2 por etapa)"""
    if abs(rate - 1) < 0.001:
        return ""
    out = []
    while rate > 2:
        out.append(2.0)
        rate /= 2
    while rate < 0.5:
        out.append(0.5)
        rate /= 0.5
    out.append(rate)
    return "".join(f",atempo={r:.4f}" for r in out)


def frame_image(data, look=None):
    """quadro cru (RGB ou RGBA) -> imagem do Tk, já montado com escala/posição/quadro do projeto"""
    import tkinter
    rgba = len(data) == VW * VH * 4
    if plain(look) and not rgba:
        return tkinter.PhotoImage(data=b"P6 %d %d 255\n" % (VW, VH) + data, format="PPM")
    from PIL import Image, ImageTk
    img = Image.frombytes("RGBA" if rgba else "RGB", (VW, VH), data)
    if plain(look):
        back = Image.new("RGB", (VW, VH), (16, 18, 22))
        back.paste(img.convert("RGB"), (0, 0), img.split()[3])
        return ImageTk.PhotoImage(back)
    return ImageTk.PhotoImage(compose(img, look))


class Player:
    """Toca a prévia a partir de 'start' (s): áudio pelo Windows e vídeo em quadros no Canvas."""

    def __init__(self, root, size=None, wav_name="jrector_galeria_preview.wav"):
        self.root = root
        self.size = size     # None = tamanho da prévia; (w, h) = miniatura (cartão da lista, sem montagem)
        self.playing = False
        self._token = 0
        self._wav = os.path.join(tempfile.gettempdir(), wav_name)
        self.max_dur = 60.0  # cada play toca no máximo isto (o áudio é preparado inteiro antes de tocar)
        self._frames = None
        self._img = None
        self.t0 = 0.0
        self.start = 0.0
        self.look = None     # escala/posição/quadro do projeto (veja compose)
        self.stretch = 1.0   # tempo: 2 = o dobro do tempo (mais devagar)
        self._frame_look = None   # o look do quadro que está tocando (pode vir já recortado pelo ffmpeg)

    def stop(self):
        self._token += 1
        self.playing = False
        if winsound:
            winsound.PlaySound(None, 0)

    def position(self):
        if not self.playing or self.t0 is None:   # ainda preparando: fica no início
            return self.start
        return self.start + (time.monotonic() - self.t0) / self.stretch

    def play(self, path, meta, start, ffmpeg, canvas=None, on_end=None, end=None, gain_db=0.0):
        """toca de start até end (s) com o volume gain_db (MOGRT/sequência: toca a prévia deles).
        Vídeo da internet: meta traz audio_path (o som noutro link) e input_args / audio_args (cabeçalhos do link)."""
        path = meta.get("preview_path") or path
        audio_path = meta.get("audio_path") or path
        video_args = list(meta.get("input_args") or [])
        audio_args = list(meta.get("audio_args") or video_args)
        self.stop()
        token = self._token
        self.start, self.playing, self.t0 = start, True, None
        total = meta.get("duration") or 0
        stop = end if end and end > start else total
        dur = max(0.1, min(self.max_dur, stop - start))
        stretch = self.stretch
        self._dur = dur * stretch

        def prepare():
            ok_audio = False
            if meta.get("audio") and winsound:
                out = subprocess.run([ffmpeg, "-v", "error", "-y", "-ss", f"{start:.3f}", *audio_args, "-i", audio_path, "-t",
                                      f"{dur:.3f}", "-map", "0:a:0", "-vn", "-af",
                                      f"volume={gain_db:.1f}dB" + _atempo(1 / stretch),
                                      "-ac", "2", "-ar", "44100", self._wav], capture_output=True,
                                     creationflags=_NO_WINDOW)
                ok_audio = out.returncode == 0
            frames = None
            if meta.get("video") and canvas is not None:
                frames = queue.Queue(maxsize=FPS * 2)
                alpha = bool(meta.get("alpha"))
                # aproximado/ampliado: o ffmpeg recorta do vídeo original (nítido)
                crop, self._frame_look = zoomed_look(self.look)
                threading.Thread(target=self._decode, args=(path, start, ffmpeg, frames, token, dur, alpha, crop,
                                                            stretch, video_args), daemon=True).start()
            self.root.after(0, lambda: self._begin(token, ok_audio, frames, canvas, on_end))

        threading.Thread(target=prepare, daemon=True).start()

    def _decode(self, path, start, ffmpeg, frames, token, dur=60.0, alpha=False, crop=None, stretch=1.0, input_args=()):
        pad = "format=rgba,pad={0}:{1}:(ow-iw)/2:(oh-ih)/2:color=0x101216@0" if alpha else \
            "pad={0}:{1}:(ow-iw)/2:(oh-ih)/2:color=0x101216"
        W, H = self.size or (VW, VH)
        proc = subprocess.Popen([ffmpeg, "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}",
                                 *input_args, "-i", path,
                                 "-an", "-vf",
                                 (f"setpts={stretch:.4f}*PTS," if abs(stretch - 1) > 0.001 else "") +
                                 f"fps={FPS}," + (_crop_vf(crop) + "," if crop else "") +
                                 f"scale={W}:{H}:force_original_aspect_ratio=decrease," + pad.format(W, H),
                                 "-f", "rawvideo", "-pix_fmt", "rgba" if alpha else "rgb24", "-"],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=_NO_WINDOW)
        size = W * H * (4 if alpha else 3)
        def put(item):   # fila cheia e a prévia parou: desiste (senão a thread fica presa para sempre)
            while token == self._token:
                try:
                    frames.put(item, timeout=0.2)
                    return True
                except queue.Full:
                    pass
            return False

        try:
            while token == self._token:
                data = proc.stdout.read(size)
                if len(data) < size or not put(data):
                    break
        finally:
            proc.kill()
            put(None)

    def _begin(self, token, ok_audio, frames, canvas, on_end):
        if token != self._token:
            return
        if ok_audio:
            winsound.PlaySound(self._wav, winsound.SND_FILENAME | winsound.SND_ASYNC)
        self.t0 = time.monotonic()
        self._frames = frames
        if frames is not None:
            self._show(token, canvas, 0, on_end)
        else:
            self.root.after(int(self._dur * 1000) + 50, lambda: self._ended(token, on_end))

    def _show(self, token, canvas, shown, on_end):
        if token != self._token:
            return
        due = int((time.monotonic() - self.t0) * FPS)
        data = None
        while shown <= due:
            try:
                data = self._frames.get_nowait()
            except queue.Empty:
                break
            if data is None:
                self._ended(token, on_end)
                return
            shown += 1
        if data and self.size:   # miniatura: o quadro vai direto
            import tkinter
            w, h = self.size
            if len(data) == w * h * 4:
                data = bytes(b for i in range(0, len(data), 4) for b in data[i:i + 3])
            self._img = tkinter.PhotoImage(data=b"P6 %d %d 255\n" % (w, h) + data, format="PPM")
            canvas.delete("all")
            canvas.create_image(canvas.winfo_width() // 2, canvas.winfo_height() // 2, image=self._img, tags="frame")
        elif data:
            self._img = frame_image(data, self._frame_look)
            # a imagem parada (miniatura) sai: antes ela ficava por cima e escondia a animação
            canvas.delete("all")
            canvas.create_image(canvas.winfo_width() // 2, canvas.winfo_height() // 2, image=self._img, tags="frame")
        self.root.after(15, lambda: self._show(token, canvas, shown, on_end))

    def _ended(self, token, on_end):
        if token != self._token:
            return
        self.playing = False
        if on_end:
            on_end()
