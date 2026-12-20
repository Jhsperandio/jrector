"""Monta o payload.zip do instalador (Jrector + ffmpeg + node) e a imagem de abertura (splash).

uso: python make_payload.py <pasta do Jrector gerado> <pasta do ffmpeg> <pasta de saída> <assets>
"""
import os
import shutil
import sys
import zipfile

from PIL import Image, ImageDraw, ImageFont

jrector_dir, ffmpeg_dir, out_dir, assets = sys.argv[1:5]
node = shutil.which("node")
if not node:
    sys.exit("node.exe não encontrado no PATH (o Downloader usa para ler o YouTube).")
for need in ("ffmpeg.exe", "ffprobe.exe"):
    if not os.path.isfile(os.path.join(ffmpeg_dir, need)):
        sys.exit(f"{need} não encontrado em {ffmpeg_dir}.")
os.makedirs(out_dir, exist_ok=True)
zpath = os.path.join(out_dir, "payload.zip")
total = 0
# do ffmpeg só vão o ffmpeg.exe e o ffprobe.exe: o ffplay.exe (player) tem ~230 MB e o Jrector nunca o chama
FFMPEG_KEEP = {"ffmpeg.exe", "ffprobe.exe"}
with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for prefix, folder in (("jrector/", jrector_dir), ("ffmpeg/", ffmpeg_dir)):
        for d, _, files in os.walk(folder):
            for f in files:
                if prefix == "ffmpeg/" and f.lower() not in FFMPEG_KEEP:
                    continue
                full = os.path.join(d, f)
                z.write(full, prefix + os.path.relpath(full, folder).replace("\\", "/"))
                total += os.path.getsize(full)
    z.write(node, "node/node.exe")
    total += os.path.getsize(node)
print("pacote: %.0f MB instalados -> %.0f MB compactado" % (total / 1e6, os.path.getsize(zpath) / 1e6))

# tela de abertura enquanto o Setup.exe se prepara
img = Image.new("RGB", (460, 220), (18, 20, 25))
d = ImageDraw.Draw(img)
d.rounded_rectangle((0, 0, 459, 219), radius=18, outline=(47, 53, 66), width=2)
logo = Image.open(os.path.join(assets, "icon_256.png")).convert("RGBA").resize((96, 96), Image.LANCZOS)
img.paste(logo, (34, 62), logo)
try:
    big = ImageFont.truetype("segoeuib.ttf", 30)
    small = ImageFont.truetype("segoeui.ttf", 15)
except OSError:
    big = small = ImageFont.load_default()
d.text((150, 78), "Jrector", font=big, fill=(236, 237, 240))
d.text((150, 120), "Preparando o instalador…", font=small, fill=(142, 149, 163))
d.text((150, 170), "criado por Jhsperandio", font=small, fill=(110, 116, 128))
d.rounded_rectangle((150, 150, 420, 156), radius=3, fill=(238, 90, 36))
img.save(os.path.join(out_dir, "splash.png"))
print("splash ok")
