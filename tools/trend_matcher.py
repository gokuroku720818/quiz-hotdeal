"""Match trend items to existing hotdeals; never invent deals."""
from tools.deal_quality import jaccard, normalize_title_tokens


def match_trends(trends, hotdeals, threshold=0.35):
    out=[]
    for t in trends:
        tt,_=normalize_title_tokens(t.get("title",""))
        best=None
        for d in hotdeals:
            dt,_=normalize_title_tokens(d.get("title",""))
            s=jaccard(tt,dt)
            if best is None or s>best[0]: best=(s,d)
        if best and best[0]>=threshold:
            out.append({"canonical_key":t.get("canonical_key"),"matched":True,"deal_id":best[1].get("id"),"score":round(best[0],4)})
        else:
            out.append({"canonical_key":t.get("canonical_key"),"matched":False,"reason":"BELOW_THRESHOLD","best_score":round(best[0],4) if best else 0.0})
    return out
