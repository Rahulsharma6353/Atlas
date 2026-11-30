"""Resolve real YouTube channel URLs via yt-dlp channel search and write channels.json.
Only saves a channel when the returned channel title matches the expected name."""
import json, re, subprocess, sys, time, urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
SEEDS = [
 # key, search query, expected channel title (normalized compare), topics, language
 ("hormozi", "Alex Hormozi", "Alex Hormozi", ["business", "mindset", "finance"], "en"),
 ("raj-shamani", "Raj Shamani", "Raj Shamani", ["business", "mindset", "creative"], "hi"),
 ("garyvee", "Gary Vaynerchuk", "GaryVee", ["business", "mindset", "creative"], "en"),
 ("naval", "Naval Ravikant", "Naval", ["mindset", "finance", "business"], "en"),
 ("ali-abdaal", "Ali Abdaal", "Ali Abdaal", ["skills", "mindset", "creative"], "en"),
 ("dan-koe", "Dan Koe", "Dan Koe", ["mindset", "creative", "business"], "en"),
 ("codie-sanchez", "Codie Sanchez", "Codie Sanchez", ["business", "finance"], "en"),
 ("graham-stephan", "Graham Stephan", "Graham Stephan", ["finance"], "en"),
 ("andrei-jikh", "Andrei Jikh", "Andrei Jikh", ["finance"], "en"),
 ("ankur-warikoo", "Ankur Warikoo", "Ankur Warikoo", ["business", "mindset", "finance", "skills"], "hi"),
 ("sandeep-maheshwari", "Sandeep Maheshwari", "Sandeep Maheshwari", ["mindset"], "hi"),
 ("vivek-bindra", "Vivek Bindra Bada Business", "Dr. Vivek Bindra: Motivational Speaker", ["business", "mindset"], "hi"),
 ("sharan-hegde", "Sharan Hegde", "Sharan Hegde", ["finance"], "en"),
 ("rachana-ranade", "CA Rachana Phadke Ranade", "CA Rachana Phadke Ranade", ["finance"], "hi"),
 ("pat-flynn", "Pat Flynn", "Pat Flynn", ["business", "creative"], "en"),
 ("ramit-sethi", "Ramit Sethi", "Ramit Sethi", ["finance", "mindset"], "en"),
 ("mark-manson", "Mark Manson", "Mark Manson", ["mindset"], "en"),
 ("simon-sinek", "Simon Sinek", "Simon Sinek", ["business", "mindset"], "en"),
 ("chris-williamson", "Chris Williamson Modern Wisdom", "Chris Williamson", ["mindset", "skills"], "en"),
 ("steven-bartlett", "The Diary Of A CEO", "The Diary Of A CEO", ["business", "mindset"], "en"),
 ("mrbeast", "MrBeast", "MrBeast", ["business", "creative"], "en"),
 ("justin-welsh", "Justin Welsh", "Justin Welsh", ["business", "creative"], "en"),
 ("y-combinator", "Y Combinator", "Y Combinator", ["business", "skills"], "en"),
 ("think-media", "Think Media", "Think Media", ["creative", "business"], "en"),
 ("thomas-frank", "Thomas Frank", "Thomas Frank", ["skills", "creative"], "en"),
]

def norm(s): return re.sub(r"[^a-z0-9]", "", s.lower())

def search(q):
    url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(q) + "&sp=EgIQAg%253D%253D"
    r = subprocess.run([sys.executable, "-m", "yt_dlp", "--flat-playlist", "-J", "--playlist-end", "8", url],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
    try: return json.loads(r.stdout).get("entries", [])
    except Exception: return []

def main():
    out, unresolved = [], []
    for key, q, expect, topics, lang in SEEDS:
        entries = search(q); pick = None
        for e in entries:   # exact normalized title match, highest subscribers wins
            if norm(e.get("title") or "") == norm(expect):
                if not pick or (e.get("channel_follower_count") or 0) > (pick.get("channel_follower_count") or 0): pick = e
        if pick:
            cid = pick.get("channel_id") or pick.get("id")
            out.append({"key": key, "name": pick["title"], "channel_id": cid,
                        "url": f"https://www.youtube.com/channel/{cid}/videos",
                        "subscribers": pick.get("channel_follower_count"),
                        "topics": topics, "language": lang, "verified": True})
            print("OK  ", key, "->", pick["title"], cid, pick.get("channel_follower_count"))
        else:
            unresolved.append(key)
            print("MISS", key, "candidates:", [(e.get("title"), e.get("channel_follower_count")) for e in entries[:4]])
        time.sleep(1.5)
    cfg = {"_note": "Channel URLs resolved via yt-dlp YouTube channel search; names verified. Edit/add freely.",
           "channels": out, "unresolved": unresolved}
    (HERE / "channels.json").write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    print(len(out), "resolved;", "unresolved:", unresolved)
main()

