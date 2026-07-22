# Data Layer Coding Guide

**Project:** New Trading Strategy Engine
**Module:** Data Layer
**Version:** v1.0
**Implementation Order:** 1 / 6

---

## 1. 목적

Data Layer는 시장 데이터를 안정적으로 제공하는 모듈이다.

Data Layer의 책임은 다음으로 제한한다.

```text
외부 데이터
    ↓
수집
    ↓
정규화
    ↓
검증
    ↓
표준 데이터 구조
```

Data Layer는 다음을 하지 않는다.

* 매수 판단
* 매도 판단
* 전략 판단
* 포트폴리오 관리
* 주문 생성
* 수수료 계산
* 백테스트 실행

---

# 2. 핵심 설계 원칙

## 2.1 데이터와 전략을 완전히 분리한다

잘못된 구조:

```python
data_loader.py

if rsi < 30:
    return BUY
```

허용되지 않는다.

올바른 구조:

```text
Data Loader
    ↓
Market Data
    ↓
Feature Calculator
    ↓
Strategy
```

Data Layer는 오직 데이터를 반환한다.

---

# 3. 표준 OHLCV 데이터 구조

모든 시장 데이터는 다음 구조를 사용한다.

```text
timestamp
symbol
open
high
low
close
volume
```

권장 DataFrame 구조:

```text
index:
    timestamp

columns:
    symbol
    open
    high
    low
    close
    volume
```

---

## 3.1 데이터 타입

권장 타입:

```text
timestamp → datetime64[ns]
symbol    → string
open      → float64
high      → float64
low       → float64
close     → float64
volume    → float64
```

가격과 거래량은 정수로 저장하지 않는다.

---

# 4. 데이터 불변 조건

모든 OHLCV 데이터는 다음 조건을 만족해야 한다.

```text
high >= max(open, close)
low  <= min(open, close)
high >= low
volume >= 0
```

위반 시 데이터 오류로 처리한다.

예:

```text
open  = 100
high  = 90
close = 95
```

잘못된 데이터이다.

---

# 5. 시간축 규칙

## 5.1 시간순 정렬

데이터는 항상 오름차순이어야 한다.

```text
2023-01-01
2023-01-02
2023-01-03
```

내림차순 데이터는 내부에서 정렬한다.

---

## 5.2 중복 timestamp

동일한 종목에서 동일한 timestamp가 중복되면 오류로 처리한다.

```text
symbol    timestamp
005930    2023-01-01
005930    2023-01-01  ← 중복
```

자동으로 조용히 제거하지 않는다.

다음 중 하나를 수행한다.

```text
1. 명시적 오류 발생
2. 별도 중복 처리 정책 적용
```

Baseline 단계에서는 오류 발생을 권장한다.

---

# 6. 데이터 결측 처리

결측값은 임의로 보간하지 않는다.

금지:

```python
df.fillna(method="ffill")
```

특히 가격 데이터에 무조건 Forward Fill을 적용하지 않는다.

결측이 발견되면:

```text
데이터 검증
    ↓
결측 확인
    ↓
정책에 따라 처리
```

일봉 데이터의 경우 다음을 구분한다.

```text
정상적인 휴장일
    ≠
데이터 누락
```

---

# 7. Symbol 관리

종목코드는 문자열로 처리한다.

잘못된 예:

```python
5930
```

올바른 예:

```python
"005930"
```

앞자리 0이 제거되면 안 된다.

---

# 8. MarketData 객체

권장 인터페이스:

```python
class MarketData:
    symbol: str
    data: pd.DataFrame
```

또는:

```python
@dataclass
class MarketData:
    symbol: str
    frame: pd.DataFrame
```

필수 기능:

```python
get_data()
validate()
slice(start, end)
```

---

# 9. Data Provider 인터페이스

외부 데이터 소스와 내부 엔진을 분리한다.

```python
class DataProvider(ABC):

    @abstractmethod
    def load(
        self,
        symbol: str,
        start: datetime,
        end: datetime,
    ) -> pd.DataFrame:
        ...
```

예:

```text
DataProvider
    ├── CSVDataProvider
    ├── ParquetDataProvider
    └── KRXDataProvider
```

백테스트 엔진은 특정 API에 직접 의존하지 않는다.

---

# 10. 첫 번째 구현 대상

처음에는 API 연동부터 구현하지 않는다.

우선 다음을 구현한다.

```text
CSV
    ↓
DataProvider
    ↓
Validation
    ↓
Backtest
```

이유:

```text
API 오류
네트워크 오류
인증 오류
데이터 다운로드 오류
```

와 전략 엔진 오류를 분리해야 하기 때문이다.

---

# 11. 권장 파일 구조

```text
src/
└── data/
    ├── __init__.py
    ├── models.py
    ├── provider.py
    ├── csv_provider.py
    ├── validator.py
    └── exceptions.py
```

---

# 12. Data Validator

Validator는 최소 다음을 검사한다.

```text
[ ] timestamp 존재
[ ] symbol 존재
[ ] OHLCV 컬럼 존재
[ ] timestamp 정렬
[ ] timestamp 중복
[ ] NaN
[ ] Inf
[ ] high/low 논리
[ ] volume 음수
[ ] 가격 0 이하
```

---

# 13. 검증 결과 구조

단순히 `True / False`만 반환하지 않는다.

권장:

```python
@dataclass
class ValidationResult:
    valid: bool
    errors: list[str]
    warnings: list[str]
    rows_checked: int
```

예:

```text
ValidationResult(
    valid=False,
    errors=[
        "Duplicate timestamp: 2023-04-01"
    ],
    warnings=[],
    rows_checked=1240
)
```

---

# 14. 테스트 요구사항

## 14.1 정상 데이터

```text
정상 OHLCV
    ↓
Validation PASS
```

---

## 14.2 잘못된 High

```text
high < open
    ↓
Validation FAIL
```

---

## 14.3 잘못된 Low

```text
low > close
    ↓
Validation FAIL
```

---

## 14.4 중복 timestamp

```text
duplicate timestamp
    ↓
Validation FAIL
```

---

## 14.5 NaN

```text
NaN
    ↓
Validation FAIL
```

---

## 14.6 음수 거래량

```text
volume < 0
    ↓
Validation FAIL
```

---

# 15. 미래 데이터 차단

Data Layer는 미래 데이터를 숨기지 않는다.

대신 Backtest Engine이 시간 순서에 따라 데이터를 제공한다.

예:

```text
현재 시점 t

허용:
t-100
t-99
...
t-1
t

금지:
t+1
t+2
```

Data Layer의 `slice()`는 명시적인 종료 시점을 사용한다.

```python
data.slice(
    start=start_date,
    end=current_timestamp,
)
```

---

# 16. AI 에이전트 구현 규칙

AI 코딩 에이전트는 다음을 반드시 준수한다.

### 금지

```text
전략 로직을 DataProvider에 추가
```

```text
API 응답 데이터를 검증 없이 사용
```

```text
결측값 자동 보간
```

```text
중복 데이터 자동 삭제
```

```text
timestamp를 임의로 변경
```

```text
가격을 임의로 수정
```

---

# 17. 완료 조건

Data Layer는 다음 조건을 만족해야 한다.

```text
[ ] CSV Provider 작동
[ ] 표준 OHLCV 구조 확정
[ ] Validator 구현
[ ] 잘못된 데이터 테스트 통과
[ ] 중복 데이터 검출
[ ] NaN 검출
[ ] OHLC 논리 검증
[ ] timestamp 정렬 검증
[ ] symbol 문자열 보존
[ ] Data Layer가 전략을 모름
```

---

# 18. 다음 단계

Data Layer 완료 후 다음 모듈을 구현한다.

```text
02_PORTFOLIO_MANAGER.md
```

Portfolio Manager는 Data Layer에 직접적인 전략 의존성을 가지지 않는다.
