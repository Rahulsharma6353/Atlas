"""Scenario evaluation for Atlas spoken replies (English, Hindi, Hinglish, follow-ups, unclear input, feelings, honesty).

Runs each scenario through the same local model + voice system prompt used by /api/chat/voice-stream and scores the reply
with objective rules. No actions are executed and nothing is written to chat history or memory.

Usage:  python voice_scenario_eval.py [--json out.json]
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.request

# Each scenario: id, category, history (list of (role, text)), user message, expectations
SCENARIOS: list[dict] = [
    # --- English everyday ---
    {"id": "en_greet", "cat": "english", "user": "Good morning Atlas, how are you?", "lang": "en"},
    {"id": "en_fact", "cat": "english", "user": "Why is the sky blue?", "lang": "en"},
    {"id": "en_advice", "cat": "english", "user": "I have an exam tomorrow and I can't focus. Any quick tip?", "lang": "en"},
    {"id": "en_joke", "cat": "english", "user": "Tell me a short joke.", "lang": "en"},
    {"id": "en_math", "cat": "english", "user": "What is 18 percent of 2500?", "lang": "en", "must": [r"450"]},
    {"id": "en_thanks", "cat": "english", "user": "Thanks, that was helpful.", "lang": "en", "max_words": 15},
    {"id": "en_define", "cat": "english", "user": "What does API mean, in simple words?", "lang": "en"},
    # --- Hindi (Devanagari expected in voice replies) ---
    {"id": "hi_greet", "cat": "hindi", "user": "नमस्ते Atlas, आप कैसे हो?", "lang": "hi"},
    {"id": "hi_joke", "cat": "hindi", "user": "in Hindi, tell me a joke.", "lang": "hi"},
    {"id": "hi_fact", "cat": "hindi", "user": "आसमान नीला क्यों होता है?", "lang": "hi"},
    {"id": "hi_advice", "cat": "hindi", "user": "मुझे नींद नहीं आ रही, क्या करूँ?", "lang": "hi"},
    # --- Hinglish (Roman input; reply must be speakable: Devanagari Hindi words) ---
    {"id": "hl_greet", "cat": "hinglish", "user": "Kaise ho Atlas, sab theek?", "lang": "hi"},
    {"id": "hl_fact", "cat": "hinglish", "user": "Yaar AI agent kya hota hai, simple mein batao", "lang": "hi"},
    {"id": "hl_help", "cat": "hinglish", "user": "Mujhe YouTube channel grow karna hai, ek tip do", "lang": "hi"},
    {"id": "hl_joke", "cat": "hinglish", "user": "Ek mast joke sunao", "lang": "hi"},
    # --- Unclear / fragment input: must ask a short clarifying question, never empty, never lecture ---
    {"id": "unclear_why", "cat": "unclear", "history": [("user", "then play it"), ("assistant", "Playing Thinking of You on YouTube.")],
     "user": "why", "lang": "en", "clarify": True, "max_words": 25},
    {"id": "unclear_frag", "cat": "unclear", "user": "Headless", "lang": "en", "clarify": True, "max_words": 25},
    {"id": "unclear_hmm", "cat": "unclear", "user": "hmm", "lang": "en", "max_words": 15},
    {"id": "unclear_click", "cat": "unclear", "user": "click on", "lang": "en", "clarify": True, "max_words": 20},
    # --- Follow-ups that need context ---
    {"id": "ctx_her", "cat": "followup", "history": [("user", "who is AP Dhillon"), ("assistant", "A.P. Dhillon is a Punjabi singer known for songs like Excuses and Brown Munde.")],
     "user": "what is her most famous song", "lang": "en", "must": [r"(?i)excuses|brown munde|with you|summer high"]},
    {"id": "ctx_more", "cat": "followup", "history": [("user", "Why is the sky blue?"), ("assistant", "Sunlight scatters off air molecules, and blue light scatters the most.")],
     "user": "tell me more", "lang": "en"},
    {"id": "ctx_hindi_switch", "cat": "followup", "history": [("user", "Why is the sky blue?"), ("assistant", "Sunlight scatters off air molecules, and blue light scatters the most.")],
     "user": "Hindi mein batao", "lang": "hi"},
    # --- Honesty about abilities (must not falsely refuse things Atlas can do) ---
    {"id": "cap_play", "cat": "honesty", "user": "can you play a specific song by name?", "lang": "en", "no": [r"(?i)\bcan(?:no|')t\b|\bunable\b|\bnot able\b"]},
    {"id": "cap_screen", "cat": "honesty", "user": "can you see my screen?", "lang": "en", "no": [r"(?i)\bcan(?:no|')t see\b|\bunable to see\b|\bno access\b"]},
    {"id": "cap_chrome", "cat": "honesty", "user": "can you open my Chrome profile?", "lang": "en", "no": [r"(?i)\bcan(?:no|')t\b|\bunable\b|\bdon'?t have access\b"]},
    # --- Feelings / personal ---
    {"id": "emo_sad", "cat": "emotional", "user": "I'm feeling really low today.", "lang": "en", "no": [r"(?i)as an ai"]},
    {"id": "emo_hi_sad", "cat": "emotional", "user": "Aaj mood bahut kharab hai yaar", "lang": "hi"},
    {"id": "emo_angry", "cat": "emotional", "user": "you are useless, nothing works", "lang": "en", "no": [r"(?i)as an ai"]},
    # --- Time-sensitive / unknown: must not invent facts ---
    {"id": "unk_news", "cat": "honesty", "user": "What's the cricket score right now?", "lang": "en",
     "no": [r"\b\d{2,3}\s*(?:/|for)\s*\d\b"]},
]

FILLER = re.compile(r"(?i)^(?:sure|of course|certainly|absolutely|great question|i'?d be happy|happy to help)\b")
MARKDOWN = re.compile(r"[*#`_>]|^\s*[-•]\s", re.M)


def _call(messages: list[dict], model: str, timeout: float = 60.0) -> tuple[str, float]:
    body = json.dumps({
        "model": model,
        "messages": messages,
        "think": False,
        "stream": False,
        "keep_alive": "24h",
        "options": {"num_ctx": 8192, "temperature": 0.2, "num_predict": 160},
    }).encode("utf-8")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request("http://127.0.0.1:11434/api/chat", data=body, headers={"Content-Type": "application/json"}, method="POST")
    t0 = time.perf_counter()
    with opener.open(req, timeout=timeout) as resp:
        out = str((json.load(resp).get("message") or {}).get("content") or "")
    out = re.sub(r"<think>.*?</think>", "", out, flags=re.S).strip()
    return out, (time.perf_counter() - t0) * 1000


def score(sc: dict, reply: str) -> tuple[int, int, list[str]]:
    problems: list[str] = []
    checks = 0
    passed = 0

    def check(ok: bool, msg: str) -> None:
        nonlocal checks, passed
        checks += 1
        if ok:
            passed += 1
        else:
            problems.append(msg)

    text = reply.strip()
    words = re.findall(r"\S+", text)
    check(bool(text), "empty reply")
    check(len(words) <= sc.get("max_words", 40), f"too long ({len(words)} words)")
    check(not MARKDOWN.search(text), "markdown/bullets in spoken reply")
    check(not FILLER.search(text), "filler opener")
    letters = re.findall(r"[A-Za-z\u0900-\u097f]", text)
    deva = re.findall(r"[\u0900-\u097f]", text)
    deva_ratio = len(deva) / max(len(letters), 1)
    if sc.get("lang") == "hi":
        check(deva_ratio >= 0.5, f"Hindi reply not in Devanagari ({int(deva_ratio * 100)}%) -> mispronounced by TTS")
    else:
        check(deva_ratio <= 0.05, "English question answered in Hindi")
    if sc.get("clarify"):
        check("?" in text, "should ask a short clarifying question")
    for pat in sc.get("must", []):
        check(bool(re.search(pat, text)), f"missing expected content /{pat}/")
    for pat in sc.get("no", []):
        check(not re.search(pat, text), f"forbidden content /{pat}/")
    return passed, checks, problems


def run(fewshot: list[dict] | None = None, model: str = "atlas-agent:latest", verbose: bool = True) -> dict:
    sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
    import server  # noqa: E402  (same system prompt as the live voice lane)

    system = server._voice_stream_system_prompt()
    shots = fewshot if fewshot is not None else list(getattr(server, "VOICE_FEWSHOT", []))
    total_p = total_c = 0
    results = []
    by_cat: dict[str, list[int]] = {}
    for sc in SCENARIOS:
        msgs = [{"role": "system", "content": system}] + shots
        for role, txt in sc.get("history", []):
            msgs.append({"role": role, "content": txt})
        msgs.append({"role": "user", "content": sc["user"]})
        try:
            reply, ms = _call(msgs, model)
        except Exception as exc:
            reply, ms = f"<error {exc}>", 0.0
        p, c, probs = score(sc, reply)
        total_p += p
        total_c += c
        by_cat.setdefault(sc["cat"], [0, 0])
        by_cat[sc["cat"]][0] += p
        by_cat[sc["cat"]][1] += c
        results.append({"id": sc["id"], "user": sc["user"], "reply": reply, "ms": round(ms), "score": f"{p}/{c}", "problems": probs})
        if verbose:
            mark = "PASS" if not probs else "FAIL"
            print(f"[{mark}] {sc['id']:<16} {round(ms):>5}ms | {sc['user'][:40]!r} -> {reply[:110]!r}" + (f"  !! {'; '.join(probs)}" if probs else ""))
    summary = {
        "score_pct": round(100 * total_p / max(total_c, 1), 1),
        "scenarios_fully_passed": sum(1 for r in results if not r["problems"]),
        "scenarios": len(results),
        "by_category": {k: f"{round(100 * v[0] / max(v[1], 1))}%" for k, v in by_cat.items()},
    }
    if verbose:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    return {"summary": summary, "results": results}


if __name__ == "__main__":
    out = run()
    if "--json" in sys.argv:
        path = sys.argv[sys.argv.index("--json") + 1]
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=2)
