"""Opportunity scoring and the minimum selection criteria.

The score is computed by the platform from the agent's per-criterion ratings, never taken from the agent.
Qualification also depends on evidence the platform verified itself (sources it fetched), so an agent
cannot talk an opportunity past the threshold.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.orchestration.outputs import CRITERIA_WEIGHTS, Ratings


def weighted_score(ratings: Ratings) -> float:
    total = sum(weight * getattr(ratings, criterion) for criterion, weight in CRITERIA_WEIGHTS.items())
    return round(total, 2)


@dataclass
class Qualification:
    qualifies: bool
    reasons: list[str]


def qualify(
    *,
    score: float,
    verified_sources: int,
    distinct_providers: int,
    target_customer: str,
    mvp_feasible: bool,
    critical_risks: list[str],
    settings: dict,
) -> Qualification:
    reasons = []
    if score < settings["min_opportunity_score"]:
        reasons.append(f"Score {score:.1f} is below the minimum of {settings['min_opportunity_score']}")
    if verified_sources < settings["min_evidence_sources"]:
        reasons.append(
            f"Only {verified_sources} verified source(s); at least {settings['min_evidence_sources']} required"
        )
    if distinct_providers < settings["min_evidence_providers"]:
        reasons.append(
            f"Evidence comes from {distinct_providers} independent provider(s); "
            f"at least {settings['min_evidence_providers']} required"
        )
    if not target_customer.strip():
        reasons.append("No identifiable target customer")
    if not mvp_feasible:
        reasons.append("MVP judged not feasible")
    if critical_risks:
        reasons.append(f"{len(critical_risks)} unresolved critical legal or security risk(s)")
    return Qualification(qualifies=not reasons, reasons=reasons)
