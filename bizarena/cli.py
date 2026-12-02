"""Command line: run a competition, serve the dashboard, write a report."""
from __future__ import annotations

import logging
from pathlib import Path

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from .arena import Arena, new_game
from .llm import BudgetExceeded
from .settings import has_api_key, load_config, make_ledger, make_llm
from .models import GameState
from .store import RunStore, list_runs, load_state

app = typer.Typer(add_completion=False, help="BizArena: AI founders compete to build the most profitable businesses.")
console = Console()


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
    llm = make_llm(cfg, mock)
    state = new_game(cfg, run_id)
    store = RunStore(cfg.get("runs_dir", "runs"), state.run_id)
    console.print(f"[bold]BizArena[/bold] run [green]{state.run_id}[/green] — {len(state.agents)} founders, "
                  f"{state.total_rounds} months, {'MOCK' if mock else cfg['model']}")
    final = Arena(state, llm, store, research=research, on_round=print_round).run()
    win = final.leaderboard()[0]
    console.print(f"\n[bold green]Winner: {win['name']} with net worth ${win['net_worth']:,.0f}[/bold green]")
    console.print(f"Usage: {llm.usage.to_dict()}")
    if not mock:
        led = make_ledger(cfg)
        console.print(f"[bold]API spend this month: ${led.spent():.2f} of ${led.cap:.2f} cap[/bold]")
    console.print(f"Report: bizarena report {final.run_id}   Dashboard: bizarena serve")


@app.command()
def serve(config: str = typer.Option("config.yaml"), host: str = "127.0.0.1", port: int = 8000,
          mock_live: bool = typer.Option(False, help="Live mode with the offline mock (no API key, no cost)")) -> None:
    """Serve the dashboard and the Command Deck (live Claude founders when ANTHROPIC_API_KEY is set)."""
    import uvicorn

    from .web.app import create_app

    cfg = load_config(config)
    led = make_ledger(cfg)
    if mock_live:
        console.print("[yellow]Command Deck: live mode with the offline mock (no API calls).[/yellow]")
    elif has_api_key():
        console.print(f"[green]Command Deck: LIVE with {cfg['model']}.[/green] API spend this month: "
                      f"${led.spent():.2f} of ${led.cap:.2f}")
    else:
        console.print("[yellow]Command Deck: no ANTHROPIC_API_KEY set, so it runs sample ideas.[/yellow]")
    console.print(f"Open http://{host}:{port}/office  (dashboard: http://{host}:{port}/)")
    app_ = create_app(cfg.get("runs_dir", "runs"), cfg, llm=make_llm(cfg, mock=True) if mock_live else None)
    uvicorn.run(app_, host=host, port=port)


@app.command()
def budget(config: str = typer.Option("config.yaml")) -> None:
    """Show this month's estimated Claude API spend against the cap."""
    led = make_ledger(load_config(config))
    console.print(f"{led.month()}: ${led.spent():.2f} spent of ${led.cap:.2f} "
                  f"(${led.remaining():.2f} left)")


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


@app.command()
def launch(
    run_id: str,
    top: int = typer.Option(3, help="How many of the most profitable businesses get a page"),
    config: str = typer.Option("config.yaml"),
    mock: bool = typer.Option(False, help="Use template copy instead of Claude (no API key, no cost)"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation prompt"),
) -> None:
    """Build concept landing pages for a run's top business ideas (local files only)."""
    from .landing import build_sites, top_businesses

    cfg = load_config(config)
    runs_dir = cfg.get("runs_dir", "runs")
    s = load_state(runs_dir, run_id)
    picks = top_businesses(s, top)
    if not picks:
        console.print("[yellow]No business in this run made a profit, so there's nothing to build.[/yellow]")
        raise typer.Exit(1)
    t = Table(title=f"Top {len(picks)} ideas from {run_id}")
    for col in ("Business", "Niche", "Founder", "Lifetime profit"):
        t.add_column(col)
    for b in picks:
        t.add_row(escape(b.name), b.niche, escape(s.agent(b.owner).name), f"${b.total_profit:,.0f}")
    console.print(t)
    if not mock:
        console.print(f"[dim]This makes {len(picks)} Claude call(s) with {cfg['model']}.[/dim]")
    if not yes and not typer.confirm("Generate landing pages for these?", default=True):
        raise typer.Exit()
    llm = make_llm(cfg, mock)
    out = Path(runs_dir) / run_id / "sites"
    try:
        manifest = build_sites(s, llm, out, top)
    except BudgetExceeded as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(1)
    for m in manifest:
        console.print(f"  [green]✓[/green] {escape(m['name'])}: {escape(m['headline'])}  ->  {out / m['path']}")
    if not mock:
        console.print(f"[dim]Usage: {llm.usage.to_dict()}[/dim]")
    console.print("Pages are local concept previews; nothing was published. "
                  "View them from the dashboard (bizarena serve).")


if __name__ == "__main__":
    app()
