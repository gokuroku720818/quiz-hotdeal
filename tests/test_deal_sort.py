from tools.build import is_cheap_food, sort_deals


def _deal(title, price, discount):
    return {"title": title, "price": price, "discount": discount}


def test_cheap_food_first_then_discount_desc():
    deals = [
        _deal("수딩크림 100ml", "6,080원", "79.7%"),
        _deal("곰곰 한돈 등뼈 2kg", "6,900원", "59.4%"),
        _deal("아이스 아메리카노 1L 6개", "11,940원", "66.8%"),
        _deal("전기요 L", "22,860원", "71.0%"),
        _deal("고양이 두부 모래 3kg", "16,100원", "51.1%"),
        _deal("한우 소고기 선물세트", "89,000원", "80.0%"),
    ]
    ordered = [d["title"] for d in sort_deals(deals)]
    assert ordered[:2] == ["아이스 아메리카노 1L 6개", "곰곰 한돈 등뼈 2kg"]
    assert ordered[2:] == [
        "한우 소고기 선물세트", "수딩크림 100ml", "전기요 L", "고양이 두부 모래 3kg",
    ]


def test_non_food_food_words_excluded():
    assert not is_cheap_food(_deal("허니 바디워시", "9,900원", "60%"))
    assert is_cheap_food(_deal("김치 10kg", "24,740원", "50.4%"))
