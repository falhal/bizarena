"""The arena: runs rounds where founder agents decide, the market judges, and P&L is simulated."""
from __future__ import annotations

import random
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from . import agent as A
from . import events as E
from .llm import BudgetExceeded, LLMError
from .market import JUDGE_SYSTEM, build_quality, improve_quality, judge_prompt, sanitize, simulate_month
from .models import AgentState, Business, Decision, GameState, LogEntry, MarketVerdict
from .store import RunStore


def new_game(cfg: dict, run_id: str | None = None) -> GameState:
    run_id = run_id or time.strftime("run-%Y%m%d-%H%M%S")
    agents = [AgentState(id=a["id"], name=a["name"], style=a["style"], cash=float(cfg["starting_cash"]),
                         net_worth_history=[float(cfg["starting_cash"])])
              for a in cfg["agents"]]
    return GameState(run_id=run_id, total_rounds=int(cfg["rounds"]), config=cfg, agents=agents)


class Arena:
    def __init__(self, state: GameState, llm, store: RunStore | None = None, research: bool = False,
                 on_round: Callable[[GameState], None] | None = None) -> None:
        self.s = state
        self.cfg = state.config
        self.llm = llm
        self.store = store
        self.research = research
        self.on_round = on_round
        self.rng = random.Random(int(self.cfg.get("seed", 0)))
        self._pending_log: list[LogEntry] = []
        self._biz_counter = len(state.businesses)

    # ------------------------------------------------------------------ utils
    def log(self, agent: str, kind: str, text: str) -> None:
        e = LogEntry(round=self.s.round, agent=agent, kind=kind, text=text)
        self.s.log.append(e)
        self._pending_log.append(e)

    def persist(self) -> None:
        self.s.usage = self.llm.usage.to_dict()
        if self.store:
            self.store.save(self.s)
            self.store.append(self._pending_log)
        self._pending_log = []

    def active_agents(self) -> list[AgentState]:
        return [a for a in self.s.agents if not a.eliminated]

    # --------------------------------------------------------------- phases
    def decide(self, agent: AgentState) -> Decision:
        ctx = A.build_context(self.s, agent)
        try:
            return self.llm.parse("decide", A.system_prompt(agent, self.cfg), A.user_prompt(ctx, self.research),
                                  Decision, ctx=ctx, research=self.research)
        except LLMError as e:
            return A.hold_decision(str(e)[:120])

    def judge(self, name: str, niche: str, pitch: str, price: float, owner: str) -> MarketVerdict:
        competitors = [f"{b.name} (by {b.owner}): {b.pitch}" for b in self.s.alive_businesses()
                       if b.niche == niche and b.name != name]
        ctx = {"name": name, "niche": niche, "pitch": pitch, "owner": owner}
        v = self.llm.parse("judge", JUDGE_SYSTEM, judge_prompt(name, niche, pitch, price, competitors),
                           MarketVerdict, ctx=ctx)
        return sanitize(v)

    def _prefetch_verdicts(self, decisions: dict[str, Decision]) -> dict[tuple[str, int], MarketVerdict | None]:
        jobs = {}
        for aid, d in decisions.items():
            ideas = {i.name: i for i in d.ideas}
            for idx, act in enumerate(d.actions):
                if act.type == "launch" and act.idea_name in ideas:
                    i = ideas[act.idea_name]
                    jobs[(aid, idx)] = (i.name, i.niche, i.pitch, act.price or 1, aid)
                elif act.type == "pivot" and (b := self.s.business(act.business_id)) and b.owner == aid:
                    jobs[(aid, idx)] = (b.name, b.niche, act.new_angle or b.pitch, b.price, aid)

        def run(args):
            try:
                return self.judge(*args)
            except LLMError:
                return None

        with ThreadPoolExecutor(max_workers=8) as ex:
            results = list(ex.map(run, jobs.values()))
        return dict(zip(jobs.keys(), results))

    def apply(self, agent: AgentState, d: Decision, verdicts: dict) -> None:
        cfg = self.cfg
        ideas = {i.name: i for i in d.ideas}
        reject = lambda msg: self.log(agent.id, "rejected", msg)  # noqa: E731
        for idx, act in enumerate(d.actions):
            b = self.s.business(act.business_id) if act.business_id else None
            if act.type in ("set_marketing", "improve_product", "set_price", "pivot", "shutdown"):
                if not b or b.owner != agent.id or b.status != "alive":
                    reject(f"{act.type}: unknown or closed business '{act.business_id}'")
                    continue
            amt = max(0.0, float(act.amount or 0))

            if act.type == "hold":
                continue
            if act.type == "launch":
                idea = ideas.get(act.idea_name)
                if not idea:
                    reject(f"launch: '{act.idea_name}' is not one of this round's ideas")
                    continue
                if len(self.s.alive_businesses(agent.id)) >= cfg["max_businesses"]:
                    reject(f"launch {idea.name}: already at max {cfg['max_businesses']} businesses")
                    continue
                if amt < cfg["min_launch_budget"] or amt > agent.cash:
                    reject(f"launch {idea.name}: budget ${amt:,.0f} invalid (cash ${agent.cash:,.0f})")
                    continue
                v = verdicts.get((agent.id, idx))
                if v is None:
                    reject(f"launch {idea.name}: market judge unavailable")
                    continue
                first_month = v.fixed_monthly_cost + amt * 0.15
                if amt + first_month > agent.cash:
                    reject(f"launch {idea.name}: setup ${amt:,.0f} + first month ~${first_month:,.0f} "
                           f"exceeds cash ${agent.cash:,.0f}")
                    continue
                self._biz_counter += 1
                price = act.price if act.price > 0 else (v.price_floor + v.price_ceiling) / 2
                nb = Business(id=f"b{self._biz_counter}", owner=agent.id, name=idea.name, niche=idea.niche,
                              pitch=idea.pitch, price=round(price, 2), verdict=v,
                              quality=build_quality(v.idea_quality, v.difficulty, amt),
                              marketing_budget=round(amt * 0.15, 2),
                              launched_round=self.s.round, total_invested=amt)
                agent.cash -= amt
                self.s.businesses.append(nb)
                self.log(agent.id, "action", f"LAUNCHED {nb.name} [{nb.niche}] @ ${nb.price}/mo, setup "
                                             f"${amt:,.0f}. Analyst: {v.summary}")
                self.log(agent.id, "verdict", f"{nb.name}: TAM {v.tam_tier}, CAC ${v.cac:.0f}, churn "
                                              f"{v.monthly_churn:.0%}, margin {v.gross_margin:.0%}, "
                                              f"quality {v.idea_quality:.2f}")
            elif act.type == "set_marketing":
                b.marketing_budget = round(amt, 2)
                self.log(agent.id, "action", f"{b.name}: marketing budget -> ${amt:,.0f}/mo")
            elif act.type == "improve_product":
                if amt <= 0 or amt > agent.cash:
                    reject(f"improve_product {b.name}: ${amt:,.0f} exceeds cash ${agent.cash:,.0f}")
                    continue
                agent.cash -= amt
                b.total_invested += amt
                old = b.quality
                b.quality = improve_quality(b.quality, b.verdict.difficulty, amt)
                self.log(agent.id, "action", f"{b.name}: product +${amt:,.0f}, quality {old:.2f}->{b.quality:.2f}")
            elif act.type == "set_price":
                if act.price <= 0:
                    reject(f"set_price {b.name}: invalid price")
                    continue
                self.log(agent.id, "action", f"{b.name}: price ${b.price} -> ${act.price}")
                b.price = round(act.price, 2)
            elif act.type == "pivot":
                v = verdicts.get((agent.id, idx))
                if amt > agent.cash or v is None:
                    reject(f"pivot {b.name}: unaffordable or judge unavailable")
                    continue
                agent.cash -= amt
                b.total_invested += amt
                b.pitch = act.new_angle or b.pitch
                b.verdict = v
                b.customers *= 0.5
                b.pivots += 1
                b.quality = max(b.quality * 0.8, build_quality(v.idea_quality, v.difficulty, amt))
                self.log(agent.id, "action", f"PIVOTED {b.name}: {b.pitch}. Analyst: {v.summary}")
            elif act.type == "shutdown":
                b.status = "shutdown"
                b.closed_round = self.s.round
                self.log(agent.id, "action", f"SHUT DOWN {b.name} (lifetime profit ${b.total_profit:,.0f})")

    def simulate(self) -> None:
        alive = self.s.alive_businesses()
        niche_counts: dict[str, int] = {}
        for b in alive:
            niche_counts[b.niche] = niche_counts.get(b.niche, 0) + 1
        for b in alive:
            m = simulate_month(b, self.s.round, niche_counts[b.niche], self.s.events, self.rng)
            self.s.agent(b.owner).cash += m.profit

    def settle(self) -> None:
        for a in self.active_agents():
            if a.cash < self.cfg["min_launch_budget"] and not self.s.alive_businesses(a.id):
                a.eliminated = True
                a.eliminated_round = self.s.round
                self.log(a.id, "elimination", f"{a.name} has no businesses and can't afford a launch "
                                              f"(cash ${a.cash:,.0f}). OUT.")
                continue
            a.negative_months = a.negative_months + 1 if a.cash < 0 else 0
            if a.cash < 0:
                mine = self.s.alive_businesses(a.id)
                profitable = [b for b in mine if b.last and b.last.profit > 0]
                debt_limit = -0.2 * float(self.cfg["starting_cash"])
                if a.cash < debt_limit or (a.negative_months >= 2 and not profitable):
                    a.eliminated = True
                    a.eliminated_round = self.s.round
                    for b in mine:
                        b.status = "bankrupt"
                        b.closed_round = self.s.round
                    self.log(a.id, "elimination", f"{a.name} went bankrupt (cash ${a.cash:,.0f}) and is OUT.")
                else:
                    for b in mine:  # emergency: cut marketing on loss-makers
                        if b not in profitable and b.marketing_budget:
                            b.marketing_budget = 0
                            self.log(a.id, "info", f"Cash negative: auto-cut marketing on {b.name}")
        for a in self.s.agents:
            a.net_worth_history.append(round(self.s.net_worth(a.id), 2))

    # --------------------------------------------------------------- main loop
    def play_round(self) -> None:
        self.s.round += 1
        ev = E.maybe_new_event(self.rng)
        if ev:
            self.s.events.append(ev)
            self.log("market", "event", f"{ev.name}: {ev.description} (demand x{ev.demand_mult}, "
                                         f"CAC x{ev.cac_mult}, {ev.rounds_left} months)")
        active = self.active_agents()
        with ThreadPoolExecutor(max_workers=max(1, len(active))) as ex:
            decisions = dict(zip([a.id for a in active], ex.map(self.decide, active)))
        for a in active:
            a.last_reasoning = decisions[a.id].reasoning
            self.log(a.id, "decision", decisions[a.id].reasoning)
            if decisions[a.id].ideas:
                self.log(a.id, "ideas", "; ".join(f"{i.name} [{i.niche}] {i.pitch}" for i in decisions[a.id].ideas))
        verdicts = self._prefetch_verdicts(decisions)
        # rotate who acts first each round for fairness
        k = self.s.round % len(active)
        for a in active[k:] + active[:k]:
            self.apply(a, decisions[a.id], verdicts)
        self.simulate()
        self.settle()
        self.s.events = E.tick(self.s.events)
        if self.s.round >= self.s.total_rounds or len(self.active_agents()) <= 1:
            self.s.status = "finished"
        self.persist()
        if self.on_round:
            self.on_round(self.s)

    def run(self) -> GameState:
        self.persist()
        ledger = getattr(self.llm, "ledger", None)
        while self.s.status == "running":
            try:
                if ledger:  # don't start a round the remaining budget can't cover
                    ledger.check(needed=0.10 * (len(self.active_agents()) + 4))
                self.play_round()
            except BudgetExceeded as e:
                self.log("market", "info", f"Run stopped: {e}")
                self.s.status = "finished"
                self.persist()
                if self.on_round:
                    self.on_round(self.s)
        return self.s
