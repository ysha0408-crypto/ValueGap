"""일별 평가 결과를 영구 보관하고, 평가한 뒤의 실제 수익률을 추적한다(전진 검증). 기존 기록은 절대 덮어쓰지 않는다."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import numpy as np
import config as C

ROOT = Path(__file__).parent
HORIZONS = {"1주": 5, "1개월": 21, "3개월": 63, "6개월": 126, "1년": 250}   # 거래일


def record_dir():
    return Path(os.environ.get("RECORD_DIR") or ROOT / "output" / "record")


def version():
    """기준값을 바꾸고 VERSION을 올리지 않았으면 표시를 남긴다"""
    f = ROOT / "versions" / f"v{C.VERSION}.json"
    now = json.loads(json.dumps(C.snapshot(), ensure_ascii=False))
    if f.exists() and json.loads(f.read_text(encoding="utf-8")) == now:
        return C.VERSION
    return f"{C.VERSION}-수정-{hashlib.sha1(json.dumps(now, sort_keys=True).encode()).hexdigest()[:8]}"


def save_version():
    f = ROOT / "versions" / f"v{C.VERSION}.json"
    f.parent.mkdir(exist_ok=True)
    if f.exists() and version() != C.VERSION:
        raise SystemExit(f"v{C.VERSION} 기준값이 이미 있습니다. config.py의 VERSION을 올린 뒤 다시 실행하세요.")
    f.write_text(json.dumps(C.snapshot(), ensure_ascii=False, indent=1), encoding="utf-8")
    return f


def clean(x):
    """NaN·numpy 값을 JSON으로 저장할 수 있게. 결측은 null로 남긴다."""
    if isinstance(x, dict): return {str(k): clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple, set)): return [clean(v) for v in x]
    if isinstance(x, (bool, np.bool_)): return bool(x)
    if isinstance(x, (int, np.integer)): return int(x)
    if isinstance(x, (float, np.floating)): return float(f"{x:.8g}") if np.isfinite(x) else None
    return x


def save(results, errors, diag, day, rf, rf_text):
    """day: 주가 기준일. 같은 기준일에 다시 실행하면 _rerun 파일로 따로 남긴다."""
    now = dt.datetime.now().astimezone()
    d = record_dir() / "history" / f"{day:%Y}" / f"{day:%m}"
    d.mkdir(parents=True, exist_ok=True)
    f, n = d / f"{day:%Y-%m-%d}.json", 1
    while f.exists():
        n += 1
        f = d / f"{day:%Y-%m-%d}_rerun{n}.json"
    body = clean(dict(date=f"{day:%Y-%m-%d}", run_at=now.isoformat(timespec="seconds"), run_no=n, version=version(),
                      commit=os.environ.get("GITHUB_SHA"), risk_free=rf, risk_free_source=rf_text, config=C.snapshot(),
                      sources=dict(financials="OpenDART", prices="FinanceDataReader(네이버 증권)", listing="FinanceDataReader(KRX)"),
                      errors=errors, diagnosis=diag, results=[{k: v for k, v in x.items() if k not in ("spark", "without")} for x in results]))
    f.write_text(json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    return f


def history():
    """기준일별 첫 실행만. 같은 날 재실행을 별개의 표본으로 세지 않는다."""
    out = []
    for f in sorted((record_dir() / "history").glob("*/*/*.json")):
        if "_rerun" not in f.name:
            out.append(json.loads(f.read_text(encoding="utf-8")))
    return out


def groups(day):
    rs = day["results"]
    low = lambda k: [x["code"] for x in sorted((x for x in rs if x[k]), key=lambda x: x[k])[:10]]
    out = {"일반 후보": [x["code"] for x in rs if x["status"] == "잠정 후보"], "금융주 후보": [x["code"] for x in rs if x["status"] == "금융주 후보"],
           "비후보": [x["code"] for x in rs if not x["picked"]], "저PER 10개": low("per"), "저PBR 10개": low("pbr")}
    out.update({"비교: " + v["name"]: v["picks"] for v in day["diagnosis"]["sensitivity"]})
    return out


def forward(days, close, kospi):
    """close: 종목코드 -> 수정주가. 평가 다음 거래일 종가에 샀다고 보고 이후 수익률을 잰다. 버전이 다르면 섞지 않는다."""
    acc, track = {}, []
    for day in days:
        bench = kospi.loc[kospi.index > day["date"]] if kospi is not None else None
        after = {x["code"]: close[x["code"]].loc[close[x["code"]].index > day["date"]] for x in day["results"] if x["code"] in close}
        for name, codes in groups(day).items():
            for h, n in HORIZONS.items():
                r = [s.iloc[n] / s.iloc[0] - 1 for s in (after.get(c) for c in codes) if s is not None and len(s) > n]
                if r:
                    ex = float(np.mean(r)) - (bench.iloc[n] / bench.iloc[0] - 1) if bench is not None and len(bench) > n else None
                    acc.setdefault((day["version"], name, h), []).append((day["date"], float(np.mean(r)), ex))
        for x in day["results"]:
            s = after.get(x["code"])
            if x["picked"] and s is not None and len(s):
                track.append(dict(date=day["date"], version=day["version"], code=x["code"], name=x["name"], days=len(s) - 1,
                                  ret=s.iloc[-1] / s.iloc[0] - 1, mdd=float((s / s.cummax() - 1).min()),
                                  # 분할로 수정주가가 바뀌어도 비교되도록 당시 상승 여력을 기준으로 판단
                                  reached=bool(s.max() / close[x["code"]].loc[:day["date"]].iloc[-1] - 1 >= x["upside"])))
    rows = []
    for (ver, name, h), v in acc.items():
        ex = [e for _, _, e in v if e is not None]
        span = np.busday_count(v[0][0], v[-1][0])
        rows.append(dict(version=ver, group=name, horizon=h, ret=float(np.mean([r for _, r, _ in v])), excess=float(np.mean(ex)) if ex else None,
                         win=float(np.mean([e > 0 for e in ex])) if ex else None, days=len(v),
                         independent=int(span // HORIZONS[h]) + 1))    # 겹치지 않는 기간 수
    return dict(summary=rows, track=track)


def save_forward(perf, day):
    d = record_dir() / "performance"
    d.mkdir(parents=True, exist_ok=True)
    (d / "latest.json").write_text(json.dumps(clean(dict(as_of=f"{day:%Y-%m-%d}", **perf)), ensure_ascii=False, indent=1), encoding="utf-8")
