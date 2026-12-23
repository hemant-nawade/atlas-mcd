"""Layer 8: Simulation Engine (Mesa).

Agent-based simulation of a media plan: a synthetic audience of N people, each with a daily habit of visiting
the planned properties, sees impressions while each property still has budget. Scores drive behaviour:

  daily visit prob   = reach/100 x channel affinity x VISIT_SCALE
  noticed impression = attention/100
  conversion         = BASE_CR x (intent/50) x (quality/50) x 1/frequency  (diminishing returns), counted as
                       expected value (each person converts at most once), so results are smooth and repeatable

Purpose: compare plans (A vs B, more budget on X vs Y) on the same footing before money is spent.
V1 rule (no hard-coded data): the MVP's placeholder CPM table and base conversion rate are GONE. The caller must
give the real CPM of each property (rate card / deal) and the client's real conversion rate per noticed
impression. Properties whose reach / attention / intent / quality score has no data are skipped, not guessed.
VISIT_SCALE is a model parameter of the simulation (shown in `assumptions`), not a data value.
"""
from __future__ import annotations

import random

import mesa

from . import context

VISIT_SCALE = 0.6


class Person(mesa.Agent):
    def __init__(self, model, affinity: dict[str, float]):
        super().__init__(model)
        self.affinity = affinity
        self.freq: dict[str, int] = {}
        self.p_not_converted = 1.0     # expected-value conversions: smooth even when one agent = many people

    def step(self):
        m = self.model
        rng = m.random
        for p in m.plan:
            if p["left"] < m.cost_per_imp[p["mpid"]]:
                continue
            if rng.random() >= p["visit"] * self.affinity.get(p["channel"], 0.0):
                continue
            p["left"] -= m.cost_per_imp[p["mpid"]]
            p["imps"] += 1
            if rng.random() >= p["attention"]:
                continue
            p["noticed"] += 1
            f = self.freq.get(p["mpid"], 0) + 1
            self.freq[p["mpid"]] = f
            pc = min(1.0, m.base_cr * p["cr_mult"] / f)
            p["conv"] += self.p_not_converted * pc
            self.p_not_converted *= 1 - pc


class PlanModel(mesa.Model):
    def __init__(self, plan: list[dict], people: int, scale: float, seed: int = 7, base_cr: float = 0.0):
        try:
            super().__init__(rng=seed)
        except TypeError:          # mesa < 3.1
            super().__init__(seed=seed)
        self.random = random.Random(seed)
        self.plan = plan
        self.base_cr = base_cr
        self.scale = scale          # real people represented by one agent
        self.cost_per_imp = {p["mpid"]: p["cpm"] / 1000.0 * scale for p in plan}
        channels = sorted({p["channel"] for p in plan})
        for _ in range(people):
            # each person uses a random subset of channels with random intensity
            aff = {c: (self.random.random() ** 2 if self.random.random() < 0.7 else 0.0) for c in channels}
            Person(self, aff)

    def step(self):
        self.agents.shuffle_do("step")


def run(con, plan_in: list[dict], days: int = 14, people: int = 4000, population: int = 2_000_000,
        seed: int = 7, conversion_rate: float | None = None) -> dict:
    """plan_in: [{mpid, budget_inr}]. Returns totals, per-property results and the assumptions used."""
    if not conversion_rate or conversion_rate <= 0:
        return {"error": "conversion_rate is required: the client's real conversions per noticed impression "
                         "(V1 has no placeholder rate)"}
    BASE_CR = float(conversion_rate)
    plan, missing, skipped = [], [], []
    for item in plan_in:
        f = context.facts(con, item["mpid"])
        if not f:
            missing.append(item["mpid"])
            continue
        s = f["scores"]
        need = [k for k in ("reach", "attention", "intent", "quality") if s.get(k) is None]
        if need:
            skipped.append({"mpid": f["mpid"], "name": f["name"], "reason": f"no data for {', '.join(need)}"})
            continue
        if not item.get("cpm_inr"):
            skipped.append({"mpid": f["mpid"], "name": f["name"], "reason": "cpm_inr missing (give the real CPM)"})
            continue
        cpm = float(item["cpm_inr"])
        plan.append({"mpid": f["mpid"], "name": f["name"], "channel": f["channel"], "snapshot_id": f["snapshot_id"],
                     "budget": float(item["budget_inr"]), "left": float(item["budget_inr"]), "cpm": cpm,
                     "visit": min(0.95, s["reach"] / 100 * VISIT_SCALE),
                     "attention": max(0.05, s["attention"] / 100),
                     "cr_mult": max(0.05, s["intent"] / 50) * max(0.05, s["quality"] / 50),
                     "imps": 0, "noticed": 0, "conv": 0})
    if not plan:
        return {"error": "no property in the plan can be simulated", "missing": missing, "skipped": skipped}
    scale = population / people
    model = PlanModel(plan, people, scale, seed, BASE_CR)
    for _ in range(days):
        model.step()
    reached = sum(1 for a in model.agents if a.freq)
    out = []
    for p in plan:
        spent = p["budget"] - p["left"]
        conv = p["conv"] * scale
        out.append({"mpid": p["mpid"], "name": p["name"], "channel": p["channel"], "snapshot_id": p["snapshot_id"],
                    "budget_inr": round(p["budget"]), "spent_inr": round(spent), "cpm_inr": p["cpm"],
                    "delivery_pct": round(spent / p["budget"] * 100, 1) if p["budget"] else None,
                    "impressions": round(p["imps"] * scale), "noticed": round(p["noticed"] * scale),
                    "conversions": round(conv, 1),
                    "cost_per_conversion_inr": round(spent / conv) if conv else None})
    spent = sum(x["spent_inr"] for x in out)
    conv = sum(x["conversions"] for x in out)
    imps = sum(x["impressions"] for x in out)
    reach = reached * scale
    return {
        "days": days, "population": population, "agents": people,
        "totals": {"budget_inr": round(sum(p["budget"] for p in plan)), "spent_inr": spent, "impressions": imps,
                   "unique_reach": round(reach), "reach_pct": round(reached / people * 100, 1),
                   "avg_frequency": round(sum(sum(a.freq.values()) for a in model.agents) / max(1, reached), 2),
                   "conversions": round(conv, 1),
                   "cost_per_conversion_inr": round(spent / conv) if conv else None},
        "properties": out, "missing": missing, "skipped": skipped,
        "under_delivery": [x["name"] for x in out if (x["delivery_pct"] or 0) < 90],
        "citations": [p["snapshot_id"] for p in plan],
        "assumptions": {"cpm_inr_given": {p["mpid"]: p["cpm"] for p in plan}, "conversion_rate_given": BASE_CR,
                        "visit_scale_model_parameter": VISIT_SCALE,
                        "note": "CPM and conversion rate are the values you entered; scores come from the latest "
                                "snapshot. Use it to compare plans. Delivery below 100% means the property's "
                                "reach score cannot absorb the budget in the period",
                        "engine": f"mesa {mesa.__version__}"},
    }
