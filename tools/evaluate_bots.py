#!/usr/bin/env python3
"""Evaluate bot files on public scenarios and custom maps, writing raw JSON results.

Usage: py tools/evaluate_bots.py <out.json> <bot.py> [<bot.py> ...] [--maps dir1,dir2]
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run as runner  # noqa: E402
from skyfleet.scoring import aggregate_round_scores  # noqa: E402
from skyfleet.security import validate_bot_source  # noqa: E402


def scenario_list(folders: list[str]) -> list[tuple[str, Path]]:
    out: list[tuple[str, Path]] = []
    for folder in folders:
        for p in sorted((ROOT / folder).glob("*.json")):
            out.append((folder, p))
    return out


def evaluate_bot(bot_path: Path, scenarios: list[tuple[str, Path]]) -> dict:
    source = bot_path.read_text(encoding="utf-8-sig", errors="replace")
    sec_ok, sec_errs = validate_bot_source(source)
    entry: dict = {
        "bot": bot_path.name,
        "bot_path": str(bot_path.relative_to(ROOT)).replace("\\", "/"),
        "file": bot_path.stem,
        "security_ok": sec_ok,
        "security_errors": sec_errs[:10],
        "results": {},
        "errors": {},
    }
    try:
        cls, _, bot_mod, load_cpu_ms = runner._load_controller_class(bot_path)
    except BaseException as exc:  # noqa: BLE001
        entry["errors"]["_load"] = f"{type(exc).__name__}: {exc}"
        return entry
    for folder, spath in scenarios:
        key = spath.stem
        t0 = time.perf_counter()
        try:
            res = runner._run_single_scenario(
                cls,
                spath,
                record_replay=False,
                team_name=bot_path.stem,
                bot_mod=bot_mod,
                load_cpu_ms=load_cpu_ms,
                suppress_output=True,
            )
        except BaseException as exc:  # noqa: BLE001
            entry["errors"][key] = f"{type(exc).__name__}: {exc}"
            entry["results"][key] = {
                "set": folder,
                "scenario_id": spath.stem,
                "score": 0.0,
                "failed": True,
                "error": entry["errors"][key],
            }
            print(f"  {key}: FAILED {entry['errors'][key]}", flush=True)
            continue
        sc = res["score"]
        entry["results"][key] = {
            "set": folder,
            "scenario_id": res["scenario_id"],
            "scenario_name": res["scenario_name"],
            "score": sc["total_score"],
            "components": sc["components"],
            "stats": {k: sc["stats"][k] for k in (
                "delivered_orders", "total_orders", "ontime_orders", "late_orders",
                "crashed_drones", "nfz_violations", "invalid_actions",
                "recon_scanned", "recon_total", "useful_work", "total_battery_used",
                "efficiency_raw", "coverage_factor",
            )},
            "fleet": res["fleet_summary"],
            "init_cpu_ms": res["init_cpu_ms"],
            "cpu_total_ms": res["cpu_total_ms"],
            "avg_tick_ms": res["avg_tick_ms"],
            "max_tick_ms": res["max_tick_ms"],
            "errors_sample": res["errors_sample"][:5],
            "wall_s": round(time.perf_counter() - t0, 2),
        }
        r = entry["results"][key]
        print(
            f"  {key}: score={r['score']:.2f} deliv={r['stats']['delivered_orders']}/{r['stats']['total_orders']} "
            f"crash={r['stats']['crashed_drones']} nfz={r['stats']['nfz_violations']} inv={r['stats']['invalid_actions']} "
            f"cpu={r['cpu_total_ms']:.0f}ms wall={r['wall_s']}s",
            flush=True,
        )
    for set_name in sorted({f for f, _ in scenarios}):
        scores = [v["score"] for v in entry["results"].values() if v.get("set") == set_name]
        if scores:
            agg = aggregate_round_scores(scores)
            entry[f"aggregate_{set_name}"] = {
                **agg,
                "n": len(scores),
                "total_score": round(sum(scores), 2),
                "total_crashes": sum(
                    v["stats"]["crashed_drones"] for v in entry["results"].values()
                    if v.get("set") == set_name and "stats" in v
                ),
                "total_nfz": sum(
                    v["stats"]["nfz_violations"] for v in entry["results"].values()
                    if v.get("set") == set_name and "stats" in v
                ),
                "total_invalid": sum(
                    v["stats"]["invalid_actions"] for v in entry["results"].values()
                    if v.get("set") == set_name and "stats" in v
                ),
            }
    return entry


def main() -> int:
    args = sys.argv[1:]
    maps = ["scenarios", "custom_map"]
    if "--maps" in args:
        i = args.index("--maps")
        maps = args[i + 1].split(",")
        args = args[:i] + args[i + 2:]
    out_path = Path(args[0]).resolve()
    bots = [Path(a).resolve() for a in args[1:]]
    scenarios = scenario_list(maps)
    data = {"bots": [], "maps": [str(p.relative_to(ROOT)).replace("\\", "/") for _, p in scenarios]}
    for bot in bots:
        print(f"=== {bot}", flush=True)
        entry = evaluate_bot(bot, scenarios)
        data["bots"].append(entry)
        for k in ("aggregate_scenarios", "aggregate_custom_map"):
            if k in entry:
                print(f"  {k}: {entry[k]}", flush=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"Wrote {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
