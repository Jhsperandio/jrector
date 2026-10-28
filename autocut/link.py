"""Conexão ao vivo com o Premiere (pela extensão Jrector Link) e com o DaVinci Resolve (pela API de scripts).

Os dois lados viram o mesmo formato de estado:
  {"app": "premiere"|"resolve", "project": str, "timeline": str, "fps": float,
   "clips": [{"kind": "video"|"audio", "track": int, "path": str,
              "start": s, "end": s, "in": s, "out": s}]}   (tempos em segundos)
e aceitam o mesmo comando: importar um XML como nova sequência/timeline e abri-la.
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .engine import _NO_WINDOW

PORT = 47331              # Jrector
DOWNLOADER_PORT = 47332   # Downloader (a extensão do Premiere fala com os três)
FINDER_PORT = 47333       # Finder
STALE = 6.0   # sem notícia do Premiere por mais que isso = desconectado
# o painel da extensão (CEP) manda Origin "file://"; um site aberto no navegador manda o endereço dele, e um arquivo
# .html aberto no Chrome manda "null": os dois são recusados
EXTENSION_ORIGINS = ("file://",)


class PremiereLink:
    """Servidor HTTP local. A extensão do Premiere posta o estado e recebe comandos na resposta."""

    def __init__(self, port=PORT):
        self.port = port
        self.state = None
        self.last_seen = 0.0
        self._commands = []
        self._results = {}
        self._lock = threading.Lock()
        self._server = None

    def start(self):
        link = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _from_extension(self):
                return self.headers.get("Origin") in EXTENSION_ORIGINS

            def _reply(self, payload, code=200):
                data = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                if self._from_extension():   # só a extensão pode ler a resposta
                    self.send_header("Access-Control-Allow-Origin", self.headers.get("Origin"))
                    self.send_header("Vary", "Origin")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _refuse(self):
                return self._reply({"error": "só a extensão Jrector Link pode usar esta porta"}, 403)

            def do_OPTIONS(self):
                if not self._from_extension():
                    return self._refuse()
                self.send_response(204)
                self.send_header("Access-Control-Allow-Origin", self.headers.get("Origin"))
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Vary", "Origin")
                self.end_headers()

            def do_POST(self):
                if not self._from_extension():   # outro site ou programa: não lê comandos nem finge ser o Premiere
                    return self._refuse()
                try:
                    body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                except ValueError:
                    return self._reply({"error": "json inválido"}, 400)
                if self.path == "/premiere/state":
                    with link._lock:
                        link.state = body
                        link.last_seen = time.monotonic()
                        commands, link._commands = link._commands, []
                    return self._reply({"commands": commands})
                if self.path == "/premiere/commands":   # canal rápido: só entrega os comandos pendentes
                    with link._lock:
                        link.last_seen = time.monotonic() if link.state is not None else link.last_seen
                        commands, link._commands = link._commands, []
                    return self._reply({"commands": commands})
                if self.path == "/premiere/result":
                    with link._lock:
                        link._results[body.get("id")] = body
                    return self._reply({"ok": True})
                return self._reply({"error": "rota desconhecida"}, 404)

            def do_GET(self):
                if not self._from_extension():
                    return self._refuse()
                if self.path == "/ping":
                    return self._reply({"app": "Jrector", "ok": True})
                return self._reply({"error": "rota desconhecida"}, 404)

        try:
            self._server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        except OSError:
            return False   # porta ocupada (outro Jrector aberto)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return True

    def stop(self):
        if self._server:
            self._server.shutdown()

    def connected(self):
        return self.state is not None and time.monotonic() - self.last_seen < STALE

    def snapshot(self):
        if not self.connected() or not self.state.get("ok"):
            return None
        s = self.state
        return {"app": "premiere", "project": s.get("project", ""), "path": s.get("path") or "",
                "timeline": s.get("sequence") or "", "id": s.get("id") or "",
                "fps": float(s.get("fps") or 0), "clips": s.get("clips") or []}

    def request(self, command, timeout=60):
        """Entrega um comando à extensão (na próxima consulta dela) e espera a resposta."""
        cid = f"c{time.time_ns()}"
        with self._lock:
            self._commands.append(dict(command, id=cid))
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self._lock:
                if cid in self._results:
                    return self._results.pop(cid)
            time.sleep(0.2)
        return {"ok": False, "error": "O Premiere não respondeu. A extensão Jrector Link está instalada?"}

    def import_xml(self, path, timeout=60):
        """Pede ao Premiere para importar o XML e abrir a sequência."""
        return self.request({"cmd": "import_xml", "path": path.replace("\\", "/")}, timeout)

    def cut_in_place(self, job, timeout=300):
        """Corta a sequência ativa do Premiere nos trechos indicados (segundos da sequência)."""
        return self.request({"cmd": "cut_in_place", "job": job}, timeout)

    def import_files(self, paths, bin_name, timeout=120):
        """Importa arquivos num bin do projeto (criado se não existir)."""
        return self.request({"cmd": "import_files", "paths": [p.replace("\\", "/") for p in paths],
                             "bin": bin_name}, timeout)


def _is_transition(it):
    """o DaVinci lista as transições (ex.: Cross Fade) como itens da trilha: sem mídia e sem quadros de origem"""
    try:
        return it.GetMediaPoolItem() is None and it.GetSourceStartFrame() is None
    except Exception:  # noqa: BLE001
        return False


def _items(tl, kind, track):
    """clipes da trilha que dá para cortar: com início e fim, sem as transições (elas vão junto com os clipes)"""
    return [it for it in tl.GetItemListInTrack(kind, track) or []
            if it.GetStart() is not None and it.GetEnd() is not None and not _is_transition(it)]


RESOLVE_INSTALL = r"C:\Program Files\Blackmagic Design\DaVinci Resolve"
RESOLVE_MODULES = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"),
                               r"Blackmagic Design\DaVinci Resolve\Support\Developer\Scripting\Modules")
PROBE_ENV = "JRECTOR_RESOLVE_PROBE"
_probe_lock = threading.Lock()
_probe_result = None   # None: ainda não testou; "": a fusionscript carrega; texto: por que não


def _load_dvr():
    """Importa a API de scripts do Resolve (carrega a fusionscript.dll neste processo)."""
    os.environ.setdefault("RESOLVE_SCRIPT_API", os.path.dirname(RESOLVE_MODULES))
    os.environ.setdefault("RESOLVE_SCRIPT_LIB", os.path.join(RESOLVE_INSTALL, "fusionscript.dll"))
    if RESOLVE_MODULES not in sys.path:
        sys.path.append(RESOLVE_MODULES)
    import DaVinciResolveScript as dvr   # noqa: N813 - nome oficial do módulo
    return dvr


def resolve_probe_main():
    """Processo de teste (Jrector.exe com JRECTOR_RESOLVE_PROBE=1): só carrega a fusionscript.dll e sai."""
    _load_dvr()
    os._exit(0)


def resolve_blocked():
    """"" se a fusionscript.dll carrega neste Python; senão, o motivo.

    Uma fusionscript incompatível com a versão do Python (ex.: Resolve 20.3 com Python 3.12) derruba o processo
    inteiro com access violation, sem exceção que dê para pegar. Por isso ela é carregada antes num processo à parte,
    uma vez por execução: se ele cair, só a integração com o DaVinci fica desligada.
    """
    global _probe_result
    with _probe_lock:
        if _probe_result is None:
            if getattr(sys, "frozen", False):
                cmd = [sys.executable]
            else:
                cmd = [sys.executable, "-c", "from autocut import link; link.resolve_probe_main()"]
            root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            try:
                code = subprocess.run(cmd, cwd=root, env=dict(os.environ, **{PROBE_ENV: "1"}), capture_output=True,
                                      timeout=60, creationflags=_NO_WINDOW).returncode
            except (OSError, subprocess.TimeoutExpired) as e:
                code = type(e).__name__
            py = "%d.%d" % sys.version_info[:2]
            _probe_result = "" if code == 0 else \
                f"DaVinci aberto, mas a API de scripts dele é incompatível com o Python {py} do Jrector"
    return _probe_result


class ResolveLink:
    """Fala com o DaVinci Resolve pela API oficial de scripts (fusionscript)."""

    INSTALL = RESOLVE_INSTALL
    MODULES = RESOLVE_MODULES

    def __init__(self):
        self.resolve = None
        self.error = ""
        self._dvr = None
        self._media = {}   # id do item do Media Pool -> (caminho, fps): poupa duas chamadas por clipe a cada leitura
        self._media_project = None

    def installed(self):
        return os.path.isfile(os.path.join(self.INSTALL, "fusionscript.dll"))

    def blocked(self):
        """Motivo para a integração estar desligada ("" se não está). Só vale depois do primeiro snapshot."""
        return _probe_result or ""

    def _connect(self):
        if self._dvr is None:
            why = resolve_blocked()
            if why:
                self.error = why
                return None
            self._dvr = _load_dvr()
        self.resolve = self._dvr.scriptapp("Resolve")
        return self.resolve

    def snapshot(self):
        if not self.installed():
            return None
        try:
            if self.resolve is None and not self._connect():
                self.error = self.blocked() or "sem conexão"
                return None
            project = self.resolve.GetProjectManager().GetCurrentProject()
            timeline = project.GetCurrentTimeline() if project else None
        except Exception as e:  # noqa: BLE001 - Resolve fechado no meio do caminho
            self.resolve, self.error = None, str(e)
            return None
        if project is None:
            # Gerenciador de Projetos aberto ou projeto carregando: mantém a conexão (reconectar a cada leitura
            # enquanto o DaVinci abre o projeto é o que o travava)
            return None
        name = project.GetName()
        if name != self._media_project:
            self._media, self._media_project = {}, name
        state = {"app": "resolve", "project": name, "timeline": "", "fps": 0.0, "clips": []}
        if timeline is None:
            return state
        fps = float(timeline.GetSetting("timelineFrameRate") or 24)
        tl_start = timeline.GetStartFrame()
        state.update(timeline=timeline.GetName(), fps=fps)
        for kind in ("video", "audio"):
            for track in range(1, int(timeline.GetTrackCount(kind)) + 1):
                for item in timeline.GetItemListInTrack(kind, track) or []:
                    mpi = item.GetMediaPoolItem()
                    if not mpi:
                        continue
                    key = mpi.GetUniqueId()
                    if key not in self._media:
                        try:
                            media_fps = float(mpi.GetClipProperty("FPS") or 0)
                        except ValueError:
                            media_fps = 0.0
                        self._media[key] = (mpi.GetClipProperty("File Path") or "", media_fps)
                    path, src_fps = self._media[key]
                    if not path:
                        continue
                    src_fps = src_fps or fps
                    left = item.GetLeftOffset() / src_fps
                    state["clips"].append({
                        "kind": kind, "track": track - 1, "path": path,
                        "start": (item.GetStart() - tl_start) / fps, "end": (item.GetEnd() - tl_start) / fps,
                        "in": left, "out": left + item.GetDuration() / fps})
        return state

    def _gallery_root(self, pool, create=False):
        root = pool.GetRootFolder()
        found = next((f for f in root.GetSubFolderList() or [] if f.GetName() == "Jrector Galeria"), None)
        return found or (pool.AddSubFolder(root, "Jrector Galeria") if create else None)

    @staticmethod
    def _gallery_entry(clip):
        """item do Media Pool que a Galeria mostra: arquivo (SFX, vídeo…) ou Adjustment Clip (Generator) guardado
        com os efeitos (o zoom vai junto quando entra na timeline)"""
        path = clip.GetClipProperty("File Path") or ""
        if path:
            return {"kind": "media", "name": clip.GetName(), "path": path, "holder": ""}
        if clip.GetClipProperty("Type") == "Generator":
            try:
                frames = int(float(clip.GetClipProperty("Frames") or 0))
            except ValueError:
                frames = 0
            return {"kind": "dvadj", "name": clip.GetName(), "id": clip.GetUniqueId(), "frames": frames,
                    "fps": float(clip.GetClipProperty("FPS") or 0), "path": "", "holder": ""}
        return None

    def gallery_state(self):
        """Projeto aberto: nome, pasta do projeto (onde a Galeria procura a "Jrector Galeria" no disco) e as pastas de
        "Jrector Galeria" no Media Pool, na ordem do DaVinci (viram as abas da Galeria)."""
        try:
            project = self.resolve.GetProjectManager().GetCurrentProject()
            pool = project.GetMediaPool()
            bins = []
            gal = self._gallery_root(pool)
            if gal:
                def walk(folder, out):
                    for clip in folder.GetClipList() or []:
                        entry = self._gallery_entry(clip)
                        if entry:
                            out.append(entry)
                    for sub in folder.GetSubFolderList() or []:
                        walk(sub, out)
                loose = []
                for clip in gal.GetClipList() or []:   # soltos na raiz da "Jrector Galeria": aba "Geral"
                    entry = self._gallery_entry(clip)
                    if entry:
                        loose.append(entry)
                for sub in gal.GetSubFolderList() or []:
                    items = []
                    walk(sub, items)
                    bins.append({"name": sub.GetName(), "items": items})
                if loose:
                    bins.append({"name": "Geral", "items": loose})
            return {"ok": True, "project": project.GetName(),
                    "media_location": project.GetSetting("projectMediaLocation") or "", "bins": bins}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    def _gallery_bin(self, pool, category):
        """pasta "Jrector Galeria/<categoria>" do Media Pool (criada se não existir)"""
        gal = self._gallery_root(pool, create=True)
        if not category or category == "Geral":
            return gal
        return next((f for f in gal.GetSubFolderList() or [] if f.GetName() == category), None)             or pool.AddSubFolder(gal, category)

    @staticmethod
    def _clips_by_path(folder, out=None):
        out = {} if out is None else out
        for clip in folder.GetClipList() or []:
            path = clip.GetClipProperty("File Path") or ""
            if path:
                out[os.path.normcase(os.path.abspath(path))] = clip
        for sub in folder.GetSubFolderList() or []:
            ResolveLink._clips_by_path(sub, out)
        return out

    def gallery_sync(self, items):
        """Espelha a pasta "Jrector Galeria" do disco no Media Pool: uma pasta por categoria, cada arquivo importado
        uma vez. items: [{"category", "path"}]"""
        try:
            project = self.resolve.GetProjectManager().GetCurrentProject()
            pool = project.GetMediaPool()
            have = self._clips_by_path(self._gallery_root(pool, create=True))
            current, added = pool.GetCurrentFolder(), 0
            for it in items:
                path = os.path.normpath(it["path"])
                if os.path.normcase(os.path.abspath(path)) in have or not os.path.exists(path):
                    continue
                pool.SetCurrentFolder(self._gallery_bin(pool, it.get("category")))
                if pool.ImportMedia([path]):
                    added += 1
            pool.SetCurrentFolder(current)
            return {"ok": True, "added": added}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    def import_media(self, paths, folder_name):
        """Importa arquivos numa pasta do Media Pool (criada na raiz se não existir)."""
        try:
            project = self.resolve.GetProjectManager().GetCurrentProject()
            pool = project.GetMediaPool()
            root = pool.GetRootFolder()
            folder = next((f for f in root.GetSubFolderList() if f.GetName() == folder_name), None)
            folder = folder or pool.AddSubFolder(root, folder_name)
            pool.SetCurrentFolder(folder)
            items = pool.ImportMedia([os.path.normpath(p) for p in paths])
            if not items:
                return {"ok": False, "error": "O DaVinci não importou o arquivo."}
            return {"ok": True, "bin": folder.GetName(), "count": len(items)}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    # cores de marcador do Premiere (índice) -> nome de cor do DaVinci (o DaVinci não tem laranja nem branco)
    MARKER_COLORS = {0: "Green", 1: "Red", 2: "Purple", 3: "Sand", 4: "Yellow", 5: "Cream", 6: "Blue", 7: "Cyan"}
    MARKER_TAG = "CapMarker"

    def set_markers(self, markers, timeline_name=""):
        """Marcadores com duração na timeline atual. markers: [{start, end, name, comment, color}] em segundos.
        Os do CapMarker de antes (customData "CapMarker") saem; os outros ficam."""
        try:
            project = self.resolve.GetProjectManager().GetCurrentProject()
            timeline = project.GetCurrentTimeline() if project else None
            if timeline is None:
                return {"ok": False, "error": "Nenhuma timeline aberta no DaVinci."}
            if timeline_name and timeline.GetName() != timeline_name:
                return {"ok": False, "error": "A timeline aberta mudou. Analise de novo."}
            fps = float(timeline.GetSetting("timelineFrameRate") or 24)
            removed = 0
            while timeline.DeleteMarkerByCustomData(self.MARKER_TAG):
                removed += 1
            taken = set(timeline.GetMarkers() or {})
            added = 0
            for m in markers:
                frame = int(round(m["start"] * fps))
                while frame in taken:   # dois marcadores não podem ficar no mesmo frame
                    frame += 1
                duration = max(1, int(round(m["end"] * fps)) - frame)
                if timeline.AddMarker(frame, self.MARKER_COLORS.get(m.get("color", 0), "Blue"), m["name"],
                                      m.get("comment", ""), duration, self.MARKER_TAG):
                    added += 1
                    taken.add(frame)
            return {"ok": True, "sequence": timeline.GetName(), "added": added, "removed": removed}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    BACKUP_PREFIX = "Autocut backup - "

    def _folder(self, pool, name):
        root = pool.GetRootFolder()
        return next((f for f in root.GetSubFolderList() if f.GetName() == name), None) or pool.AddSubFolder(root, name)

    def cut_in_place(self, ranges, mode="remove", backup=True, xfade_frames=0, xfade_audio=False, xfade_video=False,
                     timeline_name=""):
        """Corta a timeline atual do DaVinci nos trechos indicados (segundos a partir do início da timeline).

        A API do DaVinci não tem navalha: cada clipe que atravessa uma borda é trocado pelos mesmos pedaços
        (mesma mídia, mesmo lugar), e aí os pedaços dentro dos trechos saem com ripple, que puxa todas as
        trilhas juntas (vídeo, áudio, títulos) e mantém tudo em sincronia."""
        try:
            project = self.resolve.GetProjectManager().GetCurrentProject()
            pool = project.GetMediaPool()
            tl = project.GetCurrentTimeline() if project else None
            if tl is None:
                return {"ok": False, "error": "Nenhuma timeline aberta no DaVinci."}
            if timeline_name and tl.GetName() != timeline_name:
                return {"ok": False, "error": "A timeline aberta mudou. Confira e aplique de novo."}
            fps = float(tl.GetSetting("timelineFrameRate") or 24)
            t0 = tl.GetStartFrame()
            cuts = []
            for s, e in sorted(ranges):
                a, b = t0 + int(round(s * fps)), t0 + int(round(e * fps))
                if b <= a:
                    continue
                if cuts and a <= cuts[-1][1]:
                    cuts[-1][1] = max(cuts[-1][1], b)
                else:
                    cuts.append([a, b])
            if not cuts:
                return {"ok": True, "sequence": tl.GetName(), "ranges": 0, "seconds": 0, "backup": "", "transitions": 0}
            kinds = ("audio",) if mode == "mute" else ("video", "audio")

            def crosses(it):
                s, e = it.GetStart(), it.GetEnd()
                if s is None or e is None:
                    return []
                return [x for c in cuts for x in c if s < x < e]

            # conferências antes de mexer em qualquer coisa
            for kind in kinds:
                for t in range(1, tl.GetTrackCount(kind) + 1):
                    items = _items(tl, kind, t)
                    hit = [it for it in items if crosses(it) or any(c[0] <= it.GetStart() < c[1] for c in cuts)]
                    if hit and tl.GetIsTrackLocked(kind, t):
                        return {"ok": False, "error": f"Destrave a trilha {'V' if kind == 'video' else 'A'}{t} "
                                                      "(cadeado) para aplicar os cortes. Nada foi cortado."}
                    for it in items:
                        if crosses(it) and it.GetMediaPoolItem() is None:
                            return {"ok": False, "error": f"“{it.GetName()}” na trilha {'V' if kind == 'video' else 'A'}"
                                                          f"{t} atravessa um trecho de corte, e títulos/geradores não "
                                                          "podem ser divididos pelo script. Nada foi cortado."}

            backup_name = ""
            if backup:
                base = tl.GetName()
                while base.startswith(self.BACKUP_PREFIX):
                    base = base[len(self.BACKUP_PREFIX):]
                copy = tl.DuplicateTimeline(self.BACKUP_PREFIX + base)
                if not copy:
                    return {"ok": False, "error": "O DaVinci não criou o backup da timeline; nada foi cortado."}
                backup_name = copy.GetName()
                try:
                    pool.MoveClips([copy.GetMediaPoolItem()], self._folder(pool, "Jrector"))
                except Exception:  # noqa: BLE001 - o backup existe mesmo se não der para mover de pasta
                    pass
                project.SetCurrentTimeline(tl)   # a cópia vira a atual: volta para a original

            # divide nas bordas dos trechos: o clipe sai e entram os pedaços dele, no mesmo lugar
            for kind in kinds:
                mtype = 1 if kind == "video" else 2
                for t in range(1, tl.GetTrackCount(kind) + 1):
                    for it in list(_items(tl, kind, t)):
                        points = sorted(set(crosses(it)))
                        if not points:
                            continue
                        mpi, s, e, left = it.GetMediaPoolItem(), it.GetStart(), it.GetEnd(), it.GetLeftOffset()
                        props, color, enabled = it.GetProperties() or {}, it.GetClipColor(), it.GetClipEnabled()
                        # o trecho de cada pedaço vai em quadros da MÍDIA: câmera a 29,97 numa timeline de 24 fps
                        # precisa converter (senão os pedaços saem curtos e ficam buracos); lido antes de tirar o clipe
                        try:
                            src0 = float(it.GetSourceStartFrame())
                        except Exception:  # noqa: BLE001 - DaVinci antigo: sem GetSourceStartFrame
                            src0 = float(left)
                        try:
                            ratio = float(mpi.GetClipProperty("FPS") or fps) / fps
                        except (TypeError, ValueError):
                            ratio = 1.0
                        try:   # o fim exato do clipe na mídia (o DaVinci devolve o último quadro; o Append quer o seguinte)
                            src1 = float(it.GetSourceEndFrame()) + 1
                        except Exception:  # noqa: BLE001
                            src1 = src0 + (e - s) * ratio
                        if not tl.DeleteClips([it], False):
                            return {"ok": False, "error": f"O DaVinci não deixou dividir “{it.GetName()}”."}

                        def src(x):
                            return src0 if x == s else src1 if x == e else src0 + (x - s) * ratio
                        edges = [s] + points + [e]
                        infos = [{"mediaPoolItem": mpi, "startFrame": int(round(src(a))), "endFrame": int(round(src(b))),
                                  "recordFrame": a, "trackIndex": t, "mediaType": mtype}
                                 for a, b in zip(edges, edges[1:])]
                        for piece in pool.AppendToTimeline(infos) or []:
                            try:
                                if props:
                                    piece.SetProperties({k: v for k, v in props.items() if not isinstance(v, dict)})
                                if color:
                                    piece.SetClipColor(color)
                                if not enabled:
                                    piece.SetClipEnabled(False)
                            except Exception:  # noqa: BLE001
                                pass
            if "video" in kinds:
                self._relink(tl, cuts)

            inside = []
            for kind in kinds:
                for t in range(1, tl.GetTrackCount(kind) + 1):
                    for it in _items(tl, kind, t):
                        s, e = it.GetStart(), it.GetEnd()
                        if any(c[0] <= s and e <= c[1] for c in cuts):
                            inside.append(it)
            if mode in ("disable", "mute"):
                for it in inside:
                    it.SetClipEnabled(False)
            elif inside and not tl.DeleteClips(inside, mode == "remove"):
                return {"ok": False, "error": "O DaVinci não apagou os trechos de silêncio."}

            added = 0
            if mode == "remove" and xfade_frames > 0 and (xfade_audio or xfade_video):
                gone, points = 0, []
                for a, b in cuts:
                    points.append(a - gone)
                    gone += b - a
                specs = []
                if xfade_audio:
                    specs.append(("audio", {"type": "Cross Fade +3 dB", "category": "audio"}))
                if xfade_video:
                    specs.append(("video", {"type": "Cross Dissolve", "category": "simple"}))
                for kind, spec in specs:
                    for t in range(1, tl.GetTrackCount(kind) + 1):
                        items = _items(tl, kind, t)
                        ends = {it.GetEnd() for it in items}
                        for it in items:
                            if it.GetStart() in points and it.GetStart() in ends:
                                opts = dict(spec, position="start", alignment="center", duration=int(xfade_frames))
                                if it.AddTransition(opts):
                                    added += 1
            removed = sum(b - a for a, b in cuts)
            return {"ok": True, "sequence": tl.GetName(), "ranges": len(cuts), "seconds": removed / fps,
                    "backup": backup_name, "transitions": added}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    # ---------- Finder no DaVinci ----------
    # transições que o script consegue pôr (nomes internos do DaVinci, em inglês)
    VIDEO_TRANSITIONS = ["Cross Dissolve", "Additive Dissolve", "Blur Dissolve", "Dip To Color Dissolve",
                         "Non-Additive Dissolve", "Smooth Cut", "Arrow Iris", "Cross Iris", "Diamond Iris", "Eye Iris",
                         "Hexagon Iris", "Oval Iris", "Pentagon Iris", "Square Iris", "Triangle Iris", "Barn Door",
                         "Push", "Slide", "Spin", "Split", "Box", "Heart", "Star", "Band Wipe", "Center Wipe",
                         "Clock Wipe", "Edge Wipe", "Radial Wipe", "Spiral Wipe", "Venetian Blind Wipe", "X Wipe"]
    AUDIO_TRANSITIONS = ["Cross Fade +3 dB", "Cross Fade 0 dB", "Cross Fade -3 dB"]
    FUSION_CATEGORIES = ("Blur", "Color", "Filter", "Film", "Effect", "Transform", "Stylize", "Light", "Warp")

    def dv_effects(self):
        """Efeitos que dá para pôr num clipe pelo Fusion: os ResolveFX e as ferramentas básicas do Fusion."""
        fu = self.resolve.Fusion()
        out = []
        for reg in (fu.GetRegList(1) or {}).values():
            try:
                a = reg.GetAttrs()
            except Exception:  # noqa: BLE001
                continue
            rid, name, cat = a.get("REGS_ID") or "", a.get("REGS_Name") or "", a.get("REGS_Category") or ""
            if not rid or not name:
                continue
            if cat.startswith("Resolve FX") or cat in self.FUSION_CATEGORIES:
                out.append({"id": rid, "name": name, "category": cat})
        grades = []   # PowerGrades da galeria do projeto
        try:
            gal = self.resolve.GetProjectManager().GetCurrentProject().GetGallery()
            for ai, album in enumerate(gal.GetGalleryPowerGradeAlbums() or []):
                for si, still in enumerate(album.GetStills() or []):
                    grades.append({"id": f"pg:{ai}:{si}", "name": album.GetLabel(still) or f"PowerGrade {si + 1}",
                                   "album": gal.GetAlbumName(album)})
        except Exception:  # noqa: BLE001 - sem galeria: segue sem PowerGrades
            pass
        return {"ok": True, "effects": out, "vtrans": self.VIDEO_TRANSITIONS, "atrans": self.AUDIO_TRANSITIONS,
                "grades": grades}

    def dv_save_grade(self, name, folder):
        """Salva a grade (nós da página Color) do clipe atual como .drx, para aplicar em outros clipes."""
        try:
            project = self.resolve.GetProjectManager().GetCurrentProject()
            tl = project.GetCurrentTimeline()
            if tl is None or tl.GetCurrentVideoItem() is None:
                return {"ok": False, "error": "Pare o cursor sobre o clipe com a grade no DaVinci."}
            still = tl.GrabStill()
            if not still:
                return {"ok": False, "error": "O DaVinci não capturou a grade (abra a página Color e tente de novo)."}
            album = project.GetGallery().GetCurrentStillAlbum()
            os.makedirs(folder, exist_ok=True)
            before = set(os.listdir(folder))
            safe = "".join(ch for ch in name if ch not in '\\/:*?"<>|').strip() or "Grade"
            ok = album.ExportStills([still], folder, safe, "drx")
            album.DeleteStills([still])   # o still era só o meio de exportar: não fica sobrando na galeria
            new = [f for f in os.listdir(folder) if f not in before and f.lower().endswith(".drx")]
            if not ok or not new:
                return {"ok": False, "error": "O DaVinci não exportou a grade."}
            final = os.path.join(folder, safe + ".drx")
            if os.path.exists(final):
                os.remove(final)
            os.replace(os.path.join(folder, new[0]), final)
            return {"ok": True, "path": final, "name": safe}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    def _powergrade_drx(self, ident):
        """exporta uma PowerGrade da galeria para um .drx temporário (a API só aplica grade a partir de arquivo)"""
        import tempfile
        _, ai, si = ident.split(":")
        gal = self.resolve.GetProjectManager().GetCurrentProject().GetGallery()
        album = (gal.GetGalleryPowerGradeAlbums() or [])[int(ai)]
        still = (album.GetStills() or [])[int(si)]
        folder = tempfile.mkdtemp(prefix="jrector_pg_")
        album.ExportStills([still], folder, "pg", "drx")
        found = [f for f in os.listdir(folder) if f.lower().endswith(".drx")]
        return os.path.join(folder, found[0]) if found else ""

    @staticmethod
    def _item_at_playhead(tl):
        """o clipe de vídeo da trilha mais alta sob o cursor (o GetCurrentVideoItem às vezes volta vazio)"""
        try:
            fps = int(round(float(tl.GetSetting("timelineFrameRate"))))
            h, m, s, f = (int(x) for x in tl.GetCurrentTimecode().replace(";", ":").split(":"))
        except (TypeError, ValueError):
            return None
        frame = ((h * 60 + m) * 60 + s) * fps + f
        for t in range(tl.GetTrackCount("video"), 0, -1):
            for it in tl.GetItemListInTrack("video", t) or []:
                if it.GetStart() <= frame < it.GetEnd():
                    return it
        return None

    def _selection(self, tl):
        """(clipes de vídeo, clipes de áudio) selecionados; sem seleção, o clipe de vídeo sob o cursor."""
        video_ids = {it.GetUniqueId() for t in range(1, tl.GetTrackCount("video") + 1)
                     for it in tl.GetItemListInTrack("video", t) or []}
        sel = tl.GetSelectedClips() or []
        if not sel:
            cur = tl.GetCurrentVideoItem() or self._item_at_playhead(tl)
            sel = [cur] if cur else []
        video = [it for it in sel if it.GetUniqueId() in video_ids]
        return video, [it for it in sel if it.GetUniqueId() not in video_ids]

    def dv_apply(self, kind, ident):
        """Aplica no DaVinci: dvfx (efeito pelo Fusion), dvtrans / dvatrans (transição no início), drx (grade)."""
        try:
            tl = self.resolve.GetProjectManager().GetCurrentProject().GetCurrentTimeline()
            if tl is None:
                return {"ok": False, "error": "Nenhuma timeline aberta no DaVinci."}
            video, audio = self._selection(tl)
            targets = audio if kind == "dvatrans" else video
            if not targets:
                return {"ok": False, "error": "Selecione um clipe na timeline do DaVinci (ou pare o cursor sobre ele)."}
            if kind == "drx" and ident.startswith("pg:"):
                ident = self._powergrade_drx(ident)
                if not ident:
                    return {"ok": False, "error": "Não consegui ler essa PowerGrade da galeria."}
            done = 0
            for it in targets:
                if kind == "dvfx":
                    comp = it.GetFusionCompByIndex(1) if it.GetFusionCompCount() else it.AddFusionComp()
                    out = comp.FindTool("MediaOut1")
                    src = out.Input.GetConnectedOutput() if out else None
                    tool = comp.AddTool(ident, -32768, -32768)
                    if not (out and src and tool):
                        continue
                    tool.FindMainInput(1).ConnectTo(src)        # entra no fim da cadeia, antes do MediaOut
                    out.Input.ConnectTo(tool.FindMainOutput(1))
                    done += 1
                elif kind in ("dvtrans", "dvatrans"):
                    if it.AddTransition({"type": ident, "category": "audio" if kind == "dvatrans" else "simple",
                                         "position": "start", "alignment": "center"}):
                        done += 1
                elif kind == "drx":
                    if it.GetNodeGraph().ApplyGradeFromDRX(ident, 0):
                        done += 1
            if not done:
                return {"ok": False, "error": "O DaVinci não aplicou (para transição, o clipe precisa de outro "
                                              "colado antes dele e de sobra de mídia)."}
            return {"ok": True, "count": done}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    # ---------- SpeedRamp no DaVinci (animações do Fusion) ----------
    @staticmethod
    def _ease_keys(orig, curve, lut):
        """Keyframes novos de uma animação do Fusion. orig: [(frame, valor)] ordenado.
        Curva Bezier: pontos e alças da curva viram keyframes com alças de verdade (alças do Fusion são relativas
        ao keyframe). Back/Elastic/Bounce: um keyframe por frame."""
        keys = {}
        n = len(lut) - 1
        for (f0, v0), (f1, v1) in zip(orig, orig[1:]):
            dt, dv = f1 - f0, v1 - v0
            if curve.mode == "bezier":
                pts = sorted(curve.points, key=lambda p: p.x)
                for k, p in enumerate(pts):
                    f = f0 + p.x * dt
                    key = keys.setdefault(f, {1: v0 + p.y * dv})
                    if k > 0:
                        key["LH"] = {1: p.hin[0] * dt, 2: p.hin[1] * dv}
                    if k < len(pts) - 1:
                        key["RH"] = {1: p.hout[0] * dt, 2: p.hout[1] * dv}
            else:
                frames = max(1, int(round(dt)))
                for i in range(frames + 1):
                    u = i / frames
                    x = u * n
                    j = min(n - 1, int(x))
                    y = lut[j] + (lut[j + 1] - lut[j]) * (x - j)
                    keys.setdefault(f0 + u * dt, {1: v0 + y * dv})
                ordered = sorted(keys)
                for a, b in zip(ordered, ordered[1:]):   # alças em linha reta: o Fusion não "arredonda" entre frames
                    step = (keys[b][1] - keys[a][1]) / 3
                    keys[a]["RH"] = {1: (b - a) / 3, 2: step}
                    keys[b]["LH"] = {1: -(b - a) / 3, 2: -step}
        return keys

    def dv_ease(self, curve_dict, lut, originals, baked, restore=False):
        """Aplica a curva (ou desfaz) em todas as animações do Fusion dos clipes selecionados."""
        from . import curves
        try:
            tl = self.resolve.GetProjectManager().GetCurrentProject().GetCurrentTimeline()
            if tl is None:
                return {"ok": False, "error": "Nenhuma timeline aberta no DaVinci."}
            video, _ = self._selection(tl)
            if not video:
                return {"ok": False, "error": "Selecione no DaVinci o clipe com a animação (ou pare o cursor sobre ele)."}
            curve = curves.Curve.from_dict(curve_dict)
            out_orig, out_baked, names, params, segments = {}, {}, [], 0, 0
            for it in video:
                for ci in range(1, it.GetFusionCompCount() + 1):
                    comp = it.GetFusionCompByIndex(ci)
                    for tool in (comp.GetToolList(False) or {}).values():
                        for inp in (tool.GetInputList() or {}).values():
                            src = inp.GetConnectedOutput()
                            spline = src.GetTool() if src else None
                            if spline is None or spline.ID != "BezierSpline":
                                continue
                            kf = spline.GetKeyFrames() or {}
                            if len(kf) < 2:
                                continue
                            pid = f"{it.GetUniqueId()}|{ci}|{tool.Name}|{inp.Name}"
                            if pid in originals and baked.get(pid) == len(kf):
                                orig = [tuple(x) for x in originals[pid]]
                            else:
                                orig = []
                                for f in sorted(kf):
                                    v = kf[f][1] if isinstance(kf[f], dict) else kf[f]
                                    if not isinstance(v, (int, float)):
                                        orig = []
                                        break
                                    orig.append((float(f), float(v)))
                                if len(orig) < 2:
                                    continue
                            if restore:
                                new = {f: {1: v} for f, v in orig}
                            else:
                                new = self._ease_keys(orig, curve, lut)
                                segments += len(orig) - 1
                            spline.SetKeyFrames(new, True)
                            out_orig[pid], out_baked[pid] = orig, len(spline.GetKeyFrames() or {})
                            names.append(f"{tool.Name} › {inp.Name}")
                            params += 1
            if not params:
                return {"ok": False, "error": "O clipe não tem animação no Fusion com dois ou mais keyframes. "
                                              "(No DaVinci o script só alcança os keyframes da página Fusion.)"}
            return {"ok": True, "params": params, "segments": segments, "names": names,
                    "originals": out_orig, "baked": out_baked}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    # ---------- presets de zoom no DaVinci (Fusion do Adjustment Clip) ----------
    ZOOM_PREFIX = "JrectorZoom"   # nome das ferramentas que o Jrector põe: aplicar de novo troca, não empilha

    @staticmethod
    def _chain(comp):
        """ferramentas entre o MediaIn e o MediaOut, na ordem da imagem"""
        out = comp.FindTool("MediaOut1")
        chain, src = [], out.Input.GetConnectedOutput() if out else None
        while src:
            tool = src.GetTool()
            if tool is None or tool.ID == "MediaIn":
                break
            chain.insert(0, tool)
            main = tool.FindMainInput(1)
            src = main.GetConnectedOutput() if main else None
        return out, chain

    def dv_zoom_read(self):
        """Lê o zoom feito no Fusion do Adjustment Clip selecionado (ferramentas, valores e keyframes)."""
        from . import zoompreset
        try:
            tl = self.resolve.GetProjectManager().GetCurrentProject().GetCurrentTimeline()
            if tl is None:
                return {"ok": False, "error": "Nenhuma timeline aberta no DaVinci."}
            video, _ = self._selection(tl)
            if not video:
                return {"ok": False, "error": "Selecione no DaVinci o Adjustment Clip com o zoom."}
            it = video[0]
            if not it.GetFusionCompCount():
                return {"ok": False, "error": f"“{it.GetName()}” não tem zoom no Fusion. Faça o zoom na página Fusion "
                                              "dele (um Transform com keyframes) e salve de novo."}
            _, chain = self._chain(it.GetFusionCompByIndex(1))
            tools, skipped = [], []
            for tool in chain:
                inputs = {}
                for inp in (tool.GetInputList() or {}).values():
                    attrs = inp.GetAttrs() or {}
                    iid = attrs.get("INPS_ID")
                    if not iid or attrs.get("INPS_DataType") not in ("Number", "Point"):
                        continue
                    src = inp.GetConnectedOutput()
                    mod = src.GetTool() if src else None
                    if mod is not None and mod.ID == "BezierSpline":
                        keys = {float(f): {k: v for k, v in key.items() if k in (1, "LH", "RH", "Flags")}
                                for f, key in (mod.GetKeyFrames() or {}).items() if isinstance(key, dict)}
                        if keys:
                            inputs[iid] = {"keys": keys}
                    elif mod is not None:   # caminho (XYPath) e outros animadores: fica de fora
                        skipped.append(f"{tool.Name} › {iid}")
                    else:
                        value = tool.GetInput(iid, 0)
                        if isinstance(value, (int, float)) or (isinstance(value, dict) and 1 in value):
                            inputs[iid] = {"value": value}
                tools.append({"id": tool.ID, "inputs": inputs})
            if not tools:
                return {"ok": False, "error": f"O Fusion de “{it.GetName()}” está vazio (só MediaIn e MediaOut)."}
            preset = {"jrector": "dvzoom", "version": 1, "fps": float(tl.GetSetting("timelineFrameRate") or 24),
                      "tools": tools}
            preset["length"] = zoompreset.length(preset)
            return {"ok": True, "preset": preset, "clip": it.GetName(), "skipped": skipped}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    def dv_zoom_apply(self, preset, scale=1.0, time=1.0):
        """Aplica um preset de zoom no Fusion dos clipes selecionados (de preferência Adjustment Clips).
        scale = força do zoom (1 = como foi salvo); time = duração (2 = o dobro)."""
        from . import zoompreset
        try:
            tl = self.resolve.GetProjectManager().GetCurrentProject().GetCurrentTimeline()
            if tl is None:
                return {"ok": False, "error": "Nenhuma timeline aberta no DaVinci."}
            video, _ = self._selection(tl)
            if not video:
                return {"ok": False, "error": "Selecione no DaVinci o Adjustment Clip (ou pare o cursor sobre ele)."}
            done = 0
            for it in video:
                comp = it.GetFusionCompByIndex(1) if it.GetFusionCompCount() else it.AddFusionComp()
                out, chain = self._chain(comp)
                if out is None:
                    continue
                for tool in chain:   # tira o zoom do Jrector que já estava (religa a cadeia sem ele)
                    if tool.Name.startswith(self.ZOOM_PREFIX):
                        before = tool.FindMainInput(1).GetConnectedOutput()
                        for other in chain + [out]:
                            main = out.Input if other is out else other.FindMainInput(1)
                            src = main.GetConnectedOutput() if main else None
                            if src and src.GetTool() and src.GetTool().Name == tool.Name:
                                main.ConnectTo(before)
                        tool.Delete()
                src = out.Input.GetConnectedOutput()
                for n, spec in enumerate(preset.get("tools", []), start=1):
                    tool = comp.AddTool(spec["id"], -32768, -32768)
                    if tool is None:
                        continue
                    tool.SetAttrs({"TOOLS_Name": f"{self.ZOOM_PREFIX}{n}"})
                    tool.FindMainInput(1).ConnectTo(src)
                    src = tool.FindMainOutput(1)
                    for iid, data in spec.get("inputs", {}).items():
                        size = zoompreset.is_size(iid)
                        try:
                            if "keys" in data:
                                setattr(tool, iid, comp.BezierSpline())
                                spline = getattr(tool, iid).GetConnectedOutput().GetTool()
                                spline.SetKeyFrames(zoompreset.adjust_keys(data["keys"], time, scale, size), True)
                            else:
                                value = data["value"]
                                if size and isinstance(value, (int, float)):
                                    value = 1 + (value - 1) * scale
                                if tool.GetInput(iid, 0) != value:   # só o que difere do padrão do efeito
                                    tool.SetInput(iid, value)
                        except Exception:  # noqa: BLE001 - uma entrada que não aceita valor não derruba o preset
                            continue
                out.Input.ConnectTo(src)
                done += 1
            if not done:
                return {"ok": False, "error": "O DaVinci não aplicou o zoom."}
            return {"ok": True, "count": done}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    @staticmethod
    def _cursor(tl):
        fps = float(tl.GetSetting("timelineFrameRate") or 24)
        h, m, s, f = [int(x) for x in re.split(r"[:;]", tl.GetCurrentTimecode())]
        return ((h * 60 + m) * 60 + s) * int(round(fps)) + f

    def dv_insert_adjustment(self, clip_id, strength=1.0, time=1.0):
        """Põe um Adjustment Clip guardado em "Jrector Galeria" no cursor, numa trilha acima de tudo o que está ali
        (assim ele afeta os clipes de baixo). strength / time mudam a força e a duração do zoom que veio com ele."""
        from . import zoompreset
        try:
            project = self.resolve.GetProjectManager().GetCurrentProject()
            pool, tl = project.GetMediaPool(), project.GetCurrentTimeline()
            if tl is None:
                return {"ok": False, "error": "Nenhuma timeline aberta no DaVinci."}
            gal = self._gallery_root(pool)
            item = None

            def find(folder):
                for clip in folder.GetClipList() or []:
                    if clip.GetUniqueId() == clip_id:
                        return clip
                for sub in folder.GetSubFolderList() or []:
                    got = find(sub)
                    if got:
                        return got
                return None
            item = find(gal) if gal else None
            if item is None:
                return {"ok": False, "error": "Esse Adjustment Clip não está mais na pasta Jrector Galeria do Media Pool."}
            at = self._cursor(tl)
            try:
                dur = int(float(item.GetClipProperty("Frames") or 0)) or 1
            except ValueError:
                dur = 1
            busy = [t for t in range(1, tl.GetTrackCount("video") + 1)
                    if any(it.GetStart() < at + dur and it.GetEnd() > at for it in tl.GetItemListInTrack("video", t) or [])]
            track = (max(busy) if busy else 0) + 1
            while track <= tl.GetTrackCount("video") and tl.GetIsTrackLocked("video", track):
                track += 1
            while tl.GetTrackCount("video") < track:
                tl.AddTrack("video")
            placed = pool.AppendToTimeline([{"mediaPoolItem": item, "recordFrame": at, "trackIndex": track,
                                             "mediaType": 1}])
            if not placed:
                return {"ok": False, "error": "O DaVinci não colocou o Adjustment Clip na timeline."}
            changed, curve = 0, []
            for p in placed:   # a curva de tamanho original (a Galeria desenha no cartão)
                for i in range(1, (p.GetFusionCompCount() or 0) + 1):
                    for tool in (p.GetFusionCompByIndex(i).GetToolList(False) or {}).values():
                        for inp in (tool.GetInputList() or {}).values():
                            src = inp.GetConnectedOutput()
                            mod = src.GetTool() if src else None
                            if not curve and mod is not None and mod.ID == "BezierSpline" \
                                    and zoompreset.is_size((inp.GetAttrs() or {}).get("INPS_ID")):
                                curve = sorted((float(f), k[1]) for f, k in (mod.GetKeyFrames() or {}).items()
                                               if isinstance(k, dict) and isinstance(k.get(1), (int, float)))
            if abs(strength - 1) > 0.001 or abs(time - 1) > 0.001:   # força e tempo escolhidos na Galeria
                for p in placed:
                    for i in range(1, (p.GetFusionCompCount() or 0) + 1):
                        comp = p.GetFusionCompByIndex(i)
                        for tool in (comp.GetToolList(False) or {}).values():
                            for inp in (tool.GetInputList() or {}).values():
                                src = inp.GetConnectedOutput()
                                mod = src.GetTool() if src else None
                                if mod is None or mod.ID != "BezierSpline":
                                    continue
                                iid = (inp.GetAttrs() or {}).get("INPS_ID")
                                keys = {float(f): {k: v for k, v in key.items() if k in (1, "LH", "RH", "Flags")}
                                        for f, key in (mod.GetKeyFrames() or {}).items() if isinstance(key, dict)}
                                if keys:
                                    mod.SetKeyFrames(zoompreset.adjust_keys(keys, time, strength,
                                                                            zoompreset.is_size(iid)), True)
                                    changed += 1
            return {"ok": True, "kind": "adjustment", "track": track, "animated": changed, "curve": curve,
                    "fps": float(tl.GetSetting("timelineFrameRate") or 24)}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    # ---------- Color: a cor do DaVinci vai para o Premiere como LUT ----------
    @staticmethod
    def _tc(frame, fps):
        f = int(frame)
        return f"{f // (3600 * fps):02d}:{f // (60 * fps) % 60:02d}:{f // fps % 60:02d}:{f % fps:02d}"

    def dv_color_clips(self):
        """Clipes de vídeo da timeline atual (de qual copiar a cor); o que está sob o cursor vem marcado."""
        try:
            tl = self.resolve.GetProjectManager().GetCurrentProject().GetCurrentTimeline()
            if tl is None:
                return {"ok": False, "error": "Nenhuma timeline aberta no DaVinci."}
            fps = int(round(float(tl.GetSetting("timelineFrameRate") or 24)))
            cur = tl.GetCurrentVideoItem() or self._item_at_playhead(tl)
            cur_id = cur.GetUniqueId() if cur else None
            clips = []
            for t in range(1, tl.GetTrackCount("video") + 1):
                for it in tl.GetItemListInTrack("video", t) or []:
                    mpi = it.GetMediaPoolItem()
                    if mpi is None:   # títulos, geradores: sem cor de câmera para copiar
                        continue
                    # quadro do meio do trecho usado, em segundos da mídia (a prévia tira o quadro do arquivo bruto)
                    try:
                        src_fps = float(mpi.GetClipProperty("FPS") or fps)
                        mid = (float(it.GetSourceStartFrame()) + float(it.GetSourceEndFrame())) / 2 / src_fps
                    except (TypeError, ValueError):
                        mid = 0.0
                    clips.append({"id": it.GetUniqueId(), "name": it.GetName(), "track": t,
                                  "tc": self._tc(it.GetStart(), fps), "current": it.GetUniqueId() == cur_id,
                                  "path": mpi.GetClipProperty("File Path") or "", "mid": mid})
            clips.sort(key=lambda c: (c["tc"], c["track"]))
            return {"ok": True, "timeline": tl.GetName(), "clips": clips}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    LUT_POINTS, LUT_BLOCK = 33, 6   # LUT de 33 pontos por canal; cada cor num bloco de 6x6 px na imagem de cores

    def dv_export_lut(self, clip_id, folder):
        """Cor de um clipe como LUT .cube de 33 pontos, fiel ao que o DaVinci mostra.

        O "exportar LUT" do DaVinci deixa de fora efeitos OFX (ex.: Color Space Transform) e a cor sai diferente.
        Por isso o LUT é renderizado: uma imagem com as 33³ cores recebe a grade do clipe (.drx) numa timeline
        temporária, o DaVinci exporta o quadro e cada cor processada vira um ponto do LUT. Entra tudo o que é cor;
        o que depende da posição na imagem (janelas, máscaras, desfoque) não cabe em LUT nenhum.
        Se der errado, usa o ExportLUT do DaVinci. A página, a timeline e o cursor voltam como estavam."""
        try:
            project = self.resolve.GetProjectManager().GetCurrentProject()
            tl = project.GetCurrentTimeline()
            if tl is None:
                return {"ok": False, "error": "Nenhuma timeline aberta no DaVinci."}
            item = None
            for t in range(1, tl.GetTrackCount("video") + 1):
                for it in tl.GetItemListInTrack("video", t) or []:
                    if it.GetUniqueId() == clip_id:
                        item = it
            if item is None:
                return {"ok": False, "error": "O clipe não está mais na timeline do DaVinci: atualize a lista."}
            fps = int(round(float(tl.GetSetting("timelineFrameRate") or 24)))
            stem = f"{tl.GetName()} - {os.path.splitext(item.GetName())[0]} {self._tc(item.GetStart(), fps)}"
            stem = "".join(ch for ch in stem.replace(":", "-") if ch not in '\\/:*?"<>|').strip()
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, stem + ".cube")
            if os.path.exists(path):
                os.remove(path)
            page, tc0 = self.resolve.GetCurrentPage(), tl.GetCurrentTimecode()
            try:
                ok, how = self._render_lut(project, tl, item, fps, path), "render"
            except Exception:  # noqa: BLE001 - qualquer falha: o LUT do próprio DaVinci, menos fiel
                ok = False
            finally:
                project.SetCurrentTimeline(tl)
                tl.SetCurrentTimecode(tc0)
            if not ok:
                how = "export"
                if self.resolve.GetCurrentPage() != "color":
                    self.resolve.OpenPage("color")
                ok = item.ExportLUT(self.resolve.EXPORT_LUT_33PTCUBE, path)
            if page and self.resolve.GetCurrentPage() != page:
                self.resolve.OpenPage(page)
            if not ok or not os.path.exists(path):
                return {"ok": False, "error": "O DaVinci não exportou o LUT desse clipe."}
            return {"ok": True, "path": path, "name": item.GetName(), "how": how}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    def _render_lut(self, project, tl, item, fps, path):
        import tempfile
        import time
        import numpy as np
        from PIL import Image
        n, b = self.LUT_POINTS, self.LUT_BLOCK
        w = int(project.GetSetting("timelineResolutionWidth") or 1920)
        h = int(project.GetSetting("timelineResolutionHeight") or 1080)
        cols, rows = w // b, h // b
        if cols * rows < n ** 3:
            return False
        work = tempfile.mkdtemp(prefix="jrector_lut_")
        # imagem com as n³ cores: r varia mais rápido, depois g, depois b; cada cor num bloco bxb
        idx = np.arange(n ** 3)
        levels = np.round(np.stack([idx % n, (idx // n) % n, idx // (n * n)], axis=1) * 255.0 / (n - 1)).astype(np.uint8)
        ys, xs = np.divmod(idx, cols)
        blocks = np.zeros((rows, b, cols, b, 3), np.uint8)
        blocks[ys, :, xs, :] = levels[:, None, None, :]
        img = np.zeros((h, w, 3), np.uint8)   # do tamanho da timeline: o quadro sai sem redimensionar
        img[:rows * b, :cols * b] = blocks.reshape(rows * b, cols * b, 3)
        cores = os.path.join(work, "jrector_cores.png")
        Image.fromarray(img).save(cores)
        # a grade do clipe como .drx: still da galeria com o cursor sobre o clipe (apagado em seguida)
        self.resolve.OpenPage("color")
        tl.SetCurrentTimecode(self._tc(item.GetStart() + item.GetDuration() // 2, fps))
        time.sleep(0.5)
        still = tl.GrabStill()
        if not still:
            return False
        album = project.GetGallery().GetCurrentStillAlbum()
        album.ExportStills([still], work, "grade", "drx")
        album.DeleteStills([still])
        drx = next((os.path.join(work, f) for f in os.listdir(work) if f.lower().endswith(".drx")), None)
        if not drx:
            return False
        pool = project.GetMediaPool()
        current, folder, tmp = pool.GetCurrentFolder(), pool.AddSubFolder(pool.GetRootFolder(), "(Jrector temp)"), None
        try:
            pool.SetCurrentFolder(folder)
            got = pool.ImportMedia([cores]) or []
            if not got:
                return False
            tmp = pool.CreateTimelineFromClips("(Jrector cores)", [got[0]])
            project.SetCurrentTimeline(tmp)
            target = (tmp.GetItemListInTrack("video", 1) or [None])[0]
            if target is None or not target.GetNodeGraph().ApplyGradeFromDRX(drx, 0):
                return False
            time.sleep(0.5)
            frame = os.path.join(work, "cores_gradeadas.png")
            if not project.ExportCurrentFrameAsStill(frame) or not os.path.exists(frame):
                return False
        finally:
            project.SetCurrentTimeline(tl)
            if tmp:
                pool.DeleteTimelines([tmp])
            pool.DeleteFolders([folder])
            pool.SetCurrentFolder(current)
        g = np.asarray(Image.open(frame).convert("RGB"), np.float64)
        if g.shape[0] < rows * b or g.shape[1] < cols * b:
            return False
        c = b // 2   # o centro de cada bloco (2x2 px), longe da borda com o vizinho
        cy, cx = ys * b + c, xs * b + c
        rgb = (g[cy - 1, cx - 1] + g[cy - 1, cx] + g[cy, cx - 1] + g[cy, cx]) / 4 / 255.0
        with open(path, "w", encoding="ascii") as fh:
            fh.write(f'TITLE "Jrector - {os.path.splitext(item.GetName())[0]}"\nLUT_3D_SIZE {n}\n')
            fh.writelines(f"{v[0]:.6f} {v[1]:.6f} {v[2]:.6f}\n" for v in rgb)
        return True

    # ---------- Galeria no DaVinci (SFX e mídia) ----------
    def dv_insert_media(self, path, audio, start=0.0, end=0.0, gain=0.0, anchor=0.0, scale=1.0, dx=0.0, dy=0.0,
                        category=""):
        """Coloca um arquivo da Galeria no cursor, na primeira trilha livre (cria uma se precisar)."""
        try:
            project = self.resolve.GetProjectManager().GetCurrentProject()
            pool, tl = project.GetMediaPool(), project.GetCurrentTimeline()
            if tl is None:
                return {"ok": False, "error": "Nenhuma timeline aberta no DaVinci."}
            norm = os.path.normcase(os.path.abspath(path))
            item = self._clips_by_path(self._gallery_root(pool, create=True)).get(norm)   # já está na Galeria do projeto
            folder = self._gallery_bin(pool, category)
            if item is None:
                current = pool.GetCurrentFolder()
                pool.SetCurrentFolder(folder)
                got = pool.ImportMedia([os.path.normpath(path)]) or []
                pool.SetCurrentFolder(current)
                item = got[0] if got else None
            if item is None:
                return {"ok": False, "error": "O DaVinci não importou o arquivo."}
            fps = float(tl.GetSetting("timelineFrameRate") or 24)
            nominal = int(round(fps))
            h, m, s, f = [int(x) for x in re.split(r"[:;]", tl.GetCurrentTimecode())]
            at = ((h * 60 + m) * 60 + s) * nominal + f
            at = max(tl.GetStartFrame(), at - int(round(anchor * fps)))   # o marcador cai no cursor
            try:
                dur = int(float(item.GetClipProperty("Frames") or 0)) or nominal * 5
            except ValueError:
                dur = nominal * 5
            kind = "audio" if audio else "video"
            track = None
            for t in range(1, tl.GetTrackCount(kind) + 1):
                if tl.GetIsTrackLocked(kind, t):
                    continue
                if not any(it.GetStart() < at + dur and it.GetEnd() > at for it in tl.GetItemListInTrack(kind, t) or []):
                    track = t
                    break
            if track is None:
                tl.AddTrack(kind, "stereo") if audio else tl.AddTrack(kind)
                track = tl.GetTrackCount(kind)
            info = {"mediaPoolItem": item, "recordFrame": at, "trackIndex": track, "mediaType": 2 if audio else 1}
            if start or end:   # trecho escolhido na prévia (em quadros da mídia)
                try:
                    src_fps = float(item.GetClipProperty("FPS") or fps)
                except ValueError:
                    src_fps = fps
                info["startFrame"] = int(round(start * src_fps))
                if end:
                    info["endFrame"] = int(round(end * src_fps))
            placed = pool.AppendToTimeline([info])
            if not placed:
                return {"ok": False, "error": "O DaVinci não colocou o arquivo na timeline."}
            if gain:
                for p in placed:
                    try:
                        p.SetProperties({"AudioVolume": float(gain)})
                    except Exception:  # noqa: BLE001
                        pass
            if not audio and (abs(scale - 1) > 0.001 or dx or dy):   # escala e posição escolhidas na Galeria
                w = float(tl.GetSetting("timelineResolutionWidth") or 1920)
                h = float(tl.GetSetting("timelineResolutionHeight") or 1080)
                for p in placed:
                    try:
                        p.SetProperty("ZoomX", float(scale))
                        p.SetProperty("ZoomY", float(scale))
                        p.SetProperty("Pan", float(dx) * w)
                        p.SetProperty("Tilt", -float(dy) * h)   # no DaVinci o Y positivo sobe
                    except Exception:  # noqa: BLE001
                        pass
            return {"ok": True, "kind": "media", "track": track}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    @staticmethod
    def _relink(tl, cuts):
        """liga de novo vídeo e áudio dos pedaços que nasceram juntos (mesma mídia, mesmo lugar)"""
        edges = {x for c in cuts for x in c}
        pieces = {}
        for kind in ("video", "audio"):
            for t in range(1, tl.GetTrackCount(kind) + 1):
                for it in _items(tl, kind, t):
                    if it.GetStart() in edges or it.GetEnd() in edges:
                        mpi = it.GetMediaPoolItem()
                        if mpi is not None:
                            pieces.setdefault((mpi.GetUniqueId(), it.GetStart(), it.GetEnd()), []).append(it)
        for group in pieces.values():
            if len(group) > 1:
                tl.SetClipsLinked(group, True)

    def import_xml(self, path, name):
        try:
            project = self.resolve.GetProjectManager().GetCurrentProject()
            pool = project.GetMediaPool()
            timeline = pool.ImportTimelineFromFile(path, {"timelineName": name, "importSourceClips": True})
            if not timeline:
                return {"ok": False, "error": "O DaVinci recusou o XML."}
            project.SetCurrentTimeline(timeline)
            return {"ok": True, "sequence": timeline.GetName()}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}


def timeline_files(state):
    """Arquivos na ordem da timeline, com o trecho usado de cada clipe.

    Usa a primeira trilha de vídeo; sem vídeo, a primeira de áudio.
    """
    clips = state.get("clips") or []
    main = [c for c in clips if c["kind"] == "video" and c["track"] == 0] or \
           [c for c in clips if c["kind"] == "audio" and c["track"] == 0]
    main.sort(key=lambda c: c["start"])
    return [c for c in main if c.get("path") and os.path.isfile(c["path"])]
