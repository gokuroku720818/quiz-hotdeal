import json
from datetime import datetime

from tools import build
from tools.build import TargetSpec, feed_needs_stamp, run_build

OLD = "2026-12-19T08:00:00+09:00"


def _feed(title="김치 10kg", stamp=OLD):
    return {
        "version": 1,
        "updated_at": stamp,
        "data_updated_at": stamp,
        "disclosure": "x",
        "hotdeals": [{
            "id": "d1",
            "title": title,
            "origin_url": "https://example.com/d1",
            "render_static": False,
            "render_exclude_reason": "test",
        }],
    }


def test_needs_stamp_only_when_content_changed_and_stamp_stale():
    base = _feed()
    assert not feed_needs_stamp(_feed(), [base])  # 무변경
    assert feed_needs_stamp(_feed(title="새 딜"), [base])  # 내용 변경+옛 스탬프
    # 이미 새 스탬프가 찍혀 있으면 다시 찍지 않는다(멱등)
    assert not feed_needs_stamp(
        _feed(title="새 딜", stamp="2026-12-19T09:21:00+09:00"), [base]
    )
    assert feed_needs_stamp({"hotdeals": []}, [base])  # 스탬프 없음
    # 스탬프 찍은 뒤 다시 수정하면(mtime이 뒤) 다시 찍는다
    stamped = _feed(title="새 딜", stamp="2026-12-19T09:21:00+09:00")
    assert feed_needs_stamp(
        stamped, [base],
        feed_mtime=datetime(2026, 12, 19, 10, 0, 0, tzinfo=build.KST),
    )
    assert not feed_needs_stamp(
        stamped, [base],
        feed_mtime=datetime(2026, 12, 19, 9, 21, 0, tzinfo=build.KST),
    )


def test_build_stamps_changed_feed_once_then_idempotent(tmp_path, monkeypatch):
    feed_path = tmp_path / "feed.json"
    feed_path.write_text(
        json.dumps(_feed(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    html_path = tmp_path / "index.html"
    html_path.write_text(
        "<html><head></head><body>"
        "/* GEN:FALLBACK_FEED:START */var FALLBACK_FEED = "
        + json.dumps(_feed(), ensure_ascii=False)
        + ";/* GEN:FALLBACK_FEED:END */"
        '<div id="dealList"><!-- GEN:DEALS_LIST:START -->old'
        "<!-- GEN:DEALS_LIST:END --></div>"
        "</body></html>",
        encoding="utf-8",
    )
    spec = TargetSpec(name="t", path=html_path, kind="web", trends_required=False)

    # 내용 변경 후 빌드하면 스탬프가 갱신된다
    changed = _feed(title="새 딜")
    feed_path.write_text(
        json.dumps(changed, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    monkeypatch.setattr(
        build, "_now_kst",
        lambda: datetime(2026, 12, 19, 12, 9, 30, tzinfo=build.KST),
    )
    assert run_build(sections={"feed"}, feed_path=feed_path, targets=[spec]) == 0
    stamped = json.loads(feed_path.read_text(encoding="utf-8"))
    assert stamped["updated_at"] == "2026-12-19T12:09:30+09:00"
    assert stamped["data_updated_at"] == "2026-12-19T12:09:30+09:00"
    assert "2026-12-19T12:09:30+09:00" in html_path.read_text(encoding="utf-8")

    # 재실행은 diff 0 (스탬프·HTML 모두 그대로), --check도 통과
    feed_before = feed_path.read_text(encoding="utf-8")
    html_before = html_path.read_text(encoding="utf-8")
    monkeypatch.setattr(
        build, "_now_kst",
        lambda: datetime(2026, 12, 19, 13, 0, 0, tzinfo=build.KST),
    )
    assert run_build(sections={"feed"}, feed_path=feed_path, targets=[spec]) == 0
    assert feed_path.read_text(encoding="utf-8") == feed_before
    assert html_path.read_text(encoding="utf-8") == html_before
    assert run_build(
        sections={"feed"}, feed_path=feed_path, targets=[spec], check_only=True
    ) == 0
