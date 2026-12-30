"""ValueGap 알고리즘 기준값. 검증 전의 초기값이며, 여기서만 바꾸면 전체에 적용됩니다.
과거 수익률을 높이려고 조정하지 않습니다. 바꿀 때는 VERSION도 올리고 `python valuegap.py version`을 실행하세요."""
VERSION = "2.2.1"

# --- 대상 ---
TARGET_KOSPI = 100        # 후보로 평가할 코스피 시가총액 상위 기업 수 (비교 기업은 수집한 전체에서 고름)

# --- 할인율 ---
RF_FALLBACK = 0.0365      # 국고채 10년 금리를 자동으로 못 받았을 때 (2026-12-24 약 3.64%)
EQUITY_PREMIUM = 0.06     # 시장 위험프리미엄
R_MIN = 0.085             # 요구수익률 하한 (상한 없음)
R_WARN = 0.14             # 이보다 높으면 고위험 경고
G_LONG = 0.02             # 장기 성장률
TAX = 0.24                # 법인세율 가정(지방세 포함, 단순화)
DEBT_SPREAD = 0.015       # 차입금리 하한 = 무위험금리 + 이 값

# --- 정상화 이익 ---
YEARS_NORMAL, YEARS_CYCLICAL = 3, 5   # 중앙값을 구할 연수 (일반 / 경기민감)
NORMAL_METHOD = "median"  # median 또는 mean
TTM_WEIGHT, TTM_WEIGHT_CYCLICAL = 0.5, 0.3   # 최근 1년 이익 반영 비중 (일반 / 경기민감)
TTM_CAP = 1.5             # 최근 1년 이익은 중앙값의 1.5배까지만 인정 (일회성 이익 방지)
CYCLICAL_KSIC = ("05","06","07","08","19","201","202","203","205","24","261","262","301","303","311",
                 "41","42","50","51")  # 광업·정유·화학·철강·반도체·디스플레이·자동차·조선·건설·해운·항공

# --- 동종 기업 ---
MIN_PEERS = 4             # 자신 제외. 부족하면 업종 3자리 -> 2자리 -> 상대가치 제외

# --- 적정가 ---
OUTLIER_LOW, OUTLIER_HIGH = 0.5, 2.0  # 중앙값의 2배 초과는 2배로 제한, 0.5배 미만은 원본 유지. 둘 다 신뢰도 0.5
OUTLIER_ADJUST = True
CONF_FEW_PEERS, CONF_OUTLIER, CONF_TERMINAL, CONF_NCI = 0.85, 0.5, 0.7, 0.85   # 신뢰도 계수
NCI_LARGE = 0.10          # 비지배지분이 자본의 이 비율을 넘으면 추정 오차가 커 신뢰도 하향
TERMINAL_WARN = 0.80      # DCF에서 5년 이후 가치 비중 경고 기준
MIN_METHODS, MIN_METHODS_FIN = 3, 2
DDM_MIN_PAYOUT = 0.60     # 배당할인은 이익 대부분을 배당하는 기업에만
RIM_YEARS = 10            # 높은 ROE가 요구수익률까지 내려오는 기간
LOW_ROE_RECOVERS = False  # 낮은 ROE도 회복한다고 볼지
TERMINAL_ROIC = "min"     # min: min(정상화 ROIC, WACC), keep: 정상화 ROIC 유지
ROIC_CAP = 0.50           # 투하자본이 아주 작은 기업의 ROIC 상한
ASSOC_WARN = 0.30         # 관계기업 투자 / 자기자본 경고 기준
SCENARIO = dict(r=0.01, profit=0.10, multiple=0.10)   # 비관·낙관 변화 폭

# --- 불확실성 (비중 합계 1) ---
U_WEIGHTS = {"방법 간 차이": .30, "시나리오 범위": .25, "평가 방법 수": .15, "주가 변동성": .15, "자료 충족": .15}

# --- 자료 점검 ---
MAX_IMPLIED_RATE = 0.15   # 이자 / 차입금이 이보다 높으면 차입금을 덜 읽은 것으로 의심
HIDDEN_DEBT = 0.05        # 이자로 추정한 누락 차입금이 시가총액의 이 비율을 넘으면 '자료 확인 필요'
FINANCE_ARM = 0.10        # 금융업 채권·보험부채가 부채총계의 이 비율을 넘으면 금융 자회사 보유 기업
FINANCE_ARM_CODES = ["005380", "000880"]   # 자동 판별과 별개로 항상 적용: 현대차(현대캐피탈·현대카드), 한화(한화생명)

# --- 후보 선정 ---
REQUIRED_UPSIDE = {"낮음": 0.20, "보통": 0.30, "높음": 0.40}  # 불확실할수록 더 싸야 통과
REVIEW_UPSIDE = 1.00      # 이 이상이면 후보가 아니라 '재확인 필요'
MIN_HEALTH = 60
TURNAROUND_LOSS_YEARS = 2 # 최근 3년 중 이만큼 적자였다가 최근 1년 흑자면 관찰 목록
MAX_DEBT_RATIO, MAX_NETDEBT_OP = 3.0, 6.0             # 둘 다 넘으면 탈락
MIN_TRADED_VALUE = 1e9    # 최근 20일 평균 거래대금 하한(원)

# --- 종합 점수 ---
# 이익 전망 자료를 확보하기 전까지 성장성은 점수에 넣지 않고, 원안의 가치 50 : 건전성 20을 100으로 환산
SCORE_VALUE, SCORE_HEALTH, PENALTY = 0.70, 0.30, 0.10

# --- 흐름 (점수에 넣지 않고 표시만) ---
MA_DAYS, MA_SLOPE_DAYS = 120, 20
EARNINGS_BAND = 0.05

# --- 백테스트 ---
BT_COST = 0.005           # 1년 1회 교체 왕복 비용 가정
BT_MAX_STOCKS = 10
BT_MONTHS = (1, 4, 7, 10) # 연 1회 교체, 시작 월만 바꿔 비교

# --- 민감도 분석: 한 번에 하나만 바꿔 비교 ---
VARIANTS = {
    "이익: 평균 기반": dict(NORMAL_METHOD="mean"),
    "요구수익률 하한 7%": dict(R_MIN=0.07),
    "ROE 수렴 5년": dict(RIM_YEARS=5),
    "ROE 수렴 15년": dict(RIM_YEARS=15),
    "낮은 ROE도 회복": dict(LOW_ROE_RECOVERS=True),
    "영구 ROIC 유지": dict(TERMINAL_ROIC="keep"),
    "이상치 원본 유지": dict(OUTLIER_ADJUST=False),
    "안전마진 20% 고정": dict(REQUIRED_UPSIDE={"낮음": 0.20, "보통": 0.20, "높음": 0.20}),
}
VARIANTS["위 완화를 모두 적용"] = dict(NORMAL_METHOD="mean", R_MIN=0.07, RIM_YEARS=15, LOW_ROE_RECOVERS=True, TERMINAL_ROIC="keep",
                                OUTLIER_ADJUST=False, REQUIRED_UPSIDE={"낮음": 0.20, "보통": 0.20, "높음": 0.20})


def snapshot():
    """기록용 기준값 전체"""
    return {k: v for k, v in globals().items() if k.isupper()}
