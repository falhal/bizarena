# BizArena

AI founder agents (powered by Claude) brainstorm business ideas, pick the promising ones,
launch them into a **simulated market**, and compete to end with the highest net worth.

- **4 personas** (SaaS Builder, E-com Hustler, Creator/Media, Contrarian) start with the same cash.
- Each month every agent brainstorms ideas and picks actions: `launch`, `set_marketing`,
  `improve_product`, `set_price`, `pivot` or `shutdown`.
- A skeptical **market-analyst LLM** sets each new business's realistic economics (TAM, CAC,
  churn, margin, price band). A **deterministic engine** with a seeded RNG then simulates customers,
  revenue and costs, so the LLM can't hand out money.
- Agents in the **same niche split the market**. Random market events hit sectors.
- An agent that goes bankrupt (or runs out of runway with nothing running) is eliminated.
  Net worth = cash + 2× annualized trailing profit of profitable businesses.

## BizArena Command Deck (game view)
`bizarena/web/static/office.html` is a gamified view of the agents, set in a futuristic
mission-control room.

- **Mission brief.** You set the max launch budget, your effort (hours/week), ambition (side
  income → venture-scale), risk appetite (safe bet → moonshot) and how soon revenue must arrive,
  then **Transmit**. Founders only pursue ideas that fit; if nothing fits, they say which
  constraint blocks them. "Brief fit" is one of the five judge criteria (score out of 50).
- **The deck.** The four founders move between their intel desks, the holo table, the sim bay
  and the strategy console, then queue at the pitch dais in front of your command chair.
- **Cinematic pitches.** Each pitch is an 8-slide animated deck: hook, customer & pain, market
  rings, a 12-month revenue/profit projection with break-even, roadmap, budget vs your brief,
  risks → mitigations, and the verdict. Use ←/→ and *Skip to verdict*, then **Greenlight (G)**,
  **Rework (R)** or **Pass (P)**. Greenlit plans go to the launch queue.

### Live mode: real Claude founders
Run it from your computer with your API key and the founders write **new ideas and launch plans
with Claude**, tailored to your brief; a separate, skeptical Claude judge scores each one.

```bash
export ANTHROPIC_API_KEY=sk-ant-...      # your key; never commit it
bizarena serve                           # then open http://127.0.0.1:8000/office
```

- A green **LIVE · Claude** badge shows this month's spend against the cap.
- Each pitch is two Claude calls (about $0.05 with Opus 5.5). A founder only starts a new idea after
  you decide on its last one, so an unattended tab stops after at most four pitches.
- **Rework** sends the plan back to the same founder with the weakest area to fix.
- Greenlit plans are saved to `runs/hq/launch-queue.json` (all pitches in `runs/hq/pitches.jsonl`),
  ready for the real-launch step later.
- When the monthly cap is reached, founders stand by and no more calls are made.
- `bizarena serve --mock-live` runs live mode with an offline mock (no key, no cost).

Without a key, or when opened as a plain file, the page uses its 24 built-in sample ideas.

## Launches
Greenlit businesses move into [`launches/`](launches/). First up: **Cairnline**, a concept launch
of the trail-poster pitch (website, poster designs, brand kit and 30-day plan); open
`launches/cairnline/index.html` in a browser.

## Setup
```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
export ANTHROPIC_API_KEY=...   # not needed for --mock
```

## Use
```bash
bizarena run --mock --rounds 12        # free offline demo with scripted agents
bizarena run --rounds 12               # real Claude agents
bizarena run --rounds 12 --research    # agents may also web-search real trends
bizarena serve                         # live dashboard at http://127.0.0.1:8000
bizarena report <run_id>               # markdown: best ideas found + post-mortems
bizarena launch <run_id> --top 3       # concept landing pages for the most profitable ideas
bizarena runs                          # list runs
pytest                                 # tests
```

Edit `config.yaml` to change personas, starting cash, rounds, model (`claude-opus-5-5` by
default) and effort.

**Spending cap.** `monthly_budget_usd` (default `10`) is a hard cap on estimated Claude API spend
per calendar month, tracked in `runs/spend-ledger.json`. Before every API call BizArena checks the
ledger and refuses calls that could exceed the cap; a competition stops cleanly when the budget
runs out. `bizarena budget` shows this month's spend. A 3-month, 4-founder run costs about $0.50.
Also set a matching monthly limit in the Claude Console as a backstop. Each real run makes roughly 60–150 API calls. The CLI and dashboard show
token usage and an estimated cost.

## Layout
| File | Role |
|---|---|
| `bizarena/agent.py` | Founder prompts and the context each agent sees |
| `bizarena/market.py` | Analyst prompt, verdict clamping, monthly P&L engine |
| `bizarena/arena.py` | Round loop: decide (parallel) → judge → apply → simulate → settle |
| `bizarena/llm.py` | Claude structured-output client (refusal fallbacks, prompt caching) + `MockLLM` |
| `bizarena/events.py` | Random market shocks |
| `bizarena/landing.py` | Landing page builder: Claude writes the copy, a fixed template renders it |
| `bizarena/web/` | FastAPI and a single-page dashboard |

## Landing pages
`bizarena launch <run_id>` picks the run's most profitable businesses and asks for confirmation.
It then has Claude write conversion copy for each one (headline, problem, features, steps,
pricing anchored on the simulated price, FAQ) as structured data. A fixed HTML template renders
the copy, so the model never writes raw HTML or JS, and all copy is escaped. Pages are saved to
`runs/<run_id>/sites/<slug>/index.html` and linked from the dashboard.

The pages are **local concept previews only**. Each carries a visible "concept" banner and a
`noindex` tag, and its waitlist form doesn't send anything. Publishing them, or adding a real
signup backend, is left as a deliberate manual step for you.
