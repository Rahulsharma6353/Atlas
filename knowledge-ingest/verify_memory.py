import sys, json, urllib.request
from pathlib import Path
sys.path.insert(0, r"D:\Atlas\atlas-core")
from secret_store import load
tok = load(Path(r"D:\Atlas\home\data\atlas-api-token.dpapi")).strip()
for q in ["Hormozi offer", "Saurabh Mukherjea loan trap", "private jet cost"]:
    req = urllib.request.Request("http://127.0.0.1:9120/api/memory/search", data=json.dumps({"query": q}).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "X-Atlas-Token": tok})
    notes = json.loads(urllib.request.urlopen(req, timeout=60).read())["notes"]
    print(q, "->", len(notes), "hits")
    for n in notes[:4]: print("   ", n["path"])
