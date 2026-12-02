"""Data models: LLM I/O schemas (Pydantic) and simulation state."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Niche = Literal[
    "saas", "ecommerce", "media", "marketplace", "services",
    "fintech", "health", "education", "food", "other",
]
NICHES: list[str] = list(Niche.__args__)  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# LLM output schemas
# ---------------------------------------------------------------------------
class Idea(BaseModel):
    name: str = Field(description="Short brand-style business name, unique")
    niche: Niche
    pitch: str = Field(description="One sentence: customer, problem, solution, how it makes money")
    market_score: int = Field(description="Your 1-10 estimate of market size/demand")
    moat_score: int = Field(description="Your 1-10 estimate of defensibility")
    cost_score: int = Field(description="1-10, 10 = very cheap to launch")
    speed_score: int = Field(description="1-10, 10 = revenue very quickly")


class Action(BaseModel):
    type: Literal["launch", "set_marketing", "improve_product", "set_price", "pivot", "shutdown", "hold"]
    business_id: str = Field(description="Target business id; empty string for launch/hold")
    idea_name: str = Field(description="For launch: name of one of this round's ideas; else empty")
    amount: float = Field(
        description="USD. launch: one-off setup budget; set_marketing: NEW monthly marketing "
        "budget (recurring); improve_product: one-off spend; pivot: one-off spend; else 0"
    )
    price: float = Field(description="Monthly price per customer in USD for launch/set_price; else 0")
    new_angle: str = Field(description="For pivot: the new pitch; else empty")


class Decision(BaseModel):
    reasoning: str = Field(description="2-4 sentences of strategy for this month")
    ideas: list[Idea] = Field(description="3-5 fresh ideas you brainstormed this round")
    actions: list[Action]


class MarketVerdict(BaseModel):
    tam_tier: Literal["small", "medium", "large", "huge"]
    price_floor: float = Field(description="Monthly price per customer below which buyers are indifferent")
    price_ceiling: float = Field(description="Monthly price per customer above which demand collapses")
    cac: float = Field(description="Realistic paid customer acquisition cost in USD")
    conversion_quality: float = Field(description="0-1, how easily the target customer buys")
    monthly_churn: float = Field(description="0-1 baseline monthly churn")
    gross_margin: float = Field(description="0-1 gross margin")
    fixed_monthly_cost: float = Field(description="USD per month to keep running: tools, hosting, insurance, fees. The founder works unpaid and there is no staff, so this is usually $50-800")
    idea_quality: float = Field(description="0-1, honest quality of the idea")
    difficulty: float = Field(description="0-1, how hard to execute well")
    summary: str = Field(description="One or two sentences of blunt analyst commentary")


# ---------------------------------------------------------------------------
# Simulation state
# ---------------------------------------------------------------------------
class MonthStats(BaseModel):
    round: int
    customers: float
    new_customers: float
    churned: float
    revenue: float
    costs: float
    profit: float


class Business(BaseModel):
    id: str
    owner: str
    name: str
    niche: str
    pitch: str
    price: float
    verdict: MarketVerdict
    quality: float  # execution quality 0-1
    customers: float = 0.0
    marketing_budget: float = 0.0
    status: Literal["alive", "shutdown", "bankrupt"] = "alive"
    launched_round: int
    closed_round: int | None = None
    total_invested: float = 0.0
    total_profit: float = 0.0
    pivots: int = 0
    history: list[MonthStats] = Field(default_factory=list)

    @property
    def last(self) -> MonthStats | None:
        return self.history[-1] if self.history else None

    def valuation(self) -> float:
        """2x annualized trailing-3-month profit, only if profitable."""
        if self.status != "alive" or not self.history:
            return 0.0
        recent = self.history[-3:]
        avg = sum(m.profit for m in recent) / len(recent)
        return max(0.0, avg * 24)


class AgentState(BaseModel):
    id: str
    negative_months: int = 0
    name: str
    style: str
    cash: float
    eliminated: bool = False
    eliminated_round: int | None = None
    net_worth_history: list[float] = Field(default_factory=list)
    last_reasoning: str = ""


class MarketEvent(BaseModel):
    name: str
    description: str
    niche: str  # niche or "all"
    demand_mult: float = 1.0
    cac_mult: float = 1.0
    rounds_left: int


class LogEntry(BaseModel):
    round: int
    agent: str
    kind: str  # decision | action | rejected | verdict | event | elimination | info
    text: str


class GameState(BaseModel):
    run_id: str
    round: int = 0
    total_rounds: int
    status: Literal["running", "finished"] = "running"
    config: dict
    agents: list[AgentState]
    businesses: list[Business] = Field(default_factory=list)
    events: list[MarketEvent] = Field(default_factory=list)
    log: list[LogEntry] = Field(default_factory=list)
    usage: dict = Field(default_factory=dict)

    def agent(self, agent_id: str) -> AgentState:
        return next(a for a in self.agents if a.id == agent_id)

    def business(self, biz_id: str) -> Business | None:
        return next((b for b in self.businesses if b.id == biz_id), None)

    def alive_businesses(self, owner: str | None = None) -> list[Business]:
        return [b for b in self.businesses if b.status == "alive" and (owner is None or b.owner == owner)]

    def net_worth(self, agent_id: str) -> float:
        a = self.agent(agent_id)
        return a.cash + sum(b.valuation() for b in self.alive_businesses(agent_id))

    def leaderboard(self) -> list[dict]:
        rows = []
        for a in self.agents:
            alive = self.alive_businesses(a.id)
            rows.append({
                "id": a.id,
                "name": a.name,
                "cash": round(a.cash, 2),
                "net_worth": round(self.net_worth(a.id), 2),
                "businesses": len(alive),
                "mrr": round(sum((b.last.revenue if b.last else 0) for b in alive), 2),
                "eliminated": a.eliminated,
            })
        rows.sort(key=lambda r: (not r["eliminated"], r["net_worth"]), reverse=True)
        return rows
