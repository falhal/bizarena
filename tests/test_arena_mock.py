import yaml

from bizarena.arena import Arena, new_game
from bizarena.cli import render_report
from bizarena.llm import MockLLM
from bizarena.models import Action, Decision, Idea
from bizarena.store import RunStore, load_state


def cfg(rounds=6):
    c = yaml.safe_load(open("config.yaml"))
    c["rounds"] = rounds
    return c


def test_full_mock_run(tmp_path):
    c = cfg(6)
    s = new_game(c, "t1")
    final = Arena(s, MockLLM(seed=1), RunStore(tmp_path, "t1")).run()
    assert final.status == "finished"
    assert final.round <= 6
    assert all(len(a.net_worth_history) == final.round + 1 for a in final.agents)
    assert any(b for b in final.businesses)
    nws = {round(a.net_worth_history[-1]) for a in final.agents}
    assert len(nws) > 1  # outcomes diverge
    loaded = load_state(tmp_path, "t1")
    assert loaded.round == final.round
    assert "BizArena report" in render_report(loaded)


class OverspendLLM(MockLLM):
    def parse(self, kind, system, user, schema, ctx=None, research=False):
        if schema is Decision:
            idea = Idea(name="Big", niche="saas", pitch="p", market_score=5, moat_score=5,
                        cost_score=5, speed_score=5)
            act = Action(type="launch", business_id="", idea_name="Big", amount=10**7, price=50, new_angle="")
            fake = Action(type="improve_product", business_id="nope", idea_name="", amount=10, price=0, new_angle="")
            return Decision(reasoning="yolo", ideas=[idea], actions=[act, fake])
        return super().parse(kind, system, user, schema, ctx, research)


def test_overspend_and_bad_ids_rejected():
    s = new_game(cfg(1), "t2")
    Arena(s, OverspendLLM(seed=1)).play_round()
    assert not s.businesses
    assert all(a.cash == 10000 for a in s.agents)
    assert sum(e.kind == "rejected" for e in s.log) == 2 * len(s.agents)


def test_bankrupt_agent_eliminated():
    s = new_game(cfg(3), "t3")
    s.agents[0].cash = -5000
    ar = Arena(s, MockLLM(seed=1))
    ar.settle()
    assert s.agents[0].eliminated


def test_landing_pages_built_and_escaped(tmp_path):
    from bizarena.landing import LandingCopy, build_sites, mock_copy, render, top_businesses

    s = new_game(cfg(8), "t4")
    final = Arena(s, MockLLM(seed=1)).run()
    picks = top_businesses(final, 2)
    assert picks and all(b.total_profit > 0 for b in picks)
    manifest = build_sites(final, MockLLM(seed=1), tmp_path / "sites", 2)
    assert len(manifest) == len(picks)
    page = (tmp_path / "sites" / manifest[0]["path"]).read_text()
    assert "Concept preview" in page and picks[0].name in page
    # model-written copy is escaped, never injected as HTML
    evil = mock_copy(picks[0]).model_copy(update={"headline": "<script>alert(1)</script>"})
    assert "<script>alert(1)" not in render(picks[0], LandingCopy.model_validate(evil.model_dump()), "x")
