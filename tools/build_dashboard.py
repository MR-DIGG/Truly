"""Build the dashboard into observe/jason_observe/static (ADR-0006).

Compiles dashboard/src/*.ts with tsc (dev machines only) and copies index.html + style.css.
The built files are kept in the folder, so running Jason never needs Node.

    python tools/build_dashboard.py
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DASH = ROOT / "dashboard"
OUT = ROOT / "observe" / "jason_observe" / "static"


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    tsc = shutil.which("tsc") or (str(ROOT / "runtime" / "node" / "tsc.cmd") if (ROOT / "runtime" / "node" / "tsc.cmd").exists() else None)
    if not tsc:
        print("tsc not found; keeping the existing built JS in observe/jason_observe/static/js")
    else:
        r = subprocess.run([tsc, "-p", str(DASH / "tsconfig.json")])
        if r.returncode != 0:
            return r.returncode
    for name in ("index.html", "style.css"):
        shutil.copy2(DASH / name, OUT / name)
    print("dashboard built ->", OUT.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
