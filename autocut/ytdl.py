"""Motor do AutoCut Downloader: baixa com yt-dlp e garante um MP4 que o Premiere/DaVinci abrem (H.264 + AAC)."""
import json
import os
import re
import shutil
import subprocess
import time

from .engine import _NO_WINDOW

QUALITIES = [
    ("best", "Melhor disponível"),
    ("2160", "4K (2160p)"),
    ("1440", "1440p (2K)"),
    ("1080", "1080p (Full HD)"),
    ("720", "720p (HD)"),
    ("480", "480p"),
    ("audio", "Só áudio (MP3)"),
]
URL_RE = re.compile(r"https?://[^\s<>\"']+")

# login do YouTube: o navegador de onde o yt-dlp lê os cookies (o YouTube às vezes pede "confirme que não é um robô"
# e só libera o vídeo para quem está logado). "" = desligado. O Downloader escolhe e guarda em downloader.json
BROWSERS = [("", "Desligado"), ("firefox", "Firefox"), ("chrome", "Chrome"), ("edge", "Edge"), ("brave", "Brave"),
            ("opera", "Opera")]
cookies_browser = ""


def _common(opts):
    """o que vale para todo pedido ao YouTube: o JavaScript (desafios do player) e o login do navegador, se ligado"""
    opts["js_runtimes"] = _js_runtimes()
    if cookies_browser:
        opts["cookiesfrombrowser"] = (cookies_browser,)
    return opts


def friendly_error(e):
    """a mensagem do yt-dlp em português e com o que fazer, para os erros que dá para resolver na tela"""
    msg = str(e).replace("ERROR: ", "").strip()
    low = msg.lower()
    name = dict(BROWSERS).get(cookies_browser, cookies_browser)
    if "not a bot" in low or "sign in to confirm" in low:
        if cookies_browser:
            return (f"O YouTube pediu login e não aceitou o do {name}. Abra o YouTube no {name}, confirme que está "
                    "logado e tente de novo (ou escolha outro navegador em Login do YouTube).")
        return ("O YouTube pediu login para baixar. Em Download › Login do YouTube, escolha o navegador em que você "
                "está logado no YouTube e tente de novo.")
    if cookies_browser and ("cookie" in low or "decrypt" in low or "could not copy" in low):
        return (f"Não consegui ler o login do {name}. Feche o {name} por completo e tente de novo, ou escolha "
                "outro navegador em Login do YouTube (o Firefox costuma funcionar melhor).")
    return msg


class Cancelled(Exception):
    pass


class _QuietLogger:
    """O .exe não tem console: tudo que o yt-dlp escreveria vai para cá (e os erros sobem como exceção)."""

    def debug(self, msg):
        pass

    info = warning = debug

    def error(self, msg):
        pass


def find_urls(text):
    return [u.rstrip(").,;") for u in URL_RE.findall(text or "")]


def _format(quality, prefer_h264):
    if quality == "audio":
        return "bestaudio/best"
    h = "" if quality == "best" else f"[height<={quality}]"
    if prefer_h264:
        # H.264 + AAC quando existir nessa resolução (o YouTube só tem H.264 até 1080p); senão o melhor que houver
        return f"bv*{h}[vcodec^=avc1]+ba[acodec^=mp4a]/bv*{h}[vcodec^=avc1]+ba/bv*{h}+ba/b{h}/b"
    return f"bv*{h}+ba/b{h}/b"


def _js_runtimes():
    """O YouTube exige um interpretador de JavaScript: usa o Node que vem com o instalador ou o do sistema."""
    import sys
    node = None
    if getattr(sys, "frozen", False):
        base = os.path.dirname(sys.executable)
        for candidate in (os.path.join(base, "node.exe"), os.path.join(base, "node", "node.exe"),
                          os.path.join(os.path.dirname(base), "node", "node.exe")):
            if os.path.isfile(candidate):
                node = candidate
                break
    node = node or shutil.which("node")
    return {"node": {"path": node}} if node else {}


def probe_codecs(path, ffprobe):
    out = subprocess.run([ffprobe, "-v", "error", "-print_format", "json", "-show_streams", path],
                         capture_output=True, text=True, encoding="utf-8", errors="replace",
                         creationflags=_NO_WINDOW)
    streams = json.loads(out.stdout or "{}").get("streams", [])
    v = next((s.get("codec_name") for s in streams if s.get("codec_type") == "video"), None)
    a = next((s.get("codec_name") for s in streams if s.get("codec_type") == "audio"), None)
    dur = next((float(s["duration"]) for s in streams if s.get("duration")), 0.0)
    return v, a, dur


def to_h264(path, ffmpeg, ffprobe, progress=None, cancelled=None):
    """Converte para H.264/AAC (usa a placa NVIDIA se houver; senão o processador)."""
    _, _, duration = probe_codecs(path, ffprobe)
    tmp = os.path.splitext(path)[0] + ".h264.mp4"
    for encoder in (["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "19"],
                    ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18"]):
        cmd = [ffmpeg, "-y", "-v", "error", "-nostdin", "-i", path, *encoder, "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-progress", "pipe:1", tmp]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                creationflags=_NO_WINDOW)
        for line in proc.stdout:
            if line.startswith("out_time_us=") and duration and progress:
                try:
                    progress(min(1.0, int(line.split("=")[1]) / 1e6 / duration))
                except ValueError:
                    pass
            if cancelled and cancelled():
                proc.kill()
                raise Cancelled()
        if proc.wait() == 0:
            os.replace(tmp, path)
            return
    if os.path.exists(tmp):
        os.remove(tmp)
    raise RuntimeError("Não foi possível converter o vídeo para H.264.")


def fetch_info(url, playlist=False):
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "noprogress": True, "logger": _QuietLogger(),
            "skip_download": True, "noplaylist": not playlist,
            "extract_flat": "in_playlist"}
    with yt_dlp.YoutubeDL(_common(opts)) as y:
        return y.extract_info(url, download=False)


# prévia: vídeo pequeno (H.264 decodifica mais leve) e o áudio separado, só links diretos (o ffmpeg pula para
# qualquer ponto com pedidos parciais, sem baixar o vídeo inteiro)
PREVIEW_FORMAT = ("bv*[height<=360][vcodec^=avc1][protocol^=http]+ba[protocol^=http]/"
                  "bv*[height<=480][protocol^=http]+ba[protocol^=http]/b[height<=480][protocol^=http]/b")


def ffmpeg_input(stream):
    """opções do ffmpeg para ler um link do YouTube: os cabeçalhos que o yt-dlp usaria e reconexão se cair"""
    headers = "".join(f"{k}: {v}\r\n" for k, v in (stream.get("http_headers") or {}).items())
    args = ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5"]
    return args + (["-headers", headers] if headers else [])


def resolve(url, fmt):
    """(info, streams): os links diretos do formato escolhido, sem baixar. streams: [{url, args, video, audio}]"""
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "noprogress": True, "logger": _QuietLogger(), "noplaylist": True,
            "format": fmt}
    with yt_dlp.YoutubeDL(_common(opts)) as y:
        info = y.extract_info(url, download=False)
    formats = info.get("requested_formats") or [info]
    # o YouTube só libera o link alguns segundos depois de gerado (antes disso responde 403); o yt-dlp espera também
    wait = max((f.get("available_at") or 0) for f in formats) - time.time()
    if wait > 0:
        time.sleep(min(wait, 30))
    streams = []
    for f in formats:
        if f.get("url"):
            streams.append({"url": f["url"], "args": ffmpeg_input(f),
                            "video": (f.get("vcodec") or "none") != "none",
                            "audio": (f.get("acodec") or "none") != "none"})
    if not streams:
        raise RuntimeError("O YouTube não devolveu um link para ler o vídeo.")
    return info, streams


def preview_streams(url):
    """o que a prévia precisa para tocar um vídeo do YouTube direto da internet"""
    info, streams = resolve(url, PREVIEW_FORMAT)
    video = next((s for s in streams if s["video"]), None)
    audio = next((s for s in streams if s["audio"]), None)
    if video is None:
        raise RuntimeError("Esse link não tem vídeo para mostrar.")
    return {"title": info.get("title") or url, "duration": float(info.get("duration") or 0),
            "thumbnail": info.get("thumbnail") or "", "video_url": video["url"], "video_args": video["args"],
            "audio_url": audio["url"] if audio else "", "audio_args": audio["args"] if audio else []}


def _stamp(t):
    """1m23.4s (vai no nome do arquivo do trecho)"""
    m, s = divmod(max(0.0, t), 60)
    return f"{int(m)}m{s:04.1f}s"


def _safe_name(text):
    import yt_dlp
    name = yt_dlp.utils.sanitize_filename(text or "video")
    return re.sub(r'[<>:"/\\|?*]', "_", name).strip(" .")[:150] or "video"


def download_section(url, folder, quality, ffmpeg, start, end, progress=None, cancelled=None):
    """Baixa só o trecho start–end (s): o ffmpeg lê os links do YouTube a partir de start e grava o trecho já em
    H.264/AAC (corte exato, no quadro). Só áudio: MP3. progress(fração). Retorna (caminho, info)."""
    info, streams = resolve(url, _format(quality, True))
    dur = max(0.1, end - start)
    audio_only = quality == "audio"
    ext = ".mp3" if audio_only else ".mp4"
    os.makedirs(folder, exist_ok=True)
    final = os.path.join(folder, f"{_safe_name(info.get('title'))} [{info.get('id', '')}] "
                                 f"({_stamp(start)}-{_stamp(end)}){ext}")
    tmp = os.path.splitext(final)[0] + ".part" + ext
    inputs = []
    for s in streams:   # -ss antes de cada -i: o ffmpeg pede ao servidor só a partir dali
        inputs += ["-ss", f"{start:.3f}", *s["args"], "-i", s["url"]]
    vi = next((i for i, s in enumerate(streams) if s["video"]), None)
    ai = next((i for i, s in enumerate(streams) if s["audio"]), None)
    if audio_only:
        if ai is None:
            raise RuntimeError("Esse vídeo não tem áudio.")
        variants = [["-map", f"{ai}:a:0", "-vn", "-c:a", "libmp3lame", "-b:a", "192k"]]
    else:
        if vi is None:
            raise RuntimeError("Esse link não tem vídeo.")
        maps = ["-map", f"{vi}:v:0"] + (["-map", f"{ai}:a:0", "-c:a", "aac", "-b:a", "192k"] if ai is not None else [])
        variants = [maps + enc + ["-pix_fmt", "yuv420p", "-movflags", "+faststart"]
                    for enc in (["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "19"],
                                ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18"])]
    error = ""
    for out_opts in variants:   # placa NVIDIA se houver; senão o processador
        cmd = [ffmpeg, "-y", "-v", "error", "-nostdin", *inputs, "-t", f"{dur:.3f}", *out_opts,
               "-progress", "pipe:1", tmp]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                encoding="utf-8", errors="replace", creationflags=_NO_WINDOW)
        try:
            for line in proc.stdout:
                if cancelled and cancelled():
                    proc.kill()
                    raise Cancelled()
                if line.startswith("out_time_us=") and progress:
                    try:
                        progress(min(1.0, int(line.split("=")[1]) / 1e6 / dur))
                    except ValueError:
                        pass
            error = proc.stderr.read().strip()
            if proc.wait() == 0 and os.path.exists(tmp):
                os.replace(tmp, final)
                return final, info
        except Cancelled:
            proc.wait()
            if os.path.exists(tmp):
                os.remove(tmp)
            raise
    if os.path.exists(tmp):
        os.remove(tmp)
    raise RuntimeError("Não foi possível baixar o trecho." + (f" {error.splitlines()[-1][:200]}" if error else ""))


def download(url, folder, quality, ffmpeg, prefer_h264=True, progress=None, cancelled=None):
    """Baixa um vídeo. progress(dict) recebe fase, fração, velocidade e tempo restante. Retorna o caminho final."""
    import yt_dlp
    os.makedirs(folder, exist_ok=True)
    state = {"files": []}

    def hook(d):
        if cancelled and cancelled():
            raise Cancelled()
        if d["status"] == "downloading" and progress:
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            progress({"phase": "download", "fraction": (d.get("downloaded_bytes", 0) / total) if total else 0.0,
                      "speed": d.get("speed") or 0, "eta": d.get("eta"),
                      "part": d.get("info_dict", {}).get("vcodec", "none") != "none"})
        elif d["status"] == "finished":
            state["files"].append(d.get("filename"))

    def post_hook(d):
        if d["status"] == "started" and progress:
            progress({"phase": "merge"})

    opts = {
        "quiet": True, "no_warnings": True, "noprogress": True, "logger": _QuietLogger(), "noplaylist": True,
        "format": _format(quality, prefer_h264),
        "outtmpl": os.path.join(folder, "%(title).150B [%(id)s].%(ext)s"),
        "windowsfilenames": True,
        "ffmpeg_location": os.path.dirname(ffmpeg),
        "progress_hooks": [hook], "postprocessor_hooks": [post_hook],
        "concurrent_fragment_downloads": 4,
    }
    _common(opts)
    if quality == "audio":
        opts["postprocessors"] = [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}]
    else:
        opts["merge_output_format"] = "mp4"
    with yt_dlp.YoutubeDL(opts) as y:
        info = y.extract_info(url, download=True)
        final = info.get("requested_downloads", [{}])[0].get("filepath") or y.prepare_filename(info)
    if quality == "audio":
        final = os.path.splitext(final)[0] + ".mp3"
    return final, info


def wait_file(path, timeout=10):
    """O Windows às vezes demora a liberar o arquivo recém-gravado."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            with open(path, "rb"):
                return True
        except OSError:
            time.sleep(0.3)
    return False
