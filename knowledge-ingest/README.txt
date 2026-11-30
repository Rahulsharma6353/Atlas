Atlas knowledge ingest
Run: python ingest.py --channel hormozi --limit 10 | --all --limit 5 | --url <video>
Resumable via state.json; log in logs\ingest.log; channels in channels.json (resolve_channels.py / verify_channels.py).
Transcripts (local only): transcripts\<channel>\<id>.txt. Notes: Obsidian Vault\Atlas\Knowledge. Memory: POST /api/memory/save (batched per channel).
Personal study use only (YouTube ToS/copyright).
