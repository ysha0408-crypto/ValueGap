"""적정가 계산과 후보 선정. 네트워크를 쓰지 않는 순수 계산 코드입니다. 금액 단위는 원."""
import math
import numpy as np
import pandas as pd
import config as C

BUNDLE = {"PER": "상대가치", "EV/영업이익": "상대가치", "DCF": "현금흐름", "EPV": "현금흐름",
          "RIM": "자본·배당", "배당할인": "자본·배당"}


def ok(x):
    return x is not None and not isinstance(x, str) and math.isfinite(x)


def val(x, default=0.0):
    return x if ok(x) else default


def clamp(x, lo, hi):
    return max(lo, min(hi, x))


# ---------- 가치평가 방법 ----------
def dcf(nopat, g0, wacc, roic):
    """성장에 필요한 재투자를 뺀 현금흐름. 5년 이후의 성장은 가치를 더하지 않는다고 보수적으로 가정."""
    pv, n = 0.0, nopat
    for t in range(1, 6):
        g = g0 + (C.G_LONG - g0) * (t - 1) / 4
        n *= 1 + g
        reinvest = clamp(g / max(roic, 0.01), 0, 0.9) if g > 0 else 0
        pv += n * (1 - reinvest) / (1 + wacc) ** t
    return pv + n * (1 + C.G_LONG) / wacc / (1 + wacc) ** 5


def rim(bps, roe, r, payout):
    """잔여이익모형. ROE가 r보다 높으면 10년에 걸쳐 r로 수렴, 낮으면 회복을 가정하지 않고 유지."""
    v, b = bps, bps
    for t in range(1, C.RIM_YEARS + 1):
        q = roe + (r - roe) * t / C.RIM_YEARS if roe > r else roe
        v += (q - r) * b / (1 + r) ** t
        b *= 1 + q * (1 - payout)
    if roe < r:
        v += (roe - r) * b / r / (1 + r) ** C.RIM_YEARS
    return v


def ddm(eps, payout, roe, r):
    g = clamp(roe * (1 - payout), 0, C.G_LONG)   # 재투자로 설명되는 만큼만 성장
    return eps * payout * (1 + g) / (r - g)


# ---------- 준비 ----------
def beta_of(px, index):
    if index is None or len(index) < 60:
        return 1.0
    df = pd.concat([px, index], axis=1, keys=["s", "m"]).dropna()
    w = df.resample("W-FRI").last().pct_change().dropna().tail(104)
    if len(w) < 40 or w["m"].var() == 0:
        return 1.0
    return float(0.67 * w["s"].cov(w["m"]) / w["m"].var() + 0.33)  # 1 쪽으로 보정


def prepare(co, px, index, rf):
    """회사별 기초 숫자. px: DataFrame(Close, Volume)"""
    years = sorted(co["annual"])
    if len(years) < 3:
        raise ValueError("연간 재무 3년치 부족")
    close = px["Close"].astype(float)
    if len(close) < C.MA_DAYS + C.MA_SLOPE_DAYS:
        raise ValueError("주가 이력 부족")
    cyc = co["ksic"].startswith(C.CYCLICAL_KSIC)
    n = C.YEARS_CYCLICAL if cyc else C.YEARS_NORMAL
    use = [co["annual"][y] for y in years[-n:]]
    fin, bs, sh = co["is_fin"], co["latest"], co["shares"]
    mean = lambda k: float(np.mean([a[k] for a in use])) if all(ok(a.get(k)) for a in use) else None
    net, op, eq = mean("net"), mean("op"), bs.get("equity")
    if not (ok(net) and ok(eq) and ok(sh) and sh > 0) or (not fin and not ok(op)):
        raise ValueError("필수 재무 자료 부족")
    price = float(close.iloc[-1])
    beta = beta_of(close, index)
    r = clamp(rf + beta * C.EQUITY_PREMIUM, C.R_MIN, C.R_MAX)
    debt, cash = val(bs.get("debt")), val(bs.get("cash"))
    nci, assoc = val(bs.get("nci")), val(bs.get("assoc"))
    interest = val(use[-1].get("interest"))
    kd = clamp(interest / debt if debt > 0 else 0, rf + C.DEBT_SPREAD, 0.12)
    mcap = price * sh
    roes = [a["net"] / a["equity"] for a in use if ok(a.get("equity")) and a["equity"] > 0 and ok(a["net"])]
    revs = [co["annual"][y].get("rev") for y in years[-4:]]
    growth = None
    if len(revs) >= 2 and all(ok(x) and x > 0 for x in revs):
        growth = (revs[-1] / revs[0]) ** (1 / (len(revs) - 1)) - 1
    invested = eq + nci + debt - cash - assoc
    nopat = op * (1 - C.TAX) if ok(op) else None
    ret = close.pct_change().tail(250)
    return dict(co=co, price=price, close=close, fin=fin, cyc=cyc, n=len(use), net=net, op=op, eq=eq, sh=sh,
                eps=net / sh, bps=eq / sh, r=r, kd=kd, mcap=mcap, debt=debt, beta=beta,
                bridge=debt - cash + nci - assoc, roe=float(np.mean(roes)) if roes else None, growth=growth,
                nopat=nopat, roic=nopat / invested if nopat is not None and invested > 0 else 0.5,
                payout=clamp(val(co.get("payout"), 0.0), 0, 1),
                vol=float(ret.std() * math.sqrt(250)),
                traded=float((px["Close"] * px["Volume"]).tail(20).mean()))


def multiples(p):
    per = p["mcap"] / p["net"] if p["net"] > 0 else None
    ev = p["mcap"] + p["bridge"]
    evop = ev / p["op"] if not p["fin"] and p["op"] > 0 and ev > 0 else None
    return per, evop


def peer_stats(p, group, idx):
    """세부 업종 3자리 -> 2자리 순으로 넓힌다. 그래도 부족하면 None (전체 시장과 비교하지 않음)."""
    k = p["co"]["ksic"]
    for digits in (3, 2):
        xs = [q["mult"][idx] for q in group
              if q is not p and q["fin"] == p["fin"] and q["co"]["ksic"][:digits] == k[:digits] and ok(q["mult"][idx])]
        if len(xs) >= C.MIN_PEERS:
            return np.percentile(xs, [25, 50, 75]), len(xs), digits
    return None, 0, None


def values(p, peers, dr=0.0, q=1):
    """방법별 주당 가치. dr: 요구수익률 변화, q: 동종 배수 분위(0=25%, 1=중앙값, 2=75%)"""
    r = p["r"] + dr
    out = {}
    if peers["per"][0] is not None:
        out["PER"] = p["eps"] * peers["per"][0][q]
    if ok(p["roe"]):
        out["RIM"] = rim(p["bps"], p["roe"], r, p["payout"])
        if p["payout"] >= C.DDM_MIN_PAYOUT and p["eps"] > 0:
            out["배당할인"] = ddm(p["eps"], p["payout"], p["roe"], r)
    if not p["fin"]:
        if peers["evop"][0] is not None:
            out["EV/영업이익"] = (p["op"] * peers["evop"][0][q] - p["bridge"]) / p["sh"]
        we = p["mcap"] / (p["mcap"] + p["debt"])
        wacc = we * r + (1 - we) * p["kd"] * (1 - C.TAX)
        out["EPV"] = (p["nopat"] / wacc - p["bridge"]) / p["sh"]
        if ok(p["growth"]):
            out["DCF"] = (dcf(p["nopat"], clamp(p["growth"], -.05, .10), wacc, p["roic"]) - p["bridge"]) / p["sh"]
    return {k: float(v) for k, v in out.items() if ok(v)}


def combine(v, names):
    groups = {}
    for k in names:
        groups.setdefault(BUNDLE[k], []).append(v[k])
    parts = {b: float(np.mean(x)) for b, x in groups.items()}
    return float(np.mean(list(parts.values()))), parts


def fair_value(p, peers):
    base = values(p, peers)
    pos = {k: v for k, v in base.items() if v > 0}
    res = dict(methods=base, nonpos=len(base) - len(pos), used=[], fair=None, low=None, high=None, bundles={},
               spread=None, why=None)
    if len(pos) >= 2:
        res["spread"] = float(np.std(np.log(list(pos.values()))))   # 제외하기 '전'의 의견 차이
    if pos:
        m = float(np.median(list(pos.values())))
        res["used"] = [k for k, v in pos.items() if C.OUTLIER_LOW * m <= v <= C.OUTLIER_HIGH * m]
    need = C.MIN_METHODS_FIN if p["fin"] else C.MIN_METHODS
    if len(res["used"]) < need or len({BUNDLE[k] for k in res["used"]}) < C.MIN_BUNDLES:
        res["why"] = "서로 다른 방법의 결과가 부족해 적정가 산출불가"
        return res
    res["fair"], res["bundles"] = combine(base, res["used"])
    lo, hi = values(p, peers, .01, 0), values(p, peers, -.01, 2)
    res["low"], res["high"] = combine(lo, res["used"])[0], combine(hi, res["used"])[0]
    return res


def uncertainty(p, fv):
    s, v, n, pts = fv["spread"] or 0, p["vol"], len(fv["used"]), 0
    pts += 0 if s < .20 else 1 if s < .35 else 2 if s < .50 else 3
    pts += 0 if v < .30 else 1 if v < .45 else 2 if v < .60 else 3
    pts += (0 if n >= 3 else 1) if p["fin"] else (0 if n >= 5 else 1 if n == 4 else 2)
    pts += p["cyc"] + bool(p["co"].get("holding"))
    return "낮음" if pts <= 1 else "보통" if pts <= 3 else "높음" if pts <= 5 else "매우 높음"


# ---------- 건전성 ----------
def health_raw(p):
    a = p["co"]["annual"]; last = a[max(a)]; bs = p["co"]["latest"]
    m = {"ROE": p["roe"], "성장": p["growth"]}
    if not p["fin"]:
        d = lambda x, y: x / y if ok(x) and ok(y) and y > 0 else None
        it = val(last.get("interest"))
        op = last.get("op")
        m.update({"영업이익률": d(op, last.get("rev")),
                  "부채비율": -bs["liab"] / bs["equity_total"] if ok(bs.get("liab")) and val(bs.get("equity_total")) > 0 else None,
                  "이자보상": None if not ok(op) or (last.get("interest") is None and val(last.get("debt")) > 0) else (min(op / it, 100) if it > 0 else (100 if op > 0 else -100)),
                  "이익의 현금화": clamp(last["ocf"] / last["net"], -2, 2) if ok(last.get("ocf")) and val(last["net"]) > 0 else None,
                  "잉여현금흐름률": d(last["ocf"] - val(last.get("capex")), last.get("rev")) if ok(last.get("ocf")) else None})
    return m


HEALTH = {"수익성": (.35, ["ROE", "영업이익률"]), "안정성": (.30, ["부채비율", "이자보상"]),
          "현금": (.20, ["이익의 현금화", "잉여현금흐름률"]), "성장": (.15, ["성장"])}


def health(p, group):
    same = [q for q in group if q["fin"] == p["fin"]]
    peers = same
    for d in (3, 2):
        g = [q for q in same if q["co"]["ksic"][:d] == p["co"]["ksic"][:d]]
        if len(g) > C.MIN_PEERS:
            peers = g
            break
    def pct(k):
        x = p["hraw"].get(k)
        if not ok(x):
            return None
        ys = [q["hraw"].get(k) for q in peers if q is not p and ok(q["hraw"].get(k))]
        return 100 * (sum(y < x for y in ys) + .5 * sum(y == x for y in ys)) / len(ys) if ys else None
    parts, tot, w = {}, 0, 0
    for name, (wt, keys) in HEALTH.items():
        s = [z for z in map(pct, keys) if z is not None]
        if s:
            parts[name] = float(np.mean(s)); tot += wt * parts[name]; w += wt
    # 자료가 절반도 없으면 점수를 만들지 않는다 (금융주는 ROE·성장만 사용)
    return (tot / w if w >= (.35 if p["fin"] else .6) else None), parts


# ---------- 흐름 ----------
def price_trend(close):
    ma = close.rolling(C.MA_DAYS).mean()
    above, rising = close.iloc[-1] > ma.iloc[-1], ma.iloc[-1] > ma.iloc[-1 - C.MA_SLOPE_DAYS]
    return "상승" if above and rising else "하락" if not above and not rising else "중립"


def earnings_trend(co):
    k = "net" if co["is_fin"] else "op"
    cur, prev = (co.get("ttm") or {}).get(k), (co.get("ttm_prev") or {}).get(k)
    if not ok(cur) or not ok(prev):
        return "자료 없음", None
    if prev <= 0:
        return ("흑자 전환" if cur > 0 else "적자 지속"), None
    if cur <= 0:
        return "적자 전환", None
    ch = cur / prev - 1
    return ("증가" if ch > C.EARNINGS_BAND else "감소" if ch < -C.EARNINGS_BAND else "유지"), ch


def flow_tag(pt, et):
    up, down = et in ("증가", "흑자 전환"), et in ("감소", "적자 전환", "적자 지속")
    if up:
        return {"상승": "재평가 진행", "하락": "시장이 놓쳤을 가능성", "중립": "이익 개선"}[pt]
    if down:
        return {"상승": "기대 과열 주의", "하락": "가치 함정 의심", "중립": "이익 둔화"}[pt]
    return "뚜렷한 신호 없음"


def grade(u):
    return "크게 저평가" if u >= .4 else "저평가" if u >= .15 else "적정" if u > -.15 else "고평가" if u > -.3 else "크게 고평가"


# ---------- 전체 실행 ----------
def analyze(companies, prices, indexes, rf):
    group, results, errors = [], [], []
    for co in companies:
        try:
            p = prepare(co, prices[co["code"]], indexes.get(co["market"]), rf)
            p["mult"], p["hraw"] = multiples(p), health_raw(p)
            group.append(p)
        except (ValueError, KeyError) as e:
            errors.append(dict(code=co["code"], name=co["name"], why=str(e) if isinstance(e, ValueError) else f"자료 없음: {e}"))
    for p in group:
        co, a = p["co"], p["co"]["annual"]
        peers = {"per": peer_stats(p, group, 0), "evop": peer_stats(p, group, 1)}
        fv = fair_value(p, peers)
        hs, hp = health(p, group)
        unc = uncertainty(p, fv)
        pt = price_trend(p["close"]); et, ech = earnings_trend(co)
        up = fv["fair"] / p["price"] - 1 if fv["fair"] else None
        last, bs, why = a[max(a)], co["latest"], []
        if co.get("admin"): why.append("관리종목")
        eqt = val(bs.get("equity_total"), p["eq"])
        if eqt <= 0 or (ok(bs.get("paidin")) and eqt < bs["paidin"]): why.append("자본잠식")
        if p["net"] <= 0: why.append(f"{p['n']}년 평균 순손실")
        if et in ("적자 전환", "적자 지속"): why.append("최근 1년 " + ("순손실" if p["fin"] else "영업적자"))
        if not p["fin"]:
            if not ok(last.get("ocf")): why.append("영업현금흐름 자료 없음")
            elif last["ocf"] <= 0: why.append("영업현금흐름 0 이하")
            if ok(bs.get("liab")) and eqt > 0 and bs["liab"] / eqt > C.MAX_DEBT_RATIO: why.append("부채비율 300% 초과")
        if fv["nonpos"] >= 2: why.append("적정가 0 이하인 방법 2개 이상")
        if fv["why"]: why.append(fv["why"])
        if unc == "매우 높음": why.append("불확실성 매우 높음")
        if p["traded"] < C.MIN_TRADED_VALUE: why.append("거래대금 부족")
        if hs is None: why.append("건전성 자료 부족")
        elif hs < C.MIN_HEALTH: why.append(f"건전성 {hs:.0f}점 (기준 {C.MIN_HEALTH})")
        req = C.REQUIRED_UPSIDE.get(unc, .40)
        if up is not None and up < req: why.append(f"상승 여력 {up:+.0%} (불확실성 {unc} 기준 {req:.0%})")
        score = None
        if up is not None and hs is not None:
            w = C.WEIGHTS
            es = {"증가": 100, "흑자 전환": 80, "유지": 50, "자료 없음": 40}.get(et, 0)
            score = (w["가치"] * 100 * clamp(up / req / 2, 0, 1) + w["건전성"] * hs + w["이익"] * es
                     + w["주가"] * {"상승": 100, "중립": 50, "하락": 25}[pt])
        results.append(dict(
            code=co["code"], name=co["name"], market=co["market"], industry=co.get("industry") or "", fin=p["fin"],
            holding=bool(co.get("holding")), cyc=p["cyc"], price=p["price"], fair=fv["fair"], low=fv["low"], high=fv["high"],
            upside=up, required=req, grade=grade(up) if up is not None else "산출불가", unc=unc, health=hs, health_parts=hp,
            methods=fv["methods"], used=fv["used"], bundles=fv["bundles"], peers=peers["per"][1], peer_digits=peers["per"][2],
            r=p["r"], beta=p["beta"], roe=p["roe"], price_trend=pt, earn_trend=et, earn_change=ech, tag=flow_tag(pt, et),
            vol=p["vol"], score=score, picked=not why, why=why, basis=co.get("basis", ""),
            spark=[float(x) for x in p["close"].tail(250).iloc[::5]]))
    results.sort(key=lambda x: (not x["picked"], -(x["score"] or 0)))
    return results, errors
