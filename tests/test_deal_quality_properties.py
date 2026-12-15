import random

from tools.deal_quality import jaccard, normalize_title_tokens, same_deal, unit_price

WORDS=["일리","원두","생수","삼다수","특가","500g","1kg","2l","키보드","세제"]
def gen(rng): return " ".join(rng.choice(WORDS) for _ in range(rng.randint(1,5)))
def test_properties():
    rng=random.Random(20261215)
    for _ in range(300):
        a,b=gen(rng),gen(rng)
        ta,_=normalize_title_tokens(a); tb,_=normalize_title_tokens(b)
        s=jaccard(ta,tb); assert 0.0<=s<=1.0 and s==jaccard(tb,ta)
        assert normalize_title_tokens(a)==normalize_title_tokens(a)
        up=unit_price(a,rng.randint(-100,50000)); assert up is None or up[0]>=0
        if ta: assert same_deal(a,a,10000,10000) in (True,False)
