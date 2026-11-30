"""Audit total videos on requested channels and generate a comprehensive status report."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ATLAS = HERE.parent
VAULT = ATLAS / "Obsidian" / "Vault" / "Atlas"
CHANNELS_FILE = HERE / "channels.json"
STATE_FILE = HERE / "state.json"

TARGET_KEYS = [
    "hormozi",
    "raj-shamani",
    "think-school",
    "dan-martell",
    "cleo-abram",
    "askvinh",
    "bbc-learning-english",
    "codie-sanchez",
    "conorcreates",
    "steven-bartlett",
    "sharan-hegde",
    "nitish-rajput",
    "dhruv-rathee",
    "daniel-schiffer",
    "hillier-smith",
    "film-riot",
    "cinecom"
]


def run_audit():
    with open(CHANNELS_FILE, encoding="utf-8") as f:
        channels_cfg = json.load(f)
    channels_map = {c["key"]: c for c in channels_cfg.get("channels", [])}

    state = {}
    if STATE_FILE.exists():
        with open(STATE_FILE, encoding="utf-8") as f:
            state = json.load(f).get("videos", {})

    print(f"Auditing {len(TARGET_KEYS)} target channels across YouTube...")
    audit_results = []

    for key in TARGET_KEYS:
        if key not in channels_map:
            print(f"Skipping {key} (not found in channels.json)")
            continue

        ch = channels_map[key]
        url = ch["url"]
        name = ch["name"]
        print(f"Fetching video list for: {name} ({key})...", end=" ", flush=True)

        try:
            # Flat extraction: fast, metadata only, no video downloads
            res = subprocess.run(
                [sys.executable, "-m", "yt_dlp", "--flat-playlist", "-J", url],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120
            )
            if res.returncode != 0 or not res.stdout.strip():
                print("FAILED to list videos")
                audit_results.append({
                    "key": key,
                    "name": name,
                    "subscribers": ch.get("subscribers", 0),
                    "total_videos": "Error/Protected",
                    "distilled": 0,
                    "pending": "Unknown",
                    "url": url
                })
                continue

            info = json.loads(res.stdout)
            entries = info.get("entries") or []
            valid_entries = [e for e in entries if e and e.get("id")]
            total_count = len(valid_entries)

            # Count how many of these videos are in state.json
            distilled_count = sum(1 for e in valid_entries if state.get(e["id"], {}).get("status") == "done")
            pending_count = total_count - distilled_count

            print(f"OK -> Total Uploads: {total_count} | Distilled: {distilled_count} | Pending: {pending_count}")

            audit_results.append({
                "key": key,
                "name": name,
                "subscribers": ch.get("subscribers", 0),
                "total_videos": total_count,
                "distilled": distilled_count,
                "pending": pending_count,
                "url": url,
                "topics": ch.get("topics", [])
            })
        except Exception as e:
            print(f"Exception: {e}")
            audit_results.append({
                "key": key,
                "name": name,
                "subscribers": ch.get("subscribers", 0),
                "total_videos": f"Error: {e}",
                "distilled": 0,
                "pending": "Error",
                "url": url
            })
        time.sleep(1)

    # Generate Markdown Report for Obsidian
    lines = [
        "# Atlas YouTube Channel Knowledge Audit",
        "",
        f"- **Audit Timestamp**: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- **Audited Channels**: {len(audit_results)}",
        "- **Ingest Goal**: Ingest and distill every actionable video across all target channels into Obsidian Knowledge notes + SQLite FTS5.",
        "",
        "| Creator / Channel | Subscribers | Total Videos | Distilled in Atlas | Pending Ingest | Focus Topics |",
        "|---|---|---|---|---|---|"
    ]

    total_all_videos = 0
    total_all_distilled = 0
    total_all_pending = 0

    for r in audit_results:
        subs_str = f"{r['subscribers']:,}" if isinstance(r['subscribers'], int) else str(r['subscribers'])
        tot = r['total_videos']
        dis = r['distilled']
        pen = r['pending']
        top_str = ", ".join(r.get("topics", []))
        lines.append(f"| **{r['name']}** | {subs_str} | {tot} | {dis} | {pen} | {top_str} |")
        if isinstance(tot, int): total_all_videos += tot
        if isinstance(dis, int): total_all_distilled += dis
        if isinstance(pen, int): total_all_pending += pen

    lines.extend([
        "",
        f"### Global Totals",
        f"- **Total Cataloged Videos**: {total_all_videos:,}",
        f"- **Already Distilled & Searchable in Atlas**: {total_all_distilled:,}",
        f"- **Pending Queue for Overnight Training**: {total_all_pending:,}",
        "",
        "## Next Steps & Autonomous Queue",
        "1. Prioritize core business & leverage channels (Alex Hormozi, Raj Shamani, Think School, Codie Sanchez).",
        "2. Ingest communication & executive speaking (Vinh Giang, The Diary Of A CEO).",
        "3. Ingest creative & high-end editing mechanics (Conor Creates, Daniel Schiffer, Hillier Smith, Film Riot, Cinecom).",
        "4. Auto-update Obsidian notes and SQLite FTS5 index continuously throughout the night."
    ])

    report_md = "\n".join(lines)
    report_file = VAULT / "Knowledge" / "Channel_Audit_Report.md"
    report_file.parent.mkdir(parents=True, exist_ok=True)
    report_file.write_text(report_md, encoding="utf-8")
    print(f"\nSaved audit report to {report_file}")

    # Also save JSON
    json_file = HERE / "audit_summary.json"
    json_file.write_text(json.dumps(audit_results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved JSON summary to {json_file}")


if __name__ == "__main__":
    run_audit()
