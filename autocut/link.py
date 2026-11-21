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

    # ---------- Davinci BKP ----------
    NO_API = ("Não conectou à API do DaVinci. Precisa do DaVinci Resolve Studio aberto com Preferências > Sistema > "
              "Geral > Script externo: Local.")

    def _bkp_project(self):
        """(gerenciador, projeto, erro) do projeto aberto, conectando se ainda não conectou"""
        if self.resolve is None and not self._connect():
            return None, None, self.blocked() or self.NO_API
        pm = self.resolve.GetProjectManager()
        project = pm.GetCurrentProject() if pm else None
        if project is None:
            return pm, None, "Nenhum projeto aberto no DaVinci."
        return pm, project, ""

    def media_items(self):
        """Todas as mídias do Media Pool do projeto aberto: ({"project", "items": [{id, name, path, type,
        resolution, duration, bin}]}, erro). bin: caminho do bin a partir da raiz ("" na raiz, "A/B")."""
        try:
            _, project, err = self._bkp_project()
            if err:
                return None, err
            self._bkp_clips = {}
            items = []

            def walk(folder, where):
                for clip in folder.GetClipList() or []:
                    props = clip.GetClipProperty() or {}
                    cid = clip.GetUniqueId()
                    self._bkp_clips[cid] = clip
                    items.append({"id": cid, "name": clip.GetName(), "path": props.get("File Path") or "",
                                  "type": props.get("Type") or "", "resolution": props.get("Resolution") or "",
                                  "duration": props.get("Duration") or "", "bin": where})
                for sub in folder.GetSubFolderList() or []:
                    walk(sub, f"{where}/{sub.GetName()}" if where else sub.GetName())
            walk(project.GetMediaPool().GetRootFolder(), "")
            return {"project": project.GetName(), "items": items}, ""
        except Exception as e:  # noqa: BLE001 - Resolve fechado no meio da leitura
            return None, str(e)

    def relink(self, item, path):
        """Reaponta o clipe (de media_items) para path com ReplaceClip, sem mexer na timeline, e confere que o
        "File Path" mudou. (ok, erro)"""
        try:
            clip = getattr(self, "_bkp_clips", {}).get(item["id"])
            if clip is None:
                return False, "o clipe não está mais no Media Pool (analise de novo)"
            if not clip.ReplaceClip(path):
                return False, "o DaVinci recusou o ReplaceClip"
            now = clip.GetClipProperty("File Path") or ""
            if os.path.normcase(os.path.normpath(now)) != os.path.normcase(os.path.normpath(path)):
                return False, f"depois do ReplaceClip o clipe aponta para {now or '(vazio)'}"
            return True, ""
        except Exception as e:  # noqa: BLE001
            return False, str(e)

    def organize_bins(self, mapping):
        """Move os clipes para os bins {"Projeto/Locução": [itens de media_items]} (criados se faltam) e apaga os
        bins antigos que tinham mídia e ficaram vazios. Rodar de novo não duplica bins. (ok, erro)"""
        try:
            _, project, err = self._bkp_project()
            if err:
                return False, err
            pool = project.GetMediaPool()
            root = pool.GetRootFolder()
            clips = getattr(self, "_bkp_clips", {})

            def count(folder, where, out):   # quantas mídias cada bin tinha antes (com os de dentro)
                n = len(folder.GetClipList() or [])
                for sub in folder.GetSubFolderList() or []:
                    n += count(sub, f"{where}/{sub.GetName()}" if where else sub.GetName(), out)
                out[where] = n
                return n
            before = {}
            count(root, "", before)

            errors = []
            for target, items in mapping.items():
                folder, where = root, ""
                for name in target.split("/"):
                    where = f"{where}/{name}" if where else name
                    sub = next((f for f in folder.GetSubFolderList() or [] if f.GetName() == name), None)
                    folder = sub or pool.AddSubFolder(folder, name)
                    if folder is None:
                        break
                if folder is None:
                    errors.append(f"não criou o bin {target}")
                    continue
                move = [clips[i["id"]] for i in items if i.get("bin") != target and i["id"] in clips]
                if move and not pool.MoveClips(move, folder):
                    errors.append(f"não moveu {len(move)} clipe(s) para {target}")

            keep = set()   # os bins de destino e os de cima deles
            for target in mapping:
                parts = target.split("/")
                keep.update("/".join(parts[:i]) for i in range(1, len(parts) + 1))

            def empties(folder, where):   # (ficou vazio?, bins para apagar)
                subs, out, all_empty = folder.GetSubFolderList() or [], [], True
                for sub in subs:
                    path = f"{where}/{sub.GetName()}" if where else sub.GetName()
                    empty, found = empties(sub, path)
                    if empty and path not in keep and before.get(path):
                        out.append(sub)
                    else:
                        out.extend(found)
                        all_empty = False   # esse bin fica: o de cima também
                return all_empty and not (folder.GetClipList() or []), out
            _, old = empties(root, "")
            if old and not pool.DeleteFolders(old):
                errors.append(f"não apagou {len(old)} bin(s) antigo(s) vazio(s)")
            return not errors, "; ".join(errors)
        except Exception as e:  # noqa: BLE001
            return False, str(e)

    def export_drp(self, path):
        """Salva o projeto aberto e exporta para path (.drp). (ok, erro)"""
        try:
            pm, project, err = self._bkp_project()
            if err:
                return False, err
            if not pm.SaveProject():
                return False, "o DaVinci não salvou o projeto"
            if not pm.ExportProject(project.GetName(), path) or not os.path.isfile(path):
                return False, f"o DaVinci não exportou {os.path.basename(path)}"
            return True, ""
        except Exception as e:  # noqa: BLE001
            return False, str(e)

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

    # LUT de 33 pontos por canal. As cores vão em blocos de 20 px (num quadro de 1080 de altura; proporcional nos
    # outros) só na área central do quadro (80%), divididas em várias imagens. Cada fatia de azul é um quadro de
    # 33x33 blocos, vermelho na horizontal e verde na vertical: cada cor fica ao lado de cores parecidas, como numa
    # imagem de verdade. Um qualificador (HSL, com Blur e Shrink, ex.: seleção da pele) então seleciona uma área inteira
    # em vez de blocos soltos, que o Shrink apagava. Lê-se a média do miolo de cada bloco.
    LUT_POINTS, LUT_BLOCK, LUT_AREA = 33, 20, 0.8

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
            still = os.path.join(folder, ".previa", stem + ".png")   # o quadro real do clipe (prévia e fidelidade)
            try:
                ok, how = self._render_lut(project, tl, item, fps, path, still), "render"
            except Exception:  # noqa: BLE001 - qualquer falha: o LUT do próprio DaVinci, menos fiel
                ok = False
            finally:
                project.SetCurrentTimeline(tl)
                tl.SetCurrentTimecode(tc0)
            # o LUT do próprio DaVinci também, como alternativa: com efeitos de imagem fortes na grade (halation,
            # desfoque do Film Look Creator…) o renderizado pode sair pior; quem escolhe é a aba Color, comparando
            # os dois com o quadro real do DaVinci
            alt = os.path.join(folder, ".previa", stem + " (DaVinci).cube")
            if self.resolve.GetCurrentPage() != "color":
                self.resolve.OpenPage("color")
            os.makedirs(os.path.dirname(alt), exist_ok=True)
            if os.path.exists(alt):
                os.remove(alt)
            exported = item.ExportLUT(self.resolve.EXPORT_LUT_33PTCUBE, alt) and os.path.exists(alt)
            if not ok and exported:
                how = "export"
                os.replace(alt, path)
                ok, exported = True, False
            if page and self.resolve.GetCurrentPage() != page:
                self.resolve.OpenPage(page)
            if not ok or not os.path.exists(path):
                return {"ok": False, "error": "O DaVinci não exportou o LUT desse clipe."}
            return {"ok": True, "path": path, "name": item.GetName(), "how": how,
                    "alt": alt if exported else "", "still": still if os.path.exists(still) else ""}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    def _grab_grade(self, project, tl, item, fps, work, still=""):
        """A grade do clipe como .drx (still da galeria, apagado em seguida) e, se pedido, o quadro real do clipe.
        Abre a página Color com o cursor no meio do clipe; devolve o caminho do .drx ou None."""
        import time
        self.resolve.OpenPage("color")
        tl.SetCurrentTimecode(self._tc(item.GetStart() + item.GetDuration() // 2, fps))
        # a página Color demora a trocar de clipe: espera ela estar no clipe certo antes de tirar quadro e grade
        for _ in range(40):
            cur = tl.GetCurrentVideoItem()
            if cur is not None and cur.GetUniqueId() == item.GetUniqueId():
                break
            time.sleep(0.15)
        else:
            return None
        time.sleep(1.0)   # e o visualizador termina de mostrar o quadro novo
        if still:
            os.makedirs(os.path.dirname(still), exist_ok=True)
            project.ExportCurrentFrameAsStill(still)
        grab = tl.GrabStill()
        if not grab:
            return None
        album = project.GetGallery().GetCurrentStillAlbum()
        album.ExportStills([grab], work, "grade", "drx")
        album.DeleteStills([grab])
        return next((os.path.join(work, f) for f in os.listdir(work) if f.lower().endswith(".drx")), None)

    def _render_lut(self, project, tl, item, fps, path, still=""):
        import math
        import tempfile
        import time
        import numpy as np
        from PIL import Image
        n = self.LUT_POINTS
        w = int(project.GetSetting("timelineResolutionWidth") or 1920)
        h = int(project.GetSetting("timelineResolutionHeight") or 1080)
        b = max(8, round(self.LUT_BLOCK * min(w, h) / 1080))   # o Blur/Shrink do qualificador segue a resolução
        layout = self._grid_layout(w, h, b, n)
        while layout is None and b > 8:   # quadro estreito demais para um quadro de 33 blocos: blocos menores
            b -= 1
            layout = self._grid_layout(w, h, b, n)
        if layout is None:
            return False
        cols, usable = layout["cols"], layout["usable"]
        per = len(usable)
        total = n ** 3
        chunks = math.ceil(total / per)
        if chunks > len(layout["slots"]):
            return False
        work = tempfile.mkdtemp(prefix="jrector_lut_")
        idx = np.arange(total)
        levels = np.round(np.stack([idx % n, (idx // n) % n, idx // (n * n)], axis=1) * 255.0 / (n - 1)).astype(np.uint8)
        images = []
        for k in range(chunks):
            part = levels[k * per:(k + 1) * per]
            ys, xs = np.divmod(usable[:len(part)], cols)
            blocks = np.full((layout["rows"], b, cols, b, 3), 128, np.uint8)   # cinza médio: neutro p/ halation e afins
            blocks[ys, :, xs, :] = part[:, None, None, :]
            for r0, c0 in layout["marks"]:   # registro: quadrado branco 2x2 blocos dentro de moldura preta 4x4
                blocks[r0:r0 + 4, :, c0:c0 + 4, :] = 0
                blocks[r0 + 1:r0 + 3, :, c0 + 1:c0 + 3, :] = 255
            for i, (r0, c0) in enumerate(layout["slots"][:chunks]):   # identificação: só o bloco desta imagem branco
                blocks[r0, :, c0, :] = 255 if i == k else 0
            img = np.full((h, w, 3), 128, np.uint8)
            x0, y0 = layout["x0"], layout["y0"]
            img[y0:y0 + layout["rows"] * b, x0:x0 + cols * b] = blocks.reshape(layout["rows"] * b, cols * b, 3)
            # letra, não número: arquivos numerados em sequência o DaVinci importa como uma sequência de imagens só
            images.append(os.path.join(work, f"jrector cores {chr(97 + k)}.png"))
            Image.fromarray(img).save(images[-1], compress_level=1)
        drx = self._grab_grade(project, tl, item, fps, work, still)
        if not drx:
            return False
        pool = project.GetMediaPool()
        current, folder, tmp = pool.GetCurrentFolder(), pool.AddSubFolder(pool.GetRootFolder(), "(Jrector temp)"), None
        frames = []
        try:
            pool.SetCurrentFolder(folder)
            got = pool.ImportMedia(images) or []
            by_name = {c.GetName(): c for c in got}
            clips = [by_name.get(os.path.basename(image)) for image in images]
            if None in clips:
                return False
            tmp = pool.CreateTimelineFromClips("(Jrector cores)", clips)
            project.SetCurrentTimeline(tmp)
            items = sorted(tmp.GetItemListInTrack("video", 1) or [], key=lambda i: i.GetStart())
            if len(items) != chunks:
                return False
            # a grade vai em todas antes de exportar a primeira: quando o cursor chega numa imagem, ela já tem a cor
            # numa e copiada para as outras de uma vez (bem mais rápido que aplicar o .drx em cada uma)
            if not items[0].GetNodeGraph().ApplyGradeFromDRX(drx, 0):
                return False
            if len(items) > 1 and not items[0].CopyGrades(items[1:]):
                if not all(target.GetNodeGraph().ApplyGradeFromDRX(drx, 0) for target in items[1:]):
                    return False
            found = self._grab_all(project, tmp, work, layout, b, chunks)
            for k, target in enumerate(items):
                if k in found:
                    continue
                # o que o still da galeria não trouxe: cursor na imagem (o DaVinci leva ~0,5 s para movê-lo) e quadro
                frame = os.path.join(work, f"cores_gradeadas_{k + 1}.png")
                tmp.SetCurrentTimecode(self._tc(target.GetStart() + target.GetDuration() // 2, fps))
                for wait in (0.0, 0.2, 0.4, 0.8):   # o visualizador pode ainda estar na imagem anterior: o nº da
                    time.sleep(wait)                 # imagem no quadro confere, e só aí espera e tenta de novo
                    if project.ExportCurrentFrameAsStill(frame) and os.path.exists(frame):
                        g = self._load_frame(frame)
                        affine = self._register(g, layout, b, chunks)
                        if affine is not None and affine[1] == k:
                            break
                else:
                    return False
                found[k] = (g, affine[0])
            frames = [found[k] for k in range(chunks)]
        finally:
            project.SetCurrentTimeline(tl)
            if tmp:
                pool.DeleteTimelines([tmp])
            pool.DeleteFolders([folder])
            pool.SetCurrentFolder(current)
        out = []
        for k, (g, m) in enumerate(frames):
            count = min(per, total - k * per)
            ys, xs = np.divmod(usable[:count], cols)
            px = layout["x0"] + xs * b + b / 2.0   # centro de cada bloco na imagem de cores
            py = layout["y0"] + ys * b + b / 2.0
            out.append(self._sample(g, m, px, py, max(3, b // 4)) / 255.0)   # média do miolo onde o bloco foi parar
        rgb = np.concatenate(out)
        with open(path, "w", encoding="ascii") as fh:
            fh.write(f'TITLE "Jrector - {os.path.splitext(item.GetName())[0]}"\nLUT_3D_SIZE {n}\n')
            fh.writelines(f"{v[0]:.6f} {v[1]:.6f} {v[2]:.6f}\n" for v in rgb)
        return True

    def _grab_all(self, project, tmp, work, layout, b, chunks):
        """Os quadros gradeados de todas as imagens de uma vez: um still de cada clipe na galeria (sem mover o
        cursor, que custa ~0,5 s por imagem), exportados juntos e apagados em seguida. O nº de cada imagem vem do
        próprio quadro. Devolve {nº da imagem: (quadro, afim)}; o que faltar o chamador busca pelo cursor."""
        found = {}
        try:
            album = project.GetGallery().GetCurrentStillAlbum()
            stills = tmp.GrabAllStills(2) or []   # 2: quadro do meio de cada clipe
        except Exception:  # noqa: BLE001
            return found
        if not stills:
            return found
        out = os.path.join(work, "stills")
        os.makedirs(out, exist_ok=True)
        try:
            album.ExportStills(stills, out, "cores", "png")
        finally:
            album.DeleteStills(stills)
        for name in sorted(os.listdir(out)):
            if not name.lower().endswith(".png"):
                continue
            g = self._load_frame(os.path.join(out, name))
            affine = self._register(g, layout, b, chunks)
            if affine is not None and affine[1] not in found:
                found[affine[1]] = (g, affine[0])
        return found

    @staticmethod
    def _grid_layout(w, h, b, n):
        """onde ficam as 4 marcas de registro (4x4 blocos, perto dos cantos da grade), os blocos de identificação das
        imagens (2ª e 4ª linhas) e os quadros de nxn blocos de cor, em blocos; tudo dentro da área central, que o zoom
        não tira da tela. usable: as casas dos blocos de cor na ordem dos pontos do LUT (vermelho, verde, azul), quadro
        a quadro. None se não cabe nenhum quadro."""
        import numpy as np
        cols, rows = int(w * 0.8) // b, int(h * 0.8) // b
        across, down = (cols + 1) // (n + 1), (rows - 10) // n   # 5 linhas em cima e embaixo para marcas e números
        if cols < 42 or across < 1 or down < 1:
            return None
        marks = [(1, 1), (1, cols - 5), (rows - 5, 1), (rows - 5, cols - 5)]
        slots = [(r, cols // 2 - 16 + 2 * i) for r in (1, 3) for i in range(16)]
        c_start = (cols - (across * (n + 1) - 1)) // 2
        r_start = 5 + (rows - 10 - down * n) // 2
        gi, ri = np.divmod(np.arange(n * n), n)
        usable = np.concatenate([(r_start + ty * n + gi) * cols + c_start + tx * (n + 1) + ri
                                 for ty in range(down) for tx in range(across)])
        return {"cols": cols, "rows": rows, "x0": (w - cols * b) // 2, "y0": (h - rows * b) // 2, "marks": marks,
                "slots": slots, "usable": usable}

    @staticmethod
    def _sample(g, m, px, py, r):
        """média de (2r)x(2r) px em volta dos pontos (px, py) da imagem de cores, levados ao quadro pela afim m"""
        import numpy as np
        qx = m[0, 0] * px + m[0, 1] * py + m[0, 2]
        qy = m[1, 0] * px + m[1, 1] * py + m[1, 2]
        hh, ww = g.shape[:2]
        acc = np.zeros((len(px), 3))
        for dy in range(-r, r):
            for dx in range(-r, r):
                yy = np.clip(np.round(qy + dy + 0.5).astype(int), 0, hh - 1)
                xx = np.clip(np.round(qx + dx + 0.5).astype(int), 0, ww - 1)
                acc += g[yy, xx]
        return acc / (4 * r * r)

    @staticmethod
    def _load_frame(path):
        import numpy as np
        from PIL import Image
        return np.asarray(Image.open(path).convert("RGB"), np.float64)

    @classmethod
    def _register(cls, g, layout, b, chunks):
        """Acha as 4 marcas de registro no quadro exportado e devolve (afim imagem->quadro, nº da imagem lida), ou
        None. A grade pode mover a imagem (estabilização, sizing, zoom): a afim leva cada bloco ao lugar onde foi
        parar. O nº da imagem confere que o quadro exportado é o certo, e não outro que ainda estava na tela."""
        import numpy as np
        lum = g @ np.array([0.2126, 0.7152, 0.0722])
        hh, ww = lum.shape
        ii = np.zeros((hh + 1, ww + 1))
        ii[1:, 1:] = lum.cumsum(0).cumsum(1)

        def box(cx, cy, half):   # soma de cada janela (2*half)² centrada nos pontos (vetorizado)
            y1, y2 = np.clip(cy - half, 0, hh), np.clip(cy + half, 0, hh)
            x1, x2 = np.clip(cx - half, 0, ww), np.clip(cx + half, 0, ww)
            return ii[y2, x2] - ii[y1, x2] - ii[y2, x1] + ii[y1, x1]
        src, dst = [], []
        reach = int(max(4 * b, 0.12 * ww))   # quanto a marca pode ter andado
        for r0, c0 in layout["marks"]:
            ex = layout["x0"] + (c0 + 2) * b
            ey = layout["y0"] + (r0 + 2) * b
            ys, xs = np.mgrid[max(2 * b, ey - reach):min(hh - 2 * b, ey + reach):2,
                              max(2 * b, ex - reach):min(ww - 2 * b, ex + reach):2]
            if ys.size == 0:
                return None
            inner = box(xs, ys, b) / (4 * b * b)
            ring = (box(xs, ys, 2 * b) - box(xs, ys, b)) / (12 * b * b)
            score = inner - ring
            best = np.unravel_index(score.argmax(), score.shape)
            if score[best] < 20:   # sem contraste: a marca não está lá
                return None
            src.append((ex, ey))
            dst.append((xs[best], ys[best]))
        src, dst = np.array(src, float), np.array(dst, float)
        a = np.hstack([src, np.ones((4, 1))])
        sol, *_ = np.linalg.lstsq(a, dst, rcond=None)
        m = sol.T   # 2x3
        if np.abs(a @ sol - dst).max() > b:   # as 4 marcas não batem com uma afim: não confia
            return None
        px = np.array([layout["x0"] + c0 * b + b / 2.0 for r0, c0 in layout["slots"][:chunks]])
        py = np.array([layout["y0"] + r0 * b + b / 2.0 for r0, c0 in layout["slots"][:chunks]])
        ids = cls._sample(g, m, px, py, 2) @ np.array([0.2126, 0.7152, 0.0722])
        k = int(ids.argmax())
        if len(ids) > 1 and ids[k] - np.delete(ids, k).max() < 8:
            return None
        return m, k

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


_files_seen = {}          # caminho -> (é arquivo?, quando foi conferido)
_files_todo = []          # caminhos a conferir em segundo plano
_files_cv = threading.Condition()
_files_worker = None
FILES_TTL = 15.0


def _check_files():
    while True:
        with _files_cv:
            while not _files_todo:
                _files_cv.wait()
            path = _files_todo[0]
        ok = os.path.isfile(path)
        with _files_cv:
            _files_seen[path] = (ok, time.monotonic())
            _files_todo.remove(path)


def is_file(path):
    """os.path.isfile sem travar quem chama: em pasta de rede/Google Drive cada consulta pode levar segundos, e a
    timeline é lida a cada 1,5 s pela thread da janela. Responde do cache (caminho novo conta como arquivo) e
    confere de novo em segundo plano a cada FILES_TTL."""
    global _files_worker
    with _files_cv:
        if _files_worker is None:
            _files_worker = threading.Thread(target=_check_files, daemon=True)
            _files_worker.start()
        ok, at = _files_seen.get(path, (True, None))
        if (at is None or time.monotonic() - at > FILES_TTL) and path not in _files_todo:
            _files_todo.append(path)
            _files_cv.notify()
        return ok


def timeline_files(state):
    """Arquivos na ordem da timeline, com o trecho usado de cada clipe.

    Usa a primeira trilha de vídeo; sem vídeo, a primeira de áudio.
    """
    clips = state.get("clips") or []
    main = [c for c in clips if c["kind"] == "video" and c["track"] == 0] or \
           [c for c in clips if c["kind"] == "audio" and c["track"] == 0]
    main.sort(key=lambda c: c["start"])
    return [c for c in main if c.get("path") and is_file(c["path"])]
