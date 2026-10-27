import os

if os.environ.get("AUTOCUT_SELFTEST"):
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
else:
    from autocut.app import main

    main()
