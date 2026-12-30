# ValueGap: 저평가 후보 발굴 프로그램

국내 상장사의 재무제표와 주가로 적정가를 계산하고, 더 분석할 만한 저평가 후보와 탈락 이유를 보여줍니다.
후보는 매수 추천이 아닙니다.

## 시작하기

1. Python 3.10 이상을 설치합니다. (python.org, 설치할 때 "Add Python to PATH" 체크)
2. https://opendart.fss.or.kr 에서 인증키를 무료로 신청합니다.
3. Windows는 `run.bat`을 더블클릭합니다. Mac은 터미널에서 아래처럼 실행합니다.

```
python3 -m pip install -r requirements.txt
python3 valuegap.py demo       # 가상 데이터로 화면 확인 (인증키 필요 없음)
python3 valuegap.py check      # 삼성전자로 연결과 숫자 확인
python3 valuegap.py run        # 상위 300개 자료로 코스피 상위 100개 평가
python3 valuegap.py backtest   # 예비 백테스트
```

**`check`를 먼저 실행해 삼성전자 숫자가 실제 공시와 맞는지 확인하세요.**
범위는 `run --top 500`처럼 바꿉니다. 결과는 `output` 폴더에 HTML과 CSV로 저장됩니다.
인증키는 이 폴더의 `dart_key.txt`에 저장됩니다. 다른 사람에게 폴더를 줄 때는 이 파일을 지우세요.

## 웹사이트로 쓰기 (설치 없이 GitHub에서 매일 자동 실행)

1. GitHub에서 Public 저장소를 만들고 이 폴더 안의 파일을 올립니다. `dart_key.txt`는 절대 올리지 마세요.
2. Settings > Secrets and variables > Actions > New repository secret: 이름 `DART_API_KEY`, 값은 인증키
3. Settings > Pages > Source를 `GitHub Actions`로 변경
4. 자동 실행 파일은 `.github/workflows/daily.yml`에 이미 들어 있습니다.
5. Actions > ValueGap > Run workflow. 이후 평일 저녁 7시 17분쯤 자동 실행

사이트 주소를 아는 사람은 누구나 결과를 볼 수 있습니다. 인증키는 사이트에 나오지 않습니다.

## 알고리즘 V2.2.1

계산식과 원안에서 바꾼 이유는 [ALGORITHM.md](ALGORITHM.md)에, 기준값은 `config.py`에 있습니다.
백테스트는 Actions > 백테스트 > Run workflow로 실행하고, 결과는 실행 화면의 Summary에 나옵니다.

## 알아둘 한계

- 기준값과 점수 비중은 검증 전의 초기값입니다.
- 12월 결산, 원화 공시 기업만 다룹니다. 우선주, 스팩, 리츠는 제외합니다.
- 감가상각비는 재무제표 본문에 없는 회사가 많아 EV/EBITDA 대신 EV/영업이익을 씁니다.
- 지주회사는 자회사별 가치를 계산하지 못해 후보에서 빼고 참고값만 보여줍니다.
- 금융주의 자본적정성(CET1, K-ICS 등)은 자동으로 확인하지 못합니다.
- 우선주는 보통주와 같은 가치로 계산합니다.
- 관리종목 목록을 받지 못하면 실행 화면에 경고가 나오며, 이때는 직접 확인해야 합니다.
- 백테스트는 편향이 남은 예비 실험입니다. 알고리즘 확정에 쓰지 마세요.

## 일별 기록

자동 실행 결과는 저장소의 `data` 브랜치에 날짜별로 쌓입니다. 이 브랜치를 지우면 전진 검증을 할 수 없으니 지우지 마세요.
기준값을 바꿀 때는 `config.py`의 `VERSION`도 올리고 `python valuegap.py version`을 실행합니다.

## 파일

`engine.py` 계산식 · `config.py` 기준값 · `data.py` 자료 수집 · `diagnose.py` 규칙·가정 영향 · `store.py` 기록과 전진 검증 · `backtest.py` 예비 백테스트 · `template.html` 결과 화면 · `test_valuegap.py` 점검
