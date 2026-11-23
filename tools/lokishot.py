import json,sys,urllib.parse
expr, rng = sys.argv[1], (sys.argv[2] if len(sys.argv)>2 else "now-15m")
pane={"a":{"datasource":"loki","queries":[{"refId":"A","expr":expr,"datasource":{"type":"loki","uid":"loki"},"queryType":"range"}],"range":{"from":rng,"to":"now"}}}
print("http://localhost:3000/explore?schemaVersion=1&orgId=1&panes="+urllib.parse.quote(json.dumps(pane)))
