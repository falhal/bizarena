import pytest
import yaml
from fastapi.testclient import TestClient

from bizarena.hq import Brief, NoFit, PitchPlan, generate_pitch
from bizarena.llm import MockLLM, SpendLedger
from bizarena.web.app import create_app

CFG = yaml.safe_load(open("config.yaml"))
PERSONA = CFG["agents"][0]


def test_pitch_respects_brief_and_has_deck_shape():
    b = Brief(budget=2000, effort=6, amb=0, risk=0, dl=1)
    p = generate_pitch(MockLLM(), PERSONA, b)
    assert p["b"] <= 2000 and p["h"] <= 6 and p["m"] <= 1
    for k in ("n", "line", "plan", "risks", "split", "s", "judge", "fit", "id"):
        assert k in p
    assert len(p["plan"]) == 4 and abs(sum(p["split"]) - 1) < 0.01 and 1 <= p["fit"] <= 10


class GreedyLLM(MockLLM):
    """Always ignores the brief's budget."""
    def __init__(self):
        super().__init__()
        self.prompts = []

    def parse(self, kind, system, user, schema, ctx=None, research=False):
        self.prompts.append(user)
        out = super().parse(kind, system, user, schema, ctx, research)
        if isinstance(out, PitchPlan):
            out = out.model_copy(update={"budget": 999_999})
        return out


def test_violation_retries_with_feedback_then_nofit():
    llm = GreedyLLM()
    with pytest.raises(NoFit):
        generate_pitch(llm, PERSONA, Brief(budget=1000))
    assert len(llm.prompts) == 2 and "broke the brief" in llm.prompts[1]


def client(tmp_path, llm=None):
    return TestClient(create_app(str(tmp_path), CFG, llm=llm))


def test_status_offline_without_key(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    c = client(tmp_path)
    assert c.get("/api/hq/status").json()["live"] is False
    r = c.post("/api/hq/pitch", json={"agent_id": "saas", "brief": {}}).json()
    assert r["error"]["code"] == "offline"


def test_pitch_rework_and_greenlight_flow(tmp_path):
    c = client(tmp_path, MockLLM())
    r = c.post("/api/hq/pitch", json={"agent_id": "saas", "brief": {"budget": 5000}}).json()
    pid = r["pitch"]["id"]
    rw = c.post("/api/hq/pitch", json={"agent_id": "saas", "brief": {"budget": 5000},
                                      "rework": {"pitch_id": pid, "weakest": "Market demand"}}).json()
    assert rw["pitch"]["n"] == r["pitch"]["n"] and "revised" in rw["pitch"]["line"]
    assert c.post("/api/hq/decision", json={"pitch_id": rw["pitch"]["id"], "decision": "go",
                                            "points": 37}).json()["queue"] == 1
    q = c.get("/api/hq/launch-queue").json()
    assert q[0]["score"] == 37 and q[0]["plan"]["name"] == r["pitch"]["n"]


def test_budget_exhausted_blocks_pitches(tmp_path):
    llm = MockLLM()
    llm.ledger = SpendLedger(tmp_path / "led.json", 1.0)
    llm.ledger.add(0.95)
    r = client(tmp_path, llm).post("/api/hq/pitch", json={"agent_id": "saas", "brief": {}}).json()
    assert r["error"]["code"] == "budget" and r["budget"]["remaining"] == pytest.approx(0.05)


def test_server_excludes_previously_pitched_names(tmp_path):
    seen = []

    class Spy(MockLLM):
        def parse(self, kind, system, user, schema, ctx=None, research=False):
            if kind == "pitch":
                seen.append(list(ctx["exclude"]))
            return super().parse(kind, system, user, schema, ctx, research)

    c = client(tmp_path, Spy())
    first = c.post("/api/hq/pitch", json={"agent_id": "saas", "brief": {}}).json()["pitch"]["n"]
    c.post("/api/hq/pitch", json={"agent_id": "ecom", "brief": {}})
    assert first in seen[-1]
