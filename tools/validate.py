#!/usr/bin/env python3
"""Pre-push & CI validator for quiz-hotdeal.

Validates:
1. JSON schemas: feed.json, trends.json, cards.json (C6 null preservation)
2. HTML constraints: C1 (self-contained mini-apps + static <a href>), C2 (room diff),
   C4 (canonical paths), marker balance, FALLBACK_TRENDS parity & XSS safety
3. Secret leak guard (C8): blocks plaintext token/API key patterns
4. Idempotency (G1): optional --check-idempotent via tools/build.py --check

Designed with Gemini 4 Neon (2026-12-12), supervisor-verified against the
live repo (root index parity + import path fixes).
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import shutil
import subprocess
import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ROOM1_PATH = ROOT / "mini-apps" / "toss-quiz-hotdeal" / "index.html"
ROOM2_PATH = ROOT / "mini-apps" / "toss-quiz-hotdeal-3" / "index.html"
WEB_ROOT_PATH = ROOT / "index.html"
WEB_JS_PATH = ROOT / "web" / "web.js"

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("github_classic_pat", re.compile(r"\bghp_[A-Za-z0-9]{20,}\b")),
    ("github_fine_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("openai_like_key", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
)

C6_FORBIDDEN_GUESS_TOKENS = ("추정", "예상", "약 ", "TBD", "TODO", "?")
URL_RE = re.compile(r"^https?://\S+$")
# User rule 2026-12-12: products without a Coupang Partners deep link are
# discarded entirely (no hold/candidate). Published deals must carry a real
# link.coupang.com/a/... partners_url.
PARTNERS_URL_RE = re.compile(r"^https://link\.coupang\.com/a/[A-Za-z0-9]+$")
TITLE_RE = re.compile(r"<title>(.*?)</title>", re.IGNORECASE | re.DOTALL)
FALLBACK_TRENDS_RE = re.compile(r"var FALLBACK_TRENDS = (\{.*\});")
EXT_SCRIPT_RE = re.compile(r'<script[^>]+src=["\']([^"\']+)["\']', re.IGNORECASE)
EXT_CSS_RE = re.compile(r'<link[^>]+rel=["\']stylesheet["\'][^>]+href=["\']([^"\']+)["\']', re.IGNORECASE)
GEN_MARKER_RE = re.compile(r"(?:<!--|/\*)\s*GEN:([A-Z0-9_]+):(START|END)\s*(?:-->|\*/)")
INLINE_SCRIPT_RE = re.compile(r"<script\b([^>]*)>(.*?)</script>", re.IGNORECASE | re.DOTALL)
SCRIPT_SRC_ATTR_RE = re.compile(r"\bsrc\s*=", re.IGNORECASE)
SCRIPT_TYPE_ATTR_RE = re.compile(r'\btype\s*=\s*["\']?([^"\'\s>]+)', re.IGNORECASE)
JS_SCRIPT_TYPES = frozenset({"", "text/javascript", "application/javascript",
                             "application/ecmascript", "text/ecmascript", "module"})


class ValidationReport:
    def __init__(self) -> None:
        self.passes: list[str] = []
        self.warns: list[str] = []
        self.fails: list[str] = []

    def ok(self, msg: str) -> None:
        self.passes.append(msg)

    def warn(self, msg: str) -> None:
        self.warns.append(msg)

    def fail(self, msg: str) -> None:
        self.fails.append(msg)

    def print_summary(self) -> None:
        for m in self.passes:
            print(f"[PASS] {m}")
        for m in self.warns:
            print(f"[WARN] {m}")
        for m in self.fails:
            print(f"[FAIL] {m}", file=sys.stderr)
        print(
            f"SUMMARY: pass={len(self.passes)} warn={len(self.warns)} fail={len(self.fails)}"
        )


def load_json_checked(path: Path, report: ValidationReport) -> dict | None:
    if not path.exists():
        report.fail(f"missing file: {path.relative_to(ROOT)}")
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        report.fail(f"invalid JSON in {path.relative_to(ROOT)}: {exc}")
        return None
    if not isinstance(data, dict):
        report.fail(f"root of {path.relative_to(ROOT)} must be JSON object")
        return None
    return data


def validate_trends_json(report: ValidationReport) -> dict | None:
    data = load_json_checked(ROOT / "trends.json", report)
    if data is None:
        return None

    if data.get("version") != 2:
        report.fail(f"trends.json: expected version=2, got {data.get('version')!r}")
    updated_at = data.get("updated_at")
    try:
        datetime.fromisoformat(str(updated_at))
    except Exception:
        report.fail(f"trends.json: invalid ISO8601 updated_at={updated_at!r}")

    items = data.get("items")
    if not isinstance(items, list) or len(items) == 0:
        report.fail("trends.json: items must be non-empty list")
        return data

    if len(items) != 10:
        report.warn(f"trends.json: items count is {len(items)} (expected 10)")

    seen_ranks: set[int] = set()
    for idx, item in enumerate(items, 1):
        for key in ("keyword", "summary", "category", "naver_url", "google_url", "rank"):
            if not item.get(key) and item.get(key) != 0:
                report.fail(f"trends.json: items[{idx}] missing {key}")
        rank = item.get("rank")
        if isinstance(rank, int):
            if rank in seen_ranks:
                report.fail(f"trends.json: duplicate keyword rank {rank}")
            seen_ranks.add(rank)
        for ukey in ("naver_url", "google_url"):
            uval = str(item.get(ukey) or "")
            if not URL_RE.match(uval):
                report.fail(f"trends.json: items[{idx}].{ukey} invalid URL: {uval!r}")
        rep = item.get("representative_news") or {}
        if rep.get("url") and not URL_RE.match(str(rep.get("url"))):
            report.fail(f"trends.json: items[{idx}].representative_news.url invalid")

    comm = data.get("community_top20") or data.get("community_top10") or []
    if not isinstance(comm, list) or len(comm) == 0:
        report.fail("trends.json: community_top20/community_top10 must be non-empty")
    else:
        for idx, c in enumerate(comm, 1):
            for key in ("title", "category", "source", "source_label", "url", "rank"):
                if not c.get(key) and c.get(key) != 0:
                    report.fail(f"trends.json: community[{idx}] missing {key}")
            if not URL_RE.match(str(c.get("url") or "")):
                report.fail(f"trends.json: community[{idx}].url invalid")

    report.ok(f"trends.json schema valid (items={len(items)}, community={len(comm)})")
    return data


def validate_feed_json(report: ValidationReport) -> dict | None:
    data = load_json_checked(ROOT / "feed.json", report)
    if data is None:
        return None

    for key in ("version", "updated_at", "disclosure", "hotdeals"):
        if key not in data:
            report.fail(f"feed.json: missing top-level key {key}")

    # Quiz feature removed 2026-12-12: the key must not come back.
    if "quizzes" in data:
        report.fail("feed.json: deprecated key 'quizzes' must not exist (quiz feature removed)")
    hotdeals = data.get("hotdeals") or []
    if not isinstance(hotdeals, list) or len(hotdeals) == 0:
        report.fail("feed.json: hotdeals must be non-empty list")

    deal_ids: set[str] = set()
    for idx, d in enumerate(hotdeals, 1):
        did = str(d.get("id") or "")
        if not did:
            report.fail(f"feed.json: hotdeals[{idx}] missing id")
        elif did in deal_ids:
            report.fail(f"feed.json: duplicate hotdeal id {did}")
        deal_ids.add(did)

        if not d.get("title") or not d.get("price"):
            report.fail(f"feed.json: hotdeals[{idx}] ({did}) missing title or price")

        if did.startswith("deal-"):
            purl = str(d.get("partners_url") or "")
            if not PARTNERS_URL_RE.match(purl):
                report.fail(
                    f"feed.json: hotdeals[{idx}] ({did}) partners_url must be a "
                    "link.coupang.com/a/... deep link (no-link products are discarded)"
                )
            if d.get("origin_url") and not URL_RE.match(str(d.get("origin_url"))):
                report.fail(f"feed.json: hotdeals[{idx}] ({did}) invalid origin_url")
        elif did.startswith("card-"):
            if not d.get("summary") and not d.get("note"):
                report.warn(f"feed.json: card deal {did} has neither summary nor note")

        # Phase 2: static render contract must be explicit on every deal
        rs = d.get("render_static")
        if not isinstance(rs, bool):
            report.fail(f"feed.json: hotdeals[{idx}] ({did}) render_static must be bool")
        elif rs:
            if not isinstance(d.get("render"), dict):
                report.fail(f"feed.json: hotdeals[{idx}] ({did}) render_static=True but no render object")
            if not URL_RE.match(str(d.get("partners_url") or "")):
                report.fail(f"feed.json: hotdeals[{idx}] ({did}) render_static=True but partners_url invalid")
            # User rule 2026-12-12: every published hotdeal must carry price-history
            # gauge data (min/avg/max labels + render.gauge). gauge: null is banned.
            # 2026-12-12: 와우가 라벨 누락 시 비와우 방문자에게 가격이 다르게 보임 -> 필수
            if did.startswith("deal-") and not str((d.get("render") or {}).get("price_label") or "").strip():
                report.fail(
                    f"feed.json: hotdeals[{idx}] ({did}) render.price_label required "
                    "(와우 회원가 등 가격 기준 라벨 필수)"
                )
            gauge = (d.get("render") or {}).get("gauge") if isinstance(d.get("render"), dict) else None
            if not isinstance(gauge, dict):
                report.fail(
                    f"feed.json: hotdeals[{idx}] ({did}) render.gauge required "
                    "(price-history gauge mandatory, gauge: null banned)"
                )
            else:
                for field in ("head_title", "head_now", "aria_label", "pin_left", "src"):
                    if not str(gauge.get(field) or "").strip():
                        report.fail(f"feed.json: hotdeals[{idx}] ({did}) render.gauge.{field} required")
                labels = gauge.get("labels")
                if (
                    not isinstance(labels, list)
                    or len(labels) != 3
                    or any(not str(label or "").strip() for label in labels)
                ):
                    report.fail(
                        f"feed.json: hotdeals[{idx}] ({did}) render.gauge.labels must be "
                        "3 non-empty labels (min/avg/max)"
                    )
        elif not d.get("render_exclude_reason"):
            report.warn(f"feed.json: hotdeals[{idx}] ({did}) render_static=False without render_exclude_reason")

    report.ok(f"feed.json schema valid (hotdeals={len(hotdeals)})")
    return data


def _live_deal_count(feed: dict) -> int:
    """web.js feedDeals()·build.py live_deal_count()와 동일 기준."""
    count = 0
    for deal in feed.get("hotdeals") or []:
        if not isinstance(deal, dict):
            continue
        if str(deal.get("id") or "").startswith(("card-", "notice-")):
            continue
        if deal.get("title") or deal.get("name"):
            count += 1
    return count


def _git_feed_baseline(ref: str) -> int | None:
    try:
        out = subprocess.run(
            ["git", "show", f"{ref}:feed.json"],
            cwd=ROOT, capture_output=True, text=True, timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    try:
        return _live_deal_count(json.loads(out.stdout))
    except (json.JSONDecodeError, AttributeError):
        return None


def validate_feed_drop_gate(feed: dict | None, report: ValidationReport) -> None:
    """feed.json 이상치(급감) 덮어쓰기 차단 게이트.

    0건 차단은 validate_feed_json에 이미 있다. 여기서는 수집 실패·부분
    덮어쓰기로 라이브 딜이 한 번에 반토막 나는 경우를 막는다.
    기준선은 HEAD와 origin/main 중 큰 쪽(커밋 전·푸시 전 양쪽에서 동작).
    의도된 대량 하차는 FEED_DROP_ALLOW=1 로만 통과시킨다.
    """
    if not feed:
        return
    import os

    current = _live_deal_count(feed)
    baselines = [b for b in (_git_feed_baseline("HEAD"), _git_feed_baseline("origin/main")) if b]
    if not baselines:
        report.warn("feed drop gate: no git baseline; skipped")
        return
    baseline = max(baselines)
    if current * 2 < baseline and baseline - current >= 5:
        if os.environ.get("FEED_DROP_ALLOW") == "1":
            report.warn(
                f"feed drop gate: live deals {baseline} -> {current} "
                "(>50% drop) allowed via FEED_DROP_ALLOW=1"
            )
        else:
            report.fail(
                f"feed.json: live deals 급감 {baseline} -> {current} (>50%, -{baseline - current}건). "
                "수집 실패·부분 덮어쓰기 의심 — 기존 데이터 유지하고 원인 확인할 것. "
                "의도된 대량 하차면 FEED_DROP_ALLOW=1 로 재실행"
            )
    else:
        report.ok(f"feed drop gate (live={current}, baseline={baseline})")


def validate_static_deals(feed: dict | None, report: ValidationReport) -> None:
    """Phase 2: GEN:DEALS_LIST static cards must match feed render_static set."""
    if not feed:
        return
    static = [d for d in (feed.get("hotdeals") or []) if d.get("render_static") is True]
    expected_urls = [str(d.get("partners_url") or "") for d in static]
    for label, path in (("WebRoot", WEB_ROOT_PATH), ("Room1", ROOM1_PATH), ("Room2", ROOM2_PATH)):
        if not path.exists():
            report.fail(f"{label}: missing {path}")
            continue
        text = path.read_text(encoding="utf-8")
        i = text.find('id="dealList"')
        seg = text[i:] if i >= 0 else ""
        # dealList ends at feed-banner; count only cards before it
        banner = seg.find('class="feed-banner"')
        seg_cards = seg[:banner] if banner >= 0 else seg
        n_cards = len(re.findall(r'<article class="card[ "]', seg_cards))
        hrefs = re.findall(r'class="deal-link" href="([^"]+)"', seg_cards)
        notice = re.search(r"오늘 검증을 통과한 (\d+)건", text)
        live = _live_deal_count(feed)
        if not notice:
            report.fail(f"{label}: deal notice count not found (expected {live}건)")
        elif int(notice.group(1)) != live:
            report.fail(f"{label}: deal notice {notice.group(1)}건 != feed live deals {live}건")
        if n_cards != len(static):
            report.fail(f"{label}: static deal cards={n_cards} != feed render_static={len(static)}")
        elif hrefs != expected_urls:
            report.fail(f"{label}: static deal-link hrefs diverge from feed partners_url order")
        else:
            report.ok(f"{label}: static deals parity (cards={n_cards}, links match feed)")


def validate_cards_json(report: ValidationReport) -> None:
    path = ROOT / "cards.json"
    if not path.exists():
        report.warn("cards.json not present; skipped")
        return
    data = load_json_checked(path, report)
    if data is None:
        return

    cards = data.get("cards")
    count = data.get("count")
    if not isinstance(cards, list):
        report.fail("cards.json: cards must be list")
        return
    if count != len(cards):
        report.fail(f"cards.json: count={count} != len(cards)={len(cards)}")

    seen_ids: set[str] = set()
    null_fee = 0
    null_prev = 0
    for idx, card in enumerate(cards, 1):
        cid = str(card.get("card_id") or "")
        if not cid or cid in seen_ids:
            report.fail(f"cards.json: invalid/duplicate card_id at index {idx}")
            break
        seen_ids.add(cid)

        # C6 guard: null is valid & must stay null; disallow guessed placeholders.
        # Supervisor-verified 2026-12-12: values are int or null only.
        for fld in ("annual_fee", "prev_month_min"):
            val = card.get(fld)
            if val is None:
                if fld == "annual_fee":
                    null_fee += 1
                else:
                    null_prev += 1
            elif isinstance(val, str):
                if any(tok in val for tok in C6_FORBIDDEN_GUESS_TOKENS):
                    report.fail(f"cards.json: C6 violation suspected in {cid}.{fld}={val!r}")
            elif not isinstance(val, int):
                report.fail(f"cards.json: {cid}.{fld} must be int or null, got {type(val).__name__}")

    report.ok(
        f"cards.json schema/C6 valid (count={len(cards)}, null_annual_fee={null_fee}, null_prev_month_min={null_prev})"
    )

    # Mini-app cards-data.js must byte-match tools/build_cards_data.py output
    # so a cards.json edit can never ship with stale mini-app card data.
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        import build_cards_data

        expected = build_cards_data.build_text()
        for target in build_cards_data.TARGETS:
            rel = target.relative_to(ROOT)
            if not target.exists():
                report.fail(f"{rel} missing; run tools/build_cards_data.py")
            elif target.read_text(encoding="utf-8") != expected:
                report.fail(f"{rel} stale vs cards.json; run tools/build_cards_data.py")
            else:
                report.ok(f"{rel} in sync with cards.json")
    except Exception as exc:  # generator broken == validation failure
        report.fail(f"build_cards_data check failed: {exc}")


def check_markers_balanced(path: Path, text: str, report: ValidationReport) -> None:
    stack: dict[str, list[str]] = {}
    for m in GEN_MARKER_RE.finditer(text):
        name, kind = m.group(1), m.group(2)
        stack.setdefault(name, []).append(kind)
    for name, seq in stack.items():
        if seq != ["START", "END"]:
            report.fail(f"{path.relative_to(ROOT)}: unbalanced GEN:{name} markers: {seq}")
    if stack:
        report.ok(f"{path.relative_to(ROOT)}: markers balanced ({', '.join(sorted(stack))})")


def github_top5_counts(text: str) -> dict[str, int]:
    """#sec-github 섹션별 gh-card 수. 블록이 없으면 0으로 센다(G1 가드용)."""
    counts: dict[str, int] = {}
    starts = [
        (m.group(1), m.start())
        for m in re.finditer(r'id="gh-sec-(trending|rising|legend)"', text)
    ]
    for i, (name, start) in enumerate(starts):
        end = starts[i + 1][1] if i + 1 < len(starts) else len(text)
        # 마지막 블록 뒤 다른 섹션 카드가 섞이지 않게 다음 sec- 경계에서 자른다.
        nxt = text.find('id="sec-', start + 10)
        if nxt >= 0:
            end = min(end, nxt)
        counts[name] = text[start:end].count('<article class="gh-card"')
    for name in ("trending", "rising", "legend"):
        counts.setdefault(name, 0)
    return counts


def validate_html_targets(trends: dict | None, report: ValidationReport, *, scope: str) -> None:
    # C4: Canonical paths exist
    for p in (WEB_ROOT_PATH, ROOM1_PATH, ROOM2_PATH):
        if not p.exists() or p.stat().st_size == 0:
            report.fail(f"C4 canonical target missing or empty: {p.relative_to(ROOT)}")
            return

    r1_text = ROOM1_PATH.read_text(encoding="utf-8")
    r2_text = ROOM2_PATH.read_text(encoding="utf-8")
    web_text = WEB_ROOT_PATH.read_text(encoding="utf-8")

    # C2: Room differentiation
    t1 = TITLE_RE.search(r1_text)
    t2 = TITLE_RE.search(r2_text)
    if not t1 or "(2번방)" in t1.group(1):
        report.fail(f"C2 Room 1 <title> invalid: {t1.group(1) if t1 else None!r}")
    if not t2 or "(2번방)" not in t2.group(1):
        report.fail(f"C2 Room 2 <title> must contain '(2번방)': {t2.group(1) if t2 else None!r}")
    h1 = hashlib.sha256(r1_text.encode("utf-8")).hexdigest()
    h2 = hashlib.sha256(r2_text.encode("utf-8")).hexdigest()
    if h1 == h2:
        report.fail("C2 Room 1 and Room 2 HTML files are identical (room diff overwritten)")
    else:
        report.ok("C2 Room 1 / Room 2 title & content differentiation preserved")

    # C1: Mini-apps self-contained (no external script/stylesheet refs)
    for label, _path, text in (("Room1", ROOM1_PATH, r1_text), ("Room2", ROOM2_PATH, r2_text)):
        ext_scripts = EXT_SCRIPT_RE.findall(text)
        ext_css = EXT_CSS_RE.findall(text)
        if ext_scripts:
            report.fail(f"C1 {label} contains external <script src>: {ext_scripts}")
        if ext_css:
            report.fail(f"C1 {label} contains external stylesheet <link>: {ext_css}")
        if not ext_scripts and not ext_css:
            report.ok(f"C1 {label} self-contained (0 external script/css refs)")

    # P1: 웹=앱 동일 세팅 패리티 (2026-12-12 사용자 지시).
    # 허용 차이: 테마(1번방 화이트/2번방 다크), 2번방 필터, 고유 title(C2).
    # 그 외 탭·섹션·핫딜 카드·시세 게이지 구성이 한쪽에만 있으면 실패.
    parity = {}
    for label, text in (("WebRoot", web_text), ("Room1", r1_text), ("Room2", r2_text)):
        parity[label] = (
            tuple(sorted(re.findall(r'id="(tab-[^"]+)"', text))),
            tuple(sorted(re.findall(r'id="(sec-[^"]+)"', text))),
            text.count('class="price-gauge"'),
            len(re.findall(r'<article class="card[ "]', text)),
        )
    if len(set(parity.values())) == 1:
        report.ok(f"P1 web/app parity (tabs/sections/gauges/cards identical: {parity['WebRoot']})")
    else:
        report.fail(f"P1 web/app parity broken (웹=앱 동일 세팅 위반): {parity}")

    # G1: GitHub TOP5 0건/부분 수집 가드 (2026-12-23 대표님 승인).
    # Trending은 공식 API가 없어 DOM 변경 시 스크래핑이 0건이 될 수 있다.
    # 섹션별 정확히 5장(총 15장)이 아니면 기존 데이터를 덮어쓴 것으로 보고
    # 푸시/CI를 차단한다. 수집 결과가 비정상이면 반영하지 말고 기존 유지+알림.
    for label, text in (("WebRoot", web_text), ("Room1", r1_text), ("Room2", r2_text)):
        counts = github_top5_counts(text)
        if counts == {"trending": 5, "rising": 5, "legend": 5}:
            report.ok(f"G1 {label} GitHub TOP5 cards complete (5/5/5)")
        else:
            report.fail(
                f"G1 {label} GitHub TOP5 card counts abnormal: {counts} "
                "(expected 5/5/5; 0건·부분 수집이면 기존 데이터 유지하고 알릴 것)"
            )

    # Marker balance across all 3 HTML files
    for p, txt in ((WEB_ROOT_PATH, web_text), (ROOM1_PATH, r1_text), (ROOM2_PATH, r2_text)):
        check_markers_balanced(p, txt, report)

    # Trends parity & static <a href> verification (C1).
    # Supervisor extension: root index.html is a build target too (since
    # fa351ea), so it gets the same parity check as the rooms.
    if trends is not None and scope in ("all", "trends", "html"):
        exp_kw = len(trends.get("items") or [])
        exp_comm = len(trends.get("community_top20") or trends.get("community_top10") or [])
        exp_ts = trends.get("updated_at")

        for label, _path, text in (
            ("WebRoot", WEB_ROOT_PATH, web_text),
            ("Room1", ROOM1_PATH, r1_text),
            ("Room2", ROOM2_PATH, r2_text),
        ):
            m = FALLBACK_TRENDS_RE.search(text)
            if not m:
                report.fail(f"{label}: FALLBACK_TRENDS not found")
            else:
                try:
                    snap = json.loads(m.group(1).replace("<\\/", "</"))
                    snap_kw = len(snap.get("items") or [])
                    snap_comm = len(snap.get("community_top20") or snap.get("community_top10") or [])
                    if snap.get("updated_at") != exp_ts:
                        report.fail(
                            f"{label}: FALLBACK_TRENDS updated_at={snap.get('updated_at')!r} != trends.json {exp_ts!r}"
                        )
                    elif snap_kw != exp_kw or snap_comm != exp_comm:
                        report.fail(
                            f"{label}: FALLBACK_TRENDS counts (kw={snap_kw}, comm={snap_comm}) "
                            f"!= trends.json (kw={exp_kw}, comm={exp_comm})"
                        )
                    else:
                        report.ok(f"{label}: FALLBACK_TRENDS snapshot synced ({exp_ts}, kw={snap_kw}, comm={snap_comm})")
                except json.JSONDecodeError as exc:
                    report.fail(f"{label}: FALLBACK_TRENDS invalid JSON: {exc}")

            kw_cards = len(re.findall(r'<article class="trend-card" data-set="keywords">', text))
            comm_cards = len(re.findall(r'<article class="trend-card" data-set="community"', text))
            if kw_cards != exp_kw:
                report.fail(f"{label}: static keyword cards={kw_cards} != trends.json={exp_kw}")
            if comm_cards != exp_comm:
                report.fail(f"{label}: static community cards={comm_cards} != trends.json={exp_comm}")
            if kw_cards == exp_kw and comm_cards == exp_comm:
                report.ok(f"{label}: static #trendsList counts match (kw={kw_cards}, comm={comm_cards})")

            # Static <a href> sanity inside trendsList
            t_start = text.find('id="trendsList"')
            if t_start >= 0:
                t_slice = text[t_start : t_start + 80000]
                bad_hrefs = re.findall(r'href=["\'](?:\s*|javascript:[^"\']*)["\']', t_slice, re.IGNORECASE)
                if bad_hrefs:
                    report.fail(f"{label}: unsafe/empty href in #trendsList: {bad_hrefs[:3]}")



_NODE_BATCH_SCRIPT = r"""
const vm = require('vm');
let input = '';
process.stdin.setEncoding('utf8');
process.stdin.on('data', (c) => { input += c; });
process.stdin.on('end', () => {
  const items = JSON.parse(input);
  const results = items.map((item) => {
    try {
      if (item.module && vm.SourceTextModule) {
        new vm.SourceTextModule(item.code, { identifier: item.label });
      } else {
        new vm.Script(item.code, { filename: item.label });
      }
      return { label: item.label, error: null };
    } catch (e) {
      return { label: item.label, error: String(e && e.message || e).split('\n')[0] };
    }
  });
  process.stdout.write(JSON.stringify(results));
});
"""


def _node_check_batch(node_bin: str, items: list[dict]) -> dict[str, str | None]:
    """JS 문법 검사를 node 1프로세스로 일괄 수행 (기존 파일당 subprocess 9회 대체)."""
    if not items:
        return {}
    try:
        proc = subprocess.run(
            [node_bin, "--experimental-vm-modules", "-e", _NODE_BATCH_SCRIPT],
            input=json.dumps(items), capture_output=True, text=True, timeout=30,
        )
    except subprocess.TimeoutExpired:
        return {it["label"]: "node batch check timed out (30s)" for it in items}
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
        msg = " | ".join(line.strip() for line in err.splitlines()[:3])
        return {it["label"]: msg for it in items}
    return {r["label"]: r["error"] for r in json.loads(proc.stdout)}


def validate_js_syntax(report: ValidationReport) -> None:
    """S1: JS 문법 검사. 문법 오류 1개가 전 사용자 앱을 멈추는 것을 푸시 전에 차단."""
    node_bin = shutil.which("node")
    if not node_bin:
        report.warn("S1 JS syntax check skipped: 'node' executable not found in PATH")
        return

    standalone_targets: list[Path] = [WEB_JS_PATH]
    try:
        sys.path.insert(0, str(ROOT / "tools"))
        import build_cards_data

        standalone_targets.extend(build_cards_data.TARGETS)
    except Exception:
        standalone_targets.extend([
            ROOM1_PATH.parent / "cards-data.js",
            ROOM2_PATH.parent / "cards-data.js",
        ])

    items: list[dict] = []
    errors = 0
    for js_path in dict.fromkeys(standalone_targets):
        if not js_path.exists():
            report.fail(f"S1 JS syntax check: missing {js_path.relative_to(ROOT)}")
            errors += 1
            continue
        items.append({
            "label": f"file:{js_path.relative_to(ROOT)}",
            "code": js_path.read_text(encoding="utf-8"),
            "module": js_path.suffix == ".mjs",
        })

    for label, html_path in (("WebRoot", WEB_ROOT_PATH), ("Room1", ROOM1_PATH), ("Room2", ROOM2_PATH)):
        if not html_path.exists():
            continue
        text = html_path.read_text(encoding="utf-8")
        for idx, match in enumerate(INLINE_SCRIPT_RE.finditer(text), 1):
            attrs, body = match.group(1), match.group(2)
            if SCRIPT_SRC_ATTR_RE.search(attrs) or not body.strip():
                continue
            t_match = SCRIPT_TYPE_ATTR_RE.search(attrs)
            script_type = t_match.group(1).lower() if t_match else ""
            if script_type not in JS_SCRIPT_TYPES:
                continue
            html_line = text.count("\n", 0, match.start(2)) + 1
            items.append({
                "label": f"inline:{label}#{idx}@L{html_line}",
                "code": body,
                "module": script_type == "module",
            })

    results = _node_check_batch(node_bin, items)
    files_ok = inline_ok = 0
    for item in items:
        err = results.get(item["label"], "node batch check: missing result")
        if err:
            report.fail(f"S1 JS syntax error in {item['label']}: {err}")
            errors += 1
        elif item["label"].startswith("file:"):
            files_ok += 1
        else:
            inline_ok += 1

    if errors == 0:
        report.ok(f"S1 JS syntax valid via node ({files_ok} files, {inline_ok} inline blocks)")


CSP_META_RE = re.compile(
    r'<meta http-equiv="Content-Security-Policy" content="([^"]*)" />'
)


def validate_csp_hashes(report: ValidationReport) -> None:
    """S2: CSP script-src 해시가 인라인 스크립트와 일치하는지 검사.

    해시가 어긋나면 브라우저가 메인 스크립트 전체를 차단해 탭 전환 등
    모든 JS가 죽는다(2026-12-30 개편 커밋 1e68915 사고). HTML을 손으로
    고쳤으면 tools/build.py 로 해시를 재생성해야 한다.
    """
    errors = 0
    checked = 0
    for label, html_path in (("WebRoot", WEB_ROOT_PATH), ("Room1", ROOM1_PATH), ("Room2", ROOM2_PATH)):
        if not html_path.exists():
            continue
        text = html_path.read_text(encoding="utf-8")
        meta = CSP_META_RE.search(text)
        if not meta:
            report.fail(f"S2 CSP meta missing in {label}")
            errors += 1
            continue
        policy = meta.group(1)
        for idx, match in enumerate(INLINE_SCRIPT_RE.finditer(text), 1):
            attrs, body = match.group(1), match.group(2)
            if SCRIPT_SRC_ATTR_RE.search(attrs) or not body.strip():
                continue
            digest = base64.b64encode(
                hashlib.sha256(body.encode("utf-8")).digest()
            ).decode()
            checked += 1
            if f"'sha256-{digest}'" not in policy:
                report.fail(
                    f"S2 CSP hash mismatch in {label} inline script #{idx}: "
                    "browser would block it; regenerate via tools/build.py"
                )
                errors += 1
    if errors == 0:
        report.ok(f"S2 CSP inline-script hashes match ({checked} blocks, 3 files)")


def validate_no_secrets(report: ValidationReport) -> None:
    scan_targets = [
        ROOT / "feed.json",
        ROOT / "trends.json",
        WEB_ROOT_PATH,
        ROOM1_PATH,
        ROOM2_PATH,
        ROOT / "tools" / "build.py",
        ROOT / "tools" / "validate.py",
    ]
    wf_dir = ROOT / ".github" / "workflows"
    if wf_dir.exists():
        scan_targets.extend(wf_dir.glob("*.yml"))
        scan_targets.extend(wf_dir.glob("*.yaml"))

    hits = 0
    for p in scan_targets:
        if not p.exists():
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        for pname, pat in SECRET_PATTERNS:
            if pat.search(text):
                report.fail(f"C8 potential plaintext secret ({pname}) in {p.relative_to(ROOT)}")
                hits += 1
    if hits == 0:
        report.ok(f"C8 secret scan clean ({len(scan_targets)} files checked)")


def validate_idempotency(scope: str, report: ValidationReport) -> None:
    from tools import build as ssot_build

    section = "trends" if scope in ("trends", "html") else scope
    if section not in ("trends", "feed", "cards", "all"):
        section = "trends"
    # Phase 2: all sections are marker-gated/idempotent; check everything
    check_section = "trends,feed,cards" if scope == "all" else section
    rc = ssot_build.main(["--sections", check_section, "--check"])
    if rc != 0:
        report.fail(f"G1 idempotency check failed (build --sections {check_section} --check != 0)")
    else:
        report.ok(f"G1 idempotency check passed (--sections {check_section}, diff=0)")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate quiz-hotdeal SSOT data & HTML outputs.")
    parser.add_argument(
        "--scope",
        choices=("all", "trends", "feed", "cards", "html"),
        default="all",
        help="Validation scope (default: all)",
    )
    parser.add_argument(
        "--check-idempotent",
        action="store_true",
        help="Verify tools/build.py --check produces 0 diff",
    )
    args = parser.parse_args(argv)

    report = ValidationReport()
    trends_data: dict | None = None
    feed_data: dict | None = None

    if args.scope in ("all", "trends", "html"):
        trends_data = validate_trends_json(report)
    if args.scope in ("all", "feed"):
        feed_data = validate_feed_json(report)
        validate_static_deals(feed_data, report)
        validate_feed_drop_gate(feed_data, report)
    if args.scope in ("all", "cards"):
        validate_cards_json(report)

    validate_html_targets(trends_data, report, scope=args.scope)
    validate_js_syntax(report)
    validate_csp_hashes(report)
    validate_no_secrets(report)

    if args.check_idempotent:
        validate_idempotency(args.scope, report)

    report.print_summary()
    return 1 if report.fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
