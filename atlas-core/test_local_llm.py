"""Tests for local Ollama/loopback OpenAI-compatible LLM integration."""
import io
import json
import threading
import time
import unittest
from unittest.mock import patch

from bot_planner import parse_bot_plan
from llm_brain import parse_plan
from model_catalog import ollama_models
from model_contract import InferenceRequest, InferenceUnavailable, ProviderSnapshot
from model_http import HttpResponse
from model_providers import ProviderRegistry


class _EmptySecrets:
    def key(self, provider_id):
        return ''


class _StubHttp:
    def __init__(self, body):
        self.body = body
        self.calls = []

    def post(self, request, url, headers, payload):
        self.calls.append((url, dict(headers), dict(payload)))
        return HttpResponse(200, json.dumps(self.body).encode('utf-8'))


class LocalLlmTests(unittest.TestCase):
    def test_loopback_compatible_requires_no_key_and_strips_think(self):
        http = _StubHttp({
            'choices': [{
                'finish_reason': 'stop',
                'message': {
                    'content': '<think>internal reasoning</think>\n{"kind":"reply","answer":"Hello","steps":[],"command":"","memory":""}'
                }
            }]
        })
        reg = ProviderRegistry(secrets=_EmptySecrets(), http=http)
        snap = ProviderSnapshot(1, 'connected', 'compatible', 'glm5:9b', 'http://127.0.0.1:11434/v1')
        self.assertTrue(reg.status(snap)['configured'])
        req = InferenceRequest('plan', 'system', {'request': 'hi'}, (), time.monotonic() + 30, threading.Event())
        out = reg.complete(req, snap)
        self.assertEqual(out, '{"kind":"reply","answer":"Hello","steps":[],"command":"","memory":""}')
        self.assertEqual(http.calls[0][0], 'http://127.0.0.1:11434/v1/chat/completions')
        self.assertNotIn('Authorization', http.calls[0][1])

    def test_remote_compatible_still_requires_key(self):
        http = _StubHttp({'choices': []})
        reg = ProviderRegistry(secrets=_EmptySecrets(), http=http)
        snap = ProviderSnapshot(1, 'connected', 'compatible', 'custom-model', 'https://api.example.com/v1')
        self.assertFalse(reg.status(snap)['configured'])
        req = InferenceRequest('plan', 'system', {'request': 'hi'}, (), time.monotonic() + 30, threading.Event())
        with self.assertRaises(InferenceUnavailable):
            reg.complete(req, snap)

    def test_plan_parsers_handle_think_and_fences_without_relaxing_validation(self):
        raw = '<think>step 1</think>\n```json\n{"kind":"reply","answer":"Ready","steps":[],"command":"","memory":""}\n```'
        self.assertEqual(parse_plan(raw)['answer'], 'Ready')
        self.assertEqual(parse_bot_plan('Here is the JSON: ' + raw, set())['answer'], 'Ready')
        with self.assertRaises(ValueError):
            parse_plan('not json at all')
        with self.assertRaises(ValueError):
            parse_bot_plan('{"kind":"task","answer":"","steps":[],"command":"powershell rm -rf"}', set())

    def test_ollama_catalog_parses_local_models(self):
        payload = json.dumps({
            'models': [
                {'name': 'glm5:9b', 'size': 6_500_000_000},
                {'name': 'qwen3:14b', 'size': 9_300_000_000},
            ]
        }).encode('utf-8')

        class _Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        class _Opener:
            def open(self, req, timeout=0.6):
                return _Resp(payload)

        with patch('urllib.request.build_opener', return_value=_Opener()):
            rows = ollama_models(force=True)
        self.assertEqual([r['id'] for r in rows], ['qwen3:14b', 'glm5:9b'])
        self.assertEqual(rows[0]['level'], 'Frontier')
        self.assertEqual(rows[1]['level'], 'Workhorse')

    def test_deepseek_provider_routes_and_strips_think(self):
        class _DeepSeekSecrets:
            def key(self, provider_id):
                return 'sk-test-deepseek' if provider_id == 'deepseek' else ''

        http = _StubHttp({
            'choices': [{
                'finish_reason': 'stop',
                'message': {
                    'content': '<think>chain</think>{"kind":"reply","answer":"DeepSeek OK","steps":[],"command":"","memory":""}'
                }
            }]
        })
        reg = ProviderRegistry(secrets=_DeepSeekSecrets(), http=http)
        snap = ProviderSnapshot(1, 'connected', 'deepseek', 'deepseek-reasoner', None)
        self.assertTrue(reg.status(snap)['configured'])
        req = InferenceRequest('plan', 'system', {'request': 'hi'}, (), time.monotonic() + 30, threading.Event())
        out = reg.complete(req, snap)
        self.assertIn('DeepSeek OK', out)
        self.assertEqual(http.calls[0][0], 'https://api.deepseek.com/v1/chat/completions')
        self.assertEqual(http.calls[0][1].get('Authorization'), 'Bearer sk-test-deepseek')

    def test_task_router_splits_simple_voice_local_and_complex_cloud(self):
        import tempfile
        from model_router import choose_snapshot, classify_task, save_routing
        self.assertEqual(classify_task('What time is it?', source='voice'), 'voice')
        self.assertEqual(classify_task('Hello Atlas, how are you?'), 'simple')
        self.assertEqual(classify_task('Write a Python script to debug an API race condition'), 'complex')
        primary = ProviderSnapshot(1, 'connected', 'compatible', 'atlas-agent:latest', 'http://127.0.0.1:11434/v1')
        listed = {
            'compatible': [
                {'id': 'atlas-agent:latest', 'name': 'atlas agent (Local)', 'level': 'Workhorse', 'efforts': []},
                {'id': 'glm5:9b', 'name': 'glm5 9b (Local)', 'level': 'Workhorse', 'efforts': []},
            ],
            'deepseek': [{'id': 'deepseek-reasoner', 'name': 'DeepSeek Reasoner', 'level': 'Frontier', 'efforts': []}],
        }
        with tempfile.TemporaryDirectory() as tmp:
            save_routing(tmp, {
                'enabled': True,
                'simple': {'provider': 'compatible', 'model': 'atlas-agent:latest'},
                'complex': {'provider': 'auto_cloud', 'model': ''},
                'voice': {'provider': 'same_simple', 'model': ''},
            })
            snap_v, lane_v, _ = choose_snapshot(tmp, 'What is the capital of Japan?', primary, {'compatible', 'deepseek'}, source='voice', listed=listed)
            self.assertEqual((snap_v.provider, snap_v.model, lane_v), ('compatible', 'atlas-agent:latest', 'voice'))
            snap_c, lane_c, _ = choose_snapshot(tmp, 'Debug this Python SQL schema and refactor the API', primary, {'compatible', 'deepseek'}, source='chat', listed=listed)
            self.assertEqual((snap_c.provider, snap_c.model, lane_c), ('deepseek', 'deepseek-reasoner', 'complex'))
            # Without any cloud key, complex cleanly falls back to local primary
            snap_fb, _, _ = choose_snapshot(tmp, 'Debug this Python SQL schema', primary, {'compatible'}, source='chat', listed=listed)
            self.assertEqual((snap_fb.provider, snap_fb.model), ('compatible', 'atlas-agent:latest'))

    def test_finetuner_records_scrubs_dedupes_and_bakes(self):
        import tempfile
        from pathlib import Path
        import llm_finetuner
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / 'data'
            data.mkdir()
            fake_key_1 = 'sk-' + ('secret123' * 3)
            ok1 = llm_finetuner.record_training_example(
                data, root, process='chat_plan',
                user_text=f'My api_key={fake_key_1} test',
                assistant_text='Understood, key noted.',
            )
            ok2 = llm_finetuner.record_training_example(
                data, root, process='chat_plan',
                user_text=f'My api_key={fake_key_1} test',
                assistant_text='Understood, key noted.',
            )
            self.assertTrue(ok1)
            self.assertFalse(ok2)  # deduplicated
            ds = (root / 'models' / 'finetune' / 'datasets' / 'atlas_sft_train.jsonl').read_text(encoding='utf-8')
            self.assertNotIn(fake_key_1, ds)
            with patch.object(llm_finetuner, '_ollama_create_model', return_value={'status': 'success'}) as mock_create:
                res = llm_finetuner.train_and_bake(data, root, harvest=True)
            self.assertTrue(res['ok'])
            self.assertEqual(res['model'], 'atlas-agent:latest')
            self.assertTrue(Path(res['qlora_script']).is_file())
            mock_create.assert_called_once()

    def test_memory_orchestrator_ingests_obsidian_isolates_bots_and_scrubs(self):
        import tempfile
        from pathlib import Path
        from memory_orchestrator import MemoryOrchestrator
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            obs = root / 'Obsidian' / 'Vault' / 'Atlas'
            (obs / 'Business Brain').mkdir(parents=True)
            (obs / 'Agents' / 'axl').mkdir(parents=True)
            fake_key_2 = 'sk-' + ('999999' * 4)
            (obs / 'Business Brain' / 'Offer.md').write_text(
                f'---\ntitle: Grand Slam Offer\ntags: [sales, offer]\n---\nUse [[Value Equation]] with api_key={fake_key_2}.',
                encoding='utf-8',
            )
            (obs / 'Agents' / 'axl' / 'Lesson-1.md').write_text(
                '# Private AXL Note\nSecret internal strategy for AXL only: QuantumBanana42.',
                encoding='utf-8',
            )
            orch = MemoryOrchestrator(root / 'data')
            res = orch.ingest_obsidian(root / 'Obsidian')
            self.assertEqual(res['scanned'], 2)
            self.assertEqual(res['updated'], 2)

            # Shared Obsidian note recalled & scrubbed
            hits = orch.retrieve('Grand Slam Value Equation', bot_id='atlas')
            self.assertTrue(hits)
            self.assertEqual(hits[0]['title'], 'Grand Slam Offer')
            self.assertNotIn(fake_key_2, hits[0]['excerpt'])

            # Strict per-bot isolation: Atlas cannot read AXL's private agent note, AXL can!
            self.assertEqual(orch.retrieve('QuantumBanana42', bot_id='atlas'), [])
            axl_hits = orch.retrieve('QuantumBanana42', bot_id='axl')
            self.assertEqual(len(axl_hits), 1)

            # Chat turn ingestion + deletion
            mid = orch.ingest_turn('Remember my favorite editor is Neovim', 'Noted, your favorite editor is Neovim.', bot_id='atlas', source='chat')
            self.assertTrue(mid)
            self.assertTrue(orch.retrieve('favorite editor Neovim', bot_id='atlas'))
            self.assertTrue(orch.delete(mid))
            self.assertEqual(orch.retrieve('favorite editor Neovim', bot_id='atlas'), [])

    def test_voice_trainer_speaker_id_and_hindi_wake_normalization(self):
        import shutil
        import tempfile
        from pathlib import Path
        import numpy as np
        import voice
        from voice_trainer import VoiceTrainer, save_wav_16k

        # Hindi Devanagari wake word normalization
        self.assertTrue(voice.normalize_wake_text('एटलस YouTube open karo').startswith('Atlas'))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dst_onnx = root / 'models' / 'voice-profile' / 'speaker-encoder.onnx'
            src_onnx = Path(r'D:\Atlas\models\voice-profile\speaker-encoder.onnx')
            if src_onnx.is_file():
                dst_onnx.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_onnx, dst_onnx)
            vt = VoiceTrainer(root)
            t = np.linspace(0, 2.0, 32000, dtype=np.float32)
            # Voice A (fundamental 145 Hz + harmonics)
            sig_a = (0.4 * np.sin(2 * np.pi * 145 * t) + 0.25 * np.sin(2 * np.pi * 290 * t) + 0.15 * np.sin(2 * np.pi * 435 * t)).astype(np.float32)
            wav_path = root / 'a.wav'
            save_wav_16k(wav_path, sig_a)
            res = vt.add_sample('a.wav', wav_path.read_bytes(), expected_text='Atlas mera kaam kar do', transcribe=False)
            self.assertTrue(res['ok'])
            self.assertTrue(res['profile']['trained'])
            self.assertEqual(res['profile']['embedding_dim'], 256 if dst_onnx.is_file() else 160)
            same = vt.verify_samples(sig_a)
            self.assertTrue(same['matched'])
            self.assertGreater(same['score'], 0.85)
            # Delete cleans up cleanly
            del_res = vt.delete_sample(res['sample']['id'])
            self.assertFalse(del_res['profile']['trained'])

    def test_strict_local_only_privacy_allows_loopback_ollama_and_blocks_cloud(self):
        import tempfile
        from pathlib import Path
        from model_router import choose_snapshot, save_routing
        from permission_engine import PermissionEngine

        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / 'settings.json').write_text('{"privacy_mode": "local_only"}', encoding='utf-8')
            pe = PermissionEngine(data)
            ok_local, _ = pe.can_send_to_provider('compatible', endpoint='http://127.0.0.1:11434/v1')
            ok_remote, _ = pe.can_send_to_provider('compatible', endpoint='https://api.example.com/v1')
            ok_openai, _ = pe.can_send_to_provider('openai')
            self.assertTrue(ok_local)
            self.assertFalse(ok_remote)
            self.assertFalse(ok_openai)

            primary = ProviderSnapshot(1, 'connected', 'compatible', 'atlas-agent:latest', 'http://127.0.0.1:11434/v1')
            listed = {
                'compatible': [{'id': 'atlas-agent:latest', 'name': 'atlas agent (Local)', 'level': 'Workhorse', 'efforts': []}],
                'deepseek': [{'id': 'deepseek-reasoner', 'name': 'DeepSeek Reasoner', 'level': 'Frontier', 'efforts': []}],
            }
            save_routing(data, {
                'enabled': True,
                'simple': {'provider': 'compatible', 'model': 'atlas-agent:latest'},
                'complex': {'provider': 'auto_cloud', 'model': ''},
                'voice': {'provider': 'same_simple', 'model': ''},
            })
            snap_c, lane_c, reason_c = choose_snapshot(
                data, 'Refactor this Python database schema', primary, {'compatible', 'deepseek'}, source='chat', listed=listed
            )
            self.assertEqual((snap_c.provider, snap_c.model, lane_c), ('compatible', 'atlas-agent:latest', 'complex'))
            self.assertIn('local_privacy', reason_c)


if __name__ == '__main__':
    unittest.main()
