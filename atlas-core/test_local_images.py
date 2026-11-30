import unittest
import tempfile
import io
import base64
from pathlib import Path
from PIL import Image
from local_images import LocalImages,validate_job

class ImageTests(unittest.TestCase):
    def test_custom_ratios_keep_gpu_dimensions_bounded(self):
        for ratio in ("1:1","4:5","3:2","21:9","2.39:1","997:991","1:20","20:1"):
            job=validate_job({"prompt":"a ceramic cup","aspect_ratio":ratio})
            self.assertLessEqual(max(job["width"],job["height"]),1550)
            self.assertGreaterEqual(min(job["width"],job["height"]),64)
            a,b=map(float,ratio.split(":"))
            self.assertAlmostEqual(job["width"]/job["height"],a/b,delta=.1)
    def test_requested_ratio_overrides_previous_ratio(self):
        job=validate_job({"prompt":"make this 9:16","aspect_ratio":"16:9","previous_image":"a"*32,"context":["a blue cup"]})
        self.assertEqual(job["width"]*16,job["height"]*9)
        self.assertEqual(job["mode"],"edit")
        self.assertEqual(job["context"],["a blue cup"])
        with self.assertRaises(ValueError):validate_job({"prompt":"a cup in 0:9"})
    def test_auto_mode_and_internal_settings(self):
        text=validate_job({"prompt":"a cat","steps":2,"seed":123,"guidance":10,"mode":"edit"})
        self.assertEqual(text["mode"],"text")
        self.assertEqual((text["steps"],text["seed"],text["guidance"]),(40,-1,1))
        edit=validate_job({"prompt":"make it green","input_image":"a"*32})
        self.assertEqual(edit["mode"],"edit")
    def test_upload_valid_image_and_reject_path(self):
        with tempfile.TemporaryDirectory() as folder:
            engine=LocalImages(Path(folder))
            buffer=io.BytesIO();Image.new("RGB",(64,48),"blue").save(buffer,format="PNG")
            ref=engine.save_input({"image":base64.b64encode(buffer.getvalue()).decode()})
            self.assertEqual(ref["width"],64)
            self.assertTrue(engine.input_path(ref["id"]+".png").exists())
            with self.assertRaises(ValueError):engine.input_path("../private.png")
            with self.assertRaises(ValueError):validate_job({"prompt":"edit","input_image":"../private"})
            with self.assertRaises(ValueError):engine.save_input({"image":"not a photo"})
    def test_restart_preserves_terminal_result(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);root.joinpath("last-job.json").write_text('{"id":"test","state":"generating"}')
            engine=LocalImages(root)
            self.assertEqual(engine.status()["state"],"failed")
