"""Card display guardrails: null -> 확인 필요, never estimate (Neon R35 condensed)."""
UNKNOWN="확인 필요"
def fmt_krw(v):
    return (f"{int(v):,}원",True) if isinstance(v,(int,float)) and not isinstance(v,bool) and v>=0 else (UNKNOWN,False)
def completeness(benefit,fee,min_spend):
    ok=[bool(benefit),fmt_krw(fee)[1],fmt_krw(min_spend)[1]]
    return "complete" if all(ok) else "incomplete" if not any(ok) else "partial"
def disclaimer(level,stale=False):
    base={"complete":"참고용 정보입니다. 카드사 공식 약관을 확인하세요.",
          "partial":"일부 항목이 미확인이라 추정하지 않았습니다. 카드사 공식 약관을 확인하세요.",
          "incomplete":"핵심 조건이 미확인입니다. 카드사 공식 채널에서 확인하세요."}.get(level,"카드사 공식 채널에서 확인하세요.")
    return base+(" 갱신 시점이 오래돼 재확인이 필요합니다." if stale else "")
