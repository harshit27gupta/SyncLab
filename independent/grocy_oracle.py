"""Check the state directly at Grocy; do not rely on proxy/UI assertions."""

import argparse
import json

from grocy_calibrate import ROOT, api

p = argparse.ArgumentParser()
p.add_argument("note")
p.add_argument("--port", type=int, default=18776)
a = p.parse_args()
key = (ROOT / "local-test-key").read_text().strip()
rows = api(a.port, key, "GET", "/api/objects/shopping_list")
matching = [
    {"id": r["id"], "list_id": r["shopping_list_id"], "amount": r["amount"]}
    for r in rows
    if r.get("note") == a.note
]
print(json.dumps({"note": a.note, "count": len(matching), "rows": matching}, indent=2))
