#!/usr/bin/env python3
"""Tuning harness: run bot source with constant overrides on selected maps.

Usage:
  py tools/tune_bot.py <spec.json> [out.json]

spec.json = list of variant objects:
  {"name": "v1", "base": "my_bots/bot_aegis.py",
   "overrides": {"FLEET_W_HEAVY": 1.65, "BATCH_GAIN": 1.0},
   "maps": ["pub_01_valley_ops", "hard_10_order_flood"]}   # maps optional -> all 10

Each variant's source is written to tools/_tune/<name>.py, then evaluated with the
same sandboxed runner as check1. Only for local tuning; final bots never import this.
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run as runner  # noqa: E402
from skyfleet.scoring import aggregate_round_scores  # noqa: E402
from skyfleet.security import validate_bot_source  # noqa: E402

TUNE_DIR = ROOT / "tools" / "_tune"
ALL_MAPS = {
    **{p.stem: ("scenarios", p.resolve()) for p in sorted((ROOT / "scenarios").glob("*.json"))},
    **{p.stem: ("custom_map", p.resolve()) for p in sorted((ROOT / "custom_map").glob("*.json"))},
}


def apply_overrides(src: str, overrides: dict) -> str:
    for name, val in overrides.items():
        pat = re.compile(rf"^{re.escape(name)}\s*=\s*.*$", re.MULTILINE)
        if not pat.search(src):
            raise KeyError(f"constant {name} not found")
        lit = repr(val)
        src = pat.sub(f"{name} = {lit}", src, count=1)
    return src


def run_variant(spec: dict) -> dict:
    base = (ROOT / spec["base"]).resolve()
    src = apply_overrides(base.read_text(encoding="utf-8"), spec.get("overrides", {}))
    ok, errs = validate_bot_source(src)
    if not ok:
        raise RuntimeError(f"security validation failed: {errs[:3]}")
    TUNE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = TUNE_DIR / f"{spec['name']}.py"
    tmp.write_text(src, encoding="utf-8")
    maps = spec.get("maps") or list(ALL_MAPS.keys())
    cls, _, bot_mod, load_cpu_ms = runner._load_controller_class(tmp)
    rows = []
    for m in maps:
        folder, spath = ALL_MAPS[m]
        t0 = time.perf_counter()
        res = runner._run_single_scenario(
            cls, spath, record_replay=False, team_name=spec["name"],
            bot_mod=bot_mod, load_cpu_ms=load_cpu_ms, suppress_output=True,
        )
        sc = res["score"]
        stats = sc["stats"]
        row = {
            "map": m, "set": folder, "score": sc["total_score"],
            "deliv": stats["delivered_orders"], "total": stats["total_orders"],
            "ontime": stats["ontime_orders"], "crash": stats["crashed_drones"],
            "nfz": stats["nfz_violations"], "inv": stats["invalid_actions"],
            "cpu": res["cpu_total_ms"],
            "fleet": f"{res['fleet_summary']['SCOUT']}/{res['fleet_summary']['RUNNER']}/{res['fleet_summary']['HEAVY']}",
            "wall": round(time.perf_counter() - t0, 1),
        }
        rows.append(row)
        print(
            f"  {spec['name']:<22} {m:<26} score={row['score']:6.2f} deliv={row['deliv']:>3}/{row['total']:<3} "
            f"crash={row['crash']} nfz={row['nfz']} inv={row['inv']} cpu={row['cpu']:.0f}ms fleet={row['fleet']} wall={row['wall']}s",
            flush=True,
        )
    out = {"name": spec["name"], "overrides": spec.get("overrides", {}), "rows": rows}
    for set_name in sorted({r["set"] for r in rows}):
        scores = [r["score"] for r in rows if r["set"] == set_name]
        agg = aggregate_round_scores(scores)
        out[f"agg_{set_name}"] = {
            **agg,
            "crashes": sum(r["crash"] for r in rows if r["set"] == set_name),
            "nfz": sum(r["nfz"] for r in rows if r["set"] == set_name),
            "invalid": sum(r["inv"] for r in rows if r["set"] == set_name),
        }
        print(f"  => {set_name}: {out[f'agg_{set_name}']}", flush=True)
    return out


def main() -> int:
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return 1
    spec_path = Path(args[0]).resolve()
    specs = json.loads(spec_path.read_text(encoding="utf-8"))
    results = []
    for spec in specs:
        print(f"=== {spec['name']} {spec.get('overrides', {})}", flush=True)
        try:
            results.append(run_variant(spec))
        except BaseException as exc:  # noqa: BLE001
            print(f"  FAILED: {type(exc).__name__}: {exc}", flush=True)
            results.append({"name": spec.get("name"), "error": f"{type(exc).__name__}: {exc}"})
    if len(args) > 1:
        out_path = Path(args[1]).resolve()
        out_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
        print(f"Wrote {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
