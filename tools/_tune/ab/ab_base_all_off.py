"""Aegis: safe, throughput-oriented fleet controller for Decode the Storm.

Original implementation built around four ideas:
  1. Exact one-step physics with tangent-waypoint routing around storms and
     no-fly zones (NFZs), rolled out over whole legs to predict time and energy.
  2. Hard legality checks so a drone never enters an NFZ (active or activating
     next tick) unless it is safely docked at a hub.
  3. Energy-feasible execution: every departure is backed by a simulated
     drop-and-return budget; shortfalls divert to a powered refuge hub or hop
     via another hub while carrying cargo.
  4. Value-per-tick dispatch with persistent jobs, batching at a common hub,
     recon sweeps and a budget-enumerating fleet drafter.
"""

from __future__ import annotations

import math

from skyfleet.helpers import DRONE_SPECS, segment_intersects_circle

# ------------------------------- tunables ---------------------------------
FLEET_W_SCOUT = 1.00
FLEET_W_RUNNER = 1.10
FLEET_W_HEAVY = 1.00
FLEET_DECAY = 0.85
FLEET_PAD_SPREAD = True

EARLY_K = 0.0857
LATE_VALUE = 0.3214
BATT_MULT = 1.10
BATT_ADD = 2.5
DROP_E = 0.7

HYSTERESIS = 1.08
BATCH_GAIN = 0.90
MAX_BATCH = 5
POOL_LIMIT = 14

USE_RECON = True
RECON_K = 0.55

STORM_HIT_PEN = 60.0
CONT_PEN = 1.5
SCAN_FRAC = 12.0
RELOC_WAIT = 8

# v2 changes: switch each one off to measure its effect on its own.
FIX_ARRIVAL_BATTERY = False
TRIM_BATCH = False
REFUGE_TOWARD = False
SCAN_STICKY = False
TOWARD_W = 0.35
SCAN_BONUS = 4.0
# --------------------------------------------------------------------------

PRIO = {"CRITICAL": 4.0, "URGENT": 2.0, "STANDARD": 1.0}
HUB_R = 24.0
HUB_STOP = 23.0
DROP_R = 19.9
DROP_STOP = 18.8
CHARGE_RATE = 9.0
HORIZON = 110
MAX_FLY = 96
FAIL_E = 1.0e6

TURNS = (
    0.0,
    0.16, -0.16, 0.34, -0.34, 0.54, -0.54, 0.78, -0.78,
    1.05, -1.05, 1.36, -1.36, 1.72, -1.72, 2.15, -2.15,
    2.65, -2.65, 3.14159,
)


def _dist(ax: float, ay: float, bx: float, by: float) -> float:
    return math.hypot(bx - ax, by - ay)


class SkyFleetController:
    def __init__(self, config: dict) -> None:
        self.hubs0 = [dict(h) for h in config["hubs"]]
        self.prev_job: dict = {}
        self.route: dict = {}
        self.ban: dict = {}
        self.last_dir: dict = {}
        self.cache: dict = {}
        self.plan_cache: dict = {}
        self.power: dict = {}
        self.zones: list = []
        self.recon_map: dict = {}
        self.prev_scan: dict = {}

    # ------------------------------------------------------------- fleet draft
    def select_fleet(self, config: dict) -> list[dict] | None:
        budget = int(config["fleet_budget"])
        limit = int(config["max_fleet_size"])
        costs = {k: int(DRONE_SPECS[k]["cost"]) for k in ("SCOUT", "RUNNER", "HEAVY")}
        hubs = config["hubs"]
        weights = {"SCOUT": FLEET_W_SCOUT, "RUNNER": FLEET_W_RUNNER, "HEAVY": FLEET_W_HEAVY}
        best = None
        for ns in range(0, limit + 1):
            for nr in range(0, limit - ns + 1):
                for nh in range(0, limit - ns - nr + 1):
                    n = ns + nr + nh
                    if n < 1:
                        continue
                    cost = ns * costs["SCOUT"] + nr * costs["RUNNER"] + nh * costs["HEAVY"]
                    if cost > budget:
                        continue
                    val = 0.0
                    if ns:
                        val += weights["SCOUT"] * (1.0 - FLEET_DECAY ** ns) / (1.0 - FLEET_DECAY)
                    if nr:
                        val += weights["RUNNER"] * (1.0 - FLEET_DECAY ** nr) / (1.0 - FLEET_DECAY)
                    if nh:
                        val += weights["HEAVY"] * (1.0 - FLEET_DECAY ** nh) / (1.0 - FLEET_DECAY)
                    key = (round(val, 6), cost, n, -nh, -nr, -ns)
                    if best is None or key > best[0]:
                        best = (key, ns, nr, nh)
        if best is None:
            return None
        _, ns, nr, nh = best
        classes = ["SCOUT"] * ns + ["RUNNER"] * nr + ["HEAVY"] * nh
        load = {h["id"]: 0 for h in hubs}
        draft = []
        for cls in classes:
            def hkey(h):
                if FLEET_PAD_SPREAD:
                    pads = max(1, int(h.get("charge_pads", 1)))
                    return ((load[h["id"]] + 1) / pads, load[h["id"]], h["id"])
                return (load[h["id"]], h["id"])

            hub = min(hubs, key=hkey)
            load[hub["id"]] += 1
            draft.append({"drone_class": cls, "home_hub": hub["id"]})
        return draft

    # ------------------------------------------------------------- environment
    def _build_env(self, state: dict) -> None:
        self.t = int(state["tick"])
        self.max_t = int(state["max_ticks"])
        self.hubs = state["hubs"]
        self.hub_map = {h["id"]: h for h in self.hubs}

        fc = sorted(state.get("wind_forecast", []), key=lambda w: w["tick"])
        wx = float(state["wind"]["vx"])
        wy = float(state["wind"]["vy"])
        self.wx = [0.0] * (HORIZON + 2)
        self.wy = [0.0] * (HORIZON + 2)
        fi = 0
        for k in range(HORIZON + 2):
            tk = self.t + k
            while fi < len(fc) and fc[fi]["tick"] <= tk:
                wx = float(fc[fi]["vx"])
                wy = float(fc[fi]["vy"])
                fi += 1
            self.wx[k] = wx
            self.wy[k] = wy

        self.storms = [[] for _ in range(HORIZON + 1)]
        for s in state.get("storms", []):
            x = float(s["x"])
            y = float(s["y"])
            vx = float(s["vx"])
            vy = float(s["vy"])
            base = float(s.get("base_radius", s["radius"]))
            cur = float(s["radius"])
            target = float(s.get("target_radius", cur))
            status = s.get("surge_status", "CALM")
            for k in range(HORIZON + 1):
                if k == 0:
                    r = cur
                elif status == "SURGE":
                    r = target if k <= 58 else base
                elif status == "WARNING":
                    r = target if 8 <= k <= 66 else base
                else:
                    r = base
                self.storms[k].append((x, y, r))
                if k < HORIZON:
                    nx = x + vx + 0.15 * self.wx[k + 1]
                    ny = y + vy + 0.15 * self.wy[k + 1]
                    if nx < 0.0:
                        nx = -nx
                        vx = -vx
                    elif nx > 1000.0:
                        nx = 2000.0 - nx
                        vx = -vx
                    if ny < 0.0:
                        ny = -ny
                        vy = -vy
                    elif ny > 1000.0:
                        ny = 2000.0 - ny
                        vy = -vy
                    x = max(0.0, min(1000.0, nx))
                    y = max(0.0, min(1000.0, ny))

        self.zones = []
        for z in state.get("no_fly_zones", []):
            self.zones.append(
                (
                    float(z["x"]),
                    float(z["y"]),
                    float(z["radius"]),
                    int(z["start_tick"]),
                    int(z["end_tick"]),
                    str(z.get("id", "")),
                )
            )
        self.power = {}
        for h in self.hubs:
            status = h.get("power_status", "ONLINE")
            if status == "OUTAGE":
                self.power[h["id"]] = (self.t, h.get("blackout_end"))
            elif status == "WARNING":
                bi = h.get("blackout_in")
                self.power[h["id"]] = (self.t + int(bi if bi is not None else 0), h.get("blackout_end"))
            else:
                self.power[h["id"]] = None
        self.recon_map = {z["id"]: z for z in state.get("recon_zones", [])}

    def _powered(self, hub_id: str, tick: int) -> bool:
        p = self.power.get(hub_id)
        if p is None:
            return True
        bs, be = p
        if tick < bs:
            return True
        if be is None:
            return False
        return tick > be

    def _charge_finish(self, hub_id: str, start: int, deficit: float) -> int:
        """First tick at which `deficit` battery has been charged from `start`."""
        if deficit <= 1e-9:
            return start
        need = int(math.ceil((deficit - 1e-9) / CHARGE_RATE))
        cur = start
        got = 0
        guard = 0
        p = self.power.get(hub_id)
        while got < need and guard < 700:
            guard += 1
            if p is not None:
                bs, be = p
                if be is None:
                    be = 10 ** 9
                if bs <= cur <= be:
                    cur = be + 1
                    continue
            got += 1
            cur += 1
        return cur

    def _hub_here(self, d: dict):
        x, y = d["x"], d["y"]
        for h in self.hubs:
            if _dist(x, y, h["x"], h["y"]) <= HUB_R:
                return h
        return None

    def _near_hub(self, x: float, y: float, shrink: float = 0.6) -> bool:
        for h in self.hubs:
            if _dist(x, y, h["x"], h["y"]) <= HUB_R - shrink:
                return True
        return False

    def _in_active(self, x: float, y: float, tick: int) -> bool:
        for zx, zy, zr, a, b, _zid in self.zones:
            if a <= tick <= b and (x - zx) ** 2 + (y - zy) ** 2 <= zr * zr:
                return True
        return False

    def _zone_bad(self, x: float, y: float, tick: int, margin: float = 8.0, look: int = 3) -> bool:
        """True when (x,y) lies inside a zone active at `tick` or activating within `look` ticks."""
        for zx, zy, zr, a, b, _zid in self.zones:
            if a <= tick + look and b >= tick:
                rr = zr + margin
                if (x - zx) ** 2 + (y - zy) ** 2 <= rr * rr:
                    return True
        return False

    # --------------------------------------------------------------- exact move
    def _make_move(self, spec, x, y, ux, uy, k):
        """Wind-compensated aim along (ux,uy); returns (ax, ay, nx, ny, eff)."""
        speed, _base = spec
        kk = k if k < HORIZON else HORIZON
        wx = self.wx[kk]
        wy = self.wy[kk]
        wdx = 0.35 * wx
        wdy = 0.35 * wy
        eff = speed
        for sx, sy, r in self.storms[kk]:
            if (x - sx) ** 2 + (y - sy) ** 2 <= r * r:
                eff *= 0.55
                break
        if self.zones:
            T = self.t + k
            for zx, zy, zr, a, b, _zid in self.zones:
                if a <= T <= b and (x - zx) ** 2 + (y - zy) ** 2 <= zr * zr:
                    eff *= 0.5
                    break
        dot = ux * wdx + uy * wdy
        ww = wdx * wdx + wdy * wdy
        disc = dot * dot - ww + eff * eff
        if disc > 0.0:
            want = dot + math.sqrt(disc)
        else:
            want = max(0.0, dot)
        qx = ux * want - wdx
        qy = uy * want - wdy
        ql = math.hypot(qx, qy)
        if ql > eff and ql > 1e-9:
            sc = eff / ql
            qx *= sc
            qy *= sc
        ax = min(1000.0, max(0.0, x + qx))
        ay = min(1000.0, max(0.0, y + qy))
        ox = ax - x
        oy = ay - y
        ol = math.hypot(ox, oy)
        if ol > eff and ol > 1e-9:
            sc = eff / ol
            ox *= sc
            oy *= sc
        nx = min(1000.0, max(0.0, x + ox + wdx))
        ny = min(1000.0, max(0.0, y + oy + wdy))
        return ax, ay, nx, ny, eff

    def _eval_move(self, spec, x, y, ux, uy, k, weight, bypass=False):
        """Exact engine step + NFZ legality. Returns (ax, ay, nx, ny, drain, sh) or None.

        With ``bypass`` a step that starts inside an already-active zone is
        allowed (it cannot avoid one violation) so the drone can escape instead
        of hovering in place until its battery runs out.
        """
        kk = k if k < HORIZON else HORIZON
        T = self.t + k
        ax, ay, nx, ny, _eff = self._make_move(spec, x, y, ux, uy, k)
        escaped = False
        for zx, zy, zr, a, b, _zid in self.zones:
            if a <= T <= b:
                if (x - zx) ** 2 + (y - zy) ** 2 <= zr * zr:
                    if bypass:
                        escaped = True
                        continue
                    return None
                if segment_intersects_circle(x, y, nx, ny, zx, zy, zr + 0.3):
                    return None
            elif T < a <= T + 1:
                if (nx - zx) ** 2 + (ny - zy) ** 2 <= (zr + 0.7) ** 2 and not self._near_hub(nx, ny, 0.6):
                    return None
        ad = math.hypot(nx - x, ny - y)
        sh = False
        for sx, sy, r in self.storms[kk]:
            if segment_intersects_circle(x, y, nx, ny, sx, sy, r):
                sh = True
                break
        drain = (spec[1] + 0.035 * ad + 0.12 * weight) * (2.4 if sh else 1.0)
        if escaped:
            drain += 6.0
        return ax, ay, nx, ny, drain, sh

    # ------------------------------------------------------------- waypoint route
    def _route_waypoint(self, x, y, gx, gy, k, span):
        T = self.t + k
        kk = k if k < HORIZON else HORIZON
        circles = []
        for zx, zy, zr, a, b, _zid in self.zones:
            if a <= T + span + 2 and b >= T:
                circles.append((zx, zy, zr + 10.0))
        ds_list = (0, span // 2, span)
        for ds in ds_list:
            kk2 = kk + ds
            if kk2 > HORIZON:
                kk2 = HORIZON
            for sx, sy, r in self.storms[kk2]:
                circles.append((sx, sy, r + 9.0))
        if not circles:
            return gx, gy
        tx, ty = gx, gy
        for _ in range(2):
            best = None
            for cx, cy, r in circles:
                if (gx - cx) ** 2 + (gy - cy) ** 2 <= r * r:
                    continue
                if (x - cx) ** 2 + (y - cy) ** 2 <= r * r:
                    continue
                if segment_intersects_circle(x, y, tx, ty, cx, cy, r):
                    d = _dist(x, y, cx, cy)
                    if best is None or d < best[0] - 1e-9:
                        best = (d, cx, cy, r)
            if best is None:
                break
            d, cx, cy, r = best
            theta = math.atan2(cy - y, cx - x)
            alpha = math.asin(min(0.999, r / max(d, 1e-6))) + 0.07
            cross = (tx - x) * (cy - y) - (ty - y) * (cx - x)
            side = -1.0 if cross >= 0.0 else 1.0
            leg = max(math.sqrt(max(0.0, d * d - r * r)), 0.75 * r)
            moved = False
            for sgn in (side, -side):
                ang = theta + sgn * alpha
                wx = x + math.cos(ang) * leg
                wy = y + math.sin(ang) * leg
                if 0.0 <= wx <= 1000.0 and 0.0 <= wy <= 1000.0:
                    tx, ty = wx, wy
                    moved = True
                    break
            if not moved:
                break
        return tx, ty

    def _choose_step(self, spec, x, y, gx, gy, stop, k, weight, prev_dir=None):
        """Pick one safe step toward (gx,gy). Returns (ax,ay,nx,ny,drain,sh,ux,uy) or None."""
        if _dist(x, y, gx, gy) <= stop + 0.02:
            return None
        kk = k if k < HORIZON else HORIZON
        T = self.t + k
        speed = spec[0]
        span = int(max(0.0, _dist(x, y, gx, gy) - stop) / max(5.0, speed * 0.5)) + 1
        if span < 2:
            span = 2
        elif span > 26:
            span = 26
        wx_, wy_ = self._route_waypoint(x, y, gx, gy, k, span)
        dx = wx_ - x
        dy = wy_ - y
        dl = math.hypot(dx, dy)
        if dl < 1e-6:
            dx = gx - x
            dy = gy - y
            dl = math.hypot(dx, dy)
            if dl < 1e-6:
                return None
        base_ux = dx / dl
        base_uy = dy / dl
        base_ang = math.atan2(base_uy, base_ux)
        k1 = kk + 1
        if k1 > HORIZON:
            k1 = HORIZON
        storms_next = self.storms[k1]
        kk_plus = kk + 1 if kk + 1 <= HORIZON else HORIZON
        # If the goal itself lies inside (or right next to) a storm, that storm
        # must be entered to arrive: do not treat it as an obstacle to avoid.
        goal_storm = []
        for sx, sy, r in storms_next:
            goal_storm.append((gx - sx) ** 2 + (gy - sy) ** 2 <= (r + 7.0) ** 2)
        any_goal_storm = False
        for flag in goal_storm:
            if flag:
                any_goal_storm = True
                break
        # Same idea for no-fly zones that contain a HUB goal: the final approach
        # to a refuge hub must not be pushed away by the look-ahead soft penalty.
        # Drop/scan goals never get this exception: being caught inside a zone
        # that activates around a drop point is lethal.
        goal_is_hub = stop >= HUB_STOP - 0.01
        zone_goal = []
        for zx, zy, zr, a, b, _zid in self.zones:
            zone_goal.append(
                goal_is_hub and (gx - zx) ** 2 + (gy - zy) ** 2 <= (zr + 7.0) ** 2
            )
        start_in_zone = False
        if self.zones:
            for zx, zy, zr, a, b, _zid in self.zones:
                if a <= T <= b and (x - zx) ** 2 + (y - zy) ** 2 <= zr * zr:
                    start_in_zone = True
                    break
        bypass = start_in_zone

        res0 = self._eval_move(spec, x, y, base_ux, base_uy, k, weight, bypass=bypass)
        if res0 is not None:
            ax, ay, nx, ny, drain, sh = res0
            clean = True
            if sh and not any_goal_storm:
                clean = False
            if start_in_zone:
                clean = False
            if clean and not any_goal_storm:
                for sx, sy, r in storms_next:
                    if (nx - sx) ** 2 + (ny - sy) ** 2 <= (r + 5.0) ** 2:
                        clean = False
                        break
            if clean and self.zones:
                for zi, (zx, zy, zr, a, b, _zid) in enumerate(self.zones):
                    if zone_goal[zi]:
                        continue
                    if T < a <= T + 8 and b >= T + 1:
                        if (nx - zx) ** 2 + (ny - zy) ** 2 <= (zr + 7.0) ** 2 and not self._near_hub(nx, ny, 0.6):
                            clean = False
                            break
            if clean:
                return ax, ay, nx, ny, drain, sh, base_ux, base_uy

        best = None
        for turn in TURNS:
            if turn == 0.0:
                if res0 is None:
                    continue
                ax, ay, nx, ny, drain, sh = res0
                ux, uy = base_ux, base_uy
            else:
                ang = base_ang + turn
                ux = math.cos(ang)
                uy = math.sin(ang)
                res = self._eval_move(spec, x, y, ux, uy, k, weight, bypass=bypass)
                if res is None:
                    continue
                ax, ay, nx, ny, drain, sh = res
            score = _dist(nx, ny, gx, gy) + 0.12 * drain
            if sh and not any_goal_storm:
                score += STORM_HIT_PEN + 0.6 * drain
            for si, (sx, sy, r) in enumerate(storms_next):
                if goal_storm[si]:
                    continue
                ds = _dist(nx, ny, sx, sy)
                if ds < r + 6.0:
                    score += (r + 6.0 - ds) * 1.3
                    if ds <= r + 0.05:
                        score += 20.0
            if self.zones:
                for zi, (zx, zy, zr, a, b, _zid) in enumerate(self.zones):
                    if start_in_zone and a <= T <= b:
                        dz = _dist(nx, ny, zx, zy)
                        if dz < zr + 6.0:
                            score += (zr + 6.0 - dz) * 4.0
                        continue
                    if zone_goal[zi]:
                        continue
                    if T < a <= T + 8 and b >= T + 1:
                        dz = _dist(nx, ny, zx, zy)
                        if dz < zr + 7.0 and not self._near_hub(nx, ny, 0.6):
                            score += (zr + 7.0 - dz) * 1.6 * (1.0 - (a - T - 1) / 8.0)
            if prev_dir is not None:
                score += CONT_PEN * (1.0 - (ux * prev_dir[0] + uy * prev_dir[1]))
            if best is None or score < best[0] - 1e-9:
                best = (score, ax, ay, nx, ny, drain, sh, ux, uy)
        if best is None:
            return None
        return best[1], best[2], best[3], best[4], best[5], best[6], best[7], best[8]

    def _fly(self, spec, x, y, gx, gy, stop, k0, weight):
        """Roll out the steering policy to (gx,gy). Returns (ticks, energy, ex, ey, ok)."""
        key = (
            spec,
            round(x, 1),
            round(y, 1),
            round(gx, 1),
            round(gy, 1),
            round(stop, 2),
            k0,
            round(weight, 1),
        )
        hit = self.cache.get(key)
        if hit is not None:
            return hit
        sx, sy = x, y
        ticks = 0
        used = 0.0
        ok = False
        while ticks < MAX_FLY:
            if _dist(x, y, gx, gy) <= stop + 0.02:
                ok = True
                break
            k = k0 + ticks
            if k > HORIZON:
                break
            res = self._choose_step(spec, x, y, gx, gy, stop, k, weight)
            if res is None:
                break
            _ax, _ay, nx, ny, drain, _sh, _ux, _uy = res
            used += drain
            x, y = nx, ny
            ticks += 1
        if not ok and _dist(x, y, gx, gy) <= stop + 0.02:
            ok = True
        out = (ticks, used, x, y, ok)
        self.cache[key] = out
        return out

    def _exit_options(self, spec, x, y, k, weight):
        opts = []
        for h in self.hubs:
            ticks, used, _ex, _ey, ok = self._fly(spec, x, y, h["x"], h["y"], HUB_STOP, k, weight)
            if ok:
                powered = self._powered(h["id"], self.t + k + ticks)
                opts.append((used, ticks, h["id"], powered, h))
        return opts

    def _exit_min(self, spec, x, y, k, weight):
        """Cheapest exact exit energy; simulates the most promising hubs first."""
        ranked = []
        for h in self.hubs:
            n, e = self._leg_est(x, y, h["x"], h["y"], spec, weight, k, HUB_STOP)
            ranked.append((e, h["id"], h))
        ranked.sort(key=lambda v: (v[0], v[1]))
        best = FAIL_E
        for idx, (est, _hid, h) in enumerate(ranked):
            ticks, used, _ex, _ey, ok = self._fly(spec, x, y, h["x"], h["y"], HUB_STOP, k, weight)
            if ok and used < best:
                best = used
            if best < FAIL_E:
                if idx >= 1:
                    break
                nxt = ranked[idx + 1][0]
                if nxt > best * 1.12 + 1.0:
                    break
        return best

    def _exit_best(self, spec, x, y, k, weight):
        """(min energy, ticks of that exit) using the same top-hub shortlist."""
        ranked = []
        for h in self.hubs:
            n, e = self._leg_est(x, y, h["x"], h["y"], spec, weight, k, HUB_STOP)
            ranked.append((e, h["id"], h))
        ranked.sort(key=lambda v: (v[0], v[1]))
        best = None
        for idx, (est, _hid, h) in enumerate(ranked):
            ticks, used, _ex, _ey, ok = self._fly(spec, x, y, h["x"], h["y"], HUB_STOP, k, weight)
            if ok and (best is None or used < best[0] - 1e-9):
                best = (used, ticks)
            if best is not None:
                if idx >= 1:
                    break
                nxt = ranked[idx + 1][0]
                if nxt > best[0] * 1.12 + 1.0:
                    break
        return best

    # --------------------------------------------------------------- leg estimate
    def _leg_est(self, x1, y1, x2, y2, spec, weight, k0, stop):
        """Cheap straight-line-ish leg estimate for dispatch scoring only."""
        full = _dist(x1, y1, x2, y2)
        d = max(0.0, full - stop)
        if d <= 1e-9:
            return 0, 0.0
        k0 = max(0, min(HORIZON, int(k0)))
        ux = (x2 - x1) / full
        uy = (y2 - y1) / full
        sp = spec[0]
        n0 = max(1, int(math.ceil(d / max(sp, 1.0))))
        avg_wx = 0.0
        avg_wy = 0.0
        cnt = 0
        k_end = min(HORIZON, k0 + n0)
        dk = 1 if n0 <= 12 else max(1, n0 // 12)
        k = k0
        while k <= k_end:
            avg_wx += self.wx[k]
            avg_wy += self.wy[k]
            cnt += 1
            k += dk
        if cnt:
            avg_wx /= cnt
            avg_wy /= cnt
        sp_eff = max(4.5, sp + 0.35 * (avg_wx * ux + avg_wy * uy))
        n = max(1, int(math.ceil(d / sp_eff)))
        storm = False
        for frac in (0, 3, 6, 10):
            kk = min(HORIZON, k0 + (n * frac) // 10)
            for sx, sy, r in self.storms[kk]:
                if segment_intersects_circle(x1, y1, x2, y2, sx, sy, r):
                    storm = True
                    break
            if storm:
                break
        zone = False
        t_a = self.t + k0
        t_b = t_a + n
        for zx, zy, zr, a, b, _zid in self.zones:
            if a <= t_b and b >= t_a and segment_intersects_circle(x1, y1, x2, y2, zx, zy, zr):
                zone = True
                break
        n_eff = n
        if storm:
            n_eff = int(math.ceil(n_eff * 1.20))
        if zone:
            n_eff = int(math.ceil(n_eff * 1.25)) + 2
        energy = n_eff * (spec[1] + 0.12 * weight) + 0.035 * d
        if storm:
            energy *= 1.34
        if zone:
            energy *= 1.28
        return n_eff, energy

    # --------------------------------------------------------------- trip model
    def _eval_trip(self, d, spec, hub, seq):
        t = self.t
        maxb = d["max_battery"]
        bat = d["battery"]
        x, y = d["x"], d["y"]
        hx, hy = hub["x"], hub["y"]
        hid = hub["id"]
        here = self._hub_here(d)
        if here is not None and here["id"] == hid:
            travel_ticks = 0
            travel_e = 0.0
            arr_bat = bat
            arr_tick = t
        else:
            tt, te = self._leg_est(x, y, hx, hy, spec, 0.0, 0, HUB_STOP)
            travel_e = te
            need_travel = te * BATT_MULT + BATT_ADD
            if need_travel > maxb - 0.4:
                return None
            if bat < need_travel:
                if here is None:
                    return None
                target_b = min(maxb, need_travel)
                fin = self._charge_finish(here["id"], t, target_b - bat)
                wait = max(0, fin - t)
                arr_bat = max(bat, target_b)
            else:
                wait = 0
                arr_bat = bat
            if FIX_ARRIVAL_BATTERY:
                arr_bat = max(0.0, arr_bat - te)
            travel_ticks = tt + wait
            arr_tick = t + travel_ticks

        weight = sum(o["weight"] for o in seq)
        cur_x, cur_y = hx, hy
        tmp_k = arr_tick + 1 - t
        energy = 0.0
        offsets = []
        for o in seq:
            n, e = self._leg_est(cur_x, cur_y, o["x"], o["y"], spec, weight, tmp_k, DROP_STOP)
            energy += e + DROP_E
            arrival = tmp_k + n
            offsets.append(arrival)
            tmp_k = arrival + 1
            cur_x, cur_y = o["x"], o["y"]
            weight -= o["weight"]
        best_ret_e = FAIL_E
        best_ret_n = 0
        for h in self.hubs:
            n, e = self._leg_est(cur_x, cur_y, h["x"], h["y"], spec, max(0.0, weight), tmp_k, HUB_STOP)
            if e < best_ret_e:
                best_ret_e = e
                best_ret_n = n
        need = (energy + best_ret_e) * BATT_MULT + BATT_ADD
        if need > maxb - 0.3:
            return None
        if arr_bat < need:
            fin = self._charge_finish(hid, arr_tick, min(maxb, need) - arr_bat)
            load_tick = arr_tick + max(0, fin - arr_tick)
        else:
            load_tick = arr_tick
        if load_tick + offsets[-1] >= self.max_t:
            return None
        value = 0.0
        for o, off in zip(seq, offsets):
            arrival = load_tick + off
            if arrival >= self.max_t or arrival > o["expire_tick"]:
                return None
            if self._zone_bad(o["x"], o["y"], arrival):
                return None
            pw = PRIO.get(o["priority"], 1.0)
            fresh = 1.0
            if o.get("perishable", False):
                fl = o.get("first_loaded_tick")
                first = fl if fl is not None else load_tick
                fresh = max(
                    0.35,
                    min(1.0, 1.0 - float(o.get("decay_rate", 0.0)) * max(0, arrival - first)),
                )
            v = float(o["base_reward"]) * pw * fresh
            if arrival <= o["deadline_tick"]:
                if o["priority"] in ("CRITICAL", "URGENT"):
                    span = max(1, int(o["deadline_tick"]) - int(o.get("spawn_tick") or 0))
                    slack = max(0.0, min(1.0, (o["deadline_tick"] - arrival) / span))
                    v *= 1.0 + EARLY_K * slack
            else:
                v *= LATE_VALUE
            value += v
        busy = (load_tick + offsets[-1] + 1 + best_ret_n - t) + 0.65 * (travel_e + energy + best_ret_e) / CHARGE_RATE
        if busy < 1.0:
            busy = 1.0
        return (value / busy, value, need, load_tick)

    # ------------------------------------------------------------------ dispatch
    def _dispatch(self, free, specs, available, claimed_ids):
        claimed = set(claimed_ids)
        now = self.t
        options = {}
        for d in free:
            did = d["id"]
            spec = specs[did]
            prev = set(self.prev_job.get(did, ()))
            found = []
            for o in available:
                if o["weight"] > d["max_payload"] + 1e-9 or o["id"] in claimed:
                    continue
                if self.ban.get((did, o["id"]), 0) > now:
                    continue
                hub = self.hub_map.get(o["hub_id"])
                if hub is None:
                    continue
                meta = self._eval_trip(d, spec, hub, [o])
                if meta is None:
                    continue
                rate = meta[0]
                if o["id"] in prev:
                    rate *= HYSTERESIS
                if rate > 1e-9:
                    found.append((-rate, o["id"], o, hub))
            found.sort(key=lambda f: (f[0], f[1]))
            options[did] = found
        jobs = {}
        pending = {d["id"]: d for d in free}
        while pending:
            pick = None
            for did in sorted(pending):
                for neg, oid, o, hub in options.get(did, []):
                    if oid in claimed:
                        continue
                    cand = (neg, did, oid)
                    if pick is None or cand < pick[0]:
                        pick = (cand, did, o, hub)
                    break
            if pick is None:
                break
            _cand, did, first, hub = pick
            d = pending.pop(did)
            if first["id"] in claimed:
                continue
            spec = specs[did]
            prev = set(self.prev_job.get(did, ()))
            batch = [first]
            claimed.add(first["id"])
            best_meta = self._eval_trip(d, spec, hub, batch)
            if best_meta is None:
                continue
            rate = best_meta[0]
            weight = first["weight"]
            pool = []
            for neg, oid, o, ohub in options.get(did, []):
                if oid in claimed:
                    continue
                if ohub["id"] == hub["id"]:
                    pool.append(o)
                if len(pool) >= POOL_LIMIT:
                    break
            while pool and len(batch) < MAX_BATCH:
                best_add = None
                for o in pool:
                    if weight + o["weight"] > d["max_payload"] + 1e-9:
                        continue
                    for pos in range(len(batch) + 1):
                        trial = batch[:pos] + [o] + batch[pos:]
                        meta = self._eval_trip(d, spec, hub, trial)
                        if meta is None:
                            continue
                        r = meta[0]
                        if r >= rate * BATCH_GAIN:
                            if best_add is None or r > best_add[0] + 1e-12:
                                best_add = (r, o, trial, meta)
                if best_add is None:
                    break
                rate, added, batch, best_meta = best_add
                claimed.add(added["id"])
                weight += added["weight"]
                pool.remove(added)
            jobs[did] = (hub, batch, best_meta)
        return jobs

    # ------------------------------------------------------------------ refuge
    def _move_toward(self, d, spec, gx, gy, stop, label):
        did = d["id"]
        if self._hub_here(d) is not None and self._in_active(d["x"], d["y"], self.t):
            # Docked at a hub that currently sits inside an active NFZ: any move
            # would be a violation, so wait it out safely on the pad.
            return {"type": "IDLE", "drone_id": did, "debug_label": label[:32]}
        res = self._choose_step(
            spec,
            d["x"],
            d["y"],
            gx,
            gy,
            stop,
            0,
            d["payload_weight"],
            self.last_dir.get(did),
        )
        if res is None:
            return {"type": "IDLE", "drone_id": did, "debug_label": label[:32]}
        ax, ay, _nx, _ny, _drain, _sh, ux, uy = res
        self.last_dir[did] = (ux, uy)
        return {"type": "MOVE", "drone_id": did, "x": ax, "y": ay, "debug_label": label[:32]}

    def _charge_or_wait(self, d, spec, hub, label):
        hid = hub["id"]
        if self._powered(hid, self.t):
            if d["battery"] < d["max_battery"] - 0.25:
                return {"type": "CHARGE", "drone_id": d["id"], "hub_id": hid, "debug_label": label[:32]}
            return {"type": "IDLE", "drone_id": d["id"], "debug_label": label[:32]}
        p = self.power.get(hid)
        end = p[1] if p is not None else None
        wait_left = 999 if end is None else max(0, end - self.t + 1)
        if wait_left > RELOC_WAIT:
            best = None
            for h in self.hubs:
                if h["id"] == hid:
                    continue
                ticks, used, _ex, _ey, ok = self._fly(
                    spec, d["x"], d["y"], h["x"], h["y"], HUB_STOP, 0, d["payload_weight"]
                )
                if not ok:
                    continue
                if used * 1.04 + 0.7 > d["battery"]:
                    continue
                arr = self.t + ticks
                pow_arr = self._powered(h["id"], arr)
                pow_soon = pow_arr or self._powered(h["id"], arr + 4)
                if not pow_soon:
                    continue
                score = used + 0.3 * ticks + (0.0 if pow_arr else 8.0)
                key = (score, ticks, h["id"])
                if best is None or key < best[0]:
                    best = (key, h, ticks)
            if best is not None and best[2] + 2 < wait_left + 1:
                h = best[1]
                return self._move_toward(d, spec, h["x"], h["y"], HUB_STOP, label[:18] + "_reloc")
        return {"type": "IDLE", "drone_id": d["id"], "debug_label": label[:32]}

    def _go_refuge(self, d, spec, toward=None, label="refuge"):
        x, y = d["x"], d["y"]
        here = self._hub_here(d)
        if here is not None:
            return self._charge_or_wait(d, spec, here, label)
        bat = d["battery"]
        opts = self._exit_options(spec, x, y, 0, d["payload_weight"])
        if not opts:
            h = min(self.hubs, key=lambda hh: (_dist(x, y, hh["x"], hh["y"]), hh["id"]))
            return self._move_toward(d, spec, h["x"], h["y"], HUB_STOP, label)
        reach = [o for o in opts if o[0] * 1.03 + 0.55 <= bat]
        if not reach:
            # Nothing is projected as reachable: head for the physically closest
            # hub rather than the lowest simulated energy (which may be far off).
            h = min(opts, key=lambda o: (_dist(x, y, o[4]["x"], o[4]["y"]), o[1], o[2]))[4]
            return self._move_toward(d, spec, h["x"], h["y"], HUB_STOP, label)
        cands = reach
        best = None
        for used, ticks, hid, powered, h in cands:
            score = used + 0.22 * ticks
            if not powered:
                p = self.power.get(hid)
                end = p[1] if p is not None else None
                if end is None:
                    score += 40.0
                else:
                    score += max(0, end - (self.t + ticks)) * 0.8 + 6.0
            if REFUGE_TOWARD and toward is not None:
                _n, onward = self._leg_est(
                    h["x"], h["y"], toward["x"], toward["y"], spec, d["payload_weight"], ticks, DROP_STOP
                )
                score += TOWARD_W * onward
            key = (score, used, ticks, hid)
            if best is None or key < best[0]:
                best = (key, h)
        h = best[1]
        return self._move_toward(d, spec, h["x"], h["y"], HUB_STOP, label)

    # ----------------------------------------------------------- exact route model
    def _exact_route(self, spec, x, y, seq, k0, w0):
        k = k0
        weight = w0 + sum(o["weight"] for o in seq)
        cur_x, cur_y = x, y
        total = 0.0
        arrivals = []
        for o in seq:
            ticks, used, ex, ey, ok = self._fly(spec, cur_x, cur_y, o["x"], o["y"], DROP_STOP, k, weight)
            if not ok:
                return None
            arrival = k + ticks
            total += used + DROP_E
            k = arrival + 1
            cur_x, cur_y = ex, ey
            weight = max(0.0, weight - o["weight"])
            arrivals.append((o, arrival))
        best_exit = self._exit_best(spec, cur_x, cur_y, k, weight)
        if best_exit is None:
            return None
        total += best_exit[0]
        return (total, arrivals, k + best_exit[1])

    def _route_value(self, arrivals):
        val = 0.0
        for o, arr_off in arrivals:
            arr = self.t + arr_off
            pw = PRIO.get(o["priority"], 1.0)
            fresh = 1.0
            if o.get("perishable", False):
                fl = o.get("first_loaded_tick")
                first = fl if fl is not None else self.t
                fresh = max(0.35, min(1.0, 1.0 - float(o.get("decay_rate", 0.0)) * max(0, arr - first)))
            v = float(o["base_reward"]) * pw * fresh
            if arr <= o["deadline_tick"]:
                if o["priority"] in ("CRITICAL", "URGENT"):
                    span = max(1, int(o["deadline_tick"]) - int(o.get("spawn_tick") or 0))
                    slack = max(0.0, min(1.0, (o["deadline_tick"] - arr) / span))
                    v *= 1.0 + EARLY_K * slack
            else:
                v *= LATE_VALUE
            val += v
        return val

    def _plan_load(self, d, spec, batch):
        """Choose a feasible subset/ordering to load; None when nothing fits."""
        x, y = d["x"], d["y"]
        w0 = max(0.0, d["payload_weight"])
        maxb = d["max_battery"]
        cands = [list(batch)]
        if len(batch) > 1:
            by_deadline = sorted(batch, key=lambda o: (o["deadline_tick"], -PRIO.get(o["priority"], 1.0), o["id"]))
            cands.append(by_deadline)
            by_value = sorted(
                batch,
                key=lambda o: (-PRIO.get(o["priority"], 1.0) * float(o["base_reward"]), o["deadline_tick"], o["id"]),
            )
            cands.append(by_value)
        best = None
        for seq in cands:
            res = self._exact_route(spec, x, y, seq, 1, w0)
            if res is None:
                continue
            need, arrivals, _end_k = res
            if need * BATT_MULT + BATT_ADD > maxb - 0.25:
                continue
            if any(self._zone_bad(o["x"], o["y"], arr) for o, arr in arrivals):
                continue
            val = self._route_value(arrivals)
            key = (round(val, 6), -need)
            if best is None or key > best[0]:
                best = (key, list(seq), need)
        if best is not None:
            return best[1], best[2]
        if TRIM_BATCH and len(batch) > 2:
            trimmed = self._trim_batch(d, spec, batch)
            if trimmed is not None:
                return trimmed
        # fallback: best feasible single order
        singles = sorted(batch, key=lambda o: (o["deadline_tick"], -PRIO.get(o["priority"], 1.0), o["id"]))
        best_single = None
        for o in singles:
            res = self._exact_route(spec, x, y, [o], 1, w0)
            if res is None:
                continue
            need, arrivals, _end_k = res
            if need * BATT_MULT + BATT_ADD > maxb - 0.25:
                continue
            if any(self._zone_bad(o["x"], o["y"], arr) for o, arr in arrivals):
                continue
            val = self._route_value(arrivals)
            key = (round(val, 6), -need)
            if best_single is None or key > best_single[0]:
                best_single = (key, [o], need)
        if best_single is not None:
            return best_single[1], best_single[2]
        return None

    def _trim_batch(self, d, spec, batch):
        """Best feasible sub-batch, removing as few orders as possible (min 2)."""
        w0 = max(0.0, d["payload_weight"])
        limit = d["max_battery"] - 0.25
        cur = list(batch)
        while len(cur) > 2:
            best = None
            weakest = None
            for i in range(len(cur)):
                seq = cur[:i] + cur[i + 1:]
                res = self._exact_route(spec, d["x"], d["y"], seq, 1, w0)
                if res is None:
                    continue
                need, arrivals, _end_k = res
                if weakest is None or need < weakest[0]:
                    weakest = (need, seq)
                if need * BATT_MULT + BATT_ADD > limit:
                    continue
                if any(self._zone_bad(o["x"], o["y"], arr) for o, arr in arrivals):
                    continue
                key = (round(self._route_value(arrivals), 6), -need)
                if best is None or key > best[0]:
                    best = (key, seq, need)
            if best is not None:
                return best[1], best[2]
            if weakest is None:
                return None
            cur = weakest[1]
        return None

    def _find_hop(self, d, spec, start_hub, target, cands):
        """Find an intermediate hub from which `target` is reachable on full battery."""
        x, y = d["x"], d["y"]
        weight = d["payload_weight"]
        maxb = d["max_battery"]
        w_rest = max(0.0, weight - target["weight"])
        best = None
        for h2 in self.hubs:
            if h2["id"] == start_hub["id"]:
                continue
            t1, e1, x1, y1, ok1 = self._fly(spec, x, y, h2["x"], h2["y"], HUB_STOP, 0, weight)
            if not ok1:
                continue
            if (e1 + DROP_E) * BATT_MULT + BATT_ADD > maxb - 0.25:
                continue
            k2 = t1 + 1
            t2, e2, x2, y2, ok2 = self._fly(spec, x1, y1, target["x"], target["y"], DROP_STOP, k2, weight)
            if not ok2:
                continue
            exit2 = self._exit_min(spec, x2, y2, k2 + t2, w_rest)
            need2 = (e2 + DROP_E + exit2) * BATT_MULT + BATT_ADD
            if need2 > maxb - 0.25:
                continue
            score = e1 + e2 + 0.05 * t1 + 0.02 * t2
            key = (score, e1, h2["id"])
            if best is None or key < best[0]:
                best = (key, h2, e1)
        return best

    # ------------------------------------------------------------------ actions
    def _act_cargo(self, d, spec, orders):
        did = d["id"]
        x, y = d["x"], d["y"]
        here = self._hub_here(d)
        cargo_ids = [i for i in self.route.get(did, []) if i in d["cargo"] and i in orders]
        cargo_ids += [i for i in d["cargo"] if i in orders and i not in cargo_ids]
        cargo = [orders[i] for i in cargo_ids]
        if not cargo:
            return None
        # 1) immediate delivery when in range and legal
        if here is not None or not self._in_active(x, y, self.t):
            hot = [o for o in cargo if _dist(x, y, o["x"], o["y"]) <= DROP_R]
            if hot:
                hot.sort(key=lambda o: (-PRIO.get(o["priority"], 1.0), o["deadline_tick"], o["id"]))
                return {"type": "DELIVER", "drone_id": did, "order_id": hot[0]["id"], "debug_label": "deliver"}
        # 2) skip drops currently inside an active NFZ
        cands = [o for o in cargo if not self._in_active(o["x"], o["y"], self.t)]
        if not cands:
            if here is not None:
                return self._charge_or_wait(d, spec, here, "wait_drop")
            return self._go_refuge(d, spec, label="wait_drop")
        # 3) pick first projectable target with enough battery
        target = None
        weight = d["payload_weight"]
        for o in cands:
            w_rest = max(0.0, weight - o["weight"])
            ticks, used, ex, ey, ok = self._fly(spec, x, y, o["x"], o["y"], DROP_STOP, 0, weight)
            if not ok:
                continue
            exit_e = self._exit_min(spec, ex, ey, ticks, w_rest)
            need = used + DROP_E + exit_e
            if (need * BATT_MULT + BATT_ADD) <= d["battery"] + 1e-9:
                target = o
                break
        if target is not None:
            return self._move_toward(
                d, spec, target["x"], target["y"], DROP_STOP, "to_drop_" + target["id"][-3:]
            )
        if here is not None:
            # full battery from here?
            full_ok = None
            for o in cands:
                w_rest = max(0.0, weight - o["weight"])
                ticks, used, ex, ey, ok = self._fly(
                    spec, here["x"], here["y"], o["x"], o["y"], DROP_STOP, 1, weight
                )
                if not ok:
                    continue
                exit_e = self._exit_min(spec, ex, ey, ticks + 1, w_rest)
                need = used + DROP_E + exit_e
                if (need * BATT_MULT + BATT_ADD) <= d["max_battery"] - 0.2:
                    full_ok = o
                    break
            if full_ok is not None:
                return self._charge_or_wait(d, spec, here, "charge_cargo")
            # need a hub hop
            for o in cands:
                hop = self._find_hop(d, spec, here, o, cands)
                if hop is None:
                    continue
                _key, h2, e1 = hop
                if d["battery"] >= (e1 + DROP_E) * BATT_MULT + BATT_ADD + 0.1 and _dist(
                    x, y, h2["x"], h2["y"]
                ) > HUB_STOP:
                    return self._move_toward(d, spec, h2["x"], h2["y"], HUB_STOP, "hop_" + h2["id"][:6])
                return self._charge_or_wait(d, spec, here, "charge_hop")
            return self._charge_or_wait(d, spec, here, "hold_cargo")
        # airborne and cannot finish target + exit: divert to a refuge hub
        return self._go_refuge(d, spec, toward=cands[0], label="divert")

    def _act_free(self, d, spec, job):
        did = d["id"]
        x, y = d["x"], d["y"]
        here = self._hub_here(d)
        bat = d["battery"]
        maxb = d["max_battery"]
        if job is None:
            if here is not None:
                if bat < maxb - 0.3:
                    return self._charge_or_wait(d, spec, here, "top_up")
                return {"type": "IDLE", "drone_id": did, "debug_label": "idle"}
            return self._go_refuge(d, spec, label="rtb")
        hub, batch, _meta = job
        hid = hub["id"]
        if here is not None and here["id"] == hid:
            if self._in_active(x, y, self.t):
                if bat < maxb - 0.3:
                    return self._charge_or_wait(d, spec, here, "wait_zone")
                return {"type": "IDLE", "drone_id": did, "debug_label": "wait_zone"}
            pkey = (did, tuple(o["id"] for o in batch), hid, self.t)
            cached = self.plan_cache.get(pkey)
            plan = None
            if cached is not None:
                by_id = {o["id"]: o for o in batch}
                if all(i in by_id for i in cached[0]):
                    plan = ([by_id[i] for i in cached[0]], cached[1])
            if plan is None:
                plan = self._plan_load(d, spec, batch)
                if plan is not None:
                    self.plan_cache[pkey] = (tuple(o["id"] for o in plan[0]), plan[1])
            if plan is None:
                for o in batch:
                    self.ban[(did, o["id"])] = self.t + 45
                self.prev_job.pop(did, None)
                self.plan_cache.pop(pkey, None)
                if bat < maxb - 0.3:
                    return self._charge_or_wait(d, spec, here, "charge_replan")
                return {"type": "IDLE", "drone_id": did, "debug_label": "replan"}
            chosen, need = plan
            req = need * BATT_MULT + BATT_ADD
            if bat >= req - 1e-6:
                ids = [o["id"] for o in chosen]
                self.route[did] = ids
                return {
                    "type": "LOAD",
                    "drone_id": did,
                    "hub_id": hid,
                    "order_ids": ids,
                    "debug_label": "load" + str(len(ids)),
                }
            if bat < maxb - 0.25:
                return self._charge_or_wait(d, spec, here, "charge_job")
            return {"type": "IDLE", "drone_id": did, "debug_label": "job_wait"}
        # travel toward the job hub
        ticks, used, _ex, _ey, ok = self._fly(spec, x, y, hub["x"], hub["y"], HUB_STOP, 0, 0.0)
        need_travel = used * BATT_MULT + BATT_ADD if ok else FAIL_E
        if ok and bat >= need_travel:
            return self._move_toward(d, spec, hub["x"], hub["y"], HUB_STOP, "to_hub_" + hid[:6])
        if here is not None:
            if ok and need_travel <= maxb - 0.25:
                if bat < maxb - 0.25:
                    return self._charge_or_wait(d, spec, here, "charge_fetch")
                return {"type": "IDLE", "drone_id": did, "debug_label": "fetch_wait"}
            for o in batch:
                self.ban[(did, o["id"])] = self.t + 25
            self.prev_job.pop(did, None)
            if bat < maxb - 0.25:
                return self._charge_or_wait(d, spec, here, "wait_fetch")
            return {"type": "IDLE", "drone_id": did, "debug_label": "fetch_bad"}
        return self._go_refuge(d, spec, toward=hub, label="charge_fetch")

    def _act_scan(self, d, spec, plan):
        did = d["id"]
        zid, zx, zy, stop = plan
        x, y = d["x"], d["y"]
        here = self._hub_here(d)
        if _dist(x, y, zx, zy) <= stop + 0.5:
            stop2 = max(0.0, stop - 8.0)
            return self._move_toward(d, spec, zx, zy, stop2, "scan_" + zid)
        ticks, used, ex, ey, ok = self._fly(spec, x, y, zx, zy, stop, 0, 0.0)
        if ok:
            exit_e = self._exit_min(spec, ex, ey, ticks, 0.0)
            need = used + exit_e
            if (need * BATT_MULT + BATT_ADD) <= d["battery"] + 1e-9:
                return self._move_toward(d, spec, zx, zy, stop, "scan_" + zid)
        if here is not None:
            if d["battery"] < d["max_battery"] - 0.25:
                return self._charge_or_wait(d, spec, here, "charge_scan")
            return None
        return self._go_refuge(d, spec, toward={"x": zx, "y": zy}, label="scan_rtb")

    def _assign_recon(self, state, free, specs, jobs):
        zones = [z for z in state.get("recon_zones", []) if z.get("hidden_order_count", 0) > 0]
        if not zones:
            return {}
        chosen = {}
        used = set()
        for z in sorted(zones, key=lambda z: (z["expire_tick"], z["id"])):
            if z["expire_tick"] <= self.t + 2:
                continue
            best = None
            for d in free:
                did = d["id"]
                if did in used:
                    continue
                spec = specs[did]
                sensor = float(d["sensor_radius"])
                stop = max(6.0, sensor - SCAN_FRAC)
                x, y = d["x"], d["y"]
                here = self._hub_here(d)
                ticks, used_e = self._leg_est(x, y, z["x"], z["y"], spec, 0.0, 0, stop)
                exit_e = FAIL_E
                for h in self.hubs:
                    _n, e2 = self._leg_est(z["x"], z["y"], h["x"], h["y"], spec, 0.0, ticks + 1, HUB_STOP)
                    if e2 < exit_e:
                        exit_e = e2
                need = (used_e + exit_e) * BATT_MULT + BATT_ADD
                if need > d["max_battery"] - 0.2:
                    continue
                wait = 0
                if d["battery"] < need:
                    if here is None:
                        continue
                    target_b = min(d["max_battery"], need)
                    fin = self._charge_finish(here["id"], self.t, target_b - d["battery"])
                    wait = max(0, fin - self.t)
                arrive = self.t + wait + ticks
                if arrive > z["expire_tick"]:
                    continue
                total = wait + ticks
                penalty = 0.0
                job = jobs.get(did)
                if job is not None:
                    rate = job[2][0]
                    penalty = RECON_K * rate * (total + 4)
                if SCAN_STICKY and self.prev_scan.get(z["id"]) == did:
                    penalty -= SCAN_BONUS
                key = (round(penalty + total + 0.25 * used_e, 6), did)
                if best is None or key < best[0]:
                    best = (key, did, (z["id"], z["x"], z["y"], stop))
            if best is not None:
                chosen[best[1]] = best[2]
                used.add(best[1])
                self.prev_scan[z["id"]] = best[1]
        return chosen

    # -------------------------------------------------------------------- decide
    def decide(self, state: dict) -> list[dict]:
        self._build_env(state)
        self.cache = {}
        if self.ban:
            self.ban = {k: v for k, v in self.ban.items() if v > self.t}
        orders = {o["id"]: o for o in state["orders"]}
        available = [o for o in state["orders"] if o["status"] == "AVAILABLE"]
        drones = [d for d in state["drones"] if not d["crashed"]]
        specs = {}
        for d in drones:
            sp = DRONE_SPECS[d["drone_class"]]
            specs[d["id"]] = (float(sp["max_speed"]), float(sp["base_drain"]))
        free = [d for d in drones if not d["cargo"]]
        jobs = self._dispatch(free, specs, available, set())
        scan_assign = {}
        if USE_RECON:
            scan_assign = self._assign_recon(state, free, specs, jobs)
            for did in scan_assign:
                jobs.pop(did, None)
        new_prev = {}
        for d in free:
            did = d["id"]
            if did in jobs:
                new_prev[did] = tuple(o["id"] for o in jobs[did][1])
        self.prev_job = new_prev

        actions = []
        for d in drones:
            did = d["id"]
            spec = specs[did]
            if d["cargo"]:
                act = self._act_cargo(d, spec, orders)
            elif did in scan_assign:
                act = self._act_scan(d, spec, scan_assign[did])
                if act is None:
                    act = self._act_free(d, spec, None)
            else:
                act = self._act_free(d, spec, jobs.get(did))
            if act is None:
                act = {"type": "IDLE", "drone_id": did}
            actions.append(act)
        live = {d["id"] for d in drones}
        for did in list(self.route.keys()):
            if did not in live:
                self.route.pop(did, None)
        for did in list(self.last_dir.keys()):
            if did not in live:
                self.last_dir.pop(did, None)
        if len(self.plan_cache) > 160:
            self.plan_cache = {k: v for k, v in list(self.plan_cache.items())[-80:]}
        return actions
