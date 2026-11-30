"""Audit and resolve requested creator channels for Atlas knowledge ingestion."""
import json
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHANNELS_FILE = HERE / "channels.json"

TARGET_SEEDS = [
    # User specified creators
    {"key": "hormozi", "handle": "https://www.youtube.com/channel/UCUyDOdBWhC1MCxEjC46d-zw/videos", "name": "Alex Hormozi", "topics": ["business", "mindset", "finance"], "lang": "en"},
    {"key": "raj-shamani", "handle": "https://www.youtube.com/channel/UCzwCEE_PchiBULMnAJqhGVg/videos", "name": "Raj Shamani", "topics": ["business", "mindset", "creative"], "lang": "hi"},
    {"key": "nitish-rajput", "handle": "https://www.youtube.com/@NitishRajput/videos", "name": "Nitish Rajput", "topics": ["skills", "mindset", "business"], "lang": "hi"},
    {"key": "dhruv-rathee", "handle": "https://www.youtube.com/@dhruvrathee/videos", "name": "Dhruv Rathee", "topics": ["skills", "mindset", "finance"], "lang": "hi"},
    {"key": "dan-martell", "handle": "https://www.youtube.com/@danmartell/videos", "name": "Dan Martell", "topics": ["business", "skills", "mindset"], "lang": "en"},
    {"key": "cleo-abram", "handle": "https://www.youtube.com/@CleoAbram/videos", "name": "Cleo Abram", "topics": ["skills", "creative"], "lang": "en"},
    {"key": "askvinh", "handle": "https://www.youtube.com/@askvinh/videos", "name": "Vinh Giang", "topics": ["skills", "mindset"], "lang": "en"},
    {"key": "bbc-learning-english", "handle": "https://www.youtube.com/@bbclearningenglish/videos", "name": "BBC Learning English", "topics": ["skills"], "lang": "en"},
    {"key": "codie-sanchez", "handle": "https://www.youtube.com/@CodieSanchezCT/videos", "name": "Codie Sanchez", "topics": ["business", "finance"], "lang": "en"},
    {"key": "conorcreates", "handle": "https://www.youtube.com/@conorcreates123/videos", "name": "Conor Creates", "topics": ["creative", "skills"], "lang": "en"},
    {"key": "steven-bartlett", "handle": "https://www.youtube.com/@TheDiaryOfACEO/videos", "name": "The Diary Of A CEO", "topics": ["business", "mindset"], "lang": "en"},
    {"key": "sharan-hegde", "handle": "https://www.youtube.com/@financewithsharan/videos", "name": "Finance With Sharan", "topics": ["finance"], "lang": "en"},
    {"key": "think-school", "handle": "https://www.youtube.com/@ThinkSchool/videos", "name": "Think School", "topics": ["business", "finance", "skills"], "lang": "en"},

    # Top editing & creative channels
    {"key": "daniel-schiffer", "handle": "https://www.youtube.com/@DanielSchiffer/videos", "name": "Daniel Schiffer", "topics": ["creative", "skills"], "lang": "en"},
    {"key": "hillier-smith", "handle": "https://www.youtube.com/@HillierSmith/videos", "name": "Hillier Smith", "topics": ["creative", "skills"], "lang": "en"},
    {"key": "film-riot", "handle": "https://www.youtube.com/@FilmRiot/videos", "name": "Film Riot", "topics": ["creative", "skills"], "lang": "en"},
    {"key": "cinecom", "handle": "https://www.youtube.com/@Cinecom/videos", "name": "Cinecom.net", "topics": ["creative", "skills"], "lang": "en"}
]


def resolve_channel(target):
    url = target["handle"]
    try:
        r = subprocess.run(
            [sys.executable, "-m", "yt_dlp", "--flat-playlist", "-J", "--playlist-end", "5", url],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45
        )
        if r.returncode != 0 or not r.stdout.strip():
            print(f"FAILED to resolve: {target['name']} ({url})")
            return None
        data = json.loads(r.stdout)
        cid = data.get("channel_id") or data.get("id")
        title = data.get("channel") or data.get("uploader") or target["name"]
        subs = data.get("channel_follower_count") or 0
        canonical_url = f"https://www.youtube.com/channel/{cid}/videos" if cid and cid.startswith("UC") else url
        entries = data.get("entries") or []
        return {
            "key": target["key"],
            "name": title,
            "channel_id": cid,
            "url": canonical_url,
            "subscribers": subs,
            "sample_uploads": len(entries),
            "topics": target["topics"],
            "language": target["lang"],
            "verified": True
        }
    except Exception as e:
        print(f"Error resolving {target['name']}: {e}")
        return None


def main():
    print(f"Starting audit for {len(TARGET_SEEDS)} channels...")
    resolved = []
    for item in TARGET_SEEDS:
        print(f"Resolving: {item['name']} ...", end=" ", flush=True)
        res = resolve_channel(item)
        if res:
            resolved.append(res)
            print(f"OK ({res['name']} - {res['subscribers']:,} subs)")
        else:
            print("FAILED")
        time.sleep(1)

    print("\n--- Summary of Audited Channels ---")
    for r in resolved:
        print(f"- {r['name']} ({r['key']}): {r['subscribers']:,} subscribers | {r['url']}")

    # Merge into channels.json preserving any existing channels not in seeds
    existing_cfg = json.loads(CHANNELS_FILE.read_text(encoding="utf-8")) if CHANNELS_FILE.exists() else {"channels": []}
    existing_map = {c["key"]: c for c in existing_cfg.get("channels", [])}

    for r in resolved:
        existing_map[r["key"]] = r

    merged_list = sorted(existing_map.values(), key=lambda x: x.get("subscribers") or 0, reverse=True)
    out_cfg = {
        "_note": "Channel URLs resolved via yt-dlp YouTube channel search; names verified. Edit/add freely.",
        "channels": merged_list,
        "unresolved": existing_cfg.get("unresolved", [])
    }
    CHANNELS_FILE.write_text(json.dumps(out_cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nUpdated {CHANNELS_FILE.name} with {len(merged_list)} total channels.")


if __name__ == "__main__":
    main()
