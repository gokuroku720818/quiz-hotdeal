from tools.card_guardrails import completeness, disclaimer, fmt_krw


def test_null():
    assert fmt_krw(None)==("확인 필요",False) and fmt_krw(0)==("0원",True)
def test_levels():
    assert completeness("혜택",10000,300000)=="complete"
    assert completeness(None,None,None)=="incomplete"
    assert "재확인" in disclaimer("partial",stale=True)
