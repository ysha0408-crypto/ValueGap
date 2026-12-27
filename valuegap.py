"""ValueGap 실행 파일.  python valuegap.py [demo | check | run | backtest | version] [--top 300]"""
import argparse
import datetime as dt
import json
import sys
import webbrowser
from pathlib import Path

ROOT = Path(__file__).parent
OUT = ROOT / "output"


def add_delta(results, days):
    """적정가 상승 때문인지 주가 하락 때문인지: 20일 이상 지난 가장 최근 기록과 비교"""
    old = [d for d in days if (dt.date.today() - dt.date.fromisoformat(d["date"])).days >= 20]
    base = {x["code"]: x for x in old[-1]["results"]} if old else {}
    for x in results:
        b = base.get(x["code"])
        if b and b["fair"] and x["fair"]:
            x["delta"] = dict(date=old[-1]["date"], fair=x["fair"] / b["fair"] - 1, price=x["price"] / b["price"] - 1)


def closed_only(frames, now=None):
    """장중에 실행하면 확정되지 않은 오늘 주가는 쓰지 않는다"""
    now = now or dt.datetime.now()
    if now.hour * 60 + now.minute >= 15 * 60 + 40:
        return frames
    return {k: v.loc[v.index < now.strftime("%Y-%m-%d")] for k, v in frames.items()}


def track(store, data, days, prices, idx, day):
    """지난 기록의 이후 수익률. 지금은 상위 300개에서 빠진 기업의 주가도 따로 받아 살아남은 기업만 보는 일을 막는다."""
    close = {k: v["Close"] for k, v in prices.items()}
    missing = {x["code"]: x["name"] for d in days for x in d["results"] if x["code"] not in close}
    lost = []
    for c, name in missing.items():
        try:
            close[c] = closed_only({c: data.price(c, dt.date.today() - dt.timedelta(days=1095))})[c]["Close"]
        except Exception:
            lost.append(name)
    perf = store.forward(days, close, idx.get("KOSPI"))
    perf["no_price"] = lost
    store.save_forward(perf, day)
    return perf


def write_report(results, errors, meta, name, diag=None, perf=None):
    OUT.mkdir(exist_ok=True)
    import store
    data = json.dumps(store.clean(dict(meta=meta, rows=results, errors=errors, diag=diag, perf=perf)), ensure_ascii=False).replace("</", "<\\/")
    html = (ROOT / "template.html").read_text(encoding="utf-8").replace("/*DATA*/null", data)
    p = OUT / name
    p.write_text(html, encoding="utf-8")
    return p


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="저평가 후보 발굴")
    ap.add_argument("mode", nargs="?", default="run", choices=["demo", "check", "run", "backtest", "version"])
    ap.add_argument("--top", type=int, default=300, help="시가총액 상위 몇 개를 볼지 (기본 300)")
    ap.add_argument("--no-open", action="store_true", help="브라우저를 열지 않음")
    a = ap.parse_args()
    import engine
    import diagnose
    import store
    today = dt.date.today()
    if a.mode == "version":
        print("기준값 저장:", store.save_version()); return 0

    if a.mode == "demo":
        import demo
        cos, prices, idx = demo.make()
        res, err = engine.analyze(cos, prices, idx, .0365)
        diag = diagnose.run((cos, prices, idx, .0365), res, err)
        meta = dict(demo=True, date="가상 데이터", rf="3.65%", version=store.version())
        p = write_report(res, err, meta, "demo.html", diag)
    else:
        import data
        try:
            if a.mode == "check":
                return check(data, today)
            print(f"시가총액 상위 {a.top}개의 자료를 모읍니다. 첫 실행은 자료를 받느라 오래 걸립니다.")
            cos, prices, idx, err, items = data.load_all(a.top, long=a.mode == "backtest")
        except (data.DartStop, ConnectionError) as e:
            print(f"\n중단: {e}"); return 1
        if len(cos) < 30:
            print(f"중단: 정상 수집된 기업이 {len(cos)}개뿐입니다. 자주 나온 오류:", {e["why"] for e in err[:20]}); return 1
        prices, idx = closed_only(prices), closed_only(idx)
        rf, rf_text = data.risk_free()
        # 수집 순서가 시가총액순이므로 코스피 상위 N개를 고른다
        import config
        order = [i["Code"] for i in items if i["Market"] == "KOSPI"][:config.TARGET_KOSPI]
        targets = set(order)
        err = [e for e in err if e["code"] in targets]
        if a.mode == "backtest":
            import backtest
            df, curves = backtest.run(cos, prices, idx, rf, targets)
            if df.empty:
                print("백테스트할 기간이 부족합니다."); return 1
            OUT.mkdir(exist_ok=True)
            df.to_csv(OUT / "backtest.csv", index=False, encoding="utf-8-sig")
            print(df.pivot_table(index=["시작 월", "연도"], columns="규칙", values="수익률")[list(backtest.RULES)].map("{:.1%}".format).to_string(), "\n")
            t = backtest.summary(df, curves)
            for c in t.columns[1:-1]:
                t[c] = t[c].map("{:.1%}".format)
            print(t.to_string(index=False)); print("\n" + backtest.BIAS)
            return 0
        res, e2 = engine.analyze(cos, prices, idx, rf, targets)
        OUT.mkdir(exist_ok=True)
        err = err + e2
        last = max(p.index[-1] for p in prices.values())
        diag = diagnose.run((cos, prices, idx, rf, targets), res, err)
        days = store.history()
        add_delta(res, days)
        saved = store.save(res, err, diag, last, rf, rf_text)     # 저장에 실패하면 여기서 멈춰 실행 실패로 알린다
        print("기록 저장:", saved.name)
        perf = track(store, data, store.history(), prices, idx, last)
        perf["records"] = len(store.history())
        p = write_report(res, err, dict(demo=False, date=f"{last:%Y-%m-%d} 종가", rf=rf_text, version=store.version()), f"report_{today}.html", diag, perf)
        (OUT / "index.html").write_bytes(p.read_bytes())   # 웹사이트 첫 화면
        import csv
        with open(OUT / f"result_{today}.csv", "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["구분", "종목코드", "종목명", "현재가", "적정가", "하한", "상한", "상승여력", "불확실성", "건전성", "흐름", "점수", "이유", "경고"])
            for x in res:
                n = lambda v: "" if v is None else round(v, 3 if abs(v) < 10 else 0)
                w.writerow([x["status"], x["code"], x["name"], n(x["price"]), n(x["fair"]), n(x["low"]), n(x["high"]),
                            n(x["upside"]), x["unc"], n(x["health"]), x["tag"], n(x["score"]), " / ".join(x["why"]), " / ".join(x["warn"])])
    count = {}
    for x in res:
        count[x["status"]] = count.get(x["status"], 0) + 1
    print(f"완료(v{store.version()}): {len(res)}개 분석, " + ", ".join(f"{k} {v}개" for k, v in count.items()) + f", 분석 못 함 {len(err)}개\n결과: {p}")
    num = lambda v, f=",.0f", d=1: "-" if v is None else format(v / d, f)
    for x in [x for x in res if x["status"] != "탈락"]:   # 실행 기록에서도 계산 근거를 볼 수 있게
        print(f"[{x['status']}] {x['name']} 현재 {num(x['price'])} 적정 {num(x['fair'])} ({num(x['upside'], '+.0%')}) 건전성 {num(x['health'])} 불확실성 {num(x['u'])} "
              f"점수 {num(x['score'])} 기준이익 {num(x['base_profit'], d=1e8)}억 최근1년 {num(x['ttm_profit'], d=1e8)}억 | "
              + ", ".join(f"{k} {num(v)}" for k, v in x["methods"].items()))
    print("단계별 통과:", " > ".join(f"{k} {v}" for k, v in diag["funnel"]))
    for r in diag["rules"]:
        print(f"  규칙 [{r['rule']}] 해당 {r['hit']}, 이 규칙만으로 탈락 {r['only']}, 없애면 추가 후보 {len(r['added'])}")
    for v in diag["sensitivity"]:
        print(f"  가정 [{v['name']}] 적정가 {num(v['fair'], '+.1%')}, 후보 {v['count']}개, 추가 {v['added']}, 제외 {v['removed']}")
    if not a.no_open:
        webbrowser.open(p.resolve().as_uri())
    return 0


def check(data, today):
    """삼성전자 한 종목으로 각 자료원이 살아 있는지 확인"""
    bad = 0
    def step(name, f):
        nonlocal bad
        try:
            print(f"[정상] {name}: {f()}")
        except Exception as e:
            bad += 1; print(f"[실패] {name}: {e}")
    items = []
    step("종목 목록", lambda: (items.extend(data.listing(5)), f"{items[0]['Name']} 등")[1])
    step("주가", lambda: f"삼성전자 {data.price('005930', today - dt.timedelta(days=1095))['Close'].iloc[-1]:,.0f}원")
    step("국고채 금리", lambda: data.risk_free()[1])
    def dart():
        d = data.Dart(data.get_key())
        it = next((i for i in items if i["Code"] == "005930"), dict(Code="005930", Name="삼성전자", Market="KOSPI", Stocks=1))
        c = data.load_company(d, d.corp_codes()["005930"], it, today)
        y = max(c["annual"]); x = c["annual"][y]
        return (f"삼성전자 {y}년 매출 {x['rev']/1e12:.1f}조, 영업이익 {x['op']/1e12:.1f}조, 지배주주 순이익 {x['net']/1e12:.1f}조, "
                f"차입금 {c['latest']['debt']/1e12:.1f}조 ({c['basis']})")
    step("재무제표", dart)
    print("모두 정상입니다. 위 재무 숫자가 실제 공시와 맞는지 한 번 확인하세요." if not bad else f"{bad}개 항목이 실패했습니다. 이 화면을 Claude에게 보여주세요.")
    return int(bad > 0)


if __name__ == "__main__":
    sys.exit(main())
