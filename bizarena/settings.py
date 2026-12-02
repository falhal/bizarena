"""Shared configuration helpers used by the CLI and the web server."""
from __future__ import annotations

import os
from pathlib import Path

import yaml

from .llm import ClaudeLLM, MockLLM, SpendLedger


def load_config(path: str | Path) -> dict:
    return yaml.safe_load(Path(path).read_text())


def make_ledger(cfg: dict) -> SpendLedger:
    return SpendLedger(Path(cfg.get("runs_dir", "runs")) / "spend-ledger.json",
                       float(cfg.get("monthly_budget_usd", 10)))


def make_llm(cfg: dict, mock: bool):
    if mock:
        return MockLLM(seed=cfg.get("seed", 0))
    return ClaudeLLM(cfg["model"], cfg.get("effort", "medium"), cfg.get("judge_effort", "low"),
                     cfg.get("page_effort", "medium"), ledger=make_ledger(cfg))


def has_api_key() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))
