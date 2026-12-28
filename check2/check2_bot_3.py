"""Decode the Storm controller: exact flight prediction, value-per-time dispatch,
batching, charge-hop routing, recon scanning.  Deterministic (no randomness).
v4: battery checks count all cargo on board; draft drops the Heavy if no cargo needs it.
v5: edge cases: CPU cap on batching, Heavy on small budgets, unreachable orders,
closed drop zones, unpowered pads, open-ended blackouts."""

from __future__ import annotations

import math

from skyfleet.helpers import DRONE_SPECS, segment_intersects_circle

# ---------------- TUNABLE SETTINGS (chosen on perturbed maps, checked on held-back ones) ----
FLEET_PATTERN = ("SCOUT", "RUNNER", "SCOUT", "RUNNER", "HEAVY")  # repeated until budget is spent
MARGIN_FRAC = 1.05       # predicted battery cost x this ...
MARGIN_ADD = 4.0        # ... plus this reserve
LATE_FACTOR = 0.32      # value of a late delivery relative to on-time
CHARGE_WEIGHT = 0.5     # how strongly recharge time counts against a trip
PRIORITY_POWER = 1.05    # >1 chases Critical harder
BATCH_GAIN = 0.96        # add an order to a batch if new rate >= old rate x this
USE_RECON = True
BATCH_POOL = 20         # most batching candidates per drone (limits CPU on crowded maps)
LIGHT_PATTERN = ("SCOUT", "RUNNER")  # used only if config shows no cargo above a Runner's 7.5 kg
# -----------------------------------------------------------------------------------------------

PRIORITY_WEIGHT = {"CRITICAL": 4.0, "URGENT": 2.0, "STANDARD": 1.0}
HUB_R = 24.0            # engine allows 25
DROP_R = 19.0           # engine allows 20
CHARGE_RATE = 9.0
HORIZON = 90


def dist(ax, ay, bx, by):
    return math.hypot(bx - ax, by - ay)


class SkyFleetController:
    def __init__(self, config: dict) -> None:
        self.hubs = [dict(h) for h in config["hubs"]]
        self.hub_by_id = {h["id"]: h for h in self.hubs}
        self.jobs: dict = {}    # drone id -> tuple of order ids it intends to load
        self.route: dict = {}   # drone id -> drop order for loaded cargo
        self.scan: dict = {}    # recon zone id -> drone id

    # ------------------------------------------------------------------ draft
    def select_fleet(self, config: dict) -> list[dict] | None:
        budget = int(config["fleet_budget"])
        limit = int(config["max_fleet_size"])
        hubs = config["hubs"]
        # pick the mix from cargo weights, if the config lists any orders
        weights = [o["weight"] for v in config.values() if isinstance(v, list)
                   for o in v if isinstance(o, dict) and "weight" in o]
        pattern = LIGHT_PATTERN if weights and max(weights) <= 7.5 else FLEET_PATTERN
        if weights and max(weights) > 7.5 and budget >= DRONE_SPECS["HEAVY"]["cost"]:
            first_five = [pattern[n % len(pattern)] for n in range(5)]
            if sum(DRONE_SPECS[c]["cost"] for c in first_five) > budget:
                pattern = ("HEAVY", "SCOUT", "RUNNER", "SCOUT", "RUNNER")
        classes: list = []
        spent = 0
        i = 0
        while len(classes) < limit:
            choice = None
            for cls in (pattern[i % len(pattern)], "RUNNER", "SCOUT"):
                if spent + DRONE_SPECS[cls]["cost"] <= budget:
                    choice = cls
                    break
            if choice is None:
                break
            classes.append(choice)
            spent += DRONE_SPECS[choice]["cost"]
            i += 1
        if not classes:
            return None
        # spread drones over hubs in proportion to charging pads
        load = {h["id"]: 0 for h in hubs}
        draft = []
        for cls in classes:
            hub = min(hubs, key=lambda h: ((load[h["id"]] + 1) / max(1, h["charge_pads"]), h["id"]))
            load[hub["id"]] += 1
            draft.append({"drone_class": cls, "home_hub": hub["id"]})
        return draft

    # ------------------------------------------------------------ environment
    def _build_env(self, state: dict) -> None:
        t = state["tick"]
        self.t = t
        self.max_t = state["max_ticks"]
        forecast = sorted(state["wind_forecast"], key=lambda w: w["tick"])
        wind = (state["wind"]["vx"], state["wind"]["vy"])
        self.wind = []
        fi = 0
        for k in range(HORIZON + 2):
            while fi < len(forecast) and forecast[fi]["tick"] <= t + k:
                wind = (forecast[fi]["vx"], forecast[fi]["vy"])
                fi += 1
            self.wind.append(wind)
        self.storms = [[] for _ in range(HORIZON + 1)]
        for s in state["storms"]:
            x, y, vx, vy = s["x"], s["y"], s["vx"], s["vy"]
            status = s.get("surge_status", "CALM")
            big = max(s["radius"], s.get("target_radius", s["radius"]))
            for k in range(HORIZON + 1):
                if status == "SURGE":
                    r = big if k < 45 else s.get("base_radius", s["radius"])
                elif status == "WARNING" and 9 <= k < 60:
                    r = big
                else:
                    r = s["radius"] if k < 6 else s.get("base_radius", s["radius"])
                self.storms[k].append((x, y, r))
                wx, wy = self.wind[k + 1]
                x += vx + 0.15 * wx
                y += vy + 0.15 * wy
                if x < 0 or x > 1000:
                    x = -x if x < 0 else 2000 - x
                    vx = -vx
                if y < 0 or y > 1000:
                    y = -y if y < 0 else 2000 - y
                    vy = -vy
        self.zones = [(z["x"], z["y"], z["radius"], z["start_tick"], z["end_tick"])
                      for z in state["no_fly_zones"]]
        self.power = {}
        for h in state["hubs"]:
            start = end = None
            status = h.get("power_status", "ONLINE")
            if status == "OUTAGE":
                start, end = t, h.get("blackout_end")
            elif status == "WARNING":
                start, end = t + (h.get("blackout_in") or 0), h.get("blackout_end")
            self.power[h["id"]] = (start, end)

    def _powered(self, hub_id: str, tick: int) -> bool:
        start, end = self.power.get(hub_id, (None, None))
        return start is None or not (start <= tick <= (end if end is not None else 10 ** 6))

    def _zone_at(self, x, y, tick, pad=0.0):
        for zx, zy, r, a, b in self.zones:
            if a <= tick <= b and (x - zx) ** 2 + (y - zy) ** 2 <= (r + pad) ** 2:
                return (zx, zy, r, a, b)
        return None

    # --------------------------------------------------------------- movement
    def _waypoint(self, x, y, gx, gy, k, span):
        """Tangent waypoint around the first hazard that blocks the straight line."""
        tick = self.t + k
        circles = [(zx, zy, r + 9.0) for zx, zy, r, a, b in self.zones if a <= tick + span and b >= tick]
        circles += [(sx, sy, r + 8.0) for sx, sy, r in self.storms[min(HORIZON, k + span // 2)]]
        if not circles:
            return gx, gy
        tx, ty = gx, gy
        for _ in range(2):
            best = None
            for cx, cy, r in circles:
                if (gx - cx) ** 2 + (gy - cy) ** 2 <= r * r:
                    continue            # destination is inside: cannot be routed around
                if (x - cx) ** 2 + (y - cy) ** 2 <= r * r:
                    continue            # already inside: leave by flying on
                if segment_intersects_circle(x, y, tx, ty, cx, cy, r):
                    d = dist(x, y, cx, cy)
                    if best is None or d < best[0]:
                        best = (d, cx, cy, r)
            if best is None:
                break
            d, cx, cy, r = best
            theta = math.atan2(cy - y, cx - x)
            alpha = math.asin(min(1.0, r / d)) + 0.06
            side = 1.0 if (tx - x) * (cy - y) - (ty - y) * (cx - x) < 0 else -1.0
            leg = max(math.sqrt(max(0.0, d * d - r * r)), 0.8 * r)
            for sgn in (side, -side):
                ang = theta + sgn * alpha
                wx, wy = x + math.cos(ang) * leg, y + math.sin(ang) * leg
                if 0 <= wx <= 1000 and 0 <= wy <= 1000:
                    tx, ty = wx, wy
                    break
        return tx, ty

    def _step(self, spec, x, y, gx, gy, stop, k, weight):
        """One MOVE: returns (aim_x, aim_y, new_x, new_y, drain). aim None means wait."""
        speed, base = spec
        tick = self.t + k
        storms = self.storms[min(HORIZON, k)]
        for sx, sy, r in storms:
            if (x - sx) ** 2 + (y - sy) ** 2 <= r * r:
                speed *= 0.55
                break
        if self.zones and self._zone_at(x, y, tick):
            speed *= 0.5
        wx, wy = self.wind[min(HORIZON, k)]
        dx, dy = 0.35 * wx, 0.35 * wy
        togo = dist(x, y, gx, gy)
        span = int(togo / spec[0]) + 1
        px, py = self._waypoint(x, y, gx, gy, k, min(span, 30))
        length = dist(x, y, px, py)
        ux, uy = ((px - x) / length, (py - y) / length) if length > 1e-9 else (0.0, 0.0)
        if px == gx and py == gy:
            length = max(0.0, togo - stop * 0.7)

        def build(cx, cy, want):
            qx, qy = cx * want - dx, cy * want - dy
            if math.hypot(qx, qy) > speed:
                dot = cx * dx + cy * dy
                s = dot + math.sqrt(max(0.0, dot * dot - (dx * dx + dy * dy) + speed * speed))
                qx, qy = cx * s - dx, cy * s - dy
            ax = min(1000.0, max(0.0, x + qx))
            ay = min(1000.0, max(0.0, y + qy))
            mx, my = ax - x, ay - y
            m = math.hypot(mx, my)
            if m > speed:
                mx, my = mx * speed / m, my * speed / m
            nx = min(1000.0, max(0.0, x + mx + dx))
            ny = min(1000.0, max(0.0, y + my + dy))
            return ax, ay, nx, ny

        def legal(nx, ny):
            for zx, zy, r, a, b in self.zones:
                if a <= tick <= b and segment_intersects_circle(x, y, nx, ny, zx, zy, r + 0.5):
                    if (x - zx) ** 2 + (y - zy) ** 2 > (r + 0.5) ** 2:
                        return False
                elif a <= tick + 2 and b >= tick + 1 and (nx - zx) ** 2 + (ny - zy) ** 2 <= (r + 1) ** 2:
                    if (x - zx) ** 2 + (y - zy) ** 2 > (r + 1) ** 2:
                        return False
            return True

        move = build(ux, uy, length)
        if self.zones and not legal(move[2], move[3]):
            move = None
            best = None
            heading = math.atan2(uy, ux)
            for turn in (0.35, -0.35, 0.7, -0.7, 1.1, -1.1, 1.6, -1.6, 2.2, -2.2):
                for frac in (1.0, 0.5):
                    cand = build(math.cos(heading + turn), math.sin(heading + turn), spec[0] * frac)
                    if legal(cand[2], cand[3]):
                        d = dist(cand[2], cand[3], gx, gy)
                        if best is None or d < best:
                            best, move = d, cand
        mult = 1.0
        if move is None:                       # hold position until the zone clears
            for sx, sy, r in storms:
                if (x - sx) ** 2 + (y - sy) ** 2 <= r * r:
                    mult = 2.4
            return None, None, x, y, 0.6 * mult
        ax, ay, nx, ny = move
        for sx, sy, r in storms:
            if segment_intersects_circle(x, y, nx, ny, sx, sy, r + 1.0):
                mult = 2.4
                break
        drain = (base + 0.035 * dist(x, y, nx, ny) + 0.12 * weight) * mult
        for zx, zy, r, a, b in self.zones:
            if a <= tick <= b and segment_intersects_circle(x, y, nx, ny, zx, zy, r):
                drain += 6.0
                break
        return ax, ay, nx, ny, drain

    def _fly(self, spec, x, y, gx, gy, stop, k, weight):
        """Simulate a whole leg. Returns (ticks, battery, end_x, end_y)."""
        key = (spec, round(x), round(y), round(gx), round(gy), stop, k, round(weight, 1))
        hit = self.cache.get(key)
        if hit is not None:
            return hit
        ticks, used = 0, 0.0
        while dist(x, y, gx, gy) > stop and ticks < 70:
            _, _, x, y, drain = self._step(spec, x, y, gx, gy, stop, min(HORIZON, k + ticks), weight)
            used += drain
            ticks += 1
        if ticks >= 70:
            used = 10000.0
        out = (ticks, used, x, y)
        self.cache[key] = out
        return out

    def _exit_cost(self, spec, x, y, k, weight=0.0):
        """Battery to get from a point to a safe hub (powered ones preferred)."""
        ranked = sorted(self.hubs, key=lambda h: (not self._powered(h["id"], self.t + k + 8),
                                                  dist(x, y, h["x"], h["y"]), h["id"]))
        hub = ranked[0]
        return self._fly(spec, x, y, hub["x"], hub["y"], HUB_R, k, weight)[1]

    def _need(self, spec, x, y, drops, k=0, extra=0.0):
        """Battery for: all drops in order, then a safe hub. Includes margin.
        extra = weight on board that is not dropped on these legs."""
        weight = sum(o["weight"] for o in drops) + extra
        total = 0.0
        for o in drops:
            ticks, used, x, y = self._fly(spec, x, y, o["x"], o["y"], DROP_R, k, weight)
            total += used + 0.75
            k = min(HORIZON, k + ticks + 1)
            weight = max(0.0, weight - o["weight"])
        total += self._exit_cost(spec, x, y, k, weight)
        return total * MARGIN_FRAC + MARGIN_ADD

    # -------------------------------------------------------------- dispatch
    def _trip(self, d, spec, hub, drops):
        """(value per tick, value) of loading `drops` at `hub`; fast straight-line estimate."""
        speed, base = spec
        t = self.t
        d1 = max(0.0, dist(d["x"], d["y"], hub["x"], hub["y"]) - HUB_R)
        t1 = math.ceil(d1 / speed)
        e1 = t1 * base + 0.035 * d1
        x, y = hub["x"], hub["y"]
        weight = sum(o["weight"] for o in drops)
        legs = []
        e2 = 0.0
        elapsed = 0
        for o in drops:
            seg = dist(x, y, o["x"], o["y"])
            n = math.ceil(max(0.0, seg - DROP_R) / speed)
            factor = 1.0
            for sx, sy, r in self.storms[min(HORIZON, t1 + elapsed)]:
                if segment_intersects_circle(x, y, o["x"], o["y"], sx, sy, r):
                    factor += 0.25
            for zx, zy, r, a, b in self.zones:
                if a <= t + t1 + elapsed + n and b >= t + t1 + elapsed and \
                        segment_intersects_circle(x, y, o["x"], o["y"], zx, zy, r):
                    factor += 0.2
            n = math.ceil(n * factor)
            e2 += (n * (base + 0.12 * weight) + 0.035 * seg) * factor
            elapsed += n + 1
            legs.append(elapsed)
            weight -= o["weight"]
            x, y = o["x"], o["y"]
        back = min(dist(x, y, h["x"], h["y"]) for h in self.hubs)
        t3 = math.ceil(back / speed)
        e3 = t3 * base + 0.035 * back
        need = (e2 + e3) * MARGIN_FRAC + MARGIN_ADD
        cap = d["max_battery"]
        wait = max(0.0, min(cap, need) - max(0.0, d["battery"] - e1)) / CHARGE_RATE
        if wait and not self._powered(hub["id"], t + t1):
            end = self.power[hub["id"]][1] or self.max_t
            wait += max(0, end - (t + t1))
        hop = 0.0
        if need > cap:                                   # needs a charging stop on the way
            hop = (need - cap) / CHARGE_RATE + 3
        start = t + t1 + math.ceil(wait)                  # LOAD tick
        value = 0.0
        for o, offset in zip(drops, legs):
            arrive = start + offset + math.ceil(hop)
            if arrive > o["expire_tick"] or arrive >= self.max_t:
                return 0.0, 0.0
            base_val = o["base_reward"] * PRIORITY_WEIGHT.get(o["priority"], 1.0) ** PRIORITY_POWER
            if o["perishable"]:
                first = o["first_loaded_tick"] if o["first_loaded_tick"] is not None else start
                base_val *= max(0.35, 1.0 - o["decay_rate"] * (arrive - first))
            if arrive + 1 >= o["deadline_tick"]:
                base_val *= LATE_FACTOR
            elif o["priority"] != "STANDARD":
                span = max(1, o["deadline_tick"] - o["spawn_tick"])
                base_val *= 1.0 + 0.086 * (o["deadline_tick"] - arrive) / span
            value += base_val
        busy = t1 + math.ceil(wait) + 1 + elapsed + hop + 0.6 * t3 + CHARGE_WEIGHT * (e1 + e2) / CHARGE_RATE
        return value / max(1.0, busy), value

    def _feasible(self, d, spec, o):
        """Can this order be flown on full batteries, directly or with one charging hop?"""
        cap = d["max_battery"]
        hub = self.hub_by_id[o["hub_id"]]
        if self._need(spec, hub["x"], hub["y"], [o]) <= cap:
            return True
        gap = dist(hub["x"], hub["y"], o["x"], o["y"])
        for h in self.hubs:
            if dist(h["x"], h["y"], o["x"], o["y"]) >= gap:
                continue
            used = self._fly(spec, hub["x"], hub["y"], h["x"], h["y"], HUB_R, 0, o["weight"])[1]
            if used * MARGIN_FRAC + MARGIN_ADD <= cap and self._need(spec, h["x"], h["y"], [o]) <= cap:
                return True
        return False

    def _dispatch(self, free, specs, available):
        claimed: set = set()
        options = {}
        for d in free:
            spec = specs[d["id"]]
            prev = self.jobs.get(d["id"], ())
            found = []
            for o in available:
                if o["weight"] > d["max_payload"]:
                    continue
                rate, _ = self._trip(d, spec, self.hub_by_id[o["hub_id"]], [o])
                if o["id"] in prev:
                    rate *= 1.12
                if rate > 0:
                    found.append((-rate, o["id"], o))
            found.sort(key=lambda f: f[:2])
            options[d["id"]] = found
        jobs = {}
        pending = {d["id"]: d for d in free}
        while pending:
            pick = None
            for did in sorted(pending):
                queue = options[did]
                while queue and (queue[0][1] in claimed or not self._feasible(
                        pending[did], specs[did], queue[0][2])):
                    queue.pop(0)
                for neg, oid, o in queue[:1]:
                    if oid not in claimed:
                        if pick is None or neg < pick[0]:
                            pick = (neg, did, o)
                        break
            if pick is None:
                break
            _, did, first = pick
            d = pending.pop(did)
            spec = specs[did]
            hub = self.hub_by_id[first["hub_id"]]
            batch = [first]
            claimed.add(first["id"])
            weight = first["weight"]
            rate = self._trip(d, spec, hub, batch)[0]
            pool = [o for _, oid, o in options[did]
                    if o["hub_id"] == hub["id"] and oid not in claimed][:BATCH_POOL]
            while pool and len(batch) < 5:
                best = None
                for o in pool:
                    if weight + o["weight"] > d["max_payload"]:
                        continue
                    for pos in range(len(batch) + 1):
                        trial = batch[:pos] + [o] + batch[pos:]
                        r = self._trip(d, spec, hub, trial)[0]
                        if r >= rate * BATCH_GAIN and (best is None or r > best[0]):
                            best = (r, o, trial)
                if best is None:
                    break
                rate, added, batch = best
                claimed.add(added["id"])
                weight += added["weight"]
                pool.remove(added)
            jobs[did] = (hub, batch)
        return jobs

    # ---------------------------------------------------------------- actions
    def _move(self, d, spec, gx, gy, stop, label):
        ax, ay, _, _, _ = self._step(spec, d["x"], d["y"], gx, gy, stop, 0, d["payload_weight"])
        if ax is None:
            return {"type": "IDLE", "drone_id": d["id"], "debug_label": "wait_nfz"}
        return {"type": "MOVE", "drone_id": d["id"], "x": ax, "y": ay, "debug_label": label[:32]}

    def _hub_here(self, d):
        for h in self.hubs:
            if dist(d["x"], d["y"], h["x"], h["y"]) <= HUB_R:
                return h
        return None

    def _refuge(self, d, spec, toward=None):
        """Best hub to charge at: reachable, powered, little queueing, on the way."""
        best = None
        for h in self.hubs:
            ticks, used, _, _ = self._fly(spec, d["x"], d["y"], h["x"], h["y"], HUB_R, 0, d["payload_weight"])
            reach = used <= d["battery"] - 0.5
            cost = ticks + 3.0 * max(0, self.queue.get(h["id"], 0) - h["charge_pads"] + 1)
            if not self._powered(h["id"], self.t + ticks):
                end = self.power[h["id"]][1] or self.max_t
                cost += max(0, end - self.t - ticks)
            if toward is not None:
                cost += dist(h["x"], h["y"], toward["x"], toward["y"]) / spec[0]
            key = (not reach, cost if reach else used, h["id"])
            if best is None or key < best[0]:
                best = (key, h)
        return best[1]

    def _go_charge(self, d, spec, hub, label="rtb"):
        if dist(d["x"], d["y"], hub["x"], hub["y"]) <= HUB_R:
            if not self._powered(hub["id"], self.t):
                return {"type": "IDLE", "drone_id": d["id"], "debug_label": "wait_power"}
            self.queue[hub["id"]] = self.queue.get(hub["id"], 0) + 1
            return {"type": "CHARGE", "drone_id": d["id"], "hub_id": hub["id"], "debug_label": label}
        return self._move(d, spec, hub["x"], hub["y"], HUB_R, label)

    def _carry(self, d, spec, orders):
        did = d["id"]
        cargo = [orders[i] for i in self.route.get(did, []) if i in d["cargo"] and i in orders]
        cargo += [orders[i] for i in d["cargo"] if i in orders and orders[i] not in cargo]
        if not cargo:
            return {"type": "IDLE", "drone_id": did}
        for o in cargo:
            if dist(d["x"], d["y"], o["x"], o["y"]) <= DROP_R:
                hot = self._zone_at(d["x"], d["y"], self.t)
                if not hot:
                    return {"type": "DELIVER", "drone_id": did, "order_id": o["id"], "debug_label": "deliver"}
        cargo.sort(key=lambda o: self._zone_at(o["x"], o["y"], self.t, -DROP_R) is not None)
        first = cargo[0]
        here = self._hub_here(d)
        zone = self._zone_at(first["x"], first["y"], self.t, -DROP_R)
        if zone and here:                        # drop point is closed: wait safely for free
            return self._go_charge(d, spec, here, "wait_drop_nfz")
        # fly to the next drop only if a safe hub is still reachable afterwards
        rest = max(0.0, d["payload_weight"] - first["weight"])
        need = self._need(spec, d["x"], d["y"], [first], extra=rest)
        if d["battery"] >= need:
            return self._move(d, spec, first["x"], first["y"], DROP_R, "to_drop" + str(len(cargo)))
        if here:
            full = d["max_battery"]
            need_here = self._need(spec, here["x"], here["y"], [first], extra=rest)
            if need_here <= full:
                return self._go_charge(d, spec, here, "charge_cargo")
            # too far even when full: hop through another hub
            hops = []
            for h in self.hubs:
                if h["id"] == here["id"]:
                    continue
                used = self._fly(spec, here["x"], here["y"], h["x"], h["y"], HUB_R, 0, d["payload_weight"])[1]
                if used * MARGIN_FRAC + MARGIN_ADD <= full:
                    hops.append((dist(h["x"], h["y"], first["x"], first["y"]), h["id"], used, h))
            hops.sort(key=lambda v: v[:2])
            if hops and hops[0][0] < dist(here["x"], here["y"], first["x"], first["y"]):
                _, _, used, h = hops[0]
                if d["battery"] >= used * MARGIN_FRAC + MARGIN_ADD:
                    return self._move(d, spec, h["x"], h["y"], HUB_R, "hop_" + h["id"])
                return self._go_charge(d, spec, here, "charge_hop")
            if d["battery"] < full - 0.5:
                return self._go_charge(d, spec, here, "charge_full")
            return self._move(d, spec, first["x"], first["y"], DROP_R, "stretch")
        return self._go_charge(d, spec, self._refuge(d, spec, first), "divert_charge")

    def _free(self, d, spec, job, available):
        did = d["id"]
        here = self._hub_here(d)
        if job is None:
            if here:
                if d["battery"] < d["max_battery"] - 0.5 and self._powered(here["id"], self.t):
                    return self._go_charge(d, spec, here, "top_up")
                return {"type": "IDLE", "drone_id": did, "debug_label": "idle"}
            return self._go_charge(d, spec, self._refuge(d, spec), "rtb")
        hub, batch = job
        if here and here["id"] == hub["id"]:
            rest = sum(o["weight"] for o in batch[1:])
            need = self._need(spec, hub["x"], hub["y"], batch[:1], extra=rest)
            if len(batch) > 1:
                whole = self._need(spec, hub["x"], hub["y"], batch)
                if whole <= d["max_battery"]:
                    need = whole
            need = min(need, d["max_battery"] - 0.5)
            if d["battery"] >= need:
                self.route[did] = [o["id"] for o in batch]
                return {"type": "LOAD", "drone_id": did, "hub_id": hub["id"],
                        "order_ids": [o["id"] for o in batch], "debug_label": "load" + str(len(batch))}
            return self._go_charge(d, spec, hub, "charge_job")
        used = self._fly(spec, d["x"], d["y"], hub["x"], hub["y"], HUB_R, 0, 0.0)[1]
        if d["battery"] >= used * MARGIN_FRAC + MARGIN_ADD:
            return self._move(d, spec, hub["x"], hub["y"], HUB_R, "fetch_" + hub["id"])
        return self._go_charge(d, spec, here or self._refuge(d, spec, hub), "charge_fetch")

    def _recon(self, state, free, specs):
        """Send one free drone to sweep each active recon zone."""
        actions = {}
        for zone in state["recon_zones"]:
            zid = zone["id"]
            if self.t > self.max_t - 45 or not zone.get("hidden_order_count"):
                continue
            best = None
            for d in free:
                if d["id"] in actions:
                    continue
                spec = specs[d["id"]]
                reach = d["sensor_radius"] - 14.0
                gap = dist(d["x"], d["y"], zone["x"], zone["y"])
                frac = max(0.0, gap - reach) / max(gap, 1e-9)
                px = d["x"] + (zone["x"] - d["x"]) * frac
                py = d["y"] + (zone["y"] - d["y"]) * frac
                ticks, used, ex, ey = self._fly(spec, d["x"], d["y"], px, py, 8.0, 0, 0.0)
                need = (used + self._exit_cost(spec, ex, ey, min(HORIZON, ticks))) * MARGIN_FRAC + MARGIN_ADD
                if need > d["battery"] or self.t + ticks > zone["expire_tick"]:
                    continue
                key = (ticks - (4 if self.scan.get(zid) == d["id"] else 0), d["id"])
                if best is None or key < best[0]:
                    best = (key, d, spec, px, py)
            if best:
                _, d, spec, px, py = best
                self.scan[zid] = d["id"]
                actions[d["id"]] = self._move(d, spec, px, py, 6.0, "scan_" + zid)
        return actions

    def decide(self, state: dict) -> list[dict]:
        self._build_env(state)
        self.cache: dict = {}
        self.queue: dict = {}
        orders = {o["id"]: o for o in state["orders"]}
        available = [o for o in state["orders"] if o["status"] == "AVAILABLE"]
        drones = [d for d in state["drones"] if not d["crashed"]]
        specs = {d["id"]: (DRONE_SPECS[d["drone_class"]]["max_speed"],
                           DRONE_SPECS[d["drone_class"]]["base_drain"]) for d in drones}
        free = [d for d in drones if not d["cargo"]]
        chosen = self._recon(state, free, specs) if USE_RECON else {}
        jobs = self._dispatch([d for d in free if d["id"] not in chosen], specs, available)
        self.jobs = {did: tuple(o["id"] for o in batch) for did, (_, batch) in jobs.items()}
        actions = []
        for d in drones:
            did = d["id"]
            if did in chosen:
                act = chosen[did]
            elif d["cargo"]:
                act = self._carry(d, specs[did], orders)
            else:
                act = self._free(d, specs[did], jobs.get(did), available)
            actions.append(act)
        return actions
