"""python test_valuegap.py — 인터넷 없이 계산식과 자료 해석을 점검"""
import contextlib, datetime as dt, io, json, os, shutil, sys, tempfile, unittest, zipfile
from pathlib import Path
import numpy as np, pandas as pd
import config, data, demo, diagnose, engine, backtest, store, valuegap


class Formula(unittest.TestCase):
    def test_rim(self):
        self.assertAlmostEqual(engine.rim(10000, .10, .10, .3), 10000)               # ROE = r 이면 순자산가치
        self.assertAlmostEqual(engine.rim(10000, .05, .10, 1.0), 5000, delta=1)      # 전액배당·ROE 고정이면 B*ROE/r
        self.assertAlmostEqual(engine.rim(10000, .15, .09, .3), 12498, delta=1)
        self.assertAlmostEqual(engine.rim(10000, .03, .09, .3), 2359, delta=1)       # 낮은 ROE는 회복하지 않음
        with diagnose.override(dict(LOW_ROE_RECOVERS=True)):
            self.assertAlmostEqual(engine.rim(10000, .03, .09, .3), 7843, delta=1)

    def test_dcf_no_growth(self):   # 5년간 2% 성장, 이후는 이익/할인율
        n = 100; pv = sum(n * 1.02 ** t * (1 - .02 / .1) / 1.1 ** t for t in range(1, 6)) + n * 1.02 ** 6 / .1 / 1.1 ** 5
        self.assertAlmostEqual(engine.dcf(100, .02, .1, .1)[0], pv)

    def test_dcf_roic(self):
        f = lambda roic: engine.dcf(100, .02, .09, roic)[0]
        self.assertGreater(f(.20), f(.09)); self.assertGreater(f(.09), f(.05))
        self.assertIsNone(f(.02)); self.assertIsNone(f(-.01))
        with diagnose.override(dict(TERMINAL_ROIC="keep")):
            keep = f(.20)
        self.assertGreater(keep, f(.20))

    def test_ddm(self):
        self.assertAlmostEqual(engine.ddm(1000, .7, .10, .095), 700 * 1.02 / .075)

    def test_bundle_average(self):   # 기획서 예시: 59,500 / 51,750 / 62,500 -> 약 57,900
        v = {"PER": 59000, "EV/영업이익": 60000, "DCF": 51000, "EPV": 52500, "RIM": 62500}
        self.assertAlmostEqual(engine.combine(v, dict.fromkeys(v, 1.0))[0], 57916.67, places=1)
        self.assertEqual(engine.grade(57900 / 45000 - 1), "저평가")

    def test_trends(self):
        self.assertEqual(engine.price_trend(pd.Series(np.arange(1, 301.))), "상승")
        self.assertEqual(engine.price_trend(pd.Series(np.arange(300, 0, -1.))), "하락")
        t = lambda a, b: engine.earnings_trend(dict(is_fin=False, ttm=dict(op=a), ttm_prev=dict(op=b)))[0]
        self.assertEqual([t(110, 100), t(102, 100), t(90, 100), t(-1, 5), t(5, -1), t(-1, -5)], ["증가", "유지", "감소", "적자 전환", "흑자 전환", "적자 지속"])

    def test_normalize(self):
        kumho = [24068, 11473, 3590, 2728, 2717]      # 금호석유화학 2021~2025 영업이익(억원): 평균은 8,915
        self.assertEqual(engine.normalize(kumho, None, True), 3590)
        self.assertAlmostEqual(engine.normalize(kumho, 2590, True), .7 * 3590 + .3 * 2590)
        self.assertAlmostEqual(engine.normalize(kumho, 9000, True), 3590 * (.7 + .3 * 1.5))
        self.assertEqual(engine.normalize([100, 100, 100], 1000, False), 125)
        self.assertEqual(engine.normalize([100, 100, 100], -100, False), 0)
        self.assertEqual(engine.normalize([-50, -50, -50], 500, False), -50)

    def test_limit(self):     # 높은 이상치만 제한, 낮은 값은 그대로
        self.assertEqual(engine.limit({"a": 100, "b": 100, "c": 1000, "d": -5, "e": 20}), {"a": 100, "b": 100, "c": 200, "d": 0, "e": 20})

    def classify(self, losses, ttm, fails=(), **co):
        return engine.classify(dict(fin=False, losses=losses, co=dict(ttm=dict(op=ttm), **co)), dict.fromkeys(fails), .5)

    def test_classify(self):
        self.assertEqual(self.classify(0, 1), "잠정 후보"); self.assertEqual(self.classify(1, 1), "잠정 후보")
        self.assertEqual(self.classify(2, 1, ["loss3"]), "흑자전환 관찰"); self.assertEqual(self.classify(2, 1, ["impaired"]), "탈락")
        self.assertEqual(self.classify(2, -1, ["recent"]), "탈락"); self.assertEqual(self.classify(0, 1, holding=True), "지주회사")

    def one(self, **kw):   # 첫 가상 기업을 바꿔 결과를 본다
        c, p, i = demo.make(); x = c[25]; pr = kw.pop("price", None)
        last = max(x["annual"])
        for k, v in kw.items():
            if k in ("ksic", "is_fin", "holding", "ttm", "payout", "payouts", "admin"): x[k] = v
            else:
                for y in x["annual"]: x["annual"][y] = {**x["annual"][y], k: v}
                x["latest"] = x["annual"][last]
        if pr: p[x["code"]] = p[x["code"]].assign(Close=p[x["code"]]["Close"] * pr)
        r, e = engine.analyze(c, p, i, .0365, {x["code"]})
        return (r[0] if r else None), e

    def test_edge_cases(self):
        base = self.one()[0]
        f = base["fair"]
        h = self.one(holding=True)[0]
        self.assertAlmostEqual(h["fair"], f); self.assertEqual(h["status"], "지주회사"); self.assertIsNone(h["rank"])
        for kw, text in ((dict(net=-1e10), "순손실"), (dict(equity=-1e10, equity_total=-1e10), "자본잠식"), (dict(ocf=-1e10), "영업현금흐름"),
                         (dict(op=1e9, interest=2e9), "이자비용"), (dict(op=1e9, debt=1e13), "ROIC"), (dict(admin=True), "관리종목"), (dict(op=-1e10, ttm=dict(op=-1e10, net=1)), "적자")):
            x = self.one(**kw)[0]
            self.assertEqual(x["status"], "탈락"); self.assertTrue(any(text in w for w in x["why"]), (kw, x["why"]))
        self.assertNotIn("배당할인", self.one(payout=0.0)[0]["methods"])
        self.assertNotIn("배당할인", self.one(payouts=[.7, .7, 0.0])[0]["methods"])
        self.assertLess(self.one(hybrid=base["mcap"] * .2)[0]["fair"], f)               # 신종자본증권 차감
        self.assertTrue(any("관계기업" in w for w in self.one(assoc=base["mcap"])[0]["warn"]))
        self.assertIn("배당할인", self.one(payouts=[.7, .7, .7])[0]["methods"])
        self.assertIsNotNone(self.one(debt=0, interest=0)[0]["health"])                 # 무차입
        self.assertLess(self.one(nci=base["pbr"] * 1e12)[0]["fair"], f)                 # 다른 주주 몫이 크면 적정가 감소
        self.assertIsNone(self.one(op=None)[0])                                         # 결측은 0으로 채우지 않고 제외
        cheap = self.one(price=.02)[0]
        self.assertGreater(cheap["upside"], 1); self.assertFalse(cheap["picked"])       # 100% 이상은 후보가 될 수 없음

    def test_demo_rules(self):
        c, p, i = demo.make(); r, _ = engine.analyze(c, p, i, .0365)
        self.assertTrue(any(x["fin"] for x in r)); self.assertTrue(any(x["picked"] for x in r))
        for x in r:
            if x["fair"]:
                self.assertTrue(x["low"] < x["fair"] < x["high"], x["name"]); self.assertTrue(0 <= x["u"] <= 100)
            if x["picked"] or x["status"] == "재확인": self.assertTrue(x["upside"] >= x["required"] and x["health"] >= 60)
            if x["picked"]: self.assertLess(x["upside"], 1)
            if x["fin"]: self.assertTrue(any("자본적정성" in w for w in x["warn"])); self.assertNotIn("DCF", x["methods"])
        few = {x["code"] for x in r[:5]}
        self.assertEqual({x["code"] for x in engine.analyze(c, p, i, .0365, few)[0]}, few)

    def bs(self, *names, interest=100):
        rows = [dict(sj_div="BS", account_nm=n, account_id="-표준계정코드 미사용-", thstrm_amount=str(v)) for n, v in names]
        return data.extract(rows + [dict(sj_div="CF", account_nm="이자의 지급", thstrm_amount=str(interest))], "thstrm_amount")

    def test_debt_accounts(self):
        self.assertEqual(self.bs(("유동금융부채", 40), ("비유동금융부채", 80), ("기타금융부채", 7), ("리스부채", 5), ("부채총계", 900))["debt"], 125)   # 한국전력 형식
        self.assertEqual(self.bs(("단기차입금", 40), ("비유동금융부채", 80), ("부채총계", 900))["debt"], 40)                      # 중복 방지
        self.assertEqual(self.bs(("이자부 차입금", 40), ("미상환사채", 30), ("사채할인발행차금", 9), ("미지급이자", 5), ("부채총계", 900))["debt"], 70)
        x = self.bs(("매입채무", 40), ("부채총계", 900)); self.assertEqual(x["debt"], 0); self.assertIn("매입채무", x["liab_accounts"])
        self.assertEqual(self.bs(("금융업채권", 300), ("부채총계", 900))["finance_arm"], 300)

    def test_suspect_and_finance_arm(self):
        base = self.one()[0]
        x = self.one(debt=0, interest=base["mcap"] * .02, interest_from="int_cf")[0]
        self.assertEqual(x["status"], "자료 확인 필요"); self.assertFalse(x["picked"])
        self.assertNotEqual(self.one(debt=0, interest=base["mcap"] * .02, interest_from="fincost")[0]["status"], "자료 확인 필요")
        x = self.one(finance_arm=1e15)[0]
        self.assertFalse({"EV/영업이익", "DCF", "EPV"} & set(x["methods"])); self.assertIsNotNone(x["fair"]); self.assertIsNotNone(x["health"])
        self.assertTrue(any("금융 자회사" in w for w in x["warn"]))
        self.assertEqual(engine.grade(-.5), "현재 이익으로 설명 안 됨")

    def test_diagnose(self):
        c, p, i = demo.make(); args = (c, p, i, .0365); r, e = engine.analyze(*args); before = config.snapshot()
        d = diagnose.run(args, r, e)
        self.assertEqual(before, config.snapshot())            # 분석 뒤 기준값이 원래대로
        n = [v for _, v in d["funnel"]]; self.assertEqual(n, sorted(n, reverse=True))
        self.assertEqual(n[-1], sum(x["status"] == "잠정 후보" for x in r))
        s = {v["name"]: v for v in d["sensitivity"]}
        self.assertGreaterEqual(s["안전마진 20% 고정"]["count"], d["count"]); self.assertGreaterEqual(s["요구수익률 하한 7%"]["fair"], 0)
        self.assertGreaterEqual(s["낮은 ROE도 회복"]["fair"], 0)

    def test_version(self):    # 기준값을 바꿨으면 VERSION을 올리고 `python valuegap.py version` 실행
        self.assertEqual(store.version(), config.VERSION)
        with diagnose.override(dict(MIN_HEALTH=70)):
            self.assertIn("수정", store.version())

    def test_backtest_no_future(self):   # 미래 주가·재무를 바꿔도 과거 선정은 같아야 한다
        c, p, i = demo.make(); y = 2022; t = pd.Timestamp(y, 4, 1)
        def pick(cos, pr):
            now = [backtest.at_date(q, t) for q in cos]
            return [(x["code"], x["score"]) for x in engine.analyze(now, {k: v.loc[:t] for k, v in pr.items()}, {k: v.loc[:t] for k, v in i.items()}, .0365)[0]]
        a = pick(c, p)
        c2 = [{**q, "annual": {k: (v if k < y else {**v, "net": 1, "op": 1}) for k, v in q["annual"].items()}} for q in c]
        p2 = {k: pd.concat([v.loc[:t], v.loc[v.index > t] * 9]) for k, v in p.items()}
        self.assertEqual(a, pick(c2, p2))

    def test_at_date(self):
        q = demo.make()[0][0]
        self.assertEqual(max(backtest.at_date(q, pd.Timestamp(2024, 1, 1))["annual"]), 2022)
        self.assertEqual(max(backtest.at_date(q, pd.Timestamp(2024, 4, 1))["annual"]), 2023)

    def test_closed_only(self):
        s = {"a": pd.DataFrame({"Close": [1, 2]}, pd.to_datetime(["2026-12-24", "2026-12-28"]))}
        self.assertEqual(len(valuegap.closed_only(s, dt.datetime(2026, 12, 28, 11))["a"]), 1)
        self.assertEqual(len(valuegap.closed_only(s, dt.datetime(2026, 12, 28, 19))["a"]), 2)

    def test_forward(self):
        t = pd.bdate_range("2026-01-01", periods=60)
        up, flat = pd.Series(np.linspace(100, 159, 60), t), pd.Series(100., t)
        row = lambda c, pk, up_: dict(code=c, name=c, status="잠정 후보" if pk else "탈락", picked=pk, per=5, pbr=1, upside=up_)
        days = [dict(version="2.2", date=f"{d:%Y-%m-%d}", results=[row("A", True, .3), row("B", False, .1)], diagnosis=dict(sensitivity=[])) for d in t[:3]]
        f = store.forward(days, {"A": up, "B": flat}, flat)
        r = next(x for x in f["summary"] if x["group"] == "일반 후보" and x["horizon"] == "1주")
        self.assertAlmostEqual(r["ret"], np.mean([5 / 101, 5 / 102, 5 / 103])); self.assertEqual((r["days"], r["independent"]), (3, 1))
        self.assertTrue(f["track"][0]["reached"]); self.assertFalse(any(x["horizon"] == "1년" for x in f["summary"]))

    def test_periods(self):
        self.assertEqual(data.latest_periods(dt.date(2026, 12, 27))[1][0], (2026, "11014"))
        self.assertEqual(data.latest_periods(dt.date(2027, 2, 1)), (2025, [(2026, "11014"), (2026, "11012"), (2026, "11013")]))
        self.assertEqual(data.latest_periods(dt.date(2027, 4, 2)), (2026, []))


# ---------- 가짜 OpenDART 서버 ----------
def fake_rows(k, year, rep, legacy=False):
    """k: 회사 규모. 연 매출 = k*(year-2000). 분기 누적은 3/4"""
    f = {"11011": 1, "11014": .75, "11012": .5, "11013": .25}[rep]
    c = lambda v: f"{int(v):,}".replace(",", "") if v is not None else ""
    def flow(sj, i, nm, m):
        g = lambda y: k * (y - 2000) * m
        r = dict(sj_div=sj, account_id=i, account_nm=nm, currency="KRW")
        if rep == "11011":
            return {**r, "thstrm_amount": c(g(year)), "frmtrm_amount": c(g(year-1)), "bfefrmtrm_amount": c(g(year-2))}
        return {**r, "thstrm_amount": c(g(year) * .25), "thstrm_add_amount": "" if rep == "11013" else c(g(year) * f),
                "frmtrm_q_amount": c(g(year-1) * .25), "frmtrm_add_amount": "" if rep == "11013" else c(g(year-1) * f)}
    def bal(i, nm, m):
        g = lambda y: k * (y - 2000) * m
        return dict(sj_div="BS", account_id=i, account_nm=nm, currency="KRW", thstrm_amount=c(g(year)), frmtrm_amount=c(g(year-1)), bfefrmtrm_amount=c(g(year-2)))
    no = "-표준계정코드 미사용-"; I = lambda s: no if legacy else "ifrs-full_" + s
    return [bal(I("CurrentAssets"), "유동자산", .4), bal(I("CashAndCashEquivalents"), "현금및현금성자산", .1),
            bal(no, "단기차입금", .1), bal(no, "사채", .1), bal(no, "사채할인발행차금", .01), bal(I("Liabilities"), "부채총계", .4),
            bal(I("IssuedCapital"), "자본금", .05), bal(I("EquityAttributableToOwnersOfParent"), "지배기업 소유주지분", .55),
            bal(I("NoncontrollingInterests"), "비지배지분", .05), bal(I("Equity"), "자본총계", .6),
            flow("IS", I("Revenue"), "매출액", 1), flow("IS", no if legacy else "dart_OperatingIncomeLoss", "영업이익(손실)", .1),
            flow("IS", I("ProfitLoss"), "당기순이익(손실)" if rep == "11011" else "분기순이익(손실)", .07),
            flow("CIS", no, "지배기업의 소유주에게 귀속되는 총포괄이익", .99),
            flow("IS", I("ProfitLossAttributableToOwnersOfParent"), "지배기업의 소유주에게 귀속되는 당기순이익", .06),
            flow("CF", I("CashFlowsFromUsedInOperatingActivities"), "영업활동 현금흐름", .08), flow("CF", no, "이자의 지급", -.005),
            flow("CF", I("PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"), "유형자산의 취득", .03)]


N = 45
class FakeResp:
    def __init__(s, j=None, content=b""): s.j, s.content = j, content
    def json(s): return s.j
    def raise_for_status(s): pass

class FakeSession:
    status = None
    def get(s, url, params=None, timeout=None):
        name = url.rsplit("/", 1)[1]
        if name == "corpCode.xml":
            b = io.BytesIO(); z = zipfile.ZipFile(b, "w")
            z.writestr("CORPCODE.xml", "<result>" + "".join(f"<list><corp_code>{i:08d}</corp_code><stock_code>{i:05d}0</stock_code></list>" for i in [*range(1, N+1), 593]) + "</result>"); z.close()
            return FakeResp(content=b.getvalue())
        if s.status: return FakeResp({"status": s.status, "message": "x"})
        i = int(params["corp_code"]); L = lambda x: FakeResp({"status": "000", "list": x})
        if name == "company.json": return FakeResp({"status": "000", "acc_mt": "03" if i == 1 else "12", "induty_code": f"{26 + i % 3}1"})
        if name == "stockTotqySttus.json":
            return L([dict(se="보통주", istc_totqy="5,000,000", distb_stock_co="4,500,000"), dict(se="우선주", istc_totqy="-", distb_stock_co="500,000"), dict(se="합계", istc_totqy="5,500,000", distb_stock_co="5,000,000")])
        if name == "alotMatter.json": return L([dict(se="(연결)현금배당성향(%)", thstrm="30.0", frmtrm="20.0", lwfr="-")])
        if params["fs_div"] == "CFS" and i == 2: return FakeResp({"status": "013", "message": "없음"})
        return L(fake_rows(1e9 * i, int(params["bsns_year"]), params["reprt_code"], legacy=i % 2 == 0))

class FakeFdr:
    @staticmethod
    def StockListing(m):
        if m == "KRX":
            d = pd.DataFrame([dict(Code=f"{i:05d}0", Name=f"모의{i}", Market="KOSDAQ GLOBAL" if i % 5 == 0 else "KOSPI", Stocks=10_000_000, Marcap=1e12 - i, Volume=1) for i in range(1, N+1)])
            return pd.concat([d, pd.DataFrame([dict(Code="000015", Name="우선주", Market="KOSPI", Stocks=1, Marcap=1e13, Volume=1), dict(Code="999990", Name="무슨스팩", Market="KOSDAQ", Stocks=1, Marcap=1e13, Volume=1)])])
        if m == "KRX-DESC": return pd.DataFrame([dict(Code="000030", Sector="통신 및 방송 장비 제조업")])
        return pd.DataFrame(dict(Symbol=["000030"]))
    @staticmethod
    def DataReader(s, start):
        t = pd.bdate_range(start, dt.date.today()); r = np.random.default_rng(sum(map(ord, s)))
        x = 200 * int(s[:5]) if s.isdigit() else 3.64 if s.startswith("KR10") else 2500
        px = x * np.exp(np.cumsum(r.normal(0, .0 if s.startswith("KR10") else .01, len(t))))
        return pd.DataFrame(dict(Close=px, Volume=1e9 / x * 10), index=t)


class Pipeline(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.old = (data.CACHE, data.requests.Session, data.fdr, data.time.sleep, data.get_key, valuegap.OUT, sys.argv)
        os.environ["RECORD_DIR"] = str(self.tmp / "o" / "record")
        data.CACHE, data.requests.Session, data.fdr = self.tmp / "c", FakeSession, lambda: FakeFdr
        data.time.sleep, data.get_key, valuegap.OUT, FakeSession.status = lambda s: None, lambda: "x" * 40, self.tmp / "o", None
    def tearDown(self):
        data.CACHE, data.requests.Session, data.fdr, data.time.sleep, data.get_key, valuegap.OUT, sys.argv = self.old
        shutil.rmtree(self.tmp)

    def near(self, x, y):
        self.assertLess(abs(x - y), 1e-9 * abs(y) + 1e-9)

    def test_company(self):
        it = dict(Code="000030", Name="모의", Market="KOSPI", Stocks=10_000_000)
        for corp in ("00000003", "00000004", "00000002"):    # 표준계정 / 계정명만 있음 / 별도재무제표만 있음
            c = data.load_company(data.Dart("x" * 40), corp, it, dt.date(2026, 12, 27)); k = 1e9 * int(corp)
            self.assertEqual(sorted(c["annual"]), [2020, 2021, 2022, 2023, 2024, 2025])
            a = c["annual"][2024]
            self.near(a["net"], k * 24 * .06); self.near(a["equity"], k * 24 * .55)
            self.near(a["debt"], k * 24 * .2); self.near(a["interest"], k * 24 * .005)
            self.near(c["ttm"]["op"], k * .1 * (25 + .75 * 26 - .75 * 25))
            self.near(c["ttm_prev"]["op"], k * .1 * (24 + .75 * 25 - .75 * 24))
            self.near(c["latest"]["equity"], k * 26 * .55)
            self.near(c["shares"], 10_000_000)    # 2:1 분할 보정: 보통 900만 + 우선 100만
            self.assertEqual(c["payouts"], [.3, .2, 0.0]); self.assertFalse(c["is_fin"])
            self.assertIn("별도" if corp == "00000002" else "연결", c["basis"])
        q1 = data.load_company(data.Dart("x" * 40), "00000003", it, dt.date(2026, 6, 1))    # 1분기: 누적 칸이 비어 있음
        self.near(q1["ttm"]["op"], 3e9 * .1 * (25 + .25 * 26 - .25 * 25))

    def go(self, *argv):
        sys.argv = ["valuegap.py", *argv, "--no-open"]; b = io.StringIO()
        with contextlib.redirect_stdout(b): code = valuegap.main()
        return code, b.getvalue()

    def test_run_and_backtest(self):
        code, out = self.go("run"); self.assertEqual(code, 0, out)
        html = next((self.tmp / "o").glob("report_*.html")).read_text(encoding="utf-8")
        j = json.loads(html.split("const D=", 1)[1].split(";const $=", 1)[0])
        self.assertEqual(len(j["rows"]), N - 1 - N // 5); self.assertFalse(j["meta"]["demo"])
        self.assertIn("관리종목", next(x for x in j["rows"] if x["code"] == "000030")["why"])
        self.assertIn("12월 결산이 아님", j["errors"][0]["why"]); self.assertNotIn("x" * 40, html)
        rec = self.tmp / "o" / "record"; files = list((rec / "history").glob("*/*/*.json")); self.assertEqual(len(files), 1)
        first = files[0].read_text(encoding="utf-8"); h = json.loads(first)
        self.assertEqual(len(h["results"]), len(j["rows"])); self.assertEqual(h["version"], config.VERSION); self.assertNotIn("x" * 40, first)
        self.assertEqual(self.go("run")[0], 0)                                # 다시 실행해도 첫 기록은 그대로
        self.assertEqual(files[0].read_text(encoding="utf-8"), first)
        self.assertEqual(len(list((rec / "history").glob("*/*/*_rerun2.json"))), 1); self.assertTrue((rec / "performance" / "latest.json").exists())
        code, out = self.go("backtest"); self.assertEqual(code, 0, out); self.assertIn("예비 실험", out); self.assertEqual(self.go("check")[0], 0)

    def test_price_refresh(self):   # 같은 날이라도 2시간이 지나면 새로 받는다
        st = dt.date.today() - dt.timedelta(days=30); n = []
        class F(FakeFdr):
            @staticmethod
            def DataReader(s, start): n.append(1); return FakeFdr.DataReader(s, start)
        data.fdr = lambda: F
        data.price("000030", st); data.price("000030", st); self.assertEqual(len(n), 1)
        f = next((data.CACHE / "price").glob("*.pkl")); os.utime(f, (0, 0))
        data.price("000030", st); self.assertEqual(len(n), 2)

    def test_limit(self):
        FakeSession.status = "020"; code, out = self.go("run")
        self.assertEqual(code, 1); self.assertIn("한도", out)


if __name__ == "__main__":
    unittest.main()
