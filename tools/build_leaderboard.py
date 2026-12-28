#!/usr/bin/env python3
"""Build check1/index.html (static leaderboard) from the raw evaluation JSONs.

Inputs (all in check1/):
  raw_user.json    - 6 user bots from custom_bot/            (4 public + 6 custom maps)
  raw_mine.json    - 4 original bots from my_bots/           (4 public + 6 custom maps)
  raw_others.json  - new version/bot_aegis_v2.py + 10 check2 bots (4 public + 6 custom maps)
  raw_stress.json  - all 21 bots on the 5 check2 stress maps (reference set)
  check_check2_public.json - `run.py --check --all` results for the check2 bots
Optional: tools/_tune/ab_v2_results.json - A/B variants of new version/bot_aegis_v2.py
"""
from __future__ import annotations

import html
import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "check1"

SOURCES = (
    ("raw_user.json", "User"),
    ("raw_mine.json", "Mine"),
    ("raw_others.json", "Other"),
)

OWNER_OVERRIDE = {"bot_aegis_v2": "New version"}

OWNER_TAG = {
    "Mine": "mine-tag",
    "User": "user-tag",
    "New version": "new-tag",
    "Check2": "check2-tag",
}

MINE_CHECKED = {"bot_aegis", "bot_lancer", "bot_bulwark", "bot_aegis_v3", "bot_aegis_v2"}

NOTES = {
    # ---- my original bots -------------------------------------------------
    "bot_aegis": (
        "Mine (original v1)",
        "Balanced doctrine: exact-step physics with storm/NFZ tangent routing, full-leg rollout "
        "budgets, refuge diversion and hub-hop cargo relays, value-per-tick dispatch with batching "
        "and diminishing-returns fleet drafting (runner-leaning).",
    ),
    "bot_lancer": (
        "Mine (original)",
        "Light/tempo doctrine: discounts HEAVY hulls, prefers RUNNER/SCOUT pairs, caps batches at "
        "3 orders, tighter battery margins and higher early-arrival bonus weight to cycle hulls fast.",
    ),
    "bot_bulwark": (
        "Mine (original)",
        "Heavy-lift doctrine: values HEAVY hulls strongly, wide candidate pool with batches up to "
        "6 orders, thicker battery reserve, sticky job assignments and longer blackout patience.",
    ),
    "bot_aegis_v3": (
        "Mine (original, new v3)",
        "My one new version: original Aegis + two refinements kept from the A/B of the user's v2 "
        "proposal: (1) refuge choice also weighs the onward leg from each candidate hub to the "
        "objective (<code>TOWARD_W = 0.35</code>); (2) sticky recon assignment "
        "(<code>SCAN_BONUS = 4.0</code>). Excludes <code>FIX_ARRIVAL_BATTERY</code> (official 10-map "
        "465.85 vs 468.08) and <code>TRIM_BATCH</code> (never triggered on any map). "
        "Same safety guarantees: 0 crashes / 0 NFZ / 0 invalid.",
    ),
    # ---- user-supplied new version ---------------------------------------
    "bot_aegis_v2": (
        "New version (user-supplied, based on my Aegis)",
        "User's v2 proposal in <code>new version/</code>: original Aegis + 4 switchable changes "
        "(<code>FIX_ARRIVAL_BATTERY</code>, <code>TRIM_BATCH</code>, <code>REFUGE_TOWARD</code>, "
        "<code>SCAN_STICKY</code>). All four on: best of the variants on the 5 stress maps "
        "(618.18 vs 604.06) but below v1 on the official sets (public 624.64 vs 627.98, custom "
        "402.14 vs 406.90, 10-map 463.42 vs 468.08). 0 crashes / 0 NFZ / 0 invalid; passes "
        "<code>--check</code> on all 10 official maps.",
    ),
    # ---- check2 (ChatGPT) bots -------------------------------------------
    "improved_v3": (
        "Check2 (ChatGPT)",
        "Best check2 bot on its own 5 stress maps. Constant-tweaked copy of "
        "<code>custom_bot/improved5.py</code> (~93% identical; light fleet, "
        "<code>CHARGE_WEIGHT 0.5&rarr;0.3</code>, reserve/priority constants). On the official "
        "custom maps: 1 crash (<code>hard_06</code>), 7 NFZ hits (<code>hard_09</code>).",
    ),
    "improved_v2": (
        "Check2 (ChatGPT)",
        "Constant-tweaked copy of <code>custom_bot/improved5.py</code> (~93% identical), predecessor "
        "of improved_v3. Official custom maps: 1 crash, 7 NFZ hits.",
    ),
    "check2_bot_1": (
        "Check2 (ChatGPT)",
        "2-line constant tweak of <code>custom_bot/improved5.py</code> (~99.7% identical). "
        "Official custom maps: 0 crashes, 14 NFZ hits.",
    ),
    "check2_bot_2": (
        "Check2 (ChatGPT)",
        "3-line constant tweak of <code>custom_bot/improved5.py</code> (~99.5% identical). "
        "Official custom maps: 2 crashes, 53 NFZ hits.",
    ),
    "check2_bot_3": (
        "Check2 (ChatGPT)",
        "4-line constant tweak of <code>custom_bot/improved5.py</code> (~99.3% identical). "
        "Official custom maps: 2 crashes, 25 NFZ hits.",
    ),
    "stormbot_a": (
        "Check2 (ChatGPT)",
        "1-line constant tweak of <code>custom_bot/improved5.py</code> (~99.8% identical). "
        "Official custom maps: 0 crashes, 16 NFZ hits.",
    ),
    "stormbot_b": (
        "Check2 (ChatGPT)",
        "2-line constant tweak of <code>custom_bot/improved5.py</code> (~99.7% identical). "
        "Official custom maps: 1 crash, 35 NFZ hits.",
    ),
    "stormbot_c": (
        "Check2 (ChatGPT)",
        "2-line constant tweak of <code>custom_bot/improved5.py</code> (~99.7% identical). "
        "Official custom maps: 0 crashes, 20 NFZ hits.",
    ),
    "stormbot_d": (
        "Check2 (ChatGPT)",
        "3-line constant tweak of <code>custom_bot/improved5.py</code> (~99.5% identical). "
        "Official custom maps: 0 crashes, 31 NFZ hits.",
    ),
    "stormbot_e": (
        "Check2 (ChatGPT)",
        "3-line constant tweak of <code>custom_bot/improved5.py</code> (~99.5% identical). "
        "Official custom maps: 2 crashes, 48 NFZ hits.",
    ),
}

USER_NOTES = {
    "improved bot": "Existing user bot (first version).",
    "bot_v2": "Existing user bot.",
    "bot_v3": "Existing user bot.",
    "core": "Existing user bot.",
    "improved4": "Existing user bot.",
    "improved5": "Existing user bot (best of the original custom_bot/ set).",
}


def fmt(x: float, nd: int = 2) -> str:
    return f"{x:.{nd}f}"


def agg(scores: list[float]) -> float:
    return 0.70 * (sum(scores) / len(scores)) + 0.30 * min(scores)


def load_bots() -> tuple[list[dict], dict]:
    bots: list[dict] = []
    for fname, default_owner in SOURCES:
        data = json.loads((CHECK / fname).read_text(encoding="utf-8"))
        for b in data["bots"]:
            name = b["file"]
            owner = OWNER_OVERRIDE.get(name, default_owner)
            if owner == "Other":
                owner = "Check2"
            b["_owner"] = owner
            b["_source"] = fname
            b["_disp"] = b.get("bot") or (name + ".py")
            bots.append(b)

    stress = json.loads((CHECK / "raw_stress.json").read_text(encoding="utf-8"))
    smap = {b["file"]: b for b in stress["bots"]}
    for b in bots:
        sb = smap.get(b["file"])
        b["_stress"] = sb["aggregate_stress"] if sb else None
        b["_stress_results"] = sb["results"] if sb else {}

    check2_status: dict = {}
    cpath = CHECK / "check_check2_public.json"
    if cpath.exists():
        raw_status = json.loads(cpath.read_text(encoding="utf-8"))
        check2_status = {Path(k).stem: v for k, v in raw_status.items()}
    return bots, check2_status


def main() -> None:
    bots, check2_status = load_bots()

    raw = json.loads((CHECK / "raw_mine.json").read_text(encoding="utf-8"))
    pub_maps: list[str] = []
    custom_maps: list[str] = []
    for mp in raw["maps"]:
        stem = Path(mp).stem
        if mp.startswith("scenarios/"):
            pub_maps.append(stem)
        else:
            custom_maps.append(stem)
    stress_raw = json.loads((CHECK / "raw_stress.json").read_text(encoding="utf-8"))
    stress_maps = [Path(mp).stem for mp in stress_raw["maps"]]

    custom_agg = {b["file"]: b["aggregate_custom_map"] for b in bots}
    pub_agg = {b["file"]: b["aggregate_scenarios"] for b in bots}

    # Rank by custom Final, tie-break on public Final, then name.
    bots.sort(
        key=lambda b: (
            -custom_agg[b["file"]]["final_score"],
            -pub_agg[b["file"]]["final_score"],
            b["file"],
        )
    )

    map_names: dict[str, str] = {}
    for b in bots:
        for k, r in b["results"].items():
            map_names[k] = r.get("scenario_name", k)
    for sb in stress_raw["bots"]:
        for k, r in sb["results"].items():
            map_names[k] = r.get("scenario_name", k)

    all_official_results = [
        r for b in bots for r in b["results"].values() if "cpu_total_ms" in r
    ]
    all_stress_results = [
        r for sb in stress_raw["bots"] for r in sb["results"].values() if "cpu_total_ms" in r
    ]
    max_cpu = max(r["cpu_total_ms"] for r in all_official_results + all_stress_results)
    max_wall = max(r.get("max_tick_ms", 0.0) for r in all_official_results + all_stress_results)
    official_runs = len(all_official_results)
    stress_runs = len(all_stress_results)

    n_user = sum(1 for b in bots if b["_owner"] == "User")
    n_mine = sum(1 for b in bots if b["_owner"] == "Mine")
    n_new = sum(1 for b in bots if b["_owner"] == "New version")
    n_c2 = sum(1 for b in bots if b["_owner"] == "Check2")

    css = """
    body { font-family: Segoe UI, Arial, sans-serif; margin: 24px auto; max-width: 1280px;
           color: #1c2430; background: #f7f8fa; line-height: 1.4; padding: 0 16px; }
    h1 { margin: 0 0 4px 0; font-size: 26px; }
    h2 { margin: 28px 0 8px 0; font-size: 19px; border-bottom: 2px solid #d5dae2; padding-bottom: 4px; }
    h3 { margin: 18px 0 6px 0; font-size: 15px; }
    h4 { margin: 14px 0 4px 0; font-size: 13px; }
    .sub { color: #5b6572; font-size: 13px; margin-bottom: 14px; }
    .box { background: #ffffff; border: 1px solid #d5dae2; border-radius: 6px; padding: 12px 16px; }
    table { border-collapse: collapse; width: 100%; background: #ffffff; font-size: 12.5px; }
    th, td { border: 1px solid #d5dae2; padding: 4px 6px; text-align: center; }
    th { background: #eef1f5; font-weight: 600; }
    td.left, th.left { text-align: left; }
    tr.mine td { background: #f2f8ff; }
    tr.mine td.botname { font-weight: 600; }
    tr.newver td { background: #fff8e8; }
    tr.newver td.botname { font-weight: 600; }
    .rank { font-weight: 600; }
    .mine-tag { color: #0b5cad; font-weight: 600; }
    .new-tag { color: #8a5a00; font-weight: 600; }
    .user-tag { color: #555f6b; }
    .check2-tag { color: #5a4a7a; }
    .small { font-size: 11.5px; color: #5b6572; }
    .bad { color: #b00020; font-weight: 600; }
    .ok { color: #0a6b2d; font-weight: 600; }
    ul { margin: 6px 0 0 18px; padding: 0; }
    li { margin: 2px 0; font-size: 13px; }
    code { background: #eef1f5; padding: 1px 4px; border-radius: 3px; font-size: 12px; }
    .nowrap { white-space: nowrap; }
    """

    def row_cls(b: dict) -> str:
        if b["_owner"] == "Mine":
            return " class='mine'"
        if b["_owner"] == "New version":
            return " class='newver'"
        return ""

    def check_cell(b: dict) -> str:
        name = b["file"]
        if name in MINE_CHECKED:
            return "<span class='ok'>PASS pub+custom</span>"
        st = check2_status.get(name)
        if st is not None:
            if st.get("passed") and st.get("deterministic_maps") == 4:
                return "<span class='ok'>PASS pub (4/4)</span>"
            return "<span class='bad'>FAIL pub</span>"
        return "<span class='small'>not run</span>"

    def stress_cell(b: dict) -> str:
        sa = b.get("_stress")
        return f"<b>{fmt(sa['final_score'])}</b>" if sa else "-"

    out: list[str] = []
    out.append("<!DOCTYPE html>")
    out.append('<html lang="en">')
    out.append("<head>")
    out.append('<meta charset="utf-8">')
    out.append('<meta name="viewport" content="width=device-width, initial-scale=1">')
    out.append("<title>Decode the Storm - Bot Leaderboard (check1)</title>")
    out.append(f"<style>{css}</style>")
    out.append("</head>")
    out.append("<body>")
    out.append("<h1>Decode the Storm &mdash; Bot Leaderboard (rejudge)</h1>")
    out.append(
        f'<div class="sub">check1 &middot; {len(bots)} bots: {n_user} user bots from '
        f"<code>custom_bot/</code> + {n_mine} original bots from <code>my_bots/</code> "
        f"(incl. new <code>bot_aegis_v3.py</code>) + {n_new} user-supplied new version "
        f"(<code>new version/bot_aegis_v2.py</code>) + {n_c2} check2 (ChatGPT) bots &middot; "
        f"4 public scenarios + 6 custom maps (+ 5 stress reference maps) &middot; "
        f"generated {datetime.now().strftime('%Y-%m-%d %H:%M')}</div>"
    )

    # ------------------------------------------------------------------ method
    out.append('<div class="box">')
    out.append("<b>Methodology</b>")
    out.append("<ul>")
    out.append(
        "<li><b>Map sets.</b> <b>Public</b>: <code>scenarios/</code> (4 maps). "
        "<b>Custom</b>: <code>custom_map/</code> (6 hard maps). Both are the official sets and are "
        "run for every bot. <b>Stress</b>: the 5 maps in <code>stress/</code> generated by the check2 "
        "agent; shown as <i>reference only</i> and never used for the main ranking.</li>"
    )
    out.append(
        "<li><b>Per-set aggregate.</b> <code>Final = 0.70 &times; Avg + 0.30 &times; Min</code> "
        "over the maps in that set, using <code>aggregate_round_scores</code> from "
        "<code>skyfleet/scoring.py</code>.</li>"
    )
    out.append(
        "<li><b>Ranking.</b> Sorted by <b>Custom Final</b> (descending, the official hard-map set); "
        "ties broken by Public Final, then bot file name.</li>"
    )
    out.append(
        "<li><b>Execution.</b> Every bot/map pair was run once through the standard engine with "
        "<code>tools/evaluate_bots.py</code> (which calls <code>run.py</code>'s bot loader and "
        "<code>_run_single_scenario</code>). No snapshots/replays were recorded. Raw results: "
        "<code>check1/raw_user.json</code>, <code>raw_mine.json</code>, <code>raw_others.json</code>, "
        "<code>raw_stress.json</code>.</li>"
    )
    out.append(
        "<li><b>Checks.</b> All 4 <code>my_bots/</code> bots and <code>new version/bot_aegis_v2.py</code> "
        "passed <code>run.py --bot &lt;file&gt; --all --check</code> on the 4 public scenarios and "
        "<code>--scenario &lt;map&gt; --check</code> on each of the 6 custom maps (AST security, "
        "fleet draft, timing limits, 100% determinism). The 10 check2 bots were run through "
        "<code>--check --all</code> on the 4 public scenarios (<code>check_check2_public.json</code>); "
        "the 6 original <code>custom_bot/</code> bots and the check2 bots on custom maps were "
        "evaluated only (not put through <code>--check</code>).</li>"
    )
    out.append(
        "<li><b>Columns.</b> <i>Crash / NFZ / Inv</i> = crashed drones, no-fly-zone violations and "
        "invalid actions summed over the 4 public maps (first number) and 6 custom maps (second "
        "number, where the C/N/I flags on the custom grid come from).</li>"
    )
    out.append("</ul>")
    out.append("</div>")

    # --------------------------------------------------------------- ranking
    out.append("<h2>Overall ranking (by custom-map Final)</h2>")
    out.append("<table>")
    out.append(
        "<tr><th>#</th><th class='left'>Bot</th><th>Owner</th>"
        "<th>Custom Final</th><th>Custom Avg</th><th>Custom Min</th>"
        "<th>Public Final</th><th>Public Avg</th><th>Public Min</th>"
        "<th>Stress Final (ref)</th>"
        "<th>Crash (pub/cus)</th><th>NFZ (pub/cus)</th><th>Inv (pub/cus)</th><th>Check</th></tr>"
    )
    for i, b in enumerate(bots, 1):
        name = b["file"]
        ca = custom_agg[name]
        pa = pub_agg[name]
        tag_cls = OWNER_TAG.get(b["_owner"], "user-tag")
        crash_cell = (
            f"<span class='bad'>{pa['total_crashes']} / {ca['total_crashes']}</span>"
            if (pa["total_crashes"] or ca["total_crashes"])
            else f"{pa['total_crashes']} / {ca['total_crashes']}"
        )
        nfz_cell = (
            f"<span class='bad'>{pa['total_nfz']} / {ca['total_nfz']}</span>"
            if (pa["total_nfz"] or ca["total_nfz"])
            else f"{pa['total_nfz']} / {ca['total_nfz']}"
        )
        inv_cell = f"{pa['total_invalid']} / {ca['total_invalid']}"
        out.append(
            f"<tr{row_cls(b)}><td class='rank'>{i}</td>"
            f"<td class='left botname'>{html.escape(b['_disp'])}</td>"
            f"<td><span class='{tag_cls}'>{b['_owner']}</span></td>"
            f"<td><b>{fmt(ca['final_score'])}</b></td><td>{fmt(ca['avg_score'])}</td><td>{fmt(ca['min_score'])}</td>"
            f"<td><b>{fmt(pa['final_score'])}</b></td><td>{fmt(pa['avg_score'])}</td><td>{fmt(pa['min_score'])}</td>"
            f"<td>{stress_cell(b)}</td>"
            f"<td>{crash_cell}</td><td>{nfz_cell}</td><td>{inv_cell}</td><td>{check_cell(b)}</td></tr>"
        )
    out.append("</table>")
    out.append(
        '<p class="small">Owner: "Mine" = bots written by me in <code>my_bots/</code> (blue rows); '
        '"New version" = user-supplied <code>new version/bot_aegis_v2.py</code> derived from my Aegis '
        '(amber row); "User" = original <code>custom_bot/</code> bots; "Check2" = bots produced by '
        "the check2 (ChatGPT) agent. Stress Final is a reference column only (check2's self-generated "
        "5-map set) and is not used for the ranking.</p>"
    )

    # ------------------------------------------------------------- score grids
    def score_grid(
        title: str,
        maps: list[str],
        note: str,
        agg_lookup,
        result_lookup,
    ) -> None:
        out.append(f"<h2>{title}</h2>")
        out.append(f'<p class="small">{note}</p>')
        out.append("<table>")
        head = "<tr><th>#</th><th class='left'>Bot</th>"
        for m in maps:
            nm = map_names.get(m, m)
            head += f"<th>{html.escape(nm)}<br><span class='small'>{html.escape(m)}</span></th>"
        head += "<th>Avg</th><th>Min</th><th>Final</th></tr>"
        out.append(head)
        for i, b in enumerate(bots, 1):
            ag = agg_lookup(b)
            res = result_lookup(b)
            cells = f"<tr{row_cls(b)}><td>{i}</td><td class='left botname'>{html.escape(b['_disp'])}</td>"
            for m in maps:
                r = res[m]
                s = r["stats"]
                flags = ""
                if s["crashed_drones"]:
                    flags += f" <span class='bad'>C{s['crashed_drones']}</span>"
                if s["nfz_violations"]:
                    flags += f" <span class='bad'>N{s['nfz_violations']}</span>"
                if s["invalid_actions"]:
                    flags += f" <span class='bad'>I{s['invalid_actions']}</span>"
                cells += (
                    f"<td><b>{fmt(r['score'])}</b><br>"
                    f"<span class='small'>{s['delivered_orders']}/{s['total_orders']} deliv{flags}</span></td>"
                )
            cells += (
                f"<td>{fmt(ag['avg_score'])}</td><td>{fmt(ag['min_score'])}</td>"
                f"<td><b>{fmt(ag['final_score'])}</b></td></tr>"
            )
            out.append(cells)
        out.append("</table>")

    legend = (
        "Cell: bot score on that map, with delivered/total orders below. "
        "C# = crashed drones, N# = NFZ violations, I# = invalid actions."
    )
    score_grid(
        "Custom maps (<code>custom_map/</code>, official)",
        custom_maps,
        legend,
        lambda b: b["aggregate_custom_map"],
        lambda b: b["results"],
    )
    score_grid(
        "Public scenarios (<code>scenarios/</code>, official)",
        pub_maps,
        legend,
        lambda b: b["aggregate_scenarios"],
        lambda b: b["results"],
    )
    score_grid(
        "Stress maps (<code>stress/</code>, check2's generated set &mdash; reference only)",
        stress_maps,
        legend + " This set was generated and used by the check2 agent to tune its own bots; "
        "it is shown for comparison and not used for the ranking.",
        lambda b: b["_stress"],
        lambda b: b["_stress_results"],
    )

    # ------------------------------------------------------- A/B of new version
    ab_path = ROOT / "tools" / "_tune" / "ab_v2_results.json"
    if ab_path.exists():
        ab = json.loads(ab_path.read_text(encoding="utf-8"))
        ab_maps = pub_maps + custom_maps
        ab_order = [
            ("base_all_off", "Baseline (= original <code>my_bots/bot_aegis.py</code>)"),
            ("only_FIX_ARRIVAL_BATTERY", "only <code>FIX_ARRIVAL_BATTERY</code>"),
            ("only_TRIM_BATCH", "only <code>TRIM_BATCH</code>"),
            ("only_REFUGE_TOWARD", "only <code>REFUGE_TOWARD</code> (TOWARD_W = 0.35)"),
            ("only_SCAN_STICKY", "only <code>SCAN_STICKY</code> (SCAN_BONUS = 4.0)"),
            ("all_v2", "all four = <code>new version/bot_aegis_v2.py</code>"),
        ]
        out.append("<h2>A/B of the new version (<code>new version/bot_aegis_v2.py</code>)</h2>")
        out.append(
            '<p class="small">Each switch of the user-supplied v2 turned on alone (same engine, same '
            "15 maps). Baseline = original <code>my_bots/bot_aegis.py</code>. "
            "The row for my <code>bot_aegis_v3.py</code> (REFUGE_TOWARD + SCAN_STICKY, without the "
            "other two switches) is appended for comparison.</p>"
        )
        out.append("<table>")
        out.append(
            "<tr><th class='left'>Variant</th><th>Public Final</th><th>Custom Final</th>"
            "<th>Official 10-map</th><th>Stress Final (ref)</th><th>15-map</th>"
            "<th>Crash / NFZ / Inv (15 maps)</th></tr>"
        )
        rows_ab = []
        for key, label in ab_order:
            e = ab[key]
            rs = e["results"]
            rows_ab.append((label, rs))
        v3b = next((b for b in bots if b["file"] == "bot_aegis_v3"), None)
        if v3b is not None:
            rs = dict(v3b["results"])
            rs.update(v3b["_stress_results"])
            rows_ab.append(("<b>Mine: <code>bot_aegis_v3.py</code> (REFUGE_TOWARD + SCAN_STICKY)</b>", rs))
        for label, rs in rows_ab:
            def fset(maps: list[str]) -> float:
                sc = [rs[m]["score"] for m in maps]
                return 0.70 * (sum(sc) / len(sc)) + 0.30 * min(sc)
            pf, cf, sf = fset(pub_maps), fset(custom_maps), fset(stress_maps)
            offf, allf = fset(pub_maps + custom_maps), fset(pub_maps + custom_maps + stress_maps)
            cbad = sum(r["stats"]["crashed_drones"] for r in rs.values())
            nbad = sum(r["stats"]["nfz_violations"] for r in rs.values())
            ibad = sum(r["stats"]["invalid_actions"] for r in rs.values())
            out.append(
                f"<tr><td class='left'>{label}</td><td>{fmt(pf)}</td><td>{fmt(cf)}</td>"
                f"<td><b>{fmt(offf)}</b></td><td>{fmt(sf)}</td><td>{fmt(allf)}</td>"
                f"<td>{cbad} / {nbad} / {ibad}</td></tr>"
            )
        out.append("</table>")
        out.append(
            '<p class="small">Reading: <code>FIX_ARRIVAL_BATTERY</code> helps the 5 stress maps '
            "(+12.1) but lowers the official 10-map aggregate (465.85 vs 468.08); "
            "<code>TRIM_BATCH</code> never triggers (identical scores everywhere); "
            "<code>REFUGE_TOWARD</code> improves every set (10-map 468.60 vs 468.08); "
            "<code>SCAN_STICKY</code> changes only one stress map. Combining all four "
            "(the user's v2) gives 618.18 on stress but 463.42 on the official 10-map set, below "
            "both v1 and the selective v3 (468.60).</p>"
        )

    # ------------------------------------------------------- per-map details
    out.append("<h2>Per-map detail &mdash; official sets</h2>")
    out.append(
        '<p class="small">Fleet = SCOUT/RUNNER/HEAVY drafted by the bot. '
        "CPU = total controller CPU time for the map (limit 30 s) and max tick wall time (limit 2 s).</p>"
    )
    for label, maps in (("Custom maps", custom_maps), ("Public scenarios", pub_maps)):
        out.append(f"<h3>{label}</h3>")
        for m in maps:
            out.append(f"<h4>{html.escape(map_names.get(m, m))} <span class='small'>({html.escape(m)})</span></h4>")
            out.append("<table>")
            out.append(
                "<tr><th class='left'>Bot</th><th>Owner</th><th>Score</th><th>Delivery value</th><th>SLA</th>"
                "<th>Efficiency</th><th>Safety</th><th>Early</th><th>Delivered</th><th>On-time</th>"
                "<th>Late</th><th>Recon</th><th>Crash</th><th>NFZ</th><th>Inv</th>"
                "<th>Fleet S/R/H</th><th>Fleet $</th><th>CPU ms</th><th>Max tick ms</th></tr>"
            )
            for i, b in enumerate(bots, 1):
                r = b["results"][m]
                c = r["components"]
                s = r["stats"]
                f = r["fleet"]
                crash = f"<span class='bad'>{s['crashed_drones']}</span>" if s["crashed_drones"] else "0"
                nfz = f"<span class='bad'>{s['nfz_violations']}</span>" if s["nfz_violations"] else "0"
                inv = f"<span class='bad'>{s['invalid_actions']}</span>" if s["invalid_actions"] else "0"
                out.append(
                    f"<tr{row_cls(b)}><td class='left botname'>{i}. {html.escape(b['_disp'])}</td>"
                    f"<td>{b['_owner']}</td>"
                    f"<td><b>{fmt(r['score'])}</b></td>"
                    f"<td>{fmt(c['delivery_value'])}</td><td>{fmt(c['ontime_sla'])}</td>"
                    f"<td>{fmt(c['energy_efficiency'])}</td><td>{fmt(c['fleet_safety'])}</td>"
                    f"<td>{fmt(c['early_bonus'])}</td>"
                    f"<td>{s['delivered_orders']}/{s['total_orders']}</td>"
                    f"<td>{s['ontime_orders']}</td><td>{s['late_orders']}</td>"
                    f"<td>{s['recon_scanned']}/{s['recon_total']}</td>"
                    f"<td>{crash}</td><td>{nfz}</td><td>{inv}</td>"
                    f"<td>{f['SCOUT']}/{f['RUNNER']}/{f['HEAVY']}</td>"
                    f"<td>{f['total_cost']}/{f['budget']}</td>"
                    f"<td>{r['cpu_total_ms']:.0f}</td><td>{r['max_tick_ms']:.1f}</td></tr>"
                )
            out.append("</table>")

    # ------------------------------------------------------------- bot notes
    out.append("<h2>Bots</h2>")
    out.append("<table>")
    out.append(
        "<tr><th class='left'>Bot</th><th>Owner</th><th class='left'>File</th>"
        "<th>Custom Final</th><th>Public Final</th><th>Stress Final (ref)</th><th class='left'>Notes</th></tr>"
    )
    for b in bots:
        name = b["file"]
        ca = custom_agg[name]
        pa = pub_agg[name]
        if name in NOTES:
            owner_lbl, note = NOTES[name]
        else:
            owner_lbl, note = "User", USER_NOTES.get(name, "Existing user bot from <code>custom_bot/</code>.")
        out.append(
            f"<tr{row_cls(b)}><td class='left botname'>{html.escape(b['_disp'])}</td>"
            f"<td>{b['_owner']}</td><td class='left'><code>{html.escape(b['bot_path'])}</code></td>"
            f"<td>{fmt(ca['final_score'])}</td><td>{fmt(pa['final_score'])}</td><td>{stress_cell(b)}</td>"
            f"<td class='left'><span class='small'>{owner_lbl}.</span> {note}</td></tr>"
        )
    out.append("</table>")

    # ------------------------------------------------------------- fleets
    out.append("<h2>Fleets drafted per map (S/R/H) &mdash; official maps</h2>")
    out.append("<table>")
    out.append("<tr><th class='left'>Bot</th>" + "".join(
        f"<th>{html.escape(m.split('_')[0] + '_' + m.split('_')[1])}</th>" for m in pub_maps + custom_maps
    ) + "</tr>")
    for b in bots:
        cells = f"<tr{row_cls(b)}><td class='left botname'>{html.escape(b['_disp'])}</td>"
        for m in pub_maps + custom_maps:
            f = b["results"][m]["fleet"]
            cells += f"<td class='nowrap'>{f['SCOUT']}/{f['RUNNER']}/{f['HEAVY']}</td>"
        cells += "</tr>"
        out.append(cells)
    out.append("</table>")

    # ------------------------------------------------------------- footer
    out.append("<h2>Files and reproducibility</h2>")
    out.append('<div class="box"><ul>')
    out.append(
        "<li><code>my_bots/bot_aegis.py</code>, <code>my_bots/bot_lancer.py</code>, "
        "<code>my_bots/bot_bulwark.py</code> &mdash; my three original bots. "
        "<code>my_bots/bot_aegis_v3.py</code> &mdash; my one new version (original Aegis + "
        "REFUGE_TOWARD + SCAN_STICKY). <code>new version/bot_aegis_v2.py</code> &mdash; the "
        "user-supplied new version (left unmodified). Each is a single self-contained file "
        "defining <code>SkyFleetController</code>.</li>"
    )
    out.append(
        "<li><code>check1/raw_user.json</code>, <code>raw_mine.json</code>, <code>raw_others.json</code>, "
        "<code>raw_stress.json</code> &mdash; raw per-map results (scores, components, stats, fleets, CPU) "
        "for all 21 bots on 15 maps.</li>"
    )
    out.append(
        "<li><code>check1/check_*_pub.txt</code>, <code>check_bot_*_custom.txt</code> &mdash; captured "
        "<code>run.py --check</code> output for the 4 <code>my_bots/</code> bots and "
        "<code>new version/bot_aegis_v2.py</code> (all PASS, 100% deterministic on every map); "
        "<code>check1/check_check2_public.json</code> &mdash; <code>--check --all</code> summary for "
        "the 10 check2 bots on the 4 public maps.</li>"
    )
    out.append(
        "<li>Commands: <code>py tools/evaluate_bots.py check1/raw_mine.json my_bots/bot_aegis.py "
        "my_bots/bot_lancer.py my_bots/bot_bulwark.py my_bots/bot_aegis_v3.py --maps scenarios,custom_map</code>; "
        "same for <code>raw_user.json</code> (6 <code>custom_bot/</code> bots), <code>raw_others.json</code> "
        "(<code>new version/bot_aegis_v2.py</code> + 10 check2 bots) and <code>raw_stress.json</code> "
        "(all 21 bots, <code>--maps stress</code>); then <code>py tools/build_leaderboard.py</code>.</li>"
    )
    out.append(
        f"<li>Slowest observed controller CPU total across all {official_runs + stress_runs} bot-map "
        f"runs ({official_runs} official + {stress_runs} stress): {max_cpu:.0f} ms (limit 30,000 ms); "
        f"slowest single-tick wall time: {max_wall:.1f} ms (limit 2,000 ms).</li>"
    )
    out.append(
        "<li>Read-only inputs (<code>skyfleet/</code>, <code>scenarios/</code>, <code>custom_map/</code>, "
        "<code>custom_bot/</code>, <code>run.py</code>, <code>viewer/</code>, <code>check2/</code>, "
        "<code>new version/</code>) were not modified. Tuning/A-B scratch outputs live in "
        "<code>tools/_tune/</code>.</li>"
    )
    out.append("</ul></div>")
    out.append("</body>")
    out.append("</html>")

    (CHECK / "index.html").write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"Wrote {CHECK / 'index.html'} ({sum(len(x) for x in out)} chars)")
    for i, b in enumerate(bots, 1):
        ca = custom_agg[b["file"]]
        pa = pub_agg[b["file"]]
        sa = b.get("_stress")
        st_txt = f"{sa['final_score']:.2f}" if sa else "-"
        print(
            f"  {i:2d}. {b['_disp']:<20} [{b['_owner']:<11}] custom={ca['final_score']:6.2f} "
            f"public={pa['final_score']:6.2f} stress={st_txt:>6} "
            f"cus_crash={ca['total_crashes']} cus_nfz={ca['total_nfz']}"
        )


if __name__ == "__main__":
    main()
