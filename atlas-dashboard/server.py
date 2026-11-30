import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HOST = os.getenv("ATLAS_HOST", "127.0.0.1")
PORT = int(os.getenv("ATLAS_PORT", "4173"))
PROVIDER = os.getenv("ATLAS_PROVIDER", "openai-codex")
MODEL = os.getenv("ATLAS_MODEL", "gpt-5.6-sol")
HERMES_HOME = Path(os.getenv("HERMES_HOME", str(Path.home() / "AppData" / "Local" / "hermes")))
STATE_DB = Path(os.getenv("ATLAS_STATE_DB", str(HERMES_HOME / "state.db")))
SHARED_SESSION_ID = os.getenv("ATLAS_SESSION_ID", "atlas_dashboard_voice")
MEMORY_MIRROR = ROOT / "data" / "chat-memory.json"
CHAT_LOCK = threading.Lock()
MIRROR_LOCK = threading.Lock()
CHAT_TIMEOUT_SECONDS = int(os.getenv("ATLAS_CHAT_TIMEOUT", "90"))
ATLAS_MAX_TURNS = int(os.getenv("ATLAS_MAX_TURNS", "12"))
ATLAS_TOOLSETS = os.getenv(
    "ATLAS_TOOLSETS",
    "terminal,file,code_execution,computer_use,session_search,memory",
)
ELEVENLABS_BASE_URL = "https://api.elevenlabs.io/v1"
ELEVENLABS_VOICE_ID = os.getenv("ATLAS_VOICE_ID", "2zRM7PkgwBPiau2jvVXc")
ELEVENLABS_TTS_MODEL = "eleven_v3"
ELEVENLABS_STT_MODEL = "scribe_v2"
SYSTEM_PROMPT = (
    "You are Atlas, a capable AI assistant connected through the user's authenticated "
    "ChatGPT/Codex subscription. Answer directly, accurately, and clearly. Match the "
    "user's language unless they request another language."
)
DASHBOARD_SYSTEM_PROMPT = (
    "You are Atlas, the user's local voice and task assistant. Respond only to the current "
    "request: do not repeat, quote, paraphrase, or narrate what the user said. Give the answer "
    "or perform the requested task with available tools, then report only the useful result. "
    "Keep ordinary spoken replies brief and natural. Do not read code, logs, markdown syntax, "
    "tables, or long background text aloud unless the user explicitly asks for them. If a task "
    "is blocked, state the blocker and required action briefly. Match the user's language."
)


def synthesize_elevenlabs(
    text,
    *,
    api_key,
    voice_id=ELEVENLABS_VOICE_ID,
    opener=urllib.request.urlopen,
):
    payload = json.dumps({"text": text, "model_id": ELEVENLABS_TTS_MODEL}).encode("utf-8")
    url = (
        f"{ELEVENLABS_BASE_URL}/text-to-speech/{urllib.parse.quote(voice_id, safe='')}"
        "?output_format=mp3_44100_128"
    )
    request = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Accept": "audio/mpeg",
            "Content-Type": "application/json",
            "xi-api-key": api_key,
        },
        method="POST",
    )
    with opener(request, timeout=120) as response:
        return response.read()


def transcribe_elevenlabs(
    audio,
    content_type,
    *,
    api_key,
    opener=urllib.request.urlopen,
):
    media_type = (content_type or "audio/webm").split(";", 1)[0].strip().lower()
    extensions = {
        "audio/mp4": "m4a",
        "audio/mpeg": "mp3",
        "audio/ogg": "ogg",
        "audio/wav": "wav",
        "audio/webm": "webm",
    }
    filename = f"recording.{extensions.get(media_type, 'webm')}"
    boundary = f"atlas-{uuid.uuid4().hex}"
    chunks = []

    def field(name, value):
        chunks.extend([
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode(),
            str(value).encode(),
            b"\r\n",
        ])

    field("model_id", ELEVENLABS_STT_MODEL)
    field("tag_audio_events", "false")
    field("diarize", "false")
    chunks.extend([
        f"--{boundary}\r\n".encode(),
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'.encode(),
        f"Content-Type: {media_type}\r\n\r\n".encode(),
        audio,
        b"\r\n",
        f"--{boundary}--\r\n".encode(),
    ])
    request = urllib.request.Request(
        f"{ELEVENLABS_BASE_URL}/speech-to-text",
        data=b"".join(chunks),
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "xi-api-key": api_key,
        },
        method="POST",
    )
    with opener(request, timeout=120) as response:
        result = json.loads(response.read())
    transcript = str(result.get("text") or "").strip()
    if not transcript:
        raise RuntimeError("ElevenLabs returned an empty transcript")
    return transcript


def transcribe_local(audio, content_type):
    media_type = (content_type or "audio/webm").split(";", 1)[0].strip().lower()
    extensions = {
        "audio/mp4": ".m4a",
        "audio/mpeg": ".mp3",
        "audio/ogg": ".ogg",
        "audio/wav": ".wav",
        "audio/webm": ".webm",
    }
    path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=extensions.get(media_type, ".webm"), delete=False) as handle:
            handle.write(audio)
            path = handle.name
        from tools.transcription_tools import transcribe_audio_local_fallback

        result = transcribe_audio_local_fallback(path)
        if not result.get("success"):
            raise RuntimeError(result.get("error") or "Local transcription failed")
        transcript = str(result.get("transcript") or "").strip()
        if not transcript:
            raise RuntimeError("Local transcription returned no speech")
        return transcript
    finally:
        if path:
            try:
                os.unlink(path)
            except OSError:
                pass


def transcribe_dashboard_audio(audio, content_type, *, api_key):
    try:
        return transcribe_elevenlabs(audio, content_type, api_key=api_key)
    except urllib.error.HTTPError as exc:
        if exc.code not in {401, 403}:
            raise
        return transcribe_local(audio, content_type)


def resolve_elevenlabs_key():
    key = (os.getenv("ELEVENLABS_API_KEY") or "").strip()
    if not key:
        try:
            from hermes_cli.config import load_env

            key = (load_env().get("ELEVENLABS_API_KEY") or "").strip()
        except (ImportError, OSError):
            pass
    if not key:
        raise RuntimeError("ELEVENLABS_API_KEY is not configured")
    return key


def validate_chat_payload(payload):
    if not isinstance(payload, dict):
        raise ValueError("request body must be a JSON object")
    message = payload.get("message", "")
    if not isinstance(message, str) or not message.strip():
        raise ValueError("message must be a non-empty string")
    history = payload.get("history", [])
    if not isinstance(history, list):
        raise ValueError("history must be an array")
    clean_history = []
    for item in history[-20:]:
        if not isinstance(item, dict):
            continue
        role, content = item.get("role"), item.get("content")
        if role in {"user", "assistant"} and isinstance(content, str) and content.strip():
            clean_history.append({"role": role, "content": content[:12000]})
    language = payload.get("language", "auto")
    if not isinstance(language, str):
        language = "auto"
    return {"message": message.strip()[:12000], "history": clean_history, "language": language[:40]}


def ensure_dashboard_session(db_path=STATE_DB, session_id=SHARED_SESSION_ID):
    path = Path(db_path)
    from hermes_state import SessionDB

    database = SessionDB(path)
    try:
        database.create_session(
            session_id,
            "atlas-dashboard",
            model=MODEL,
            model_config={
                "model": MODEL,
                "provider": PROVIDER,
                "api_mode": "codex_responses",
                "max_iterations": ATLAS_MAX_TURNS,
            },
            cwd=str(ROOT.parent),
        )
    finally:
        database.close()
    connection = sqlite3.connect(path, timeout=5)
    try:
        connection.execute(
            "UPDATE sessions SET title=COALESCE(title, 'Atlas Voice') WHERE id=?",
            (session_id,),
        )
        connection.commit()
    finally:
        connection.close()
    return session_id


def write_memory_mirror(snapshot, mirror_path=MEMORY_MIRROR):
    mirror = Path(mirror_path)
    mirror.parent.mkdir(parents=True, exist_ok=True)
    with MIRROR_LOCK:
        fd, temp_name = tempfile.mkstemp(
            dir=str(mirror.parent),
            prefix=f"{mirror.name}.",
            suffix=".tmp",
        )
        temp = Path(temp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(snapshot, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, mirror)
        finally:
            try:
                temp.unlink()
            except FileNotFoundError:
                pass


def load_shared_session(db_path=STATE_DB, session_id=SHARED_SESSION_ID):
    path = Path(db_path)
    if not path.exists():
        raise RuntimeError(f"Hermes state database not found: {path}")
    connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=5)
    connection.row_factory = sqlite3.Row
    try:
        session = connection.execute(
            "SELECT id,title,model,model_config,started_at FROM sessions WHERE id=?",
            (session_id,),
        ).fetchone()
        if not session:
            raise RuntimeError(f"Shared Hermes session not found: {session_id}")
        config = {}
        try:
            config = json.loads(session["model_config"] or "{}")
        except (TypeError, json.JSONDecodeError):
            pass
        rows = connection.execute(
            """SELECT id,role,content,timestamp FROM messages
               WHERE session_id=? AND role IN ('user','assistant')
                 AND length(trim(content))>0
                 AND (active=1 OR compacted=1)
                 AND (display_kind IS NULL OR display_kind!='hidden')
               ORDER BY id DESC LIMIT 40""",
            (session_id,),
        ).fetchall()
        messages = [
            {"id": row["id"], "role": row["role"], "content": row["content"], "timestamp": row["timestamp"]}
            for row in reversed(rows)
        ]
        snapshot = {
            "session_id": session["id"],
            "title": session["title"] or "Atlas",
            "model": config.get("model") or session["model"] or MODEL,
            "provider": config.get("provider") or PROVIDER,
            "messages": messages,
            "started_at": session["started_at"],
        }
    finally:
        connection.close()
    write_memory_mirror(snapshot)
    return snapshot


def ask_shared_session(message, language="auto"):
    prompt = message
    if language and language.lower() != "auto":
        prompt = f"Reply in {language}.\n\n{message}"
    command = [
        shutil.which("hermes") or "hermes",
        "chat",
        "-q", prompt,
        "-Q",
        "--resume", SHARED_SESSION_ID,
        "--no-restore-cwd",
        "--max-turns", str(ATLAS_MAX_TURNS),
        "--toolsets", ATLAS_TOOLSETS,
    ]
    child_env = os.environ.copy()
    child_env.pop("TERMINAL_CWD", None)
    child_env.pop("MESSAGING_CWD", None)
    child_env["HERMES_EPHEMERAL_SYSTEM_PROMPT"] = DASHBOARD_SYSTEM_PROMPT
    started = time.perf_counter()
    try:
        if not CHAT_LOCK.acquire(blocking=False):
            raise RuntimeError("Atlas is already handling a request")
        try:
            completed = subprocess.run(
                command,
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=CHAT_TIMEOUT_SECONDS,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                env=child_env,
            )
        finally:
            CHAT_LOCK.release()
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Shared Hermes chat request timed out") from exc
    except OSError as exc:
        raise RuntimeError(f"Could not start Hermes: {exc}") from exc
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "unknown Hermes error").strip()
        raise RuntimeError(detail[-2000:])
    output = completed.stdout.strip()
    lines = output.splitlines()
    markers = [index for index, line in enumerate(lines) if line.strip().startswith("session_id:")]
    answer = "\n".join(lines[markers[-1] + 1:]).strip() if markers else output
    if not answer:
        raise RuntimeError("Hermes returned an empty response")
    try:
        snapshot = load_shared_session()
    except RuntimeError:
        snapshot = {"model": MODEL, "provider": PROVIDER}
    return {
        "answer": answer,
        "model": snapshot["model"],
        "provider": snapshot["provider"],
        "elapsed_ms": round((time.perf_counter() - started) * 1000),
        "session_id": SHARED_SESSION_ID,
    }


def ask_chatgpt(message, history, language="auto"):
    language_rule = ""
    if language and language.lower() != "auto":
        language_rule = f"\nReply in {language}."
    transcript = []
    for item in history[-12:]:
        speaker = "User" if item["role"] == "user" else "Atlas"
        transcript.append(f"{speaker}: {item['content']}")
    prior = "\n".join(transcript)
    prompt = f"{SYSTEM_PROMPT}{language_rule}\n"
    if prior:
        prompt += f"\nConversation so far:\n{prior}\n"
    prompt += f"\nUser: {message}\nAtlas:"
    command = [
        shutil.which("hermes") or "hermes",
        "-z", prompt,
        "--provider", PROVIDER,
        "-m", MODEL,
        "--ignore-rules",
        "-t", "",
    ]
    started = time.perf_counter()
    try:
        completed = subprocess.run(
            command,
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=300,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("ChatGPT request timed out") from exc
    except OSError as exc:
        raise RuntimeError(f"Could not start Hermes: {exc}") from exc
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "unknown Hermes error").strip()
        raise RuntimeError(detail[-2000:])
    answer = completed.stdout.strip()
    if not answer:
        raise RuntimeError("ChatGPT returned an empty response")
    return {
        "answer": answer,
        "model": MODEL,
        "provider": PROVIDER,
        "tokens": 0,
        "tokens_per_second": 0,
        "first_token_ms": 0,
        "elapsed_ms": round((time.perf_counter() - started) * 1000),
    }


def chatgpt_health():
    try:
        snapshot = load_shared_session()
        return {"ok": True, "model": snapshot["model"], "provider": snapshot["provider"], "model_ready": True, "session_id": snapshot["session_id"]}
    except Exception as exc:
        return {"ok": False, "model": MODEL, "provider": PROVIDER, "model_ready": False, "error": str(exc)}


class AtlasHandler(SimpleHTTPRequestHandler):
    server_version = "AtlasServer/1.0"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def send_json(self, status, payload):
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(encoded)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            return

    def send_binary(self, status, payload, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            return

    def do_GET(self):
        if self.path == "/api/health":
            self.send_json(200, chatgpt_health())
            return
        if self.path == "/api/history":
            try:
                self.send_json(200, load_shared_session())
            except RuntimeError as exc:
                self.send_json(503, {"error": str(exc)})
            return
        super().do_GET()

    def do_POST(self):
        if self.path == "/api/stt":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                content_type = self.headers.get("Content-Type", "audio/webm")
                if length <= 0 or length > 25_000_000:
                    raise ValueError("invalid audio size")
                if not content_type.lower().startswith("audio/"):
                    raise ValueError("audio content type required")
                audio = self.rfile.read(length)
                transcript = transcribe_dashboard_audio(
                    audio,
                    content_type,
                    api_key=resolve_elevenlabs_key(),
                )
                self.send_json(200, {"transcript": transcript})
            except ValueError as exc:
                self.send_json(400, {"error": str(exc)})
            except Exception as exc:
                self.send_json(503, {"error": f"Transcription failed: {exc}"})
            return
        if self.path == "/api/tts":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > 100_000:
                    raise ValueError("invalid request size")
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                text = payload.get("text", "") if isinstance(payload, dict) else ""
                if not isinstance(text, str) or not text.strip():
                    raise ValueError("text must be a non-empty string")
                audio = synthesize_elevenlabs(text.strip()[:12000], api_key=resolve_elevenlabs_key())
                self.send_binary(200, audio, "audio/mpeg")
            except (ValueError, json.JSONDecodeError) as exc:
                self.send_json(400, {"error": str(exc)})
            except Exception as exc:
                self.send_json(503, {"error": f"Voice synthesis failed: {exc}"})
            return
        if self.path != "/api/chat":
            self.send_json(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 100_000:
                raise ValueError("invalid request size")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            clean = validate_chat_payload(payload)
            self.send_json(200, ask_shared_session(clean["message"], clean["language"]))
        except (ValueError, json.JSONDecodeError) as exc:
            self.send_json(400, {"error": str(exc)})
        except RuntimeError as exc:
            self.send_json(503, {"error": str(exc)})
        except Exception as exc:
            self.send_json(500, {"error": f"Server error: {exc}"})

    def log_message(self, fmt, *args):
        print(f"[{self.log_date_time_string()}] {fmt % args}")


def main():
    ensure_dashboard_session()
    server = ThreadingHTTPServer((HOST, PORT), AtlasHandler)
    print(f"Atlas dashboard: http://{HOST}:{PORT}/")
    print(f"Provider: {PROVIDER} · model: {MODEL}")
    print(f"Shared session: {SHARED_SESSION_ID}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
