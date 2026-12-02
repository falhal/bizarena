"""LLM backends: real Claude (structured outputs) and a deterministic mock."""
from __future__ import annotations

import hashlib
import json
import logging
import random
import threading
import time
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel

from .models import NICHES, Action, Decision, Idea, MarketVerdict

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

# USD per million tokens: (input, output). Cache reads 0.05x, cache writes 1.25x input.
PRICES = {
    "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-fable-5-2": (8.0, 40.0),
}


class LLMError(RuntimeError):
    pass


class BudgetExceeded(RuntimeError):
    """Raised before an API call that could push this month's spend past the cap."""


class SpendLedger:
    """Persistent per-calendar-month record of estimated API spend, enforcing a hard cap."""

    PER_CALL_RESERVE = 0.10  # USD headroom required before any single call

    def __init__(self, path: str | Path, monthly_cap: float) -> None:
        self.path = Path(path)
        self.cap = float(monthly_cap)
        self._lock = threading.Lock()

    @staticmethod
    def month() -> str:
        return time.strftime("%Y-%m")

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text())
        except (FileNotFoundError, ValueError):
            return {}

    def spent(self) -> float:
        return float(self._load().get(self.month(), 0.0))

    def remaining(self) -> float:
        return max(0.0, self.cap - self.spent())

    def check(self, needed: float | None = None) -> None:
        needed = self.PER_CALL_RESERVE if needed is None else needed
        if self.spent() + needed > self.cap:
            raise BudgetExceeded(f"monthly API budget reached: ${self.spent():.2f} of ${self.cap:.2f} "
                                 f"spent in {self.month()}")

    def add(self, usd: float) -> None:
        with self._lock:
            d = self._load()
            m = self.month()
            d[m] = round(float(d.get(m, 0.0)) + usd, 6)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(d, indent=1))
            tmp.replace(self.path)


class Usage:
    def __init__(self) -> None:
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.cache_read = 0
        self.cache_write = 0
        self.web_searches = 0
        self.cost_usd = 0.0

    def add(self, model: str, u: Any) -> float:
        """Record one response's usage; returns that call's estimated cost in USD."""
        before = self.cost_usd
        self.calls += 1
        inp = getattr(u, "input_tokens", 0) or 0
        out = getattr(u, "output_tokens", 0) or 0
        cr = getattr(u, "cache_read_input_tokens", 0) or 0
        cw = getattr(u, "cache_creation_input_tokens", 0) or 0
        stu = getattr(u, "server_tool_use", None)
        ws = (getattr(stu, "web_search_requests", 0) or 0) if stu else 0
        self.input_tokens += inp
        self.output_tokens += out
        self.cache_read += cr
        self.cache_write += cw
        self.web_searches += ws
        pin, pout = PRICES.get(model, PRICES["claude-opus-5-5"])
        self.cost_usd += (inp * pin + out * pout + cr * pin * 0.05 + cw * pin * 1.25) / 1e6
        self.cost_usd += ws * 0.01  # $10 per 1k searches
        return self.cost_usd - before

    def to_dict(self) -> dict:
        return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in self.__dict__.items()}


class ClaudeLLM:
    """Calls Claude with Pydantic structured outputs.

    Uses server-side refusal fallbacks and prompt caching on the stable system prompt.
    """

    def __init__(self, model: str = "claude-opus-5-5", effort: str = "medium",
                 judge_effort: str = "low", page_effort: str = "medium",
                 ledger: SpendLedger | None = None) -> None:
        import anthropic  # imported lazily so --mock works without credentials

        self.anthropic = anthropic
        self.client = anthropic.Anthropic()
        self.model = model
        self.effort = {"decide": effort, "judge": judge_effort, "page": page_effort,
                       "pitch": effort, "pitch_judge": judge_effort}
        self.usage = Usage()
        self.ledger = ledger
        self._tl = threading.local()  # per-thread cost, so concurrent requests can be priced separately

    def thread_cost(self) -> float:
        return getattr(self._tl, "cost", 0.0)

    def parse(self, kind: str, system: str, user: str, schema: type[T],
              ctx: dict | None = None, research: bool = False) -> T:
        tools = []
        if research:
            tools.append({"type": "web_search_20260209", "name": "web_search", "max_uses": 3})
        messages: list[dict] = [{"role": "user", "content": user}]
        last_err: Exception | None = None
        for attempt in range(2):
            try:
                for _ in range(4):  # handle pause_turn continuations for server tools
                    kwargs: dict[str, Any] = dict(
                        model=self.model,
                        max_tokens=16000,
                        system=[{"type": "text", "text": system,
                                 "cache_control": {"type": "ephemeral"}}],
                        messages=messages,
                        output_format=schema,
                        output_config={"effort": self.effort.get(kind, "medium")},
                        betas=["server-side-fallback-2026-07-01"],
                        fallbacks="default",
                    )
                    if tools:
                        kwargs["tools"] = tools
                    if self.ledger:
                        self.ledger.check()  # hard stop before spending past the monthly cap
                    resp = self.client.beta.messages.parse(**kwargs)
                    cost = self.usage.add(self.model, resp.usage)
                    self._tl.cost = self.thread_cost() + cost
                    if self.ledger:
                        self.ledger.add(cost)
                    if resp.stop_reason == "pause_turn":
                        messages = messages + [{"role": "assistant", "content": resp.content}]
                        continue
                    break
                if resp.stop_reason == "refusal":
                    raise LLMError(f"refusal: {getattr(resp, 'stop_details', None)}")
                if resp.stop_reason == "max_tokens":
                    raise LLMError("hit max_tokens")
                parsed = resp.parsed_output
                if parsed is None:
                    raise LLMError("no parsed output")
                return parsed
            except (LLMError, self.anthropic.APIStatusError, self.anthropic.APIConnectionError,
                    ValueError) as e:
                last_err = e
                log.warning("%s call failed (attempt %d): %s", kind, attempt + 1, e)
        raise LLMError(str(last_err))


# ---------------------------------------------------------------------------
# Mock backend: deterministic, persona-flavoured, no network.
# ---------------------------------------------------------------------------
_PERSONA_NICHES = {
    "saas": ["saas", "fintech", "education", "saas"],
    "ecom": ["ecommerce", "food", "health", "ecommerce"],
    "creator": ["media", "education", "media", "health"],
    "contrarian": ["services", "other", "marketplace", "fintech"],
}
_WORDS_A = ["Nimbus", "Pocket", "Bright", "Iron", "Quiet", "Swift", "Atlas", "Lumen", "Cedar", "Orbit",
            "Plain", "Forge", "Harbor", "Pixel", "Sprout", "Vector"]
_WORDS_B = {
    "saas": ["Desk", "Flow", "Ops", "Sync"], "fintech": ["Ledger", "Pay", "Books"],
    "education": ["Academy", "Tutor", "Learn"], "ecommerce": ["Goods", "Supply", "Shop"],
    "food": ["Kitchen", "Snacks", "Brew"], "health": ["Fit", "Care", "Sleep"],
    "media": ["Weekly", "Podcast", "Digest"], "services": ["Crew", "Partners", "Pros"],
    "marketplace": ["Exchange", "Hub", "Market"], "other": ["Labs", "Works", "Co"],
}
_PRICE = {"saas": 49, "fintech": 39, "education": 29, "ecommerce": 35, "food": 30, "health": 25,
          "media": 9, "services": 400, "marketplace": 20, "other": 60}


def _h(*parts: Any) -> int:
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:12], 16)


class MockLLM:
    """Produces plausible structured outputs from the context, with no API calls."""

    def __init__(self, seed: int = 0) -> None:
        self.seed = seed
        self.usage = Usage()

    def thread_cost(self) -> float:
        return 0.0

    def parse(self, kind: str, system: str, user: str, schema: type[T],
              ctx: dict | None = None, research: bool = False) -> T:
        self.usage.calls += 1
        ctx = ctx or {}
        if schema is Decision:
            return self._decide(ctx)  # type: ignore[return-value]
        if schema is MarketVerdict:
            return self._judge(ctx)  # type: ignore[return-value]
        if kind == "pitch":
            from .hq import mock_plan

            return mock_plan(ctx)  # type: ignore[return-value]
        if kind == "pitch_judge":
            from .hq import mock_scores

            return mock_scores(ctx)  # type: ignore[return-value]
        if kind == "page":
            from .landing import mock_copy

            return mock_copy(ctx["business"])  # type: ignore[return-value]
        raise LLMError(f"mock cannot produce {schema}")

    def _decide(self, ctx: dict) -> Decision:
        aid, rnd, cash = ctx["agent_id"], ctx["round"], ctx["cash"]
        rng = random.Random(_h(self.seed, aid, rnd))
        niches = _PERSONA_NICHES.get(aid, NICHES)
        ideas = []
        for i in range(3):
            n = rng.choice(niches)
            name = f"{rng.choice(_WORDS_A)}{rng.choice(_WORDS_B[n])}"
            ideas.append(Idea(name=f"{name}-{rnd}{i}", niche=n,
                              pitch=f"A {n} business for underserved customers ({aid} style).",
                              market_score=rng.randint(3, 9), moat_score=rng.randint(2, 8),
                              cost_score=rng.randint(3, 9), speed_score=rng.randint(3, 9)))
        actions: list[Action] = []
        mine = ctx["businesses"]
        # kill the worst performer if it is bleeding badly for 2+ months
        for b in mine:
            hist = b["history"][-2:]
            if len(hist) == 2 and all(m["profit"] < -0.15 * max(cash, 1) for m in hist):
                actions.append(Action(type="shutdown", business_id=b["id"], idea_name="", amount=0,
                                      price=0, new_angle=""))
        # tune marketing: scale winners, trim losers
        for b in mine:
            if not b["history"]:
                continue
            p = b["history"][-1]["profit"]
            new_budget = b["marketing_budget"] * (1.4 if p > 0 else 0.6)
            new_budget = max(200.0, min(new_budget, cash * 0.3))
            actions.append(Action(type="set_marketing", business_id=b["id"], idea_name="",
                                  amount=round(new_budget, 0), price=0, new_angle=""))
            if p > 0 and rng.random() < 0.4:
                actions.append(Action(type="improve_product", business_id=b["id"], idea_name="",
                                      amount=round(min(cash * 0.1, 3000), 0), price=0, new_angle=""))
        alive = len(mine) - sum(a.type == "shutdown" for a in actions)
        if alive < ctx["max_businesses"] and cash > 3000 and (rnd == 1 or rng.random() < 0.45):
            best = max(ideas, key=lambda x: x.market_score + x.cost_score + x.speed_score)
            budget = round(min(cash * 0.35, 6000), 0)
            price = _PRICE[best.niche] * rng.uniform(0.7, 1.4)
            actions.append(Action(type="launch", business_id="", idea_name=best.name, amount=budget,
                                  price=round(price, 2), new_angle=""))
        if not actions:
            actions.append(Action(type="hold", business_id="", idea_name="", amount=0, price=0,
                                  new_angle=""))
        return Decision(reasoning=f"[mock] {aid} round {rnd}: scale winners, cut losers, "
                                  f"test one new idea when cash allows.",
                        ideas=ideas, actions=actions)

    def _judge(self, ctx: dict) -> MarketVerdict:
        niche = ctx.get("niche", "other")
        rng = random.Random(_h(self.seed, ctx.get("name"), ctx.get("pitch")))
        base = _PRICE.get(niche, 40)
        return MarketVerdict(
            tam_tier=rng.choice(["small", "medium", "medium", "large", "huge"]),
            price_floor=round(base * 0.5, 2),
            price_ceiling=round(base * 1.8, 2),
            cac=round(base * rng.uniform(1.5, 6), 2),
            conversion_quality=round(rng.uniform(0.3, 0.8), 2),
            monthly_churn=round(rng.uniform(0.03, 0.15), 3),
            gross_margin=round(rng.uniform(0.35, 0.9), 2),
            fixed_monthly_cost=round(rng.uniform(200, 1200), 0),
            idea_quality=round(rng.uniform(0.3, 0.9), 2),
            difficulty=round(rng.uniform(0.2, 0.8), 2),
            summary=f"[mock] {niche} idea; decent but competitive.",
        )
