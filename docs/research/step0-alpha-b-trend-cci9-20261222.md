# Alpha Track B — Step0 진단 보고서 (`NORMAL_TREND + VCP + Flow과열배제 + CCI9`)

- **작성일**: `2026-12-22 KST` | **0-Trial** | `OOS(2024+)` 봉인 | `prefix_invariance_ok=True`
- **`NORMAL_TREND` 일수**: `156` | **판정**: **`NOGO`**

## 1. `CCI9 -100 상향 돌파` (`cci9_cross_minus100`)
- 총 신호: `50`건 | 연도별: `{'2016': 0, '2017': 26, '2018': 0, '2019': 4, '2020': 16, '2021': 1, '2022': 0, '2023': 3}` | 0신호 연도: `[2016, 2018, 2022]`
- 호라이즌: `t+10`={'n': 50, 'raw_mean_pct': 2.68, 'raw_med_pct': 0.16, 'excess_mean_pct': -0.44, 'excess_med_pct': -1.19} | `t+20`={'n': 50, 'raw_mean_pct': 3.9, 'raw_med_pct': 0.7, 'excess_mean_pct': -1.17, 'excess_med_pct': -2.98} | `t+40`={'n': 50, 'raw_mean_pct': 4.47, 'raw_med_pct': 0.43, 'excess_mean_pct': -1.67, 'excess_med_pct': -4.46}
- H20 `IS-Train`: `1x`={'n': 45, 'sum_pnl_krw': 17157022.0, 'avg_net_ret_pct': 3.81, 'krw_profit_factor': 2.32, 'top_symbol_pnl_share_pct': 17.03} | `2x`={'n': 45, 'sum_pnl_krw': 13947022.0, 'avg_net_ret_pct': 3.1, 'krw_profit_factor': 1.96, 'top_symbol_pnl_share_pct': 17.91}
- H20 `IS-Val`: `1x`={'n': 5, 'sum_pnl_krw': -1210253.0, 'avg_net_ret_pct': -2.42, 'krw_profit_factor': 0.41, 'top_symbol_pnl_share_pct': 100.0} | `2x`={'n': 5, 'sum_pnl_krw': -1531253.0, 'avg_net_ret_pct': -3.06, 'krw_profit_factor': 0.34, 'top_symbol_pnl_share_pct': 100.0}

## 2. 대조군 `CCI9 -50..0` (`cci9_minus50_to_0`)
- 총 신호: `34`건 | 연도별: `{'2016': 1, '2017': 12, '2018': 0, '2019': 2, '2020': 16, '2021': 2, '2022': 0, '2023': 1}` | 0신호 연도: `[2018, 2022]`
- 호라이즌: `t+10`={'n': 34, 'raw_mean_pct': 3.95, 'raw_med_pct': 2.29, 'excess_mean_pct': 0.79, 'excess_med_pct': -0.61} | `t+20`={'n': 34, 'raw_mean_pct': 4.8, 'raw_med_pct': -0.6, 'excess_mean_pct': -1.1, 'excess_med_pct': -2.53} | `t+40`={'n': 34, 'raw_mean_pct': 5.36, 'raw_med_pct': 4.9, 'excess_mean_pct': -1.09, 'excess_med_pct': -0.56}
- H20 `IS-Train`: `1x`={'n': 28, 'sum_pnl_krw': 13126727.0, 'avg_net_ret_pct': 4.69, 'krw_profit_factor': 2.3, 'top_symbol_pnl_share_pct': 20.72} | `2x`={'n': 28, 'sum_pnl_krw': 11147727.0, 'avg_net_ret_pct': 3.98, 'krw_profit_factor': 2.0, 'top_symbol_pnl_share_pct': 21.26}
- H20 `IS-Val`: `1x`={'n': 6, 'sum_pnl_krw': 812002.0, 'avg_net_ret_pct': 1.35, 'krw_profit_factor': 1.38, 'top_symbol_pnl_share_pct': 70.79} | `2x`={'n': 6, 'sum_pnl_krw': 419002.0, 'avg_net_ret_pct': 0.7, 'krw_profit_factor': 1.18, 'top_symbol_pnl_share_pct': 71.77}
