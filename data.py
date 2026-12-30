"""실제 자료 수집: 재무 = 금융감독원 OpenDART, 주가·종목 목록·금리 = FinanceDataReader. 받은 자료는 cache/에 저장."""
import datetime as dt
import io
import json
import os
import pickle
import re
import sys
import time
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
import pandas as pd
import requests
import config as C

ROOT = Path(__file__).parent
CACHE = ROOT / "cache"
KEY_FILE = ROOT / "dart_key.txt"
API = "https://opendart.fss.or.kr/api/"
ANNUAL = "11011"
QUARTERS = [("11014", 11, 15), ("11012", 8, 15), ("11013", 5, 16)]   # 3분기, 반기, 1분기: 이 날짜 이후 조회


KSIC = {"10": "식품", "11": "음료", "12": "담배", "13": "섬유", "14": "의류", "15": "가죽·신발", "16": "목재", "17": "제지", "18": "인쇄",
        "19": "정유", "20": "화학", "204": "생활용품·화장품", "21": "의약품", "22": "고무·플라스틱", "23": "비금속", "24": "철강·금속",
        "25": "금속가공", "26": "전자부품·통신장비", "261": "반도체", "262": "전자부품", "264": "통신·방송장비", "27": "의료·정밀기기",
        "28": "전기장비", "29": "기계", "30": "자동차", "303": "자동차부품", "31": "기타 운송장비", "311": "조선", "313": "항공우주",
        "32": "가구", "33": "기타 제조", "35": "전기·가스", "41": "건설", "42": "전문건설", "45": "자동차 판매", "46": "도매·상사",
        "47": "소매유통", "49": "육상운송", "50": "해운", "51": "항공", "52": "물류", "55": "숙박", "56": "음식점", "58": "소프트웨어·게임",
        "59": "영상·콘텐츠", "60": "방송", "61": "통신", "62": "IT서비스", "63": "인터넷·정보서비스", "64": "금융", "641": "은행",
        "649": "지주·기타금융", "65": "보험", "66": "증권·금융서비스", "68": "부동산", "70": "연구개발", "71": "전문서비스", "72": "엔지니어링",
        "73": "전문서비스", "74": "사업지원", "75": "사업지원", "76": "임대", "85": "교육", "90": "공연·예술", "91": "스포츠·오락"}


class DartStop(Exception):
    """인증키 오류·한도 초과처럼 계속 진행하면 안 되는 오류"""


def get_key(ask=True):
    key = os.environ.get("DART_API_KEY", "").strip()
    if not key and KEY_FILE.exists():
        key = KEY_FILE.read_text(encoding="utf-8").strip()
    if not key and not sys.stdin.isatty():
        raise DartStop("인증키가 없습니다. GitHub라면 Settings > Secrets and variables > Actions에 DART_API_KEY를 등록하세요.")
    if not key and ask:
        print("OpenDART 인증키가 필요합니다. https://opendart.fss.or.kr 에서 무료로 신청하세요.")
        key = input("인증키 40자리를 붙여넣고 Enter: ").strip()
        if len(key) == 40:
            KEY_FILE.write_text(key, encoding="utf-8")
    if len(key) != 40:
        raise DartStop("인증키는 40자리여야 합니다. dart_key.txt를 확인하세요.")
    return key


class Dart:
    def __init__(self, key):
        self.key, self.s, self.last = key, requests.Session(), 0
        (CACHE / "dart").mkdir(parents=True, exist_ok=True)

    def _get(self, url, **params):
        for attempt in range(3):
            time.sleep(max(0, .12 - (time.time() - self.last)))   # 분당 요청 수 제한
            self.last = time.time()
            try:
                r = self.s.get(API + url, params={"crtfc_key": self.key, **params}, timeout=30)
                r.raise_for_status()
                return r
            except requests.RequestException as e:
                if attempt == 2:   # 오류 문구에 인증키가 섞이지 않도록 종류만 표시
                    raise ConnectionError(f"OpenDART 연결 실패 ({type(e).__name__})") from None
                time.sleep(2 * (attempt + 1))

    def call(self, name, corp, ttl=None, **params):
        f = CACHE / "dart" / ("_".join([name, corp, *map(str, params.values())]) + ".json")
        if f.exists():
            j = json.loads(f.read_text(encoding="utf-8"))
            limit = 3 if j["status"] == "013" else ttl      # '자료 없음'은 3일 뒤 다시 확인
            if limit is None or time.time() - f.stat().st_mtime < limit * 86400:
                return j
        j = self._get(name + ".json", corp_code=corp, **params).json()
        if j["status"] not in ("000", "013"):
            tip = {"020": "하루 요청 한도를 넘었습니다. 내일 다시 실행하면 받은 곳부터 이어집니다.",
                   "010": "등록되지 않은 인증키입니다.", "011": "사용할 수 없는 인증키입니다."}.get(j["status"], j.get("message", ""))
            raise DartStop(f"OpenDART 오류 {j['status']}: {tip}")
        f.write_text(json.dumps(j, ensure_ascii=False), encoding="utf-8")
        return j

    def corp_codes(self):
        f = CACHE / "corp_codes.json"
        if f.exists() and time.time() - f.stat().st_mtime < 14 * 86400:
            return json.loads(f.read_text(encoding="utf-8"))
        raw = self._get("corpCode.xml").content
        if raw[:2] != b"PK":
            raise DartStop("OpenDART 인증키를 확인하세요: " + re.sub(r"<[^>]+>", " ", raw.decode("utf-8", "replace"))[:200])
        z = zipfile.ZipFile(io.BytesIO(raw))
        out = {}
        for e in ET.fromstring(z.read(z.namelist()[0])).iter("list"):
            s = (e.findtext("stock_code") or "").strip()
            if s:
                out[s] = e.findtext("corp_code").strip()
        f.write_text(json.dumps(out), encoding="utf-8")
        return out

    def statements(self, corp, year, rep, fs=None):
        """연결 우선, 없으면 별도. (행 목록, 사용한 구분) — 섞어 쓰지 않도록 구분을 돌려준다."""
        for div in ([fs] if fs else ["CFS", "OFS"]):
            # 정정공시 반영을 위해 최근 보고서는 30일마다 갱신
            j = self.call("fnlttSinglAcntAll", corp, ttl=30 if year >= dt.date.today().year - 1 else None,
                          bsns_year=year, reprt_code=rep, fs_div=div)
            if j["status"] == "000":
                return j["list"], div
        return None, None


# ---------- 계정 읽기 ----------
def num(s):
    s = str(s if s is not None else "").replace(",", "").strip()
    if s in ("", "-"):
        return None
    try:
        return -float(s[1:-1]) if s.startswith("(") and s.endswith(")") else float(s)
    except ValueError:
        return None


_IS = ("IS", "CIS")
ACC = {  # 항목: (재무제표, 표준계정, 계정명 정규식)
    "rev": (_IS, ["ifrs-full_Revenue"], r"^(매출액|수익\(매출액\)|영업수익|매출|수익)$"),
    "op": (_IS, ["dart_OperatingIncomeLoss", "ifrs-full_ProfitLossFromOperatingActivities"], r"^영업(이익|손실|손익)(\(손실\)|\(이익\))?$"),
    "net": (_IS, ["ifrs-full_ProfitLossAttributableToOwnersOfParent"], r"^(?!.*포괄)(지배기업|지배주주).*(순이익|순손익|소유주지분|귀속).*$"),
    "net_all": (_IS, ["ifrs-full_ProfitLoss"], r"^(연결)?(당기|분기|반기)순(이익|손실|손익)(\(손실\)|\(이익\))?$"),
    "fincost": (_IS, ["ifrs-full_FinanceCosts"], r"^금융(비용|원가)$"),
    "int_is": (_IS, ["ifrs-full_InterestExpense"], r"^이자비용$"),
    "int_cf": (("CF",), ["ifrs-full_InterestPaidClassifiedAsOperatingActivities", "ifrs-full_InterestPaidClassifiedAsFinancingActivities"], r"^이자(의)?(지급|지급액)$"),
    "ocf": (("CF",), ["ifrs-full_CashFlowsFromUsedInOperatingActivities"], r"^영업활동(으로인한)?(순)?현금흐름$"),
    "ppe": (("CF",), ["ifrs-full_PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"], r"^유형자산의?취득$"),
    "intan": (("CF",), ["ifrs-full_PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities"], r"^무형자산의?취득$"),
    "assets_cur": (("BS",), ["ifrs-full_CurrentAssets"], r"^유동자산$"),
    "liab": (("BS",), ["ifrs-full_Liabilities"], r"^부채총계$"),
    "equity_total": (("BS",), ["ifrs-full_Equity"], r"^자본총계$"),
    "equity": (("BS",), ["ifrs-full_EquityAttributableToOwnersOfParent"], r"^지배기업.*(지분|자본).*$"),
    "nci": (("BS",), ["ifrs-full_NoncontrollingInterests"], r"^비지배지분$"),
    "hybrid": (("BS",), ["dart_HybridBond"], r"^신종자본증권$"),
    "paidin": (("BS",), ["ifrs-full_IssuedCapital"], r"^자본금$"),
    "cash0": (("BS",), ["ifrs-full_CashAndCashEquivalents"], r"^현금및현금성자산$"),
    "cash1": (("BS",), ["ifrs-full_ShorttermDepositsNotClassifiedAsCashEquivalents"], r"^단기금융상품$"),
    "assoc": (("BS",), ["ifrs-full_InvestmentAccountedForUsingEquityMethod",
                         "ifrs-full_InvestmentsInSubsidiariesJointVenturesAndAssociates"], r"^(관계|공동).*투자.*$"),
}
DEBT = re.compile(r"차입금|차입부채|이자부부채|이자발생부채|사채|유동성장기부채|리스부채")
DEBT_IDS = {"ifrs-full_" + x for x in ("ShorttermBorrowings", "LongtermBorrowings", "Borrowings", "CurrentPortionOfLongtermBorrowings", "BondsIssued",
            "CurrentBorrowingsAndCurrentPortionOfNoncurrentBorrowings", "NoncurrentPortionOfNoncurrentBorrowings", "NoncurrentPortionOfNoncurrentBondsIssued")}
NOT_DEBT = re.compile(r"자산|할인|발행차금|상환할증|미지급이자|선급이자|전환권대가|신주인수권대가")
FIN_DEBT = re.compile(r"^(유동|비유동|단기|장기)?(성)?금융부채$")     # 한국전력처럼 차입금·사채를 '금융부채'로 묶어 공시하는 회사
FIN_ARM = re.compile(r"금융업채권|금융업자산|보험계약부채|보험부채|투자계약부채|특별계정부채|예수부채|고객예수금|대출채권")


def extract(rows, field):
    """재무제표 행 -> 표준 항목. field: thstrm_amount(당기), frmtrm_amount(전기) 등"""
    def one(sj, ids, pat):
        rs = [r for r in rows if r.get("sj_div") in sj]
        for i in ids:
            for r in rs:
                if (r.get("account_id") or "").replace("ifrs_", "ifrs-full_") == i and num(r.get(field)) is not None:
                    return num(r[field])
        for r in rs:
            if re.match(pat, re.sub(r"\s", "", r.get("account_nm") or "")) and num(r.get(field)) is not None:
                return num(r[field])
        return None
    x = {k: one(*v) for k, v in ACC.items()}
    if x["equity_total"] is not None and x["equity"] is None:
        x["equity"] = x["equity_total"] - (x["nci"] or 0)
    if x["net"] is None:
        x["net"] = x["net_all"]
    it = next((x[k] for k in ("int_is", "int_cf", "fincost") if x[k] is not None), None)
    x["interest"] = None if it is None else abs(it)
    x["capex"] = abs(x["ppe"] or 0) + abs(x["intan"] or 0)
    x["cash"] = (x["cash0"] or 0) + (x["cash1"] or 0)
    loans, leases, fin_debt, arm, liabs = [], [], [], [], []
    for r in rows:
        nm, v = re.sub(r"\s", "", r.get("account_nm") or ""), num(r.get(field)) or 0
        if r.get("sj_div") != "BS" or v <= 0:
            continue
        aid = (r.get("account_id") or "").replace("ifrs_", "ifrs-full_")
        if (DEBT.search(nm) or aid in DEBT_IDS) and not NOT_DEBT.search(nm):
            (leases if "리스부채" in nm else loans).append((nm, v))
        elif FIN_DEBT.search(nm):
            fin_debt.append((nm, v))
        if FIN_ARM.search(nm):
            arm.append((nm, v))
        if "부채" in nm or "채무" in nm or "차입" in nm:
            liabs.append(nm)
    used = (loans or fin_debt) + leases
    debt = sum(v for _, v in used)
    x["debt"] = min(debt, x["liab"]) if x["liab"] else debt
    x["debt_accounts"] = [n for n, _ in used]          # 어떤 계정을 차입금으로 봤는지 기록
    x["finance_arm"] = sum(v for _, v in arm)
    x["liab_accounts"] = liabs if x["interest"] and not loans and not fin_debt else None   # 못 찾았을 때 원인 파악용
    x["interest_from"] = next((k for k in ("int_is", "int_cf", "fincost") if x[k] is not None), None)
    return x


def cumulative(rows, prev=False):
    """분기보고서 손익의 연초 이후 누적. 누적 칸이 비어 있으면(1분기 등) 당기 칸 사용."""
    out = {}
    fields = ("frmtrm_add_amount", "frmtrm_q_amount", "frmtrm_amount") if prev else ("thstrm_add_amount", "thstrm_amount")
    got = [extract(rows, f) for f in fields]
    for k in ("rev", "op", "net"):
        out[k] = next((g[k] for g in got if g[k] is not None), None)
    return out


def latest_periods(today):
    """오늘 볼 수 있는 최신 사업보고서 연도와, 그 이후 분기보고서 후보(최신순)"""
    year = today.year - 1 if (today.month, today.day) >= (4, 1) else today.year - 2
    qy = year + 1
    return year, [(qy, rep) for rep, m, d in QUARTERS if today >= dt.date(qy, m, d)]


def load_company(dart, corp, item, today, long=False):
    info = dart.call("company", corp, ttl=180)
    if info["status"] != "000":
        raise ValueError("기업개황 없음")
    if info.get("acc_mt") != "12":
        raise ValueError(f"12월 결산이 아님({info.get('acc_mt')}월)")
    ksic = (info.get("induty_code") or "").strip()
    year, quarters = latest_periods(today)
    rows, fs = dart.statements(corp, year, ANNUAL)
    if not rows:
        raise ValueError(f"{year}년 사업보고서 재무제표 없음")
    if {r.get("currency") or "KRW" for r in rows} != {"KRW"}:
        raise ValueError("원화 외 통화로 공시")
    annual = {}
    for back in range(0, 12 if long else 6, 3):
        rr = rows if back == 0 else dart.statements(corp, year - back, ANNUAL, fs)[0]
        if not rr:
            break
        for i, f in enumerate(("thstrm_amount", "frmtrm_amount", "bfefrmtrm_amount")):
            x = extract(rr, f)
            if x["net"] is not None and x["equity"] is not None:
                annual[year - back - i] = x
    # 중간에 빠진 연도가 있으면 그 이후만 사용
    keep, y = {}, year
    while y in annual:
        keep[y] = annual[y]; y -= 1
    latest, ttm, prev, basis, rep_used = keep.get(year), keep.get(year), keep.get(year - 1), f"{year}년 사업보고서", (year, ANNUAL)
    if latest is None:
        raise ValueError("재무제표 필수 항목을 읽지 못함")
    filed = lambda rr: (rr[0].get("rcept_no") or "")[:8] or None
    q_filed = None
    for qy, rep in quarters:
        q, _ = dart.statements(corp, qy, rep, fs)
        if not q:
            continue
        b = extract(q, "thstrm_amount")
        if b["equity"] is not None:
            latest = b
        rep_used, q_filed = (qy, rep), filed(q)
        basis = f"{qy}년 " + {"11014": "3분기", "11012": "반기", "11013": "1분기"}[rep] + "보고서"
        cur, before = cumulative(q), cumulative(q, prev=True)
        q0, _ = dart.statements(corp, qy - 1, rep, fs)
        before2 = cumulative(q0, prev=True) if q0 else {}
        add = lambda a, p, m: {k: a[k] + p[k] - m[k] if None not in (a.get(k), p.get(k), m.get(k)) else None for k in ("rev", "op", "net")}
        ttm = add(keep[year], cur, before)
        prev = add(keep[year - 1], before, before2) if year - 1 in keep else None
        break
    fin = ksic[:2] in ("64", "65", "66") and latest["assets_cur"] is None   # 유동 구분이 있으면 일반 지주회사
    # 유통주식수(자사주 제외, 우선주 포함). 보고서 이후 분할·증자는 현재 상장주식수로 보정
    shares = float(item["Stocks"])
    j = dart.call("stockTotqySttus", corp, bsns_year=rep_used[0], reprt_code=rep_used[1])
    if j["status"] == "000":
        rowsby = {re.sub(r"\s", "", r.get("se") or ""): r for r in j["list"]}
        cm = next((r for k, r in rowsby.items() if k.startswith(("보통", "의결권있는"))), None)
        pf = next((r for k, r in rowsby.items() if k.startswith(("우선", "의결권없는"))), None)
        if cm and num(cm.get("istc_totqy")) and num(cm.get("distb_stock_co")):
            ratio = min(num(cm["distb_stock_co"]) / num(cm["istc_totqy"]), 1)
            split = shares / num(cm["istc_totqy"])
            shares = shares * ratio + ((num(pf.get("distb_stock_co")) or 0) * split if pf else 0)
    payouts = []
    j = dart.call("alotMatter", corp, bsns_year=year, reprt_code=ANNUAL)
    if j["status"] == "000":
        for r in j["list"]:
            if "현금배당성향" in re.sub(r"\s", "", r.get("se") or ""):
                v = [num(r.get(k)) for k in ("thstrm", "frmtrm", "lwfr")]
                if any(x is not None for x in v):
                    payouts = [min(max(x, 0), 100) / 100 if x is not None else 0.0 for x in v]   # 빈칸(-)은 무배당
                    break
    return dict(code=item["Code"], name=item["Name"], market=item["Market"], ksic=ksic, industry=item.get("Sector") or KSIC.get(ksic[:3]) or KSIC.get(ksic[:2]) or f"업종 {ksic[:3]}",
                is_fin=fin, holding=ksic.startswith("64992") and not fin, annual=keep, latest=latest, ttm=ttm, ttm_prev=prev,
                shares=shares, payouts=payouts, basis=f"{basis}, {'연결' if fs == 'CFS' else '별도'}",
                filed=dict(annual=filed(rows), latest=q_filed or filed(rows)))


# ---------- 주가·목록 ----------
def fdr():
    import FinanceDataReader
    return FinanceDataReader


def listing(top):
    df = fdr().StockListing("KRX")
    df = pd.DataFrame(df)
    df = df[df["Market"].astype(str).str.startswith(("KOSPI", "KOSDAQ"))].copy()
    df["Market"] = df["Market"].astype(str).str[:6].str.strip()   # KOSDAQ GLOBAL -> KOSDAQ
    df = df[df["Code"].astype(str).str.endswith("0") & ~df["Name"].astype(str).str.contains("스팩|리츠")]   # 우선주·스팩·리츠 제외
    df = df[pd.to_numeric(df["Volume"], errors="coerce") > 0].sort_values("Marcap", ascending=False).head(top)
    try:
        d = pd.DataFrame(fdr().StockListing("KRX-DESC"))
        df["Sector"] = df["Code"].map(d.drop_duplicates("Code").set_index("Code")["Sector"].dropna())
        df["Sector"] = df["Sector"].astype(object).where(df["Sector"].notna(), None)
    except Exception:
        df["Sector"] = None
    return df[["Code", "Name", "Market", "Stocks", "Marcap", "Sector"]].to_dict("records")


def admin_codes():
    try:
        return set(fdr().StockListing("KRX-ADMIN")["Symbol"].astype(str).str.zfill(6))
    except Exception:
        print("  ! 관리종목 목록을 받지 못했습니다. 후보는 관리종목 여부를 따로 확인하세요.")
        return set()


def price(code, start):
    f = CACHE / "price" / f"{code}_{start:%Y}_{dt.date.today()}.pkl"
    f.parent.mkdir(parents=True, exist_ok=True)
    if f.exists() and time.time() - f.stat().st_mtime < 2 * 3600:   # 새벽에 받은 주가를 그날 저녁에 다시 쓰지 않도록
        return pickle.loads(f.read_bytes())
    df = fdr().DataReader(code, start.isoformat())
    if df is None or len(df) == 0:
        raise ValueError("주가 없음")
    df = df[["Close", "Volume"]].astype(float)
    df = df[df["Close"] > 0]
    for old in f.parent.glob(f"{code}_{start:%Y}_*.pkl"):
        old.unlink()
    f.write_bytes(pickle.dumps(df))
    return df


def risk_free():
    try:
        s = fdr().DataReader("KR10YT=RR", (dt.date.today() - dt.timedelta(days=30)).isoformat())["Close"].dropna()
        x = float(s.iloc[-1]) / 100
        if 0 < x < .15:
            return x, f"국고채 10년 {x:.2%} ({s.index[-1]:%Y-%m-%d})"
    except Exception:
        pass
    return C.RF_FALLBACK, f"기본값 {C.RF_FALLBACK:.2%} (자동 조회 실패)"


def load_all(top, long=False):
    today = dt.date.today()
    dart = Dart(get_key())
    codes = dart.corp_codes()
    items, adm = listing(top), admin_codes()
    start = today - dt.timedelta(days=365 * (12 if long else 3))
    cos, prices, errors, stop = [], {}, [], None
    for n, it in enumerate(items, 1):
        print(f"\r  자료 수집 {n}/{len(items)}  {it['Name'][:12]:<14}", end="", flush=True)
        try:
            if it["Code"] not in codes:
                raise ValueError("DART 고유번호 없음")
            co = load_company(dart, codes[it["Code"]], it, today, long)
            co["admin"] = it["Code"] in adm
            prices[it["Code"]] = price(it["Code"], start)
            cos.append(co)
        except DartStop as e:
            stop = str(e); break
        except Exception as e:
            errors.append(dict(code=it["Code"], name=it["Name"], why=str(e)[:120]))
    print()
    if stop:
        raise DartStop(stop + f" (이번까지 {len(cos)}개 수집)")
    idx = {}
    for m, s in (("KOSPI", "KS11"), ("KOSDAQ", "KQ11")):
        try:
            x = fdr().DataReader(s, start.isoformat())
            if len(x):
                idx[m] = x["Close"].astype(float)
        except Exception:
            pass
        if m not in idx:
            print(f"  ! {m} 지수를 받지 못해 해당 종목은 베타 1로 계산합니다.")
    return cos, prices, idx, errors, items
