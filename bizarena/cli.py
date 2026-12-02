"""Command line: run a competition, serve the dashboard, write a report."""
from __future__ import annotations

import logging
from pathlib import Path

import typer
import yaml
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from .arena import Arena, new_game
from .llm import ClaudeLLM, MockLLM
from .models import GameState
from .store import RunStore, list_runs, load_state

app = typer.Typer(add_completion=False, help="BizArena: AI founders compete to build the most profitable businesses.")
console = Console()


def load_config(path: str) -> dict:
    return yaml.safe_load(Path(path).read_text())


def print_round(s: GameState) -> None:
    t = Table(title=f"Month {s.round}/{s.total_rounds}" + (" — FINAL" if s.status == "finished" else ""))
    for col in ("#", "Founder", "Net worth", "Cash", "Biz", "Monthly rev"):
        t.add_column(col, justify="right" if col not in ("Founder",) else "left")
    for i, r in enumerate(s.leaderboard(), 1):
        name = escape(r["name"]) + (" [red](OUT)[/red]" if r["eliminated"] else "")
        t.add_row(str(i), name, f"${r['net_worth']:,.0f}", f"${r['cash']:,.0f}", str(r["businesses"]),
                  f"${r['mrr']:,.0f}")
    console.print(t)
    for e in [e for e in s.log if e.round == s.round and e.kind in ("event", "action", "elimination")]:
        color = {"event": "yellow", "elimination": "red"}.get(e.kind, "cyan")
        console.print(f"  [{color}]{e.agent:>10}[/{color}] {escape(e.text)}")
    if hasattr(s, "usage") and s.usage.get("cost_usd"):
        console.print(f"  [dim]API calls {s.usage['calls']}, est. cost ${s.usage['cost_usd']:.2f}[/dim]")


@app.command()
def run(
    config: str = typer.Option("config.yaml", help="Config file"),
    rounds: int = typer.Option(None, help="Override number of rounds (months)"),
    seed: int = typer.Option(None, help="Override random seed"),
    mock: bool = typer.Option(False, help="Use the offline mock LLM (no API key, no cost)"),
    research: bool = typer.Option(False, help="Let agents use Claude web search when brainstorming"),
    run_id: str = typer.Option(None, help="Name for this run"),
) -> None:
    """Run a full competition."""
    logging.basicConfig(level=logging.WARNING)
    cfg = load_config(config)
    if rounds:
        cfg["rounds"] = rounds
    if seed is not None:
        cfg["seed"] = seed
    llm = MockLLM(seed=cfg["seed"]) if mock else ClaudeLLM(cfg["model"], cfg.get("effort", "medium"),
                                                           cfg.get("judge_effort", "low"))
    state = new_game(cfg, run_id)
    store = RunStore(cfg.get("runs_dir", "runs"), state.run_id)
    console.print(f"[bold]BizArena[/bold] run [green]{state.run_id}[/green] — {len(state.agents)} founders, "
                  f"{state.total_rounds} months, {'MOCK' if mock else cfg['model']}")
    final = Arena(state, llm, store, research=research, on_round=print_round).run()
    win = final.leaderboard()[0]
    console.print(f"\n[bold green]Winner: {win['name']} with net worth ${win['net_worth']:,.0f}[/bold green]")
    console.print(f"Usage: {llm.usage.to_dict()}")
    console.print(f"Report: bizarena report {final.run_id}   Dashboard: bizarena serve")


@app.command()
def serve(config: str = typer.Option("config.yaml"), host: str = "127.0.0.1", port: int = 8000) -> None:
    """Serve the live web dashboard."""
    import uvicorn

    from .web.app import create_app

    cfg = load_config(config)
    uvicorn.run(create_app(cfg.get("runs_dir", "runs")), host=host, port=port)


@app.command()
def runs(config: str = typer.Option("config.yaml")) -> None:
    """List runs."""
    for r in list_runs(load_config(config).get("runs_dir", "runs")):
        console.print(f"{r['run_id']}  month {r['round']}/{r['total_rounds']}  {r['status']}")


def render_report(s: GameState) -> str:
    lines = [f"# BizArena report — {s.run_id}", "",
             f"Months played: {s.round}/{s.total_rounds} ({s.status})", "", "## Final leaderboard", "",
             "| # | Founder | Net worth | Cash | Live businesses |", "|---|---|---|---|---|"]
    for i, r in enumerate(s.leaderboard(), 1):
        lines.append(f"| {i} | {r['name']}{' (OUT)' if r['eliminated'] else ''} | ${r['net_worth']:,.0f} | "
                     f"${r['cash']:,.0f} | {r['businesses']} |")
    ranked = sorted(s.businesses, key=lambda b: b.total_profit, reverse=True)
    lines += ["", "## Best business ideas (by lifetime profit)", ""]
    for b in [b for b in ranked if b.total_profit > 0][:10]:
        last = b.last
        lines += [f"### {b.name} — {b.niche} (by {s.agent(b.owner).name})",
                  f"- Pitch: {b.pitch}",
                  f"- Lifetime profit ${b.total_profit:,.0f}, invested ${b.total_invested:,.0f}, "
                  f"status {b.status}",
                  f"- Last month: {last.customers:,.0f} customers, revenue ${last.revenue:,.0f}, "
                  f"profit ${last.profit:,.0f}" if last else "- No months simulated",
                  f"- Price ${b.price}/mo, quality {b.quality:.2f}; analyst: {b.verdict.summary}", ""]
    if not any(b.total_profit > 0 for b in ranked):
        lines.append("_No business made a profit._")
    lines += ["", "## Post-mortems (biggest losers)", ""]
    for b in sorted(s.businesses, key=lambda b: b.total_profit)[:5]:
        if b.total_profit >= 0:
            break
        lines.append(f"- **{b.name}** ({b.niche}, {s.agent(b.owner).name}): lost ${-b.total_profit:,.0f}; "
                     f"{b.status}. Analyst: {b.verdict.summary}")
    if s.usage:
        lines += ["", f"_API usage: {s.usage}_"]
    return "\n".join(lines) + "\n"


@app.command()
def report(run_id: str, config: str = typer.Option("config.yaml")) -> None:
    """Write a markdown report (best ideas, post-mortems) for a run."""
    runs_dir = load_config(config).get("runs_dir", "runs")
    s = load_state(runs_dir, run_id)
    out = Path(runs_dir) / run_id / "report.md"
    out.write_text(render_report(s))
    console.print(out.read_text())
    console.print(f"[dim]Saved to {out}[/dim]")


if __name__ == "__main__":
    app()
