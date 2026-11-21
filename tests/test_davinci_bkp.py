"""Testes do Davinci BKP (lógica pura, sem DaVinci): python -m unittest tests.test_davinci_bkp"""
import os
import shutil
import tempfile
import unittest

from autocut import davinci_bkp as bkp


def props(path, kind="Video", resolution="1920x1080", duration="00:00:30:00"):
    return {"File Path": path, "Type": kind, "Resolution": resolution, "Duration": duration}


class ClassifyTest(unittest.TestCase):
    def test_voice_from_fairlight_capture(self):
        p = r"C:\Users\Usuario\Documents\Resolve\Capture\Audio 1_01.wav"
        self.assertEqual(bkp.classify(props(p, "Audio", "", "00:02:00:00")), bkp.VOICE)

    def test_image_is_print(self):
        for p in (r"C:\Users\Usuario\Pictures\Jrector Prints\print 1.png", r"C:\Users\Usuario\Desktop\foto.JPG",
                  r"C:\Users\Usuario\Downloads\thumb.webp", r"C:\x\a.jpeg"):
            self.assertEqual(bkp.classify(props(p, "Still")), bkp.PRINT, p)

    def test_screen_recording_by_name(self):
        p = r"C:\Users\Usuario\Videos\Screen Recording 2026-11-20 101010.mp4"
        self.assertEqual(bkp.classify(props(p)), bkp.SCREEN)

    def test_screen_recording_by_small_resolution(self):
        p = r"C:\Users\Usuario\Desktop\tela.mov"
        self.assertEqual(bkp.classify(props(p, resolution="1152x720")), bkp.SCREEN)
        self.assertEqual(bkp.classify(props(p, resolution="720x1152")), bkp.SCREEN)

    def test_epidemic_sfx(self):
        p = r"C:\Users\Usuario\Downloads\Epidemic Sound\SFX\Whoosh 3.wav"
        self.assertEqual(bkp.classify(props(p, "Audio", "", "00:02:00:00")), bkp.SFX)   # longo, mas é SFX

    def test_epidemic_music(self):
        p = r"C:\Users\Usuario\Downloads\Epidemic Sound\Music\Calm Morning.mp3"
        self.assertEqual(bkp.classify(props(p, "Audio", "", "00:00:04:00")), bkp.MUSIC)   # curto, mas é trilha

    def test_other_audio_by_duration(self):
        p = r"C:\Users\Usuario\Desktop\som.mp3"
        self.assertEqual(bkp.classify(props(p, "Audio", "", "00:00:09:29")), bkp.SFX)
        self.assertEqual(bkp.classify(props(p, "Audio", "", "00:00:42:00")), bkp.MUSIC)

    def test_camera_video(self):
        for p in (r"E:\DCIM\100CANON\MVI_0001.MP4", r"E:\PRIVATE\M4ROOT\CLIP\C0001.MXF", r"D:\Brutas\A001.mov"):
            self.assertEqual(bkp.classify(props(p, "Video + Audio", "3840x2160")), bkp.CAMERA, p)

    def test_rest_is_unsorted(self):
        self.assertEqual(bkp.classify(props(r"C:\x\projeto.psd", "Still")), bkp.UNSORTED)
        self.assertEqual(bkp.classify(props(r"C:\x\video.mkv")), bkp.UNSORTED)


class TempDirTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="jrbkp_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, rel, data):
        path = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data)
        return path


class StructureTest(TempDirTest):
    def test_creates_all_folders(self):
        root, created = bkp.create_structure(self.tmp, "Meu vídeo")
        self.assertEqual(root, os.path.join(self.tmp, "Meu vídeo"))
        for rel in bkp.FOLDERS:
            self.assertTrue(os.path.isdir(os.path.join(root, rel)), rel)
        self.assertEqual(len(created), len(bkp.FOLDERS) + 1)
        self.assertTrue(bkp.is_structure(root))

    def test_idempotent_and_keeps_existing_files(self):
        root, _ = bkp.create_structure(self.tmp, "V")
        keep = self.write(os.path.join("V", "2. Brutas", "A001.mp4"), b"camera")
        root2, created = bkp.create_structure(self.tmp, "V")
        self.assertEqual(root2, root)
        self.assertEqual(created, [])
        with open(keep, "rb") as fh:
            self.assertEqual(fh.read(), b"camera")

    def test_file_in_the_way_is_not_replaced(self):
        os.makedirs(os.path.join(self.tmp, "V"))
        blocker = self.write(os.path.join("V", "6. Thumb"), b"arquivo")
        with self.assertRaises(OSError):
            bkp.create_structure(self.tmp, "V")
        with open(blocker, "rb") as fh:
            self.assertEqual(fh.read(), b"arquivo")

    def test_video_dir_is_named_folder_or_the_structure_itself(self):
        self.assertEqual(bkp.video_dir(self.tmp, " New Project 7 "), os.path.join(self.tmp, "New Project 7"))
        root, _ = bkp.create_structure(self.tmp, "V")
        self.assertEqual(bkp.video_dir(root, "Outro nome"), root)   # já é a pasta de um vídeo: usa ela
        self.assertEqual(bkp.folder_name('Meu: projeto?'), "Meu_ projeto_")

    def test_bad_name(self):
        with self.assertRaises(ValueError):
            bkp.create_structure(self.tmp, "  ")
        with self.assertRaises(ValueError):
            bkp.create_structure(self.tmp, "a/b")


def clip(cid, path, kind="Audio", duration="00:00:30:00", resolution=""):
    return {"id": cid, "name": os.path.basename(path), "path": path, "type": kind, "duration": duration,
            "resolution": resolution, "bin": "Master"}


class PlanTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.video, _ = bkp.create_structure(self.tmp, "V")
        self.music = os.path.join(self.video, "3. Assets", "Trilha")

    def test_same_name_same_size_is_reused(self):
        src = self.write(os.path.join("Downloads", "song.mp3"), b"x" * 10)
        self.write(os.path.join("V", "3. Assets", "Trilha", "song.mp3"), b"y" * 10)
        e = bkp.plan([clip("1", src)], self.video)["entries"][0]
        self.assertEqual((e["action"], e["dest"]), (bkp.REUSE, os.path.join(self.music, "song.mp3")))

    def test_same_name_other_size_gets_suffix(self):
        src = self.write(os.path.join("Downloads", "song.mp3"), b"x" * 10)
        self.write(os.path.join("V", "3. Assets", "Trilha", "song.mp3"), b"y" * 3)
        e = bkp.plan([clip("1", src)], self.video)["entries"][0]
        self.assertEqual((e["action"], e["dest"]), (bkp.COPY, os.path.join(self.music, "song (2).mp3")))

    def test_two_sources_same_name_in_one_plan(self):
        a = self.write(os.path.join("Desktop", "song.mp3"), b"a" * 10)
        b = self.write(os.path.join("Downloads", "song.mp3"), b"b" * 20)
        entries = bkp.plan([clip("1", a), clip("2", b)], self.video)["entries"]
        self.assertEqual([os.path.basename(e["dest"]) for e in entries], ["song.mp3", "song (2).mp3"])
        self.assertEqual([e["action"] for e in entries], [bkp.COPY, bkp.COPY])

    def test_offline_unsorted_in_place_and_timelines(self):
        inside = self.write(os.path.join("V", "2. Brutas", "A001.mp4"), b"cam")
        p = bkp.plan([clip("1", os.path.join(self.tmp, "sumiu.mp3")), clip("2", os.path.join(self.tmp, "x.psd"), "Still"),
                      clip("3", inside, "Video", resolution="3840x2160"),
                      {"id": "4", "name": "Timeline 1", "path": "", "type": "Timeline"}], self.video)
        self.assertEqual([e["action"] for e in p["entries"]], [bkp.OFFLINE, bkp.SKIP, bkp.IN_PLACE])
        self.assertEqual([t["id"] for t in p["timelines"]], ["4"])

    def test_file_inside_structure_keeps_its_folder_category(self):
        voice = self.write(os.path.join("V", "1. Projeto", "Audio 1.wav"), b"v")   # já copiada: sem \Capture\
        song = self.write(os.path.join("V", "3. Assets", "Trilha", "curta.mp3"), b"m")
        p = bkp.plan([clip("1", voice, duration="00:00:05:00"), clip("2", song, duration="00:00:03:00")], self.video)
        self.assertEqual([(e["category"], e["action"]) for e in p["entries"]],
                         [(bkp.VOICE, bkp.IN_PLACE), (bkp.MUSIC, bkp.IN_PLACE)])

    def test_voice_goes_to_davinci_like_capture_folder(self):
        src = self.write(os.path.join("Locução", "New Project 3", "Capture", "Timeline 1", "Audio 1_036.L.wav"), b"v")
        loose = self.write(os.path.join("Downloads", "fala.wav"), b"f")
        p = bkp.plan([clip("1", src), clip("2", loose)], self.video, {"2": bkp.VOICE}, project="Meu: vídeo")
        dests = [e["dest"] for e in p["entries"]]
        self.assertEqual(dests, [
            os.path.join(self.video, "1. Projeto", "Meu_ vídeo", "Capture", "Timeline 1", "Audio 1_036.L.wav"),
            os.path.join(self.video, "1. Projeto", "Meu_ vídeo", "Capture", "fala.wav")])
        # depois de copiada, continua sendo locução e fica onde está
        os.makedirs(os.path.dirname(dests[0]))
        shutil.copy(src, dests[0])
        e = bkp.plan([clip("1", dests[0], duration="00:00:02:00")], self.video, project="Meu: vídeo")["entries"][0]
        self.assertEqual((e["category"], e["action"]), (bkp.VOICE, bkp.IN_PLACE))

    def test_override_category(self):
        src = self.write(os.path.join("Downloads", "song.mp3"), b"x")
        e = bkp.plan([clip("1", src)], self.video, {"1": bkp.SFX})["entries"][0]
        self.assertEqual(os.path.dirname(e["dest"]), os.path.join(self.video, "3. Assets", "SFX"))


class FakeLink:
    """ResolveLink em memória: guarda o caminho de cada clipe e o que foi pedido."""

    def __init__(self, fail_export_at=None, fail_relink=()):
        self.paths, self.exports, self.bins = {}, [], None
        self.fail_export_at, self.fail_relink = fail_export_at, set(fail_relink)

    def export_drp(self, path):
        self.exports.append(path)
        if self.fail_export_at == len(self.exports):
            return False, "disco cheio"
        with open(path, "wb") as fh:
            fh.write(b"drp")
        return True, ""

    def relink(self, item, path):
        if item["id"] in self.fail_relink:
            return False, "ReplaceClip devolveu False"
        self.paths[item["id"]] = path
        return True, ""

    def organize_bins(self, mapping):
        self.bins = {k: [c["id"] for c in v] for k, v in mapping.items()}
        return True, ""


class ApplyTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.video, _ = bkp.create_structure(self.tmp, "V")
        self.a = self.write(os.path.join("Downloads", "a.mp3"), b"a" * 100)
        self.b = self.write(os.path.join("Desktop", "b.wav"), b"b" * 50)
        self.clips = [clip("1", self.a), clip("2", self.b, duration="00:00:02:00"),
                      {"id": "t", "name": "Timeline 1", "path": "", "type": "Timeline"}]

    def listing(self):
        return sorted(os.path.relpath(os.path.join(d, f), self.video)
                      for d, _, files in os.walk(self.video) for f in files)

    def test_nothing_copied_if_backup_drp_fails(self):
        link = FakeLink(fail_export_at=1)
        s = bkp.apply(bkp.plan(self.clips, self.video, project="P"), link)
        self.assertEqual(self.listing(), [])
        self.assertEqual((s["copied"], s["relinked"]), (0, 0))
        self.assertEqual(len(s["errors"]), 1)
        self.assertEqual(link.paths, {})
        self.assertIsNone(link.bins)

    def test_failed_relink_is_an_error_and_others_go_on(self):
        link = FakeLink(fail_relink={"1"})
        s = bkp.apply(bkp.plan(self.clips, self.video, project="P"), link)
        self.assertEqual((s["copied"], s["relinked"]), (2, 1))
        self.assertEqual(len(s["errors"]), 1)
        self.assertIn("a.mp3", s["errors"][0])
        self.assertEqual(link.paths, {"2": os.path.join(self.video, "3. Assets", "SFX", "b.wav")})
        self.assertEqual(link.bins, {"Assets/SFX": ["2"], "Timelines": ["t"]})
        self.assertEqual(s["drp"], os.path.join(self.video, "1. Projeto", "P.drp"))
        self.assertTrue(os.path.isfile(self.a) and os.path.isfile(self.b))   # originais intactos

    def test_drp_is_replaced_and_old_goes_to_backup(self):
        project = os.path.join(self.video, "1. Projeto")
        s1 = bkp.apply(bkp.plan(self.clips, self.video, project="P"), FakeLink())
        self.assertEqual(s1["drp"], os.path.join(project, "P.drp"))
        self.assertEqual(os.path.dirname(s1["before_drp"]), os.path.join(project, "Backup"))
        with open(s1["drp"], "wb") as fh:
            fh.write(b"drp antigo")
        s2 = bkp.apply(bkp.plan(self.clips, self.video, project="P"), FakeLink())
        self.assertEqual(s2["drp"], os.path.join(project, "P.drp"))
        self.assertEqual([f for f in os.listdir(project) if f.endswith(".drp")], ["P.drp"])
        backup = os.listdir(os.path.join(project, "Backup"))
        old = [f for f in backup if f.startswith("P ")]
        self.assertEqual(len(old), 1)
        with open(os.path.join(project, "Backup", old[0]), "rb") as fh:
            self.assertEqual(fh.read(), b"drp antigo")
        self.assertEqual(len([f for f in backup if f.startswith("_antes_do_bkp")]), 2)

    def test_failed_final_export_keeps_old_drp(self):
        bkp.apply(bkp.plan(self.clips, self.video, project="P"), FakeLink())
        final = os.path.join(self.video, "1. Projeto", "P.drp")
        s = bkp.apply(bkp.plan(self.clips, self.video, project="P"), FakeLink(fail_export_at=2))
        self.assertEqual(s["drp"], "")
        self.assertTrue(os.path.isfile(final))
        self.assertEqual(len(s["errors"]), 1)

    def test_second_run_does_not_duplicate(self):
        bkp.apply(bkp.plan(self.clips, self.video, project="P"), FakeLink())
        first = [f for f in self.listing() if not f.endswith(".drp")]
        link = FakeLink()
        s = bkp.apply(bkp.plan(self.clips, self.video, project="P"), link)   # o DaVinci ainda aponta p/ o original
        self.assertEqual([f for f in self.listing() if not f.endswith(".drp")], first)
        self.assertEqual((s["copied"], s["reused"], s["errors"]), (0, 2, []))
        moved = [clip("1", link.paths["1"]), clip("2", link.paths["2"], duration="00:00:02:00")]
        link = FakeLink()
        s = bkp.apply(bkp.plan(moved, self.video, project="P"), link)   # já reapontado
        self.assertEqual((s["copied"], s["reused"], s["in_place"]), (0, 0, 2))
        self.assertEqual(link.bins, {"Assets/Trilha": ["1"], "Assets/SFX": ["2"]})   # cada um fica no bin dele
        self.assertEqual([f for f in self.listing() if not f.endswith(".drp")], first)


if __name__ == "__main__":
    unittest.main()
