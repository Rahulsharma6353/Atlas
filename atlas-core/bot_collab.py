"""Autonomous bot-to-bot chat, self-created groups, and browser information verification."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import re
import threading
import time
import urllib.parse
from typing import Any

import bot_computer
import web_research

HIGH_TRUST_TLDS = (".gov", ".edu", ".mil", ".ac.uk", ".gov.in", ".gov.uk", ".nic.in")
HIGH_TRUST_DOMAINS = {
    "wikipedia.org", "reuters.com", "apnews.com", "bbc.com", "bbc.co.uk", "nytimes.com",
    "theguardian.com", "nature.com", "science.org", "nih.gov", "who.int", "cdc.gov",
    "github.com", "python.org", "mozilla.org", "microsoft.com", "apple.com", "google.com",
    "openai.com", "anthropic.com", "x.ai", "snopes.com", "factcheck.org", "politifact.com",
    "arxiv.org", "ieee.org", "stackoverflow.com", "docs.python.org", "developer.mozilla.org",
}
SUSPICIOUS_TLDS = (".xyz", ".top", ".click", ".gq", ".tk", ".ml", ".cf", ".zip", ".mov", ".work", ".loan", ".buzz")
DEBUNK_WORDS = ("hoax", "scam", "fake", "false", "debunked", "phishing", "fraud", "misleading", "rumor", "not true", "unverified")
CONFIRM_WORDS = ("confirmed", "official", "verified", "announced", "legitimate", "published", "authentic", "true")
BRAND_TARGETS = ("google", "paypal", "apple", "microsoft", "amazon", "github", "netflix", "bank", "instagram", "facebook", "whatsapp", "openai", "grok")


def _extract_domain(url: str) -> str:
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def assess_url_trust(url: str) -> dict[str, Any]:
    """Deterministic domain/URL legitimacy analysis."""
    parsed = urllib.parse.urlparse(url)
    host = _extract_domain(url)
    score = 55
    signals: list[str] = []

    if parsed.scheme.lower() == "https":
        score += 10
        signals.append("Uses HTTPS encryption")
    else:
        score -= 22
        signals.append("Warning: Not using HTTPS")

    if not host:
        return {"domain": "", "score": 10, "tier": "suspicious", "signals": ["Invalid or missing hostname"]}

    if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", host):
        score -= 30
        signals.append("Warning: Raw IP address instead of domain name")
    if "xn--" in host:
        score -= 25
        signals.append("Warning: Punycode/IDN domain (possible homograph lookalike)")
    if host.count("-") >= 3 or len(host) > 45:
        score -= 15
        signals.append("Warning: Unusually long or hyphen-heavy hostname")

    if any(host.endswith(tld) for tld in HIGH_TRUST_TLDS) or any(host == d or host.endswith("." + d) for d in HIGH_TRUST_DOMAINS):
        score += 28
        signals.append(f"Recognized high-trust domain ({host})")
    elif any(host.endswith(tld) for tld in SUSPICIOUS_TLDS):
        score -= 22
        signals.append(f"Warning: High-risk/commonly abused TLD ({host})")

    # Lookalike brand impersonation check (e.g., paypal-login-verify.com)
    for brand in BRAND_TARGETS:
        if brand in host and not (host == f"{brand}.com" or host.endswith(f".{brand}.com") or host == f"{brand}.org" or host.endswith(f".{brand}.org")):
            if any(k in host for k in ("login", "verify", "secure", "account", "support", "free", "claim", "bonus", "update")):
                score -= 35
                signals.append(f"High risk: Possible '{brand}' lookalike/phishing domain")
                break

    score = max(0, min(100, score))
    tier = "high" if score >= 75 else "medium" if score >= 45 else "suspicious"
    return {"domain": host, "score": score, "tier": tier, "signals": signals}


def verify_information(target: str, *, bot_id: str = "atlas", data_dir: Path | None = None, open_in_computer: bool = True) -> dict[str, Any]:
    """Use browser/web research to gather independent sources and verify whether a claim or URL is legit."""
    raw = str(target or "").strip()
    if not raw:
        raise ValueError("Provide a claim, topic, or URL to verify")

    url_match = re.search(r"https?://[^\s<>\"']+", raw, re.I)
    is_url = bool(url_match) or (bool(re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}(?:/\S*)?", raw, re.I)) and " " not in raw)
    target_url = (url_match.group(0) if url_match else ("https://" + raw)) if is_url else ""

    mgr = bot_computer.manager(data_dir)
    signals: list[str] = []
    sources: list[dict[str, Any]] = []
    score = 50

    if target_url:
        trust = assess_url_trust(target_url)
        score = trust["score"]
        signals.extend(trust["signals"])
        page_text = web_research.fetch_page_text(target_url, timeout=9, max_chars=3500)
        if page_text and not page_text.startswith("(Could not load"):
            signals.append(f"Live page reachable ({len(page_text)} chars extracted)")
        else:
            score -= 10
            signals.append("Page could not be loaded cleanly")
        if open_in_computer:
            try:
                mgr.run_action(bot_id, {"action": "navigate", "url": target_url})
            except Exception:
                pass
        search_query = f'"{trust["domain"]}" legit OR scam OR review OR official'
    else:
        search_query = raw

    results = web_research.search_duckduckgo(search_query, max_results=5)
    valid_results = [r for r in results if r.get("url") and r.get("title") != "Search Error"]

    unique_domains = set()
    high_trust_hits = 0
    debunk_hits = 0
    confirm_hits = 0

    for item in valid_results[:5]:
        dom = _extract_domain(item["url"])
        t_info = assess_url_trust(item["url"])
        if dom:
            unique_domains.add(dom)
        if t_info["tier"] == "high":
            high_trust_hits += 1
        blob = (item.get("title", "") + " " + item.get("snippet", "")).lower()
        if any(w in blob for w in DEBUNK_WORDS):
            debunk_hits += 1
        if any(w in blob for w in CONFIRM_WORDS):
            confirm_hits += 1
        sources.append({
            "title": item.get("title", dom or item["url"])[:140],
            "url": item["url"],
            "domain": dom,
            "trust_tier": t_info["tier"],
            "snippet": item.get("snippet", "")[:260],
        })

    if not target_url and sources and open_in_computer:
        try:
            mgr.run_action(bot_id, {"action": "navigate", "url": sources[0]["url"]})
        except Exception:
            pass

    if not sources:
        signals.append("No external search results returned during this check (evaluated direct URL/TLS signals)")
        if not target_url:
            score = min(score, 45)
    else:
        signals.append(f"Cross-checked {len(sources)} sources across {len(unique_domains)} independent domains")
        if high_trust_hits >= 2:
            score += 20
            signals.append(f"Backed by {high_trust_hits} high-trust authoritative sources")
        elif high_trust_hits == 1:
            score += 10
            signals.append("1 high-trust source found")
        if debunk_hits >= 2 and debunk_hits > confirm_hits:
            score -= 28
            signals.append(f"Caution: {debunk_hits} sources flag scam/hoax/false indicators")
        elif debunk_hits == 1 and high_trust_hits == 0:
            score -= 14
            signals.append("1 source mentions possible scam/unverified warning")
        elif confirm_hits >= 2:
            score += 10
            signals.append(f"{confirm_hits} sources contain corroborating confirmation language")

    score = max(0, min(100, score))
    if score >= 70:
        verdict = "LEGIT / VERIFIED"
    elif score >= 45:
        verdict = "UNVERIFIED / MIXED"
    else:
        verdict = "SUSPICIOUS / LIKELY FALSE"

    lines = [
        f"### Verification Verdict: **{verdict}** ({score}% confidence)",
        f"**Target:** {target_url or raw}",
        "",
        "**Trust & Evidence Signals:**",
        *[f"- {s}" for s in signals],
    ]
    if sources:
        lines.append("")
        lines.append("**Cross-Checked Browser Sources:**")
        for idx, s in enumerate(sources, 1):
            lines.append(f"{idx}. [{s['title']}]({s['url']}) *({s['domain']} · {s['trust_tier']} trust)* — {s['snippet']}")

    report_md = "\n".join(lines)
    try:
        safe_slug = re.sub(r"[^a-z0-9]+", "-", (target_url or raw).lower()).strip("-")[:32] or "check"
        mgr.write_file(bot_id, f"verify-{safe_slug}.md", report_md)
    except Exception:
        pass

    return {
        "ok": True,
        "verdict": verdict,
        "score": score,
        "target": target_url or raw,
        "signals": signals,
        "sources": sources,
        "report": report_md,
    }


def _ask_single_bot(bot_api, bot_id: str, prompt_msg: str, prior_turns: list[tuple[str, str]]) -> str:
    with bot_api.coordinator.lock:
        context = {
            "catalog_revision": bot_api.store.catalog_revision,
            "catalog_bots": deepcopy(bot_api.store.catalog_bots),
            "provider_snapshot": bot_api.runtime.provider_snapshot(),
            "cancel": threading.Event(),
            "deadline": time.monotonic() + 60,
        }
    try:
        decision = bot_api.core.prepare(bot_id, prompt_msg, prior_turns[-6:], context)
        plan = decision.plan or {"kind": "reply", "answer": ""}
        ans = str(plan.get("answer") or "").strip()
        return ans or f"({bot_id} reviewed the topic.)"
    except Exception as exc:
        return f"[{bot_id}] {exc}"


def bot_to_bot_chat(bot_api, from_bot: str, to_bot: str, topic: str) -> dict[str, Any]:
    """Direct peer chat from one bot to another using the recipient's own separate memory."""
    if from_bot not in bot_api.bots or to_bot not in bot_api.bots:
        raise ValueError("Both bots must be registered agents")
    from_name = bot_api.bots[from_bot].name
    to_name = bot_api.bots[to_bot].name
    prompt = (
        f"[Direct peer message from {from_name} ({from_bot}) to {to_name} ({to_bot})]\n"
        f"{topic}\n"
        f"Reply concisely from your own role and private memory."
    )
    reply = _ask_single_bot(bot_api, to_bot, prompt, [("user", prompt)])
    return {
        "ok": True,
        "from_bot": from_bot,
        "to_bot": to_bot,
        "reply": reply,
        "answer": f"**{from_name} → {to_name}:** {topic}\n\n**{to_name}:** {reply}",
    }


def autonomous_group_session(
    bot_api,
    lead_bot: str,
    topic: str,
    *,
    peer_bots: list[str] | None = None,
    verify_web: bool = True,
    rounds: int = 1,
) -> dict[str, Any]:
    """Let a bot automatically create a Group Chat, run browser verification, and debate with peers."""
    if lead_bot not in bot_api.bots:
        lead_bot = "atlas"
    all_ids = list(bot_api.bots.keys())
    selected = [lead_bot]
    for bid in (peer_bots or []):
        if bid in bot_api.bots and bid not in selected:
            selected.append(bid)
    for bid in all_ids:
        if len(selected) >= 3:
            break
        if bid not in selected:
            selected.append(bid)
    if len(selected) < 2:
        raise ValueError("Create at least one additional bot so bots can form a group")

    room_name = ("Verify: " if verify_web else "Team: ") + re.sub(r"\s+", " ", topic).strip()[:44]
    created = bot_api.create_room({"name": room_name, "bots": selected[:4]})
    room_id = created["room"]["id"]

    verification = None
    if verify_web:
        try:
            verification = verify_information(topic, bot_id=lead_bot, data_dir=bot_api.runtime.DATA, open_in_computer=True)
        except Exception as exc:
            verification = {"verdict": "UNVERIFIED", "score": 0, "report": f"Web verification error: {exc}", "sources": []}

    now = int(time.time())
    transcript: list[dict[str, Any]] = [
        {"id": f"m-{now}-lead", "sender": lead_bot, "text": f"Created autonomous group for: {topic}", "created_at": now}
    ]
    prior_turns: list[tuple[str, str]] = [("user", topic)]

    if verification:
        transcript.append({
            "id": f"m-{now + 1}-web",
            "sender": lead_bot,
            "text": verification["report"],
            "created_at": now + 1,
        })
        prior_turns.append(("assistant", verification["report"][:1200]))

    rounds = max(1, min(2, int(rounds or 1)))
    for r_idx in range(rounds):
        for bid in selected:
            if r_idx == 0 and bid == lead_bot and verification:
                continue
            recent_notes = "\n".join(f"{m['sender']}: {m['text'][:350]}" for m in transcript[-5:])
            prompt = (
                f"[Autonomous Bot Group '{room_name}' · Round {r_idx + 1}]\n"
                f"Topic: {topic}\n"
                f"Group discussion & browser evidence so far:\n{recent_notes}\n\n"
                f"As {bot_api.bots[bid].name}, critique the evidence, check if it is legit or suspicious, "
                f"and add your specialist point in 2–4 concise sentences."
            )
            ans = _ask_single_bot(bot_api, bid, prompt, prior_turns)
            msg = {"id": f"m-{int(time.time() * 1000)}-{bid}", "sender": bid, "text": ans, "created_at": int(time.time())}
            transcript.append(msg)
            prior_turns.append(("assistant", f"{bid}: {ans}"))

    # Persist autonomous discussion into the newly created room
    with bot_api.lock:
        rooms = bot_api._load_rooms()
        room = next((r for r in rooms if r.get("id") == room_id), None)
        if room is not None:
            room.setdefault("messages", []).extend(transcript)
            room["auto_created_by"] = lead_bot
            bot_api._save_rooms(rooms)

    summary_lines = [
        f"Created bot group **{room_name}** with **{', '.join(bot_api.bots[b].name for b in selected)}**.",
    ]
    if verification:
        summary_lines.append(f"Browser Verification: **{verification['verdict']}** ({verification['score']}%)")
    summary_lines.append("")
    for m in transcript[1:]:
        who = bot_api.bots[m["sender"]].name if m["sender"] in bot_api.bots else m["sender"]
        summary_lines.append(f"**{who}:** {m['text'][:600]}")

    return {
        "ok": True,
        "room": room,
        "room_id": room_id,
        "participants": selected,
        "verification": verification,
        "messages": transcript,
        "answer": "\n\n".join(summary_lines),
        "open_computer": bool(verification),
        "refresh_rooms": True,
    }


def handle_collab_command(bot_api, bot_id: str, message: str) -> dict[str, Any] | None:
    """Detect natural-language verification, bot-to-bot chat, and self-organized group commands."""
    text = str(message or "").strip()
    if not text:
        return None

    # 1. Autonomous group creation + optional web verification
    m_grp = re.match(
        r"^(?:make|create|form|start)\s+(?:a\s+)?(?:bot\s+)?(?:group|team|room)(?:\s+with\s+([a-z0-9,\s-]+?))?\s+(?:to|about|for|on)\s+(.+)$",
        text,
        re.I,
    ) or re.match(
        r"^(?:discuss|debate|brainstorm)\s+(?:with\s+(?:other\s+bots|the\s+team|all\s+bots))\s*(?:about|on|:)?\s*(.+)$",
        text,
        re.I,
    )
    if m_grp:
        if len(m_grp.groups()) == 2:
            raw_peers, topic = (m_grp.group(1) or ""), m_grp.group(2).strip()
        else:
            raw_peers, topic = "", m_grp.group(1).strip()
        peers = []
        if raw_peers:
            low_p = raw_peers.lower()
            for bid, bdef in bot_api.bots.items():
                if bid in low_p or bdef.name.lower() in low_p:
                    peers.append(bid)
        wants_verify = bool(re.search(r"\b(verify|legit|fact|check|scam|fake|research|true|real|source|browser)\b", topic, re.I))
        return autonomous_group_session(bot_api, bot_id, topic, peer_bots=peers, verify_web=wants_verify)

    # 2. Direct bot-to-bot peer question ("ask AXL about ...", "chat with Grok about ...")
    m_peer = re.match(r"^(?:ask|message|chat\s+with|consult|ping)\s+([a-z0-9_-]+)\s+(?:about|to|on|:)?\s*(.+)$", text, re.I)
    if m_peer:
        target_name = m_peer.group(1).strip().lower()
        topic = m_peer.group(2).strip()
        peer_id = next((bid for bid, bdef in bot_api.bots.items() if bid == target_name or bdef.name.lower() == target_name), None)
        if peer_id and peer_id != bot_id:
            return bot_to_bot_chat(bot_api, bot_id, peer_id, topic)

    # 3. Direct browser fact-check / legitimacy verification
    m_ver = (
        re.match(r"^(?:verify|fact[\s-]*check|check\s+if)\s+(.+?)(?:\s+is\s+(?:legit|real|true|fake|scam|legitimate|safe))?\??$", text, re.I)
        or re.match(r"^is\s+(.+?)\s+(?:legit|legitimate|real|true|fake|a\s+scam|scam|trustworthy|safe)\??$", text, re.I)
    )
    if m_ver:
        claim = m_ver.group(1).strip()
        res = verify_information(claim, bot_id=bot_id, data_dir=bot_api.runtime.DATA, open_in_computer=True)
        return {
            "ok": True,
            "answer": res["report"],
            "verification": res,
            "open_computer": True,
        }

    return None
