#!python
"""
세션 종료 트리거 — 작업 내용 자동 저장 + Wiki 동기화

사용법: python scripts/save_session.py --summary "작업 내용 요약"
트리거: 사용자가 "세션 종료" 입력 시 AI 에이전트가 자동 실행

동작:
1. git diff --stat 로 변경 파일 분석
2. 변경 유형 분류 (update_protocol.md 매핑표 기준)
3. DEVLOG.md 상단에 작업 기록 추가
4. 관련 Wiki 파일 갱신 (Last Updated 섹션)
5. agent_knowledge/log.md에 UPDATE 기록
6. git add + commit
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]

# ── CHANGE_MAP: 변경 유형 → 관련 Wiki 문서 매핑 ──
# 프로젝트 도메인에 맞게 채우십시오.
# 예시:
#   "auth": ["architecture/auth_flow.md"],
#   "api": ["domain/api_design.md"],
CHANGE_MAP: dict[str, list[str]] = {}

# ── FILE_PATTERNS: 파일 경로 패턴 → 변경 유형 매핑 ──
# 프로젝트 구조에 맞게 채우십시오.
# 예시:
#   (r"src/api/routes/", "api"),
#   (r"docs/decisions/ADR-", "adr"),
#   (r"\.opencode/", "opencode"),
FILE_PATTERNS: list[tuple[str, str]] = []


def run(cmd: list[str], cwd: str | None = None) -> str:
    result = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd or str(REPO_ROOT))
    return result.stdout.strip()


def detect_model() -> str:
    for key in ("OPENCODE_MODEL_DEV", "OPENCODE_MODEL", "AI_MODEL", "MODEL_NAME"):
        val = os.environ.get(key)
        if val:
            return val
    return "AI Agent"


def analyze_changes() -> tuple[list[str], list[str]]:
    diff = run(["git", "diff", "--stat", "HEAD"])
    files: list[str] = []
    for line in diff.splitlines():
        if "|" in line:
            fname = line.split("|")[0].strip()
            files.append(fname)

    if not files:
        files = run(["git", "diff", "--cached", "--name-only"]).splitlines()

    detected: list[str] = []
    for f in files:
        for pattern, change_type in FILE_PATTERNS:
            if re.search(pattern, f) and change_type not in detected:
                detected.append(change_type)
    return files, detected


def build_devlog_entry(summary: str, files: list[str], wiki_updates: list[str]) -> str:
    now = datetime.now()
    model = detect_model()
    entry = f"\n## [{now.strftime('%Y-%m-%d')}] 작업자: {model} — {summary}\n"
    entry += "\n### 변경 파일\n"
    for f in files[:20]:
        entry += f"- {f}\n"
    if len(files) > 20:
        entry += f"- ...외 {len(files) - 20}개 파일\n"

    entry += "\n### Wiki 갱신\n"
    if wiki_updates:
        for w in wiki_updates:
            entry += f"- [ ] {w} — 자동 감지됨\n"
    else:
        entry += "- 해당 없음\n"

    return entry


def update_devlog(entry: str) -> None:
    path = REPO_ROOT / "DEVLOG.md"
    content = path.read_text(encoding="utf-8")
    idx = content.find("\n---\n")
    if idx == -1:
        content = content.rstrip() + "\n\n---\n" + entry
    else:
        insert_pos = idx + 5
        content = content[:insert_pos] + entry.lstrip("\n") + "\n\n" + content[insert_pos:]
    path.write_text(content, encoding="utf-8")
    print("[SAVE] DEVLOG.md 업데이트 완료")


def update_wiki(wiki_updates: list[str], summary: str) -> None:
    log_path = REPO_ROOT / "agent_knowledge" / "log.md"
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    entry = f"\n### UPDATE: {', '.join(wiki_updates)}\n"
    entry += f"- 자동 감지: {summary}\n"
    entry += f"- ({now})\n"
    with log_path.open("a", encoding="utf-8") as f:
        f.write(entry)
    print("[SAVE] agent_knowledge/log.md 기록 완료")


def update_wiki_files(change_types: list[str], summary: str) -> int:
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    updated = 0
    for ct in change_types:
        if ct not in CHANGE_MAP:
            continue
        for wiki_rel in CHANGE_MAP[ct]:
            wiki_path = REPO_ROOT / "agent_knowledge" / "wiki" / wiki_rel
            if not wiki_path.exists():
                continue
            content = wiki_path.read_text(encoding="utf-8")
            marker = "## Last Updated"
            new_line = f"- {now}: {summary}"
            if marker in content:
                idx = content.find(marker)
                eol = content.find("\n\n", idx)
                if eol == -1:
                    eol = len(content)
                content = content[:idx] + f"{marker}\n{new_line}\n" + content[eol:]
            else:
                content = content.rstrip() + f"\n\n{marker}\n{new_line}\n"
            wiki_path.write_text(content, encoding="utf-8")
            updated += 1
            print(f"[SAVE] Wiki 갱신: {wiki_rel}")
    return updated


def capture_metrics() -> str:
    ruff = run(["python", "-m", "ruff", "check", "src/", "--quiet", "--exit-zero"])
    pytest_result = run(["python", "-m", "pytest", "tests/", "-q", "--tb=no", "--no-header"])
    lines = pytest_result.splitlines()
    summary_line = lines[-1] if lines else "unknown"
    return f"- Ruff: {'통과' if not ruff else ruff[:100]}\n- Pytest: {summary_line}"


def git_commit(summary: str, push: bool = True) -> None:
    """Stage tracked changes (excluding secrets) and commit + push."""
    # Stage only tracked/modified files, never add .env or encrypted keystore
    run(["git", "add", "-u"])  # -u: modified/deleted tracked files only (no untracked)
    # Explicitly unstage prohibited files
    for f in (".env", ".opencode-keys.enc"):
        run(["git", "reset", "--", f])
    # Stage new untracked files that are safe (skip .env, keyring, lockfiles)
    untracked = run(["git", "ls-files", "--others", "--exclude-standard"]).splitlines()
    skip_patterns = (".env", ".opencode-keys", ".lock", "__pycache__", ".mypy_cache")
    for f in untracked:
        if not any(p in f for p in skip_patterns):
            run(["git", "add", "--", f])

    msg = f"chore(save): {summary}"
    result = subprocess.run(
        ["git", "commit", "-m", msg],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
    )
    if result.returncode == 0:
        print(f"[SAVE] 커밋 완료: {msg}")
    elif "nothing to commit" in result.stdout or "nothing to commit" in result.stderr:
        print("[SAVE] 커밋할 변경 사항 없음")
        return
    else:
        print(f"[SAVE] 커밋 건너뜀: {result.stderr[:200]}")
        return

    if push:
        result = subprocess.run(
            ["git", "push"],
            capture_output=True,
            text=True,
            cwd=str(REPO_ROOT),
        )
        if result.returncode == 0:
            print("[SAVE] Push 완료")
        else:
            print(f"[SAVE] Push 실패: {result.stderr[:200]}")


def main() -> int:
    if sys.stdout.encoding != "utf-8":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except AttributeError:
            pass
    if sys.stderr.encoding != "utf-8":
        try:
            sys.stderr.reconfigure(encoding="utf-8")
        except AttributeError:
            pass

    parser = argparse.ArgumentParser(description="세션 작업 저장 트리거")
    parser.add_argument("--summary", default="작업 저장", help="작업 요약")
    parser.add_argument("--no-commit", action="store_true", help="커밋 건너뛰기")
    parser.add_argument("--no-metrics", action="store_true", help="메트릭 수집 건너뛰기")
    args = parser.parse_args()

    changed_files, change_types = analyze_changes()
    print(f"[SAVE] 감지된 변경 파일: {len(changed_files)}개")
    print(f"[SAVE] 감지된 변경 유형: {change_types}")

    if not changed_files:
        print("[SAVE] 변경 사항이 없습니다.")
        return 0

    wiki_updates: list[str] = []
    for ct in change_types:
        if ct in CHANGE_MAP:
            wiki_updates.extend(CHANGE_MAP[ct])
    wiki_updates = list(set(wiki_updates))

    entry = build_devlog_entry(args.summary, changed_files, wiki_updates)
    update_devlog(entry)

    if wiki_updates:
        update_wiki(wiki_updates, args.summary)
        wiki_count = update_wiki_files(change_types, args.summary)
        print(f"[SAVE] Wiki 파일 갱신: {wiki_count}개")

    if "adr" in change_types:
        result = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "sync_wiki.py"), "--mode", "adr"],
            capture_output=True,
            text=True,
            cwd=str(REPO_ROOT),
        )
        if result.returncode == 0:
            print("[SAVE] ADR raw 동기화 완료")
        else:
            print(f"[SAVE] ADR raw 동기화 실패: {result.stderr[:200]}")

    if not args.no_metrics:
        metrics = capture_metrics()
        print(f"[SAVE] 메트릭:\n{metrics}")

    if not args.no_commit:
        git_commit(args.summary)

    print(
        f"\n[SAVE] [DONE] 작업 저장 완료! 변경 {len(changed_files)}개, Wiki {len(wiki_updates)}개"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
