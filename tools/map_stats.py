import json
from collections import defaultdict
from pathlib import Path

PW = {"CRITICAL": 4.0, "URGENT": 2.0, "STANDARD": 1.0}
for folder in ("scenarios", "custom_map"):
    for f in sorted(Path(folder).glob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8-sig"))
        orders = d.get("orders", []) + d.get("hidden_orders", [])
        n = len(orders)
        tot_val = sum(o["base_reward"] * PW[o["priority"]] for o in orders)
        bins = [("<=4", 0, 4.0), ("4-7.5", 4.0, 7.5), ("7.5-16", 7.5, 99.0)]
        parts = []
        for name, lo, hi in bins:
            sub = [o for o in orders if lo < o["weight"] <= hi]
            val = sum(o["base_reward"] * PW[o["priority"]] for o in sub)
            parts.append(f"{name}: {len(sub)}/{n} ({100*len(sub)/n:.0f}%), val {100*val/tot_val:.0f}%")
        pri = defaultdict(int)
        for o in orders:
            pri[o["priority"]] += 1
        perish = sum(1 for o in orders if o["perishable"])
        # avg base reward * pw
        print(f"{f.stem:28} n={n:3d} avgVal={tot_val/n:6.1f} perish={perish:3d} pri={dict(pri)} | " + " | ".join(parts))
        # distance hub->drop
        hubs = {h["id"]: h for h in d["hubs"]}
        import math
        dists = []
        for o in orders:
            h = hubs[o.get("origin_hub_id") or o.get("hub_id") or o["hub_id"]]
            dists.append(math.hypot(o["x"] - h["x"], o["y"] - h["y"]))
        dists.sort()
        print(f"    hub->drop dist: min={dists[0]:.0f} p25={dists[len(dists)//4]:.0f} med={dists[len(dists)//2]:.0f} p75={dists[3*len(dists)//4]:.0f} max={dists[-1]:.0f}")
        # windows
        if d.get("orders"):
            sl = [o["deadline_tick"] - o["spawn_tick"] for o in d["orders"]]
            print(f"    deadline-spawn: min={min(sl)} med={sorted(sl)[len(sl)//2]} max={max(sl)}; expire-deadline med={sorted(o['expire_tick']-o['deadline_tick'] for o in d['orders'])[len(d['orders'])//2]}")
