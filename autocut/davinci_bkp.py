"""Davinci BKP: deixa um vídeo do DaVinci organizado como um projeto do Premiere.

Lógica pura (sem Tk): a estrutura padrão da pasta do vídeo, a categoria de cada mídia do projeto, o plano de cópia
(para onde vai cada arquivo, o que é reaproveitado) e a execução dele (copiar, reapontar no DaVinci, organizar os bins
e exportar o .drp). Quem fala com o DaVinci é um objeto com a interface do link.ResolveLink (media_items, relink,
organize_bins e export_drp, cada um devolvendo (resultado, erro)); nos testes entra um falso em memória.

Os originais nunca são movidos nem apagados (o cartão da câmera pode ser a única cópia) e nada no destino é
sobrescrito: um arquivo com o mesmo nome e o mesmo tamanho é reaproveitado; com tamanho diferente, a cópia ganha
" (2)" no nome.
"""
import os
import re
import shutil
import time

# pastas da estrutura padrão (nomes exatos)
PROJECT, RAW, ASSETS, PREVIEW, FINAL, THUMB = ("1. Projeto", "2. Brutas", "3. Assets", "4. Preview",
                                               "5. Finalizados", "6. Thumb")
FOLDERS = (PROJECT, RAW, os.path.join(ASSETS, "SFX"), os.path.join(ASSETS, "Trilha"),
           os.path.join(ASSETS, "Prints"), os.path.join(ASSETS, "Capturas de tela"), PREVIEW, FINAL, THUMB)

# categorias (chave interna -> nome na tela)
VOICE, CAMERA, MUSIC, SFX, PRINT, SCREEN, UNSORTED = "voice", "camera", "music", "sfx", "print", "screen", "unsorted"
CATEGORIES = (VOICE, CAMERA, MUSIC, SFX, PRINT, SCREEN, UNSORTED)
LABELS = {VOICE: "Locução", CAMERA: "Câmera", MUSIC: "Trilha", SFX: "SFX", PRINT: "Print",
          SCREEN: "Captura de tela", UNSORTED: "Não classificado"}
# pasta de destino (relativa à pasta do vídeo) e bin do Media Pool de cada categoria
DEST = {VOICE: PROJECT, CAMERA: RAW, MUSIC: os.path.join(ASSETS, "Trilha"), SFX: os.path.join(ASSETS, "SFX"),
        PRINT: os.path.join(ASSETS, "Prints"), SCREEN: os.path.join(ASSETS, "Capturas de tela")}
BINS = {VOICE: "Projeto/Locução", CAMERA: "Brutas", MUSIC: "Assets/Trilha", SFX: "Assets/SFX",
        PRINT: "Assets/Prints", SCREEN: "Assets/Capturas de tela"}
TIMELINE_BIN = "Timelines"
BEFORE_DRP = "_antes_do_bkp"   # 1. Projeto\Backup\_antes_do_bkp <data>.drp
BACKUP = "Backup"              # dentro de 1. Projeto: o backup de antes do BKP e os .drp substituídos
CAPTURE = "Capture"            # a locução vai para 1. Projeto\<projeto>\Capture\<timeline>, como o DaVinci grava

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}
CAMERA_EXT = {".mp4", ".mov", ".mxf"}
VIDEO_EXT = CAMERA_EXT | {".mkv", ".avi", ".m4v", ".webm", ".mts", ".m2ts"}
AUDIO_EXT = {".wav", ".mp3", ".aac", ".m4a", ".flac", ".aif", ".aiff", ".ogg", ".opus"}
SCREEN_MAX_SIDE = 1280    # vídeo com o maior lado abaixo disso é captura de tela
SFX_MAX_SECONDS = 10.0    # áudio mais curto que isso é SFX; mais longo, trilha

# ações do plano
COPY, REUSE, IN_PLACE, OFFLINE, SKIP = "copy", "reuse", "in_place", "offline", "skip"


# ---------- estrutura ----------
def create_structure(base, name):
    """Cria <base>\\<name> com as pastas padrão. Nada que já existe é apagado ou sobrescrito.
    Devolve (pasta do vídeo, [pastas criadas agora])."""
    name = (name or "").strip()
    if not name:
        raise ValueError("Digite o nome do vídeo.")
    if re.search(r'[<>:"/\\|?*]', name) or name in (".", ".."):
        raise ValueError('O nome do vídeo não pode ter < > : " / \\ | ? *')
    root = os.path.join(base, name)
    created = []
    for rel in ("",) + FOLDERS:
        path = os.path.join(root, rel) if rel else root
        if not os.path.isdir(path):
            os.makedirs(path)   # sem exist_ok: se um arquivo ocupa o nome, o erro sobe (nada é trocado)
            created.append(path)
    return root, created


def is_structure(folder):
    """a pasta já tem a estrutura padrão (pelo menos 1. Projeto e 2. Brutas)"""
    return bool(folder) and all(os.path.isdir(os.path.join(folder, d)) for d in (PROJECT, RAW))


def video_dir(base, name):
    """Pasta do vídeo: <base>\\<name>, onde o BKP cria a estrutura. Se <base> já é a pasta de um vídeo (tem a
    estrutura), é ela mesma."""
    return base if is_structure(base) else os.path.join(base, (name or "").strip())


# ---------- categoria ----------
def _seconds(duration):
    """"00:00:05:12" (HH:MM:SS:FF, ou ;FF no drop-frame) -> segundos inteiros; None se não der para ler"""
    text = str(duration or "").strip()
    parts = re.split(r"[:;]", text)
    try:
        if len(parts) == 4:
            h, m, s = (int(p) for p in parts[:3])
            return h * 3600 + m * 60 + s
        if len(parts) == 1 and text:
            return float(text)
    except ValueError:
        return None
    return None


def _longest_side(resolution):
    """"1920x1080" -> 1920; None se não der para ler"""
    nums = [int(n) for n in re.findall(r"\d+", str(resolution or ""))]
    return max(nums[:2]) if len(nums) >= 2 else None


def classify(clip_props):
    """Categoria sugerida de uma mídia a partir das propriedades do clipe do DaVinci ("File Path", "Type",
    "Resolution", "Duration"). As regras valem nesta ordem."""
    path = clip_props.get("File Path") or ""
    low = path.lower().replace("/", "\\")
    ext = os.path.splitext(low)[1]
    kind = (clip_props.get("Type") or "").lower()
    name = os.path.basename(low)
    if "\\capture\\" in low and ext == ".wav":
        return VOICE
    if ext in IMAGE_EXT:
        return PRINT
    is_video = ext in VIDEO_EXT or ("video" in kind and ext not in AUDIO_EXT)
    if is_video:
        side = _longest_side(clip_props.get("Resolution"))
        if name.startswith("screen recording") or (side is not None and side < SCREEN_MAX_SIDE):
            return SCREEN
    if "\\epidemic sound\\" in low:
        if "\\sfx\\" in low:
            return SFX
        if "\\music\\" in low:
            return MUSIC
    if ext in AUDIO_EXT or kind == "audio":
        secs = _seconds(clip_props.get("Duration"))
        if secs is None:
            return UNSORTED
        return SFX if secs < SFX_MAX_SECONDS else MUSIC
    if ext in CAMERA_EXT:
        return CAMERA
    return UNSORTED


def suggest(clip, video_dir=""):
    """Categoria sugerida de um clipe de media_items. Um arquivo que já está numa pasta da estrutura do vídeo fica com
    a categoria dela (a locução copiada para 1. Projeto não tem mais "\\Capture\\" no caminho e cairia na regra da
    duração); os outros vão por classify."""
    path = clip.get("path") or ""
    if video_dir and path:
        best = None
        for cat, rel in DEST.items():
            if _inside(path, os.path.join(video_dir, rel)) and (best is None or len(rel) > len(DEST[best])):
                best = cat
        if best:
            return best
    return classify({"File Path": path, "Type": clip.get("type"), "Resolution": clip.get("resolution"),
                     "Duration": clip.get("duration")})


# ---------- plano ----------
def _norm(path):
    return os.path.normcase(os.path.abspath(path))


def _size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def _inside(path, folder):
    try:
        return os.path.commonpath([_norm(path), _norm(folder)]) == _norm(folder)
    except ValueError:   # discos diferentes
        return False


def _target(src, folder, size, claimed):
    """Onde a cópia de src entra em folder: (caminho, reaproveita?). Mesmo nome e mesmo tamanho: reaproveita; nome
    ocupado com outro tamanho (no disco ou já prometido a outro arquivo deste plano): "nome (2).ext", "nome (3)"…"""
    stem, ext = os.path.splitext(os.path.basename(src))
    n = 1
    while True:
        cand = os.path.join(folder, f"{stem}{ext}" if n == 1 else f"{stem} ({n}){ext}")
        key = _norm(cand)
        if key in claimed:
            if claimed[key] == size:
                return cand, True
        else:
            have = _size(cand)
            if have is None and not os.path.exists(cand):
                return cand, False
            if have == size:
                return cand, True
        n += 1


def plan(clips, video_dir, overrides=None, project=""):
    """Plano do BKP. clips: [{"id", "name", "path", "type", "bin", ...}] (de ResolveLink.media_items); overrides:
    {id do clipe: categoria} escolhidas na tela; project: nome do projeto (dá nome ao .drp). Devolve
    {"video_dir", "project", "entries", "timelines"}; cada entrada:
    {"clip", "category", "action", "src", "dest", "size"}.

    action: copy (copiar para dest), reuse (dest já tem o mesmo arquivo), in_place (o clipe já aponta para a pasta
    do vídeo), offline (o arquivo original não existe), skip (não classificado: fica onde está)."""
    overrides = overrides or {}
    entries, timelines = [], []
    claimed = {}   # destino prometido neste plano -> tamanho
    by_src = {}    # o mesmo arquivo em dois clipes vai para o mesmo lugar
    for clip in clips:
        path = clip.get("path") or ""
        if not path:
            if (clip.get("type") or "").lower() == "timeline":
                timelines.append(clip)
            continue   # títulos, geradores, compostos: ficam onde estão
        cat = overrides.get(clip["id"]) or clip.get("category") or suggest(clip, video_dir)
        entry = {"clip": clip, "category": cat, "src": path, "dest": "", "size": None}
        entries.append(entry)
        if cat not in DEST:
            entry["action"] = SKIP
            continue
        folder = voice_folder(path, video_dir, project) if cat == VOICE else os.path.join(video_dir, DEST[cat])
        size = _size(path)
        if size is None and not os.path.isfile(path):
            entry["action"] = OFFLINE
            continue
        entry["size"] = size
        if _inside(path, video_dir):
            entry.update(action=IN_PLACE, dest=path)
            continue
        key = (_norm(path), cat)
        if key in by_src:
            entry.update(action=by_src[key]["action"], dest=by_src[key]["dest"], twin=True)
            continue
        dest, reuse = _target(path, folder, size, claimed)
        claimed[_norm(dest)] = size
        entry.update(action=REUSE if reuse else COPY, dest=dest)
        by_src[key] = entry
    return {"video_dir": video_dir, "project": project, "entries": entries, "timelines": timelines}


def _safe(name):
    """nome de projeto que serve de nome de arquivo/pasta"""
    return re.sub(r'[<>:"/\\|?*]', "_", (name or "").strip()).rstrip(". ") or "Projeto"


folder_name = _safe   # nome sugerido para a pasta do vídeo: o do projeto, sem os caracteres proibidos


def _stamp(t=None):
    return time.strftime("%Y-%m-%d %H-%M-%S", time.localtime(t))


def voice_folder(path, video_dir, project):
    """Pasta da locução, igual à que o DaVinci cria ao gravar com "Save clips to" apontando para 1. Projeto:
    1. Projeto\\<projeto>\\Capture\\<timeline>. A parte do Capture em diante vem do caminho original
    (...\\<projeto>\\Capture\\Timeline 1\\Audio 1.wav); sem Capture no caminho, fica em <projeto>\\Capture."""
    parts = os.path.normpath(path).split(os.sep)[:-1]
    idx = max((i for i, p in enumerate(parts) if p.lower() == CAPTURE.lower()), default=None)
    tail = parts[idx + 1:] if idx is not None else []
    return os.path.join(video_dir, PROJECT, _safe(project), CAPTURE, *tail)


def counts(entries):
    """{categoria: quantos}, para a lista da tela"""
    out = {c: 0 for c in CATEGORIES}
    for e in entries:
        out[e["category"]] = out.get(e["category"], 0) + 1
    return out


def _free_name(path):
    """path, ou "nome (2).ext"… se já existe (o .drp nunca sobrescreve outro)"""
    stem, ext = os.path.splitext(path)
    n = 1
    while os.path.exists(path if n == 1 else f"{stem} ({n}){ext}"):
        n += 1
    return path if n == 1 else f"{stem} ({n}){ext}"


def _copy(src, dest, size):
    """copia src para dest sem sobrescrever nada e confere o tamanho; devolve o erro ("" se deu certo)"""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    part = dest + ".jrbkp"
    if os.path.exists(dest) or os.path.exists(part):
        return f"{os.path.basename(dest)} apareceu no destino durante o BKP"
    try:
        shutil.copy2(src, part)
        got = os.path.getsize(part)
        if got != size:
            os.remove(part)   # a cópia incompleta é nossa; o original não é tocado
            return f"{os.path.basename(src)}: a cópia ficou com {got} bytes, o original tem {size}"
        os.rename(part, dest)   # rename não sobrescreve no Windows
    except OSError as e:
        if os.path.exists(part):
            try:
                os.remove(part)
            except OSError as e2:
                return f"{os.path.basename(src)}: {e} (e a cópia parcial {part} ficou: {e2})"
        return f"{os.path.basename(src)}: {e}"
    return ""


def apply(plan_, link, progress=None):
    """Executa o plano (numa thread fora da interface). progress(fração 0-1, texto) é chamado a cada passo.

    1. exporta 1. Projeto\\Backup\\_antes_do_bkp <data>.drp (se falhar, para aqui: nada é copiado);
    2. copia cada arquivo (nunca move) e confere o tamanho; reaproveita o que já está lá;
    3. reaponta o clipe (ReplaceClip) e confere que o caminho mudou;
    4. organiza os bins e apaga os antigos que ficaram vazios;
    5. salva e exporta 1. Projeto\\<projeto>.drp; o de antes vai para 1. Projeto\\Backup\\<projeto> <data>.drp.
    Devolve o resumo: {copied, reused, relinked, in_place, offline, skipped, errors: [texto], drp, before_drp}."""
    def say(frac, text):
        if progress:
            progress(frac, text)

    video_dir = plan_["video_dir"]
    entries = plan_["entries"]
    summary = {"copied": 0, "reused": 0, "relinked": 0, "in_place": 0, "offline": 0, "skipped": 0, "errors": [],
               "drp": "", "before_drp": "", "project": plan_.get("project", "")}
    project_dir = os.path.join(video_dir, PROJECT)
    try:
        os.makedirs(project_dir, exist_ok=True)
    except OSError as e:
        summary["errors"].append(f"Não deu para criar {project_dir}: {e}")
        return summary

    say(0.0, "Exportando o backup do projeto…")
    before = _free_name(os.path.join(project_dir, BACKUP, f"{BEFORE_DRP} {_stamp()}.drp"))
    try:
        os.makedirs(os.path.dirname(before), exist_ok=True)
    except OSError as e:
        summary["errors"].append(f"Não deu para criar {os.path.dirname(before)}: {e}")
        return summary
    ok, err = link.export_drp(before)
    if not ok:
        summary["errors"].append("O backup do projeto (.drp) falhou, nada foi copiado: " + (err or "sem motivo"))
        return summary
    summary["before_drp"] = before

    total = sum(e["size"] or 0 for e in entries if e["action"] == COPY and not e.get("twin")) or 1
    done_bytes = 0
    failed_src = {}   # cópia que falhou: o gêmeo (mesmo arquivo em outro clipe) também não reaponta
    moved = {}        # bin -> [clipes]
    for i, e in enumerate(entries):
        clip, action = e["clip"], e["action"]
        name = os.path.basename(e["src"])
        if action == OFFLINE:
            summary["offline"] += 1
            continue
        if action == SKIP:
            summary["skipped"] += 1
            continue
        if action == IN_PLACE:
            summary["in_place"] += 1
            moved.setdefault(BINS[e["category"]], []).append(clip)
            continue
        if action == COPY and not e.get("twin"):
            say(0.05 + 0.8 * done_bytes / total, f"Copiando {name}…")
            why = _copy(e["src"], e["dest"], e["size"])
            done_bytes += e["size"] or 0
            if why:
                summary["errors"].append(why)
                failed_src[_norm(e["dest"])] = True
                continue
            summary["copied"] += 1
        elif _norm(e["dest"]) in failed_src:
            continue
        elif action == REUSE and not e.get("twin"):
            summary["reused"] += 1
        say(0.05 + 0.8 * done_bytes / total, f"Reapontando {name}…")
        ok, err = link.relink(clip, e["dest"])
        if not ok:
            summary["errors"].append(f"{clip.get('name') or name}: não reapontou ({err or 'sem motivo'})")
            continue
        summary["relinked"] += 1
        moved.setdefault(BINS[e["category"]], []).append(clip)

    if plan_.get("timelines"):
        moved.setdefault(TIMELINE_BIN, []).extend(plan_["timelines"])
    say(0.88, "Organizando os bins…")
    ok, err = link.organize_bins(moved)
    if not ok:
        summary["errors"].append("Bins: " + (err or "não organizou"))

    say(0.94, "Salvando e exportando o projeto…")
    _publish(link, project_dir, _safe(plan_.get("project")), summary)
    say(1.0, "Pronto.")
    return summary


def _publish(link, project_dir, name, summary):
    """Exporta 1. Projeto\\<projeto>.drp no lugar do de antes, que vai para 1. Projeto\\Backup com a data dele.
    O novo é exportado primeiro com outro nome: se a exportação falhar, o .drp de antes fica onde estava."""
    final = os.path.join(project_dir, name + ".drp")
    fresh = _free_name(os.path.join(project_dir, name + " (novo).drp"))
    ok, err = link.export_drp(fresh)
    if not ok:
        summary["errors"].append("O .drp final não foi exportado: " + (err or "sem motivo"))
        return
    if os.path.exists(final):
        try:
            old = _free_name(os.path.join(project_dir, BACKUP, f"{name} {_stamp(os.path.getmtime(final))}.drp"))
            os.makedirs(os.path.dirname(old), exist_ok=True)
            os.rename(final, old)   # rename não sobrescreve no Windows
        except OSError as e:
            summary["drp"] = fresh
            summary["errors"].append(f"O .drp de antes não foi para {BACKUP} ({e}); o novo ficou como "
                                     f"{os.path.basename(fresh)}")
            return
    try:
        os.rename(fresh, final)
    except OSError as e:
        summary["drp"] = fresh
        summary["errors"].append(f"O .drp novo ficou como {os.path.basename(fresh)}: {e}")
        return
    summary["drp"] = final
