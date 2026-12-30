"""ValueGap 계산 코드. 네트워크를 쓰지 않습니다. 금액 단위는 원."""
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
    """(기업가치, 5년 이후 비중). FCFF = NOPAT x (1 - 성장률/ROIC). ROIC가 장기 성장률 이하면 None."""
    end_roic = min(roic, wacc) if C.TERMINAL_ROIC == "min" else roic
    if roic <= C.G_LONG or wacc <= C.G_LONG:
        return None, None
    pv, n = 0.0, nopat
    for t in range(1, 6):
        g = g0 + (C.G_LONG - g0) * (t - 1) / 4
        n *= 1 + g
        pv += n * (1 - max(g, 0) / roic) / (1 + wacc) ** t      # 역성장 때 자본이 회수된다고 보지 않음
    tv = n * (1 + C.G_LONG) * (1 - C.G_LONG / end_roic) / (wacc - C.G_LONG) / (1 + wacc) ** 5
    ev = pv + tv
    return ev, tv / ev if ev > 0 else 0


def rim(bps, roe, r, payout):
    """잔여이익모형. ROE > r이면 r로 수렴(이후 초과이익 0), ROE <= r이면 유지하고 음수 초과이익을 영구히 반영."""
    v, b = bps, bps
    fade = roe > r or C.LOW_ROE_RECOVERS
    for t in range(1, C.RIM_YEARS + 1):
        q = r + (roe - r) * (C.RIM_YEARS - t) / C.RIM_YEARS if fade else roe
        v += (q - r) * b / (1 + r) ** t
        b *= 1 + q * (1 - (payout if q > 0 else 0))     # 적자면 배당 없음
    if not fade:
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
    """정상화 이익 = 여러 해의 중앙값과 최근 1년 이익의 가중평균. 기준이 적자면 최근 흑자로 올리지 않는다(관찰 목록에서 다룸)."""
    base = float(np.median(history) if C.NORMAL_METHOD == "median" else np.mean(history))
    if not ok(ttm):
        return base
    if base <= 0:
        return min(base, ttm)
    w = C.TTM_WEIGHT_CYCLICAL if cyclical else C.TTM_WEIGHT
    return (1 - w) * base + w * min(ttm, base * C.TTM_CAP)


def prepare(co, px, index, rf, cache):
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
    # 신종자본증권은 보통주 주주 몫이 아니므로 뺀다
    common = lambda b: b["equity"] - val(b.get("hybrid")) if ok(b.get("equity")) else None
    eq = common(bs)
    if not (ok(eq) and ok(sh) and sh > 0):
        raise ValueError("자본 또는 주식 수 자료 부족")
    net = normalize(series("net"), ttm.get("net"), cyc)
    op = None if fin else normalize(series("op"), ttm.get("op"), cyc)
    price, beta = float(close.iloc[-1]), cache.setdefault(co["code"], None) or beta_of(close, index)
    cache[co["code"]] = beta
    r_raw = rf + beta * C.EQUITY_PREMIUM
    debt, cash, nci, assoc = (val(bs.get(k)) for k in ("debt", "cash", "nci", "assoc"))
    interest = val(use[-1].get("interest"))
    revs = [co["annual"][y].get("rev") for y in years[-4:]]
    growth = (revs[-1] / revs[0]) ** (1 / (len(revs) - 1)) - 1 if all(ok(x) and x > 0 for x in revs) else None
    # 비지배지분 추정가치: 장부가와 (비지배 순이익 / 요구수익률) 중 큰 값
    r = max(r_raw, C.R_MIN)
    nci_net = [a["net_all"] - a["net"] for a in use if ok(a.get("net_all"))]
    nci_value = max(nci, float(np.median(nci_net)) / r if nci > 0 and nci_net else 0, 0)
    ic = [b["equity"] + val(b.get("nci")) + val(b.get("debt")) - val(b.get("cash")) - val(b.get("assoc")) for b in use[-2:] if ok(b.get("equity"))]
    invested = float(np.mean(ic)) if ic else None
    nopat = None if fin else op * (1 - C.TAX)
    ret = close.pct_change().tail(250)
    # 이자는 내는데 차입금이 너무 작으면 재무제표를 잘못 읽은 것 (금융비용 전체를 이자로 대신 쓴 회사는 판단하지 않음)
    d1, i1 = val(use[-1].get("debt")), val(use[-1].get("interest"))
    suspect = not fin and use[-1].get("interest_from") != "fincost" and d1 * C.MAX_IMPLIED_RATE < i1 \
        and i1 / .05 - d1 > C.HIDDEN_DEBT * price * sh
    arm = not fin and (co["code"] in C.FINANCE_ARM_CODES or val(bs.get("finance_arm")) > C.FINANCE_ARM * val(bs.get("liab"), math.inf))
    pay = [x for x in co.get("payouts", [co.get("payout")] * 3) if ok(x)]
    need = ["net", "equity"] + ([] if fin else ["op", "rev", "interest", "ocf", "liab"])
    have = [ok(a.get(k)) for a in use[-3:] for k in need] + [ok(ttm.get("net")), len(pay) >= 3]
    return dict(co=co, suspect=suspect, arm=arm, simple=fin or arm, price=price, close=close, fin=fin, cyc=cyc, n=len(use), net=net, op=op, eq=eq, sh=sh,
                eps=net / sh, bps=eq / sh, r=r, r_raw=r_raw, beta=beta,
                kd=clamp(interest / debt if debt > 0 else 0, rf + C.DEBT_SPREAD, 0.12), mcap=price * sh, debt=debt,
                netdebt=debt - cash, assoc=assoc, claims=debt - cash + nci_value + val(bs.get("hybrid")) - assoc,
                nci_value=nci_value, nci_large=nci > C.NCI_LARGE * (eq + max(nci, 0)), hybrid=val(bs.get("hybrid")),
                losses=sum((a["net"] if fin else a["op"]) <= 0 for a in [co["annual"][y] for y in years[-3:]] if ok(a["net"] if fin else a.get("op"))),
                roe=net / eq if eq > 0 else None, growth=growth,
                nopat=nopat, roic=None if fin else (nopat / invested if invested > 0 and nopat / invested < C.ROIC_CAP else C.ROIC_CAP if nopat > 0 else -0.01),
                payout=clamp(float(np.median(pay)) if pay else 0, 0, 1), steady_div=len(pay) >= 3 and min(pay) > 0,
                coverage=float(np.mean(have)), vol=float(ret.std() * math.sqrt(252)),
                traded=float((px["Close"] * px["Volume"]).tail(20).mean()),
                net3=[a.get("net") for a in [co["annual"][y] for y in years[-3:]]], years=years)


def multiples(p):
    per = p["mcap"] / p["net"] if p["net"] > 0 else None
    ev = p["mcap"] + p["claims"]
    return per, (ev / p["op"] if not p["simple"] and not p["suspect"] and p["op"] > 0 and ev > 0 else None)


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
    if not p["simple"]:      # 금융 자회사의 빚은 영업용 차입금이 아니므로 기업가치 방식을 쓰지 않음
        op, nopat = adj(p["op"]), adj(p["nopat"])
        # 주주가치 = 기업가치 - 순차입금 - 비지배지분 추정가치 - 신종자본증권 + 관계기업 투자
        per_share = lambda ev: (ev - p["claims"]) / p["sh"]
        we = p["mcap"] / (p["mcap"] + p["debt"])
        wacc = we * r + (1 - we) * p["kd"] * (1 - C.TAX)
        if op > 0:      # 정상화 이익이 적자면 이익 기반 방법은 적용하지 않음
            if peers["evop"][0]:
                out["EV/영업이익"] = per_share(op * peers["evop"][0] * m)
            out["EPV"] = per_share(nopat / wacc)
            if ok(p["growth"]):
                ev, tv = dcf(nopat, clamp(p["growth"], -.05, .10), wacc, p["roic"] * (nopat / p["nopat"] if p["roic"] < C.ROIC_CAP else 1))
                if ev is not None:
                    out["DCF"] = per_share(ev)
    return {a: float(b) for a, b in out.items() if ok(b)}, tv


def combine(v, conf):
    """묶음 안에서는 신뢰도 가중평균, 묶음끼리는 단순평균"""
    parts = {}
    for b in set(BUNDLE[k] for k in v):
        ks = [k for k in v if BUNDLE[k] == b]
        parts[b] = sum(v[k] * conf[k] for k in ks) / sum(conf[k] for k in ks)
    return float(np.mean(list(parts.values()))), parts


def center(v):
    pos = [x for x in v.values() if x > 0]
    return float(np.median(pos)) if pos else 0


def limit(v):
    """0 이하는 0원, 중앙값 2배 초과는 2배로 제한. 낮은 값은 억지로 올리지 않는다."""
    m = center(v)
    return {k: max(x, 0.0) if not C.OUTLIER_ADJUST else 0.0 if x <= 0 else min(x, C.OUTLIER_HIGH * m) for k, x in v.items()}


def fair_value(p, peers):
    raw, tv = values(p, peers)
    adj, m, conf0, conf, status = limit(raw), center(raw), {}, {}, {}
    for k, x in raw.items():
        few = {"PER": "per", "EV/영업이익": "evop"}.get(k)
        c = C.CONF_FEW_PEERS if few and peers[few][1] <= 5 else 1.0
        if k in ("EV/영업이익", "EPV", "DCF") and p["nci_large"]:
            c *= C.CONF_NCI
        if k == "DCF" and tv and tv > C.TERMINAL_WARN:
            c *= C.CONF_TERMINAL
        status[k] = "0 이하" if x <= 0 else "높은 이상치" if x > C.OUTLIER_HIGH * m else "낮은 이상치" if x < C.OUTLIER_LOW * m else "정상"
        conf0[k] = c
        conf[k] = c * (C.CONF_OUTLIER if status[k] != "정상" and C.OUTLIER_ADJUST else 1)
    res = dict(methods=raw, adjusted=adj, conf=conf, status=status, nonpos=sum(x <= 0 for x in raw.values()),
               fair=None, raw_fair=None, low=None, high=None, bundles={}, terminal=tv, groups=len({BUNDLE[k] for k in raw}))
    if len(raw) < (C.MIN_METHODS_FIN if p["simple"] else C.MIN_METHODS) or res["groups"] < 2:
        return res
    res["fair"], res["bundles"] = combine(adj, conf)
    res["raw_fair"] = combine({k: max(x, 0.0) for k, x in raw.items()}, conf0)[0]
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
             "평가 방법 수": 100 * (.5 * (1 - len(x) / (3 if p["simple"] else 6)) + .5 * (1 - fv["groups"] / (2 if p["simple"] else 3))),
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
    if p["arm"]:      # 연결 부채와 현금흐름에 금융업이 섞여 비교할 수 없음
        return m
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
    core = "수익성" in parts and (p["simple"] or "안정성" in parts)
    area = sum((HEALTH_FIN if p["fin"] else HEALTH)[n][0] for n in parts)
    return (tot / area if core and w >= (.50 if p["arm"] else .70) - 1e-9 else None), parts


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
    return "크게 저평가" if u >= .4 else "저평가" if u >= .15 else "적정" if u > -.15 else "현재 이익으로 설명 안 됨"


# ---------- 선정 ----------
RULE_NAMES = {"admin": "관리종목", "impaired": "자본잠식", "loss3": "3년 평균 순손실", "recent": "최근 1년 적자", "ocf": "3년 누적 영업현금흐름",
              "icr": "2년 연속 이자도 못 냄", "leverage": "과다 부채", "roic": "ROIC가 장기 성장률 이하", "nonpos": "적정가 0 이하 방법 2개 이상",
              "nofair": "적정가 산출불가", "liquid": "거래대금 부족", "health": "건전성 60점 미만", "nohealth": "건전성 자료 부족",
              "unc": "불확실성 매우 높음", "margin": "안전마진 미충족"}
RISK_RULES = ("admin", "impaired", "loss3", "recent", "ocf", "icr", "leverage", "roic", "nonpos", "liquid")
PICKED = ("잠정 후보", "금융주 후보")


def failed_rules(p, fv, unc, hs, et, up, req):
    """걸린 규칙 전부 {규칙: 설명}"""
    co, bs, f = p["co"], p["co"]["latest"], {}
    a = [co["annual"][y] for y in p["years"][-3:]]
    eqt = val(bs.get("equity_total"), p["eq"])
    if co.get("admin"): f["admin"] = "관리종목"
    if eqt <= 0 or (ok(bs.get("paidin")) and eqt < bs["paidin"]): f["impaired"] = "자본잠식"
    if sum(p["net3"]) <= 0: f["loss3"] = "3년 평균 순손실"
    if et in ("적자 전환", "적자 지속"): f["recent"] = "최근 1년 " + ("순손실" if p["fin"] else "영업적자")
    if not p["fin"]:
        if p["roic"] <= 0: f["roic"] = "정상화 영업이익 적자 (ROIC 0 이하)"
        elif not p["arm"] and p["roic"] <= C.G_LONG: f["roic"] = f"ROIC {p['roic']:.1%}가 장기 성장률 {C.G_LONG:.0%} 이하"
    if not p["simple"]:
        ocf = [x.get("ocf") for x in a]
        if not all(ok(x) for x in ocf): f["ocf"] = "영업현금흐름 자료 부족"
        elif sum(ocf) <= 0: f["ocf"] = "3년 누적 영업현금흐름 0 이하"
        if all(ok(x.get("op")) and val(x.get("interest")) > 0 and x["op"] < x["interest"] for x in a[-2:]):
            f["icr"] = "2년 연속 영업이익이 이자비용보다 적음"
        if ok(bs.get("liab")) and eqt > 0 and bs["liab"] / eqt > C.MAX_DEBT_RATIO and p["netdebt"] > 0 \
                and (p["op"] <= 0 or p["netdebt"] / p["op"] > C.MAX_NETDEBT_OP):
            f["leverage"] = "부채비율 300% 초과, 순차입금 과다"
    if fv["nonpos"] >= 2: f["nonpos"] = "적정가 0 이하인 방법 2개 이상"
    if p["traded"] < C.MIN_TRADED_VALUE: f["liquid"] = "최근 20일 평균 거래대금 부족"
    if not fv["fair"]: f["nofair"] = "유효한 평가 방법 부족으로 적정가 산출불가"
    elif unc == "매우 높음": f["unc"] = "불확실성 매우 높음"
    name = "수익성·성장" if p["fin"] else "건전성"
    if hs is None: f["nohealth"] = f"{name} 자료 부족"
    elif hs < C.MIN_HEALTH: f["health"] = f"{name} {hs:.0f}점 (기준 {C.MIN_HEALTH})"
    if up is not None and up < req: f["margin"] = f"상승 여력 {up:+.0%} (불확실성 {unc} 기준 {req:.0%})"
    return f


def classify(p, fails, up, ignore=None):
    """분류. ignore: 규칙 영향 분석에서 빼고 볼 규칙"""
    f = set(fails) - {ignore}
    if p.get("suspect"): return "자료 확인 필요"
    if p["co"].get("holding"): return "지주회사"
    ttm = (p["co"].get("ttm") or {}).get("net" if p["fin"] else "op")
    if p["losses"] >= C.TURNAROUND_LOSS_YEARS and val(ttm) > 0 and not f & {"admin", "impaired"}: return "흑자전환 관찰"
    if f or up is None: return "탈락"
    if up >= C.REVIEW_UPSIDE: return "재확인"
    return "금융주 후보" if p["fin"] else "잠정 후보"


def warnings_of(p, fv, up, req, et, ech):
    w, bs = [], p["co"]["latest"]
    if p["fin"]: w.append("자본적정성(CET1·K-ICS 등) 미확인: 직접 확인 필요")
    if p["suspect"]: w.append("이자비용에 비해 차입금이 너무 작게 읽힘: 적정가를 믿을 수 없음")
    if p["arm"]: w.append("금융 자회사 보유: PER·RIM 위주로 평가, 안정성·현금흐름 미확인")
    if p["co"].get("holding"): w.append("지주회사: 자회사별 가치를 따로 계산하지 않은 참고값")
    elif p["eq"] > 0 and p["assoc"] >= C.ASSOC_WARN * p["eq"]: w.append(f"관계기업 투자가 자기자본의 {p['assoc'] / p['eq']:.0%}: 장부가로만 반영")
    if p["losses"] == 1: w.append("최근 3년 중 1년 적자")
    if et == "감소": w.append(f"최근 1년 이익 {ech:+.0%}")
    if not p["simple"] and C.G_LONG < p["roic"]:
        wacc = p["mcap"] / (p["mcap"] + p["debt"]) * p["r"] + p["debt"] / (p["mcap"] + p["debt"]) * p["kd"] * (1 - C.TAX)
        if p["roic"] < wacc: w.append(f"ROIC {p['roic']:.1%}가 자본비용 {wacc:.1%}보다 낮음")
    if fv["low"] is not None and fv["low"] < p["price"]: w.append("비관 시나리오 적정가가 현재가보다 낮음")
    if fv["raw_fair"] and up is not None and up >= req > fv["raw_fair"] / p["price"] - 1: w.append("이상치 조정 덕분에 안전마진을 통과함")
    if p["cyc"]: w.append("경기민감 업종: 업황에 따라 이익이 크게 변함")
    if p["r_raw"] > C.R_WARN: w.append(f"요구수익률 {p['r_raw']:.1%}: 고위험")
    elif p["r_raw"] < C.R_MIN: w.append(f"요구수익률 {p['r_raw']:.1%}를 하한 {C.R_MIN:.1%}로 올려 계산")
    if p["nci_large"]: w.append("자회사의 다른 주주 몫이 커 추정 오차가 있음")
    if fv["terminal"] and fv["terminal"] > C.TERMINAL_WARN: w.append("DCF가 5년 이후 가치에 크게 의존")
    odd = [f"{k} {s}" for k, s in fv["status"].items() if s != "정상"]
    if odd: w.append("평가 방법 간 차이: " + ", ".join(odd))
    if not p["simple"] and ok(bs.get("liab")) and val(bs.get("equity_total")) > 0 and bs["liab"] / bs["equity_total"] > C.MAX_DEBT_RATIO:
        w.append("부채비율 300% 초과")
    return w


def analyze(companies, prices, indexes, rf, targets=None, cache=None):
    """targets: 평가 대상 종목코드. 나머지는 비교 기업으로만 쓴다. cache: 베타 재사용(민감도 분석용)."""
    group, results, errors, cache = [], [], [], {} if cache is None else cache
    for co in companies:
        try:
            p = prepare(co, prices[co["code"]], indexes.get(co["market"]), rf, cache)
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
        req = C.REQUIRED_UPSIDE.get(unc, max(C.REQUIRED_UPSIDE.values()))
        fails = failed_rules(p, fv, unc, hs, et, up, req)
        status = classify(p, fails, up)
        score = None
        if up is not None and hs is not None:
            score = clamp(C.SCORE_VALUE * clamp(50 + 50 * up, 0, 100) + C.SCORE_HEALTH * hs - C.PENALTY * u, 0, 100)
        why = list(fails.values())
        if status == "재확인":
            why = [f"상승 여력 {up:+.0%}: 계산이나 재무 자료에 문제가 없는지 먼저 확인해야 함"]
        elif status == "흑자전환 관찰":
            why = [f"최근 3년 중 {p['losses']}년 적자였다가 최근 1년 흑자"] + why
        elif status == "자료 확인 필요":
            why = ["이자는 내는데 차입금이 거의 없는 것으로 읽혀 재무 자료를 확인해야 함"] + why
        key = "net" if p["fin"] else "op"
        results.append(dict(
            code=co["code"], name=co["name"], market=co["market"], industry=co.get("industry") or "", ksic=co["ksic"], fin=p["fin"],
            cyc=p["cyc"], price=p["price"], mcap=p["mcap"], fair=fv["fair"], raw_fair=fv["raw_fair"], low=fv["low"], high=fv["high"],
            adjust=fv["fair"] / fv["raw_fair"] - 1 if fv["fair"] and fv["raw_fair"] else None, upside=up, required=req,
            grade=grade(up) if up is not None else "산출불가", unc=unc, u=u, u_parts=up_parts, health=hs, health_parts=hp,
            methods=fv["methods"], adjusted=fv["adjusted"], conf=fv["conf"], mstatus=fv["status"], bundles=fv["bundles"],
            peers=max(peers["per"][1], peers["evop"][1]), peer_per=peers["per"][0], peer_evop=peers["evop"][0],
            r=p["r"], r_raw=p["r_raw"], beta=p["beta"], roe=p["roe"], roic=p["roic"], growth=p["growth"], payout=p["payout"], vol=p["vol"],
            per=p["mult"][0], pbr=p["price"] / p["bps"] if p["bps"] > 0 else None,
            base_profit=p[key], base_years=p["n"], ttm_profit=(co.get("ttm") or {}).get(key),
            price_trend=pt, earn_trend=et, earn_change=ech, tag=flow_tag(pt, et), score=score, status=status, picked=status in PICKED,
            fails=fails, without={r: classify(p, fails, up, r) for r in fails}, why=why, warn=warnings_of(p, fv, up, req, et, ech),
            basis=co.get("basis", ""), filed=co.get("filed"), inputs=dict(latest=co["latest"], ttm=co.get("ttm"), shares=p["sh"], nci_value=p["nci_value"]),
            spark=[float(x) for x in p["close"].tail(250).iloc[::5]]))
    rank = {k: i for i, k in enumerate(["잠정 후보", "금융주 후보", "재확인", "흑자전환 관찰", "지주회사", "자료 확인 필요", "탈락"])}
    results.sort(key=lambda x: (rank[x["status"]], -(x["score"] or 0), x["u"], -(val(x["low"]) / x["price"])))
    seen = {}
    for x in results:    # 순위는 분류별로 따로 매긴다
        seen[x["status"]] = seen.get(x["status"], 0) + 1
        x["rank"] = seen[x["status"]] if x["picked"] else None
    return results, errors
