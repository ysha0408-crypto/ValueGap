"""어떤 규칙과 가정이 결과를 좌우하는지 분석한다. 후보를 늘리려는 도구가 아니라 규칙이 필요한지 확인하는 도구."""
import contextlib
import numpy as np
import pandas as pd
import config as C
import engine


def funnel(results, errors):
    """일반 기업의 단계별 통과 현황. 순서에 따라 단계별 탈락 수가 달라진다."""
    general = [x for x in results if x["status"] not in ("지주회사", "흑자전환 관찰", "자료 확인 필요") and not x["fin"]]
    steps = [("전체 분석 대상", len(results) + len(errors)), ("필수 자료 확보", len(results)),
             ("금융주·지주회사·흑자전환·자료 확인 분리", len(general))]
    left = general
    for name, rules in (("적정가 산출 가능", ("nofair",)), ("재무 위험 조건 통과", engine.RISK_RULES),
                        ("건전성 60점 이상", ("health", "nohealth")), ("불확실성 조건 통과", ("unc",)), ("안전마진 충족", ("margin",))):
        left = [x for x in left if not set(x["fails"]) & set(rules)]
        steps.append((name, len(left)))
    steps.append(("재확인 필요를 뺀 최종 잠정 후보", sum(x["status"] == "잠정 후보" for x in left)))
    return steps


def rule_impact(results):
    """규칙별: 걸린 기업 수, 그 규칙 하나만 없애면 늘어나는 후보 수 (일반+금융주)"""
    pool = [x for x in results if x["status"] == "탈락"]
    rows = []
    for r, name in engine.RULE_NAMES.items():
        hit = [x for x in pool if r in x["fails"]]
        if hit:
            rows.append(dict(rule=name, hit=len(hit), only=sum(len(x["fails"]) == 1 for x in hit),
                             added=[x["name"] for x in hit if x["without"][r] in engine.PICKED]))
    return sorted(rows, key=lambda x: -x["hit"])


@contextlib.contextmanager
def override(kw):
    old = {k: getattr(C, k) for k in kw}
    try:
        for k, v in kw.items():
            setattr(C, k, v)
        yield
    finally:
        for k, v in old.items():
            setattr(C, k, v)


def sensitivity(args, base):
    """가정을 하나씩 바꿔 적정가·후보·순위가 얼마나 달라지는지"""
    b = {x["code"]: x for x in base}
    picks = {c for c, x in b.items() if x["picked"]}
    rows, cache = [], {}
    for name, kw in C.VARIANTS.items():
        with override(kw):
            res, _ = engine.analyze(*args, cache=cache)
        v = {x["code"]: x for x in res}
        both = [c for c in b if c in v and b[c]["fair"] and v[c]["fair"]]
        now = {c for c, x in v.items() if x["picked"]}
        s = [c for c in both if b[c]["score"] is not None and v[c]["score"] is not None]
        rho = pd.Series([b[c]["score"] for c in s]).rank().corr(pd.Series([v[c]["score"] for c in s]).rank()) if len(s) > 2 else None
        rows.append(dict(name=name, fair=float(np.median([v[c]["fair"] / b[c]["fair"] - 1 for c in both])) if both else None,
                         upside=float(np.median([v[c]["upside"] for c in both]) - np.median([b[c]["upside"] for c in both])) if both else None,
                         count=len(now), added=[v[c]["name"] for c in sorted(now - picks)], removed=[b[c]["name"] for c in sorted(picks - now)],
                         rank=None if rho is None or rho != rho else float(rho), picks=sorted(now)))
    return rows


def run(args, results, errors):
    ok = [x for x in results if x["fair"]]
    return dict(funnel=funnel(results, errors), rules=rule_impact(results), sensitivity=sensitivity(args, results),
                count=sum(x["picked"] for x in results), upside=float(np.median([x["upside"] for x in ok])) if ok else None)
