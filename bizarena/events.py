"""Random market shocks that hit sectors (or everyone) for a few months."""
from __future__ import annotations

import random

from .models import NICHES, MarketEvent

TEMPLATES = [
    ("Recession fears", "Consumers and SMBs tighten budgets.", "all", 0.8, 1.15),
    ("Ad platform price hike", "Paid ads get pricier across the board.", "all", 1.0, 1.35),
    ("Ad market slump", "Cheap ad inventory floods the market.", "all", 1.0, 0.75),
    ("Viral trend", "A social trend sends a wave of buyers into {n}.", "{n}", 1.5, 0.85),
    ("New regulation", "Compliance burden and buyer hesitation hit {n}.", "{n}", 0.75, 1.2),
    ("Big-tech entrant", "A giant launches a free competitor in {n}.", "{n}", 0.65, 1.3),
    ("AI tooling boom", "New AI tools make {n} products far more appealing.", "{n}", 1.35, 0.9),
    ("Funding frenzy", "Investors pour money into {n}; buyers are curious.", "{n}", 1.2, 1.1),
]


def maybe_new_event(rng: random.Random, chance: float = 0.4) -> MarketEvent | None:
    if rng.random() > chance:
        return None
    name, desc, niche, dm, cm = rng.choice(TEMPLATES)
    n = rng.choice(NICHES)
    niche = niche.replace("{n}", n)
    return MarketEvent(name=name, description=desc.replace("{n}", n), niche=niche,
                       demand_mult=dm, cac_mult=cm, rounds_left=rng.randint(2, 4))


def tick(events: list[MarketEvent]) -> list[MarketEvent]:
    out = []
    for e in events:
        e.rounds_left -= 1
        if e.rounds_left > 0:
            out.append(e)
    return out
