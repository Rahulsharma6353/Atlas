import json
import os
import tempfile
import time
import unittest
from pathlib import Path

import file_tools as ft


class FileToolsTest(unittest.TestCase):
    def setUp(self):
        # %TEMP% lives under AppData, which the tool refuses; use a scratch dir in the user profile on Windows.
        self.tmp = tempfile.TemporaryDirectory(prefix="atlas-filetools-test-", dir=str(Path.home()) if os.name == "nt" else None)
        base = Path(self.tmp.name)
        self.folder = base / "Mess"
        self.folder.mkdir()
        self.manifests = base / "manifests"
        old = time.time() - 3600
        for name in ["a.jpg", "b.PNG", "clip.mp4", "song.mp3", "report.pdf", "notes.docx", "sheet.xlsx",
                     "deck.pptx", "pack.zip", "setup.exe", "app.msi", "script.py", "font.ttf", "x.torrent",
                     "weird.xyz", "noext"]:
            p = self.folder / name
            p.write_text(name)
            os.utime(p, (old, old))
        for name in ["big.iso.crdownload", "movie.part", "temp.tmp", "desktop.ini", ".hidden", "Shortcut.lnk"]:
            p = self.folder / name
            p.write_text(name)
            os.utime(p, (old, old))
        (self.folder / "fresh.jpg").write_text("new")  # modified just now
        (self.folder / "Existing Folder").mkdir()
        (self.folder / "Existing Folder" / "inside.jpg").write_text("x")

    def tearDown(self):
        self.tmp.cleanup()

    def organize(self):
        return ft.organize_folder(self.folder, manifest_dir=self.manifests)

    def test_organize_moves_by_type_and_skips_unsafe(self):
        res = self.organize()
        self.assertEqual(res["moved"], 16)
        self.assertEqual(res["counts"]["Images"], 2)
        self.assertEqual(res["counts"]["Installers"], 2)
        self.assertEqual(res["counts"]["Other"], 2)
        for cat, name in [("Images", "a.jpg"), ("Videos", "clip.mp4"), ("Audio", "song.mp3"), ("PDFs", "report.pdf"),
                          ("Documents", "notes.docx"), ("Spreadsheets", "sheet.xlsx"), ("Presentations", "deck.pptx"),
                          ("Archives", "pack.zip"), ("Installers", "setup.exe"), ("Code", "script.py"),
                          ("Fonts", "font.ttf"), ("Torrents", "x.torrent"), ("Other", "weird.xyz")]:
            self.assertTrue((self.folder / cat / name).is_file(), cat + "/" + name)
        for name in ["big.iso.crdownload", "movie.part", "temp.tmp", "desktop.ini", ".hidden", "Shortcut.lnk", "fresh.jpg"]:
            self.assertTrue((self.folder / name).is_file(), name + " should stay")
        self.assertTrue((self.folder / "Existing Folder" / "inside.jpg").is_file())
        self.assertEqual(res["skipped"].get("downloading"), 3)
        self.assertEqual(res["skipped"].get("recent"), 1)
        manifest = json.loads(Path(res["manifest"]).read_text(encoding="utf-8"))
        self.assertEqual(len(manifest["moves"]), 16)

    def test_collision_gets_numbered_suffix(self):
        (self.folder / "Images").mkdir()
        (self.folder / "Images" / "a.jpg").write_text("older")
        (self.folder / "Images" / "a (2).jpg").write_text("older2")
        self.organize()
        self.assertEqual((self.folder / "Images" / "a.jpg").read_text(), "older")
        self.assertEqual((self.folder / "Images" / "a (3).jpg").read_text(), "a.jpg")

    def test_undo_restores_everything_and_removes_created_dirs(self):
        before = sorted(p.name for p in self.folder.iterdir())
        self.organize()
        res = ft.undo_last(self.folder, manifest_dir=self.manifests)
        self.assertEqual(res["restored"], 16)
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), before)
        self.assertIsNone(ft.undo_last(self.folder, manifest_dir=self.manifests))

    def test_undo_does_not_overwrite_new_file_at_source(self):
        self.organize()
        (self.folder / "a.jpg").write_text("newer")
        ft.undo_last(manifest_dir=self.manifests)
        self.assertEqual((self.folder / "a.jpg").read_text(), "newer")
        self.assertEqual((self.folder / "a (2).jpg").read_text(), "a.jpg")

    def test_second_run_is_noop(self):
        self.organize()
        res = self.organize()
        self.assertEqual(res["moved"], 0)
        self.assertIsNone(res["manifest"])

    def test_list_folder(self):
        res = ft.list_folder(self.folder)
        self.assertEqual(res["folders"], 1)
        self.assertEqual(res["counts"]["Images"], 3)

    def test_find_rename_move_and_undo(self):
        self.assertTrue(any(h.endswith("report.pdf") for h in ft.find_files(self.folder, "pdf")))
        self.assertTrue(any(h.endswith("notes.docx") for h in ft.find_files(self.folder, "notes")))
        ft.rename_file(self.folder, "report", "final", manifest_dir=self.manifests)
        self.assertTrue((self.folder / "final.pdf").is_file())
        dest = self.folder / "Existing Folder"
        ft.move_file(self.folder, "final.pdf", dest, manifest_dir=self.manifests)
        self.assertTrue((dest / "final.pdf").is_file())
        ft.undo_last(manifest_dir=self.manifests)
        ft.undo_last(manifest_dir=self.manifests)
        self.assertTrue((self.folder / "report.pdf").is_file())

    def test_refuses_protected_paths(self):
        with self.assertRaises(ft.FileToolError):
            ft.check_allowed(Path(self.folder.anchor))
        with self.assertRaises(ft.FileToolError):
            ft.check_allowed(ft.ATLAS_DIR / "atlas-core")
        with self.assertRaises(ft.FileToolError):
            ft.check_allowed(Path.home())
        if os.name == "nt":
            with self.assertRaises(ft.FileToolError):
                ft.check_allowed(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Temp")

    def test_intents(self):
        P = ft.parse_intent
        self.assertEqual(P("arrange all that are in download folder"), ("organize", {"folder": "download"}))
        self.assertEqual(P("Atlas, please organise my desktop")[0], "organize")
        self.assertEqual(P("undo organize")[0], "undo")
        self.assertEqual(P("what's in my downloads")[0], "list")
        self.assertEqual(P("delete all files in downloads")[0], "delete")
        for text in ["open downloads", "how do I organize my downloads?", "sort this list 3 1 2",
                     "remember to organize downloads tomorrow", "undo task", "open downloads and sort by date",
                     "what is the weather"]:
            self.assertIsNone(P(text), text)

    def test_handle_request_with_absolute_path(self):
        res = ft.handle_request("organize " + str(self.folder), manifest_dir=self.manifests)
        self.assertIn("Organized 16 files", res["answer"])
        self.assertIn("undo organize", res["answer"])
        res = ft.handle_request("undo organize", manifest_dir=self.manifests)
        self.assertIn("put 16 files back", res["answer"])
        self.assertIn("don't delete", ft.handle_request("delete everything in downloads")["answer"])

    def test_read_and_summarize_files(self):
        import zipfile
        docx_path = self.folder / "spec.docx"
        with zipfile.ZipFile(docx_path, "w") as zf:
            zf.writestr("word/document.xml", "<w:document xmlns:w='http://schemas.openxmlformats.org/wordprocessingml/2006/main'><w:body><w:p><w:t>Atlas local document reader test content.</w:t></w:p></w:body></w:document>")
        intent = ft.parse_intent(f"summarize spec.docx in {self.folder}")
        self.assertEqual(intent[0], "read")
        res = ft.handle_request(f"summarize spec.docx in {self.folder}")
        self.assertEqual(res["op"], "read")
        self.assertIn("Atlas local document reader test content", res["answer"])

        latest_res = ft.handle_request(f"read the latest docx in {self.folder}")
        self.assertEqual(latest_res["op"], "read")
        self.assertEqual(latest_res["result"]["name"], "spec.docx")


if __name__ == "__main__":
    unittest.main()

