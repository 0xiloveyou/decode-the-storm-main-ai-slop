#!/usr/bin/env python3
"""Show fleet draft composition for candidate weight settings on each budget."""
import itertools

BUDGETS = [("pub_01", 1000), ("pub_02", 1050), ("pub_03", 1000), ("pub_04", 1100),
           ("hard_05", 800), ("hard_06", 800), ("hard_07", 520), ("hard_08", 760),
           ("hard_09", 790), ("hard_10", 680)]
COSTS = {"S": 80, "R": 110, "H": 150}


def draft(ws, wr, wh, decay, budget):
    best = None
    for ns in range(0, 15):
        for nr in range(0, 15 - ns):
            for nh in range(0, 15 - ns - nr):
                n = ns + nr + nh
                if n < 1:
                    continue
                cost = ns * 80 + nr * 110 + nh * 150
                if cost > budget:
                    continue
                val = 0.0
                for cnt, w in ((ns, ws), (nr, wr), (nh, wh)):
                    if cnt:
                        val += w * (1 - decay ** cnt) / (1 - decay)
                key = (round(val, 6), cost, n, -nh, -nr, -ns)
                if best is None or key > best[0]:
                    best = (key, ns, nr, nh)
    _, ns, nr, nh = best
    return f"{ns}/{nr}/{nh}", ns * 80 + nr * 110 + nh * 150


if __name__ == "__main__":
    CANDIDATES = [
        (1.00, 1.10, 1.00, 0.85),
        (1.05, 1.20, 0.80, 0.80),
        (1.05, 1.25, 0.75, 0.78),
        (1.00, 1.20, 0.85, 0.82),
        (1.10, 1.25, 0.85, 0.80),
        (0.95, 1.00, 1.45, 0.90),
        (0.95, 1.00, 1.35, 0.88),
        (1.00, 1.00, 1.30, 0.90),
        (0.90, 1.00, 1.40, 0.90),
        (1.00, 1.05, 1.40, 0.90),
        (0.95, 0.95, 1.50, 0.90),
    ]
    for ws, wr, wh, dc in CANDIDATES:
        row = [f"{k}:{draft(ws, wr, wh, dc, b)[0]}" for k, b in BUDGETS]
        print(f"ws={ws} wr={wr} wh={wh} decay={dc}: " + " ".join(row))
