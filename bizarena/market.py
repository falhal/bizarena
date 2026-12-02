"""Market judge (LLM sets the economics) + deterministic monthly P&L engine."""
from __future__ import annotations

import math
import random

from .models import Business, MarketEvent, MarketVerdict, MonthStats

TAM_CUSTOMERS = {"small": 2_000, "medium": 20_000, "large": 200_000, "huge": 2_000_000}
CROWDING = 0.35  # each additional competitor in the same niche cuts reach by this factor

JUDGE_SYSTEM = """You are a skeptical, experienced market analyst for a business simulation.
Founders submit a business they are launching. Estimate the *realistic* unit economics a small,
bootstrapped team would face in today's market. Most new businesses fail: do not be generous.
Be calibrated:
- price_floor / price_ceiling are monthly USD per customer (for one-off products, use average
  monthly spend per active customer).
- cac is the realistic blended paid acquisition cost per customer in USD.
- monthly_churn: SaaS 0.02-0.08, consumer subscriptions 0.06-0.15, e-commerce repeat 0.15-0.4.
- idea_quality: 0.2 = derivative/weak, 0.5 = solid, 0.8+ = rare, clearly differentiated.
- tam_tier: the reachable customer pool for this exact offer, not the whole industry.
- fixed_monthly_cost: the founder works unpaid and hires nobody. Count only tools, hosting,
  insurance, licences and fees (typically $50-800/month). Labour or inventory needed to deliver
  each sale belongs in gross_margin, not in fixed costs.
Return only the requested fields."""


def judge_prompt(name: str, niche: str, pitch: str, price: float, competitors: list[str]) -> str:
    comp = "\n".join(f"- {c}" for c in competitors) or "- none yet"
    return (f"Business: {name}\nNiche: {niche}\nPitch: {pitch}\nLaunch price: ${price:.2f}/month\n"
            f"Other businesses already in this niche in the simulation:\n{comp}\n\n"
            "Give your verdict.")


def sanitize(v: MarketVerdict) -> MarketVerdict:
    """Clamp LLM-provided numbers into sane ranges so the engine can't be gamed."""
    clamp = lambda x, lo, hi: max(lo, min(hi, x))  # noqa: E731
    floor = clamp(v.price_floor, 0.5, 50_000)
    ceil = clamp(v.price_ceiling, floor * 1.1, 100_000)
    return v.model_copy(update=dict(
        price_floor=floor,
        price_ceiling=ceil,
        cac=clamp(v.cac, 2, 100_000),
        conversion_quality=clamp(v.conversion_quality, 0.05, 1),
        monthly_churn=clamp(v.monthly_churn, 0.01, 0.6),
        gross_margin=clamp(v.gross_margin, 0.05, 0.95),
        fixed_monthly_cost=clamp(v.fixed_monthly_cost, 30, 5_000),
        idea_quality=clamp(v.idea_quality, 0.05, 1),
        difficulty=clamp(v.difficulty, 0.05, 1),
    ))


def build_quality(idea_quality: float, difficulty: float, setup_budget: float) -> float:
    """Initial execution quality from idea quality and how much was spent building it."""
    scale = difficulty * 15_000 + 3_000
    return idea_quality * (0.45 + 0.55 * (1 - math.exp(-setup_budget / scale)))


def improve_quality(quality: float, difficulty: float, amount: float) -> float:
    scale = difficulty * 25_000 + 3_000
    return min(0.98, quality + (1 - quality) * 0.5 * (1 - math.exp(-amount / scale)))


def price_multiplier(price: float, floor: float, ceiling: float) -> float:
    """Demand multiplier vs price: ~1 at the midpoint, collapses above ceiling."""
    ref = (floor + ceiling) / 2
    mult = (ref / max(price, 0.01)) ** 1.5
    if price > ceiling:
        mult *= math.exp(-3 * (price - ceiling) / ceiling)
    return max(0.0, min(3.0, mult))


def event_mults(niche: str, events: list[MarketEvent]) -> tuple[float, float]:
    demand = cac = 1.0
    for e in events:
        if e.niche in ("all", niche):
            demand *= e.demand_mult
            cac *= e.cac_mult
    return demand, cac


def simulate_month(b: Business, rnd: int, competitors_in_niche: int, events: list[MarketEvent],
                   rng: random.Random) -> MonthStats:
    """Advance one business one month. Mutates b.customers and returns the month's stats."""
    v = b.verdict
    crowd = 1 / (1 + CROWDING * max(0, competitors_in_niche - 1))
    demand_m, cac_m = event_mults(b.niche, events)
    pm = price_multiplier(b.price, v.price_floor, v.price_ceiling)
    reach = TAM_CUSTOMERS[v.tam_tier] * crowd * demand_m
    cap = reach * (0.02 + 0.25 * b.quality * v.conversion_quality)  # attainable share

    eff_cac = v.cac * cac_m / max(0.05, (b.quality ** 0.5) * (0.5 + v.conversion_quality))
    paid = b.marketing_budget / eff_cac * min(pm, 1.5)
    # word of mouth from existing customers + a small capped trickle of discovery traffic
    discovery = min(reach * 0.0002, 40.0)
    organic = (b.customers * 0.03 + discovery) * b.quality * v.conversion_quality * min(pm, 1.5)
    noise = rng.lognormvariate(0, 0.25)
    headroom = max(0.0, 1 - b.customers / cap) if cap > 0 else 0.0
    new = (paid + organic) * noise * headroom

    churn_rate = min(0.9, v.monthly_churn * (1.35 - 0.7 * b.quality) * (1.2 if pm < 0.6 else 1.0))
    churned = b.customers * churn_rate
    b.customers = max(0.0, b.customers - churned + new)

    revenue = b.customers * b.price * min(demand_m, 1.5) ** 0.3
    costs = v.fixed_monthly_cost + b.marketing_budget + revenue * (1 - v.gross_margin)
    profit = revenue - costs
    b.total_profit += profit
    stats = MonthStats(round=rnd, customers=round(b.customers, 1), new_customers=round(new, 1),
                       churned=round(churned, 1), revenue=round(revenue, 2), costs=round(costs, 2),
                       profit=round(profit, 2))
    b.history.append(stats)
    return stats
