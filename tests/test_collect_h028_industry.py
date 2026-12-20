"""H-028 KIS 업종분류 수집기 단위 테스트."""

# ruff: noqa: PLR2004

from __future__ import annotations

from pathlib import Path

from scripts.collect_h028_industry_step0 import (
    _atomic_write_json,
    _build_checkpoint,
    _extract_industry,
    _load_checkpoint,
)


def test_extract_industry_handles_payload_shapes() -> None:
    assert _extract_industry({"output": {"bstp_kor_isnm": " 반도체 "}}) == "반도체"
    assert _extract_industry({"output": {"bstp_kor_isnm": ""}}) is None
    assert _extract_industry({"output": None}) is None
    assert _extract_industry(None) is None


def test_checkpoint_roundtrip_and_coverage(tmp_path: Path) -> None:
    path = tmp_path / "industry.json"
    payload = _build_checkpoint(
        targets=["000070", "005930"],
        mapped={"000070": "통신업"},
        errors={"005930": "empty_industry"},
    )
    assert payload["target_count"] == 2
    assert payload["mapped_count"] == 1
    assert payload["error_count"] == 1
    assert payload["coverage"] == 0.5
    _atomic_write_json(path, payload)
    loaded = _load_checkpoint(path)
    assert loaded["mapped"] == {"000070": "통신업"}
    assert loaded["errors"] == {"005930": "empty_industry"}
    assert not path.with_name(f"{path.name}.tmp").exists()


def test_load_checkpoint_ignores_corrupt_file(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text("{not-json", encoding="utf-8")
    loaded = _load_checkpoint(path)
    assert loaded["mapped"] == {}
    assert loaded["errors"] == {}
