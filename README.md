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

## BizArena HQ (office game)
`bizarena/web/static/office.html` is a gamified view of the agents. The four founders walk
between their desks, the whiteboard, the coffee machine and the planning table, then come to
**your desk** to pitch an idea with a full launch plan, budget, time to first revenue, risks,
what it needs to go live, and a judge's score. You **greenlight** it (the agent scores points and
the idea joins the "ready to launch" shortlist), send it back for **rework**, or **pass**.
Keyboard: G / R / P.

It currently replays realistic sample ideas written for the demo. Open the file directly in a
browser, or run `bizarena serve` and visit `/office`. Wiring it to live Claude agents is the
next step.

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
default) and effort. Each real run makes roughly 60–150 API calls. The CLI and dashboard show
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
