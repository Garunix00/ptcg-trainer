from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class ThreatEstimate:
    name: str
    category: str  # "gust_ko", "hand_disruption", "spread_ko", "damage_boost", "stadium_lock"
    estimated_likelihood: float  # 0.0 to 1.0 (in-hand now or exact hypergeometric next-turn)
    play_around_cost: str
    mitigation: str
    in_hand_prob: float | None = None
    next_turn_prob: float | None = None
    remaining_copies: int | None = None


def hypergeom_at_least_one(population: int, successes: int, draws: int) -> float:
    """Exact P(X >= 1) when drawing `draws` without replacement from `population` with `successes`."""
    if population <= 0 or successes <= 0 or draws <= 0:
        return 0.0
    if draws >= population or successes > (population - draws):
        return 1.0
    p_zero = math.comb(population - successes, draws) / math.comb(population, draws)
    return max(0.0, min(1.0, 1.0 - p_zero))


def hypergeom_all_in_zone(population: int, successes: int, zone_size: int) -> float:
    """Exact P(all `successes` copies are trapped inside `zone_size`, e.g., all copies prized)."""
    if population <= 0 or successes <= 0 or zone_size < successes or successes > population:
        return 0.0
    return math.comb(zone_size, successes) / math.comb(population, successes)


def estimate_opponent_threats(
    opp_prizes_left: int,
    opp_known_deck: str,
    opp_discard_boss_count: int = 0,
    opp_discard_stamp_count: int = 0,
    your_active_hp: int = 340,
    your_bench_low_hp_count: int = 0,
    your_hand_size: int = 6,
    opp_hand_count: int | None = None,
    opp_deck_count: int | None = None,
    opp_deck_counts: dict[str, int] | None = None,
    opp_visible_counts: dict[str, int] | None = None,
    your_has_exposed_mega: bool = False,
    your_has_stage2: bool = False,
) -> dict:
    """Estimate opponent lethal/tempo threats using ONLY public/legal information."""
    threats: list[ThreatEstimate] = []
    use_exact = (
        opp_hand_count is not None
        and opp_deck_count is not None
        and opp_deck_counts is not None
    )
    visible = opp_visible_counts or {}
    unseen_total = (opp_hand_count or 0) + (opp_deck_count or 0) + max(0, opp_prizes_left)

    def _remaining(card_name: str, fallback_total: int, fallback_seen: int = 0) -> int:
        if opp_deck_counts is not None:
            total = opp_deck_counts.get(card_name, 0)
            seen = visible.get(card_name, 0)
            return max(0, total - seen)
        return max(0, fallback_total - fallback_seen)

    def _probs(rem: int) -> tuple[float, float]:
        if not use_exact:
            p = min(0.85, 0.22 * rem)
            return round(p, 3), round(min(0.92, p + 0.08), 3)
        p_now = hypergeom_at_least_one(unseen_total, rem, opp_hand_count or 0)
        p_next = hypergeom_at_least_one(
            unseen_total, rem, min(unseen_total, (opp_hand_count or 0) + 1)
        )
        return round(p_now, 3), round(p_next, 3)

    # 1. Gust KO threat (Boss's Orders + Hariyama if Mega Lucario deck)
    boss_rem = _remaining("Boss's Orders", 3, opp_discard_boss_count)
    hari_rem = _remaining("Hariyama", 0)
    gust_rem = boss_rem + hari_rem
    if gust_rem > 0 and (opp_prizes_left <= 3 or your_has_exposed_mega):
        p_now, p_next = _probs(gust_rem)
        gust_label = "Boss's Orders / Hariyama Gust KO" if hari_rem > 0 else "Boss's Orders / Gust KO"
        threats.append(
            ThreatEstimate(
                name=gust_label,
                category="gust_ko",
                estimated_likelihood=p_next,
                in_hand_prob=p_now,
                next_turn_prob=p_next,
                remaining_copies=gust_rem,
                play_around_cost="May strand a lower-value Pokemon active or delay your own attack by 1 turn.",
                mitigation="Heal/retreat exposed 2- or 3-prize liabilities, or avoid benching easy gust targets.",
            )
        )

    # 2. Dragapult ex Phantom Dive 60-damage bench spread
    if your_bench_low_hp_count > 0 and "dragapult" in opp_known_deck.lower():
        pult_rem = _remaining("Dragapult ex", 3)
        p_now, p_next = _probs(max(1, pult_rem)) if use_exact else (0.55, 0.65)
        threats.append(
            ThreatEstimate(
                name="Phantom Dive 60-damage bench spread",
                category="spread_ko",
                estimated_likelihood=p_next,
                in_hand_prob=p_now,
                next_turn_prob=p_next,
                remaining_copies=pult_rem,
                play_around_cost="Requires evolving <=60 HP Basics earlier or benching Shaymin / higher-HP pieces.",
                mitigation="Evolve/heal <=60 HP Basics and watch for Munkidori Adrena-Brain bounce math.",
            )
        )

    # 3. Premium Power Pro + Mega Brave OHKO burst (vs Mega Lucario ex)
    ppp_rem = _remaining("Premium Power Pro", 0)
    if ppp_rem > 0 and your_active_hp <= 330:
        p_now, p_next = _probs(ppp_rem)
        threats.append(
            ThreatEstimate(
                name="Premium Power Pro (+30 Fighting burst OHKO)",
                category="damage_boost",
                estimated_likelihood=p_next,
                in_hand_prob=p_now,
                next_turn_prob=p_next,
                remaining_copies=ppp_rem,
                play_around_cost="Requires promoting a 1-prize wall or denying Mega Lucario ex's 2nd Fighting Energy.",
                mitigation="Force Mega Lucario ex into a 1-prize active or strip Energy with Crushing Hammer.",
            )
        )

    # 4. Gravity Mountain (-30 HP Stage 2 KO math)
    gm_rem = _remaining("Gravity Mountain", 0)
    if gm_rem > 0 and your_has_stage2:
        p_now, p_next = _probs(gm_rem)
        threats.append(
            ThreatEstimate(
                name="Gravity Mountain (-30 HP Stage 2 threshold)",
                category="stadium_lock",
                estimated_likelihood=p_next,
                in_hand_prob=p_now,
                next_turn_prob=p_next,
                remaining_copies=gm_rem,
                play_around_cost="Holding a counter-Stadium (Risky Ruins) or avoiding 270+ damage on Dragapult ex.",
                mitigation="Keep your Stage 2 above 30 HP threshold against Mega Brave (270 + Gravity Mountain = 300).",
            )
        )

    # 5. Unfair Stamp / Judge hand disruption
    stamp_rem = _remaining("Unfair Stamp", 1, opp_discard_stamp_count)
    if stamp_rem > 0 and your_hand_size >= 5 and opp_prizes_left <= 5:
        p_now, p_next = _probs(stamp_rem)
        threats.append(
            ThreatEstimate(
                name="Unfair Stamp hand disruption (to 2 cards)",
                category="hand_disruption",
                estimated_likelihood=p_next,
                in_hand_prob=p_now,
                next_turn_prob=p_next,
                remaining_copies=stamp_rem,
                play_around_cost="Requires thinning deck and keeping Drakloak/Lunatone/Fezandipiti draw ready.",
                mitigation="Bench draw support before taking a KO and thin unneeded Basics/Items from deck.",
            )
        )

    judge_rem = _remaining("Judge", 0)
    if judge_rem > 0 and your_hand_size >= 6:
        p_now, p_next = _probs(judge_rem)
        threats.append(
            ThreatEstimate(
                name="Judge hand disruption (to 4 cards)",
                category="hand_disruption",
                estimated_likelihood=p_next,
                in_hand_prob=p_now,
                next_turn_prob=p_next,
                remaining_copies=judge_rem,
                play_around_cost="May force using key Trainers this turn instead of holding them.",
                mitigation="Spend search/evolution cards before passing when holding a large hand.",
            )
        )

    threats.sort(key=lambda t: -t.estimated_likelihood)
    reliability = (
        "EXACT HYPERGEOMETRIC (public-info deck math; assumes opponent list matches archetype)"
        if use_exact
        else "LOW-MODERATE (heuristic prior; supply opponent deck counts for exact hypergeometric odds)"
    )
    return {
        "reliability": reliability,
        "unseen_opponent_cards": unseen_total if use_exact else None,
        "threats": threats,
    }
