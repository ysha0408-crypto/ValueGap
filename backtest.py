"""예비 실험용 백테스트. 연 1회 교체하고 시작 월(1·4·7·10월)만 바꿔 결과가 시점 운에 좌우되는지 본다."""
import numpy as np
import pandas as pd
import config as C
import engine

RULES = {   # 이름: (고르는 조건, 정렬 기준. 작을수록 먼저)
    "전체 평균": None,
    "저PER": (lambda x: x["per"], lambda x: x["per"]),
    "저PBR": (lambda x: x["pbr"], lambda x: x["pbr"]),
    "상승 여력만": (lambda x: x["upside"] and x["upside"] >= .2, lambda x: -x["upside"]),
    "ValueGap 후보": (lambda x: x["picked"], lambda x: -x["score"]),
    "후보 + 이동평균선": (lambda x: x["picked"] and x["price_trend"] != "하락", lambda x: -x["score"]),
}
BIAS = """이 결과는 예비 실험입니다. 다음 편향이 남아 있어 규칙 사이의 비교도 왜곡될 수 있으며, 알고리즘 확정에 쓰지 않습니다.
- 현재 상장된 시총 상위 기업만 사용 (상장폐지·탈락 기업 제외)
- 현재의 금리·주식 수·배당성향 사용, 배당 수익 제외
- 정정 후 재무제표 사용, 실제 공시일 대신 4월 1일부터 전년도 실적을 안다고 가정
- 표본이 적고, 시작 월이 다른 결과끼리도 기간이 겹쳐 독립적이지 않음"""


def at_date(co, t):
    last = t.year - 1 if t.month >= 4 else t.year - 2
    a = {y: v for y, v in co["annual"].items() if y <= last}
    if last not in a:
        return None
    return {**co, "annual": a, "latest": a[last], "ttm": a[last], "ttm_prev": a.get(last - 1), "admin": False}


def run(cos, prices, idx, rf, targets=None, months=C.BT_MONTHS):
    end, rows, curves = max(p.index[-1] for p in prices.values()), [], {}
    for m in months:
        for y in range(min(min(c["annual"]) for c in cos) + 3, end.year + 1):
            t0 = pd.Timestamp(y, m, 1); t1 = t0 + pd.DateOffset(years=1)
            if end < t1:
                break
            now = [c for c in (at_date(c, t0) for c in cos) if c]
            res, _ = engine.analyze(now, {c["code"]: prices[c["code"]].loc[:t0] for c in now}, {k: v.loc[:t0] for k, v in idx.items()}, rf, targets)
            if len(res) < 20:
                continue
            cal = pd.DatetimeIndex(sorted(set().union(*(prices[x["code"]].loc[t0:t1].index for x in res[:10]))))
            cal = cal[cal > t0]
            path = lambda code: (lambda s: s / s.iloc[0])(prices[code]["Close"].reindex(cal).ffill().bfill())
            for name, rule in RULES.items():
                pick = res if rule is None else sorted((x for x in res if rule[0](x)), key=rule[1])[:C.BT_MAX_STOCKS]
                slots = len(pick) if rule is None else C.BT_MAX_STOCKS      # 후보가 부족하면 나머지는 현금
                curve = pd.Series(1.0, cal) + sum((path(x["code"]) - 1 for x in pick), pd.Series(0.0, cal)) / slots
                curve -= C.BT_COST * len(pick) / slots if rule else 0
                curves.setdefault((name, m), []).append(curve)
                rows.append({"규칙": name, "시작 월": m, "연도": y, "수익률": curve.iloc[-1] - 1, "종목 수": len(pick)})
    return pd.DataFrame(rows), curves


def summary(df, curves):
    out = []
    for name in RULES:
        d = df[df["규칙"] == name]; base = df[df["규칙"] == "전체 평균"].set_index(["시작 월", "연도"])["수익률"]
        cagr, mdd = [], []
        for m in sorted(d["시작 월"].unique()):
            r = d[d["시작 월"] == m]["수익률"]
            cagr.append((1 + r).prod() ** (1 / len(r)) - 1)
            lv, full = 1.0, []
            for c in curves[(name, m)]:
                full.append(c * lv); lv *= c.iloc[-1]
            full = pd.concat(full); mdd.append((full / full.cummax() - 1).min())
        ex = d.set_index(["시작 월", "연도"])["수익률"] - base
        out.append({"규칙": name, "연평균(시작 월 평균)": np.mean(cagr), "시작 월별 최저": min(cagr), "시작 월별 최고": max(cagr),
                    "최대 낙폭": min(mdd), "연 초과수익": ex.mean(), "평균 종목 수": round(d["종목 수"].mean(), 1)})
    return pd.DataFrame(out)
