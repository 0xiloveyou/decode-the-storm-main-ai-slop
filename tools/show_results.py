import json
import sys

path = sys.argv[1] if len(sys.argv) > 1 else "check1/raw_user.json"
d = json.load(open(path, encoding="utf-8"))
for b in d["bots"]:
    print("=" * 100)
    print(b["bot"])
    hdr = f"{'map':28} {'score':>7} {'val':>6} {'sla':>6} {'eff':>6} {'safe':>6} {'early':>6} {'deliv':>8} {'rec':>4} {'cr':>2} {'nfz':>3} {'inv':>3} {'cpu':>6} fleet"
    print(hdr)
    for k, r in b["results"].items():
        if "components" not in r:
            print(f"{k:28} FAILED {r.get('error')}")
            continue
        c = r["components"]
        s = r["stats"]
        f = r["fleet"]
        print(
            f"{k:28} {r['score']:7.2f} {c['delivery_value']:6.1f} {c['ontime_sla']:6.1f} "
            f"{c['energy_efficiency']:6.1f} {c['fleet_safety']:6.1f} {c['early_bonus']:6.1f} "
            f"{s['delivered_orders']:3d}/{s['total_orders']:<3d} {s['recon_scanned']:2d}/{s['recon_total']:<2d} "
            f"{s['crashed_drones']:2d} {s['nfz_violations']:3d} {s['invalid_actions']:3d} {r['cpu_total_ms']:6.0f} "
            f"{f['SCOUT']}/{f['RUNNER']}/{f['HEAVY']} ${f['total_cost']}"
        )
    for k in ("aggregate_scenarios", "aggregate_custom_map"):
        if k in b:
            a = b[k]
            print(
                f"{k}: final={a['final_score']} avg={a['avg_score']} min={a['min_score']} "
                f"crashes={a['total_crashes']} nfz={a['total_nfz']} inv={a['total_invalid']}"
            )
