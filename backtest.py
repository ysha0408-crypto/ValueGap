"""이동평균선이 실제로 도움이 되는지 비교. 매년 4월 첫 거래일에 교체, 그 시점에 볼 수 있던 연간 재무만 사용."""
import numpy as np
import pandas as pd
import config as C
import engine

RULES = {
    "A 저평가+건전성": lambda x: True,
    "B A+이익 추세": lambda x: x["earn_trend"] in ("증가", "유지", "흑자 전환"),
    "C B+이동평균선": lambda x: x["earn_trend"] in ("증가", "유지", "흑자 전환") and x["price_trend"] != "하락",
}


def at_date(co, year):
    """year년 4월 시점: year-1년까지의 사업보고서만 안다."""
    a = {y: v for y, v in co["annual"].items() if y < year}
    if year - 1 not in a:
        return None
    return {**co, "annual": a, "latest": a[year - 1], "ttm": a[year - 1], "ttm_prev": a.get(year - 2), "admin": False}


def run(cos, prices, idx, rf):
    end = max(p.index[-1] for p in prices.values())
    first = min(min(c["annual"]) for c in cos) + 3
    rows = []
    for y in range(first, end.year):
        t0, t1 = pd.Timestamp(y, 4, 1), pd.Timestamp(y + 1, 4, 1)
        if end < t1:
            break
        now = [c for c in (at_date(c, y) for c in cos) if c]
        past = {c["code"]: prices[c["code"]].loc[:t0] for c in now}
        res, _ = engine.analyze(now, past, {k: v.loc[:t0] for k, v in idx.items()}, rf)
        if len(res) < 30:
            continue
        def ret(code):   # 신호 다음 거래일 종가에 매수, 1년 뒤 같은 방식으로 매도
            s = prices[code]["Close"]
            a, b = s.loc[s.index > t0], s.loc[s.index > t1]
            return (b.iloc[0] if len(b) else s.iloc[-1]) / a.iloc[0] - 1 if len(a) else np.nan
        row = {"연도": y, "전체 평균": np.nanmean([ret(x["code"]) for x in res])}
        # '이익 적자' 같은 공통 탈락 조건은 세 규칙에 똑같이 적용
        pool = [x for x in res if x["picked"]]
        for name, f in RULES.items():
            pick = sorted((x for x in pool if f(x)), key=lambda x: -x["upside"])[:C.BT_MAX_STOCKS]
            row[name] = np.nanmean([ret(x["code"]) for x in pick]) - C.BT_COST if pick else 0.0
            row[name + " 수"] = len(pick)
        rows.append(row)
    return pd.DataFrame(rows)


def summary(df):
    out = []
    for c in ["전체 평균", *RULES]:
        r = df[c]
        out.append({"규칙": c, "연평균": (1 + r).prod() ** (1 / len(r)) - 1, "최악의 해": r.min(),
                    "전체 평균을 이긴 해": "-" if c == "전체 평균" else f"{int((r > df['전체 평균']).sum())}/{len(r)}",
                    "평균 종목 수": "-" if c == "전체 평균" else round(df[c + " 수"].mean(), 1)})
    return pd.DataFrame(out)
