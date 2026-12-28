from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ThreatEstimate:
    name: str
    category: str  # "gust_ko", "hand_disruption", "spread_ko", "stadium_lock"
    estimated_likelihood: float  # 0.0 to 1.0 (heuristic prior until search/model trained)
    play_around_cost: str
    mitigation: str


def estimate_opponent_threats(
    opp_prizes_left: int,
    opp_known_deck: str,
    opp_discard_boss_count: int = 0,
    opp_discard_stamp_count: int = 0,
    your_active_hp: int = 340,
    your_bench_low_hp_count: int = 0,
    your_hand_size: int = 6,
) -> dict:
    """Estimate opponent lethal/tempo threats using only public/legal information."""
    threats: list[ThreatEstimate] = []

    boss_remaining = max(0, 3 - opp_discard_boss_count)
    if boss_remaining > 0 and opp_prizes_left <= 3:
        likelihood = min(0.85, 0.22 * boss_remaining)
        threats.append(
            ThreatEstimate(
                name="Boss's Orders / Gust KO",
                category="gust_ko",
                estimated_likelihood=round(likelihood, 2),
                play_around_cost="May strand a lower-value Pokemon active or delay your own KO.",
                mitigation="Promote a pivot/wall if safe, or remove high-prize liabilities from bench.",
            )
        )

    if your_bench_low_hp_count > 0 and "dragapult" in opp_known_deck.lower():
        threats.append(
            ThreatEstimate(
                name="Phantom Dive 60-damage bench spread",
                category="spread_ko",
                estimated_likelihood=0.65,
                play_around_cost="Requires benching higher-HP basics or evolving earlier.",
                mitigation="Evolve/protect <=60 HP basics and calculate Munkidori bounce math.",
            )
        )

    stamp_remaining = max(0, 1 - opp_discard_stamp_count)
    if stamp_remaining > 0 and your_hand_size >= 5 and opp_prizes_left <= 4:
        threats.append(
            ThreatEstimate(
                name="Unfair Stamp hand disruption",
                category="hand_disruption",
                estimated_likelihood=0.35,
                play_around_cost="Forces spending key combo pieces before passing.",
                mitigation="Sequence searches/draws first and keep critical supporters protected if possible.",
            )
        )

    threats.sort(key=lambda t: -t.estimated_likelihood)
    return {
        "reliability": "LOW-MODERATE (heuristic prior; no trained opponent-hand model yet)",
        "threats": threats,
    }
