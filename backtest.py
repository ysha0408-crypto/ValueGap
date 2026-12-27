"""평가 요소를 하나씩 더할 때 실제로 나아지는지 비교. 매년 4월 교체, 그 시점까지의 연간 재무와 주가만 사용."""
import numpy as np
import pandas as pd
import config as C
import engine

BIG = 9e9
RULES = {   # 이름: (고르는 조건, 정렬 기준. 작을수록 먼저)
    "저PER": (lambda x: x["per"], lambda x: x["per"]),
    "저PBR": (lambda x: x["pbr"], lambda x: x["pbr"]),
    "상승 여력만": (lambda x: x["upside"] and x["upside"] >= .2, lambda x: -x["upside"]),
    "V2.1 잠정 후보": (lambda x: x["picked"], lambda x: -x["score"]),
    "V2.1 + 이익 추세": (lambda x: x["picked"] and x["earn_trend"] != "감소", lambda x: -x["score"]),
    "V2.1 + 이동평균선": (lambda x: x["picked"] and x["price_trend"] != "하락", lambda x: -x["score"]),
}


def at_date(co, year):
    a = {y: v for y, v in co["annual"].items() if y < year}
    if year - 1 not in a:
        return None
    return {**co, "annual": a, "latest": a[year - 1], "ttm": a[year - 1], "ttm_prev": a.get(year - 2), "admin": False}


def run(cos, prices, idx, rf, targets=None):
    end = max(p.index[-1] for p in prices.values())
    rows = []
    for y in range(min(min(c["annual"]) for c in cos) + 3, end.year):
        t0, t1 = pd.Timestamp(y, 4, 1), pd.Timestamp(y + 1, 4, 1)
        if end < t1:
            break
        now = [c for c in (at_date(c, y) for c in cos) if c]
        res, _ = engine.analyze(now, {c["code"]: prices[c["code"]].loc[:t0] for c in now},
                                {k: v.loc[:t0] for k, v in idx.items()}, rf, targets)
        if len(res) < 20:
            continue

        def ret(code):   # 신호 다음 거래일 종가에 매수, 1년 뒤 같은 방식으로 매도. 배당은 미반영
            s = prices[code]["Close"]
            a, b = s.loc[s.index > t0], s.loc[s.index > t1]
            return (b.iloc[0] if len(b) else s.iloc[-1]) / a.iloc[0] - 1 if len(a) else np.nan
        row = {"연도": y, "전체 평균": np.nanmean([ret(x["code"]) for x in res])}
        for name, (cond, key) in RULES.items():
            pick = sorted((x for x in res if cond(x)), key=key)[:C.BT_MAX_STOCKS]
            # 후보가 부족하면 나머지는 현금
            row[name] = np.nansum([ret(x["code"]) - C.BT_COST for x in pick]) / C.BT_MAX_STOCKS
            row[name + " 수"] = len(pick)
        rows.append(row)
    return pd.DataFrame(rows)


def summary(df):
    out = []
    for c in ["전체 평균", *RULES]:
        r, base = df[c], c == "전체 평균"
        out.append({"규칙": c, "연평균": (1 + r).prod() ** (1 / len(r)) - 1, "최악의 해": r.min(),
                    "평균보다 나은 해": "-" if base else f"{int((r > df['전체 평균']).sum())}/{len(r)}",
                    "평균 종목 수": "-" if base else round(df[c + " 수"].mean(), 1)})
    return pd.DataFrame(out)
