"""Put core/ and observe/ on sys.path for tests (the launcher does the same via the ._pth file)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for sub in ("core", "observe"):
    p = str(ROOT / sub)
    if p not in sys.path:
        sys.path.insert(0, p)
