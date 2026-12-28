from __future__ import annotations

import math
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "external" / "ptcg-engine" / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "external" / "ptcg-engine" / "src"))

from src.ai.evaluator import ValueWeights, score_features
from src.cards.plugin_loader import register_trainer_cards
from src.coach.prize_map import PokemonSlot, evaluate_board_denial
from src.coach.threat_estimator import (
    estimate_opponent_threats,
    hypergeom_all_in_zone,
    hypergeom_at_least_one,
)
from ptcg.core.card_registry import registry
from ptcg.core.enums import Stage


def _card_printed_stats(card_dict: dict[str, Any]) -> tuple[int, int, str]:
    """Return (max_hp, prize_value, stage_name) strictly from printed public card metadata."""
    register_trainer_cards()
    set_name = str(card_dict.get("set_name", ""))
    num = str(card_dict.get("number", ""))
    name = str(card_dict.get("name", ""))
    cls = registry.get_by_set_and_number(set_name, num)
    if cls is None and name:
        matches = registry.get_by_name(name)
        cls = matches[0] if matches else None
    if cls is None:
        prizes = 3 if name.startswith("Mega ") and name.endswith(" ex") else (2 if name.endswith(" ex") else 1)
        return int(card_dict.get("hp", 100) or 100), prizes, "BASIC"
    inst = cls()
    max_hp = int(getattr(inst, "max_hp", getattr(inst, "hp", 100)))
    prizes = int(getattr(inst, "prize", 1))
    stage = getattr(getattr(inst, "stage", Stage.BASIC), "name", "BASIC")
    return max_hp, prizes, stage


def _obs_side_to_slots(side_obs: dict[str, Any]) -> tuple[list[PokemonSlot], bool]:
    slots: list[PokemonSlot] = []
    has_stage2 = False
    for is_active, zone in ((True, side_obs.get("active", [])), (False, side_obs.get("bench", []))):
        for mon in zone:
            printed_hp, prizes, stage = _card_printed_stats(mon)
            max_hp = int(mon.get("max_hp", printed_hp))
            rem_hp = int(mon.get("hp", max_hp))
            dmg_counters = max(0, (max_hp - rem_hp) // 10)
            if stage == "STAGE_2":
                has_stage2 = True
            slots.append(
                PokemonSlot(
                    name=str(mon.get("name", "Pokemon")),
                    hp=max_hp,
                    damage_counters=dmg_counters,
                    prizes=prizes,
                    is_active=is_active,
                )
            )
    return slots, has_stage2


def _count_public_cards(side_obs: dict[str, Any], include_hand: bool) -> Counter[str]:
    counts: Counter[str] = Counter()
    for zone_key in ("discard", "lost_zone"):
        for c in side_obs.get(zone_key, []):
            counts[str(c.get("name", ""))] += 1
    for zone_key in ("active", "bench"):
        for mon in side_obs.get(zone_key, []):
            counts[str(mon.get("name", ""))] += 1
            for evo in mon.get("evolved", []):
                counts[str(evo)] += 1
            for tool in mon.get("tool", []):
                counts[str(tool)] += 1
    if include_hand and side_obs.get("hand"):
        for c in side_obs["hand"]:
            counts[str(c.get("name", ""))] += 1
    return counts


def compute_draw_and_prize_odds(
    obs: dict[str, Any],
    your_deck_counts: dict[str, int],
    key_cards: list[str] | None = None,
) -> dict[str, dict[str, float | int]]:
    """Compute exact draw & prize-card odds using ONLY your legal visible information."""
    self_obs = obs["self"]
    visible = _count_public_cards(self_obs, include_hand=True)
    # Also include Stadium if played by you (approximate upper bound if stadium matches name)
    for st in obs.get("stadium", []):
        st_name = str(st.get("name", ""))
        if st_name in your_deck_counts:
            visible[st_name] += 1

    deck_cnt = int(self_obs.get("deck_count", 0))
    prize_cnt = int(self_obs.get("prize_count", 0))
    unseen_total = deck_cnt + prize_cnt

    if key_cards is None:
        key_cards = [
            name
            for name in (
                "Boss's Orders",
                "Lillie's Determination",
                "Ultra Ball",
                "Buddy-Buddy Poffin",
                "Fighting Gong",
                "Wally's Compassion",
                "Unfair Stamp",
                "Dragapult ex",
                "Mega Lucario ex",
                "Hariyama",
            )
            if name in your_deck_counts
        ]

    odds: dict[str, dict[str, float | int]] = {}
    for name in key_cards:
        total = your_deck_counts.get(name, 0)
        rem = max(0, total - visible.get(name, 0))
        if total <= 0:
            continue
        p_draw_1 = hypergeom_at_least_one(unseen_total, rem, 1) if deck_cnt > 0 else 0.0
        p_any_prized = hypergeom_at_least_one(unseen_total, rem, prize_cnt)
        p_all_prized = hypergeom_all_in_zone(unseen_total, rem, prize_cnt)
        odds[name] = {
            "unseen_copies": rem,
            "draw_next_card_pct": round(100.0 * p_draw_1, 1),
            "at_least_one_prized_pct": round(100.0 * p_any_prized, 1),
            "all_unseen_prized_pct": round(100.0 * p_all_prized, 1),
        }
    return odds


def extract_live_features(
    obs: dict[str, Any],
    your_slots: list[PokemonSlot],
    opp_slots: list[PokemonSlot],
    gust_prob: float,
) -> dict[str, float]:
    your_prizes = int(obs["self"].get("prize_count", 6))
    opp_prizes = int(obs["opponent"].get("prize_count", 6))

    your_active = next((m for m in your_slots if m.is_active), None)
    opp_active = next((m for m in opp_slots if m.is_active), None)

    mega_lethal = 1.0 if (opp_prizes <= 3 and any(m.prizes == 3 for m in your_slots)) else 0.0
    low_hp_bench = float(sum(1 for m in your_slots if not m.is_active and m.remaining_hp <= 60))
    your_hp_ratio = (your_active.remaining_hp / max(1, your_active.hp)) if your_active else 0.5
    opp_hp_ratio = (opp_active.remaining_hp / max(1, opp_active.hp)) if opp_active else 0.5

    return {
        "prize_diff": float(opp_prizes - your_prizes),
        "mega_lethal_risk": mega_lethal,
        "low_hp_bench_risk": low_hp_bench,
        "active_hp_ratio": your_hp_ratio,
        "opp_active_hp_ratio": opp_hp_ratio,
        "gust_threat": gust_prob,
        "board_advantage": float(len(your_slots) - len(opp_slots)),
    }


def analyze_live_position(
    obs: dict[str, Any],
    your_deck_counts: dict[str, int],
    opp_deck_counts: dict[str, int],
    opp_archetype: str,
    weights: ValueWeights | None = None,
    hide_odds: bool = False,
) -> dict[str, Any]:
    """Full legal-information coaching snapshot from a masked `obs`."""
    your_slots, your_has_stage2 = _obs_side_to_slots(obs["self"])
    opp_slots, _opp_has_stage2 = _obs_side_to_slots(obs["opponent"])

    your_prizes = int(obs["self"].get("prize_count", 6))
    opp_prizes = int(obs["opponent"].get("prize_count", 6))

    pm = evaluate_board_denial(
        your_prizes_left=your_prizes,
        opp_prizes_left=opp_prizes,
        your_board=your_slots,
        opp_board=opp_slots,
    )

    # Extra denial check: 2-prize liability exposed when opponent needs <= 2 prizes
    if opp_prizes <= 2 and any(m.prizes >= 2 for m in your_slots):
        exposed = [m.name for m in your_slots if m.prizes >= 2]
        pm["denial_warnings"].append(
            f"2-PRIZE GAME-ENDER RISK: {', '.join(exposed)} gives opponent an immediate game-winning gust KO."
        )

    opp_visible = _count_public_cards(obs["opponent"], include_hand=False)
    your_active = next((m for m in your_slots if m.is_active), None)
    low_hp_bench = sum(1 for m in your_slots if not m.is_active and m.remaining_hp <= 60)

    threats = estimate_opponent_threats(
        opp_prizes_left=opp_prizes,
        opp_known_deck=opp_archetype,
        your_active_hp=your_active.remaining_hp if your_active else 100,
        your_bench_low_hp_count=low_hp_bench,
        your_hand_size=int(obs["self"].get("hand_count", 0)),
        opp_hand_count=int(obs["opponent"].get("hand_count", 0)),
        opp_deck_count=int(obs["opponent"].get("deck_count", 0)),
        opp_deck_counts=opp_deck_counts,
        opp_visible_counts=dict(opp_visible),
        your_has_exposed_mega=any(m.prizes == 3 for m in your_slots),
        your_has_stage2=your_has_stage2,
    )

    gust_prob = 0.0
    for t in threats["threats"]:
        if t.category == "gust_ko":
            gust_prob = max(gust_prob, t.estimated_likelihood)

    feats = extract_live_features(obs, your_slots, opp_slots, gust_prob)
    w = weights or ValueWeights()
    win_prob = 1.0 / (1.0 + math.exp(-score_features(feats, w)))

    result: dict[str, Any] = {
        "turn_number": obs.get("turn_number", 0),
        "your_prizes_left": your_prizes,
        "opp_prizes_left": opp_prizes,
        "your_easiest_map": pm["your_easiest_map"],
        "opponent_easiest_map": pm["opponent_easiest_map"],
        "denial_warnings": pm["denial_warnings"],
        "threats": threats["threats"],
        "threat_reliability": threats["reliability"],
    }

    if not hide_odds:
        result["win_prob_pct"] = round(100.0 * win_prob, 1)
        result["win_prob_reliability"] = "HEURISTIC (untrained weights; calibrated in Stage 5 self-play)"
        result["draw_and_prize_odds"] = compute_draw_and_prize_odds(obs, your_deck_counts)
    else:
        result["odds_hidden"] = True

    return result
