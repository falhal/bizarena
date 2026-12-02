"""FastAPI dashboard backend."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse

from ..store import list_runs

STATIC = Path(__file__).parent / "static"


def create_app(runs_dir: str = "runs") -> FastAPI:
    app = FastAPI(title="BizArena")

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    @app.get("/api/runs")
    def runs() -> list[dict]:
        return list_runs(runs_dir)

    @app.get("/api/runs/{run_id}")
    def state(run_id: str) -> JSONResponse:
        p = Path(runs_dir) / run_id / "state.json"
        if "/" in run_id or ".." in run_id or not p.exists():
            raise HTTPException(404, "run not found")
        d = json.loads(p.read_text())
        # attach computed fields the UI needs
        from ..models import GameState

        s = GameState.model_validate(d)
        d["leaderboard"] = s.leaderboard()
        d["log"] = d["log"][-300:]
        for b in d["businesses"]:
            b["valuation"] = round(s.business(b["id"]).valuation(), 2)
        return JSONResponse(d)

    return app
