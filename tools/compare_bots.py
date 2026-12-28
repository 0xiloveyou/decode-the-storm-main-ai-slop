#!/usr/bin/env python3
"""Compare selected bots/maps from raw result JSON files."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_all():
    bots = {}
    for f in sys.argv[1:]:
        data = json.loads((ROOT / f).read_text(encoding="utf-8"))
        for b in data["bots"]:
            bots[b["file"]] = b
    return bots


def main():
    bots = load_all()
    maps = []
    for b in bots.values():
        for k in b["results"]:
            if k not in maps:
                maps.append(k)
    for m in maps:
        print("==", m)
        for name, b in bots.items():
            r = b["results"].get(m)
            if not r:
                continue
            c = r["components"]
            s = r["stats"]
            val = c.get("delivery_value", 0)
            sla = c.get("ontime_sla", 0)
            eff = c.get("energy_efficiency", 0)
            safe = c.get("fleet_safety", 0)
            early = c.get("early_bonus", 0)
            print(
                f"  {name:<14} score={r['score']:6.1f} val={val:5.1f} sla={sla:5.1f} eff={eff:5.1f} "
                f"safe={safe:5.1f} early={early:4.1f} deliv={s['delivered_orders']}/{s['total_orders']} "
                f"ontime={s['ontime_orders']} late={s['late_orders']} cr={s['crashed_drones']} nfz={s['nfz_violations']} "
                f"rec={s['recon_scanned']}/{s['recon_total']} cpu={r['cpu_total_ms']:.0f}"
            )


if __name__ == "__main__":
    main()
