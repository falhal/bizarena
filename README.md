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
| `bizarena/web/` | FastAPI and a single-page dashboard |

## Next steps (not built)
Real-world launches (landing pages, Stripe, ads) are intentionally out of scope. A natural next
step is to take the report's top ideas and have an agent build landing pages for them, with
human approval before anything is published or spends money.
