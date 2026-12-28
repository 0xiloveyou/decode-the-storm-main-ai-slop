"""A/B test each v2 change. Run from participant/:  py ab_test.py"""
import re
import subprocess
import sys
from pathlib import Path

FLAGS = ["FIX_ARRIVAL_BATTERY", "TRIM_BATCH", "REFUGE_TOWARD", "SCAN_STICKY"]
source = Path("bot_aegis_v2.py").read_text(encoding="utf-8")


def variant(name, enabled):
    text = source
    for flag in FLAGS:
        text = re.sub(rf"^{flag} = \w+", f"{flag} = {flag in enabled}", text, flags=re.M)
    path = Path(f"ab_{name}.py")
    path.write_text(text, encoding="utf-8")
    return path


runs = [("baseline", [])] + [(f.lower(), [f]) for f in FLAGS] + [("all", FLAGS)]
for name, enabled in runs:
    path = variant(name, enabled)
    out = subprocess.run(
        [sys.executable, "run.py", "--bot", str(path), "--all", "--no-snapshots"],
        capture_output=True, text=True,
    )
    lines = [line for line in out.stdout.splitlines() if "Final" in line]
    print(f"{name:22s}", lines[-1] if lines else (out.stderr or out.stdout)[-600:])
