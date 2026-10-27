import os

if os.environ.get("JRECTOR_RESOLVE_PROBE"):
    # Teste da API do DaVinci num processo à parte (link.resolve_blocked): se a fusionscript.dll derrubar o Python,
    # cai só este processo.
    from autocut import link

    link.resolve_probe_main()
elif os.environ.get("AUTOCUT_SELFTEST"):
    # Diagnóstico do .exe: transcreve o arquivo indicado e grava o resultado, sem abrir a janela.
    import json
    from autocut import engine, repeats

    media, out = os.environ["AUTOCUT_SELFTEST"].split("|")
    try:
        ffmpeg, ffprobe = engine.find_tool("ffmpeg"), engine.find_tool("ffprobe")
        info = engine.probe(media, ffprobe)
        words = repeats.transcribe(info, ffmpeg, "accurate")
        found = repeats.detect(words)
        result = {"ok": True, "words": len(words), "repeats": [r.text for r in found]}
    except Exception as e:  # noqa: BLE001
        result = {"ok": False, "error": repr(e)}
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False)
elif os.environ.get("AUTOCUT_DL_SELFTEST"):
    # Diagnóstico do .exe: baixa o link indicado e grava o resultado, sem abrir a janela.
    import json
    from autocut import engine, ytdl

    url, folder, out = os.environ["AUTOCUT_DL_SELFTEST"].split("|")
    try:
        ffmpeg, ffprobe = engine.find_tool("ffmpeg"), engine.find_tool("ffprobe")
        path, info = ytdl.download(url, folder, "720", ffmpeg)
        v, a, dur = ytdl.probe_codecs(path, ffprobe)
        result = {"ok": True, "file": os.path.basename(path), "video": v, "audio": a, "ffmpeg": ffmpeg}
    except Exception as e:  # noqa: BLE001
        result = {"ok": False, "error": repr(e)}
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False)
else:
    from autocut.jrector import main

    main()
