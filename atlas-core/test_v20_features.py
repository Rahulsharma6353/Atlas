import io
import math
import struct
import sys
import tempfile
import unittest
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import oauth_apps
import voice_trainer
import voicebox_client


def _make_sine_wav(seconds=1.5, freq=220.0, sr=16000) -> bytes:
    buf = io.BytesIO()
    n = int(seconds * sr)
    frames = bytearray()
    for i in range(n):
        v = int(14000 * math.sin(2 * math.pi * freq * (i / sr)))
        frames.extend(struct.pack("<h", v))
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(bytes(frames))
    return buf.getvalue()


class V20FeaturesTests(unittest.TestCase):
    def test_response_voice_permanently_locked(self):
        self.assertTrue(voicebox_client.LOCKED_RESPONSE_VOICE)
        with self.assertRaises(PermissionError):
            voicebox_client.enroll_clone_clip(b"RIFF....", filename="attempt.wav")

    def test_multi_speaker_and_password_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vt = voice_trainer.VoiceTrainer(root)
            self.assertFalse(vt.password_configured())
            self.assertTrue(vt.is_unlocked(""))

            # Set DPAPI password
            res_pw = vt.set_password("secret1234")
            tok = res_pw["unlock_token"]
            self.assertTrue(vt.password_configured())
            self.assertFalse(vt.is_unlocked(""))
            self.assertTrue(vt.is_unlocked(tok))

            # Lock vault -> mutations must fail without unlock token
            vt.lock(tok)
            self.assertFalse(vt.is_unlocked(tok))
            with self.assertRaises(PermissionError):
                vt.add_speaker("Voice 2")
            with self.assertRaises(PermissionError):
                vt.add_sample("clip.wav", _make_sine_wav(1.4, 210.0), transcribe=False)

            # Wrong password fails, right password unlocks
            with self.assertRaises(PermissionError):
                vt.unlock("wrongpw")
            unl = vt.unlock("secret1234")
            tok2 = unl["unlock_token"]
            self.assertTrue(vt.is_unlocked(tok2))

            # Add second voice & upload samples per voice
            sp2 = vt.add_speaker("Studio Voice 2", auth_token=tok2)["speaker"]
            wav1 = _make_sine_wav(1.5, 195.0)
            wav2 = _make_sine_wav(1.6, 330.0)
            r1 = vt.add_sample("voice1.wav", wav1, transcribe=False, speaker_id="primary", auth_token=tok2)
            r2 = vt.add_sample("clip.mp4", wav2, transcribe=False, speaker_id=sp2["id"], auth_token=tok2)
            self.assertEqual(r1["sample"]["media_kind"], "audio")
            self.assertEqual(r2["sample"]["media_kind"], "video")
            self.assertEqual(r2["sample"]["speaker_id"], sp2["id"])

            # Select specific voice
            sel = vt.select_speaker(sp2["id"], auth_token=tok2)
            self.assertEqual(sel["profile"]["active_speaker_id"], sp2["id"])

    def test_browser_session_sync_tracking(self):
        res = oauth_apps.sync_browser_sessions({
            "sessions": {
                "github": {"connected": True, "account": "@octocat", "profile": "Atlas Auth Session"}
            }
        })
        self.assertTrue(res["ok"])
        info = oauth_apps.chrome_app_items("github")
        self.assertTrue(info["connected"])


if __name__ == "__main__":
    unittest.main()
