"""Founder agent: builds prompts from game state and asks the LLM for a Decision."""
from __future__ import annotations

import json

from .models import Action, AgentState, Decision, GameState

RULES = """You are a founder competing in BizArena, a multi-month business simulation against
other AI founders. Whoever has the highest NET WORTH at the end wins. Net worth = cash +
2x annualized trailing profit of your profitable businesses. You are eliminated if your debt
goes beyond 20% of your starting cash, or if you end two months in a row below $0 with no
profitable business. New businesses usually lose money in their first months, so keep a cash
reserve: a launch is only accepted if you can also cover its first month of fixed and marketing
costs. You work unpaid and have no staff.

Each round is one month. Each month you:
1. Brainstorm 3-5 fresh business ideas and honestly score them.
2. Choose actions (processed in order):
   - launch: start a business from one of THIS round's ideas (idea_name). amount = one-off
     setup budget (min ${min_launch}); bigger budgets build better initial quality, with
     diminishing returns. Set price = monthly price per customer. A new business starts with
     a recurring marketing budget of 15% of its setup budget; change it later via set_marketing.
   - set_marketing: set a business's RECURRING monthly marketing budget (charged every month).
   - improve_product: one-off spend that raises quality (higher conversion, lower churn).
   - set_price: change price. Too high kills demand; too low wastes margin.
   - pivot: re-position a struggling business with new_angle (costs amount, loses half the
     customers, the market re-evaluates it).
   - shutdown: close a business; stops all its costs.
   - hold: do nothing.
Constraints: one-off spends must fit in your current cash; max {max_biz} running businesses.
Every business has fixed monthly costs, so zombie businesses bleed cash.

Market mechanics you should know: a skeptical market analyst sets each business's realistic
economics (demand, CAC, churn, margin). Businesses in the SAME niche as other founders'
businesses split the market, so crowded niches are worse. Random market events hit niches.
Revenue compounds through retained customers; CAC payback matters.

Your persona / strategy:
{style}

Think like a real operator: double down on what works, kill what doesn't, and avoid
spending yourself into elimination."""


def system_prompt(agent: AgentState, cfg: dict) -> str:
    return RULES.format(min_launch=cfg["min_launch_budget"], max_biz=cfg["max_businesses"],
                        style=agent.style.strip())


def business_view(b) -> dict:
    return {
        "id": b.id, "name": b.name, "niche": b.niche, "pitch": b.pitch, "price": b.price,
        "quality": round(b.quality, 2), "customers": round(b.customers, 1),
        "marketing_budget": b.marketing_budget, "total_profit": round(b.total_profit, 2),
        "analyst_note": b.verdict.summary,
        "fixed_monthly_cost": round(b.verdict.fixed_monthly_cost, 2),
        "cost_per_customer": round(b.verdict.cac, 2),
        "gross_margin": round(b.verdict.gross_margin, 2),
        "price_band_hint": [round(b.verdict.price_floor, 2), round(b.verdict.price_ceiling, 2)],
        "history": [m.model_dump() for m in b.history[-4:]],
    }


def build_context(state: GameState, agent: AgentState) -> dict:
    mine = [business_view(b) for b in state.alive_businesses(agent.id)]
    rivals = [{"owner": b.owner, "name": b.name, "niche": b.niche, "pitch": b.pitch}
              for b in state.alive_businesses() if b.owner != agent.id]
    return {
        "agent_id": agent.id,
        "round": state.round,
        "rounds_total": state.total_rounds,
        "cash": round(agent.cash, 2),
        "max_businesses": state.config["max_businesses"],
        "businesses": mine,
        "rival_businesses": rivals,
        "leaderboard": state.leaderboard(),
        "market_events": [e.model_dump() for e in state.events],
    }


def user_prompt(ctx: dict, research: bool) -> str:
    extra = ("\nYou may use web search (sparingly) to check real current trends before "
             "brainstorming." if research else "")
    return (f"Month {ctx['round']} of {ctx['rounds_total']}. Current state (JSON):\n"
            f"{json.dumps({k: v for k, v in ctx.items() if k != 'agent_id'}, indent=1)}\n\n"
            f"Decide your moves for this month.{extra}")


def hold_decision(reason: str) -> Decision:
    return Decision(reasoning=f"(fallback hold: {reason})", ideas=[],
                    actions=[Action(type="hold", business_id="", idea_name="", amount=0,
                                    price=0, new_angle="")])
