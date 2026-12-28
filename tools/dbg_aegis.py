#!/usr/bin/env python3
"""Debug wrapper for a bot on a scenario.

Usage: py tools/dbg_aegis.py <scenario.json> <bot.py> [drone_id tick0 tick1]
Without drone_id: only prints crash / NFZ events and the first tick each drone
became crashed.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run as runner
from skyfleet.engine import SimulationEngine


def main():
    scen_path = Path(sys.argv[1])
    if not scen_path.is_absolute():
        scen_path = ROOT / scen_path
    bot_path = Path(sys.argv[2])
    if not bot_path.is_absolute():
        bot_path = ROOT / bot_path
    did = sys.argv[3] if len(sys.argv) > 3 else None
    t0 = int(sys.argv[4]) if len(sys.argv) > 4 else 0
    t1 = int(sys.argv[5]) if len(sys.argv) > 5 else 9999
    watch_all = did == "ALL"

    cls, _src, _mod, _cpu = runner._load_controller_class(bot_path)
    scen = json.loads(scen_path.read_text(encoding="utf-8-sig"))

    orig_go = cls._go_refuge
    orig_exit = cls._exit_options
    orig_move = cls._move_toward
    orig_fly = cls._fly
    orig_free = cls._act_free

    def log_go(self, d, spec, toward=None, label="refuge"):
        act = orig_go(self, d, spec, toward=toward, label=label)
        if watch_all and t0 <= self.t <= t1:
            here = self._hub_here(d)
            print(f"[t={self.t}] _go_refuge {d['id']} {label} pos=({d['x']:.1f},{d['y']:.1f}) bat={d['battery']:.1f} here={here['id'] if here else None} toward={toward and (round(toward.get('x', 0)), round(toward.get('y', 0)))} -> {act['type']} {act.get('x')},{act.get('y')} lbl={act.get('debug_label')} hub={act.get('hub_id')}")
        return act

    def log_exit(self, spec, x, y, k, weight):
        opts = orig_exit(self, spec, x, y, k, weight)
        if watch_all and t0 <= self.t <= t1:
            print(f"[t={self.t}] _exit_options ({x:.1f},{y:.1f}) k={k} w={weight}: " + ", ".join(f"{hid}:used={used:.1f},ticks={tt},pow={powd}" for used, tt, hid, powd, h in opts))
        return opts

    cls._go_refuge = log_go
    cls._exit_options = log_exit

    engine_meta = SimulationEngine(scen, record_replay=False)
    draft_ctrl = cls(engine_meta.get_init_config())
    draft = draft_ctrl.select_fleet(engine_meta.get_init_config())
    engine = SimulationEngine(scen, record_replay=False, fleet_draft=draft)
    controller = cls(engine.get_init_config())
    prev_crashed = {}
    for tick_idx in range(engine.max_ticks):
        obs = engine.get_observation()
        if did and not watch_all and t0 <= tick_idx <= t1:
            d = next((x for x in obs["drones"] if x["id"] == did), None)
            if d is not None:
                print(f"[t={tick_idx}] STATE pos=({d['x']:.2f},{d['y']:.2f}) bat={d['battery']:.2f} cargo={d['cargo']} status={d['status']}")
        if watch_all and t0 <= tick_idx <= t1:
            for d in engine.drones:
                print(f"[t={tick_idx}] STATE {d['id']} pos=({d['x']:.2f},{d['y']:.2f}) bat={d['battery']:.2f} cargo={d['cargo']} status={d['status']}")
        raw_actions = controller.decide(obs)
        acts = raw_actions if isinstance(raw_actions, list) else []
        res = engine.step(acts)
        if res:
            print(f"[t={tick_idx}] INVALID {res}")
        if watch_all or did:
            for a in acts:
                if isinstance(a, dict) and (watch_all or a.get("drone_id") == did) and t0 <= tick_idx <= t1:
                    print(f"[t={tick_idx}] ACTION {a}")
        for e in engine.events:
            if e.get("tick") != tick_idx:
                continue
            typ = str(e.get("type", ""))
            if "CRASH" in typ.upper() or "NFZ" in typ.upper() or "VIOLATION" in typ.upper():
                print(f"[t={tick_idx}] EVENT {e}")
        # detect crashed state transitions
        for d in engine.drones:
            k = d["id"]
            v = d["crashed"]
            if v and not prev_crashed.get(k, False):
                print(f"[t={tick_idx}] CRASHED {k} at ({d.get('x')},{d.get('y')}) bat={d.get('battery')} status={d.get('status')}")
            prev_crashed[k] = v
    print("done")


if __name__ == "__main__":
    main()
