"""
Fetch current KIS industry names for a stock list.

KRX's data-marketplace JSON requires a login; KIS `inquire-price` exposes
`bstp_kor_isnm` (broad KRX industry) per stock and works with the KIS API
keys. The classification is current, not point-in-time.

Usage:
    python scripts/fetch_kis_industry.py \
        --tickers data/kospi200_proxy.json --out data/industry_map_kis.json

Credentials are read from the repo `.env` (KIS_APP_KEY, KIS_APP_SECRET,
KIS_BASE_URL). Values are never printed.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from collections import Counter
from pathlib import Path

import requests

REPO_ROOT = Path(__file__).resolve().parents[1]


def load_env(path: Path) -> None:
    if not path.exists():
        raise SystemExit(f"env file not found: {path}")
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(
            key.strip().removeprefix("export ").strip(),
            value.strip().strip('"').strip("'"),
        )


def issue_token(base: str, appkey: str, appsecret: str) -> str:
    response = requests.post(
        f"{base}/oauth2/tokenP",
        json={"grant_type": "client_credentials", "appkey": appkey, "appsecret": appsecret},
        timeout=30,
    )
    if response.status_code != 200:
        print("token failed", response.status_code, flush=True)
        raise SystemExit(1)
    return response.json()["access_token"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", default=str(REPO_ROOT / ".env"))
    ap.add_argument("--tickers", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--sleep", type=float, default=0.25)
    args = ap.parse_args()

    load_env(Path(args.env))
    base = os.environ["KIS_BASE_URL"].rstrip("/")
    appkey = os.environ["KIS_APP_KEY"]
    appsecret = os.environ["KIS_APP_SECRET"]

    try:
        token = issue_token(base, appkey, appsecret)
    except SystemExit:
        print("token limit: retrying after 70s", flush=True)
        time.sleep(70)
        token = issue_token(base, appkey, appsecret)

    headers = {
        "authorization": f"Bearer {token}",
        "appkey": appkey,
        "appsecret": appsecret,
        "tr_id": "FHKST01010100",
        "custtype": "P",
    }

    tickers = json.loads(Path(args.tickers).read_text(encoding="utf-8"))
    mapping: dict[str, str] = {}
    status_counts: Counter[int] = Counter()
    for i, code in enumerate(tickers):
        params = {"fid_cond_mrkt_div_code": "J", "fid_input_iscd": code}
        for _attempt in range(3):
            try:
                response = requests.get(
                    f"{base}/uapi/domestic-stock/v1/quotations/inquire-price",
                    headers=headers,
                    params=params,
                    timeout=20,
                )
            except requests.RequestException:
                time.sleep(1.0)
                continue
            if response.status_code == 200:
                industry = response.json().get("output", {}).get("bstp_kor_isnm", "")
                if industry:
                    mapping[code] = industry
                break
            status_counts[response.status_code] += 1
            time.sleep(1.0)
        time.sleep(args.sleep)
        if (i + 1) % 50 == 0:
            print(f"{i+1}/{len(tickers)} mapped={len(mapping)}", flush=True)

    Path(args.out).write_text(
        json.dumps(mapping, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print("mapped", len(mapping), "of", len(tickers), "errors", dict(status_counts))
    counts = Counter(mapping.values())
    print("sectors", len(counts))
    for name, count in counts.most_common():
        print(count, name)


if __name__ == "__main__":
    main()
