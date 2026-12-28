#!/usr/bin/env python3
"""Show per-map differences of tuning results against the first (base) variant."""
import json
import sys
from pathlib import Path


def main():
    path = Path(sys.argv[1])
    rs = json.loads(path.read_text(encoding="utf-8"))
    base = {r["map"]: r for r in rs[0]["rows"]}
    for v in rs[1:]:
        print("==", v["name"], v.get("overrides", {}))
        for key in ("scenarios", "custom_map"):
            agg = v.get(f"agg_{key}")
            if agg:
                print(f"  [{key}] final={agg['final_score']:.2f} avg={agg['avg_score']:.2f} min={agg['min_score']:.2f} crashes={agg['crashes']} nfz={agg['nfz']}")
        for r in v["rows"]:
            b = base.get(r["map"])
            bscore = b["score"] if b else 0.0
            mark = " ***" if r["crash"] or r["nfz"] or r["inv"] else ""
            print(
                f"  {r['map']:<26} {r['score']:6.1f} (d={r['score'] - bscore:+6.1f}) "
                f"deliv {r['deliv']}/{r['total']} fleet {r['fleet']} cpu {r['cpu']:.0f}{mark}"
            )


if __name__ == "__main__":
    main()
