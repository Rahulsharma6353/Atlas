import json,subprocess,sys
cfg=json.load(open("channels.json",encoding="utf-8"))
for c in cfg["channels"]:
    r=subprocess.run([sys.executable,"-m","yt_dlp","--flat-playlist","-J","--playlist-end","2",c["url"]],capture_output=True,text=True,encoding="utf-8",errors="replace")
    try:
        d=json.loads(r.stdout); e=(d.get("entries") or [{}])[0]
        print(c["key"],"|",d.get("channel") or d.get("title"),"|",d.get("channel_follower_count"),"|",e.get("title"))
    except Exception as ex: print(c["key"],"ERR",r.stderr[-150:])
