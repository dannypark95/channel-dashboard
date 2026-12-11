"""Fetch public YouTube stats for the channels in channels.json.

Writes data/latest.json (current numbers, recent videos, latest comments) and
appends a snapshot to data/history.json. Standard library only.

Key: env YOUTUBE_API_KEY, or a .youtube_key file next to this script.
`python fetch.py --demo` writes made-up data instead, to preview the page.
"""
import json
import os
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).parent
DATA = ROOT / "data"
API = "https://www.googleapis.com/youtube/v3/"
DAY = 86400


def api_key():
    key = os.environ.get("YOUTUBE_API_KEY", "").strip()
    if not key and (ROOT / ".youtube_key").exists():
        key = (ROOT / ".youtube_key").read_text(encoding="utf-8").strip()
    if not key:
        sys.exit("No API key: set YOUTUBE_API_KEY or create .youtube_key")
    return key


def get(endpoint, key, **params):
    url = API + endpoint + "?" + urllib.parse.urlencode({**params, "key": key})
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            msg = json.loads(body)["error"]["message"]
        except Exception:
            msg = body[:200]
        raise RuntimeError(f"{endpoint}: HTTP {e.code}: {msg}") from None


def num(d, k):
    return int(d[k]) if k in d else None


def fetch_channel(handle, key):
    res = get("channels", key, part="snippet,statistics,contentDetails", forHandle=handle)
    if not res.get("items"):
        raise RuntimeError(f"channel {handle} not found")
    ch = res["items"][0]
    st = ch["statistics"]
    out = {
        "handle": handle,
        "id": ch["id"],
        "title": ch["snippet"]["title"],
        "thumb": ch["snippet"]["thumbnails"]["default"]["url"],
        "subs": None if st.get("hiddenSubscriberCount") else num(st, "subscriberCount"),
        "views": num(st, "viewCount"),
        "videos": num(st, "videoCount"),
        "recent": [],
        "comments": [],
    }

    uploads = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    ids, page = [], None
    try:
        while len(ids) < 200:
            extra = {"pageToken": page} if page else {}
            pl = get("playlistItems", key, part="contentDetails", playlistId=uploads, maxResults=50, **extra)
            ids += [i["contentDetails"]["videoId"] for i in pl.get("items", [])]
            page = pl.get("nextPageToken")
            if not page:
                break
    except RuntimeError:
        pass  # a channel with no uploads has no playlist yet
    for start in range(0, len(ids), 50):
        vids = get("videos", key, part="snippet,statistics", id=",".join(ids[start:start + 50]))
        for v in vids.get("items", []):
            s = v["statistics"]
            out["recent"].append({
                "id": v["id"],
                "title": v["snippet"]["title"],
                "published": v["snippet"]["publishedAt"],
                "views": num(s, "viewCount"),
                "likes": num(s, "likeCount"),
                "comments": num(s, "commentCount"),
            })

    try:
        th = get("commentThreads", key, part="snippet", allThreadsRelatedToChannelId=ch["id"],
                 order="time", maxResults=5, textFormat="plainText")
        for t in th.get("items", []):
            c = t["snippet"]["topLevelComment"]["snippet"]
            out["comments"].append({
                "author": c.get("authorDisplayName", ""),
                "text": c.get("textDisplay", ""),
                "published": c.get("publishedAt"),
                "videoId": t["snippet"].get("videoId"),
            })
    except RuntimeError:
        pass  # comments disabled or none yet
    return out


def thin(points, now):
    """Keep every snapshot for 7 days, hourly to 90 days, daily after that."""
    kept, seen = [], set()
    for p in points:
        age = now - p["t"]
        if age <= 7 * DAY:
            kept.append(p)
            continue
        bucket = p["t"] // 3600 if age <= 90 * DAY else p["t"] // DAY
        if bucket not in seen:
            seen.add(bucket)
            kept.append(p)
    return kept


def write(latest, points):
    DATA.mkdir(exist_ok=True)
    (DATA / "latest.json").write_text(json.dumps(latest, ensure_ascii=False, indent=1), encoding="utf-8")
    (DATA / "history.json").write_text(json.dumps({"points": points}, separators=(",", ":")), encoding="utf-8")


def demo(handles):
    random.seed(7)
    now = int(time.time())
    state = {h: [random.randint(5, 900), random.randint(2000, 90000), random.randint(3, 20)] for h in handles}
    rate = {h: random.uniform(2, 40) for h in handles}
    points = []
    for t in range(now - 10 * DAY, now + 1, 900):
        for h in handles:
            state[h][1] += int(random.expovariate(1 / rate[h]))
            if random.random() < 0.02:
                state[h][0] += 1
        points.append({"t": t, "c": {h: list(state[h]) for h in handles}})
    chans = []
    for i, h in enumerate(handles):
        s = state[h]
        iso = lambda ts: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))
        chans.append({
            "handle": h, "id": f"demo{i}", "title": f"Demo channel {i + 1}", "thumb": "",
            "subs": s[0], "views": s[1], "videos": s[2],
            "recent": [{"id": "", "title": f"Sample video {k + 1} for channel {i + 1}",
                        "published": iso(now - (k * 2 + i) * DAY - 3600),
                        "views": random.randint(100, 20000), "likes": random.randint(1, 900),
                        "comments": random.randint(0, 60)} for k in range(4)],
            "comments": [{"author": "@viewer", "text": "Sample comment asking for a new route.",
                          "published": iso(now - i * 7200 - 600), "videoId": ""}],
        })
    write({"updated": now, "demo": True, "channels": chans, "errors": []}, thin(points, now))
    print(f"demo data written for {len(handles)} channels")


def main():
    handles = json.loads((ROOT / "channels.json").read_text(encoding="utf-8"))
    if "--demo" in sys.argv:
        return demo(handles)

    key = api_key()
    now = int(time.time())
    channels, errors = [], []
    for h in handles:
        try:
            channels.append(fetch_channel(h, key))
        except RuntimeError as e:
            errors.append(f"{h}: {e}")
            print("ERROR", h, e, file=sys.stderr)
    if not channels:
        sys.exit("nothing fetched")

    hist = DATA / "history.json"
    points = json.loads(hist.read_text(encoding="utf-8"))["points"] if hist.exists() else []
    old = DATA / "latest.json"
    if old.exists() and json.loads(old.read_text(encoding="utf-8")).get("demo"):
        points = []  # never mix demo snapshots into real history
    points.append({"t": now, "c": {c["handle"]: [c["subs"], c["views"], c["videos"]] for c in channels}})
    write({"updated": now, "channels": channels, "errors": errors}, thin(points, now))
    print(f"fetched {len(channels)} channels, {len(errors)} errors, {len(points)} snapshots")


if __name__ == "__main__":
    main()
