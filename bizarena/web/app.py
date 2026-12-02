"""FastAPI dashboard backend."""
from __future__ import annotations

import json
import logging
import re
import threading
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from ..hq import Brief, HQStore, NoFit, generate_pitch
from ..llm import BudgetExceeded, LLMError
from ..settings import has_api_key, make_ledger, make_llm
from ..store import list_runs

log = logging.getLogger(__name__)

STATIC = Path(__file__).parent / "static"


class Rework(BaseModel):
    pitch_id: str
    weakest: str


class PitchRequest(BaseModel):
    agent_id: str
    brief: Brief
    exclude: list[str] = []
    rework: Rework | None = None


class DecisionRequest(BaseModel):
    pitch_id: str
    decision: str  # go | rw | no
    points: int = 0


def create_app(runs_dir: str = "runs", cfg: dict | None = None, llm=None) -> FastAPI:
    """llm: inject an LLM (tests / --mock-live). Otherwise Claude is used when an API key is set."""
    app = FastAPI(title="BizArena")
    cfg = dict(cfg or {})
    cfg.setdefault("runs_dir", runs_dir)
    personas = {a["id"]: a for a in cfg.get("agents", [])}
    store = HQStore(runs_dir)
    locks: dict[str, threading.Lock] = {}
    holder: dict = {"llm": llm}

    def live() -> bool:
        return holder["llm"] is not None or has_api_key()

    def get_llm():
        if holder["llm"] is None:
            holder["llm"] = make_llm(cfg, mock=False)
        return holder["llm"]

    def ledger():
        led = getattr(holder["llm"], "ledger", None)
        return led or make_ledger(cfg)

    def budget() -> dict:
        led = ledger()
        return {"spent": round(led.spent(), 4), "cap": led.cap, "remaining": round(led.remaining(), 4)}

    @app.get("/api/hq/status")
    def hq_status() -> dict:
        return {"live": live(), "model": cfg.get("model"), "budget": budget(),
                "personas": [{"id": a["id"], "name": a["name"]} for a in personas.values()]}

    @app.post("/api/hq/pitch")
    def hq_pitch(req: PitchRequest) -> dict:
        def err(code: str, message: str) -> dict:
            return {"error": {"code": code, "message": message}, "budget": budget()}

        if not live():
            return err("offline", "No ANTHROPIC_API_KEY set; the page runs sample ideas.")
        persona = personas.get(req.agent_id)
        if not persona:
            raise HTTPException(404, "unknown founder")
        lock = locks.setdefault(req.agent_id, threading.Lock())
        if not lock.acquire(blocking=False):
            return err("busy", "This founder is already writing a pitch.")
        try:
            ledger().check(needed=0.15)  # a pitch is two calls; keep headroom under the cap
            rework = None
            if req.rework:
                prev = store.get_pitch(req.rework.pitch_id)
                if not prev:
                    return err("llm", "Previous pitch not found for rework.")
                rework = {"plan": prev["plan_json"], "weakest": req.rework.weakest}
            exclude = list(dict.fromkeys(req.exclude + store.recent_names()))  # session + saved history
            pitch = generate_pitch(get_llm(), persona, req.brief, exclude, rework)
            store.add_pitch(pitch)
            return {"pitch": pitch, "budget": budget()}
        except BudgetExceeded as e:
            return err("budget", str(e))
        except NoFit as e:
            return err("nofit", str(e))
        except LLMError as e:
            log.warning("pitch failed: %s", e)
            return err("llm", "Claude call failed; try again.")
        finally:
            lock.release()

    @app.post("/api/hq/decision")
    def hq_decision(req: DecisionRequest) -> dict:
        pitch = store.get_pitch(req.pitch_id)
        if not pitch:
            raise HTTPException(404, "pitch not found")
        if req.decision == "go":
            store.greenlight(pitch, req.points)
        return {"ok": True, "queue": len(store.queue())}

    @app.get("/api/hq/launch-queue")
    def hq_queue() -> list[dict]:
        return store.queue()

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
