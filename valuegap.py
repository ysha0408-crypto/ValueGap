"""ValueGap 실행 파일.  python valuegap.py [demo | check | run | backtest] [--top 300]"""
import argparse
import datetime as dt
import json
import sys
import webbrowser
from pathlib import Path

ROOT = Path(__file__).parent
OUT = ROOT / "output"


def add_history(results, today):
    """적정가 상승 때문인지 주가 하락 때문인지: 20일 이상 지난 가장 최근 기록과 비교"""
    f = OUT / "history.json"
    h = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    old = [d for d in sorted(h) if (today - dt.date.fromisoformat(d)).days >= 20]
    base = h[old[-1]] if old else {}
    for x in results:
        b = base.get(x["code"])
        if b and x["fair"]:
            x["delta"] = dict(date=old[-1], fair=x["fair"] / b[0] - 1, price=x["price"] / b[1] - 1)
    h[today.isoformat()] = {x["code"]: [x["fair"], x["price"]] for x in results if x["fair"]}
    f.write_text(json.dumps(h), encoding="utf-8")


def write_report(results, errors, meta, name):
    OUT.mkdir(exist_ok=True)
    data = json.dumps(dict(meta=meta, rows=results, errors=errors), ensure_ascii=False).replace("</", "<\\/")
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
    ap.add_argument("mode", nargs="?", default="run", choices=["demo", "check", "run", "backtest"])
    ap.add_argument("--top", type=int, default=300, help="시가총액 상위 몇 개를 볼지 (기본 300)")
    ap.add_argument("--no-open", action="store_true", help="브라우저를 열지 않음")
    a = ap.parse_args()
    import engine
    today = dt.date.today()

    if a.mode == "demo":
        import demo
        cos, prices, idx = demo.make()
        res, err = engine.analyze(cos, prices, idx, .0365)
        meta = dict(demo=True, date="가상 데이터", rf="3.65%")
        p = write_report(res, err, meta, "demo.html")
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
        rf, rf_text = data.risk_free()
        # 수집 순서가 시가총액순이므로 코스피 상위 N개를 고른다
        import config
        order = [i["Code"] for i in items if i["Market"] == "KOSPI"][:config.TARGET_KOSPI]
        targets = set(order)
        err = [e for e in err if e["code"] in targets]
        if a.mode == "backtest":
            import backtest
            df = backtest.run(cos, prices, idx, rf, targets)
            if df.empty:
                print("백테스트할 기간이 부족합니다."); return 1
            OUT.mkdir(exist_ok=True)
            df.to_csv(OUT / "backtest.csv", index=False, encoding="utf-8-sig")
            s = backtest.summary(df)
            s["연평균"] = s["연평균"].map("{:.1%}".format); s["최악의 해"] = s["최악의 해"].map("{:.1%}".format)
            print(df.round(3).to_string(index=False)); print(s.to_string(index=False))
            print("\n주의: '현재' 살아남은 시총 상위 기업만 대상이라 수익률이 실제보다 높게 나옵니다.\n"
                  "배당도 빠져 있습니다. 절대 수익률이 아니라 규칙 사이의 차이만 보세요. 연도별 결과: output/backtest.csv")
            return 0
        res, e2 = engine.analyze(cos, prices, idx, rf, targets)
        OUT.mkdir(exist_ok=True)
        add_history(res, today)
        last = max(p.index[-1] for p in prices.values())
        p = write_report(res, err + e2, dict(demo=False, date=f"{last:%Y-%m-%d} 종가", rf=rf_text), f"report_{today}.html")
        (OUT / "index.html").write_bytes(p.read_bytes())   # 웹사이트 첫 화면
        import csv
        with open(OUT / f"result_{today}.csv", "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["구분", "종목코드", "종목명", "현재가", "적정가", "하한", "상한", "상승여력", "불확실성", "건전성", "흐름", "점수", "이유", "경고"])
            for x in res:
                n = lambda v: "" if v is None else round(v, 3 if abs(v) < 10 else 0)
                w.writerow([x["status"], x["code"], x["name"], n(x["price"]), n(x["fair"]), n(x["low"]), n(x["high"]),
                            n(x["upside"]), x["unc"], n(x["health"]), x["tag"], n(x["score"]), " / ".join(x["why"]), " / ".join(x["warn"])])
        err = err + e2
    print(f"완료: {len(res)}개 분석, 잠정 후보 {sum(x['picked'] for x in res)}개, 재확인 필요 {sum(x['status'] == '재확인' for x in res)}개, 분석 못 함 {len(err)}개\n결과: {p}")
    for x in [x for x in res if x["status"] != "탈락"]:   # 실행 기록에서도 계산 근거를 볼 수 있게
        eok = lambda v: "-" if v is None else f"{v / 1e8:,.0f}억"
        print(f"[{x['status']}] {x['name']} 현재 {x['price']:,.0f} 적정 {x['fair']:,.0f} ({x['upside']:+.0%}) 건전성 {x['health']:.0f} 불확실성 {x['u']:.0f} "
              f"점수 {x['score']:.0f} 기준이익 {eok(x['base_profit'])} 최근1년 {eok(x['ttm_profit'])} | "
              + ", ".join(f"{k} {v:,.0f}" for k, v in x["methods"].items()))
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
