"""FastAPI dashboard backend."""
from __future__ import annotations

import json
import re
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

    @app.get("/office")
    def office() -> FileResponse:
        return FileResponse(STATIC / "office.html")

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

    @app.get("/api/runs/{run_id}/sites")
    def sites(run_id: str) -> list[dict]:
        if "/" in run_id or ".." in run_id:
            raise HTTPException(404, "run not found")
        p = Path(runs_dir) / run_id / "sites" / "manifest.json"
        return json.loads(p.read_text()) if p.exists() else []

    @app.get("/sites/{run_id}/{slug}/")
    def site(run_id: str, slug: str) -> FileResponse:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", run_id) or not re.fullmatch(r"[a-z0-9-]+", slug) or ".." in run_id:
            raise HTTPException(404, "not found")
        p = Path(runs_dir) / run_id / "sites" / slug / "index.html"
        if not p.exists():
            raise HTTPException(404, "not found")
        return FileResponse(p)

    return app
