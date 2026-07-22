from pykrx import stock
import pandas as pd
import os

dfs = []
for y in range(2020, 2025):
    df = stock.get_market_ohlcv(f"{y}0101", f"{y}1231", "005930")
    if len(df) > 0:
        dfs.append(df)

full = pd.concat(dfs).reset_index()
full.columns = ["timestamp", "open", "high", "low", "close", "volume", "amount"]
full["symbol"] = "005930"
full["timestamp"] = pd.to_datetime(full["timestamp"])
full = full[["timestamp", "symbol", "open", "high", "low", "close", "volume"]]
full = full.sort_values("timestamp").reset_index(drop=True)

target = r"D:\Agent Project\AutoResearchStock\trading_engine\data\processed\005930.csv"
os.makedirs(os.path.dirname(target), exist_ok=True)
full.to_csv(target, index=False)
print(f"Saved {len(full)} rows: {full['timestamp'].min().date()} ~ {full['timestamp'].max().date()}")
