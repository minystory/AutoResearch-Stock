"""LLM Wiki(raw/) sync script (Karpathy Compile Pattern)."""
from __future__ import annotations
import argparse, shutil, sys
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = REPO_ROOT / "agent_knowledge" / "raw"
WIKI_DIR = REPO_ROOT / "agent_knowledge" / "wiki"
ADR_SRC = REPO_ROOT / "docs" / "decisions"
DEVLOG_SRC = REPO_ROOT / "DEVLOG.md"
LOG_PATH = REPO_ROOT / "agent_knowledge" / "log.md"

try:
    from zoneinfo import ZoneInfo
    KST = ZoneInfo("Asia/Seoul")
except Exception:
    from datetime import timezone, timedelta
    KST = timezone(timedelta(hours=9))


def log_entry(action: str, detail: str, dry_run: bool = False) -> None:
    ts = datetime.now(KST).strftime("%Y-%m-%d %H:%M KST")
    line = chr(10) + "- **" + action + "**: " + detail + " (" + ts + ")"
    if dry_run:
        print("  [DRY-RUN] log.md +" + line)
        return
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(line)
    print("  log.md -> " + action + ": " + detail)


def sync_adr(dry_run: bool = False) -> int:
    changes = 0
    raw_adr = RAW_DIR / "adr"
    raw_adr.mkdir(parents=True, exist_ok=True)
    if not ADR_SRC.exists():
        print("  [SKIP] ADR source not found:", ADR_SRC)
        return 0
    for src in sorted(ADR_SRC.glob("ADR-*.md")):
        dst = raw_adr / src.name
        if not dst.exists() or src.read_bytes() != dst.read_bytes():
            if not dry_run:
                shutil.copy2(src, dst)
            label = "[DRY-RUN] " if dry_run else ""
            print("  " + label + "ADR copied: " + src.name)
            changes += 1
    return changes


def sync_devlog(dry_run: bool = False) -> int:
    raw_devlog = RAW_DIR / "devlog"
    raw_devlog.mkdir(parents=True, exist_ok=True)
    if not DEVLOG_SRC.exists():
        print("  [SKIP] DEVLOG not found:", DEVLOG_SRC)
        return 0
    ts = datetime.now(KST).strftime("%Y%m%d_%H%M%S")
    dst = raw_devlog / ("devlog_" + ts + ".md")
    if not dry_run:
        shutil.copy2(DEVLOG_SRC, dst)
    label = "[DRY-RUN] " if dry_run else ""
    print("  " + label + "DEVLOG snapshot: " + dst.name)
    return 1


def main() -> int:
    p = argparse.ArgumentParser(description="Wiki sync for {PROJECT_NAME}")
    p.add_argument("--mode", choices=["all", "adr", "devlog"], default="all")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    total = 0
    dry = a.dry_run
    print("Wiki Sync (" + ("DRY-RUN" if dry else "LIVE") + ") mode=" + a.mode)

    if a.mode in ("all", "adr"):
        c = sync_adr(dry_run=dry)
        if c > 0:
            log_entry("INGEST", "ADR sync: " + str(c) + " changes", dry_run=dry)
        total += c
    if a.mode in ("all", "devlog"):
        c = sync_devlog(dry_run=dry)
        if c > 0:
            log_entry("INGEST", "DEVLOG snapshot created", dry_run=dry)
        total += c
    print("Total changes:", total)
    return 0 if total == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
