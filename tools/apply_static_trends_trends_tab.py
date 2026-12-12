#!/usr/bin/env python3
"""Deprecated compatibility wrapper for tools/build.py --sections trends.

Single entrypoint is now tools/build.py (prevents duplicate implementation).
Retained so existing local/PC scripts invoking this path keep working.

Usage: python tools/apply_static_trends_trends_tab.py [trends.json] [html ...]
Defaults: trends.json and index.html + the two mini-apps/*/index.html files.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_TARGETS = [
    ROOT / "index.html",
    ROOT / "mini-apps" / "toss-quiz-hotdeal" / "index.html",
    ROOT / "mini-apps" / "toss-quiz-hotdeal-3" / "index.html",
]


def main(argv):
    from tools import build as ssot_build

    trends_path = Path(argv[1]) if len(argv) > 1 else ROOT / "trends.json"
    target_args = argv[2:] if len(argv) > 2 else [str(p) for p in DEFAULT_TARGETS]
    rc = ssot_build.main(
        ["--sections", "trends", "--trends", str(trends_path), "--targets", *target_args]
    )
    raise SystemExit(rc)


if __name__ == "__main__":
    main(sys.argv)
