"""Landing page builder: turns the best simulated businesses into static concept landing pages.

Claude writes the copy as structured data and a fixed template renders it. That keeps the
pages consistent and safe: no model-written HTML or JS. Pages are written locally only and
carry a visible "concept" banner. Nothing is published, and the signup form collects nothing.
"""
from __future__ import annotations

import html
import json
import re
from pathlib import Path

from pydantic import BaseModel, Field

from .models import Business, GameState


class Feature(BaseModel):
    title: str = Field(description="2-5 words")
    body: str = Field(description="One or two sentences, concrete benefit")


class Tier(BaseModel):
    name: str
    price: float = Field(description="USD price per period")
    period: str = Field(description="e.g. 'month', 'year', 'one-time'")
    features: list[str] = Field(description="3-5 short bullet points")
    highlighted: bool = Field(description="True for the single recommended tier")


class FAQ(BaseModel):
    question: str
    answer: str


class LandingCopy(BaseModel):
    tagline: str = Field(description="3-6 word tagline shown next to the brand name")
    headline: str = Field(description="Benefit-driven hero headline, max ~10 words")
    subheadline: str = Field(description="One or two sentences: who it's for and the outcome")
    audience: str = Field(description="The specific target customer, a few words")
    problem: str = Field(description="2-3 sentences naming the pain the customer feels today")
    features: list[Feature] = Field(description="Exactly 3 or 4 features")
    how_it_works: list[str] = Field(description="3 short steps")
    pricing: list[Tier] = Field(description="1-3 tiers anchored on the simulated price")
    faq: list[FAQ] = Field(description="3-5 honest FAQs, including one objection")
    cta: str = Field(description="Call-to-action button text, 2-4 words")


SYSTEM = """You are a senior conversion copywriter. You write landing page copy for early-stage
businesses that are testing demand with a waitlist. Write clear, specific, honest copy for the
exact target customer: no hype words ("revolutionary", "game-changing"), no invented statistics,
testimonials, customer logos, awards or press mentions, and no claims of regulatory approval.
Use the business's real price as the anchor for the main pricing tier. The page is a concept for
a fictional business, so never reference or imitate a real company or brand."""

ACCENTS = {  # niche -> accent color (a validated categorical slot, light mode)
    "saas": "#257de0", "fintech": "#6a4ce2", "education": "#00b894", "ecommerce": "#f47230",
    "food": "#ec4647", "health": "#008a17", "media": "#ee7fac", "services": "#257de0",
    "marketplace": "#f2a600", "other": "#6a4ce2",
}


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "site"


def top_businesses(state: GameState, n: int) -> list[Business]:
    ranked = sorted((b for b in state.businesses if b.total_profit > 0),
                    key=lambda b: b.total_profit, reverse=True)
    return ranked[:n]


def brief(b: Business, state: GameState) -> str:
    last = b.last
    return json.dumps({
        "name": b.name,
        "niche": b.niche,
        "pitch": b.pitch,
        "monthly_price_usd": b.price,
        "price_band_customers_accept": [b.verdict.price_floor, b.verdict.price_ceiling],
        "market_analyst_notes": b.verdict.summary,
        "simulated_customers_after_test": round(last.customers) if last else 0,
        "founder_style": state.agent(b.owner).style.strip(),
    }, indent=1)


def user_prompt(b: Business, state: GameState) -> str:
    return (f"Write the landing page copy for this business. It did well in a market simulation "
            f"and we now want to test real demand with a waitlist page.\n\n{brief(b, state)}")


def mock_copy(b: Business) -> LandingCopy:
    p = b.price
    return LandingCopy(
        tagline=f"Better {b.niche}, simply",
        headline=f"{b.name}: the easier way to get it done",
        subheadline=b.pitch,
        audience=f"{b.niche} customers",
        problem="Today this takes too long, costs too much and nobody owns it. That's the gap we close.",
        features=[Feature(title="Fast setup", body="Up and running in minutes, not weeks."),
                  Feature(title="Fair pricing", body="One clear monthly price. Cancel anytime."),
                  Feature(title="Built for you", body="Designed around the way you already work.")],
        how_it_works=["Join the waitlist", "Get early access", "See results in your first week"],
        pricing=[Tier(name="Starter", price=round(p * 0.6, 2), period="month",
                      features=["Core features", "Email support", "1 user"], highlighted=False),
                 Tier(name="Pro", price=p, period="month",
                      features=["Everything in Starter", "Priority support", "Up to 5 users"], highlighted=True)],
        faq=[FAQ(question="When can I start?", answer="We are onboarding waitlist members in small batches."),
             FAQ(question="Can I cancel?", answer="Yes, anytime. No contracts."),
             FAQ(question="Why not just use a spreadsheet?",
                 answer="You can! We exist for when that stops scaling.")],
        cta="Join the waitlist",
    )


def _e(s: object) -> str:
    return html.escape(str(s), quote=True)


def _price(v: float) -> str:
    return f"${v:,.0f}" if v == int(v) else f"${v:,.2f}"


def render(b: Business, c: LandingCopy, owner_name: str) -> str:
    accent = ACCENTS.get(b.niche, "#257de0")
    features = "".join(f'<div class="card"><h3>{_e(f.title)}</h3><p>{_e(f.body)}</p></div>' for f in c.features[:4])
    steps = "".join(f'<li><span class="n">{i}</span>{_e(s)}</li>' for i, s in enumerate(c.how_it_works[:4], 1))
    tiers = "".join(
        f'<div class="tier{" hl" if t.highlighted else ""}">'
        f'{"<div class=badge>Recommended</div>" if t.highlighted else ""}'
        f'<h3>{_e(t.name)}</h3><div class="price">{_e(_price(t.price))}<span>/{_e(t.period)}</span></div>'
        f'<ul>{"".join(f"<li>{_e(x)}</li>" for x in t.features[:6])}</ul></div>'
        for t in c.pricing[:3])
    faq = "".join(f"<details><summary>{_e(q.question)}</summary><p>{_e(q.answer)}</p></details>" for q in c.faq[:6])
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_e(b.name)} | {_e(c.tagline)}</title>
<meta name="description" content="{_e(c.subheadline)}">
<meta name="robots" content="noindex">
<style>
:root {{ --accent: {accent}; --ink: #191919; --muted: #5f5f5f; --line: #e6e6e3; --bg: #ffffff; --soft: #f6f6f4; }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; font: 17px/1.6 system-ui, -apple-system, "Segoe UI", sans-serif; color: var(--ink); background: var(--bg); }}
.wrap {{ max-width: 1040px; margin: 0 auto; padding: 0 24px; }}
.concept {{ background: #191919; color: #efefef; font-size: 13px; text-align: center; padding: 8px 12px; }}
nav {{ display: flex; align-items: center; justify-content: space-between; padding: 20px 0; }}
.brand {{ font-weight: 700; font-size: 20px; }} .brand small {{ font-weight: 400; color: var(--muted); font-size: 14px; margin-left: 8px; }}
.btn {{ display: inline-block; background: var(--accent); color: #fff; border: 0; border-radius: 10px; padding: 12px 20px;
  font: inherit; font-weight: 600; text-decoration: none; cursor: pointer; }}
.btn:hover {{ filter: brightness(.93); }}
.hero {{ padding: 64px 0 56px; text-align: center; }}
.hero h1 {{ font-size: clamp(34px, 5vw, 54px); line-height: 1.1; margin: 0 auto 18px; max-width: 820px; letter-spacing: -.02em; }}
.hero p {{ font-size: 20px; color: var(--muted); max-width: 640px; margin: 0 auto 28px; }}
.for {{ display: inline-block; font-size: 13px; font-weight: 600; color: var(--accent); border: 1px solid var(--line);
  border-radius: 999px; padding: 4px 12px; margin-bottom: 18px; }}
form {{ display: flex; gap: 8px; justify-content: center; flex-wrap: wrap; }}
input[type=email] {{ font: inherit; padding: 12px 14px; border: 1px solid var(--line); border-radius: 10px; min-width: 280px; }}
.note {{ font-size: 13px; color: var(--muted); margin-top: 10px; min-height: 1em; }}
section {{ padding: 56px 0; }} section.soft {{ background: var(--soft); }}
h2 {{ font-size: 30px; letter-spacing: -.01em; margin: 0 0 24px; text-align: center; }}
.problem {{ max-width: 720px; margin: 0 auto; font-size: 19px; color: var(--muted); text-align: center; }}
.grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 16px; }}
.card {{ background: var(--bg); border: 1px solid var(--line); border-radius: 14px; padding: 22px; }}
.card h3 {{ margin: 0 0 6px; font-size: 18px; }} .card p {{ margin: 0; color: var(--muted); font-size: 16px; }}
ol.steps {{ list-style: none; padding: 0; margin: 0 auto; max-width: 640px; }}
ol.steps li {{ display: flex; gap: 14px; align-items: center; padding: 12px 0; border-bottom: 1px solid var(--line); }}
.n {{ flex: none; width: 32px; height: 32px; border-radius: 50%; background: var(--accent); color: #fff; display: grid; place-items: center; font-weight: 700; }}
.tiers {{ display: flex; gap: 16px; justify-content: center; flex-wrap: wrap; }}
.tier {{ position: relative; width: 300px; border: 1px solid var(--line); border-radius: 14px; padding: 26px; background: var(--bg); }}
.tier.hl {{ border: 2px solid var(--accent); }}
.badge {{ position: absolute; top: -12px; left: 24px; background: var(--accent); color: #fff; font-size: 12px; font-weight: 600; border-radius: 999px; padding: 2px 10px; }}
.tier h3 {{ margin: 0 0 4px; }} .price {{ font-size: 36px; font-weight: 700; }} .price span {{ font-size: 15px; color: var(--muted); font-weight: 400; }}
.tier ul {{ padding-left: 20px; color: var(--muted); }}
.faq {{ max-width: 720px; margin: 0 auto; }}
details {{ border-bottom: 1px solid var(--line); padding: 14px 0; }} summary {{ cursor: pointer; font-weight: 600; }}
details p {{ color: var(--muted); margin: 8px 0 0; }}
.final {{ text-align: center; }}
footer {{ padding: 28px 0; color: var(--muted); font-size: 13px; text-align: center; border-top: 1px solid var(--line); }}
</style></head>
<body>
<div class="concept">Concept preview from a BizArena simulation. Not a real product yet; the form below doesn't collect anything.</div>
<div class="wrap">
  <nav><div class="brand">{_e(b.name)}<small>{_e(c.tagline)}</small></div><a class="btn" href="#join">{_e(c.cta)}</a></nav>
  <div class="hero">
    <div class="for">For {_e(c.audience)}</div>
    <h1>{_e(c.headline)}</h1>
    <p>{_e(c.subheadline)}</p>
    <form onsubmit="event.preventDefault(); this.nextElementSibling.textContent = 'Thanks! (Concept page: nothing was sent.)';">
      <input type="email" required placeholder="you@example.com" aria-label="Email"><button class="btn">{_e(c.cta)}</button>
    </form><div class="note"></div>
  </div>
</div>
<section class="soft"><div class="wrap"><h2>The problem</h2><p class="problem">{_e(c.problem)}</p></div></section>
<section><div class="wrap"><h2>What you get</h2><div class="grid">{features}</div></div></section>
<section class="soft"><div class="wrap"><h2>How it works</h2><ol class="steps">{steps}</ol></div></section>
<section><div class="wrap"><h2>Pricing</h2><div class="tiers">{tiers}</div></div></section>
<section class="soft"><div class="wrap"><h2>Questions</h2><div class="faq">{faq}</div></div></section>
<section id="join"><div class="wrap final"><h2>{_e(c.headline)}</h2>
  <form onsubmit="event.preventDefault(); this.nextElementSibling.textContent = 'Thanks! (Concept page: nothing was sent.)';">
    <input type="email" required placeholder="you@example.com" aria-label="Email"><button class="btn">{_e(c.cta)}</button>
  </form><div class="note"></div></div></section>
<footer>{_e(b.name)}: a concept by {_e(owner_name)}, generated in BizArena.</footer>
</body></html>
"""


def build_sites(state: GameState, llm, out_dir: Path, n: int = 3) -> list[dict]:
    """Generate landing pages for the top-n profitable businesses. Returns a manifest."""
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = []
    for b in top_businesses(state, n):
        copy = llm.parse("page", SYSTEM, user_prompt(b, state), LandingCopy,
                         ctx={"business": b})
        slug = slugify(b.name)
        d = out_dir / slug
        d.mkdir(exist_ok=True)
        (d / "index.html").write_text(render(b, copy, state.agent(b.owner).name))
        (d / "copy.json").write_text(copy.model_dump_json(indent=1))
        manifest.append({"slug": slug, "name": b.name, "niche": b.niche, "owner": b.owner,
                         "total_profit": round(b.total_profit, 2), "headline": copy.headline,
                         "path": f"{slug}/index.html"})
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=1))
    return manifest
