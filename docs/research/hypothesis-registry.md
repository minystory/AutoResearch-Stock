# 가설 레지스트리

| ID | 제목 | 상태 | 데이터셋 | 검증 구간 | 결과 |
|---|---|---|---|---|---|
| H-001 | Hybrid Strategy v3 (static/defended/hybrid) | **closed** | KRX 주식·ETF | OOS 2024-01-01 ~ 2026-12-02 | Stage1 PASS, Stage2 FAIL(DSR 0.9418) — paper-only |
| H-002 | KRX 외국인·기관 수급 지속성 + DART PIT 5종목 집중 스윙 (`H-20261205-krx-flow-pit-swing`) | **closed** | KRX 보통주·ETF(130730/102110)·DART PIT·KIS 수급 | IS 2016-04-01 ~ 2023-12-31 (OOS 미열람) | Stage1 FAIL (IC 0.1409/t=7.93·플라시보 우위 PASS, Sharpe 0.12·MDD -52.15%·cost_2x -24.96%·지터·잔여알파 FAIL, `n_trials=22`) |
| H-003 | KRX 5대 매크로 ETF 연속 멀티-호라이즌 TSMOM + 변동성 타게팅 8% (`H-20261206-etf-cross-asset-voltarget`) | **closed** | KRX ETF 7종 (`069500`·`143850`·`152380`·`132030`·`138230`·`130730`·`102110`) | IS 2016-04-01 ~ 2023-12-31 (OOS 미열람) | Stage1 FAIL (Sharpe 0.74·MDD -8.10%·cost_2x +20.14%·지터 4종·플라시보·WFO 10/14·시그널 스프레드 +0.2594%p PASS, `stage1:residual_alpha` `alpha_t_stat=1.61 < 2.0` FAIL; vs `static_ew` Sharpe 0.88/+51.93%; `n_trials=23`, `DSR=0.5245`) |
| H-004 | DART 분기 PEAD(`SUE_OP`) + PIT 자본총계 상위 200 + 수급 `Q1` 배제 연 4회 (`H-20261206-dart-pead-flow-filter`) | **closed** | KRX 보통주 + ETF(`102110`·`130730`) + DART 분기·연간 PIT + KIS 수급 | IS 2016-05-16 ~ 2023-12-31 (OOS 미열람) | Stage1 FAIL (WFO `7/14=0.50`만 통과; H60 IC `-0.0211/t=-2.26`·Sharpe `-0.05`·MDD `-52.33%`·cost_2x `-24.83%`·지터 4종 `-4.10% ~ -16.41%`·플라시보 `-11.49%`·잔여알파 `-5.95%/t=-1.16` 전건 FAIL; `pure_pead` `-4.60%` / `102110` `+76.39%`; `n_trials=24`, `DSR=0.0169`) |
| H-005 | PIT 시가총액 상위 150 대형주 QMJ 복합 팩터 + 60일 수급 `Q1` 배제 연 4회 (`H-20261206-pitmcap-qmj-negflow`) | **closed** | KRX 보통주 + ETF(`102110`·`130730`) + DART QMJ/주식총수 PIT + KIS 원주가·수급 | IS 2016-05-16 ~ 2023-12-31 (OOS 미열람) | Stage1 FAIL (WFO `7/14=0.50`만 통과; H60 IC `-0.0114/t=-0.64`·Sharpe `-0.14`·MDD `-43.13%`·cost_2x `-24.49%`·지터 4종 `-23.75%~-15.45%`·플라시보 `-12.85%/Sharpe -0.07`·잔여알파 `-5.94%/t=-1.60` 전건 FAIL; `pure_qmj` `-14.85%` / `102110` `+76.39%`; `n_trials=25`, `DSR=0.0088`; Step0 `QMJ 96.13%`·`MCap 98.42%`·`Flow 99.46%`) |
| H-006 | 무수정 `PIT_MCap` Top-150 수급 지속성(`FlowAccum60`) + 저변동성(`LowVol60`) + 20일 공분산 변동성 타게팅(`10%`) & `130730` (`H-20261207-pitmcap-flow-lowvol-voltarget`) | **closed** | KRX 보통주 + ETF(`102110`·`130730`) + 기수집 Step0(`QMJ 96.13%`·`MCap 98.42%`·`Flow 100.00%`) | IS 2016-05-16 ~ 2023-12-31 (OOS 미열람) | Stage1 FAIL (`0/7` 전건 FAIL; Net `-18.00%`·Sharpe `-0.29`·MDD `-29.00%`·cost_2x `-25.97%`·IC `-0.0062/t=-0.49`·LongAux IC `-0.0452/t=-3.36`·지터 `-20.86%~-12.08%`·플라시보 `-7.95%/Sharpe -0.11`·잔여알파 `-4.17%/t=-1.52`·WFO `6/14`; `unscaled_100pct` `-22.07%/MDD -40.95%`·`102110` `+76.39%`; `n_trials=26`, `DSR=0.0024`) |

## 차기 전략 가설 후보 백로그
- 우선 가설(`CAND-PEAD-FLOW` → `H-004` 기각, `CAND-PITMCAP-QMJ-NEGFLOW` → `H-005` 기각) 외 잔여 차기 검토 후보 1종(`CAND-BUYBACK-INSIDER` 자사주·내부자 이벤트)은 `docs/research/future-hypothesis-backlog.md`에 보관한다.

## OOS 사용 이력 및 정책 (v2.0)
- 2026-12-05 (v1): H-001이 KRX 2024-01-01~2026-12-02를 1회 사용 후 `closed`.
- 2026-12-05 (v2 개정, `oos-policy-20261205.md`): 모든 신규 가설은 IS(`2016~2023`)에서 Stage 1 통과 시에만 설정·코드 fingerprint 동결(`0줄 수정`) 후 전 구간·홀드아웃 평가를 허용하며, `experiment_ledger.jsonl` 전역 `n_trials` 누적 및 `DSR ≥ 0.95`로 다중검정 페널티를 보정한다(결과 열람 후 동일 가설 사후 튜닝 금지).

## 신규 가설
- 새 가설은 `hypothesis-prereg-template.md`로 등록 후 이 표에 추가한다.
- Stage 1 IS 스크리닝 통과 전에는 홀드아웃(`2024-01-01` 이후)을 조회하지 않는다.
