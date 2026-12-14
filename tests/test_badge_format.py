from tools.badge_format import freshness_bucket, render_badges_html, unit_badge_text


def test_unit_badge():
    assert unit_badge_text("일리 원두 1kg", "12,900원") == "1,290원/100g당"
    assert unit_badge_text("올리브유 특가", "19,900원~") is None
    assert unit_badge_text("키보드", "49,000원") is None


def test_freshness():
    assert freshness_bucket(0.5)["label"] == "방금"
    assert freshness_bucket(80)["demote_rank"] == 2
    assert freshness_bucket(None)["label"] == ""


def test_render_escapes():
    out = render_badges_html("세제 1L", "9,900원", 2)
    assert "dq-badge-unit" in out and "style=" not in out
