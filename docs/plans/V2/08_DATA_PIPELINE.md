# 08_DATA_PIPELINE.md

# Data Pipeline Coding Guide

## 1. 문서 목적

본 문서는 자동매매 시스템의 데이터 파이프라인을 구현하기 위한 개발 가이드다.

Data Pipeline은 다음 역할만 담당한다.

```text
외부 데이터 소스
      ↓
수집
      ↓
정규화
      ↓
검증
      ↓
저장
      ↓
Backtest / Strategy / Analysis
```

Data Pipeline은 다음을 수행하지 않는다.

* 매수/매도 판단
* 종목 선정
* 전략 신호 생성
* 포트폴리오 관리
* 리스크 판단
* 백테스트 실행
* 수익률 계산

---

# 2. 설계 원칙

## 2.1 데이터 파이프라인은 수동적이어야 한다

데이터 파이프라인은 데이터를 제공할 뿐, 데이터의 의미를 해석하지 않는다.

```python
# 허용
bars = data_pipeline.get_bars(
    symbol="005930",
    start_date="2023-01-01",
    end_date="2024-12-31"
)

# 금지
if data_pipeline.is_good_entry(symbol):
    buy()
```

---

## 2.2 원본 데이터는 절대 수정하지 않는다

외부에서 수집한 원본 데이터는 Raw Layer에 그대로 보존한다.

```text
Raw Data
   ↓
Normalized Data
   ↓
Validated Data
```

원본 데이터를 직접 덮어쓰지 않는다.

잘못된 데이터가 발견된 경우:

```text
❌ 원본 수정
✅ 원본 보존 + 검증 상태 기록
```

---

## 2.3 Look-Ahead Bias를 방지한다

백테스트에서 사용할 수 있는 데이터는 해당 시점까지 공개된 데이터뿐이다.

예:

```text
2024-01-10 거래 판단
        ↓
사용 가능
2024-01-09 종가
2024-01-10 시가

사용 금지
2024-01-10 종가
2024-01-10 고가
2024-01-10 저가
```

단, 실제 체결 모델이 당일 종가 기준이라면 해당 종가를 사용하는 것은 전략 실행 시점과 일치해야 한다.

Data Pipeline은 다음을 제공해야 한다.

```python
get_bars_until(
    symbol,
    timestamp
)
```

이 메서드는 반드시 timestamp 이전 데이터만 반환해야 한다.

---

# 3. 전체 아키텍처

```text
┌────────────────────────────────────────────┐
│              External Data Sources          │
│                                            │
│  KRX / Exchange / API / CSV / Parquet      │
└─────────────────────┬──────────────────────┘
                      │
                      ▼
┌────────────────────────────────────────────┐
│              Data Collector                 │
│                                            │
│  - Download                               │
│  - Retry                                  │
│  - Rate Limit                             │
│  - Raw Storage                            │
└─────────────────────┬──────────────────────┘
                      │
                      ▼
┌────────────────────────────────────────────┐
│              Normalizer                    │
│                                            │
│  - Column Mapping                          │
│  - Type Conversion                         │
│  - Date Normalization                      │
│  - Symbol Normalization                    │
└─────────────────────┬──────────────────────┘
                      │
                      ▼
┌────────────────────────────────────────────┐
│              Validator                      │
│                                            │
│  - OHLC Validation                         │
│  - Duplicate Detection                     │
│  - Missing Data                            │
│  - Gap Detection                            │
│  - Corporate Action Check                  │
└─────────────────────┬──────────────────────┘
                      │
                      ▼
┌────────────────────────────────────────────┐
│              Data Store                     │
│                                            │
│  Raw / Clean / Validated                   │
└─────────────────────┬──────────────────────┘
                      │
          ┌───────────┼───────────┐
          ▼           ▼           ▼
      Backtest    Strategy    Analysis
```

---

# 4. 데이터 계층

## 4.1 Raw Layer

외부 소스에서 받은 원본 데이터를 저장한다.

```text
data/
└── raw/
    └── krx/
        └── 005930/
            └── 2024/
                └── 2024-01.parquet
```

Raw 데이터는 가능한 한 원본 필드를 유지한다.

예:

```text
date
open
high
low
close
volume
source
downloaded_at
```

---

## 4.2 Normalized Layer

소스마다 다른 형식을 통일한다.

```text
date        datetime
symbol      str
open        float
high        float
low         float
close       float
volume      float
```

표준 OHLCV Schema:

```python
class OHLCV:
    timestamp: datetime
    symbol: str

    open: float
    high: float
    low: float
    close: float
    volume: float
```

---

## 4.3 Validated Layer

검증을 통과한 데이터만 백테스트와 전략 엔진에 제공한다.

```text
Raw
 ↓
Normalize
 ↓
Validate
 ↓
Validated
```

검증 실패 데이터는 삭제하지 않는다.

```text
validated = False
validation_errors = [...]
```

---

# 5. 표준 데이터 모델

## 5.1 Bar

```python
@dataclass(frozen=True)
class Bar:
    symbol: str
    timestamp: datetime

    open: float
    high: float
    low: float
    close: float
    volume: float
```

---

## 5.2 Data Quality

```python
@dataclass
class DataQuality:
    symbol: str
    start_date: datetime
    end_date: datetime

    total_rows: int
    valid_rows: int
    invalid_rows: int

    missing_dates: list[datetime]
    duplicate_dates: list[datetime]
    invalid_ohlc_rows: list[datetime]
```

---

# 6. Data Collector

## 6.1 책임

Collector는 다음만 담당한다.

* API 호출
* 데이터 다운로드
* 재시도
* Rate Limit 처리
* Raw 데이터 저장
* 수집 로그 기록

---

## 6.2 Collector Interface

```python
class DataCollector(Protocol):

    def fetch(
        self,
        symbol: str,
        start_date: date,
        end_date: date,
    ) -> list[dict]:
        ...
```

---

## 6.3 Retry Policy

네트워크 오류가 발생할 경우 재시도한다.

```text
1회 실패 → 1초 대기
2회 실패 → 2초 대기
3회 실패 → 4초 대기
4회 실패 → 실패 처리
```

재시도 대상:

* Timeout
* Connection Error
* HTTP 429
* 일시적 API 오류

재시도하면 안 되는 경우:

* 잘못된 인증
* 잘못된 심볼
* 잘못된 요청 파라미터

---

# 7. Rate Limit

API 호출 제한을 반드시 준수한다.

```python
class RateLimiter:

    def wait(self) -> None:
        ...
```

Collector는 직접 sleep을 구현하지 않는다.

```python
class ExchangeCollector:

    def fetch(self, ...):
        self.rate_limiter.wait()
        return self.client.request(...)
```

---

# 8. Data Normalizer

## 8.1 책임

Normalizer는 소스별 데이터를 공통 형식으로 변환한다.

```text
KRX API
    ↓
KRX Adapter
    ↓
Normalized Bar

CSV
    ↓
CSV Adapter
    ↓
Normalized Bar
```

---

## 8.2 Symbol Normalization

종목코드는 항상 문자열로 처리한다.

```text
005930
000660
035420
```

다음과 같이 처리하면 안 된다.

```python
int("005930")
```

결과:

```text
5930
```

반드시:

```python
symbol = str(symbol).zfill(6)
```

---

# 9. OHLCV 검증

## 9.1 기본 규칙

정상적인 OHLC 데이터는 다음 조건을 만족해야 한다.

```text
High >= Open
High >= Close
High >= Low

Low <= Open
Low <= Close
Low <= High
```

검증:

```python
def validate_ohlc(bar: Bar) -> bool:
    return (
        bar.high >= bar.open
        and bar.high >= bar.close
        and bar.high >= bar.low
        and bar.low <= bar.open
        and bar.low <= bar.close
    )
```

---

## 9.2 음수 데이터

다음은 무조건 오류다.

```text
open <= 0
high <= 0
low <= 0
close <= 0
volume < 0
```

---

# 10. 중복 데이터

동일한 종목과 날짜는 하나만 존재해야 한다.

```text
(symbol, timestamp)
```

이 조합은 Unique해야 한다.

중복 발생 시:

```text
1. source가 동일하면 최신 수집 데이터 사용
2. source가 다르면 충돌 기록
3. 자동으로 임의 선택하지 않음
```

---

# 11. 거래일 검증

한국 주식시장의 휴장일을 고려한다.

```text
월요일
화요일
수요일
목요일
금요일
```

모든 날짜가 존재해야 한다고 가정하지 않는다.

예:

```text
2024-02-08
2024-02-13
```

2024-02-09 ~ 2024-02-12가 없다고 해서 반드시 데이터 누락은 아니다.

---

# 12. Gap Detection

거래일 기준으로 예상되는 데이터가 없는 경우 Gap으로 기록한다.

```python
@dataclass
class DataGap:
    symbol: str
    expected_date: date
    previous_date: date
    next_date: date
```

Gap은 다음과 같이 분류한다.

```text
EXPECTED_HOLIDAY
MISSING_DATA
TRADING_SUSPENSION
UNKNOWN
```

---

# 13. Corporate Action

주식 데이터는 액면분할, 병합, 배당 등으로 가격이 변경될 수 있다.

Data Pipeline은 조정 데이터를 명확하게 구분해야 한다.

```text
raw_close
adjusted_close
```

가능하면:

```text
Raw Price
Adjusted Price
```

를 모두 보존한다.

---

# 14. Backtest용 데이터 제공

Backtest Engine은 Data Pipeline을 통해서만 데이터를 가져온다.

```python
bars = data_pipeline.load(
    symbols=symbols,
    start_date=start_date,
    end_date=end_date,
)
```

Backtest Engine이 직접 API를 호출하면 안 된다.

```text
❌ Backtest → KRX API
❌ Strategy → KRX API

✅ Data Pipeline → KRX API
✅ Backtest → Data Pipeline
✅ Strategy → Market Snapshot
```

---

# 15. Time-Series API

## 15.1 전체 데이터

```python
load_bars(
    symbol: str,
    start: date,
    end: date,
) -> list[Bar]
```

---

## 15.2 특정 시점 이전 데이터

```python
load_until(
    symbol: str,
    timestamp: datetime,
) -> list[Bar]
```

이 메서드는 Look-Ahead Bias 방지에 중요하다.

---

## 15.3 마지막 N개 데이터

```python
load_recent(
    symbol: str,
    timestamp: datetime,
    count: int,
) -> list[Bar]
```

예:

```python
bars = load_recent(
    symbol="005930",
    timestamp=current_time,
    count=50,
)
```

---

# 16. Data Snapshot

전략 엔진에는 원본 DataFrame을 직접 전달하지 않는다.

```python
@dataclass(frozen=True)
class MarketSnapshot:
    timestamp: datetime
    symbol: str

    bars: tuple[Bar, ...]

    current_price: float
    previous_close: float
```

Strategy는 Snapshot을 기반으로만 판단한다.

```text
Data Pipeline
      ↓
Market Snapshot
      ↓
Strategy Engine
```

---

# 17. Indicator 계산 분리

지표 계산은 Data Pipeline의 책임이 아니다.

```text
Data Pipeline
    ↓
OHLCV
    ↓
Feature Calculator
    ↓
Features
    ↓
Strategy
```

예:

```python
bars = data_pipeline.load_recent(...)

features = feature_calculator.calculate(bars)

signal = strategy.evaluate(
    snapshot=snapshot,
    features=features,
)
```

Data Pipeline이 다음을 수행하면 안 된다.

```python
❌ calculate_cci()
❌ calculate_rsi()
❌ calculate_signal()
❌ detect_regime()
```

이 기능은 별도의 Feature/Strategy 계층에서 처리한다.

---

# 18. 데이터 캐싱

동일한 데이터를 반복 요청하지 않는다.

```text
Request
   ↓
Cache Hit?
   ├── Yes → Return
   └── No
         ↓
      Fetch
         ↓
      Store
```

캐시 키:

```text
source
symbol
start_date
end_date
timeframe
```

예:

```text
krx:005930:2023-01-01:2024-12-31:1d
```

---

# 19. 데이터 버전 관리

백테스트 결과를 재현할 수 있어야 한다.

모든 데이터셋에는 버전을 기록한다.

```text
dataset_version
source
downloaded_at
data_hash
```

예:

```json
{
  "dataset_version": "krx-2026-07-21-v1",
  "source": "KRX",
  "downloaded_at": "2026-07-21T12:00:00",
  "data_hash": "sha256:..."
}
```

동일한 전략을 다시 실행할 때:

```text
Strategy Version
+
Data Version
+
Cost Model Version
=
Reproducible Backtest
```

---

# 20. Data Quality Report

수집이 완료되면 품질 리포트를 생성한다.

```text
DATA QUALITY REPORT
===================

Symbol: 005930
Period: 2023-01-01 ~ 2024-12-31

Rows:
  Expected: 490
  Actual:   490

Duplicates: 0
Invalid OHLC: 0
Missing Data: 0

Status: PASS
```

---

# 21. 실패 처리

데이터 품질에 문제가 있으면 백테스트를 자동으로 실행하지 않는다.

```text
Data Validation
      ↓
   FAILED
      ↓
STOP
```

다음은 즉시 중단 대상이다.

* 중복 데이터
* OHLC 오류
* 심각한 데이터 누락
* 날짜 순서 오류
* 가격 0 또는 음수
* 거래량 오류

---

# 22. 테스트 전략

## 22.1 Unit Test

필수 테스트:

```text
test_symbol_normalization
test_ohlc_validation
test_negative_price_rejection
test_duplicate_detection
test_date_sorting
test_gap_detection
test_load_until_no_lookahead
```

---

## 22.2 Look-Ahead Test

가장 중요한 테스트다.

```python
bars = load_until(
    symbol="005930",
    timestamp="2024-01-10"
)

assert all(
    bar.timestamp <= timestamp
    for bar in bars
)
```

---

## 22.3 Determinism Test

동일한 데이터에 대해 항상 동일한 결과를 반환해야 한다.

```python
result_1 = load_data(...)
result_2 = load_data(...)

assert result_1 == result_2
```

---

# 23. 권장 디렉터리 구조

```text
src/
└── data/
    ├── __init__.py
    │
    ├── models.py
    │
    ├── collectors/
    │   ├── base.py
    │   ├── krx.py
    │   └── csv.py
    │
    ├── normalizers/
    │   └── ohlcv.py
    │
    ├── validators/
    │   ├── ohlcv.py
    │   ├── duplicates.py
    │   └── gaps.py
    │
    ├── storage/
    │   ├── raw_store.py
    │   ├── bar_store.py
    │   └── cache.py
    │
    └── pipeline.py
```

---

# 24. 구현 순서

AI Agent는 다음 순서로 구현한다.

## Step 1

데이터 모델 구현

```text
Bar
DataQuality
DataGap
```

---

## Step 2

OHLCV Validator 구현

```text
가격 범위
음수 가격
거래량
```

---

## Step 3

Symbol Normalizer 구현

```text
005930
000660
035420
```

---

## Step 4

In-Memory Data Store 구현

초기에는 DB를 사용하지 않는다.

```python
class InMemoryBarStore:
    ...
```

---

## Step 5

CSV/Parquet Loader 구현

테스트용 데이터 로더를 먼저 구현한다.

---

## Step 6

KRX Collector 연결

외부 API를 연결한다.

---

## Step 7

Raw Storage 구현

원본 데이터를 저장한다.

---

## Step 8

Validation Pipeline 구현

```text
Fetch
 ↓
Normalize
 ↓
Validate
 ↓
Store
```

---

## Step 9

Look-Ahead 방지 API 구현

```python
load_until()
load_recent()
```

---

## Step 10

전체 테스트 실행

```text
pytest
```

모든 테스트 통과 후에만 Backtest Engine과 연결한다.

---

# 25. AI Agent 구현 규칙

AI Agent는 다음 규칙을 반드시 준수한다.

### Rule 1

Data Pipeline에 전략 로직을 추가하지 않는다.

```text
❌ if cci < -100:
       return BUY
```

---

### Rule 2

Data Pipeline에 포트폴리오 로직을 추가하지 않는다.

```text
❌ calculate_position_size()
```

---

### Rule 3

Data Pipeline에 리스크 로직을 추가하지 않는다.

```text
❌ calculate_stop_loss()
```

---

### Rule 4

데이터를 조용히 수정하지 않는다.

```text
❌ 잘못된 가격 자동 보정
```

대신:

```text
Validation Error
```

를 기록한다.

---

### Rule 5

모든 데이터는 재현 가능해야 한다.

```text
Data Version
+
Source
+
Hash
```

를 기록한다.

---

# 26. 완료 조건

Data Pipeline은 다음 조건을 모두 만족해야 완료로 판정한다.

```text
[ ] 표준 Bar 모델 구현
[ ] Symbol 정규화
[ ] OHLC 검증
[ ] 중복 검출
[ ] Gap 검출
[ ] Raw 데이터 보존
[ ] Normalized 데이터 생성
[ ] Validated 데이터 생성
[ ] load_until() 구현
[ ] Look-Ahead 테스트 통과
[ ] Determinism 테스트 통과
[ ] 데이터 버전 기록
[ ] Data Quality Report 생성
[ ] 모든 테스트 통과
```

---

# 27. 최종 구조

```text
┌───────────────────────┐
│   External Sources    │
└───────────┬───────────┘
            ▼
┌───────────────────────┐
│      Collector        │
└───────────┬───────────┘
            ▼
┌───────────────────────┐
│      Raw Storage       │
└───────────┬───────────┘
            ▼
┌───────────────────────┐
│      Normalizer        │
└───────────┬───────────┘
            ▼
┌───────────────────────┐
│      Validator         │
└───────────┬───────────┘
            ▼
┌───────────────────────┐
│   Validated Data       │
└───────────┬───────────┘
            ▼
┌───────────────────────┐
│   Market Snapshot      │
└───────────┬───────────┘
            ▼
┌───────────────────────┐
│ Strategy / Backtest    │
└───────────────────────┘
```

**핵심 원칙:**

> Data Pipeline은 데이터를 제공한다.
> Strategy는 판단한다.
> Backtest는 시간을 재생한다.
> Execution Simulator는 체결을 시뮬레이션한다.
> Portfolio Manager는 자산을 관리한다.
> Risk Manager는 위험을 제한한다.

각 계층의 책임을 섞지 않는 것이 전체 시스템의 안정성과 검증 가능성을 결정한다.
