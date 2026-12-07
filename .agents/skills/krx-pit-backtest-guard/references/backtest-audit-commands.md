# Backtest & PIT Audit Commands

All commands use `.venv\Scripts\python.exe` (pandas 3.x) from workspace root `D:\Agent Project\AutoResearchStock`.

## 1. Unit Tests, Lint & Type Check (Scoped to Changed Files)

```powershell
# Run targeted pytest suite (synthetic/tmp_path only — never touches real ledger)
.venv\Scripts\python.exe -m pytest tests/<your_test_file>.py -x -q

# Ruff lint check on changed files
.venv\Scripts\python.exe -m ruff check src/<changed>.py scripts/<changed>.py tests/<changed>.py

# Mypy type check (zero # type: ignore allowed; disclose any pre-existing baseline issues per P0-6)
.venv\Scripts\python.exe -m mypy src/<changed>.py scripts/<changed>.py --explicit-package-bases --ignore-missing-imports --follow-imports=silent
```

## 2. Protected-File Diff == 0 Check

```powershell
# Confirm zero edits to protected files and experiment_ledger.jsonl
git diff --name-only -- `
  src/main.py src/core/settings.py docker-compose.yml Dockerfile `
  .env.example pyproject.toml .opencode/opencode.json .github/workflows/ci.yml `
  docs/research/experiment_ledger.jsonl
```

Expected output: **empty** (0 lines).

## 3. Code Hygiene Audit (P0-1, P0-2, P0-A, Zero `print()`)

```powershell
.venv\Scripts\python.exe -c "
import re, sys
from pathlib import Path

files = [Path(p) for p in sys.argv[1:]]
patterns = {
    'type_ignore': re.compile(r'#\s*type:\s*ignore'),
    'bare_except': re.compile(r'^\s*except\s*:', re.MULTILINE),
    'print_call': re.compile(r'(?<!\w)print\s*\('),
}
failed = False
for path in files:
    text = path.read_text(encoding='utf-8')
    for name, rx in patterns.items():
        hits = rx.findall(text)
        if hits:
            print(f'FAIL {path}: {name} ({len(hits)} hits)')
            failed = True
if not failed:
    print(f'OK: {len(files)} files passed P0 hygiene scan')
sys.exit(1 if failed else 0)
" src/<changed>.py scripts/<changed>.py
```

## 4. PIT Export & Cache Integrity Check (Read-Only)

```powershell
# Verify PIT export coverage & panel codes under .venv (pandas 3.x)
.venv\Scripts\python.exe scripts/check_pit_export.py --help

# Verify experiment_ledger.jsonl valid JSONL count without modifying it
.venv\Scripts\python.exe -c "
from pathlib import Path
from src.research.validation_v2 import count_ledger_trials
print('n_trials:', count_ledger_trials(Path('docs/research/experiment_ledger.jsonl')))
"
```

## 5. Synthetic Future-Shock Causality Test Pattern (Unit Test Template)

Include a test like this in every new signal/weight test module:

```python
def test_weights_strictly_causal_under_future_shock() -> None:
    """D+1 이후 극단적 가격 교란에도 D일 목표 비중이 비트 단위로 동일한지 검증한다."""
    base_weights = compute_target_weights(prices, as_of=signal_day, config=cfg)
    shocked = {k: df.copy() for k, df in prices.items()}
    for df in shocked.values():
        mask = df.index > pd.Timestamp(signal_day)
        df.loc[mask, ["open", "high", "low", "close"]] *= 10.0
    shocked_weights = compute_target_weights(shocked, as_of=signal_day, config=cfg)
    assert base_weights == shocked_weights
```

## 6. OOS Fail-Closed CLI Test Pattern

```python
def test_cli_blocks_oos_without_flag(tmp_path: Path) -> None:
    """--allow-oos 없이 end >= 2024-01-01 실행 시 SystemExit으로 차단되는지 검증한다."""
    with pytest.raises(SystemExit):
        main([
            "--etf-data", str(tmp_path),
            "--start", "2016-04-01",
            "--end", "2024-01-02",
            "--out", str(tmp_path / "out.md"),
            "--json-out", str(tmp_path / "out.json"),
            "--ledger", str(tmp_path / "ledger.jsonl"),
        ])
```
