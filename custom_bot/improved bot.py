"""Decode the Storm controller v1: battery safety, value-per-time choice, batching,
fleet-wide order assignment."""

from __future__ import annotations

import math

from skyfleet.helpers import (
    DELIVERY_RADIUS,
    DRONE_SPECS,
    HUB_DOCK_RADIUS,
    distance,
    nearest_hub,
)

VALUE = {"CRITICAL": 4.0, "URGENT": 2.0, "STANDARD": 1.0}
SAFETY_FACTOR = 1.3  # covers wind and detours; storms/NFZs are not routed around yet
RESERVE = 8.0


class SkyFleetController:
    """Naive greedy single-order baseline with a simple balanced fleet draft."""

    def __init__(self, config: dict) -> None:
        self.hubs = {h["id"]: h for h in config["hubs"]}
        self.tick = 0

    def select_fleet(self, config: dict) -> list[dict] | None:
        """Draft a balanced mix of SCOUT, RUNNER, and HEAVY within budget."""
        budget = int(config["fleet_budget"])
        max_size = int(config["max_fleet_size"])
        hub_ids = [h["id"] for h in config["hubs"]]
        pattern = ["SCOUT", "SCOUT", "RUNNER", "HEAVY"]

        draft: list[dict] = []
        spent = 0
        idx = 0
        while len(draft) < max_size:
            dclass = pattern[idx % len(pattern)]
            cost = int(DRONE_SPECS[dclass]["cost"])
            if spent + cost <= budget:
                draft.append({"drone_class": dclass, "home_hub": hub_ids[idx % len(hub_ids)]})
                spent += cost
                idx += 1
            elif spent + int(DRONE_SPECS["SCOUT"]["cost"]) <= budget:
                draft.append({"drone_class": "SCOUT", "home_hub": hub_ids[idx % len(hub_ids)]})
                spent += int(DRONE_SPECS["SCOUT"]["cost"])
                idx += 1
            else:
                break
        return draft if draft else None

    @staticmethod
    def _spec(drone: dict) -> tuple[float, float]:
        """(speed, base drain) inferred from payload capacity."""
        if drone["max_payload"] <= 4.0:
            return 42.0, 0.9
        if drone["max_payload"] <= 7.5:
            return 32.0, 1.1
        return 22.0, 1.5

    def _need(self, drone: dict, points: list, weight: float, hubs: list) -> float:
        """Battery to fly through points and then reach the nearest hub."""
        speed, base = self._spec(drone)
        x, y = drone["x"], drone["y"]
        end = nearest_hub(*points[-1], hubs)
        total = 0.0
        for px, py in list(points) + [(end["x"], end["y"])]:
            d = distance(x, y, px, py)
            total += math.ceil(d / speed) * (base + 0.12 * weight) + 0.035 * d
            x, y = px, py
        return total * SAFETY_FACTOR + RESERVE

    def _score(self, drone: dict, order: dict, hub: dict) -> float:
        speed, _ = self._spec(drone)
        d_hub = distance(drone["x"], drone["y"], hub["x"], hub["y"])
        ticks = 1 + (d_hub + distance(hub["x"], hub["y"], order["x"], order["y"])) / speed
        value = VALUE.get(order["priority"], 1.0) * order["base_reward"]
        if self.tick + ticks > order["deadline_tick"]:
            value *= 0.3
        return value / ticks

    def _feasible(self, drone: dict, order: dict, hub: dict, hubs: list) -> bool:
        """Can a fully charged drone at this hub finish the order safely?"""
        start = dict(drone, x=hub["x"], y=hub["y"])
        return (order["weight"] <= drone["max_payload"]
                and self._need(start, [(order["x"], order["y"])], order["weight"], hubs) <= drone["max_battery"])

    def decide(self, state: dict) -> list[dict]:
        actions: list[dict] = []
        hubs = state["hubs"]
        orders = {o["id"]: o for o in state["orders"]}
        available = [o for o in state["orders"] if o["status"] == "AVAILABLE"]
        claimed: set = set()

        # Score every empty drone against every order, then hand out the best pairs first.
        pairs = []
        for index, drone in enumerate(state["drones"]):
            if drone["crashed"] or drone["cargo"]:
                continue
            for o in available:
                hub = self.hubs[o["hub_id"]]
                if not self._feasible(drone, o, hub, hubs):
                    continue
                leg = self._need(drone, [(hub["x"], hub["y"])], 0.0, hubs)
                if leg <= drone["max_battery"]:
                    pairs.append((-self._score(drone, o, hub), index, o["id"], o, hub))
        pairs.sort(key=lambda p: p[:3])
        chosen: dict = {}
        for _, index, oid, o, hub in pairs:
            did = state["drones"][index]["id"]
            if did not in chosen and oid not in claimed:
                chosen[did] = (o, hub)
                claimed.add(oid)

        for drone in state["drones"]:
            if drone["crashed"]:
                continue
            did = drone["id"]
            dx, dy = drone["x"], drone["y"]
            here = nearest_hub(dx, dy, hubs)
            at_hub = distance(dx, dy, here["x"], here["y"]) <= HUB_DOCK_RADIUS

            def act(kind: str, label: str, **extra) -> None:
                actions.append({"type": kind, "drone_id": did, "debug_label": label, **extra})

            def recharge() -> None:
                usable = [h for h in hubs
                          if self._need(drone, [(h["x"], h["y"])], 0.0, hubs) <= drone["battery"]]
                pad = min(usable, key=lambda h: (distance(dx, dy, h["x"], h["y"]), h["id"])) if usable else here
                if distance(dx, dy, pad["x"], pad["y"]) <= HUB_DOCK_RADIUS:
                    act("CHARGE", "charge", hub_id=pad["id"])
                else:
                    act("MOVE", "rtb_charge", x=pad["x"], y=pad["y"])

            cargo = [orders[i] for i in drone["cargo"] if i in orders]
            if cargo:
                target = min(cargo, key=lambda o: (distance(dx, dy, o["x"], o["y"]), o["id"]))
                weight = sum(o["weight"] for o in cargo)
                if distance(dx, dy, target["x"], target["y"]) <= DELIVERY_RADIUS:
                    act("DELIVER", "deliver", order_id=target["id"])
                elif drone["battery"] < self._need(drone, [(target["x"], target["y"])], weight, hubs) \
                        and drone["battery"] < 0.95 * drone["max_battery"]:
                    recharge()
                else:
                    act("MOVE", "to_drop", x=target["x"], y=target["y"])
                continue

            if did not in chosen:
                if drone["battery"] < 0.9 * drone["max_battery"] or not at_hub:
                    recharge()
                else:
                    act("IDLE", "idle")
                continue

            best, hub = chosen[did]
            if not (at_hub and hub["id"] == here["id"]):
                if drone["battery"] < self._need(drone, [(hub["x"], hub["y"])], 0.0, hubs):
                    recharge()
                else:
                    act("MOVE", "seek_hub", x=hub["x"], y=hub["y"])
                continue

            drop = (best["x"], best["y"])
            if drone["battery"] < self._need(drone, [drop], best["weight"], hubs):
                recharge()
                continue
            load, weight = [best], best["weight"]
            for o in sorted(available, key=lambda o: (-self._score(drone, o, hub), o["id"])):
                h = self.hubs[o["hub_id"]]
                extra_drop = (o["x"], o["y"])
                if (o is best or o["id"] in claimed or h["id"] != here["id"] or weight + o["weight"] > drone["max_payload"]
                        or distance(*drop, *extra_drop) > 150.0):
                    continue
                points = [(p["x"], p["y"]) for p in load] + [extra_drop]
                if self._need(drone, points, weight + o["weight"], hubs) <= drone["battery"]:
                    load.append(o)
                    weight += o["weight"]
            claimed.update(o["id"] for o in load)
            act("LOAD", f"load_{len(load)}", hub_id=here["id"], order_ids=[o["id"] for o in load])

        self.tick += 1
        return actions
