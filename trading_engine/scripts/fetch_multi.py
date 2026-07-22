from pykrx import stock
import pandas as pd
import os

symbols = ["005930", "000660", "005380", "000270", "035420"]
out_dir = r"D:\Agent Project\AutoResearchStock\trading_engine\data\processed"
os.makedirs(out_dir, exist_ok=True)

for sym in symbols:
    dfs = []
    for y in range(2020, 2025):
        df = stock.get_market_ohlcv(f"{y}0101", f"{y}1231", sym)
        if len(df) > 0:
            dfs.append(df)
    full = pd.concat(dfs).reset_index()
    full.columns = ["timestamp", "open", "high", "low", "close", "volume", "amount"]
    full["symbol"] = sym
    full["timestamp"] = pd.to_datetime(full["timestamp"])
    full = full[["timestamp", "symbol", "open", "high", "low", "close", "volume"]]
    full = full.sort_values("timestamp").reset_index(drop=True)
    path = os.path.join(out_dir, f"{sym}.csv")
    full.to_csv(path, index=False)
    print(f"{sym}: {len(full)} rows, {full['timestamp'].min().date()} ~ {full['timestamp'].max().date()}, price {full['close'].min():.0f}~{full['close'].max():.0f}")
