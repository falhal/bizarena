"""Run persistence: runs/<run_id>/state.json (+ events.jsonl append log)."""
from __future__ import annotations

import json
import os
from pathlib import Path

from .models import GameState, LogEntry


class RunStore:
    def __init__(self, runs_dir: str | Path, run_id: str) -> None:
        self.dir = Path(runs_dir) / run_id
        self.dir.mkdir(parents=True, exist_ok=True)

    def save(self, state: GameState) -> None:
        tmp = self.dir / "state.json.tmp"
        tmp.write_text(state.model_dump_json(indent=1))
        os.replace(tmp, self.dir / "state.json")

    def append(self, entries: list[LogEntry]) -> None:
        with open(self.dir / "events.jsonl", "a") as f:
            for e in entries:
                f.write(e.model_dump_json() + "\n")


def list_runs(runs_dir: str | Path) -> list[dict]:
    out = []
    for p in sorted(Path(runs_dir).glob("*/state.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            d = json.loads(p.read_text())
            out.append({"run_id": d["run_id"], "round": d["round"], "total_rounds": d["total_rounds"],
                        "status": d["status"]})
        except Exception:  # partial/corrupt file
            continue
    return out


def load_state(runs_dir: str | Path, run_id: str) -> GameState:
    return GameState.model_validate_json((Path(runs_dir) / run_id / "state.json").read_text())
