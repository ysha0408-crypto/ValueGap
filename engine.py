"""ValueGap V2.1 계산 코드. 네트워크를 쓰지 않습니다. 금액 단위는 원."""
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
    """(기업가치, 5년 이후 비중). 성장에 필요한 재투자를 빼고, 5년 이후 성장은 가치를 더하지 않는다고 본다."""
    pv, n = 0.0, nopat
    for t in range(1, 6):
        g = g0 + (C.G_LONG - g0) * (t - 1) / 4
        n *= 1 + g
        reinvest = clamp(g / max(roic, 0.01), 0, 0.9) if g > 0 else 0
        pv += n * (1 - reinvest) / (1 + wacc) ** t
    tv = n * (1 + C.G_LONG) / wacc / (1 + wacc) ** 5
    return pv + tv, tv / (pv + tv) if pv + tv > 0 else 0


def rim(bps, roe, r, payout):
    """잔여이익모형. 높은 ROE는 10년에 걸쳐 r로 수렴, r보다 낮은 ROE는 회복을 가정하지 않는다."""
    v, b = bps, bps
    for t in range(1, C.RIM_YEARS + 1):
        q = roe + (r - roe) * t / C.RIM_YEARS if roe > r else roe
        v += (q - r) * b / (1 + r) ** t
        b *= 1 + q * (1 - payout)
    if roe < r:
        v += (roe - r) * b / r / (1 + r) ** C.RIM_YEARS
    return v


def ddm(eps, payout, roe, r):
    g = clamp(roe * (1 - payout), 0, C.G_LONG)
    return eps * payout * (1 + g) / (r - g)


# ---------- 준비 ----------
def beta_of(px, index):
    if index is None or len(index) < 60:
        return 1.0
    df = pd.concat([px, index], axis=1, keys=["s", "m"]).dropna()
    w = df.resample("W-FRI").last().pct_change().dropna().tail(104)
    if len(w) < 40 or w["m"].var() == 0:
        return 1.0
    return float(0.67 * w["s"].cov(w["m"]) / w["m"].var() + 0.33)


def normalize(history, ttm, cyclical):
    """정상화 이익: 여러 해의 중앙값에 최근 1년을 반영. 경기민감 업종은 이익이 낮아졌을 때만 반영한다."""
    base = float(np.median(history))
    if not ok(ttm):
        return base
    if ttm > base and (cyclical or base <= 0):   # 막 흑자로 돌아선 기업의 이익도 아직 정상 이익으로 보지 않음
        return base
    if base > 0:
        ttm = min(ttm, base * C.TTM_CAP)
    return (1 - C.TTM_WEIGHT) * base + C.TTM_WEIGHT * ttm


def prepare(co, px, index, rf):
    years = sorted(co["annual"])
    if len(years) < 3:
        raise ValueError("연간 재무 3년치 부족")
    close = px["Close"].astype(float)
    if len(close) < C.MA_DAYS + C.MA_SLOPE_DAYS:
        raise ValueError("주가 이력 부족")
    cyc, fin = co["ksic"].startswith(C.CYCLICAL_KSIC), co["is_fin"]
    use = [co["annual"][y] for y in years[-(C.YEARS_CYCLICAL if cyc else C.YEARS_NORMAL):]]
    bs, sh, ttm = co["latest"], co["shares"], co.get("ttm") or {}
    series = lambda k: [a.get(k) for a in use]
    if not all(ok(x) for x in series("net")) or (not fin and not all(ok(x) for x in series("op"))):
        raise ValueError("이익 자료 부족")
    eq = bs.get("equity")
    if not (ok(eq) and ok(sh) and sh > 0):
        raise ValueError("자본 또는 주식 수 자료 부족")
    net = normalize(series("net"), ttm.get("net"), cyc)
    op = None if fin else normalize(series("op"), ttm.get("op"), cyc)
    price, beta = float(close.iloc[-1]), beta_of(close, index)
    r_raw = rf + beta * C.EQUITY_PREMIUM
    debt, cash, nci, assoc = (val(bs.get(k)) for k in ("debt", "cash", "nci", "assoc"))
    interest = val(use[-1].get("interest"))
    revs = [co["annual"][y].get("rev") for y in years[-4:]]
    growth = (revs[-1] / revs[0]) ** (1 / (len(revs) - 1)) - 1 if all(ok(x) and x > 0 for x in revs) else None
    invested = eq + max(nci, 0) + debt - cash - assoc
    nopat = None if fin else op * (1 - C.TAX)
    ret = close.pct_change().tail(250)
    pay = [x for x in co.get("payouts", [co.get("payout")] * 3) if ok(x)]
    need = ["net", "equity"] + ([] if fin else ["op", "rev", "interest", "ocf", "liab"])
    have = [ok(a.get(k)) for a in use[-3:] for k in need] + [ok(ttm.get("net")), len(pay) >= 3]
    return dict(co=co, price=price, close=close, fin=fin, cyc=cyc, n=len(use), net=net, op=op, eq=eq, sh=sh,
                eps=net / sh, bps=eq / sh, r=clamp(r_raw, C.R_MIN, C.R_MAX), r_raw=r_raw, beta=beta,
                kd=clamp(interest / debt if debt > 0 else 0, rf + C.DEBT_SPREAD, 0.12), mcap=price * sh, debt=debt,
                netdebt=debt - cash, assoc=assoc, ctrl=clamp(eq / (eq + max(nci, 0)), .2, 1) if eq > 0 else 1.0,
                roe=net / eq if eq > 0 else None, growth=growth,
                nopat=nopat, roic=nopat / invested if nopat is not None and invested > 0 else 0.5,
                payout=clamp(float(np.median(pay)) if pay else 0, 0, 1), steady_div=len(pay) >= 3 and min(pay) > 0,
                coverage=float(np.mean(have)), vol=float(ret.std() * math.sqrt(252)),
                traded=float((px["Close"] * px["Volume"]).tail(20).mean()),
                net3=[a.get("net") for a in [co["annual"][y] for y in years[-3:]]], years=years)


def multiples(p):
    per = p["mcap"] / p["net"] if p["net"] > 0 else None
    # 연결 영업이익에는 다른 주주 몫이 섞여 있으므로 시가총액도 지배 지분율로 환산해 맞춘다
    ev = p["mcap"] / p["ctrl"] + p["netdebt"] - p["assoc"]
    return per, (ev / p["op"] if not p["fin"] and p["op"] > 0 and ev > 0 else None)


def peer_stats(p, group, idx):
    k = p["co"]["ksic"]
    for digits in (3, 2):
        xs = [q["mult"][idx] for q in group if q is not p and q["fin"] == p["fin"]
              and q["co"]["ksic"][:digits] == k[:digits] and ok(q["mult"][idx])]
        if len(xs) >= C.MIN_PEERS:
            return float(np.median(xs)), len(xs)
    return None, 0


def values(p, peers, case=0):
    """방법별 주당 가치. case: -1 비관, 0 기본, 1 낙관"""
    r, k, m = p["r"] - case * C.SCENARIO["r"], 1 + case * C.SCENARIO["profit"], 1 + case * C.SCENARIO["multiple"]
    adj = lambda x: x * k if x >= 0 else x / k        # 적자는 비관에서 더 커지도록
    net, out, tv = adj(p["net"]), {}, None
    eps, roe = net / p["sh"], net / p["eq"] if p["eq"] > 0 else None
    if peers["per"][0] and eps > 0:
        out["PER"] = eps * peers["per"][0] * m
    if ok(roe) and p["bps"] > 0:
        out["RIM"] = rim(p["bps"], roe, r, p["payout"])
        if p["steady_div"] and p["payout"] >= C.DDM_MIN_PAYOUT and eps > 0:
            out["배당할인"] = ddm(eps, p["payout"], roe, r)
    if not p["fin"]:
        op, nopat = adj(p["op"]), adj(p["nopat"])
        per_share = lambda ev: (ev - p["netdebt"] + p["assoc"]) * p["ctrl"] / p["sh"]   # 다른 주주 몫을 지분율대로 제외
        we = p["mcap"] / (p["mcap"] + p["debt"])
        wacc = we * r + (1 - we) * p["kd"] * (1 - C.TAX)
        if op > 0:      # 정상화 이익이 적자면 이익 기반 방법은 적용하지 않음
            if peers["evop"][0]:
                out["EV/영업이익"] = per_share(op * peers["evop"][0] * m)
            out["EPV"] = per_share(nopat / wacc)
            if ok(p["growth"]):
                ev, tv = dcf(nopat, clamp(p["growth"], -.05, .10), wacc, p["roic"])
                out["DCF"] = per_share(ev)
    if p["co"].get("holding"):
        out = {a: b * (1 - C.HOLDING_DISCOUNT) if b > 0 else b for a, b in out.items()}
    return {a: float(b) for a, b in out.items() if ok(b)}, tv


def combine(v, conf):
    """묶음 안에서는 신뢰도 가중평균, 묶음끼리는 단순평균"""
    parts = {}
    for b in set(BUNDLE[k] for k in v):
        ks = [k for k in v if BUNDLE[k] == b]
        parts[b] = sum(v[k] * conf[k] for k in ks) / sum(conf[k] for k in ks)
    return float(np.mean(list(parts.values()))), parts


def limit(v):
    """0 이하는 0원으로, 큰 이상치는 중앙값의 0.5~2배로 제한"""
    pos = [x for x in v.values() if x > 0]
    m = float(np.median(pos)) if pos else 0
    return {k: 0.0 if x <= 0 else clamp(x, C.CLIP_LOW * m, C.CLIP_HIGH * m) for k, x in v.items()}


def fair_value(p, peers):
    raw, tv = values(p, peers)
    adj, conf, status = limit(raw), {}, {}
    for k in raw:
        few = {"PER": "per", "EV/영업이익": "evop"}.get(k)
        c = C.CONF_FEW_PEERS if few and peers[few][1] <= 5 else 1.0
        if k == "DCF" and tv and tv > C.TERMINAL_WARN:
            c *= C.CONF_TERMINAL
        if raw[k] <= 0:
            c, status[k] = c * C.CONF_OUTLIER, "0 이하"
        elif abs(adj[k] - raw[k]) > 1e-9 * raw[k]:
            c, status[k] = c * C.CONF_OUTLIER, "이상치 조정"
        else:
            status[k] = "정상"
        conf[k] = c
    res = dict(methods=raw, adjusted=adj, conf=conf, status=status, nonpos=sum(x <= 0 for x in raw.values()),
               fair=None, low=None, high=None, bundles={}, terminal=tv, groups=len({BUNDLE[k] for k in raw}))
    if len(raw) < (C.MIN_METHODS_FIN if p["fin"] else C.MIN_METHODS) or res["groups"] < 2:
        return res
    res["fair"], res["bundles"] = combine(adj, conf)
    for name, case in (("low", -1), ("high", 1)):
        s = {k: x for k, x in values(p, peers, case)[0].items() if k in conf}
        res[name] = combine(limit(s), conf)[0] if s else None
    if res["fair"] <= 0:
        res["fair"] = None
    return res


def uncertainty(p, fv):
    if not fv["fair"]:
        return 100.0, "매우 높음", {}
    x = np.array(list(fv["methods"].values()))
    score = lambda v: 100 * clamp(v, 0, 1)
    parts = {"방법 간 차이": score(float(x.std() / x.mean()) / .8) if x.mean() > 0 else 100,
             "시나리오 범위": score((val(fv["high"]) - val(fv["low"])) / fv["fair"]),
             "평가 방법 수": 100 * (.5 * (1 - len(x) / (3 if p["fin"] else 6)) + .5 * (1 - fv["groups"] / (2 if p["fin"] else 3))),
             "주가 변동성": score(p["vol"] / .8),
             "자료 충족": 100 * (1 - .6 * p["coverage"] - .4 * float(np.mean(list(fv["conf"].values()))))}
    u = sum(C.U_WEIGHTS[k] * v for k, v in parts.items())
    return u, "낮음" if u < 25 else "보통" if u < 50 else "높음" if u < 75 else "매우 높음", parts


# ---------- 건전성 ----------
# (비중, {지표: 내부 비중})
HEALTH = {"수익성": (.35, {"ROE": .5, "영업이익률": .5}), "안정성": (.30, {"부채비율": .3, "이자보상": .35, "순차입금": .35}),
          "현금": (.20, {"현금 전환": .5, "잉여현금흐름률": .5}), "성장": (.15, {"매출 성장": 1})}
HEALTH_FIN = {"수익성": (.70, {"ROE": 1}), "성장": (.30, {"순이익 성장": 1})}


def health_raw(p):
    a = [p["co"]["annual"][y] for y in p["years"][-3:]]
    last, bs, m = a[-1], p["co"]["latest"], {"ROE": p["roe"], "매출 성장": p["growth"]}
    if p["fin"]:
        n0, n1 = a[0]["net"], a[-1]["net"]
        m["순이익 성장"] = (n1 / n0) ** .5 - 1 if n0 > 0 and n1 > 0 else None
        return m
    d = lambda x, y: x / y if ok(x) and ok(y) and y > 0 else None
    tot = lambda k: sum(x[k] for x in a) if all(ok(x.get(k)) for x in a) else None
    op, it = last.get("op"), last.get("interest")
    m["영업이익률"] = d(op, last.get("rev"))
    m["부채비율"] = -bs["liab"] / bs["equity_total"] if ok(bs.get("liab")) and val(bs.get("equity_total")) > 0 else None
    if ok(op) and not (it is None and val(last.get("debt")) > 0):
        m["이자보상"] = clamp(op / it, -100, 100) if val(it) > 0 else (100 if op > 0 else -100)
    m["순차입금"] = -max(p["netdebt"], 0) / p["op"] if p["op"] > 0 else (0 if p["netdebt"] <= 0 else None)
    ocf, net, rev, capex = tot("ocf"), tot("net"), tot("rev"), tot("capex")
    m["현금 전환"] = clamp(ocf / net, -2, 2) if ok(ocf) and val(net) > 0 else None
    m["잉여현금흐름률"] = d(ocf - val(capex), rev) if ok(ocf) else None
    return m


def health(p, group):
    same = [q for q in group if q["fin"] == p["fin"]]
    k = p["co"]["ksic"]
    pools = [[q for q in same if q is not p and q["co"]["ksic"][:d] == k[:d]] for d in (3, 2)] + [[q for q in same if q is not p]]

    def pct(key):
        x = p["hraw"].get(key)
        if not ok(x):
            return None
        for pool in pools:
            ys = [q["hraw"][key] for q in pool if ok(q["hraw"].get(key))]
            if len(ys) >= C.MIN_PEERS:
                return 100 * (sum(y < x for y in ys) + .5 * sum(y == x for y in ys)) / len(ys)
        return None
    parts, tot, w = {}, 0, 0
    for name, (wt, keys) in (HEALTH_FIN if p["fin"] else HEALTH).items():
        s = {a: pct(a) for a in keys}
        s = {a: b for a, b in s.items() if b is not None}
        if s:
            parts[name] = sum(b * keys[a] for a, b in s.items()) / sum(keys[a] for a in s)
            tot += wt * parts[name]
            w += wt * sum(keys[a] for a in s)
    core = "수익성" in parts and (p["fin"] or "안정성" in parts)
    area = sum((HEALTH_FIN if p["fin"] else HEALTH)[n][0] for n in parts)
    return (tot / area if core and w >= .70 - 1e-9 else None), parts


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


# ---------- 선정 ----------
def reject_reasons(p, fv, unc, hs, et):
    co, bs, why = p["co"], p["co"]["latest"], []
    a = [co["annual"][y] for y in p["years"][-3:]]
    eqt = val(bs.get("equity_total"), p["eq"])
    if co.get("admin"): why.append("관리종목")
    if eqt <= 0 or (ok(bs.get("paidin")) and eqt < bs["paidin"]): why.append("자본잠식")
    if sum(p["net3"]) <= 0: why.append("3년 평균 순손실")
    if et in ("적자 전환", "적자 지속"): why.append("최근 1년 " + ("순손실" if p["fin"] else "영업적자"))
    if not p["fin"]:
        if p["op"] <= 0: why.append("평소 영업이익이 적자")
        ocf = [x.get("ocf") for x in a]
        if not all(ok(x) for x in ocf): why.append("영업현금흐름 자료 부족")
        elif sum(ocf) <= 0: why.append("3년 누적 영업현금흐름 0 이하")
        if all(ok(x.get("op")) and val(x.get("interest")) > 0 and x["op"] < x["interest"] for x in a[-2:]):
            why.append("2년 연속 영업이익이 이자비용보다 적음")
        if ok(bs.get("liab")) and eqt > 0 and bs["liab"] / eqt > C.MAX_DEBT_RATIO and p["netdebt"] > 0 \
                and (p["op"] <= 0 or p["netdebt"] / p["op"] > C.MAX_NETDEBT_OP):
            why.append("부채비율 300% 초과, 순차입금 과다")
    if fv["nonpos"] >= 2: why.append("적정가 0 이하인 방법 2개 이상")
    if not fv["fair"]: why.append("유효한 평가 방법 부족으로 적정가 산출불가")
    elif unc == "매우 높음": why.append("불확실성 매우 높음")
    if p["traded"] < C.MIN_TRADED_VALUE: why.append("거래대금 부족")
    if hs is None: why.append("건전성 자료 부족")
    elif hs < C.MIN_HEALTH: why.append(f"건전성 {hs:.0f}점 (기준 {C.MIN_HEALTH})")
    return why


def warnings_of(p, fv, up, et, ech):
    w, bs = [], p["co"]["latest"]
    if p["fin"]: w.append("자본적정성(CET1·K-ICS 등) 미확인: 직접 확인 필요")
    if et == "감소": w.append(f"최근 1년 이익 {ech:+.0%}")
    if fv["low"] and fv["low"] < p["price"]: w.append("비관 시나리오 적정가가 현재가보다 낮음")
    if p["co"].get("holding"): w.append(f"지주회사: 적정가를 {C.HOLDING_DISCOUNT:.0%} 할인해 계산")
    if p["cyc"]: w.append("경기민감 업종: 업황에 따라 이익이 크게 변함")
    if not C.R_MIN <= p["r_raw"] <= C.R_MAX: w.append(f"요구수익률 {p['r_raw']:.1%}를 {p['r']:.1%}로 조정")
    if fv["terminal"] and fv["terminal"] > C.TERMINAL_WARN: w.append("DCF가 5년 이후 가치에 크게 의존")
    if any(s == "이상치 조정" for s in fv["status"].values()): w.append("평가 방법 간 차이가 큼")
    if not p["fin"] and ok(bs.get("liab")) and val(bs.get("equity_total")) > 0 and bs["liab"] / bs["equity_total"] > C.MAX_DEBT_RATIO:
        w.append("부채비율 300% 초과")
    return w


def analyze(companies, prices, indexes, rf, targets=None):
    """targets: 평가 대상 종목코드. 나머지는 비교 기업으로만 쓴다."""
    group, results, errors = [], [], []
    for co in companies:
        try:
            p = prepare(co, prices[co["code"]], indexes.get(co["market"]), rf)
            p["mult"], p["hraw"] = multiples(p), health_raw(p)
            group.append(p)
        except (ValueError, KeyError) as e:
            if targets is None or co["code"] in targets:
                errors.append(dict(code=co["code"], name=co["name"], why=str(e) if isinstance(e, ValueError) else f"자료 없음: {e}"))
    for p in group:
        co = p["co"]
        if targets is not None and co["code"] not in targets:
            continue
        peers = {"per": peer_stats(p, group, 0), "evop": peer_stats(p, group, 1)}
        fv = fair_value(p, peers)
        hs, hp = health(p, group)
        u, unc, up_parts = uncertainty(p, fv)
        pt, (et, ech) = price_trend(p["close"]), earnings_trend(co)
        up = fv["fair"] / p["price"] - 1 if fv["fair"] else None
        why = reject_reasons(p, fv, unc, hs, et)
        req = C.REQUIRED_UPSIDE.get(unc, .40)
        if up is not None and up < req:
            why.append(f"상승 여력 {up:+.0%} (불확실성 {unc} 기준 {req:.0%})")
        status = "탈락" if why else "재확인" if up >= C.REVIEW_UPSIDE else "잠정 후보"
        if status == "재확인":
            why = [f"상승 여력 {up:+.0%}: 계산이나 재무 자료에 문제가 없는지 먼저 확인해야 함"]
        score = None
        if up is not None and hs is not None:
            v = clamp(50 + 50 * up, 0, 100)       # +100%에서 100점
            score = clamp(C.SCORE_VALUE * v + C.SCORE_HEALTH * hs - C.PENALTY * u, 0, 100)
        key = "net" if p["fin"] else "op"
        results.append(dict(
            code=co["code"], name=co["name"], market=co["market"], industry=co.get("industry") or "", fin=p["fin"],
            cyc=p["cyc"], price=p["price"], fair=fv["fair"], low=fv["low"], high=fv["high"], upside=up, required=req,
            grade=grade(up) if up is not None else "산출불가", unc=unc, u=u, u_parts=up_parts, health=hs, health_parts=hp,
            methods=fv["methods"], adjusted=fv["adjusted"], conf=fv["conf"], mstatus=fv["status"], bundles=fv["bundles"],
            peers=max(peers["per"][1], peers["evop"][1]), r=p["r"], beta=p["beta"], roe=p["roe"],
            per=p["mult"][0], pbr=p["price"] / p["bps"] if p["bps"] > 0 else None,
            base_profit=p[key], base_years=p["n"], ttm_profit=(co.get("ttm") or {}).get(key),
            price_trend=pt, earn_trend=et, earn_change=ech, tag=flow_tag(pt, et), score=score, status=status,
            picked=status == "잠정 후보", why=why, warn=warnings_of(p, fv, up, et, ech), basis=co.get("basis", ""),
            spark=[float(x) for x in p["close"].tail(250).iloc[::5]]))
    rank = {"잠정 후보": 0, "재확인": 1, "탈락": 2}
    # 동점이면 불확실성이 낮고, 비관 시나리오 여력이 큰 기업 먼저
    results.sort(key=lambda x: (rank[x["status"]], -(x["score"] or 0), x["u"], -(val(x["low"]) / x["price"])))
    return results, errors
