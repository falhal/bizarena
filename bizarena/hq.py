"""Command Deck backend: Claude founders generate pitches that fit the commander's mission brief.

A pitch is two structured Claude calls: the founder writes a plan (PitchPlan), then a separate
skeptical judge scores it (PitchScores). "Brief fit" is computed in code. The result is mapped to
the idea shape the Command Deck page already renders.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path

from pydantic import BaseModel, Field

from .llm import BudgetExceeded, LLMError

AMB = ["Side income", "Solid business", "Category leader", "Venture-scale"]
RISK = ["Safe bet", "Balanced", "Bold", "Moonshot"]


class NoFit(RuntimeError):
    """The founder could not produce a plan inside the brief's hard limits."""


class Brief(BaseModel):
    budget: float = 10_000
    effort: int = 20  # hours per week the commander can give
    amb: int = 1      # 0-3, see AMB
    risk: int = 1     # 0-3, see RISK
    dl: int = 6       # months until first revenue must arrive


# --------------------------------------------------------------------------- LLM schemas
class Step(BaseModel):
    when: str = Field(description="Time window, e.g. 'Weeks 1-2', 'Month 3'")
    what: str = Field(description="One concrete action and its goal, one sentence")


class RiskItem(BaseModel):
    risk: str
    mitigation: str


class BudgetSplit(BaseModel):
    build: float = Field(description="USD for building the product or first inventory")
    marketing: float = Field(description="USD for marketing and sales")
    tools: float = Field(description="USD for tools, hosting, legal, fees")
    reserve: float = Field(description="USD kept in reserve")


class PitchPlan(BaseModel):
    name: str = Field(description="Short, original brand-style name (not an existing company)")
    line: str = Field(description="One-sentence pitch: what it is and for whom")
    customer: str = Field(description="The specific target customer")
    pain: str = Field(description="1-2 sentences: the pain they feel today")
    insight: str = Field(description="The non-obvious insight that makes this work")
    why_now: str = Field(description="Why this is a good moment, one sentence")
    price_label: str = Field(description="How it's priced, e.g. '$29/mo' or '$59 one-time'")
    monthly_price: float = Field(description="Average monthly revenue per active customer in USD")
    cac: float = Field(description="Realistic cost to acquire one customer in USD")
    gross_margin: float = Field(description="0-1 gross margin")
    budget: float = Field(description="Total USD needed to reach first revenue")
    hours_per_week: int = Field(description="Hours per week the commander must put in")
    ambition: int = Field(description="0 side income, 1 solid business, 2 category leader, 3 venture-scale")
    risk: int = Field(description="0 safe bet, 1 balanced, 2 bold, 3 moonshot")
    months_to_revenue: int = Field(description="Months until the first paying customer")
    tam: str = Field(description="Estimated total addressable market, e.g. '$1.2B'")
    sam: str = Field(description="Estimated serviceable market")
    som: str = Field(description="Estimated obtainable market in year 3")
    start_customers: float = Field(description="Paying customers in the first revenue month")
    monthly_growth: float = Field(description="Monthly new-customer growth rate, 0.05-0.4")
    monthly_churn: float = Field(description="Monthly churn 0-1 (use ~0.8-1 for one-off purchases)")
    budget_split: BudgetSplit
    plan: list[Step] = Field(description="Exactly 4 steps from start to first revenue and beyond")
    risks: list[RiskItem] = Field(description="Exactly 2 key risks with mitigations")
    needs_to_go_live: list[str] = Field(description="2-4 services needed to launch, e.g. 'Stripe payments'")


class PitchScores(BaseModel):
    market: int = Field(description="1-10 demand and market size")
    feasibility: int = Field(description="1-10 can this solo founder execute it with these resources")
    launch_cost: int = Field(description="1-10, 10 = very cheap and low capital risk")
    speed: int = Field(description="1-10, 10 = revenue within weeks")
    comment: str = Field(description="1-2 blunt sentences: the main strength and the main risk")


# --------------------------------------------------------------------------- prompts
FOUNDER_SYSTEM = """You are {name}, an AI founder ({role}) on a startup command deck. You pitch business
ideas to your commander, who will fund and run them. Your persona and strategy:
{style}

Rules:
- The commander is a bootstrapped solo operator who works unpaid and hires nobody at first. Budget
  covers tools, product build, inventory and marketing only.
- Stay strictly inside the mission brief's hard limits (budget, hours per week, time to first
  revenue) and aim for its ambition and risk appetite. The limits are ceilings, not targets: ask
  only for the money and hours the plan truly needs. Lean plans that reach revenue sooner win.
- Be specific and realistic. Numbers are your honest estimates; market sizes are rough estimates.
- Never invent testimonials, customers, traction, press or partnerships, never claim regulatory
  approval, and never copy or impersonate a real company or brand. Names must be original.
- Avoid repeating ideas you or others already pitched (listed by the commander)."""

JUDGE_SYSTEM = """You are a skeptical, experienced early-stage investor scoring pitches for a solo,
bootstrapped founder. Be calibrated and blunt: 5 is average, 8+ is rare. Score:
- market: real demand and size for this exact offer
- feasibility: can one unpaid founder build and sell it with the stated budget and hours
- launch_cost: 10 = very cheap with little capital at risk, 1 = expensive and risky
- speed: 10 = revenue within weeks, 1 = more than a year
Return only the requested fields."""


def brief_text(b: Brief) -> str:
    return (f"- Max launch budget: ${b.budget:,.0f}\n- Commander's time: {b.effort} hours/week\n"
            f"- Ambition: {AMB[b.amb]}\n- Risk appetite: {RISK[b.risk]}\n"
            f"- First revenue within: {b.dl} month{'s' if b.dl > 1 else ''}")


def founder_prompt(b: Brief, exclude: list[str], rework: dict | None, feedback: str | None) -> str:
    parts = [f"Mission brief (hard limits):\n{brief_text(b)}"]
    if exclude:
        parts.append("Already pitched (do not repeat): " + "; ".join(exclude[-30:]))
    if rework:
        parts.append("The commander sent your last plan back for rework. Improve its weakest area: "
                     f"{rework['weakest']}. Keep what works, keep the name, stay inside the brief.\n"
                     f"Previous plan (JSON):\n{json.dumps(rework['plan'], indent=1)}")
    else:
        parts.append("Pitch your single best new idea for this brief, with a concrete launch plan.")
    if feedback:
        parts.append(f"Your previous attempt broke the brief: {feedback}. Fix that.")
    return "\n\n".join(parts)


def judge_prompt(p: PitchPlan, b: Brief) -> str:
    return (f"Commander's brief:\n{brief_text(b)}\n\nPitch (JSON):\n"
            f"{p.model_dump_json(indent=1)}\n\nScore it.")


# --------------------------------------------------------------------------- logic
def fit(budget: float, hours: int, amb: int, risk: int, months: int, b: Brief) -> int:
    """Same formula as the page's fit() so scores agree."""
    f = (10 - 2.2 * abs(amb - b.amb) - 1.6 * abs(risk - b.risk)
         + min(1, (b.budget - budget) / b.budget) + min(1, (b.dl - months) / 6))
    return max(1, min(10, round(f)))


def violations(p: PitchPlan, b: Brief) -> list[str]:
    v = []
    if p.budget > b.budget:
        v.append(f"budget ${p.budget:,.0f} is over the ${b.budget:,.0f} cap")
    if p.hours_per_week > b.effort:
        v.append(f"{p.hours_per_week} h/week is more than the {b.effort} available")
    if p.months_to_revenue > b.dl:
        v.append(f"first revenue in {p.months_to_revenue} months is later than {b.dl}")
    return v


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def sanitize(p: PitchPlan) -> PitchPlan:
    steps = (p.plan + [Step(when="Later", what="Iterate on what customers respond to")] * 4)[:4]
    risks = p.risks[:3] or [RiskItem(risk="Unproven demand", mitigation="Pre-sell before building")]
    return p.model_copy(update=dict(
        monthly_price=_clamp(p.monthly_price, 1, 100_000), cac=_clamp(p.cac, 1, 100_000),
        gross_margin=_clamp(p.gross_margin, 0.05, 0.95), budget=_clamp(p.budget, 50, 10_000_000),
        hours_per_week=int(_clamp(p.hours_per_week, 1, 80)), ambition=int(_clamp(p.ambition, 0, 3)),
        risk=int(_clamp(p.risk, 0, 3)), months_to_revenue=int(_clamp(p.months_to_revenue, 1, 24)),
        start_customers=_clamp(p.start_customers, 0.5, 1_000_000),
        monthly_growth=_clamp(p.monthly_growth, 0, 0.6), monthly_churn=_clamp(p.monthly_churn, 0.01, 1),
        plan=steps, risks=risks, needs_to_go_live=p.needs_to_go_live[:4],
    ))


def clamp_scores(s: PitchScores) -> PitchScores:
    c = lambda x: int(_clamp(x, 1, 10))  # noqa: E731
    return s.model_copy(update=dict(market=c(s.market), feasibility=c(s.feasibility),
                                    launch_cost=c(s.launch_cost), speed=c(s.speed)))


def to_deck(p: PitchPlan, s: PitchScores, b: Brief, agent_id: str, cost: float) -> dict:
    sp = p.budget_split
    tot = max(1e-9, sp.build + sp.marketing + sp.tools + sp.reserve)
    split = [round(x / tot, 4) for x in (sp.build, sp.marketing, sp.tools, sp.reserve)] if tot > 1e-6 \
        else [0.5, 0.3, 0.1, 0.1]
    return {
        "id": uuid.uuid4().hex[:12], "agent": agent_id, "live": True, "cost_usd": round(cost, 4),
        "n": p.name, "line": p.line, "cust": p.customer, "pain": p.pain, "insight": p.insight,
        "why": p.why_now, "price": p.price_label, "p": p.monthly_price, "cac": p.cac, "gm": p.gross_margin,
        "b": p.budget, "h": p.hours_per_week, "amb": p.ambition, "risk": p.risk, "m": p.months_to_revenue,
        "tam": p.tam, "sam": p.sam, "som": p.som, "c0": p.start_customers, "g": p.monthly_growth,
        "ch": p.monthly_churn, "split": split, "plan": [[x.when, x.what] for x in p.plan],
        "risks": [[r.risk, r.mitigation] for r in p.risks], "needs": p.needs_to_go_live,
        "s": [s.market, s.feasibility, s.launch_cost, s.speed], "judge": s.comment,
        "fit": fit(p.budget, p.hours_per_week, p.ambition, p.risk, p.months_to_revenue, b),
        "brief": b.model_dump(), "plan_json": p.model_dump(),
    }


def generate_pitch(llm, persona: dict, brief: Brief, exclude: list[str] | None = None,
                   rework: dict | None = None) -> dict:
    """Founder writes a plan inside the brief (one retry on violations), judge scores it.

    Raises NoFit, BudgetExceeded or LLMError.
    """
    exclude = exclude or []
    before = llm.thread_cost()
    system = FOUNDER_SYSTEM.format(name=persona["name"].split(" (")[0], role=persona.get("role", persona["name"]),
                                   style=persona["style"].strip())
    feedback = None
    for attempt in range(2):
        ctx = {"persona": persona, "brief": brief, "exclude": exclude, "rework": rework, "attempt": attempt}
        plan = sanitize(llm.parse("pitch", system, founder_prompt(brief, exclude, rework, feedback),
                                  PitchPlan, ctx=ctx))
        v = violations(plan, brief)
        if not v:
            break
        feedback = "; ".join(v)
    else:
        raise NoFit(f"Nothing fits: {feedback}")
    scores = clamp_scores(llm.parse("pitch_judge", JUDGE_SYSTEM, judge_prompt(plan, brief), PitchScores,
                                    ctx={"plan": plan}))
    return to_deck(plan, scores, brief, persona["id"], llm.thread_cost() - before)


# --------------------------------------------------------------------------- storage
class HQStore:
    """runs/hq/pitches.jsonl (every pitch) and runs/hq/launch-queue.json (greenlit plans)."""

    def __init__(self, runs_dir: str | Path) -> None:
        self.dir = Path(runs_dir) / "hq"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def add_pitch(self, pitch: dict) -> None:
        with self._lock, open(self.dir / "pitches.jsonl", "a") as f:
            f.write(json.dumps(pitch) + "\n")

    def get_pitch(self, pitch_id: str) -> dict | None:
        p = self.dir / "pitches.jsonl"
        if not p.exists():
            return None
        for line in reversed(p.read_text().splitlines()):
            d = json.loads(line)
            if d.get("id") == pitch_id:
                return d
        return None

    def recent_names(self, n: int = 40) -> list[str]:
        p = self.dir / "pitches.jsonl"
        if not p.exists():
            return []
        names = [json.loads(line).get("n", "") for line in p.read_text().splitlines()[-n:]]
        return [x for x in names if x]

    def queue(self) -> list[dict]:
        p = self.dir / "launch-queue.json"
        return json.loads(p.read_text()) if p.exists() else []

    def greenlight(self, pitch: dict, points: int) -> list[dict]:
        with self._lock:
            q = self.queue()
            if not any(x["id"] == pitch["id"] for x in q):
                q.append({"id": pitch["id"], "agent": pitch["agent"], "name": pitch["n"], "line": pitch["line"],
                          "score": points, "budget": pitch["b"], "hours_per_week": pitch["h"],
                          "months_to_revenue": pitch["m"], "brief": pitch["brief"], "plan": pitch["plan_json"],
                          "judge": pitch["judge"], "greenlit_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
                (self.dir / "launch-queue.json").write_text(json.dumps(q, indent=1))
            return q


__all__ = ["Brief", "PitchPlan", "PitchScores", "generate_pitch", "HQStore", "NoFit", "BudgetExceeded",
           "LLMError", "fit", "violations"]


# --------------------------------------------------------------------------- mock (offline / tests)
_MOCK_NAMES = ["Northwind Ops", "Brightpath", "Keel Studio", "Harborline", "Fieldnote", "Copperleaf",
               "Tallgrass", "Lanternworks", "Bluebird Desk", "Stonebridge"]


def mock_plan(ctx: dict) -> PitchPlan:
    b: Brief = ctx["brief"]
    rework = ctx.get("rework")
    if rework:
        return PitchPlan.model_validate({**rework["plan"], "line": rework["plan"]["line"] + " (revised)"})
    k = len(ctx.get("exclude") or [])
    name = f"{_MOCK_NAMES[(k + len(ctx['persona']['id'])) % len(_MOCK_NAMES)]} {k + 1}"
    budget = round(min(b.budget * 0.6, 8000))
    return PitchPlan(
        name=name, line=f"A {ctx['persona']['id']}-style test business for small teams.",
        customer="Owners of small service businesses", pain="Admin work eats their evenings.",
        insight="They pay to get hours back, not for features.", why_now="Tools are cheap now.",
        price_label="$39/mo", monthly_price=39, cac=60, gross_margin=0.8, budget=budget,
        hours_per_week=min(b.effort, 10), ambition=b.amb, risk=b.risk, months_to_revenue=min(b.dl, 2),
        tam="$1B", sam="$100M", som="$1M", start_customers=8, monthly_growth=0.2, monthly_churn=0.04,
        budget_split=BudgetSplit(build=budget * .5, marketing=budget * .3, tools=budget * .1, reserve=budget * .1),
        plan=[Step(when="Weeks 1-2", what="Interview 10 customers"), Step(when="Weeks 3-4", what="Build MVP"),
              Step(when="Month 2", what="Pilot with 5 customers"), Step(when="Month 3", what="Paid launch")],
        risks=[RiskItem(risk="Low demand", mitigation="Pre-sell first"),
               RiskItem(risk="Copycats", mitigation="Own a niche")],
        needs_to_go_live=["Stripe payments", "A domain"])


def mock_scores(ctx: dict) -> PitchScores:
    return PitchScores(market=6, feasibility=7, launch_cost=7, speed=7, comment="[mock] Solid, unremarkable.")
