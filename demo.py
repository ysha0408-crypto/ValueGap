"""설치·화면 확인용 가상 데이터. 실제 기업이 아닙니다."""
import numpy as np
import pandas as pd

IND = [("264", "통신장비", .09), ("261", "반도체", .16), ("107", "식품", .06), ("212", "의약품", .12),
       ("303", "자동차부품", .05), ("582", "소프트웨어", .15), ("471", "유통", .04), ("204", "화장품", .10)]


def make(seed=7, per=10, end="2026-12-24", days=2600):
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range(end=end, periods=days)
    mkt = rng.normal(.0002, .009, days)
    index = pd.Series(2500 * np.exp(np.cumsum(mkt)), dates)
    cos, prices, n = [], {}, 0
    last = pd.Timestamp(end).year - 1
    groups = IND + [("649", "금융지주", 0)]
    for ksic, label, margin in groups:
        for i in range(per):
            n += 1
            fin = label == "금융지주"
            rev, g = 10 ** rng.uniform(11.3, 13), rng.normal(.05, .05)
            m = margin * rng.uniform(.4, 1.7)
            lev, annual, eq = rng.uniform(.2, 1.6), {}, rev * rng.uniform(.5, 1.0)
            for y in range(last - 9, last + 1):
                rev *= 1 + g + rng.normal(0, .05)
                op = rev * (m + rng.normal(0, .015))
                debt = eq * lev * .5
                net = eq * rng.uniform(.06, .12) if fin else (op - debt * .045) * .76
                eq += net * .75
                annual[y] = dict(rev=rev, op=op, net=net, interest=debt * .045, ocf=net + rev * rng.normal(.03, .02),
                                 capex=rev * .03, equity=eq, equity_total=eq * 1.02, nci=eq * .02, paidin=eq * .1,
                                 liab=eq * (9 if fin else lev), debt=debt, cash=eq * rng.uniform(.05, .3), assoc=0)
            sh = 10 ** rng.uniform(7, 8.2)
            fair = max(net * 10.5, eq * .35) / sh * np.exp(rng.normal(-.15, .4))
            ret = mkt * rng.uniform(.6, 1.4) + rng.normal(0, rng.uniform(.009, .022), days)
            path = np.exp(np.cumsum(ret)); px = np.maximum(np.round(path / path[-1] * fair, -1), 10)
            code = f"D{n:05d}"
            tt = {k: annual[last][k] * (1 + rng.normal(.04, .15)) for k in ("rev", "op", "net")}
            cos.append(dict(code=code, name=f"가상{label}{i+1:02d}", market="KOSPI", ksic=ksic, industry=label, is_fin=fin,
                            holding=False, annual=annual, latest=annual[last], ttm=tt, ttm_prev=annual[last],
                            shares=sh, payout=float(rng.choice([.2, .3, .4, .7])), basis="가상 데이터"))
            prices[code] = pd.DataFrame({"Close": px, "Volume": rng.uniform(.5, 2) * 5e9 / px}, dates)
    return cos, prices, {"KOSPI": index}
