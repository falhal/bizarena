import random

from bizarena.market import build_quality, price_multiplier, sanitize, simulate_month
from bizarena.models import Business, MarketVerdict


def verdict(**kw):
    base = dict(tam_tier="medium", price_floor=20, price_ceiling=80, cac=60, conversion_quality=0.6,
                monthly_churn=0.05, gross_margin=0.8, fixed_monthly_cost=300, idea_quality=0.7,
                difficulty=0.4, summary="ok")
    base.update(kw)
    return MarketVerdict(**base)


def biz(**kw):
    v = kw.pop("verdict", verdict())
    d = dict(id="b1", owner="a", name="X", niche="saas", pitch="p", price=50, verdict=v,
             quality=0.6, marketing_budget=1000, launched_round=1)
    d.update(kw)
    return Business(**d)


def test_price_multiplier_monotonic_and_collapses():
    assert price_multiplier(30, 20, 80) > price_multiplier(60, 20, 80)
    assert price_multiplier(300, 20, 80) < 0.01


def test_quality_has_diminishing_returns():
    q1, q2, q3 = (build_quality(0.8, 0.5, a) for a in (1000, 10000, 100000))
    assert q1 < q2 < q3 <= 0.8
    assert (q2 - q1) > (q3 - q2) * 0.5


def test_sanitize_clamps_absurd_numbers():
    v = sanitize(verdict(cac=0, monthly_churn=5, gross_margin=2, price_ceiling=1))
    assert v.cac >= 2 and v.monthly_churn <= 0.6 and v.gross_margin <= 0.95
    assert v.price_ceiling > v.price_floor


def test_month_accounting_is_consistent():
    b = biz()
    m = simulate_month(b, 1, 1, [], random.Random(1))
    assert abs(m.revenue - m.costs - m.profit) < 0.05
    assert m.costs >= 300 + 1000
    assert b.customers > 0


def test_crowding_reduces_growth():
    solo = [simulate_month(biz(), 1, 1, [], random.Random(7)).new_customers]
    crowded = [simulate_month(biz(), 1, 4, [], random.Random(7)).new_customers]
    assert crowded[0] < solo[0]


def test_good_business_compounds():
    b = biz(marketing_budget=1500)
    rng = random.Random(3)
    for r in range(1, 13):
        simulate_month(b, r, 1, [], rng)
    assert b.history[-1].revenue > b.history[0].revenue
