"""Pasta de dados do Jrector: configurações das abas, modelos do Whisper e cache de prévias da Galeria.

O padrão é %APPDATA%\\Jrector. O usuário pode escolher outra no instalador ou pelo menu do ícone; a escolha fica no
registro (HKCU\\Software\\Jrector, valor DataDir) e vale a partir da próxima vez que o Jrector abre.
"""
import os
import shutil
import winreg

DEFAULT_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "Jrector")
KEY = r"Software\Jrector"
VALUE = "DataDir"
SUBFOLDER = "Jrector Dados"
STAY = set()   # nada fica para trás ao trocar a pasta de dados


def chosen():
    """A pasta escolhida pelo usuário ("" se ele nunca escolheu)."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as key:
            value = winreg.QueryValueEx(key, VALUE)[0]
    except OSError:
        return ""
    return value if isinstance(value, str) else ""


def data_dir():
    value = chosen()
    # HD externo desligado, pasta apagada…: volta para a padrão em vez de falhar ao salvar
    if value and os.path.isabs(value) and os.path.isdir(value):
        return os.path.normpath(value)
    return DEFAULT_DIR


DATA_DIR = data_dir()


def same(a, b):
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def _inside(child, parent):
    child, parent = os.path.normcase(os.path.normpath(child)), os.path.normcase(os.path.normpath(parent))
    try:
        return os.path.commonpath([child, parent]) == parent
    except ValueError:   # discos diferentes
        return False


def suggest(folder):
    """Pasta escolhida no "Procurar…": os dados ganham uma subpasta própria (não espalham arquivos pela pasta)."""
    folder = os.path.normpath(folder)
    if os.path.basename(folder).lower() in (SUBFOLDER.lower(), "autocut") or same(folder, DEFAULT_DIR):
        return folder
    return os.path.join(folder, SUBFOLDER)


def problem(new, current, program_dir=""):
    """Motivo para não usar a pasta nova ("" se ela serve)."""
    if not new or not os.path.isabs(new):
        return "Escolha uma pasta com o caminho completo."
    if same(new, current):
        return ""
    if _inside(new, current) or _inside(current, new):
        return "A pasta nova não pode ficar dentro da atual (nem a atual dentro dela)."
    if program_dir and _inside(new, program_dir):
        return "A pasta de dados não pode ficar dentro da pasta do programa: ela é apagada ao desinstalar."
    try:
        os.makedirs(new, exist_ok=True)
        probe = os.path.join(new, ".jrector_teste")
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("ok")
        os.remove(probe)
    except OSError as e:
        return f"Não dá para gravar nessa pasta ({e.strerror or e})."
    return ""


def _entries(folder):
    try:
        return [n for n in os.listdir(folder) if n.lower() not in STAY]
    except OSError:
        return []


def copy_data(old, new, progress=None):
    """Copia os dados de old para new (por cima do que já existir lá). Não apaga nada."""
    os.makedirs(new, exist_ok=True)
    names = _entries(old)
    files = []
    for name in names:
        src = os.path.join(old, name)
        if os.path.isdir(src):
            files += [os.path.join(d, f) for d, _, fs in os.walk(src) for f in fs]
        else:
            files.append(src)
    total = sum(os.path.getsize(f) for f in files) or 1
    done = 0

    def copy(src, dst):
        nonlocal done
        shutil.copy2(src, dst)
        done += os.path.getsize(src)
        if progress:
            progress(min(1.0, done / total))

    for name in names:
        src, dst = os.path.join(old, name), os.path.join(new, name)
        if os.path.isdir(src):
            shutil.copytree(src, dst, copy_function=copy, dirs_exist_ok=True)
        else:
            copy(src, dst)
    if progress:
        progress(1.0)


def remove_data(old):
    """Apaga o que foi copiado da pasta antiga (o que fica de fora, como o token do build, continua lá)."""
    for name in _entries(old):
        path = os.path.join(old, name)
        try:
            if os.path.isdir(path):
                shutil.rmtree(path)
            else:
                os.remove(path)
        except OSError:
            pass
    try:
        os.rmdir(old)   # só sai se ficou vazia
    except OSError:
        pass


def set_data_dir(path):
    """Grava a escolha no registro (a pasta padrão apaga a escolha)."""
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, KEY) as key:
        if same(path, DEFAULT_DIR):
            try:
                winreg.DeleteValue(key, VALUE)
            except OSError:
                pass
        else:
            winreg.SetValueEx(key, VALUE, 0, winreg.REG_SZ, os.path.normpath(path))


def move(old, new, progress=None):
    """Troca a pasta de dados: copia tudo, grava a escolha e só então apaga a antiga.

    Se a cópia falhar no meio, a escolha não muda e a pasta antiga continua inteira.
    """
    if same(old, new):
        return
    if os.path.isdir(old):
        copy_data(old, new, progress)
    else:
        os.makedirs(new, exist_ok=True)
    set_data_dir(new)
    if os.path.isdir(old):
        remove_data(old)
