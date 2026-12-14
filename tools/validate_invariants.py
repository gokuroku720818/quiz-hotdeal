"""feed/trends 불변조건 (Neon Round 19 감독 적용, 실제 스키마 맞춤)."""
from __future__ import annotations

import json
import re
import sys
import unicodedata
from urllib.parse import urlparse

_PUNCT = re.compile(r"[^\w가-힣\s]")
_SPACE = re.compile(r"\s+")


def normalize_title(title):
    if not isinstance(title, str):
        return ""
    return _SPACE.sub(" ", _PUNCT.sub(" ", unicodedata.normalize("NFKC", title).lower())).strip()


def _https(url):
    if not isinstance(url, str) or not url.strip() or re.search(r"\s", url):
        return False
    p = urlparse(url.strip())
    return p.scheme == "https" and bool(p.hostname)


def feed_invariants(feed):
    items = feed.get("hotdeals") if isinstance(feed, dict) else None
    if not isinstance(items, list):
        return [{"code": "FEED_NOT_LIST"}]
    violations, seen_ids, seen_titles = [], set(), set()
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            violations.append({"code": "ITEM_NOT_DICT", "index": idx})
            continue
        iid = item.get("id")
        if not isinstance(iid, str) or not iid.strip():
            violations.append({"code": "MISSING_ID", "index": idx})
        elif iid in seen_ids:
            violations.append({"code": "DUPLICATE_ID", "index": idx, "item_id": iid})
        else:
            seen_ids.add(iid)
        title = item.get("title")
        if not isinstance(title, str) or not title.strip():
            violations.append({"code": "INVALID_TITLE", "index": idx})
        else:
            norm = normalize_title(title)
            if norm in seen_titles:
                violations.append({"code": "DUPLICATE_NORMALIZED_TITLE", "index": idx})
            seen_titles.add(norm)
        if not item.get("render_exclude_reason") and not _https(item.get("origin_url")):
            violations.append({"code": "INVALID_URL", "index": idx, "item_id": iid})
    return violations


def trends_invariants(trends, political_keywords=()):
    items = trends.get("items") if isinstance(trends, dict) else None
    if not isinstance(items, list):
        return [{"code": "TRENDS_NOT_LIST"}]
    violations = []
    if len(items) != 10:
        violations.append({"code": "TOP10_LENGTH", "got": len(items)})
    seen = set()
    for idx, item in enumerate(items):
        key = item.get("canonical_key") if isinstance(item, dict) else None
        if not isinstance(key, str) or not key.strip():
            violations.append({"code": "MISSING_CANONICAL_KEY", "index": idx})
        elif key in seen:
            violations.append({"code": "DUPLICATE_CANONICAL_KEY", "index": idx})
        else:
            seen.add(key)
    for entry in trends.get("community_top20") or []:
        title = entry.get("title", "") if isinstance(entry, dict) else ""
        for kw in political_keywords:
            if kw and kw in title:
                violations.append({"code": "POLITICAL_KEYWORD_IN_COMMUNITY", "keyword": kw})
    return violations


def main(argv=None):
    argv = argv or sys.argv[1:]
    violations = []
    try:
        if "--feed" in argv:
            violations += feed_invariants(json.load(open(argv[argv.index("--feed") + 1], encoding="utf-8")))
        if "--trends" in argv:
            violations += trends_invariants(json.load(open(argv[argv.index("--trends") + 1], encoding="utf-8")))
    except (OSError, json.JSONDecodeError, IndexError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    for v in violations:
        print(v)
    return 1 if violations else 0


if __name__ == "__main__":
    raise SystemExit(main())
