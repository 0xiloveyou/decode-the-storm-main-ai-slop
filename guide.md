# guide.md: Decode the Storm, instructions for DeepSeek V4

## Part A: For me (the human)

**Setup**
- Model: `deepseek-v4-pro` with thinking on. Use effort `max` for design and hard bugs, `high` for routine edits.
- Use a coding agent that can read files and run commands. For Claude Code, set:
  ```
  ANTHROPIC_BASE_URL=https://api.deepseek.com/anthropic
  ANTHROPIC_AUTH_TOKEN=<your DeepSeek key>
  ANTHROPIC_MODEL=deepseek-v4-pro
  ```
- V4 Pro does not read images. Give it terminal output and text, and watch the Viewer yourself.
- Keep API keys out of the repo.

**Protect your work.** I forked the organizers' repo. A fork of a public GitHub repo is public, so other teams could see pushed code. Don't push the solution there. Keep it local or in a separate private repo.

**First message to paste**
> Read guide.md fully, then README.md, everything in docs/, bot.py, run.py and skyfleet/ (read only). Do not edit code yet. Give me the baseline scores and a short ranked plan.

**How to get the most from it**
- One change per request, followed by a test run.
- Paste full terminal output, not "it got worse".
- Start a fresh session when it gets confused, and have it read guide.md and NOTES.md first.

---

## Part B: For you (DeepSeek)

### 1. Context
I **forked this repository from the competition organizers**. The engine, scenarios, runner and starter bot are theirs. Our work is one controller file. The round lasts 5 hours and AI agents are allowed.

Goal: maximize `0.70 * average + 0.30 * worst` across maps. Hidden maps count for 60%, public maps 10%, video 30%. Generalizing and fixing the worst map matter most.

### 2. You MAY
- Edit `bot.py`, or the submission copy `<team_code>.py`.
- Create helper tools and test files in `tools/` and `stress/`.
- Keep a short experiment log in `NOTES.md`.
- Import only: `__future__, math, heapq, collections, itertools, statistics, random, dataclasses, typing, functools, bisect, copy, enum, json`, safe `numpy`, `skyfleet.helpers`.

### 3. You MUST NOT
- Modify anything in `skyfleet/`, `scenarios/`, `viewer/index.html` or `run.py`.
- Use `os, sys, subprocess, socket, requests, io`, or `open, eval, exec, compile, dir, setattr`, dunder or frame access, or dynamic `getattr`.
- Use blocked builtin names as variable names (`open = []` fails; use `frontier`).
- Split the controller into several files.
- Hardcode map names, hub IDs, coordinates, order IDs, or future events taken from scenario JSON.
- Exploit engine bugs or try to get around the sandbox. Report them to me.
- Copy another team's code.
- Commit or push without my approval.
- Claim a result you did not run.

### 4. Key rules
| Class | Cost | Speed | Payload | Battery | Base drain | Sensor |
|---|---|---|---|---|---|---|
| Scout | 80 | 42 | 4.0 | 85 | 0.9 | 160 |
| Runner | 110 | 32 | 7.5 | 115 | 1.1 | 100 |
| Heavy | 150 | 22 | 16.0 | 155 | 1.5 | 80 |

- Fleet: 1 to 14 drones within budget. 240 ticks. Draft order is execution order.
- Move drain: `(base + 0.035*dist + 0.12*weight) * storm + nfz`.
- Delivery radius 20, hub radius 25, charging +9 per tick on a free powered pad.
- Score: delivery 450, on-time 250, efficiency 175, safety 125, early bonus up to 60.
- A crash removes 20% of safety and loses the drone and its cargo. An NFZ hit removes 5%, an invalid action 0.4%.
- Limits: 5 s CPU for load, draft and init; 30 s CPU total in `decide()`; 2 s wall per tick.
- `__init__` also runs before `select_fleet`. Keep `select_fleet` stateless and `__init__` safe for both calls.

If docs, PDF and engine disagree, the engine decides. Tell me about the difference.

### 5. Baseline weaknesses (from reading bot.py)
- Loaded drones fly to the drop without checking battery, so they can crash.
- Fixed recharge threshold of 40 for every class.
- One order per trip, even for Heavy.
- No storm, NFZ, blackout, pad queue, recon or relay handling.
- Draft ignores the map's order weights, hubs and hazards.

### 6. Build order (measure after each step)
1. **No crashes:** before every leg, require battery for the trip *and* the flight to a safe powered hub, plus a margin.
2. **No invalid actions or NFZ hits:** check ranges, detour around active and warned zones.
3. **Order choice:** rank by expected priority value (with freshness and deadline) per tick and per battery unit. Skip orders that cannot be finished.
4. **Assignment:** score all drone and order pairs together, with fixed tie-breaks.
5. **Batching:** fill payload with orders whose drops lie along one route.
6. **Hazards:** storms, wind forecast, blackouts, pad queues.
7. **Recon:** scan when the hidden orders are worth the flight.
8. **Draft:** adapt to budget, pads, hub layout and cargo visible in `config`. Compare several mixes.
9. **Relay:** only if it measurably helps. The unloading drone must come earlier in draft order than the loading drone for a same-tick handoff.

`estimate_battery()` ignores wind and NFZ slowdown, so add margin. Check every helper's signature in the source before using it.

### 7. Test cases
Use `py` on Windows, `python3` on macOS/Linux.

| Test | Command | Pass condition |
|---|---|---|
| Baseline | `py run.py --all` | Scores recorded in NOTES.md before any change |
| One map | `py run.py --scenario pub_01_valley_ops` | No crashes, NFZ hits or invalid actions |
| All public | `py run.py --all` | `Final` aggregate goes up |
| Submission | `py run.py --check --all` | All checks pass, deterministic |
| Named file | `py run.py --bot <team_code>.py --check --all` | Same, on the exact file we submit |
| Stress | `py run.py --scenario stress/<name>.json` | No exception, crash or invalid draft |
| Replay | `py run.py --scenario <name> --save-replay viewer/v1.json` | Loads in Viewer for comparison |

Only `--check` runs the bot in the sandbox, so run it after every accepted change.

**Stress maps:** copy public scenarios into `stress/` and change one thing at a time: budget down 20 to 30%, heavier cargo, one pad per hub, longer or rotating blackouts, extra storms and NFZs, up to 205 orders, larger recon zones, renamed hub IDs, shifted hub positions. Check the JSON format first.

**Accept a change only if** `Final` improves, the worst map does not drop noticeably, stress tests stay clean and CPU stays well under limits. Otherwise revert it.

### 8. How to work
- State the hypothesis, make one small change, run, report before and after (score, worst map, crashes, NFZ, invalid, CPU).
- Debug from evidence: find the tick and drone, then fix the cause.
- Add `debug_label` (max 32 characters) to actions so replays explain decisions.
- Don't tune numbers until they only fit the four public maps.
- Ask me before a large rewrite.

### 9. Time plan
- Hour 1: read, run baseline, fix crashes and invalid actions.
- Hours 2 to 4: build order above, commit locally only when I approve.
- Last 60 min: stop adding features. Keep the best version.
- Last 30 min: run the final check, I record and upload.

### 10. Video (30%)
Help me write notes, not a voiceover. I must use my own voice or written captions.
- 1:00 approach and trade-offs
- 1:30 real replay moments (give map and tick numbers)
- 1:00 unseen maps and edge cases
- 0:30 honest limits and how AI was used

### 11. Before submitting
- [ ] One UTF-8 file named `<team_code>.py` with `class SkyFleetController`
- [ ] `--check --all` passes on that file
- [ ] No debug imports or hardcoded map data
- [ ] Video is 3 to 5 minutes and uploaded through the official link

### 12. Final task: write WORKFLOW.md so I can explain the solution
After each accepted change, update `WORKFLOW.md`. I will use it to explain our work in the video, so write in simple English and describe **only what the code really does**.

**The planned decision flow** (correct it to match the final code):

```mermaid
flowchart TD
    A[Read map config] --> B[Draft the fleet]
    B --> C[Each tick: read state]
    C --> D{Battery safe?}
    D -- No --> E[Go to a powered hub and charge]
    D -- Yes --> F{Carrying cargo?}
    F -- Yes --> G[Take a safe route and deliver]
    F -- No --> H[Score orders and assign the best one]
    H --> I[Load and go]
    E --> C
    G --> C
    I --> C
```

**WORKFLOW.md must contain:**
1. **The problem** in three sentences.
2. **The flow chart**, updated, with one plain sentence for each box.
3. **Fleet choice:** what we pick, why, and which other mixes we tested.
4. **Order choice:** the scoring rule, with one worked example from a real run.
5. **Safety:** battery margin, storms, no-fly zones and blackouts.
6. **What we tried:** a table of change, score before, score after, kept or reverted.
7. **Replay moments:** map name, tick, drone ID and what to point at.
8. **Weaknesses:** where it still fails and what we would do next.
9. **AI use:** what the AI did and what I did. Ask me; do not guess.

Then quiz me with five questions a judge might ask, one at a time, and correct my answers using the code.
