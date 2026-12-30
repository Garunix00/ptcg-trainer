from __future__ import annotations

import math
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "external" / "ptcg-engine" / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "external" / "ptcg-engine" / "src"))

from ptcg.core.card_registry import registry
from ptcg.core.enums import Stage

from src.ai.evaluator import ValueWeights, load_active_value_net, score_features
from src.cards.plugin_loader import register_trainer_cards
from src.coach.expert_knowledge import ExpertKnowledgeBase
from src.coach.prize_map import PokemonSlot, evaluate_board_denial
from src.coach.threat_estimator import (
    estimate_opponent_threats,
    hypergeom_all_in_zone,
    hypergeom_at_least_one,
)

_PCT_RE = re.compile(r"[+-]?\d+(?:\.\d+)?\s*%")


def _strip_pct_text(text: str) -> str:
    cleaned = _PCT_RE.sub("", str(text or ""))
    return re.sub(r"\s{2,}", " ", cleaned).strip(" ()-,;:")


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
                "Night Stretcher",
                "N's PP Up",
                "Dragapult ex",
                "Mega Lucario ex",
                "N's Zoroark ex",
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

    if weights is not None:
        feats = extract_live_features(obs, your_slots, opp_slots, gust_prob)
        win_prob = 1.0 / (1.0 + math.exp(-score_features(feats, weights)))
        reliability_txt = "HEURISTIC (custom ValueWeights)"
    else:
        net = load_active_value_net()
        win_prob = net.evaluate_obs(obs)
        if net.generation > 0:
            reliability_txt = f"CALIBRATED STAGE 5B MODEL (Gen {net.generation})"
        else:
            reliability_txt = "CALIBRATED STAGE 5B MODEL (Gen 0 Domain Prior)"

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
        result["win_prob_reliability"] = reliability_txt
        result["draw_and_prize_odds"] = compute_draw_and_prize_odds(obs, your_deck_counts)
    else:
        result["odds_hidden"] = True
        result["win_prob_reliability"] = reliability_txt

    return result


def grade_move_equity(
    best_wp_pct: float,
    chosen_wp_pct: float,
    hide_odds: bool = False,
) -> dict[str, Any]:
    """Grade a human move against the top search line using exact win-equity thresholds."""
    raw_delta = float(chosen_wp_pct) - float(best_wp_pct)
    delta = round(raw_delta, 6)
    if delta > -1.5:
        grade = "EXCELLENT"
    elif delta > -4.5:
        grade = "GOOD"
    elif delta > -9.5:
        grade = "INACCURACY"
    elif delta > -16.0:
        grade = "MISTAKE"
    else:
        grade = "BLUNDER"

    if hide_odds:
        return {
            "grade": grade,
            "equity_delta_pct": None,
            "best_wp_pct": None,
            "chosen_wp_pct": None,
        }
    return {
        "grade": grade,
        "equity_delta_pct": round(raw_delta, 1),
        "best_wp_pct": round(float(best_wp_pct), 1),
        "chosen_wp_pct": round(float(chosen_wp_pct), 1),
    }


def build_postgame_review(
    decision_reviews: list[dict[str, Any]],
    hide_odds: bool = False,
) -> dict[str, Any]:
    """Build post-game mistake review highlighting up to 3 worst drops (< -2.0% equity)."""
    mistakes: list[tuple[float, dict[str, Any]]] = []
    for rec in decision_reviews:
        raw_delta = rec.get("_raw_delta")
        if raw_delta is None:
            raw_delta = rec.get("equity_delta_pct")
        if raw_delta is None:
            continue
        delta_val = float(raw_delta)
        if delta_val < -2.0:
            entry = {
                "history_step_index": int(rec.get("history_step_index", 0)),
                "turn_number": int(rec.get("turn_number", 0)),
                "grade": str(rec.get("grade", "INACCURACY")),
                "chosen_label": str(rec.get("chosen_label", "")),
                "best_label": str(rec.get("best_label", "")),
                "why": _strip_pct_text(str(rec.get("why", ""))) if hide_odds else str(rec.get("why", "")),
                "equity_delta_pct": None if hide_odds else round(delta_val, 1),
                "best_wp_pct": None if hide_odds else rec.get("_raw_best_wp", rec.get("best_wp_pct")),
                "chosen_wp_pct": None if hide_odds else rec.get("_raw_chosen_wp", rec.get("chosen_wp_pct")),
            }
            mistakes.append((delta_val, entry))

    mistakes.sort(key=lambda item: item[0])
    top_mistakes = [m[1] for m in mistakes[:3]]
    total_mistakes = len(mistakes)

    if total_mistakes == 0:
        summary = "Clean game! No significant equity drops (< -2% equivalent) detected." if not hide_odds else "Clean game! No significant tactical mistakes detected."
    else:
        summary = f"Found {total_mistakes} tactical mistake(s) across {len(decision_reviews)} reviewed decision(s)."

    return {
        "summary": summary,
        "total_reviewed": len(decision_reviews),
        "total_mistakes": total_mistakes,
        "top_mistakes": top_mistakes,
        "odds_hidden": bool(hide_odds),
    }


def strip_odds_from_coach_payload(coach: dict[str, Any] | None) -> dict[str, Any] | None:
    """Guarantee zero numeric % strings or equity/probability numbers leak when hide_odds=True."""
    if coach is None:
        return None
    out = dict(coach)
    out["odds_hidden"] = True
    out["win_prob_pct"] = None
    out["draw_and_prize_odds"] = {}

    if isinstance(out.get("top_lines"), list):
        clean_lines = []
        for ln in out["top_lines"]:
            item = dict(ln)
            item["win_equity_pct"] = None
            item["equity_delta_pct"] = None
            item["eval_score"] = None
            if "why_plain_english" in item:
                item["why_plain_english"] = _strip_pct_text(item["why_plain_english"])
            if "action_label" in item:
                item["action_label"] = _strip_pct_text(item["action_label"])
            if isinstance(item.get("turn_plan"), list):
                item["turn_plan"] = [_strip_pct_text(str(s)) for s in item["turn_plan"]]
            clean_lines.append(item)
        out["top_lines"] = clean_lines

    if isinstance(out.get("opponent_counterplay"), list):
        clean_cp = []
        for cp in out["opponent_counterplay"]:
            item = dict(cp)
            item["likelihood_pct"] = None
            if "frequency_pct" in item:
                item["frequency_pct"] = None
            if "description" in item:
                item["description"] = _strip_pct_text(item["description"])
            clean_cp.append(item)
        out["opponent_counterplay"] = clean_cp

    if isinstance(out.get("threats"), list):
        clean_threats = []
        for t in out["threats"]:
            if isinstance(t, dict):
                item = dict(t)
            else:
                item = {
                    "name": getattr(t, "name", ""),
                    "category": getattr(t, "category", ""),
                    "remaining_copies": getattr(t, "remaining_copies", 0),
                    "mitigation": getattr(t, "mitigation", ""),
                    "play_around_cost": getattr(t, "play_around_cost", ""),
                }
            item["estimated_likelihood"] = None
            item["in_hand_prob"] = None
            item["next_turn_prob"] = None
            if "mitigation" in item:
                item["mitigation"] = _strip_pct_text(item["mitigation"])
            if "play_around_cost" in item:
                item["play_around_cost"] = _strip_pct_text(item["play_around_cost"])
            clean_threats.append(item)
        out["threats"] = clean_threats

    if isinstance(out.get("last_move_review"), dict):
        lm = dict(out["last_move_review"])
        lm.pop("_raw_delta", None)
        lm.pop("_raw_best_wp", None)
        lm.pop("_raw_chosen_wp", None)
        lm["equity_delta_pct"] = None
        lm["best_wp_pct"] = None
        lm["chosen_wp_pct"] = None
        if "why" in lm:
            lm["why"] = _strip_pct_text(lm["why"])
        out["last_move_review"] = lm

    if isinstance(out.get("mistake_review"), dict):
        mr = dict(out["mistake_review"])
        mr["odds_hidden"] = True
        if "summary" in mr:
            mr["summary"] = _strip_pct_text(mr["summary"])
        if isinstance(mr.get("top_mistakes"), list):
            clean_m = []
            for m in mr["top_mistakes"]:
                mi = dict(m)
                mi["equity_delta_pct"] = None
                mi["best_wp_pct"] = None
                mi["chosen_wp_pct"] = None
                if "why" in mi:
                    mi["why"] = _strip_pct_text(mi["why"])
                clean_m.append(mi)
            mr["top_mistakes"] = clean_m
        out["mistake_review"] = mr

    return out


def _infer_situation_tags(
    obs: dict[str, Any],
    snap: dict[str, Any],
    line_labels: list[str],
) -> list[str]:
    tags: list[str] = ["sequencing", "prize_map"]
    if snap.get("denial_warnings"):
        tags.extend(["denial", "mega_exposure", "low_hp_bench"])
    for t in snap.get("threats") or []:
        tags.append(getattr(t, "category", ""))
    joined = " ".join(line_labels).lower()
    if "night joker" in joined or "trade" in joined or "pp up" in joined:
        tags.extend(["night_joker", "trade", "pp_up"])
    if "cursed blast" in joined or "phantom dive" in joined:
        tags.extend(["cursed_blast", "phantom_dive"])
    if "adrena-brain" in joined:
        tags.append("adrena_brain")
    if "unfair stamp" in joined or "judge" in joined:
        tags.append("hand_disruption")
    if "powerful hand" in joined:
        tags.append("powerful_hand")
    if "boss's orders" in joined:
        tags.append("gust_ko")
    return [t for t in tags if t]


def _plain_english_reason(
    rank: int,
    action_label: str,
    turn_plan: list[str],
    counterplay_summary: str,
    denial_warnings: list[str],
    win_eq_pct: float,
    best_eq_pct: float,
    hide_odds: bool,
) -> str:
    parts: list[str] = []
    if rank == 1:
        parts.append("Top search line balancing immediate board progress with opponent counter-turn resilience.")
    else:
        delta = round(win_eq_pct - best_eq_pct, 1)
        if hide_odds:
            parts.append("Alternative continuation with lower overall positional value.")
        else:
            parts.append(f"Alternative line ({delta:+.1f}% equity vs best line).")
    if len(turn_plan) > 1:
        parts.append(f"Planned sequence: {' -> '.join(turn_plan[:4])}.")
    if counterplay_summary:
        parts.append(counterplay_summary + ".")
    elif denial_warnings:
        parts.append("Watch board denial risks before committing.")
    return " ".join(parts)


def analyze_live_coach_with_search(
    obs: dict[str, Any],
    info: dict[str, Any],
    master_agent: Any,
    your_deck_counts: dict[str, int],
    opp_deck_counts: dict[str, int],
    your_archetype: str,
    opp_archetype: str,
    hide_odds: bool = False,
    expert_kb: ExpertKnowledgeBase | None = None,
    describe_fn: Callable[[Any], str] | None = None,
) -> dict[str, Any]:
    """Full Stage 5B Search + ValueNet + Expert Citations coaching analysis."""
    snap = analyze_live_position(
        obs=obs,
        your_deck_counts=your_deck_counts,
        opp_deck_counts=opp_deck_counts,
        opp_archetype=opp_archetype,
        weights=None,
        hide_odds=hide_odds,
    )

    avail = info.get("raw_available_actions") or []
    search_res = master_agent.analyze_top_lines(obs, info, top_k=3)
    kb = expert_kb if expert_kb is not None else ExpertKnowledgeBase()

    best_wp = float(search_res.best_line.win_prob) * 100.0
    if not hide_odds:
        snap["win_prob_pct"] = round(best_wp, 1)

    top_lines: list[dict[str, Any]] = []
    for rank, line in enumerate(search_res.top_lines[:3], start=1):
        lbl = line.action_label
        if describe_fn is not None and 0 <= line.action_index < len(avail):
            try:
                lbl = describe_fn(avail[line.action_index])
            except Exception:
                pass
        line_wp_pct = round(float(line.win_prob) * 100.0, 1)
        delta_pct = round(line_wp_pct - best_wp, 1)
        grade_info = grade_move_equity(best_wp, line_wp_pct, hide_odds=hide_odds)
        tags = _infer_situation_tags(obs, snap, line.turn_plan_labels)
        citations = kb.retrieve_tips(
            your_archetype=your_archetype,
            opp_archetype=opp_archetype,
            situation_tags=tags,
            limit=2,
        )
        why_txt = _plain_english_reason(
            rank=rank,
            action_label=lbl,
            turn_plan=line.turn_plan_labels,
            counterplay_summary=line.counterplay_summary,
            denial_warnings=snap.get("denial_warnings") or [],
            win_eq_pct=line_wp_pct,
            best_eq_pct=best_wp,
            hide_odds=hide_odds,
        )
        top_lines.append(
            {
                "rank": rank,
                "action_index": int(line.action_index),
                "action_label": lbl,
                "turn_plan": list(line.turn_plan_labels),
                "win_equity_pct": None if hide_odds else line_wp_pct,
                "equity_delta_pct": None if hide_odds else delta_pct,
                "eval_score": None if hide_odds else round(float(line.eval_score), 5),
                "grade_label": grade_info["grade"],
                "why_plain_english": why_txt,
                "citations": citations,
            }
        )

    counterplay = [
        {
            "action": str(cp.get("action", "")),
            "likelihood_pct": None if hide_odds else cp.get("frequency_pct", 0.0),
            "description": str(cp.get("description", "")),
        }
        for cp in (search_res.opponent_counterplay or [])
    ]

    snap["top_lines"] = top_lines
    snap["opponent_counterplay"] = counterplay
    snap["search_elapsed_ms"] = search_res.elapsed_ms
    snap["samples_run"] = search_res.samples_run
    snap["pre_move_advice"] = (
        {
            "action_index": top_lines[0]["action_index"],
            "action_label": top_lines[0]["action_label"],
        }
        if top_lines
        else None
    )

    if hide_odds:
        return strip_odds_from_coach_payload(snap) or snap
    return snap
