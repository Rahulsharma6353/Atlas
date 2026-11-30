"""Atlas Core routes hosted by the existing Hermes dashboard."""
from __future__ import annotations

import importlib.util
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from starlette.concurrency import run_in_threadpool

CORE_ROOT = Path(r"D:\Atlas\atlas-dashboard")
CORE_MODULE_PATH = CORE_ROOT / "server.py"

spec = importlib.util.spec_from_file_location("atlas_core_runtime", CORE_MODULE_PATH)
if spec is None or spec.loader is None:
    raise RuntimeError(f"Could not load Atlas Core runtime: {CORE_MODULE_PATH}")
core = importlib.util.module_from_spec(spec)
spec.loader.exec_module(core)
core.ensure_dashboard_session()

router = APIRouter()
_API_PREFIX = "/api/plugins/atlas-core"


def _ui_source() -> str:
    source = (CORE_ROOT / "index.html").read_text(encoding="utf-8")
    for endpoint in ("health", "history", "chat", "tts", "stt"):
        source = source.replace(f"'/api/{endpoint}'", f"'{_API_PREFIX}/{endpoint}'")
    source = source.replace(
        "'./voice-assistant.mjs'",
        "'/dashboard-plugins/atlas-core/dist/voice-assistant.mjs'",
    )
    source = source.replace(
        "'./wake-word.mjs'",
        "'/dashboard-plugins/atlas-core/dist/wake-word.mjs'",
    )
    auth_bridge = f"""<script>
(() => {{
  const nativeFetch = window.fetch.bind(window);
  window.fetch = (input, init = {{}}) => {{
    const url = typeof input === 'string' ? input : input.url;
    if (url && url.startsWith('{_API_PREFIX}/')) {{
      const headers = new Headers(init.headers || (input instanceof Request ? input.headers : undefined));
      const token = window.parent.__HERMES_SESSION_TOKEN__;
      if (token) headers.set('X-Hermes-Session-Token', token);
      init = {{ ...init, headers, credentials: 'include' }};
    }}
    return nativeFetch(input, init);
  }};
}})();
</script>"""
    return source.replace("<head>", "<head>\n" + auth_bridge, 1)


def _voice_module_source() -> str:
    source = (CORE_ROOT / "voice-assistant.mjs").read_text(encoding="utf-8")
    for endpoint in ("tts", "stt"):
        source = source.replace(f"'/api/{endpoint}'", f"'{_API_PREFIX}/{endpoint}'")
    return source


def _wake_module_source() -> str:
    return (CORE_ROOT / "wake-word.mjs").read_text(encoding="utf-8")


@router.get("/ui/", response_class=HTMLResponse)
def ui():
    return HTMLResponse(_ui_source(), headers={"Cache-Control": "no-store"})


@router.get("/voice-assistant.mjs", response_class=PlainTextResponse)
def voice_module():
    return PlainTextResponse(
        _voice_module_source(),
        media_type="text/javascript",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/wake-word.mjs", response_class=PlainTextResponse)
def wake_module():
    return PlainTextResponse(
        _wake_module_source(),
        media_type="text/javascript",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/health")
def health():
    return core.chatgpt_health()


@router.get("/history")
def history():
    try:
        return core.load_shared_session()
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/chat")
def chat(body: dict):
    try:
        clean = core.validate_chat_payload(body)
        return core.ask_shared_session(clean["message"], clean["language"])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        status = 409 if "already handling" in str(exc) else 503
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.post("/tts")
def tts(body: dict):
    text = body.get("text", "") if isinstance(body, dict) else ""
    if not isinstance(text, str) or not text.strip():
        raise HTTPException(status_code=400, detail="text must be a non-empty string")
    try:
        audio = core.synthesize_elevenlabs(
            text.strip()[:12000],
            api_key=core.resolve_elevenlabs_key(),
        )
        return Response(
            audio,
            media_type="audio/mpeg",
            headers={"Cache-Control": "no-store"},
        )
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Voice synthesis failed: {exc}") from exc


@router.post("/stt")
async def stt(request: Request):
    content_type = request.headers.get("content-type", "audio/webm")
    audio = await request.body()
    if not audio or len(audio) > 25_000_000:
        raise HTTPException(status_code=400, detail="invalid audio size")
    if not content_type.lower().startswith("audio/"):
        raise HTTPException(status_code=400, detail="audio content type required")
    try:
        transcript = await run_in_threadpool(
            core.transcribe_dashboard_audio,
            audio,
            content_type,
            api_key=core.resolve_elevenlabs_key(),
        )
        return {"transcript": transcript}
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Transcription failed: {exc}") from exc
