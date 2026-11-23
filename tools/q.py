#!/usr/bin/env python3
"""Tiny CLI for the lab: run PromQL / LogQL and print a readable table.
  q.py prom '<promql>' [time]        instant query (time = RFC3339, optional)
  q.py logs '<logql>' [since] [limit] log query (since like 10m, default 15m)
  q.py logm '<logql metric>' [time]   instant LogQL metric query
"""
import json, sys, time, urllib.parse, urllib.request
from datetime import datetime, timezone

def get(url):
    with urllib.request.urlopen(url, timeout=60) as r:
        return json.load(r)

def ts(t):
    return datetime.fromisoformat(t.replace("Z", "+00:00")).timestamp() if t else time.time()

def prom(q, t=None):
    d = get("http://localhost:9090/api/v1/query?" + urllib.parse.urlencode({"query": q, "time": ts(t)}))
    for r in d["data"]["result"]:
        v = r["value"][1] if "value" in r else r
        print(f"{json.dumps(r['metric'], sort_keys=True):<95} {v}")
    if not d["data"]["result"]:
        print("(empty result)")

def logs(q, since="15m", limit=20):
    sec = int(since[:-1]) * {"s": 1, "m": 60, "h": 3600}[since[-1]]
    end = time.time()
    d = get("http://localhost:3100/loki/api/v1/query_range?" + urllib.parse.urlencode(
        {"query": q, "start": int((end - sec) * 1e9), "end": int(end * 1e9), "limit": limit, "direction": "backward"}))
    rows = []
    for s in d["data"]["result"]:
        for t, line in s["values"]:
            rows.append((int(t), s["stream"].get("service", "?"), line))
    for t, svc, line in sorted(rows):
        print(datetime.fromtimestamp(t / 1e9, timezone.utc).strftime("%H:%M:%S.%f")[:-3], f"[{svc}]", line[:400])
    print(f"-- {len(rows)} line(s)")

def logm(q, t=None):
    d = get("http://localhost:3100/loki/api/v1/query?" + urllib.parse.urlencode({"query": q, "time": int(ts(t) * 1e9)}))
    for r in d["data"]["result"]:
        print(f"{json.dumps(r['metric'], sort_keys=True):<80} {r['value'][1]}")
    if not d["data"]["result"]:
        print("(empty result)")

if __name__ == "__main__":
    mode, q, *rest = sys.argv[1:]
    {"prom": prom, "logs": logs, "logm": logm}[mode](q, *rest) if mode != "logs" else logs(q, *(rest[:1] or ["15m"]), *(map(int, rest[1:2])))
